"""In-memory pairing and authorization for the opt-in Go LAN gateway."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import platform
import re
import secrets
import ssl
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .domain import AppError
from .runtime import ControlPlane


def require(condition, code="INVALID_REQUEST", message="手机请求格式无效。", status=422):
    if not condition:
        raise AppError(code, message, status=status)


@dataclass
class Device:
    id: str
    key: str
    name: str
    expires: int
    seen: int
    scopes: list[str] = field(default_factory=list)
    nonces: dict[str, int] = field(default_factory=dict)
    submissions: dict[str, tuple[str, str]] = field(default_factory=dict)

    def public(self, now):
        return dict(id=self.id, name=self.name, fingerprint=self.key[:16], expires_at=self.expires,
                    online=now - self.seen < 10, last_seen=self.seen, scopes=self.scopes)


class Companion:
    """All checks and dispatch share a lock so revoke linearizes with commands.

    The normal control plane (including emergency stop) never needs this lock.
    Sessions and identity bindings deliberately do not survive a restart.
    """

    def __init__(self, plane: ControlPlane, origin: str, fingerprint: str):
        if plane.driver.capabilities().id != "sandbox":
            raise ValueError("手机预览仅支持 sandbox 驱动。")
        self.plane = plane
        self.origin = origin
        self.fingerprint = fingerprint
        self.instance = secrets.token_hex(16)
        self.secret = secrets.token_hex(32)
        self.lock = threading.Lock()
        self.devices: dict[str, Device] = {}
        self.ticket = None
        self.process = None

    @property
    def online(self):
        return self.process is None or self.process.poll() is None

    def _expire(self, now):
        if self.ticket and now >= self.ticket["expires_at"]:
            self.ticket = None
        self.devices = {k: d for k, d in self.devices.items() if now < d.expires}

    def admin(self, operation, body):
        with self.lock:
            now = int(time.time())
            self._expire(now)
            if operation == "pair":
                require(self.online, "DEVICE_OFFLINE", "网关已断开。", 503)
                require(len(self.devices) < 16, "RATE_LIMITED", "设备数量已达上限。", 429)
                self.ticket = dict(version=1, origin=self.origin, instance=self.instance,
                                   desktop=platform.node()[:64], platform=platform.system(),
                                   fingerprint=self.fingerprint, ticket=secrets.token_hex(32),
                                   expires_at=now + 120)
                return {"qr": self.ticket}
            if operation == "cancel":
                self.ticket = None
            elif operation in ("confirm", "revoke"):
                device_id = body.get("id")
                require(isinstance(device_id, str) and device_id in self.devices,
                        "DEVICE_REVOKED", "请求已过期或设备已撤销。", 409)
                d = self.devices[device_id]
                if operation == "revoke":
                    del self.devices[d.id]
                else:
                    require(not d.scopes, "ALREADY_CONFIRMED", "设备已经授权。", 409)
                    extras = body.get("scopes", [])
                    require(isinstance(extras, list) and len(extras) <= 2 and
                            all(s in ("control_task", "approve_action") for s in extras))
                    d.scopes = ["view_status", "submit_task", *extras]
                    d.expires = now + 8 * 3600
            else:
                require(operation == "list")
            return {"devices": [d.public(now) for d in self.devices.values()],
                    "origin": self.origin, "online": self.online, "pairing": bool(self.ticket)}

    def message(self, key, body):
        # Only the gateway may call this after verifying the exact signed bytes.
        with self.lock:
            now = int(time.time())
            self._expire(now)
            require(self.online and body.get("instance") == self.instance,
                    "DEVICE_REVOKED", "桌面会话已结束，请重新配对。", 401)
            nonce, issued = body.get("nonce"), body.get("issued_at")
            require(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key))
            require(isinstance(nonce, str) and re.fullmatch("[a-f0-9]{32}", nonce))
            require(type(issued) is int and abs(issued - now) <= 30,
                    "CLOCK_SKEW", "请求超时，请检查两台设备的系统时间。", 409)
            op = body.get("op")
            if op == "claim":
                ticket = body.get("ticket")
                require(self.ticket and isinstance(ticket, str) and ticket.isascii() and
                        secrets.compare_digest(ticket, self.ticket["ticket"]),
                        "PAIRING_EXPIRED", "二维码已过期或已使用。", 409)
                name = body.get("name")
                require(isinstance(name, str) and re.fullmatch(r"[\w .()-]{1,40}", name) and name.strip())
                d = Device(secrets.token_hex(16), key, name.strip(), self.ticket["expires_at"], now)
                self.ticket = None
                self.devices[d.id] = d
                return {"device": d.public(now)}
            device_id = body.get("device_id")
            d = self.devices.get(device_id) if isinstance(device_id, str) else None
            require(d and d.key == key, "DEVICE_REVOKED", "设备未配对、已过期或已撤销。", 401)
            d.nonces = {n: until for n, until in d.nonces.items() if until >= now}
            require(nonce not in d.nonces, "REPLAY", "请求已使用。", 409)
            # Reserve capacity for Stop without allowing unbounded nonce storage.
            require(len(d.nonces) < (356 if op == "stop" else 256), "RATE_LIMITED", "请求过于频繁。", 429)
            d.nonces[nonce] = issued + 30
            d.seen = now
            if op == "disconnect":
                del self.devices[d.id]
                return {"revoked": True}
            if op == "status":
                return {"device": d.public(now)}
            require(d.scopes, "NOT_CONFIRMED", "等待桌面确认。", 403)
            return self._task(d, op, body)

    def _task(self, d, op, body):
        owned = {value[1] for value in d.submissions.values()}
        if op == "list":
            return {"tasks": [t for t in self.plane.list_tasks(100) if t["id"] in owned]}
        if op == "submit":
            key = body.get("idempotency_key")
            goal, mode = body.get("goal"), body.get("mode", "dry_run")
            require(isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key))
            require(isinstance(goal, str) and isinstance(mode, str) and
                    not any(0xD800 <= ord(c) <= 0xDFFF for c in goal))
            digest = hashlib.sha256(json.dumps([goal, mode]).encode()).hexdigest()
            if key in d.submissions:
                previous, task_id = d.submissions[key]
                require(digest == previous, "IDEMPOTENCY_CONFLICT", "重复请求内容已变化。", 409)
                return {"task": self.plane.get_task(task_id)}
            require(len(d.submissions) < 100, "RATE_LIMITED", "本次配对已提交 100 个任务。", 429)
            task = self.plane.create_task(goal=goal, mode=mode, provider_id="demo", private_sandbox=True)
            d.submissions[key] = digest, task["id"]
        else:
            task_id = body.get("task_id")
            require(isinstance(task_id, str) and task_id in owned, "TASK_NOT_FOUND", "任务不存在。", 404)
            if op == "detail":
                after = body.get("after", 0)
                require(type(after) is int and 0 <= after <= 1_000_000_000)
                events = self.plane.get_events(task_id, after_seq=after)
                # Observation payloads can contain shared desktop context.
                return {"task": self.plane.get_task(task_id), "next_cursor": events["next_cursor"],
                        "events": [{k: e[k] for k in ("seq", "type", "timestamp")} for e in events["events"]]}
            require(op in ("pause", "resume", "stop", "approve_once", "reject"))
            approval = op in ("approve_once", "reject")
            scope = "approve_action" if approval else "control_task"
            require(scope in d.scopes, "CAPABILITY_NOT_GRANTED", "没有该操作权限。", 403)
            version = body.get("expected_version")
            require(op == "stop" or type(version) is int)
            if approval:
                task = self.plane.resolve_approval(task_id, decision=op, expected_version=version,
                                                   step_seq=body.get("step_seq"),
                                                   action_hash_value=body.get("action_hash"))
            elif op == "stop":
                task = self.plane.stop_task(task_id)
            elif op == "pause":
                task = self.plane.pause_task(task_id, expected_version=version)
            else:
                task = self.plane.resume_task(task_id, expected_version=version)
        self.plane.repo.append_event(task["id"], "mobile.command", {"device_id": d.id, "command": op})
        return {"task": task}

    def close(self):
        if self.process:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()


def start_gateway(server, executable: Path, address: str, origin: str, cert: Path, key: Path):
    """Use a separately installed, explicitly selected executable and TLS certificate."""
    url = urlsplit(origin)
    ip = ipaddress.IPv4Address(address)
    if not any(ip in ipaddress.ip_network(net) for net in
               ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12", "127.0.0.0/8")):
        raise ValueError("手机网关仅支持指定局域网 IPv4 或回环地址。")
    if (url.scheme != "https" or not url.hostname or url.port == 0 or url.username is not None
            or not re.fullmatch(r"[a-z0-9.-]+(:[0-9]{1,5})?", url.netloc)
            or origin != "https://" + url.netloc):
        raise ValueError("手机地址必须为 https://主机名[:端口]，不能包含路径。")
    pem = cert.read_text(encoding="ascii").split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----"
    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    bridge = Companion(server.plane, origin, fingerprint)
    config = dict(Listen=f"{ip}:{url.port or 443}", Host=url.hostname if url.port in (None, 443) else url.netloc,
                  Cert=str(cert.resolve()), Key=str(key.resolve()), Port=server.server_port, Secret=bridge.secret)
    proc = subprocess.Popen([str(executable.resolve(strict=True))], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    bridge.process = proc
    try:
        proc.stdin.write((json.dumps(config) + "\n").encode())
        proc.stdin.flush()
        if proc.stdout.readline() != b"ready\n":
            raise ValueError("手机网关启动失败，请检查证书、地址和端口。")
    except BaseException:
        bridge.close()
        raise
    server.companion = bridge
    return bridge
