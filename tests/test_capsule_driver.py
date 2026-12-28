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

    def continuous(self, action, *, scope=("editor", "mspaint"), mode=ExecutionMode.ACT, effect=None):
        frame = self.driver.observe_visual("下一步")
        plan = Plan("model", (PlanStep("untrusted", action),), replan=True, expected_effect=effect)
        return self.driver.validate_visual_plan(plan, frame, mode, allowed_apps=scope)

    def test_continuous_activation_and_launch_preserve_scope_and_replan(self):
        def launch(alias):
            self.assertEqual(alias, "mspaint")
            self.backend.hwnd += 1
            self.backend.pid += 1
            self.backend.process = "mspaint.exe"
            self.backend.title = "画图"
            return Mock(pid=self.backend.pid, poll=lambda: None)

        def activate(cancel):
            self.backend.hwnd = self.pin.hwnd
            self.backend.pid = self.pin.pid
            self.backend.process = self.pin.name
            self.backend.title = "Editor"
            return self.pin

        self.backend.launch = Mock(side_effect=launch)
        self.pin.activate.side_effect = activate
        for alias, dispatch, operation in (("mspaint", self.backend.launch, "启动应用"),
                                           ("editor", self.pin.activate, "切换到已绑定窗口")):
            plan = self.continuous(Action(type="open_app", app=alias, label="untrusted"))
            step = plan.steps[0]
            self.assertTrue(plan.replan)
            self.assertIn(f"{operation} {alias}", step.title)
            self.assertNotIn("untrusted", step.title)
            self.assertIsNone(step.action.label)
            dispatch.assert_not_called()
            self.assertTrue(self.driver.execute(step.action, self.cancel).executed)
            self.assertFalse(self.driver.execute(step.action, self.cancel).executed)
            dispatch.assert_called_once()
            frame = self.driver.observe_after(step.action, "下一步", self.cancel)
            self.assertEqual(self.driver.validate_visual_observation(frame, (alias,)), alias)
            self.assertEqual(frame.state["window"]["hwnd"], self.backend.hwnd)
        self.assertFalse(self.backend.calls)

    def test_continuous_scope_denies_unselected_source_destination_and_readonly_launch(self):
        action = Action(type="open_app", app="mspaint")
        for scope in (("editor",), ("mspaint",), ()):
            with self.subTest(scope=scope), self.assertRaises(AppError):
                self.continuous(action, scope=scope)
        for mode in (ExecutionMode.GUIDE, ExecutionMode.DRY_RUN):
            with self.assertRaises(AppError):
                self.continuous(action, mode=mode)
        for alias in ("editor", "unknown"):
            with self.assertRaises(AppError):
                self.continuous(replace(action, app=alias), scope=("editor", alias))
        self.driver.masked = lambda process: process == "mspaint.exe"
        with self.assertRaises(AppError):
            self.continuous(action)
        self.assertFalse(self.driver.execute(action, self.cancel).executed)
        self.assertFalse(self.backend.calls)

    def test_continuous_switch_rechecks_bound_window_and_stop_before_activation(self):
        self.backend.hwnd += 1
        self.backend.pid += 1
        self.backend.process = "mspaint.exe"
        target = Action(type="open_app", app="editor")
        for changed in ("stopped", "closed", "masked", "lost_foreground"):
            with self.subTest(changed=changed):
                self.continuous(target)
                if changed == "stopped":
                    self.cancel.set()
                elif changed == "closed":
                    self.pin.poll.return_value = 0
                elif changed == "masked":
                    self.driver.masked = lambda process: True
                else:
                    self.backend.hwnd += 1
                self.assertFalse(self.driver.execute(target, self.cancel).executed)
                self.cancel.clear()
                self.driver.masked = lambda process: False
                self.pin.poll.return_value = None
        self.pin.activate.assert_not_called()

    def test_activation_must_match_exact_hwnd_even_for_another_permitted_window_in_same_process(self):
        second = Mock(hwnd=self.pin.hwnd + 1, pid=self.pin.pid)
        second.name = self.pin.name
        second.poll.return_value = None
        second.activate.return_value = second
        self.driver = CapsuleInputDriver(backend=self.backend, allowed_apps=(), observe_timeout=0.02,
                                         registered={"editor": self.pin, "other": second}, show_border=self.borders.append)
        target = Action(type="open_app", app="other")
        self.continuous(target, scope=("editor", "other"))
        result = self.driver.execute(target, self.cancel)
        self.assertEqual(result.error_code, "APP_WINDOW_TIMEOUT")
        second.activate.assert_called_once()
        second.activate.side_effect = lambda _: setattr(self.backend, "hwnd", second.hwnd) or second
        self.continuous(target, scope=("editor", "other"))
        self.assertTrue(self.driver.execute(target, self.cancel).executed)
        self.backend.hwnd = self.pin.hwnd
        with self.assertRaises(AppError) as caught:
            self.driver.observe_after(target, "", self.cancel)
        self.assertEqual(caught.exception.code, "TARGET_WINDOW_CHANGED")

    def test_continuous_click_observes_changed_title_and_disappearing_control_without_claiming_success(self):
        effect = {"kind": "appears", "name": "结果"}
        action = Action(type="click_element", element_id="uia-1")
        plan = self.continuous(action, effect=effect)
        self.assertEqual(plan.expected_effect, effect)
        self.assertTrue(plan.replan)
        baseline = self.driver.visual_baseline()
        self.assertEqual(set(baseline.state), {"window"})
        self.assertFalse(baseline.frames)
        self.backend.elements[0]["name"] = "已在审批期间更新"
        fresh = self.driver.visual_baseline(fresh=True)
        self.assertNotEqual(fresh.elements[0]["name"], baseline.elements[0]["name"])
        self.assertEqual(self.driver.visual_baseline(), baseline)
        self.assertEqual(set(fresh.state), {"window"})

        def on_click():
            self.backend.elements.pop()
            self.backend.title = "完成"
        self.backend.on_click = on_click
        bound = plan.steps[0].action
        result = self.driver.execute(bound, self.cancel)
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        frame = self.driver.observe_after(bound, "", self.cancel)
        self.assertEqual(frame.state["window"]["title"], "完成")
        self.assertEqual(len(frame.elements), 1)
        with self.assertRaises(AppError):
            self.driver.visual_baseline(fresh=True)
        self.backend.hwnd += 1
        with self.assertRaises(AppError):
            self.driver.observe_after(bound, "", self.cancel)

    def test_fresh_baseline_and_post_click_fail_closed_on_missing_root_or_password(self):
        action = self.continuous(Action(type="click_at", label="预览", x=.5, y=.5)).steps[0].action
        self.backend.elements.append(sample_elements()[-1])
        with self.assertRaises(AppError):
            self.driver.visual_baseline(fresh=True)
        with self.assertRaises(AppError):
            self.driver.observe_after(action, "", self.cancel)
        self.backend.elements.pop()
        self.driver._window["runtime_id"] = "old"
        with self.assertRaises(AppError):
            self.driver.visual_baseline(fresh=True)
        with self.assertRaises(AppError):
            self.driver.observe_after(action, "", self.cancel)
        self.assertFalse(self.backend.calls)
