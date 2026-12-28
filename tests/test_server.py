from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from handrail.server import ServerThread
from tests.helpers import http_request, new_plane, wait_for

SECRET = "sk-http-secret-1234567890abcdef"


class ServerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plane = new_plane()
        self.server = ServerThread(self.plane).start()
        self.port = self.server.port

    def test_endpoint_identity_distinguishes_paths_at_same_revision(self):
        state = self.plane._provider_state["openai"]
        def identity(path):
            state["base_url"] = "https://example.org/" + path
            return self.plane._public_provider("openai")["config"]["endpoint_id"]
        self.assertNotEqual(identity("one"), identity("two"))
        self.assertEqual(identity("one"), identity("one"))

    def tearDown(self) -> None:
        self.server.stop()
        self.plane.shutdown()

    def req(self, method: str, path: str, **kwargs):
        return http_request(self.port, method, path, **kwargs)

    def test_health_headers_and_host_guard(self) -> None:
        status, headers, body = self.req("GET", "/api/v1/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])
        self.assertNotIn("access-control-allow-origin", headers)
        self.assertEqual(headers["cache-control"], "no-store")

        for host in ("evil.example", "127.0.0.1.evil.example", f"127.0.0.1:{self.port + 1}"):
            with self.subTest(host=host):
                status, _, body = self.req("GET", "/api/v1/health", headers={"Host": host})
                self.assertEqual(status, 403)
                self.assertEqual(body["error"]["code"], "INVALID_HOST")

    def test_cross_origin_mutations_are_rejected(self) -> None:
        body = {"goal": "用计算器计算 12 × 7", "mode": "act", "provider_id": "demo"}
        status, _, payload = self.req("POST", "/api/v1/tasks", body=body, headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["code"], "ORIGIN_FORBIDDEN")

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", body=body, headers={"Origin": "http://127.0.0.1:1"}
        )
        self.assertEqual(status, 403)

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", body=body, headers={"Origin": "null"}
        )
        self.assertEqual(status, 403)

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", body=body, headers={"Sec-Fetch-Site": "cross-site"}
        )
        self.assertEqual(status, 403)

        status, _, payload = self.req(
            "POST",
            "/api/v1/tasks",
            body=body,
            headers={"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(status, 201, payload)
        self.assertIn("task", payload)

    def test_body_limits_content_type_and_method_guards(self) -> None:
        status, _, payload = self.req(
            "POST", "/api/v1/tasks", raw_body=b'{"goal":"x"}', headers={"Content-Type": "text/plain"}
        )
        self.assertEqual(status, 415)
        self.assertEqual(payload["error"]["code"], "UNSUPPORTED_MEDIA_TYPE")

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", raw_body=b"{not json", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_JSON")

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", raw_body=b"[]", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_JSON")

        status, _, payload = self.req(
            "POST",
            "/api/v1/tasks",
            raw_body=b"{}",
            headers={"Content-Type": "application/json", "Content-Length": "65537"},
        )
        self.assertEqual(status, 413)
        self.assertEqual(payload["error"]["code"], "BODY_TOO_LARGE")

        status, headers, payload = self.req("POST", "/api/v1/health", body={})
        self.assertEqual(status, 405)
        self.assertEqual(payload["error"]["code"], "METHOD_NOT_ALLOWED")
        self.assertIn("GET", headers["allow"])

        status, _, payload = self.req("GET", "/api/v1/nope")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "NOT_FOUND")

        status, _, payload = self.req("GET", "/api/v1/tasks/not-a-task")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "TASK_NOT_FOUND")

    def test_task_lifecycle_approval_export_and_clear(self) -> None:
        status, _, payload = self.req(
            "POST", "/api/v1/tasks", body={"goal": "用计算器计算 12 × 7", "mode": "act", "provider_id": "demo"}
        )
        self.assertEqual(status, 201)
        task_id = payload["task"]["id"]
        deadline = time.monotonic() + 5
        task = None
        while time.monotonic() < deadline:
            _, _, detail = self.req("GET", f"/api/v1/tasks/{task_id}")
            task = detail["task"]
            if task["status"] in {"completed", "failed", "stopped"}:
                break
            time.sleep(0.02)
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["verification"], "verified")

        _, _, events = self.req("GET", f"/api/v1/tasks/{task_id}/events?after=0")
        self.assertGreaterEqual(len(events["events"]), 5)
        cursor = events["next_cursor"]
        _, _, later = self.req("GET", f"/api/v1/tasks/{task_id}/events?after={cursor}")
        self.assertEqual(later["events"], [])
        self.assertEqual(later["next_cursor"], cursor)

        status, headers, exported = self.req("GET", f"/api/v1/tasks/{task_id}/export")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["content-disposition"])
        self.assertEqual(exported["task"]["id"], task_id)
        self.assertGreater(len(exported["events"]), 0)

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", body={"goal": "给团队发送消息：接口审批测试", "mode": "act", "provider_id": "demo"}
        )
        self.assertEqual(status, 201)
        msg_id = payload["task"]["id"]
        waiting = wait_for(self.plane, msg_id, {"waiting_approval"})
        pending = waiting["pending_approval"]
        status, _, payload = self.req(
            "POST",
            f"/api/v1/tasks/{msg_id}/approvals",
            body={"decision": "approve_once", "step_seq": pending["step_seq"], "action_hash": "0" * 64},
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "ACTION_HASH_MISMATCH")
        status, _, payload = self.req(
            "POST",
            f"/api/v1/tasks/{msg_id}/approvals",
            body={
                "decision": "approve_once",
                "step_seq": pending["step_seq"],
                "action_hash": pending["action_hash"],
                "expected_version": waiting["version"],
            },
        )
        self.assertEqual(status, 200, payload)
        done = wait_for(self.plane, msg_id, {"completed", "failed"})
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["verification"], "verified")

        status, _, payload = self.req(
            "POST", "/api/v1/tasks", body={"goal": "给团队发送消息：稍后停止", "mode": "act", "provider_id": "demo"}
        )
        stop_id = payload["task"]["id"]
        wait_for(self.plane, stop_id, {"waiting_approval"})
        status, _, payload = self.req(
            "DELETE", "/api/v1/tasks", body={"confirm": True}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "ACTIVE_TASKS_EXIST")
        status, _, payload = self.req("POST", f"/api/v1/tasks/{stop_id}/control", body={"command": "stop"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["task"]["status"], "stopped")

        status, _, payload = self.req("DELETE", "/api/v1/tasks", body={"confirm": False})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "CONFIRMATION_REQUIRED")
        status, _, payload = self.req("DELETE", "/api/v1/tasks", body={"confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(payload["cleared"], 3)
        _, _, listing = self.req("GET", "/api/v1/tasks")
        self.assertEqual(listing["tasks"], [])

    def test_provider_endpoints_never_echo_keys(self) -> None:
        status, _, payload = self.req(
            "PUT",
            "/api/v1/providers/openai/config",
            body={"model": "gpt-test", "base_url": "https://api.openai.com/v1"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "PROVIDER_NOT_CONFIGURED")

        status, _, payload = self.req(
            "PUT",
            "/api/v1/providers/openai/config",
            body={"model": "gpt-test", "base_url": "https://api.openai.com/v1", "api_key": SECRET},
        )
        self.assertEqual(status, 200, payload)
        self.assertNotIn(SECRET, json.dumps(payload))
        self.assertTrue(payload["provider"]["config"]["has_api_key"])

        status, _, payload = self.req("GET", "/api/v1/providers")
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, json.dumps(payload))
        self.assertNotIn('"api_key"', json.dumps(payload))

        status, _, payload = self.req(
            "PUT",
            "/api/v1/providers/openai/config",
            body={"model": "gpt-test", "base_url": "http://api.openai.com/v1"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "UNSAFE_PROVIDER_URL")

        for bad in (
            {"api_key": 123},
            {"api_key": {"$gt": ""}},
            {"model": ["gpt-test"]},
            {"base_url": 42},
            {"remember_key": "yes"},
            {"clear_api_key": 1},
            {"remember_key": True, "clear_api_key": True},
        ):
            status, _, payload = self.req("PUT", "/api/v1/providers/openai/config", body=bad)
            self.assertEqual(status, 422, (bad, payload))
            self.assertEqual(payload["error"]["code"], "INVALID_REQUEST")

        status, _, payload = self.req(
            "PUT",
            "/api/v1/providers/anthropic/config",
            body={"model": "claude-test", "api_key": SECRET, "remember_key": True},
        )
        self.assertEqual(status, 503, payload)
        self.assertEqual(payload["error"]["code"], "CREDENTIAL_VAULT_UNAVAILABLE")
        self.assertNotIn(SECRET, json.dumps(payload))

        status, _, payload = self.req("POST", "/api/v1/providers/demo/test", body={})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_system_info_is_read_only_and_marks_boundaries(self) -> None:
        status, _, info = self.req("GET", "/api/v1/system")
        self.assertEqual(status, 200)
        self.assertEqual(info["boundary"], "local-loopback-only")
        self.assertEqual(info["remote_pairing"], "disabled")
        self.assertFalse(info["driver"]["real_input"])
        self.assertEqual(info["driver"]["id"], "sandbox")
        self.assertFalse(info["storage"]["keys_persisted_in_db"])
        self.assertEqual(info["credential_vault"]["backend"], "session-memory")
        self.assertFalse(info["credential_vault"]["persistent_keyring_enabled"])
        self.assertFalse(info["credential_vault"]["remember_key_supported"])
        self.assertIn("label", info["credential_vault"])
        self.assertIn("note", info["credential_vault"])
        self.assertIn("hard_block_rules", info["safety"])
        self.assertEqual(info["emergency_stop"]["default_hotkey"], "ctrl+alt+shift+escape")
        self.assertIn("enabled", info["emergency_stop"])
        self.assertIn("trigger_count", info["emergency_stop"])
        self.assertEqual(info["summon_hotkey"]["default_hotkey"], "ctrl+alt+space")
        self.assertIn("enabled", info["summon_hotkey"])
        self.assertIn("trigger_count", info["summon_hotkey"])
        self.assertNotIn("api_key", json.dumps(info))


class StaticServingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plane = new_plane()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.web = root / "dist"
        (self.web / "assets").mkdir(parents=True)
        (self.web / "index.html").write_text("<!doctype html><title>OpenHandrail Console</title>", encoding="utf-8")
        (self.web / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
        (self.web / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        (root / "secret.txt").write_text("TOP-SECRET-OUTSIDE-WEBROOT", encoding="utf-8")
        self.server = ServerThread(self.plane, web_dir=self.web).start()
        self.port = self.server.port

    def test_endpoint_identity_distinguishes_paths_at_same_revision(self):
        state = self.plane._provider_state["openai"]
        def identity(path):
            state["base_url"] = "https://example.org/" + path
            return self.plane._public_provider("openai")["config"]["endpoint_id"]
        self.assertNotEqual(identity("one"), identity("two"))
        self.assertEqual(identity("one"), identity("one"))

    def tearDown(self) -> None:
        self.server.stop()
        self.plane.shutdown()
        self.tmp.cleanup()

    def req(self, method: str, path: str, **kwargs):
        return http_request(self.port, method, path, **kwargs)

    def test_static_assets_spa_fallback_and_headers(self) -> None:
        status, headers, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"OpenHandrail Console", body)
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        status, headers, body = self.req("GET", "/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["content-type"])
        self.assertIn("immutable", headers["cache-control"])
        self.assertEqual(body, b"console.log('ok')")
        status, headers, body = self.req("GET", "/tasks/task_0123456789abcdef")
        self.assertEqual(status, 200)
        self.assertIn(b"OpenHandrail Console", body)
        self.assertEqual(headers["cache-control"], "no-cache")

    def test_path_traversal_is_blocked(self) -> None:
        for path in (
            "/../secret.txt",
            "/..%2fsecret.txt",
            "/%2e%2e/secret.txt",
            "/assets/../index.html",
            "/assets/%2e%2e/%2e%2e/secret.txt",
            "/..%5csecret.txt",
        ):
            with self.subTest(path=path):
                status, _, body = self.req("GET", path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"TOP-SECRET-OUTSIDE-WEBROOT", body if isinstance(body, bytes) else json.dumps(body).encode())

    def test_unknown_static_file_and_wrong_method(self) -> None:
        status, _, body = self.req("GET", "/missing.js")
        self.assertEqual(status, 404)
        status, _, body = self.req("POST", "/", raw_body=b"x", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 405)
        self.assertEqual(body["error"]["code"], "METHOD_NOT_ALLOWED")

    def test_unbuilt_console_returns_helpful_message(self) -> None:
        other = ServerThread(self.plane, web_dir=Path(self.tmp.name) / "does-not-exist").start()
        try:
            status, _, body = http_request(other.port, "GET", "/")
            self.assertEqual(status, 200)
            self.assertIn("控制台尚未构建".encode("utf-8"), body)
            status, _, body = http_request(other.port, "GET", "/api/v1/health")
            self.assertEqual(status, 200)
        finally:
            other.stop()


class OverlayApiTests(unittest.TestCase):
    """只读屏幕引导端点（ADR 0032）：标注不注入、候选经确认、无法定位不猜测。"""

    def setUp(self) -> None:
        self.plane = new_plane()
        self.server = ServerThread(self.plane).start()
        self.port = self.server.port

    def tearDown(self) -> None:
        self.server.stop()
        self.plane.shutdown()

    def req(self, method: str, path: str, **kwargs):
        return http_request(self.port, method, path, **kwargs)

    def test_annotations_get_and_post_are_read_only(self) -> None:
        status, _, body = self.req("GET", "/api/v1/overlay/annotations?mode=numbered")
        self.assertEqual(status, 200)
        self.assertTrue(body["read_only"])
        self.assertFalse(body["injected"])
        self.assertGreaterEqual(body["count"], 1)
        first = body["annotations"][0]
        for key in ("element_id", "index_or_grid", "bbox", "source", "confidence"):
            self.assertIn(key, first)

        status, _, body = self.req(
            "POST",
            "/api/v1/overlay/annotations",
            body={"mode": "grid", "elements": [{"id": "x", "name": "保存", "bbox": [0, 0, 0.2, 0.1]}]},
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["injected"])
        self.assertEqual(body["count"], 1)
        self.assertRegex(body["annotations"][0]["index_or_grid"], r"^r[1-3]c[1-3]$")

    def test_point_and_speak_returns_candidates_without_executing(self) -> None:
        status, _, body = self.req(
            "POST",
            "/api/v1/overlay/point-and-speak",
            body={"region": None, "utterance": "打开计算器"},
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["auto_executed"])
        self.assertTrue(body["requires_confirmation"])
        self.assertEqual(body["candidates"][0]["element_id"], "app-calculator")

    def test_point_and_speak_unresolved_returns_409(self) -> None:
        status, _, body = self.req(
            "POST",
            "/api/v1/overlay/point-and-speak",
            body={"region": {"x": 0.9, "y": 0.9, "width": 0.01, "height": 0.01}, "utterance": "zzz毫无相关"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "TARGET_UNRESOLVED")


if __name__ == "__main__":
    unittest.main()
