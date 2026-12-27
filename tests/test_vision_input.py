"""视觉输入（ADR 0017）：帧构建上限、Provider 多模态请求、Runtime 遮罩/降级/不落盘。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from handrail import checkpoints
from handrail.cli import _doctor_payload, main
from handrail.domain import Action, AppError, Observation, Plan, PlanStep, VisionFrame
from handrail.drivers.windows_vision import (
    MAX_VISION_FRAME_BYTES,
    MAX_VISION_FRAMES_PER_TASK,
    VISION_FRAME_MAX_EDGE,
    WindowVision,
    build_vision_frame,
)
from handrail.perception import AppMaskRule
from handrail.privacy_mask import MaskConfig
from handrail.providers import (
    CATALOG,
    MAX_REQUEST_BYTES,
    TEXT_REQUEST_BYTES,
    DemoProvider,
    ProviderError,
    build_provider,
    make_config,
)
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.helpers import MockProviderServer, make_plan_json, wait_for
from tests.test_replanning import LaunchBackend
from tests.test_windows_input import make_driver

SECRET = "sk-test-secret-1234567890"
TINY_JPEG = b"\xff\xd8\xff\xe0" + b"openhandrail-vision-frame-" * 8 + b"\xff\xd9"
TINY_B64 = base64.b64encode(TINY_JPEG).decode("ascii")
TINY_SHA = hashlib.sha256(TINY_JPEG).hexdigest()
OCR_TEXT = "记事本 screen private text"


def frame() -> VisionFrame:
    return VisionFrame(
        mime="image/jpeg",
        data_b64=TINY_B64,
        width=800,
        height=600,
        sha256=TINY_SHA,
        byte_size=len(TINY_JPEG),
        app="notepad.exe",
    )


def sample_observation(with_frame: bool = False) -> Observation:
    return Observation(
        driver_id="windows-input",
        platform="windows",
        app="notepad.exe",
        summary="notepad",
        elements=({"id": "uia-0", "role": "edit", "name": "文本", "is_password": False},),
        state={"window": {"hwnd": 123, "pid": 1, "process": "notepad.exe", "title": "Notes"}},
        frames=(frame(),) if with_frame else (),
    )


class VisionFrameBuilderTests(unittest.TestCase):
    def test_valid_jpeg_builds_bounded_metadata_only_frame(self) -> None:
        result = {"jpeg": TINY_B64, "width": 800, "height": 600, "text": "ok", "status": "ok"}
        built, reason = build_vision_frame(result, app="notepad.exe")
        self.assertEqual(reason, "ok")
        assert built is not None
        self.assertEqual((built.mime, built.width, built.height), ("image/jpeg", 800, 600))
        self.assertEqual((built.sha256, built.byte_size, built.app), (TINY_SHA, len(TINY_JPEG), "notepad.exe"))
        self.assertEqual(built.data_b64, TINY_B64)
        self.assertEqual(
            built.metadata(),
            {"mime": "image/jpeg", "width": 800, "height": 600, "sha256": TINY_SHA,
             "byte_size": len(TINY_JPEG), "app": "notepad.exe"},
        )
        self.assertNotIn(TINY_B64, json.dumps(built.metadata()))
        self.assertNotIn(TINY_B64, repr(built))

    def test_missing_malformed_non_jpeg_and_oversize_frames_fail_closed(self) -> None:
        oversize = base64.b64encode(b"\xff\xd8\xff" + b"x" * MAX_VISION_FRAME_BYTES).decode("ascii")
        cases = [
            ({"width": 800, "height": 600}, "FRAME_EMPTY"),
            ({"jpeg": "", "width": 800, "height": 600}, "FRAME_EMPTY"),
            ({"jpeg": "not base64 !!", "width": 800, "height": 600}, "FRAME_INVALID"),
            ({"jpeg": base64.b64encode(b"PNG-not-jpeg").decode(), "width": 800, "height": 600}, "FRAME_INVALID"),
            ({"jpeg": TINY_B64, "width": 0, "height": 600}, "FRAME_INVALID"),
            ({"jpeg": TINY_B64, "width": "800", "height": 600}, "FRAME_INVALID"),
            ({"jpeg": TINY_B64, "width": True, "height": 600}, "FRAME_INVALID"),
            ({"jpeg": TINY_B64}, "FRAME_INVALID"),
            ({"jpeg": oversize, "width": 800, "height": 600}, "FRAME_TOO_LARGE"),
        ]
        for result, expected in cases:
            with self.subTest(expected=expected, keys=sorted(result)):
                built, reason = build_vision_frame(result, app="notepad.exe")
                self.assertIsNone(built)
                self.assertEqual(reason, expected)

    def test_frames_never_enter_untrusted_dict_or_frame_digest(self) -> None:
        plain = sample_observation(with_frame=False)
        with_frame = sample_observation(with_frame=True)
        self.assertEqual(checkpoints.frame_digest(plain), checkpoints.frame_digest(with_frame))
        text = json.dumps(with_frame.to_untrusted_dict(), ensure_ascii=False)
        self.assertNotIn(TINY_B64, text)
        self.assertNotIn('"frames"', text)


class ProviderImageCapabilityTests(unittest.TestCase):
    def test_capability_declarations(self) -> None:
        for provider_id in ("openai", "anthropic", "gemini", "openai-compatible"):
            self.assertTrue(CATALOG[provider_id].supports_image_input, provider_id)
        for provider_id in ("demo", "deepseek"):
            self.assertFalse(CATALOG[provider_id].supports_image_input, provider_id)

    def _responder(self, kind: str):
        def responder(request: dict):
            if kind == "openai":
                body = {"choices": [{"message": {"content": make_plan_json()}}]}
            elif kind == "anthropic":
                body = {"content": [{"type": "text", "text": make_plan_json()}]}
            else:
                body = {"candidates": [{"content": {"parts": [{"text": make_plan_json()}]}}]}
            return 200, {"Content-Type": "application/json"}, json.dumps(body).encode("utf-8")

        return responder

    def test_image_capable_adapters_attach_in_memory_frame_parts(self) -> None:
        cases = [
            ("openai", "/v1", "openai"),
            ("openai-compatible", "/v1", "openai"),
            ("anthropic", "", "anthropic"),
            ("gemini", "", "gemini"),
        ]
        for provider_id, suffix, kind in cases:
            with self.subTest(provider=provider_id):
                with MockProviderServer(self._responder(kind)) as server:
                    key = None if provider_id == "openai-compatible" else SECRET
                    cfg = make_config(
                        provider_id, model="test-model", base_url=server.base_url + suffix, api_key=key
                    )
                    plan = build_provider(cfg).plan("打开记事本并输入“hello”", sample_observation(with_frame=True))
                    self.assertEqual(plan.steps[0].action.type, "open_app")
                    request = server.requests[0]
                    body = request["body"]
                    self.assertNotIn(SECRET, request["raw"].decode("utf-8"))
                    if kind == "openai":
                        content = body["messages"][1]["content"]
                        self.assertIsInstance(content, list)
                        self.assertEqual(content[0]["type"], "text")
                        self.assertIn("不可信观察数据", content[0]["text"])
                        self.assertIn("<user_goal_json>", content[0]["text"])
                        self.assertEqual(content[1]["type"], "image_url")
                        self.assertEqual(content[1]["image_url"]["url"], f"data:image/jpeg;base64,{TINY_B64}")
                    elif kind == "anthropic":
                        content = body["messages"][0]["content"]
                        self.assertEqual(content[0]["type"], "text")
                        self.assertIn("不可信观察数据", content[0]["text"])
                        self.assertEqual(
                            content[1],
                            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": TINY_B64}},
                        )
                    else:
                        parts = body["contents"][0]["parts"]
                        self.assertIn("不可信观察数据", parts[0]["text"])
                        self.assertEqual(parts[1], {"inline_data": {"mime_type": "image/jpeg", "data": TINY_B64}})

    def test_text_only_providers_never_receive_image_parts(self) -> None:
        with MockProviderServer(self._responder("openai")) as server:
            cfg = make_config("deepseek", model="test-model", base_url=server.base_url, api_key=SECRET)
            plan = build_provider(cfg).plan("打开记事本并输入“hello”", sample_observation(with_frame=True))
            self.assertEqual(plan.steps[0].action.type, "open_app")
            request = server.requests[0]
            self.assertIsInstance(request["body"]["messages"][1]["content"], str)
            self.assertNotIn(TINY_B64, request["raw"].decode("utf-8"))
        demo_plan = DemoProvider().plan("用计算器计算 12 × 7", sample_observation(with_frame=True))
        self.assertEqual(demo_plan.steps[0].action.type, "open_app")

    def test_image_request_limit_allows_larger_body_but_still_bounds_it(self) -> None:
        self.assertGreater(MAX_REQUEST_BYTES, TEXT_REQUEST_BYTES)
        # ~390 KiB decoded JPEG → base64 ~520 KiB + prompt text exceeds the old 512 KiB text cap.
        big = base64.b64encode(b"\xff\xd8\xff" + b"y" * 398_000 + b"\xff\xd9").decode("ascii")
        built, reason = build_vision_frame({"jpeg": big, "width": 1280, "height": 720}, app="notepad.exe")
        self.assertEqual(reason, "ok")
        assert built is not None
        observation = Observation(
            driver_id="windows-input", platform="windows", app="notepad.exe", summary="notepad",
            state={"window": {"hwnd": 1}}, frames=(built,),
        )
        with MockProviderServer(self._responder("openai")) as server:
            cfg = make_config("openai", model="test-model", base_url=server.base_url + "/v1", api_key=SECRET)
            plan = build_provider(cfg).plan("打开记事本", observation)
            self.assertEqual(plan.steps[0].action.type, "open_app")
            self.assertGreater(len(server.requests[0]["raw"]), TEXT_REQUEST_BYTES)
        # A manually forged frame far over the per-frame budget is rejected before any HTTP call.
        huge = VisionFrame(mime="image/jpeg", data_b64=base64.b64encode(b"\xff\xd8\xff" + b"x" * MAX_REQUEST_BYTES).decode())
        oversized_observation = Observation(
            driver_id="windows-input", platform="windows", app="notepad.exe", summary="notepad",
            state={"window": {"hwnd": 1}}, frames=(huge,),
        )
        with MockProviderServer(self._responder("openai")) as server:
            cfg = make_config("openai", model="test-model", base_url=server.base_url + "/v1", api_key=SECRET)
            with self.assertRaises(ProviderError) as ctx:
                build_provider(cfg).plan("打开记事本", oversized_observation)
            self.assertEqual(ctx.exception.code, "PROVIDER_REQUEST_TOO_LARGE")
            self.assertEqual(server.requests, [])


class FakeVision:
    def __init__(self, *, result=None, error=None, apps=("notepad.exe",), context=False, vision=True):
        self.apps = list(apps)
        self.context = context
        self.vision = vision
        self.result = result if result is not None else {
            "jpeg": TINY_B64, "width": 800, "height": 600, "text": OCR_TEXT, "status": "ok",
        }
        self.error = error
        self.calls: list[dict] = []

    def capture(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return dict(self.result)


class FramePlanner:
    def __init__(self, *, supports_images: bool = True):
        self.caps = SimpleNamespace(supports_image_input=supports_images)
        self.observations: list[Observation] = []

    def plan(self, goal, observation):
        self.observations.append(observation)
        return Plan("等待", (PlanStep("等待", Action.from_dict({"type": "wait", "amount": 1})),))

    def test_connection(self) -> str:  # pragma: no cover - protocol completeness
        return "ok"


class VisionInputRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.driver, self.backend = make_driver(
            LaunchBackend(hwnd=123, pid=1, process="notepad.exe", title="Notes")
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo_path = Path(tmp.name) / "tasks.db"
        self.plane = ControlPlane(Repository(self.repo_path), driver=self.driver)
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)

    def run_task(self, planner, *, mode: str = "dry_run") -> tuple[str, dict]:
        self.plane._provider_locked = lambda _: planner
        created = self.plane.create_task(goal="检查当前窗口", mode=mode, provider_id="openai")
        task = wait_for(self.plane, created["id"], {"completed", "failed", "stopped"})
        return created["id"], task

    def event_payload(self, task_id: str, event_type: str, index: int = 0) -> dict:
        events = [e for e in self.plane.get_events(task_id)["events"] if e["type"] == event_type]
        return events[index]["payload"]

    def test_frame_reaches_planner_but_never_persists(self) -> None:
        vision = FakeVision()
        self.plane.vision = vision
        planner = FramePlanner()
        task_id, task = self.run_task(planner)
        self.assertEqual(task["status"], "completed", task["error_message"])
        observed = planner.observations[0]
        self.assertEqual(len(observed.frames), 1)
        frame = observed.frames[0]
        self.assertEqual((frame.data_b64, frame.sha256, frame.byte_size), (TINY_B64, TINY_SHA, len(TINY_JPEG)))
        self.assertEqual((frame.width, frame.height, frame.mime), (800, 600, "image/jpeg"))
        self.assertEqual(len(vision.calls), 1)
        self.assertIs(vision.calls[0]["ocr"], True)
        self.assertIs(vision.calls[0]["preview"], True)
        self.assertEqual(vision.calls[0]["expected"]["hwnd"], 123)
        # OCR text is only scanned for injection flags here (not added without --ocr-context).
        self.assertNotIn("ocr_text", observed.state)

        payload = self.event_payload(task_id, "observation.captured")
        meta = payload["vision_frame"]
        self.assertEqual(meta, {"attached": True, "mime": "image/jpeg", "width": 800, "height": 600,
                                "sha256": TINY_SHA, "byte_size": len(TINY_JPEG), "app": "notepad.exe"})

        export = json.dumps(self.plane.export_task(task_id), ensure_ascii=False)
        events = json.dumps(self.plane.get_events(task_id), ensure_ascii=False)
        task_text = json.dumps(task, ensure_ascii=False)
        for blob in (export, events, task_text, json.dumps(observed.to_untrusted_dict(), ensure_ascii=False)):
            self.assertNotIn(TINY_B64, blob)
            self.assertNotIn("data_b64", blob)
            self.assertNotIn(OCR_TEXT, blob)
        # Raw SQLite files (main + WAL) never carry the frame bytes or base64.
        for suffix in ("", "-wal", "-shm"):
            path = Path(str(self.repo_path) + suffix)
            if path.exists():
                raw = path.read_bytes()
                self.assertNotIn(TINY_B64.encode("ascii"), raw)
                self.assertNotIn(b"openhandrail-vision-frame-", raw)
        self.assertEqual(self.plane._vision_frames_used(task_id), 1)

    def test_vision_off_never_captures_or_attaches(self) -> None:
        vision = FakeVision(vision=False)
        self.plane.vision = vision
        planner = FramePlanner()
        task_id, task = self.run_task(planner)
        self.assertEqual(task["status"], "completed", task["error_message"])
        self.assertEqual(vision.calls, [])
        self.assertEqual(planner.observations[0].frames, ())
        self.assertIsNone(self.event_payload(task_id, "observation.captured")["vision_frame"])

    def test_provider_without_image_support_skips_capture(self) -> None:
        vision = FakeVision()
        self.plane.vision = vision
        planner = FramePlanner(supports_images=False)
        task_id, task = self.run_task(planner)
        self.assertEqual(task["status"], "completed", task["error_message"])
        self.assertEqual(vision.calls, [])
        self.assertEqual(planner.observations[0].frames, ())
        self.assertEqual(
            self.event_payload(task_id, "observation.captured")["vision_frame"],
            {"attached": False, "reason": "PROVIDER_UNSUPPORTED"},
        )

    def test_privacy_mask_blocks_capture_before_screenshot(self) -> None:
        for mode in ("deny", "mask_all"):
            with self.subTest(mode=mode):
                plane = ControlPlane(Repository(":memory:"), driver=self.driver)
                self.addCleanup(plane.repo.close)
                self.addCleanup(plane.shutdown)
                plane.mask_config = MaskConfig(rules=(AppMaskRule(pattern="notepad.exe", mode=mode),), source="cli")
                vision = FakeVision()
                plane.vision = vision
                planner = FramePlanner()
                plane._provider_locked = lambda _, p=planner: p
                created = plane.create_task(goal="检查当前窗口", mode="dry_run", provider_id="openai")
                task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
                self.assertEqual(task["status"], "completed", task["error_message"])
                self.assertEqual(vision.calls, [])
                self.assertEqual(planner.observations[0].frames, ())
                payload = next(
                    e["payload"] for e in plane.get_events(created["id"])["events"]
                    if e["type"] == "observation.captured"
                )
                self.assertEqual(payload["mask_decision"], mode)
                self.assertEqual(payload["vision_frame"], {"attached": False, "reason": "MASKED"})

    def test_capture_failure_or_invalid_frame_degrades_to_text_only_planning(self) -> None:
        cases = [
            (FakeVision(error=AppError("CAPTURE_FAILED", "窗口切换、截图超时或应用不支持截图。", status=409)), "CAPTURE_FAILED"),
            (FakeVision(result={"jpeg": "not base64 !!", "width": 800, "height": 600, "text": "", "status": "ok"}), "FRAME_INVALID"),
            (FakeVision(result={"jpeg": "", "width": 800, "height": 600, "text": "", "status": "ok"}), "FRAME_EMPTY"),
        ]
        for vision, reason in cases:
            with self.subTest(reason=reason):
                plane = ControlPlane(Repository(":memory:"), driver=self.driver)
                self.addCleanup(plane.repo.close)
                self.addCleanup(plane.shutdown)
                plane.vision = vision
                planner = FramePlanner()
                plane._provider_locked = lambda _, p=planner: p
                created = plane.create_task(goal="检查当前窗口", mode="dry_run", provider_id="openai")
                task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
                self.assertEqual(task["status"], "completed", task["error_message"])
                self.assertEqual(len(vision.calls), 1)
                self.assertEqual(planner.observations[0].frames, ())
                payload = next(
                    e["payload"] for e in plane.get_events(created["id"])["events"]
                    if e["type"] == "observation.captured"
                )
                self.assertEqual(payload["vision_frame"], {"attached": False, "reason": reason})

    def test_unauthorized_app_and_frame_budget_skip_capture(self) -> None:
        vision = FakeVision(apps=("word.exe",))
        self.plane.vision = vision
        planner = FramePlanner()
        task_id, task = self.run_task(planner)
        self.assertEqual(task["status"], "completed", task["error_message"])
        self.assertEqual(vision.calls, [])
        self.assertEqual(
            self.event_payload(task_id, "observation.captured")["vision_frame"],
            {"attached": False, "reason": "APP_NOT_AUTHORIZED"},
        )

        plane = ControlPlane(Repository(":memory:"), driver=self.driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        vision = FakeVision()
        plane.vision = vision
        planner = FramePlanner()
        plane._provider_locked = lambda _: planner
        with patch("handrail.runtime.MAX_VISION_FRAMES_PER_TASK", 0):
            created = plane.create_task(goal="检查当前窗口", mode="dry_run", provider_id="openai")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
        self.assertEqual(task["status"], "completed", task["error_message"])
        self.assertEqual(vision.calls, [])
        self.assertEqual(planner.observations[0].frames, ())
        payload = next(
            e["payload"] for e in plane.get_events(created["id"])["events"]
            if e["type"] == "observation.captured"
        )
        self.assertEqual(payload["vision_frame"], {"attached": False, "reason": "FRAME_BUDGET_EXHAUSTED"})

    def test_ocr_context_and_vision_share_one_capture(self) -> None:
        vision = FakeVision(context=True)
        self.plane.vision = vision
        planner = FramePlanner()
        task_id, task = self.run_task(planner)
        self.assertEqual(task["status"], "completed", task["error_message"])
        self.assertEqual(len(vision.calls), 1)
        observed = planner.observations[0]
        self.assertEqual(len(observed.frames), 1)
        self.assertEqual(observed.state["ocr_text"], OCR_TEXT)
        self.assertTrue(observed.untrusted_content.endswith(OCR_TEXT))
        export = json.dumps(self.plane.export_task(task_id), ensure_ascii=False)
        self.assertNotIn(TINY_B64, export)
        self.assertNotIn(OCR_TEXT, export)


class VisionInputStatusAndCliTests(unittest.TestCase):
    def test_system_info_reports_vision_input_state(self) -> None:
        plane = ControlPlane(Repository(":memory:"))
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        info = plane.system_info()["vision_input"]
        self.assertFalse(info["enabled"])
        self.assertFalse(info["frames_persisted"])
        self.assertEqual(info["capture_apps"], [])
        self.assertEqual(info["providers_with_image_input"], ["anthropic", "gemini", "openai", "openai-compatible"])
        self.assertEqual(
            info["limits"],
            {
                "max_frame_edge": VISION_FRAME_MAX_EDGE,
                "max_frame_bytes": MAX_VISION_FRAME_BYTES,
                "max_frames_per_task": MAX_VISION_FRAMES_PER_TASK,
                "max_request_bytes": MAX_REQUEST_BYTES,
            },
        )
        self.assertIn("ADR 0017", info["note"])
        plane.vision = FakeVision(apps=("notepad.exe",))
        enabled = plane.system_info()["vision_input"]
        self.assertTrue(enabled["enabled"])
        self.assertEqual(enabled["capture_apps"], ["notepad.exe"])

    def test_doctor_payload_and_human_output_include_vision_input(self) -> None:
        payload = _doctor_payload(Path("."), Path("."))
        vision = payload["vision_input"]
        self.assertFalse(vision["default_enabled"])
        self.assertFalse(vision["frames_persisted"])
        self.assertIn("openai", vision["providers_with_image_input"])
        self.assertNotIn("demo", vision["providers_with_image_input"])
        self.assertIn("ADR 0017", vision["note"])
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(["doctor"])
        self.assertEqual(code, 0)
        self.assertIn("视觉输入", stdout.getvalue())

    def test_serve_vision_flag_requires_capture_app_and_real_driver(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["serve", "--vision"])
        self.assertEqual(code, 2)
        self.assertIn("--capture-app", err.getvalue())
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["serve", "--vision", "--capture-app", "notepad.exe"])
        self.assertEqual(code, 2)
        self.assertIn("截图只适用于 Windows UIA 或受控输入驱动", err.getvalue())

    def test_window_vision_describe_reports_vision_flag_off_by_default(self) -> None:
        plain = WindowVision(["notepad.exe"], helper=Path(__file__))
        self.assertFalse(plain.describe()["vision_input"])
        self.assertFalse(plain.describe()["frames_persisted"])
        enabled = WindowVision(["notepad.exe"], helper=Path(__file__), vision=True)
        self.assertTrue(enabled.describe()["vision_input"])


if __name__ == "__main__":
    unittest.main()
