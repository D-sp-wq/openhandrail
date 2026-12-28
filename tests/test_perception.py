"""Tests for fused read-only perception observation (ADR 0013)."""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr

from handrail.cli import main
from handrail.domain import AppError, Observation

from handrail.overlay import OverlayAnnotationService, PointAndSpeakResolver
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


class OverlayGuidanceTests(unittest.TestCase):
    """只读编号/网格标注与 point-and-speak 候选（ADR 0032）。"""

    ELEMENTS = (
        {"id": "save", "name": "保存", "bbox": [0.0, 0.0, 0.2, 0.1], "confidence": 0.95},
        {"id": "cancel", "name": "取消", "bbox": [0.1, 0.05, 0.2, 0.1], "confidence": 0.3},
        {"id": "pwd", "name": "密码", "is_password": True, "bbox": [0.5, 0.5, 0.1, 0.1]},
    )

    def test_annotations_numbered_and_grid_are_read_only(self) -> None:
        service = OverlayAnnotationService(confidence_threshold=0.6)
        numbered = service.annotate(self.ELEMENTS, mode="numbered", app="notepad.exe")
        self.assertTrue(numbered["read_only"])
        self.assertFalse(numbered["injected"])
        self.assertEqual(numbered["count"], 2)  # 密码元素剔除
        self.assertEqual([item["index_or_grid"] for item in numbered["annotations"]], ["1", "2"])
        first = numbered["annotations"][0]
        self.assertEqual(first["element_id"], "save")
        self.assertEqual(first["bbox"], [0.0, 0.0, 0.2, 0.1])
        self.assertEqual(first["source"], "perception")
        self.assertFalse(first["uncertain"])
        # 只读服务没有任何执行/注入能力。
        self.assertFalse(hasattr(service, "execute"))

        grid = service.annotate(self.ELEMENTS, mode="grid")
        for item in grid["annotations"]:
            self.assertRegex(item["index_or_grid"], r"^r[1-3]c[1-3]$")

    def test_low_confidence_marked_uncertain(self) -> None:
        service = OverlayAnnotationService(confidence_threshold=0.6)
        result = service.annotate(self.ELEMENTS, mode="numbered")
        by_id = {item["element_id"]: item for item in result["annotations"]}
        self.assertTrue(by_id["cancel"]["uncertain"])
        self.assertEqual(result["uncertain_count"], 1)

    def test_point_and_speak_merges_region_and_utterance(self) -> None:
        resolver = PointAndSpeakResolver(confidence_threshold=0.5)
        result = resolver.resolve(
            self.ELEMENTS,
            region={"x": 0.0, "y": 0.0, "width": 0.25, "height": 0.2},
            utterance="点击保存",
            app="notepad.exe",
        )
        self.assertTrue(result["read_only"])
        self.assertFalse(result["auto_executed"])
        self.assertTrue(result["requires_confirmation"])
        top = result["candidates"][0]
        self.assertEqual(top["element_id"], "save")
        # region + utterance 双信号合并为单一候选并提权。
        self.assertIn("region", top["signals"])
        self.assertIn("utterance", top["signals"])
        ids = [item["element_id"] for item in result["candidates"]]
        self.assertEqual(ids.count("save"), 1)
        self.assertNotIn("pwd", ids)

    def test_point_and_speak_unresolved_does_not_guess(self) -> None:
        resolver = PointAndSpeakResolver(confidence_threshold=0.5)
        with self.assertRaises(AppError) as ctx:
            resolver.resolve(
                self.ELEMENTS,
                region={"x": 0.9, "y": 0.9, "width": 0.01, "height": 0.01},
                utterance="zzz毫无相关",
            )
        self.assertEqual(ctx.exception.code, "TARGET_UNRESOLVED")


if __name__ == "__main__":
    unittest.main()
