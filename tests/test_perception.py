"""Tests for fused read-only perception observation (ADR 0013)."""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr

from handrail.cli import main
from handrail.domain import AppError, Observation
from handrail.perception import (
    AppMaskRule,
    FusedObserver,
    RuleMaskPolicy,
    fuse_observations,
)


def _uia_observation() -> Observation:
    return Observation(
        driver_id="windows-uia",
        platform="windows",
        app="notepad.exe",
        summary="前台窗口",
        elements=(
            {"id": "uia-0", "role": "button", "name": "保存", "is_password": False},
            {"id": "uia-1", "role": "edit", "name": "••••••", "is_password": True,
             "value": "hunter2"},
            {"id": "uia-2", "role": "edit", "name": "正文", "is_password": False,
             "value": "x" * 500},
        ),
        state={"window": {"process": "notepad.exe", "title": "无标题", "pid": 42},
               "truncated": False},
    )


class PerceptionTests(unittest.TestCase):
    def test_fusion_removes_password_elements_and_labels_sources(self) -> None:
        fused = fuse_observations(
            uia=_uia_observation(),
            capture={"width": 800, "height": 600, "mask_count": 1,
                     "app": "notepad.exe", "image": "base64pixels",
                     "ocr_text": "屏幕上的文字"},
            foreground={"process": "notepad.exe", "title": "无标题"},
            captured_at="2026-12-27T00:00:00.000Z",
        )
        self.assertEqual(fused["schema"], "openhandrail.fused-observation/v1")
        self.assertTrue(fused["read_only"])
        self.assertEqual(fused["foreground_app"], "notepad.exe")
        self.assertEqual(fused["captured_at"], "2026-12-27T00:00:00.000Z")
        self.assertEqual(
            fused["sources"],
            ["uia_control_tree", "foreground_capture_metadata",
             "foreground_window_metadata"],
        )
        self.assertEqual(fused["password_elements_removed"], 1)
        self.assertEqual(fused["element_count"], 2)
        names = [element["name"] for element in fused["elements"]]
        self.assertNotIn("hunter2", str(fused))
        self.assertIn("保存", names)
        # value 截断、来源标注。
        body = fused["elements"][1]
        self.assertEqual(len(body["value"]), 200)
        self.assertEqual(body["source"], "uia")
        # 截图只留元数据：无像素、无 OCR 全文。
        shot = fused["screenshot"]
        self.assertEqual(shot["width"], 800)
        self.assertFalse(shot["persisted"])
        self.assertEqual(shot["ocr_chars"], len("屏幕上的文字"))
        self.assertNotIn("base64pixels", str(fused))
        self.assertNotIn("屏幕上的文字", str(fused))

    def test_mask_policy_deny_and_mask_all(self) -> None:
        deny = RuleMaskPolicy((AppMaskRule("notepad.exe", "deny"),))
        fused = fuse_observations(
            uia=_uia_observation(), capture={"width": 1, "app": "notepad.exe"},
            mask_policy=deny,
        )
        self.assertEqual(fused["mask_decision"], "deny")
        self.assertEqual(fused["elements"], [])
        self.assertIsNone(fused["screenshot"])

        mask_all = RuleMaskPolicy((AppMaskRule("*.exe", "mask_all"),))
        fused = fuse_observations(uia=_uia_observation(), mask_policy=mask_all)
        self.assertEqual(fused["mask_decision"], "mask_all")
        for element in fused["elements"]:
            self.assertEqual(element["name"], "••••••")

        with self.assertRaises(ValueError):
            AppMaskRule("x.exe", "explode")

    def test_observer_default_off_and_no_execute(self) -> None:
        observer = FusedObserver()
        self.assertFalse(observer.describe()["enabled"])
        self.assertFalse(hasattr(observer, "execute"))
        with self.assertRaises(AppError) as ctx:
            observer.observe()
        self.assertEqual(ctx.exception.code, "PERCEPTION_FUSION_DISABLED")

    def test_observer_enabled_fuses_only_provided_sources(self) -> None:
        class FakeDriver:
            def observe(self):
                return _uia_observation()

        class FakeVision:
            def capture(self, *, ocr, preview):
                assert preview is False  # 不索取预览像素
                return {"width": 10, "height": 10, "mask_count": 0,
                        "app": "notepad.exe", "preview": "pixels"}

        observer = FusedObserver(
            enabled=True, uia_driver=FakeDriver(), vision=FakeVision()
        )
        fused = observer.observe()
        self.assertEqual(fused["foreground_app"], "notepad.exe")
        self.assertEqual(fused["password_elements_removed"], 1)
        self.assertNotIn("pixels", str(fused["screenshot"].get("preview", "")))

    def test_cli_observe_requires_explicit_enable(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main(["observe"])
        self.assertEqual(code, 2)
        self.assertIn("默认关闭", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
