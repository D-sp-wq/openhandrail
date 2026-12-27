"""Cross-window execution, bounded suffix planning and explicit recovery."""
from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from handrail.cli import build_driver
from handrail.domain import Action, AppError, Plan, PlanStep
from handrail.drivers.windows_input_driver import WindowsInputDriver
from handrail.drivers.windows_uia import UiaError
from handrail.providers import ProviderError, validate_plan
from handrail.runtime import ControlPlane
from handrail.server import ServerThread
from tests.helpers import approve, event_types, http_request, new_plane, wait_for
from tests.test_windows_input import FakeBackend, make_driver, new_plane as windows_plane


def segment(*actions, more=False):
    return Plan("下一段", tuple(PlanStep(a["type"], Action.from_dict(a)) for a in actions), replan=more)


OPEN = {"type": "open_app", "app": "notes"}
NOTEPAD = {"type": "open_app", "app": "notepad"}
WRITE = {"type": "type_text", "element_id": "note-input", "text": "复盘"}
SAVE = {"type": "click_element", "element_id": "save-draft"}
CLICK = {"type": "click_element", "element_id": "uia-1", "label": "确定"}
WAIT = {"type": "wait", "amount": 0}
WORKFLOW = "在便签写入“周五复盘”并保存草稿，然后给团队发送消息：周五复盘"


class Sequence:
    def __init__(self, *items):
        self.items = list(items)
        self.frames = []

    def plan(self, goal, observation):
        self.frames.append(observation)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item() if callable(item) else item


class PlaneTests(unittest.TestCase):
    def use(self, plane):
        self.plane = plane
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        return plane

    def start(self, *items, goal="测试", mode="act"):
        if items:
            self.provider = Sequence(*items)
            self.plane._provider_locked = lambda _: self.provider
        self.tid = self.plane.create_task(goal=goal, mode=mode)["id"]
        return self.tid

    def result(self, status):
        task = wait_for(self.plane, self.tid, {"failed", "completed", "waiting_approval", "stopped"})
        self.assertEqual(task["status"], status, task.get("error_message"))
        return task

    def failed(self, code):
        task = self.result("failed")
        self.assertEqual(task["error_code"], code)
        self.assertEqual(task["verification"], "unverified")
        return task


class PlanningTests(PlaneTests):
    def setUp(self):
        self.use(new_plane())

    def test_natural_language_cross_app_observes_every_step_and_approves_once(self):
        self.start(goal=WORKFLOW)
        waiting = self.result("waiting_approval")
        self.assertEqual(waiting["checkpoint"]["next_step"], 5)
        self.assertEqual(waiting["pending_approval"]["step_seq"], 5)
        self.assertEqual(self.plane.driver.snapshot()["note"]["saved"], "周五复盘")
        self.assertFalse(self.plane.driver.snapshot()["messages"]["outbox"])
        approve(self.plane, waiting)
        done = self.result("completed")
        self.assertEqual(done["verification"], "verified")
        self.assertEqual([step["index"] for step in done["plan"]], list(range(6)))
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], ["周五复盘"])
        events = self.plane.get_events(self.tid)["events"]
        self.assertEqual([e["payload"]["from_step"] for e in events if e["type"] == "plan.replanned"], [1, 4])
        for kind in ("observation.checked", "checkpoint.saved", "action.completed"):
            self.assertEqual(sum(e["type"] == kind for e in events), 6)
        self.assertEqual(self.plane.export_task(self.tid)["task"]["checkpoint"], done["checkpoint"])

    def test_mode_preview_never_follows_continuations(self):
        for mode in ("dry_run", "guide"):
            self.start(segment(OPEN, more=True), mode=mode)
            self.assertIsNone(self.result("completed")["checkpoint"])
            self.assertEqual(len(self.provider.frames), 1)
            self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)

    def test_discard_stale_suffix_and_pass_fresh_progress(self):
        self.start(segment(OPEN, {"type": "click_element", "element_id": "stale"}), segment(WRITE, SAVE))
        done = self.result("completed")
        self.assertEqual(done["current_step"], 3)
        second = self.provider.frames[1]
        self.assertEqual(second.app, "notes")
        self.assertEqual(second.state["progress"]["remaining_steps"], 31)
        self.assertEqual(second.state["progress"]["completed"][0]["action"], OPEN)
        self.assertEqual(self.plane.driver.snapshot()["note"]["saved"], "复盘")

    def test_replan_rechecks_entire_segment_and_blocks_unsafe_tail(self):
        for label in ("确认支付", "永久删除", "修改密码"):
            self.start(segment(OPEN, more=True), segment(WRITE, dict(CLICK, label=label)))
            self.failed("POLICY_PROHIBITED")
            self.assertEqual(self.plane.driver.snapshot()["note"]["draft"], "")

    def test_no_unbounded_or_duplicate_or_empty_replans(self):
        for plan, code in [(segment(dict(OPEN, label="改名")), "REPLAN_REPLAY"),
                           (segment(), "REPLAN_EMPTY")]:
            self.start(segment(OPEN, more=True), plan)
            self.assertFalse(self.failed(code)["can_recover"])
            self.assertEqual(len(self.provider.frames), 2)
        with self.assertRaises(ProviderError):
            validate_plan({"steps": [], "replan": "false"})

    def test_explicit_continuation_observes_draft_and_refuses_repeated_write(self):
        self.start(segment(OPEN, more=True), segment(WRITE, more=True), segment(dict(WRITE, label="重复")))
        self.failed("REPLAN_REPLAY")
        self.assertEqual(self.provider.frames[-1].state["notes"]["draft"], "复盘")
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 2)

    def test_total_budget_halts_without_one_more_call(self):
        self.start(*[segment(WAIT, more=True) for _ in range(32)])
        self.failed("STEP_BUDGET_EXCEEDED")
        self.assertEqual(len(self.provider.frames), 32)
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 32)

    def transient(self, *rest):
        self.start(segment(OPEN, more=True), ProviderError("PROVIDER_TIMEOUT", "暂时超时"), *rest)
        task = self.failed("PROVIDER_TIMEOUT")
        self.assertTrue(task["can_recover"])
        self.assertEqual(task["current_step"], 1)
        self.assertEqual(len(self.provider.frames), 2)
        return task

    def test_http_recovery_requires_version_consumes_once_and_preserves_prefix(self):
        task = self.transient(segment(WRITE, SAVE))
        server = ServerThread(self.plane).start()
        self.addCleanup(server.stop)
        def control(**body):
            return http_request(server.port, "POST", "/api/v1/tasks/" + self.tid + "/control",
                                body={"command": "recover", **body})[0]
        self.assertEqual(control(), 409)
        self.assertEqual(control(expected_version=task["version"] - 1), 409)
        self.assertEqual(control(expected_version=task["version"]), 200)
        self.assertEqual(control(expected_version=task["version"]), 409)
        done = self.result("completed")
        self.assertEqual(done["plan"][0], task["plan"][0])
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 3)
        self.assertEqual(done["recovery_count"], 1)
        self.assertEqual(len(self.provider.frames), 3)
        self.assertIn("checkpoint.recovery_requested", event_types(self.plane, self.tid))

    def test_recovery_forces_fresh_approval(self):
        task = self.transient(segment({"type": "open_app", "app": "messages"}, more=True),
                              segment(dict(WRITE, element_id="message-input"),
                                      {"type": "click_element", "element_id": "send-message", "label": "发送消息"}))
        self.plane.recover_task(self.tid, task["version"])
        waiting = self.result("waiting_approval")
        self.assertEqual(waiting["pending_approval"]["step_seq"], 3)
        self.assertFalse(self.plane.driver.snapshot()["messages"]["outbox"])
        approve(self.plane, waiting, "reject")
        self.assertFalse(self.failed("APPROVAL_REJECTED")["can_recover"])

    def test_recovery_fails_closed_on_drift_and_second_failure(self):
        task = self.transient(segment(WRITE))
        self.plane.driver.reset()
        self.plane.recover_task(self.tid, task["version"])
        self.assertFalse(self.failed("CHECKPOINT_CHANGED")["can_recover"])
        self.assertEqual(len(self.provider.frames), 2)
        task = self.transient(ProviderError("PROVIDER_TIMEOUT", "再次超时"))
        self.plane.recover_task(self.tid, task["version"])
        # 长任务允许多次恢复（上限 MAX_RECOVERIES），第二次瞬时失败仍可恢复
        self.assertTrue(self.failed("PROVIDER_TIMEOUT")["can_recover"])

    def test_stop_disables_recovery_and_restart_offers_checkpoint_recovery(self):
        for stop in (lambda: self.plane.stop_task(self.tid), self.plane.emergency_stop):
            self.transient()
            stop()
            latest = self.plane.get_task(self.tid)
            self.assertFalse(latest["can_recover"])
            with self.assertRaises(AppError):
                self.plane.recover_task(self.tid, latest["version"])
        self.transient()
        restarted = ControlPlane(self.plane.repo)
        self.addCleanup(restarted.shutdown)
        latest = restarted.get_task(self.tid)
        # 重启后保留已验证检查点的恢复资格，待审批作废；但新驱动状态与
        # 检查点指纹不一致时恢复必须 fail-closed，不重放任何步。
        self.assertTrue(latest["can_recover"])
        self.assertIsNone(latest["pending_approval"])
        restarted.recover_task(self.tid, latest["version"])
        recovered = wait_for(restarted, self.tid, {"failed"})
        self.assertEqual(recovered["error_code"], "CHECKPOINT_CHANGED")
        self.assertEqual(restarted.driver.snapshot()["executed_count"], 0)

    def test_emergency_stop_wins_during_replanning(self):
        entered = threading.Event()
        release = threading.Event()
        def pending():
            entered.set()
            release.wait(3)
            return segment(WRITE)
        self.start(segment(OPEN, more=True), pending)
        self.assertTrue(entered.wait(2))
        self.plane.emergency_stop()
        release.set()
        self.plane.shutdown()
        self.assertFalse(self.result("stopped")["can_recover"])
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 1)

    def test_another_task_cannot_replace_draft_during_approval(self):
        self.start(goal=WORKFLOW)
        waiting = self.result("waiting_approval")
        other = self.plane.create_task(goal="在便签写入“另一任务”并保存草稿")
        wait_for(self.plane, other["id"], {"completed"})
        approve(self.plane, waiting)
        self.assertFalse(self.failed("APPROVAL_CONTEXT_CHANGED")["can_recover"])
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])

    def test_failure_after_approved_send_never_offers_recovery(self):
        self.start(segment(dict(OPEN, app="messages"), more=True),
                   segment(dict(WRITE, element_id="message-input"),
                           dict(CLICK, element_id="send-message", label="发送"), more=True),
                   ProviderError("PROVIDER_TIMEOUT", "超时"))
        approve(self.plane, self.result("waiting_approval"))
        failed = self.failed("PROVIDER_TIMEOUT")
        self.assertTrue(failed["plan"][-1]["approval"]["consumed"])
        self.assertFalse(failed["can_recover"])
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], ["复盘"])


class LaunchBackend(FakeBackend):
    def launch(self, app):
        self.calls.append(("launch", app))
        self.hwnd += 1
        self.pid += 1
        self.process = app + ".exe"
        self.elements[0].update(id="uia-9", runtime_id="new-window-edit")
        return SimpleNamespace(pid=self.pid, poll=lambda: None)


@patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
class WindowTests(PlaneTests):
    def setUp(self):
        self.fake = LaunchBackend()
        self.driver, _ = make_driver(self.fake, allowed_apps=("notepad",), observe_timeout=0.05)
        self.use(windows_plane(self.driver, Sequence()))

    def test_launch_rebinds_only_to_child_and_demo_uses_fresh_edit(self):
        self.plane._provider_locked = ControlPlane._provider_locked.__get__(self.plane)
        self.fake.process = "browser.exe"
        self.fake.read_values = ["", "hello"]
        self.start(goal="打开记事本并输入“hello”")
        task = self.result("completed")
        self.assertEqual(task["verification"], "verified")
        self.assertEqual(task["plan"][1]["action"]["element_id"], "uia-9")
        self.assertEqual(self.fake.kinds().count("launch"), 1)
        self.assertEqual(self.fake.unicode_sent, 5)
        self.assertIn("open_app", self.plane.system_info()["input_control"]["result_contract"])

    def test_denied_launch_and_unrelated_pid_never_send_input(self):
        with self.assertRaises(ValueError):
            build_driver("sandbox", ("notepad",))
        with self.assertRaises(ValueError):
            WindowsInputDriver(allowed_apps=("cmd",))
        self.start(segment(dict(NOTEPAD, app="cmd")))
        self.failed("APP_NOT_ALLOWED")
        self.fake.launch = lambda _: SimpleNamespace(pid=123, poll=lambda: None)
        self.start(segment(NOTEPAD, more=True))
        self.failed("APP_WINDOW_TIMEOUT")
        self.assertEqual(self.fake.calls, [])

    def test_actual_target_cannot_hide_prohibited_label(self):
        self.fake.elements[1]["name"] = "确认支付"
        self.start(segment(CLICK))
        self.failed("POLICY_PROHIBITED")
        self.assertFalse(self.fake.calls)

    def test_credential_target_renamed_after_planning_cannot_receive_text(self):
        self.fake.elements[0].update(runtime_id="stable")
        def rename():
            self.fake.elements[0].update(automation_id="reset_password")
            return segment(dict(WRITE, element_id="uia-0", label="普通备注"))
        self.start(rename)
        self.failed("POLICY_PROHIBITED")
        self.assertFalse(self.fake.calls)

    def test_unverified_click_cannot_trigger_another_planning_call(self):
        self.start(segment(CLICK, more=True), segment(CLICK))
        self.assertFalse(self.failed("REPLAN_UNVERIFIED")["can_recover"])
        self.assertEqual(len(self.provider.frames), 1)
        self.assertEqual(self.fake.kinds(), ["move", "click"])

    def test_child_replaced_during_post_observation_never_gets_input(self):
        observe = self.fake.observe
        def switch(*args):
            frame = observe(*args)
            if self.fake.observe_calls == 2:
                self.fake.pid += 1
            return frame
        self.fake.observe = switch
        self.start(segment(NOTEPAD, more=True), segment(CLICK))
        self.assertFalse(self.failed("TARGET_WINDOW_CHANGED")["can_recover"])
        self.assertEqual(self.fake.kinds(), ["launch"])
        self.assertEqual(len(self.provider.frames), 1)

    def test_runtime_id_survives_frame_number_change_but_recreation_fails(self):
        self.fake.elements[1].update(runtime_id="stable")
        self.fake.on_click = lambda: self.fake.elements[1].update(id="uia-8")
        self.start(segment(CLICK, CLICK))
        self.assertEqual(self.result("completed")["verification"], "unverified")
        self.assertEqual(self.fake.kinds().count("click"), 2)
        self.fake.elements[1]["id"] = "uia-1"
        self.fake.on_click = lambda: self.fake.elements[1].update(runtime_id="recreated")
        self.start(segment(CLICK, WAIT))
        self.assertFalse(self.failed("ELEMENT_CHANGED")["can_recover"])
        self.assertEqual(self.fake.kinds().count("click"), 3)

    def test_post_action_disabled_control_and_stolen_window(self):
        self.fake.on_click = lambda: self.fake.elements[1].update(enabled=False)
        self.start(segment(CLICK))
        self.failed("ELEMENT_DISABLED")
        self.fake.elements[1]["enabled"] = True
        self.fake.on_click = lambda: setattr(self.fake, "hwnd", 99)
        self.start(segment(CLICK, WAIT))
        self.failed("TARGET_WINDOW_CHANGED")
        self.assertEqual(self.fake.kinds().count("click"), 2)

    def test_password_focus_drift_refuses_characters(self):
        self.fake.focused = lambda: self.fake.elements[2]
        self.start(segment(dict(WRITE, element_id="uia-0")))
        self.failed("PASSWORD_FIELD_BLOCKED")
        self.assertEqual(self.fake.unicode_sent, 0)

    def test_focus_stolen_between_characters_stops_partial_input(self):
        self.fake.on_unicode = lambda _: setattr(self.fake, "focused", lambda: self.fake.elements[2])
        self.start(segment(dict(WRITE, element_id="uia-0"), CLICK))
        task = self.failed("PASSWORD_FIELD_BLOCKED")
        self.assertEqual(self.fake.unicode_sent, 1)
        self.assertEqual(self.fake.kinds().count("click"), 1)
        self.assertFalse(task["can_recover"])

    def test_focus_timeout_after_focus_click_never_offers_recovery(self):
        def timeout():
            raise UiaError("UIA_TIMEOUT", "超时")
        self.fake.focused = timeout
        self.start(segment(NOTEPAD, more=True), segment(dict(WRITE, element_id="uia-9")))
        self.assertFalse(self.failed("FOCUS_TIMEOUT")["can_recover"])
        self.assertEqual(self.fake.kinds(), ["launch", "move", "click"])

    def test_post_timeout_after_key_scroll_or_wait_stops_next_action(self):
        for action in ({"type": "press_key", "key": "TAB"},
                       {"type": "scroll", "direction": "down", "amount": 1}, WAIT):
            with self.subTest(action=action):
                self.fake.observe_error = None
                def arm():
                    self.fake.observe_error = UiaError("UIA_TIMEOUT", "超时")
                    return segment(action, CLICK)
                self.start(arm)
                task = self.failed("OBSERVATION_TIMEOUT")
                self.assertEqual(task["current_step"], 1)
                self.assertFalse(task["can_recover"])
                self.assertIsNone(task["checkpoint"])
                self.assertNotIn("click", self.fake.kinds())

    def test_later_pre_input_timeout_is_recoverable_without_replaying_launch(self):
        def arm():
            self.fake.observe_error = UiaError("UIA_TIMEOUT", "超时")
            return segment(CLICK)
        self.start(segment(NOTEPAD, more=True), arm, segment(CLICK))
        failed = self.failed("OBSERVATION_TIMEOUT")
        self.assertTrue(failed["can_recover"])
        self.assertEqual(self.fake.kinds(), ["launch"])
        self.fake.observe_error = None
        self.plane.recover_task(self.tid, failed["version"])
        self.assertEqual(self.result("completed")["verification"], "unverified")
        self.assertEqual(self.fake.kinds(), ["launch", "move", "click"])

    def test_honest_non_semantic_results_and_wait_timing(self):
        self.start(segment({"type": "press_key", "key": "TAB"},
                           {"type": "scroll", "direction": "down", "amount": 1}, WAIT))
        task = self.result("completed")
        self.assertEqual(task["verification"], "unverified")
        self.assertEqual(self.fake.observe_calls, 4)
        self.assertTrue(all(s["verification"] == "unverified" for s in task["plan"]))
        self.start(segment(dict(WAIT, amount=1)))
        self.assertEqual(self.result("completed")["verification"], "verified")
