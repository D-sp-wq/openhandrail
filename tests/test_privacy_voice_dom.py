"""Tests for privacy masking, offline voice abstraction and DOM observation (ADR 0015)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from handrail.browser_dom import BrowserDomObserver, sanitize_dom_snapshot
from handrail.cli import main
from handrail.domain import AppError, Observation
from handrail.privacy_mask import (
    MaskConfig,
    apply_mask_to_capture,
    apply_mask_to_observation,
    load_mask_config_file,
    parse_mask_rules,
    save_mask_config_file,
    with_suggestions,
)
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from handrail.server import ServerThread
from handrail.voice import VoiceInputService
from tests.helpers import http_request, new_plane


def _observation(app: str = "bankclient.exe") -> Observation:
    return Observation(
        driver_id="windows-uia", platform="windows", app=app, summary="账户页",
        elements=({"id": "e1", "role": "edit", "name": "余额", "value": "12345"},),
        state={"window": {"process": app, "title": "我的账户"}},
        untrusted_content="余额 12345",
    )


class PrivacyMaskTests(unittest.TestCase):
    def test_suggestions_not_effective_until_applied(self) -> None:
        config = MaskConfig()
        self.assertEqual(config.decision_detail("bankclient.exe")["decision"], "allow")
        described = config.describe()
        self.assertTrue(all(not item["applied"] for item in described["suggestions"]))
        applied = with_suggestions(config)
        self.assertEqual(applied.decision_detail("bankclient.exe")["decision"], "deny")
        self.assertEqual(applied.decision_detail("1password.exe")["decision"], "deny")
        self.assertEqual(applied.decision_detail("mywallet.exe")["decision"], "mask_all")
        self.assertEqual(applied.decision_detail("notepad.exe")["decision"], "allow")

    def test_parse_rules_validation_and_dedupe(self) -> None:
        rules = parse_mask_rules([
            {"pattern": "Bank*.EXE", "mode": "deny"},
            {"pattern": "bank*.exe", "mode": "allow"},
        ])
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].mode, "deny")
        for bad in ([{"pattern": "", "mode": "deny"}], [{"pattern": "x", "mode": "explode"}],
                    "nope", [{"mode": "deny"}]):
            with self.assertRaises(AppError):
                parse_mask_rules(bad)

    def test_observation_and_capture_masking(self) -> None:
        config = with_suggestions(MaskConfig())
        masked, detail = apply_mask_to_observation(_observation(), config)
        self.assertEqual(detail["decision"], "deny")
        self.assertEqual(masked.elements, ())
        self.assertEqual(masked.untrusted_content, "")
        self.assertNotIn("12345", str(masked))
        self.assertNotIn("我的账户", str(masked.state))

        masked, detail = apply_mask_to_observation(_observation("mywallet.exe"), config)
        self.assertEqual(detail["decision"], "mask_all")
        self.assertEqual(masked.elements[0]["name"], "••••••")
        self.assertEqual(masked.elements[0]["value"], "••••••")

        capture = {"app": "bankclient.exe", "width": 800, "height": 600,
                   "jpeg": "pixels", "text": "余额", "status": "ok", "mask_count": 0}
        masked_capture, detail = apply_mask_to_capture(capture, config)
        self.assertEqual(masked_capture["status"], "masked")
        self.assertEqual(masked_capture["jpeg"], "")
        self.assertEqual(masked_capture["text"], "")

        allowed, detail = apply_mask_to_capture({**capture, "app": "notepad.exe"}, config)
        self.assertEqual(detail["decision"], "allow")
        self.assertEqual(allowed["jpeg"], "pixels")

    def test_config_file_roundtrip_and_bad_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mask.json"
            self.assertEqual(load_mask_config_file(path).rules, ())
            save_mask_config_file(path, with_suggestions(MaskConfig()))
            loaded = load_mask_config_file(path)
            self.assertEqual(loaded.source, "config_file")
            self.assertGreater(len(loaded.rules), 5)
            path.write_text("{bad json", encoding="utf-8")
            with self.assertRaises(AppError):
                load_mask_config_file(path)

    def test_plane_persistence_audit_and_capture_path(self) -> None:
        repo = Repository(":memory:")
        plane = ControlPlane(repo)
        try:
            self.assertEqual(plane.get_privacy_mask()["rule_count"], 0)
            updated = plane.update_privacy_mask(apply_suggestions=True, source="console")
            self.assertGreater(updated["rule_count"], 5)
            # 持久化：新控制面从同一仓库恢复。
            plane2 = ControlPlane(repo)
            try:
                self.assertEqual(plane2.mask_config.decision_detail("bank.exe")["decision"], "deny")
            finally:
                plane2.shutdown()
            result = plane.mask_capture_result(
                {"app": "bank.exe", "jpeg": "pixels", "text": "x", "status": "ok"},
                surface="capture_preview",
            )
            self.assertEqual(result["status"], "masked")
            audit = repo.list_audit()
            types = [event["type"] for event in audit]
            self.assertIn("privacy_mask.configured", types)
            self.assertIn("privacy_mask.decision", types)
            decision = [e for e in audit if e["type"] == "privacy_mask.decision"][-1]
            self.assertEqual(decision["payload"]["surface"], "capture_preview")
            self.assertEqual(decision["payload"]["decision"], "deny")
            # system_info 暴露三项状态。
            info = plane.system_info()
            self.assertEqual(info["voice"]["state"], "disabled")
            self.assertFalse(info["browser_dom"]["enabled"])
            self.assertGreater(info["privacy_mask"]["rule_count"], 5)
        finally:
            plane.shutdown()
            repo.close()

    def test_cli_mask_and_voice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["mask", "suggest", "--data-dir", tmp]), 0)
            self.assertIn("*bank*", out.getvalue())
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["mask", "show", "--data-dir", tmp]), 0)
            self.assertEqual(json.loads(out.getvalue())["rule_count"], 0)  # 建议未生效
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["mask", "apply-suggestions", "--data-dir", tmp]), 0)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["mask", "show", "--data-dir", tmp]), 0)
            self.assertGreater(json.loads(out.getvalue())["rule_count"], 5)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["mask", "clear", "--data-dir", tmp]), 0)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["voice", "status"]), 0)
        self.assertEqual(json.loads(out.getvalue())["state"], "disabled")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["voice", "tiers"]), 0)
        self.assertEqual(len(json.loads(out.getvalue())["tiers"]), 3)


class VoiceTests(unittest.TestCase):
    def test_default_off_and_engine_unavailable_degrade(self) -> None:
        service = VoiceInputService()
        self.assertEqual(service.status()["state"], "disabled")
        with self.assertRaises(AppError) as ctx:
            service.transcribe(b"audio")
        self.assertEqual(ctx.exception.code, "VOICE_DISABLED")

        enabled = VoiceInputService(enabled=True)
        self.assertEqual(enabled.status()["state"], "engine_unavailable")
        self.assertIn("降级", enabled.status()["hint"])
        with self.assertRaises(AppError) as ctx:
            enabled.transcribe(b"audio")
        self.assertEqual(ctx.exception.code, "VOICE_ENGINE_UNAVAILABLE")

    def test_pluggable_engine_and_audio_limits(self) -> None:
        class FakeEngine:
            name = "fake-local"
            tier = "lite"

            def available(self):
                return True

            def transcribe(self, audio, *, language):
                assert language == "zh-CN"
                return " 打开记事本 "

        service = VoiceInputService(enabled=True, engine=FakeEngine())
        self.assertEqual(service.status()["state"], "ready")
        result = service.transcribe(b"audio-bytes")
        self.assertEqual(result.text, "打开记事本")
        self.assertFalse(result.persisted)
        with self.assertRaises(AppError):
            service.transcribe(b"")
        with self.assertRaises(ValueError):
            VoiceInputService(tier="huge")


class BrowserDomTests(unittest.TestCase):
    def _snapshot(self) -> dict:
        return {
            "url": "https://user:secret@example.com/account?token=abc#frag",
            "title": "账户设置",
            "elements": [
                {"tag": "a", "text": "首页", "href": "https://example.com/home?x=1"},
                {"tag": "input", "type": "password", "name": "密码", "value": "hunter2"},
                {"tag": "input", "type": "text", "name": "验证码",
                 "autocomplete": "one-time-code", "value": "123456"},
                {"tag": "input", "type": "email", "name": "邮箱", "value": "a@example.com"},
                {"tag": "div", "text": "正文段落"},
                {"tag": "button", "text": "保存", "disabled": False},
            ],
        }

    def test_sanitize_removes_passwords_and_masks_values(self) -> None:
        observed = sanitize_dom_snapshot(self._snapshot(), captured_at="2026-12-27T00:00:00.000Z")
        self.assertTrue(observed["read_only"])
        self.assertEqual(observed["url"], "https://example.com/account")
        self.assertEqual(observed["password_fields_removed"], 2)
        self.assertEqual(observed["skipped_non_interactive"], 1)
        self.assertEqual(observed["element_count"], 3)
        blob = str(observed)
        for secret in ("hunter2", "123456", "a@example.com", "token=abc", "secret"):
            self.assertNotIn(secret, blob)
        email = [e for e in observed["elements"] if e["name"] == "邮箱"][0]
        self.assertEqual(email["value"], "••••••")
        self.assertTrue(email["has_value"])

    def test_observer_default_off_no_execute(self) -> None:
        observer = BrowserDomObserver(source=self._snapshot())
        self.assertFalse(observer.describe()["enabled"])
        self.assertFalse(hasattr(observer, "execute"))
        self.assertFalse(hasattr(observer, "click"))
        with self.assertRaises(AppError) as ctx:
            observer.observe()
        self.assertEqual(ctx.exception.code, "BROWSER_DOM_DISABLED")
        enabled = BrowserDomObserver(enabled=True, source=self._snapshot())
        self.assertEqual(enabled.observe()["element_count"], 3)
        with self.assertRaises(AppError):
            BrowserDomObserver(enabled=True).observe()

    def test_cli_dom_observe_requires_enable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dom.json"
            path.write_text(json.dumps(self._snapshot()), encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main(["observe", "--dom-snapshot", str(path)])
            self.assertEqual(code, 2)
            self.assertIn("默认关闭", stderr.getvalue())
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["observe", "--enable-browser-dom", "--dom-snapshot", str(path)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["password_fields_removed"], 2)


class PrivacyMaskApiTests(unittest.TestCase):
    def test_privacy_mask_endpoint_and_system_fields(self) -> None:
        plane = new_plane()
        server = ServerThread(plane).start()
        try:
            status, _, body = http_request(server.port, "GET", "/api/v1/privacy-mask")
            self.assertEqual(status, 200)
            self.assertEqual(body["privacy_mask"]["rule_count"], 0)
            status, _, body = http_request(
                server.port, "PUT", "/api/v1/privacy-mask",
                body={"apply_suggestions": True},
            )
            self.assertEqual(status, 200)
            self.assertGreater(body["privacy_mask"]["rule_count"], 5)
            status, _, body = http_request(
                server.port, "PUT", "/api/v1/privacy-mask",
                body={"rules": [{"pattern": "x.exe", "mode": "explode"}]},
            )
            self.assertEqual(status, 422)
            status, _, body = http_request(server.port, "GET", "/api/v1/system")
            self.assertEqual(status, 200)
            self.assertEqual(body["voice"]["state"], "disabled")
            self.assertFalse(body["browser_dom"]["enabled"])
            self.assertGreater(body["privacy_mask"]["rule_count"], 5)
        finally:
            server.stop()
            plane.shutdown()


if __name__ == "__main__":
    unittest.main()
