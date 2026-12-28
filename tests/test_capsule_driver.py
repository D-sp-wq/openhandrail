"""Window binding and visual action checks. All HWNDs, UIA reads and input are simulated."""

import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from handrail.domain import Action, AppError, ExecutionMode, Plan, PlanStep
from handrail.drivers.capsule_input import CapsuleInputDriver
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.helpers import approve, wait_for, wait_until
from tests.test_windows_input import FakeBackend, sample_elements


class CapsuleDriverTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True))
        self.enterContext(patch("handrail.drivers.capsule_input.owns_point", return_value=True))
        self.backend = FakeBackend(process="editor.exe", title="Editor", elements=sample_elements()[:2])
        self.pin = Mock(hwnd=self.backend.hwnd, pid=self.backend.pid)
        self.pin.name = self.backend.process
        self.pin.poll.return_value = None
        self.pin.activate.return_value = self.pin
        self.borders = []
        self.driver = CapsuleInputDriver(
            backend=self.backend, allowed_apps=("mspaint",), registered={"editor": self.pin},
            show_border=self.borders.append, type_delay=0, settle_delay=0, readback_wait=0,
        )
        self.cancel = threading.Event()

    def plan(self, kind="click_element", *, frame=None, mode=ExecutionMode.ACT, **kwargs):
        if frame is None:
            frame = self.driver.observe_visual("打开功能菜单")
        action = Action(type=kind, label="untrusted", **kwargs)
        plan = Plan("model", (PlanStep("untrusted", action),))
        return self.driver.validate_visual_plan(plan, frame, mode)

    def test_program_registration_and_builtin_alias_collision_refused(self):
        for alias, pin in (("editor", Mock(hwnd=None)), ("notepad", self.pin)):
            with self.assertRaises(ValueError):
                CapsuleInputDriver(allowed_apps=(), registered={alias: pin}, show_border=self.borders.append)

    def test_pin_checked_before_observation_and_before_each_keystroke(self):
        for field in ("hwnd", "pid"):
            with patch.object(self.backend, field, 999):
                with self.assertRaises(AppError):
                    self.driver.observe_visual("打开菜单")
        self.pin.poll.return_value = 1
        with self.assertRaises(AppError):
            self.driver.observe("高亮“确定”")
        self.assertEqual(self.backend.observe_calls, 0)
        self.pin.poll.return_value = None
        action = self.plan("type_text", element_id="uia-0", text="test").steps[0].action
        self.assertEqual(action.label, "文本编辑器")
        self.backend.on_unicode = lambda _: setattr(self.pin.poll, "return_value", 1)
        result = self.driver.execute(action, self.cancel)
        self.assertEqual(result.error_code, "TARGET_WINDOW_CHANGED")
        self.assertEqual(self.backend.unicode_sent, 1)

    def test_visual_observation_refuses_mask_password_and_truncated_tree(self):
        self.driver.masked = lambda _: True
        with self.assertRaises(AppError):
            self.driver.observe_visual("打开")
        self.assertEqual(self.backend.observe_calls, 0)
        self.driver.masked = lambda _: False
        self.backend.elements.append(sample_elements()[-1])
        with self.assertRaises(AppError):
            self.driver.observe_visual("打开")
        self.backend.elements.pop()
        with patch.object(self.backend, "observe", return_value=dict(self.backend.observe(1, 1), truncated=True)):
            with self.assertRaises(AppError):
                self.driver.observe_visual("打开")

    def test_visual_click_uses_real_label_and_rechecks_fingerprint(self):
        self.backend.elements[1]["runtime_id"] = "stable"
        plan = self.plan(element_id="uia-1")
        action = plan.steps[0].action
        self.assertEqual(action.label, "确定")
        self.assertNotIn("untrusted", plan.steps[0].title)
        self.backend.elements[1]["name"] = "另一按钮"
        result = self.driver.execute(action, self.cancel)
        self.assertEqual(result.error_code, "ELEMENT_CHANGED")
        self.assertFalse(self.backend.calls)

    def test_model_cannot_hide_a_forbidden_label_or_use_a_guide_step_to_click(self):
        frame = self.driver.observe_visual("定位")
        unsafe = PlanStep("test", Action(type="click_element", label="删除", element_id="uia-1"))
        with self.assertRaises(AppError) as caught:
            self.driver.validate_visual_plan(Plan("model", (unsafe,)), frame, ExecutionMode.ACT)
        self.assertEqual(caught.exception.code, "POLICY_PROHIBITED")
        guide = self.plan(element_id="uia-0", mode=ExecutionMode.GUIDE)
        self.assertFalse(self.driver.execute(guide.steps[0].action, self.cancel).executed)
        self.assertFalse(self.backend.calls)

    def test_coordinate_click_once_with_source_bound_and_rechecked(self):
        action = self.plan("click_at", x=0.5, y=0.5).steps[0].action
        self.assertTrue(self.driver.execute(action, self.cancel).executed)
        self.assertFalse(self.driver.execute(action, self.cancel).executed)
        self.assertEqual(self.backend.calls, [("move", 600, 362), ("click",)])

    def test_guide_or_stale_action_never_dispatches(self):
        for mode in (ExecutionMode.GUIDE, ExecutionMode.DRY_RUN):
            step = self.plan(element_id="uia-1", mode=mode).steps[0]
            self.assertFalse(self.driver.execute(step.action, self.cancel).executed)
        step = self.plan(element_id="uia-1").steps[0]
        self.driver.observe_visual("刷新画面")
        self.assertFalse(self.driver.execute(step.action, self.cancel).executed)
        self.assertFalse(self.backend.calls)

    def test_visual_refuses_multiple_steps_replan_and_invalid_actions(self):
        frame = self.driver.observe_visual("打开")
        step = PlanStep("test", Action(type="click_element", element_id="uia-1"))
        for plan in (Plan("x", (step,), replan=True), Plan("x", (step, step))):
            with self.assertRaises(AppError):
                self.driver.validate_visual_plan(plan, frame, ExecutionMode.ACT)
        for kind, data in (("press_key", {"key": "ENTER"}), ("open_app", {"app": "editor"}),
                           ("click_element", {"element_id": "uia-0"}), ("click_element", {"element_id": "none"}),
                           ("type_text", {"element_id": "uia-1", "text": "foo"}),
                           ("type_text", {"element_id": "uia-0", "text": "foo\nbar"}),
                           ("click_at", {"x": -1, "y": 0})):
            with self.subTest(kind=kind, data=data), self.assertRaises(AppError):
                self.plan(kind, frame=frame, **data)
        self.backend.process = "mspaint.exe"
        with self.assertRaises(AppError):
            self.plan("type_text", element_id="uia-0", text="foo")
        self.assertFalse(self.backend.calls)

    def test_visual_refuses_disabled_offscreen_ambiguous_and_password_targets(self):
        frame = self.driver.observe_visual("定位")
        target = self.backend.elements[1]
        for items in ([dict(target, enabled=False)], [dict(target, offscreen=True)],
                      [dict(target, is_password=True)], [dict(target, bounds=None)],
                      [target, dict(target, id="other")], [target, dict(target, name="另一个")]):
            with self.assertRaises(AppError):
                self.plan(element_id="uia-1", frame=replace(frame, elements=tuple(items)))
        self.assertFalse(self.backend.calls)

    def test_guide_coordinates_and_elements_are_read_only_and_track_pin(self):
        frame = self.driver.observe_visual("定位")
        for kind, params, expected in (
            ("click_element", {"element_id": "uia-1"}, {"x": 100, "y": 200, "width": 100, "height": 30}),
            ("click_at", {"x": 0.5, "y": 0.5}, {"x": 584, "y": 346, "width": 33, "height": 33}),
        ):
            self.driver.clear_highlight()
            plan = self.plan(kind, frame=frame, mode=ExecutionMode.GUIDE, **params)
            self.driver.highlight(plan.steps[0].action.to_dict(), frame, "")
            self.assertEqual(self.borders[-1], expected)
        self.pin.poll.return_value = 1
        wait_until(lambda: self.borders[-1] is None)
        self.assertFalse(self.backend.calls)

    def test_coordinate_click_refuses_protected_control_with_benign_label(self):
        self.backend.elements[1]["name"] = "删除"
        with self.assertRaises(AppError):
            self.plan("click_at", x=0.04, y=0.24)
        action = self.plan("click_at", x=0.5, y=0.5).steps[0].action
        self.backend.elements[1]["bounds"] = {"left": 580, "top": 350, "right": 630, "bottom": 400}
        self.assertEqual(self.driver.execute(action, self.cancel).error_code, "POLICY_PROHIBITED")
        self.assertFalse(self.backend.calls)

    def test_bound_window_local_workflow_approves_activation_then_input_or_click(self):
        plane = ControlPlane(Repository(":memory:"), driver=self.driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        for i, (goal, kind) in enumerate((("打开editor并输入“你好”", "type_text"), ("打开editor并点击“确定”", "click_element"))):
            self.backend.calls.clear()
            self.backend.read_values = ["", "你好"]
            task = plane.create_task(goal=goal)
            pending = wait_for(plane, task["id"], {"waiting_approval", "failed"})
            self.assertEqual(pending["status"], "waiting_approval", pending.get("error_message"))
            self.assertEqual(pending["pending_approval"]["action"]["type"], "open_app")
            self.assertEqual(self.pin.activate.call_count, i)
            approve(plane, pending)
            pending = wait_for(plane, task["id"], {"waiting_approval", "failed"})
            self.assertEqual(pending["status"], "waiting_approval", pending.get("error_message"))
            self.assertEqual(self.pin.activate.call_count, i + 1)
            self.assertEqual(pending["pending_approval"]["action"]["type"], kind)
            self.assertFalse(self.backend.calls)
            approve(plane, pending)
            result = wait_for(plane, task["id"], {"completed", "failed"})
            self.assertEqual(result["status"], "completed", result.get("error_message"))
            self.assertEqual(self.backend.kinds().count("click"), 1)
            self.assertEqual(result["verification"], "verified" if kind == "type_text" else "unverified")
