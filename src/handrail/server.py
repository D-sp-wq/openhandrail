"""Hardened local HTTP API and static console server.

Security boundary for v0.1:
* Bind to loopback only; reject non-loopback Host headers (DNS rebinding).
* Reject cross-origin state-changing requests (CSRF) and set a strict CSP.
* JSON mutations default to 64 KiB. Office and workbench have separate bounds.
* Stable, sanitized error envelopes with no stack traces or credentials.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import secrets
import select
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .domain import AppError, new_id
from .runtime import ControlPlane
from .voice import MAX_PCM_BYTES
from .watch import WatchSpec
from . import workbench

logger = logging.getLogger("handrail.server")

MAX_BODY_BYTES = 64 * 1024
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_TASK_ID_RE = re.compile(r"^task_[a-f0-9]{16}$")

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


class HandrailHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_class, *, plane: ControlPlane, web_dir: Path | None, quiet: bool = False):
        self.plane = plane
        self.companion = None
        self.dictation = False
        self.web_dir = web_dir.resolve() if web_dir and web_dir.exists() else None
        self.quiet = quiet
        super().__init__(server_address, handler_class)


class HandrailHandler(BaseHTTPRequestHandler):
    server: HandrailHTTPServer
    server_version = "OpenHandrail"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # -------------------------------------------------------------- plumbing
    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            # Clients may close idle HTTP/1.1 connections on shutdown.
            self.close_connection = True

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if not self.server.quiet:
            logger.info("%s %s", self.address_string(), format % args)

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
        cache_control: str = "no-store",
        close: bool = False,
    ) -> None:
        if close:
            self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            if close and "Connection" not in (extra_headers or {}):
                self.send_header("Connection", "close")
            for key, value in _SECURITY_HEADERS.items():
                if key == "Permissions-Policy" and (self.server.dictation or self.server.plane.voice.ready):
                    value = value.replace("microphone=()", "microphone=(self)")
                self.send_header(key, value)
            if extra_headers:
                for key, value in extra_headers.items():
                    self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
        close: bool = False,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(
            status,
            body,
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
            close=close,
        )

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        # Replace the stdlib HTML error page so API/static responses stay JSON
        # and never leak implementation details.
        request_id = new_id("req")
        payload = {
            "error": {
                "code": f"HTTP_{code}",
                "message": message or "请求失败。",
                "details": {},
            },
            "request_id": request_id,
        }
        self._send_json(code, payload, close=True)

    def _api(self) -> None:
        request_id = new_id("req")
        try:
            self._validate_host()
            if self.command in {"POST", "PUT", "DELETE"}:
                self._validate_origin()
            self._dispatch(request_id)
        except ApiError as exc:
            # A rejected request may still have unread PCM in the input buffer.
            # Never parse it as the next request line or log its contents.
            self._send_json(
                exc.status,
                {
                    "error": {"code": exc.code, "message": exc.message, "details": exc.details},
                    "request_id": request_id,
                },
                extra_headers=exc.headers or None,
                close=True,
            )
        except AppError as exc:
            self._send_json(
                exc.status,
                {
                    "error": {"code": exc.code, "message": exc.message, "details": exc.details},
                    "request_id": request_id,
                },
                close=True,
            )
        except Exception:  # pragma: no cover - defensive containment
            logger.exception("Unhandled request error request_id=%s", request_id)
            self._send_json(
                500,
                {
                    "error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误。", "details": {}},
                    "request_id": request_id,
                },
            )

    # ------------------------------------------------------------ request guards
    def _validate_host(self) -> None:
        host_header = self.headers.get("Host", "")
        if not host_header or any(ch in host_header for ch in "\r\n /\\"):
            raise ApiError(403, "INVALID_HOST", "Host 请求头无效。")
        try:
            parsed = urlsplit("//" + host_header)
            hostname = (parsed.hostname or "").lower()
            port = parsed.port
        except ValueError as exc:
            raise ApiError(403, "INVALID_HOST", "Host 请求头无效。") from exc
        if parsed.username is not None or parsed.password is not None or hostname not in _LOOPBACK_HOSTS:
            raise ApiError(403, "INVALID_HOST", "仅允许通过本机回环地址访问。")
        expected_port = int(self.server.server_address[1])
        if port is None:
            port = 80
        if port != expected_port:
            raise ApiError(403, "INVALID_HOST", "Host 端口与本地服务不匹配。")

    def _validate_origin(self) -> None:
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site and fetch_site.lower() not in {"same-origin", "none"}:
            raise ApiError(403, "ORIGIN_FORBIDDEN", "已拒绝跨站请求。")
        origin = self.headers.get("Origin")
        if origin is None:
            return  # non-browser CLI/client; loopback Host + JSON checks still apply
        try:
            parsed = urlsplit(origin)
            hostname = (parsed.hostname or "").lower()
            port = parsed.port
        except ValueError as exc:
            raise ApiError(403, "ORIGIN_FORBIDDEN", "Origin 请求头无效。") from exc
        expected_port = int(self.server.server_address[1])
        if (
            parsed.scheme != "http"
            or hostname not in _LOOPBACK_HOSTS
            or port != expected_port
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ApiError(403, "ORIGIN_FORBIDDEN", "已拒绝跨站请求。")

    def _body_length(self) -> int:
        if "Transfer-Encoding" in self.headers:
            raise ApiError(400, "INVALID_BODY", "不支持分块传输编码。")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(400, "INVALID_BODY", "缺少 Content-Length。")
        if len(self.headers.get_all("Content-Length")) != 1 or not re.fullmatch(r"[0-9]{1,12}", raw_length):
            raise ApiError(400, "INVALID_BODY", "Content-Length 无效。")
        return int(raw_length)

    def _read_json(self, limit: int = MAX_BODY_BYTES) -> dict[str, Any]:
        length = self._body_length()
        if length > limit:
            raise ApiError(413, "BODY_TOO_LARGE", f"请求体不得超过 {limit // 1024} KiB。", headers={"Connection": "close"})
        if length == 0:
            raise ApiError(400, "INVALID_JSON", "请求体必须是非空 JSON 对象。")
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "Content-Type 必须是 application/json。")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ApiError(400, "INVALID_BODY", "请求体长度不完整。")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "INVALID_JSON", "请求体不是合法的 UTF-8 JSON。") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "INVALID_JSON", "请求体必须是 JSON 对象。")
        return data

    # ---------------------------------------------------------------- verbs
    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_PUT(self) -> None:  # noqa: N802
        self._handle()

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle()

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._handle()

    def _handle(self) -> None:
        parsed = urlsplit(self.path)
        if len(self.path) > 2048:
            self._send_json(
                414,
                {"error": {"code": "URI_TOO_LONG", "message": "请求路径过长。", "details": {}}, "request_id": new_id("req")},
                close=True,
            )
            return
        if parsed.path == "/api" or parsed.path.startswith("/api/"):
            self._api()
        else:
            self._serve_static()

    # --------------------------------------------------------------- routing
    def _dispatch(self, request_id: str) -> None:
        parsed = urlsplit(self.path)
        segments = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
        query = parse_qs(parsed.query, keep_blank_values=False, max_num_fields=20)
        if len(segments) < 3 or segments[0] != "api" or segments[1] != "v1":
            raise ApiError(404, "NOT_FOUND", "接口不存在。")
        resource = segments[2]
        plane = self.server.plane

        if resource == "health":
            self._require_method("GET")
            self._send_json(200, {"ok": True, "service": "openhandrail", "request_id": request_id})
            return

        if resource == "system":
            self._require_method("GET")
            bridge = self.server.companion
            info = plane.system_info()
            info["local_dictation"] = self.server.dictation
            info["vision"] = plane.vision.describe() if plane.vision and not info["capsule_vision"] else None
            info["allowed_apps"] = list(getattr(plane.driver, "allowed_apps", ()))
            if bridge:
                info["remote_transport"] = "relay" if bridge.relay else "lan"
                info["stream_enabled"] = bool(plane.stream)
                info["remote_pairing"] = "enabled" if bridge.online else "offline"
                info["boundary"] = "loopback-console+lan-gateway"
            self._send_json(200, info)
            return

        if resource == "capture" and len(segments) == 3 and plane.vision:
            self._require_method("POST")
            if getattr(plane.driver, "capsule_input", False):
                raise ApiError(403, "CAPSULE_CAPTURE_DENIED", "桌面截图仅限已授权的视觉规划。")
            data = self._read_json()
            if data.get("confirm") is not True or type(data.get("ocr")) is not bool:
                raise ApiError(422, "CONFIRMATION_REQUIRED", "需要确认本次截图及文字识别方式。")
            result = plane.mask_capture_result(
                plane.vision.capture(ocr=data["ocr"]), surface="capture_preview"
            )
            self._send_json(200, result)
            return

        if resource == "privacy-mask" and len(segments) == 3:
            if self.command == "GET":
                self._send_json(200, {"privacy_mask": plane.get_privacy_mask()})
                return
            self._require_method("PUT")
            body = self._read_json()
            rules = body.get("rules")
            apply_suggestions = body.get("apply_suggestions", False)
            if rules is not None and not isinstance(rules, list):
                raise ApiError(422, "INVALID_REQUEST", "rules 必须是数组。")
            if not isinstance(apply_suggestions, bool):
                raise ApiError(422, "INVALID_REQUEST", "apply_suggestions 必须是布尔值。")
            updated = plane.update_privacy_mask(
                rules, apply_suggestions=apply_suggestions, source="console"
            )
            self._send_json(200, {"privacy_mask": updated})
            return

        if segments[2:] == ["office", "read"]:
            self._require_method("POST")
            self._send_json(200, workbench.read_file(self._read_json(6 * 1024 * 1024)))
            return
        if segments[2:] == ["office", "write"]:
            self._require_method("POST")
            self._send_json(200, workbench.write_file(self._read_json(384 * 1024)))
            return
        if segments[2:] == ["workbench", "plan"]:
            self._require_method("POST")
            self._send_json(200, workbench.plan(plane, self._read_json(384 * 1024)))
            return
        if resource == "voice":
            if segments[3:] == ["dialogue"]:
                self._require_method("POST")
                self._send_json(200, workbench.dialogue(plane, self._read_json()))
                return
            if len(segments) == 3:
                self._require_method("GET")
                self._send_json(200, {"voice": plane.voice.status()})
                return
            if segments[3:] == ["transcribe"]:
                self._require_method("POST")
                self._transcribe()
                return
            raise ApiError(404, "NOT_FOUND", "接口不存在。")

        if resource == "watch":
            if len(segments) == 3 and self.command == "GET":
                self._send_json(200, {"watch": plane.watch_status()})
                return
            if len(segments) == 4 and segments[3] == "stop":
                self._require_method("POST")
                self._read_json()
                self._send_json(200, {"watch": plane.stop_watch(by="console")})
                return
            if len(segments) == 3:
                self._require_method("POST")
                body = self._read_json()
                if body.get("confirm") is not True:
                    raise ApiError(
                        422, "CONFIRMATION_REQUIRED",
                        "启动 watch 需 confirm=true 显式确认（默认关闭、命中只通知不执行）。",
                    )
                numbers: dict[str, float] = {}
                for key, default in (("timeout_seconds", 600),
                                     ("min_interval_seconds", 0.1),
                                     ("max_interval_seconds", 0.8)):
                    value = body.get(key, default)
                    if not isinstance(value, (int, float)) or isinstance(value, bool):
                        raise ApiError(422, "INVALID_REQUEST", f"{key} 必须是数字。")
                    numbers[key] = float(value)
                spec = WatchSpec(
                    success_terms=body.get("success_terms") or (),
                    failure_terms=body.get("failure_terms") or (),
                    allow_initial=body.get("allow_initial") is True,
                    **numbers,
                )
                self._send_json(200, {"watch": plane.start_watch(spec)})
                return
            raise ApiError(404, "NOT_FOUND", "接口不存在。")

        if resource == "companion" and len(segments) == 4 and self.server.companion:
            bridge = self.server.companion
            op = segments[3]
            self._require_method("GET" if op == "list" else "POST")
            if op == "message":
                token = self.headers.get("Authorization", "")
                if not token.isascii() or not secrets.compare_digest(token, "Bearer " + bridge.secret):
                    raise ApiError(403, "FORBIDDEN", "仅接受网关请求。", headers={"Connection": "close"})
                result = bridge.message(self.headers.get("X-Device-Key"), self._read_json())
            else:
                result = bridge.admin(op, {} if op == "list" else self._read_json())
            self._send_json(200, result)
            return

        if resource == "providers":
            self._providers(segments)
            return

        if resource == "tasks":
            self._tasks(segments, query)
            return

        if resource == "checkpoints" and len(segments) == 3:
            self._require_method("GET")
            self._send_json(200, {"checkpoints": plane.list_checkpoints()})
            return

        if resource == "workflows":
            self._workflows(segments)
            return

        raise ApiError(404, "NOT_FOUND", "接口不存在。")

    def _transcribe(self) -> None:
        voice = self.server.plane.voice
        voice.require_ready()
        length = self._body_length()
        if length > MAX_PCM_BYTES:
            raise ApiError(413, "VOICE_AUDIO_TOO_LARGE", "录音最多 30 秒。")
        if not length or length % 2:
            raise ApiError(422, "VOICE_INVALID_PCM", "需要非空的 16 kHz 单声道 PCM16LE 音频。")
        if self.headers.get("Content-Type", "").lower() != "application/octet-stream":
            raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "录音需使用 application/octet-stream。")
        previous = self.connection.gettimeout()
        try:
            self.connection.settimeout(5)
            audio = self.rfile.read(length)
        except TimeoutError:
            raise ApiError(408, "VOICE_READ_TIMEOUT", "读取录音超时。") from None
        finally:
            self.connection.settimeout(previous)
        if len(audio) != length:
            raise ApiError(400, "INVALID_BODY", "录音长度不完整。")

        def disconnected() -> bool:
            try:
                readable, _, _ = select.select([self.connection], [], [], 0)
                return bool(readable) and not self.connection.recv(1, socket.MSG_PEEK)
            except OSError:
                return True

        result = voice.transcribe(audio, cancelled=disconnected)
        self._send_json(200, result.to_dict())

    def _providers(self, segments: list[str]) -> None:
        plane = self.server.plane
        if len(segments) == 3:
            self._require_method("GET")
            self._send_json(200, {"providers": plane.list_providers()})
            return
        if len(segments) == 5 and segments[4] == "config":
            self._require_method("PUT")
            provider_id = segments[3]
            body = self._read_json()
            model = body.get("model")
            base_url = body.get("base_url")
            api_key = body.get("api_key")
            remember = body.get("remember_key", False)
            clear_key = body.get("clear_api_key", False)
            if not isinstance(remember, bool) or not isinstance(clear_key, bool):
                raise ApiError(422, "INVALID_REQUEST", "remember_key 与 clear_api_key 必须是布尔值。")
            if remember and clear_key:
                raise ApiError(422, "INVALID_REQUEST", "remember_key 与 clear_api_key 不能同时为 true。")
            if (model is not None and not isinstance(model, str)) or (base_url is not None and not isinstance(base_url, str)) or (api_key is not None and not isinstance(api_key, str)):
                raise ApiError(422, "INVALID_REQUEST", "model、base_url、api_key 必须是字符串。")
            provider = plane.configure_provider(
                provider_id,
                model=model,
                base_url=base_url,
                api_key=api_key,
                remember_key=remember,
                clear_api_key=clear_key,
            )
            self._send_json(200, {"provider": provider})
            return
        if len(segments) == 5 and segments[4] == "test":
            self._require_method("POST")
            provider_id = segments[3]
            body = self._read_json()
            model = body.get("model")
            base_url = body.get("base_url")
            api_key = body.get("api_key")
            if not all(value is None or isinstance(value, str) for value in (model, base_url, api_key)):
                raise ApiError(422, "INVALID_REQUEST", "model、base_url、api_key 必须是字符串。")
            result = plane.test_provider(provider_id, model=model, base_url=base_url, api_key=api_key)
            self._send_json(200, result)
            return
        raise ApiError(404, "NOT_FOUND", "接口不存在。")

    def _workflows(self, segments: list[str]) -> None:
        plane = self.server.plane
        if len(segments) == 3:
            if self.command == "GET":
                self._send_json(200, {"workflows": plane.list_workflows()})
                return
            if self.command == "POST":
                body = self._read_json()
                task_id, name = body.get("task_id"), body.get("name")
                if not isinstance(task_id, str) or not isinstance(name, str):
                    raise ApiError(422, "INVALID_REQUEST", "task_id 与 name 必须是字符串。")
                self._send_json(201, {"workflow": plane.compile_workflow(task_id, name)})
                return
            self._require_method("GET", "POST")
            return
        template_id = segments[3]
        if len(segments) == 4 and self.command == "DELETE":
            self._send_json(200, plane.delete_workflow(template_id))
            return
        if len(segments) == 5 and segments[4] == "replay":
            self._require_method("POST")
            body = self._read_json()
            params, mode = body.get("params", {}), body.get("mode", "act")
            if not isinstance(params, dict) or not isinstance(mode, str):
                raise ApiError(422, "INVALID_REQUEST", "params 必须是对象、mode 必须是字符串。")
            self._send_json(201, {"task": plane.replay_workflow(template_id, params, mode=mode)})
            return
        raise ApiError(404, "NOT_FOUND", "接口不存在。")

    def _tasks(self, segments: list[str], query: dict[str, list[str]]) -> None:
        plane = self.server.plane
        if len(segments) == 3:
            if self.command == "GET":
                limit = self._query_int(query, "limit", default=50, minimum=1, maximum=100)
                self._send_json(200, {"tasks": plane.list_tasks(limit=limit)})
                return
            if self.command == "POST":
                body = self._read_json()
                goal = body.get("goal")
                mode = body.get("mode", "act")
                provider_id = body.get("provider_id", "demo")
                if not isinstance(goal, str) or not isinstance(mode, str) or not isinstance(provider_id, str):
                    raise ApiError(422, "INVALID_REQUEST", "goal、mode、provider_id 必须是字符串。")
                task = plane.create_task(goal=goal, mode=mode, provider_id=provider_id,
                                         vision_apps=body.get("vision_apps"),
                                         vision_revision=body.get("vision_revision"))
                self._send_json(201, {"task": task})
                return
            if self.command == "DELETE":
                body = self._read_json()
                if body.get("confirm") is not True:
                    raise ApiError(400, "CONFIRMATION_REQUIRED", "清空历史需要提交 {\"confirm\": true}。")
                result = plane.clear_history()
                self._send_json(200, result)
                return
            self._require_method("GET", "POST", "DELETE")
            return

        task_id = segments[3]
        if not _TASK_ID_RE.fullmatch(task_id):
            raise ApiError(404, "TASK_NOT_FOUND", "任务不存在。")
        if len(segments) == 4:
            self._require_method("GET")
            self._send_json(200, {"task": plane.get_task(task_id)})
            return
        if len(segments) == 5 and segments[4] == "events":
            self._require_method("GET")
            after = self._query_int(query, "after", default=0, minimum=0, maximum=1_000_000_000)
            payload = plane.get_events(task_id, after_seq=after)
            self._send_json(200, payload)
            return
        if len(segments) == 5 and segments[4] == "export":
            self._require_method("GET")
            payload = plane.export_task(task_id)
            self._send_json(
                200,
                payload,
                extra_headers={"Content-Disposition": f'attachment; filename="openhandrail-{task_id}.json"'},
            )
            return
        if len(segments) == 5 and segments[4] == "approval-preview":
            self._require_method("GET")
            self._send_json(
                200,
                plane.approval_preview(task_id),
                extra_headers={"Cache-Control": "no-store"},
            )
            return
        if len(segments) == 5 and segments[4] == "revise":
            self._require_method("POST")
            body = self._read_json()
            if set(body) - {"reviewed_input", "vision_revision", "vision_apps"} != {"goal", "expected_version"}:
                raise ApiError(422, "INVALID_REVISION", "改口需要新目标和已停止任务的版本。")
            task = plane.revise_task(task_id, goal=body["goal"], expected_version=body["expected_version"],
                                     reviewed_input=body.get("reviewed_input", False),
                                     vision_apps=body.get("vision_apps"),
                                     vision_revision=body.get("vision_revision"))
            self._send_json(201, {"task": task})
            return
        if len(segments) == 5 and segments[4] == "control":
            self._require_method("POST")
            body = self._read_json()
            command = body.get("command")
            expected_version = body.get("expected_version")
            if expected_version is not None and (isinstance(expected_version, bool) or not isinstance(expected_version, int)):
                raise ApiError(422, "INVALID_REQUEST", "expected_version 必须是整数。")
            if command == "pause":
                task = plane.pause_task(task_id, expected_version=expected_version)
            elif command == "resume":
                task = plane.resume_task(task_id, expected_version=expected_version)
            elif command == "stop":
                task = plane.stop_task(task_id, expected_version=expected_version)
            elif command == "recover":
                task = plane.recover_task(task_id, expected_version=expected_version)
            else:
                raise ApiError(422, "INVALID_COMMAND", "command 必须是 pause、resume、stop 或 recover。")
            self._send_json(200, {"task": task})
            return
        if len(segments) == 5 and segments[4] == "approvals":
            self._require_method("POST")
            body = self._read_json()
            decision = body.get("decision")
            step_seq = body.get("step_seq")
            action_hash_value = body.get("action_hash")
            expected_version = body.get("expected_version")
            if not isinstance(decision, str) or not isinstance(action_hash_value, str):
                raise ApiError(422, "INVALID_APPROVAL", "decision 与 action_hash 必须是字符串。")
            if expected_version is not None and (isinstance(expected_version, bool) or not isinstance(expected_version, int)):
                raise ApiError(422, "INVALID_REQUEST", "expected_version 必须是整数。")
            task = plane.resolve_approval(
                task_id,
                step_seq=step_seq,
                action_hash_value=action_hash_value,
                decision=decision,
                expected_version=expected_version,
            )
            self._send_json(200, {"task": task})
            return
        raise ApiError(404, "NOT_FOUND", "接口不存在。")

    def _require_method(self, *allowed: str) -> None:
        if self.command not in allowed:
            raise ApiError(
                405,
                "METHOD_NOT_ALLOWED",
                "请求方法不被允许。",
                headers={"Allow": ", ".join(allowed)},
            )

    def _query_int(
        self,
        query: dict[str, list[str]],
        key: str,
        *,
        default: int,
        minimum: int,
        maximum: int,
    ) -> int:
        values = query.get(key)
        if not values:
            return default
        try:
            value = int(values[0])
        except ValueError as exc:
            raise ApiError(422, "INVALID_QUERY", f"查询参数 {key} 必须是整数。") from exc
        if not minimum <= value <= maximum:
            raise ApiError(422, "INVALID_QUERY", f"查询参数 {key} 超出范围。")
        return value

    # --------------------------------------------------------------- static
    def _serve_static(self) -> None:
        if self.command not in {"GET", "HEAD"}:
            self._send_json(
                405,
                {"error": {"code": "METHOD_NOT_ALLOWED", "message": "请求方法不被允许。", "details": {}}, "request_id": new_id("req")},
                extra_headers={"Allow": "GET, HEAD"},
            )
            return
        try:
            self._validate_host()
        except ApiError as exc:
            self._send_json(exc.status, {"error": {"code": exc.code, "message": exc.message, "details": {}}, "request_id": new_id("req")})
            return

        web_root = self.server.web_dir
        if web_root is None:
            if urlsplit(self.path).path not in {"/", "/index.html"}:
                self._send_json(
                    404,
                    {"error": {"code": "NOT_FOUND", "message": "控制台尚未构建，且该静态文件不存在。", "details": {}}, "request_id": new_id("req")},
                )
                return
            body = (
                "<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\">"
                "<title>OpenHandrail API</title><body style=\"font-family:system-ui;padding:2rem;line-height:1.6\">"
                "<h1>OpenHandrail API 正在运行</h1>"
                "<p>控制台尚未构建。请在仓库根目录执行：</p>"
                "<pre>npm --prefix apps/console install &amp;&amp; npm --prefix apps/console run build</pre>"
                "<p>然后刷新本页。API 健康检查：<code>/api/v1/health</code></p></body></html>"
            ).encode("utf-8")
            self._send(200, body, "text/html; charset=utf-8")
            return

        parsed = urlsplit(self.path)
        raw_rel = unquote(parsed.path).lstrip("/")
        if "\x00" in raw_rel or "\\" in raw_rel:
            self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "文件不存在。", "details": {}}, "request_id": new_id("req")})
            return
        parts = [part for part in raw_rel.split("/") if part]
        if any(part in {".", ".."} for part in parts):
            self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "文件不存在。", "details": {}}, "request_id": new_id("req")})
            return
        candidate = (web_root / Path(*parts)).resolve() if parts else (web_root / "index.html")
        if not candidate.is_relative_to(web_root):
            self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "文件不存在。", "details": {}}, "request_id": new_id("req")})
            return
        if not candidate.is_file():
            if "." not in (parts[-1] if parts else ""):
                candidate = web_root / "index.html"
            else:
                self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "文件不存在。", "details": {}}, "request_id": new_id("req")})
                return
        try:
            body = candidate.read_bytes()
        except OSError:
            self._send_json(500, {"error": {"code": "STATIC_READ_FAILED", "message": "静态文件读取失败。", "details": {}}, "request_id": new_id("req")})
            return
        content_type, _ = mimetypes.guess_type(candidate.name)
        content_type = content_type or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {"application/javascript", "application/json", "image/svg+xml"}:
            content_type += "; charset=utf-8"
        cache = "public, max-age=31536000, immutable" if len(parts) >= 1 and parts[0] == "assets" else "no-cache"
        self._send(200, body, content_type, cache_control=cache)


def make_server(
    plane: ControlPlane,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    web_dir: str | Path | None = None,
    quiet: bool = False,
) -> HandrailHTTPServer:
    if host not in {"127.0.0.1", "localhost"}:
        raise AppError("UNSAFE_BIND_HOST", "控制台只允许绑定 127.0.0.1。", status=400)
    bind_host = "127.0.0.1"
    server_class = HandrailHTTPServer
    web_path = Path(web_dir) if web_dir else None
    server = server_class((bind_host, int(port)), HandrailHandler, plane=plane, web_dir=web_path, quiet=quiet)
    server.address_family = socket.AF_INET
    return server


def serve_forever(server: HandrailHTTPServer) -> None:
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()


class ServerThread:
    """Test helper that runs the HTTP server on an ephemeral loopback port."""

    def __init__(self, plane: ControlPlane, *, web_dir: str | Path | None = None) -> None:
        self.server = make_server(plane, host="127.0.0.1", port=0, web_dir=web_dir, quiet=True)
        self.port = int(self.server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def start(self) -> "ServerThread":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
