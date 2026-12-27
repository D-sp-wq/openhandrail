"""坐标动作 click_at 与点击前预览（ADR 0018）：领域/策略/驱动/运行时/服务端。"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from handrail.domain import Action, ActionType, AppError, Plan, PlanStep
from handrail.drivers.windows_input import InputError, coordinate_point
from handrail.drivers.windows_input_driver import (
    ACTIONS,
    ACTION_RESULT_CONTRACT,
    WindowsInputDriver,
)
from handrail.providers import CATALOG
from handrail.runtime import ControlPlane
from handrail.safety import SafetyPolicy, build_planner_messages
from handrail.server import ServerThread
from handrail.storage import Repository
from tests.helpers import approve, http_request, wait_for
from tests.test_replanning import LaunchBackend
from tests.test_windows_input import make_driver

JPEG_A = b"\xff\xd8\xff\xe0" + b"coordinate-frame-A-" * 8 + b"\xff\xd9"
JPEG_B = b"\xff\xd8\xff\xe0" + b"coordinate-frame-B-" * 8 + b"\xff\xd9"


def frame_result(jpeg: bytes, width: int = 800, height: int = 600) -> dict:
    return {
        "jpeg": base64.b64encode(jpeg).decode("ascii"),
        "width": width,
        "height": height,
        "text": "screen text",
        "status": "ok",
    }


def click_at(x: float = 0.5, y: float = 0.5, label: str = "确定按钮") -> Action:
    return Action.from_dict({"type": "click_at", "x": x, "y": y, "label": label})


class ClickAtDomainTests(unittest.TestCase):
    def test_valid_coordinate_action_round_trip_and_rounding(self) -> None:
        action = Action.from_dict({"type": "click_at", "x": 0.5, "y": 0.25, "label": "登录按钮"})
        self.assertEqual(action.type, ActionType.CLICK_AT)
        self.assertEqual(action.to_dict(), {"type": "click_at", "x": 0.5, "y": 0.25, "label": "登录按钮"})
        self.assertIn("坐标", action.describe())
        self.assertIn("登录按钮", action.describe())
        rounded = Action.from_dict({"type": "click_at", "x": 0.123456789, "y": 0.987654321, "label": "目标"}).normalized()
        self.assertEqual((rounded.x, rounded.y), (0.12346, 0.98765))

    def test_invalid_coordinate_actions_fail_closed(self) -> None:
        cases = [
            {"type": "click_at", "x": 0.5, "y": 0.5},  # label required
            {"type": "click_at", "x": 0.5, "y": 0.5, "label": "   "},
            {"type": "click_at", "y": 0.5, "label": "缺少 x"},
            {"type": "click_at", "x": 0.5, "label": "缺少 y"},
            {"type": "click_at", "x": True, "y": 0.5, "label": "布尔"},
            {"type": "click_at", "x": "0.5", "y": 0.5, "label": "字符串"},
            {"type": "click_at", "x": -0.01, "y": 0.5, "label": "负数"},
            {"type": "click_at", "x": 1.01, "y": 0.5, "label": "越界"},
            {"type": "click_at", "x": float("nan"), "y": 0.5, "label": "nan"},
            {"type": "click_at", "x": float("inf"), "y": 0.5, "label": "inf"},
            {"type": "click_at", "x": 0.5, "y": 0.5, "label": "多余字段", "element_id": "uia-1"},
            {"type": "click_at", "x": 0.5, "y": 0.5, "label": "多余字段", "text": "x"},
            {"type": "click_element", "element_id": "uia-1", "x": 0.5, "y": 0.5},
            {"type": "wait", "amount": 1, "x": 0.5},
        ]
        for raw in cases:
            with self.subTest(raw=str(raw)[:60]):
                with self.assertRaises(AppError) as ctx:
                    Action.from_dict(raw)
                self.assertEqual(ctx.exception.code, "INVALID_ACTION")

    def test_safety_always_requires_approval_and_keeps_hard_blocks(self) -> None:
        policy = SafetyPolicy()
        harmless = policy.evaluate(click_at(0.5, 0.5, "普通按钮"))
        self.assertEqual(harmless.decision.value, "require_approval")
        self.assertEqual(harmless.rule_id, "approval.coordinate_click")
        for label, rule in (
            ("确认支付 ¥999", "hard_block.financial"),
            ("点击永久删除", "hard_block.irreversible_delete"),
            ("修改密码", "hard_block.credentials"),
        ):
            with self.subTest(rule=rule):
                blocked = policy.evaluate(click_at(0.1, 0.1, label))
                self.assertEqual(blocked.decision.value, "prohibit")
                self.assertEqual(blocked.rule_id, rule)
        self.assertIn("approval.coordinate_click", policy.describe()["approval_rules"])

    def test_planner_prompt_documents_click_at_only_with_attached_image(self) -> None:
        system, _ = build_planner_messages("点击确定", {"active_app": "notepad.exe"})
        self.assertIn('"type":"click_at"', system)
        self.assertIn("screenshot image is attached", system)
        self.assertIn("normalized 0-1", system)


class CoordinatePointTests(unittest.TestCase):
    CLIENT = {"left": 108, "top": 82, "width": 984, "height": 560}

    def test_maps_edges_and_center_inside_client_area(self) -> None:
        self.assertEqual(coordinate_point(0.0, 0.0, self.CLIENT, 1920, 1080), (108, 82))
        self.assertEqual(coordinate_point(1.0, 1.0, self.CLIENT, 1920, 1080), (108 + 983, 82 + 559))
        x, y = coordinate_point(0.5, 0.5, self.CLIENT, 1920, 1080)
        self.assertEqual(x, 108 + int(round(0.5 * 983)))
        self.assertEqual(y, 82 + int(round(0.5 * 559)))
        self.assertTrue(108 <= x <= 108 + 983 and 82 <= y <= 82 + 559)

    def test_refuses_malformed_client_area_bad_coordinates_and_offscreen(self) -> None:
        with self.assertRaises(InputError) as ctx:
            coordinate_point(1.5, 0.5, self.CLIENT, 1920, 1080)
        self.assertEqual(ctx.exception.code, "INVALID_COORDINATE")
        for client in (None, {}, {"left": 1, "top": 2, "width": 0, "height": 10},
                       {"left": True, "top": 2, "width": 10, "height": 10}):
            with self.subTest(client=client):
                with self.assertRaises(InputError) as ctx:
                    coordinate_point(0.5, 0.5, client, 1920, 1080)
                self.assertEqual(ctx.exception.code, "CLIENT_AREA_UNAVAILABLE")
        with self.assertRaises(InputError) as ctx:
            coordinate_point(0.5, 0.5, {"left": 1900, "top": 100, "width": 200, "height": 100}, 1920, 1080)
        self.assertEqual(ctx.exception.code, "COORDINATE_OFFSCREEN")


class ClickAtDriverTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.driver, self.fake = make_driver(
            LaunchBackend(hwnd=123, pid=1, process="notepad.exe", title="Notes")
        )
        self.observation = self.driver.observe()

    def test_capabilities_contract_and_observation_advertise_click_at(self) -> None:
        self.assertIn("click_at", ACTIONS)
        self.assertIn("click_at", self.driver.capabilities().actions)
        self.assertIn("click_at", self.observation.state["supported_actions"])
        codes = ACTION_RESULT_CONTRACT["click_at"]
        for expected in ("POLICY_PROHIBITED", "INVALID_COORDINATE", "CLIENT_AREA_UNAVAILABLE",
                         "SCREEN_UNKNOWN", "COORDINATE_OFFSCREEN", "CURSOR_TARGET_MISMATCH",
                         "TARGET_WINDOW_CHANGED", "STOPPED"):
            self.assertIn(expected, codes)
        self.assertNotIn("OBSERVATION_TIMEOUT", codes)

    def test_click_at_maps_normalized_coordinate_to_physical_pixel_and_clicks(self) -> None:
        action = click_at(0.5, 0.5, "注释区")
        result = self.driver.execute(action, threading.Event())
        self.assertTrue(result.executed, result.summary)
        self.assertFalse(result.verified)
        self.assertIn("未做状态验证", result.summary)
        expected = coordinate_point(0.5, 0.5, self.fake.client, 1920, 1080)
        self.assertEqual(self.fake.kinds(), ["move", "click"])
        self.assertEqual(self.fake.calls[0], ("move", *expected))
        self.assertEqual(self.fake.cursor, expected)

    def test_click_at_uses_explicit_client_area_and_clamps_edges(self) -> None:
        self.fake.client = {"left": 200, "top": 100, "width": 101, "height": 51}
        result = self.driver.execute(click_at(1.0, 0.0, "角落"), threading.Event())
        self.assertTrue(result.executed, result.summary)
        self.assertEqual(self.fake.calls[0], ("move", 300, 100))

    def test_click_at_refusals_send_zero_input(self) -> None:
        stopped = threading.Event()
        stopped.set()
        normalized_client = {"left": 108, "top": 82, "width": 984, "height": 560}
        cases = [
            ("CLIENT_AREA_UNAVAILABLE", None, click_at(0.5, 0.5, "无客户区"), threading.Event()),
            ("COORDINATE_OFFSCREEN", {"left": 1900, "top": 100, "width": 200, "height": 100},
             click_at(0.5, 0.5, "屏幕外"), threading.Event()),
            ("POLICY_PROHIBITED", normalized_client, click_at(0.5, 0.5, "确认支付 ¥999"), threading.Event()),
            ("STOPPED", normalized_client, click_at(0.5, 0.5, "已停止"), stopped),
        ]
        for code, client, action, cancel in cases:
            with self.subTest(code=code):
                self.fake.client = client
                self.fake.calls.clear()
                result = self.driver.execute(action, cancel)
                self.assertFalse(result.executed)
                self.assertEqual(result.error_code, code)
                self.assertEqual(self.fake.calls, [])
                self.assertIn(code, ACTION_RESULT_CONTRACT["click_at"])

    def test_cursor_mismatch_abandons_click_and_changed_foreground_refuses(self) -> None:
        self.fake.cursor_lie = (5, 5)
        result = self.driver.execute(click_at(), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "CURSOR_TARGET_MISMATCH")
        self.assertEqual(self.fake.kinds(), ["move"])
        self.fake.cursor_lie = None
        original_hwnd = self.fake.hwnd
        self.fake.hwnd = original_hwnd + 1
        result = self.driver.execute(click_at(), threading.Event())
        self.assertEqual(result.error_code, "TARGET_WINDOW_CHANGED")
        self.assertEqual(self.fake.kinds(), ["move"])


class FrameVision:
    def __init__(self, results, *, apps=("notepad.exe",), context=False, vision=True):
        self.results = [dict(item) for item in results]
        self.apps = list(apps)
        self.context = context
        self.vision = vision
        self.calls: list[dict] = []

    def capture(self, **kwargs):
        self.calls.append(kwargs)
        item = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        return dict(item)


class ClickPlanner:
    def __init__(self, plan: Plan, *, supports_images: bool = True):
        self.caps = SimpleNamespace(supports_image_input=supports_images)
        self.plan_result = plan
        self.observations = []

    def plan(self, goal, observation):
        self.observations.append(observation)
        return self.plan_result

    def test_connection(self) -> str:  # pragma: no cover - protocol completeness
        return "ok"


def single_click_plan(x: float = 0.5, y: float = 0.5, label: str = "确定按钮") -> Plan:
    return Plan(
        "点击目标",
        (PlanStep("点击确定按钮", Action.from_dict({"type": "click_at", "x": x, "y": y, "label": label})),),
    )


class ClickAtRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_plane(self, vision=None):
        self.driver, self.fake = make_driver(
            LaunchBackend(hwnd=123, pid=1, process="notepad.exe", title="Notes")
        )
        plane = ControlPlane(Repository(":memory:"), driver=self.driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        plane.vision = vision
        return plane

    def start_task(self, plane, planner, *, mode: str = "act"):
        plane._provider_locked = lambda _: planner
        created = plane.create_task(goal="点击窗口里的确定按钮", mode=mode, provider_id="openai")
        return created["id"]

    def test_click_at_previews_then_executes_after_approval_and_frame_recheck(self) -> None:
        vision = FrameVision([frame_result(JPEG_A)])
        plane = self.make_plane(vision)
        planner = ClickPlanner(single_click_plan(0.5, 0.5, "确定按钮"))
        task_id = self.start_task(plane, planner)
        task = wait_for(plane, task_id, {"waiting_approval", "failed"})

        self.assertEqual(task["status"], "waiting_approval", task.get("error_message"))
        pending = task["pending_approval"]
        self.assertEqual(pending["action"]["type"], "click_at")
        self.assertEqual(pending["rule_id"], "approval.coordinate_click")
        self.assertEqual((pending["action"]["x"], pending["action"]["y"]), (0.5, 0.5))
        step = task["plan"][0]
        binding = step["target_frame"]
        self.assertEqual(binding["sha256"], hashlib.sha256(JPEG_A).hexdigest())
        self.assertEqual(binding["window"]["hwnd"], 123)
        self.assertEqual(binding["window"]["process"], "notepad.exe")

        preview = plane.approval_preview(task_id)
        self.assertEqual(preview["action_hash"], pending["action_hash"])
        self.assertEqual((preview["x"], preview["y"], preview["mime"]), (0.5, 0.5, "image/jpeg"))
        self.assertEqual(preview["jpeg"], frame_result(JPEG_A)["jpeg"])
        self.assertFalse(preview["frames_persisted"])
        exported = json.dumps(plane.export_task(task_id), ensure_ascii=False)
        self.assertNotIn(preview["jpeg"], exported)
        self.assertNotIn("data:image", exported)

        approve(plane, task)
        done = wait_for(plane, task_id, {"completed", "failed", "stopped"})
        self.assertEqual(done["status"], "completed", done.get("error_message"))
        self.assertEqual(done["verification"], "unverified")  # click cannot be business-verified
        expected = coordinate_point(0.5, 0.5, self.fake.client, 1920, 1080)
        self.assertEqual(self.fake.calls, [("move", *expected), ("click",)])
        # one capture while planning + one fresh re-capture before the click
        self.assertEqual(len(vision.calls), 2)
        self.assertIs(vision.calls[0]["preview"], True)
        self.assertEqual(vision.calls[1], {"ocr": False, "preview": True, "expected": binding["window"]})
        with self.assertRaises(AppError) as ctx:
            plane.approval_preview(task_id)
        self.assertEqual(ctx.exception.code, "APPROVAL_PREVIEW_UNAVAILABLE")

    def test_click_at_without_attached_frame_is_blocked_in_act_and_dry_run(self) -> None:
        for vision_enabled, supports_images in ((False, True), (True, False)):
            with self.subTest(vision_enabled=vision_enabled, supports_images=supports_images):
                vision = FrameVision([frame_result(JPEG_A)], vision=vision_enabled) if vision_enabled else None
                plane = self.make_plane(vision)
                planner = ClickPlanner(single_click_plan(), supports_images=supports_images)
                task_id = self.start_task(plane, planner, mode="act")
                task = wait_for(plane, task_id, {"failed", "completed"})
                self.assertEqual(task["status"], "failed")
                self.assertEqual(task["error_code"], "POLICY_PROHIBITED")
                self.assertEqual(task["plan"][0]["rule_id"], "policy.coordinate_requires_frame")
                self.assertEqual(self.fake.calls, [])
                self.assertEqual(vision.calls if vision else [], [])

        plane = self.make_plane(FrameVision([frame_result(JPEG_A)]))
        planner = ClickPlanner(single_click_plan())
        task_id = self.start_task(plane, planner, mode="dry_run")
        task = wait_for(plane, task_id, {"failed", "completed"})
        self.assertEqual((task["status"], task["verification"]), ("completed", "dry_run"))
        self.assertEqual(task["plan"][0]["decision"], "require_approval")
        self.assertIn("需要逐次审批", task["plan"][0]["result_summary"])
        self.assertEqual(self.fake.calls, [])
        with self.assertRaises(AppError) as ctx:
            plane.approval_preview(task_id)
        self.assertEqual(ctx.exception.code, "APPROVAL_PREVIEW_UNAVAILABLE")

    def test_frame_change_after_approval_aborts_with_zero_input(self) -> None:
        vision = FrameVision([frame_result(JPEG_A), frame_result(JPEG_B)])
        plane = self.make_plane(vision)
        planner = ClickPlanner(single_click_plan(0.25, 0.75, "登录按钮"))
        task_id = self.start_task(plane, planner)
        task = wait_for(plane, task_id, {"waiting_approval", "failed"})
        approve(plane, task)
        failed = wait_for(plane, task_id, {"failed", "completed"})
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error_code"], "FRAME_CHANGED")
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(len(vision.calls), 2)
        self.assertIn("画面与批准时的截图不一致", failed["result_summary"])
        self.assertEqual(failed["plan"][0]["state"], "failed")
        self.assertEqual(failed["plan"][0]["error_code"], "FRAME_CHANGED")

    def test_recapture_failure_and_rejected_approval_send_zero_input(self) -> None:
        class FailingVision(FrameVision):
            def capture(self, **kwargs):
                self.calls.append(kwargs)
                if len(self.calls) == 1:
                    return frame_result(JPEG_A)
                raise AppError("CAPTURE_FAILED", "窗口切换、截图超时或应用不支持截图。", status=409)

        vision = FailingVision([frame_result(JPEG_A)])
        plane = self.make_plane(vision)
        planner = ClickPlanner(single_click_plan())
        task_id = self.start_task(plane, planner)
        task = wait_for(plane, task_id, {"waiting_approval", "failed"})
        approve(plane, task)
        failed = wait_for(plane, task_id, {"failed", "completed"})
        self.assertEqual(failed["error_code"], "CAPTURE_FAILED")
        self.assertEqual(self.fake.calls, [])

        vision_ok = FrameVision([frame_result(JPEG_A)])
        plane2 = self.make_plane(vision_ok)
        task_id2 = self.start_task(plane2, ClickPlanner(single_click_plan()))
        task2 = wait_for(plane2, task_id2, {"waiting_approval", "failed"})
        self.assertEqual(self.fake.calls, [])
        approve(plane2, task2, decision="reject")
        rejected = wait_for(plane2, task_id2, {"failed", "completed"})
        self.assertEqual((rejected["status"], rejected["error_code"]), ("failed", "APPROVAL_REJECTED"))
        self.assertEqual(self.fake.calls, [])

    def test_approval_preview_rejects_non_coordinate_or_missing_pending(self) -> None:
        plane = ControlPlane(Repository(":memory:"))
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        with self.assertRaises(AppError) as ctx:
            plane.approval_preview("task_missing")
        self.assertEqual(ctx.exception.code, "TASK_NOT_FOUND")
        created = plane.create_task(goal="给团队发送消息：预览不可用测试", mode="act", provider_id="demo")
        waiting = wait_for(plane, created["id"], {"waiting_approval"})
        self.assertEqual(waiting["pending_approval"]["action"]["type"], "click_element")
        with self.assertRaises(AppError) as ctx:
            plane.approval_preview(created["id"])
        self.assertEqual(ctx.exception.code, "APPROVAL_PREVIEW_UNAVAILABLE")
        plane.stop_task(created["id"])


class ClickAtServerTests(unittest.TestCase):
    def test_approval_preview_endpoint_only_serves_pending_coordinate_click(self) -> None:
        patcher = patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        driver, fake = make_driver(LaunchBackend(hwnd=123, pid=1, process="notepad.exe", title="Notes"))
        plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        vision = FrameVision([frame_result(JPEG_A)])
        plane.vision = vision
        plane._provider_locked = lambda _: ClickPlanner(single_click_plan(0.4, 0.6, "发送按钮"))
        server = ServerThread(plane).start()
        self.addCleanup(server.stop)

        status, _, created = http_request(
            server.port, "POST", "/api/v1/tasks", body={"goal": "点击发送按钮", "mode": "act", "provider_id": "openai"}
        )
        self.assertEqual(status, 201)
        task_id = created["task"]["id"]
        waiting = wait_for(plane, task_id, {"waiting_approval", "failed"})
        self.assertEqual(waiting["status"], "waiting_approval", waiting.get("error_message"))

        status, headers, preview = http_request(server.port, "GET", f"/api/v1/tasks/{task_id}/approval-preview")
        self.assertEqual(status, 200, preview)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(preview["jpeg"], frame_result(JPEG_A)["jpeg"])
        self.assertEqual((preview["x"], preview["y"]), (0.4, 0.6))
        self.assertEqual(preview["action_hash"], waiting["pending_approval"]["action_hash"])

        status, _, resolved = http_request(
            server.port,
            "POST",
            f"/api/v1/tasks/{task_id}/approvals",
            body={
                "decision": "approve_once",
                "step_seq": waiting["pending_approval"]["step_seq"],
                "action_hash": waiting["pending_approval"]["action_hash"],
            },
        )
        self.assertEqual(status, 200, resolved)
        done = wait_for(plane, task_id, {"completed", "failed", "stopped"})
        self.assertEqual(done["status"], "completed", done.get("error_message"))
        self.assertEqual([call[0] for call in fake.calls], ["move", "click"])

        status, _, payload = http_request(server.port, "GET", f"/api/v1/tasks/{task_id}/approval-preview")
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "APPROVAL_PREVIEW_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
