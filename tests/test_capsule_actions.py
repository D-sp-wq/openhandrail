import os
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from handrail.domain import Action, AppError, Plan, PlanStep
from handrail.drivers.capsule_input import CapsuleInputDriver
from handrail.runtime import ControlPlane
from handrail.server import ServerThread
from handrail.storage import Repository
from tests.helpers import approve, http_request, new_plane, wait_for, wait_until
from tests.test_windows_input import FakeBackend


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        task = self.plane.create_task(goal="给团队发送消息：明天开会")
        self.pending = wait_for(self.plane, task["id"], {"waiting_approval"})
        self.stopped = self.plane.stop_task(task["id"])
        wait_until(lambda: task["id"] not in self.plane._sessions)

    def revise(self, goal="给团队发送消息：改到周五"):
        return self.plane.revise_task(self.stopped["id"], goal=goal, expected_version=self.stopped["version"])

    def test_revision_keeps_verified_history_but_reapproves_delivery(self):
        revised = self.revise()
        task = wait_for(self.plane, revised["id"], {"waiting_approval", "failed"})
        self.assertEqual(task["status"], "waiting_approval", task.get("error_message"))
        self.assertNotEqual(task["id"], self.stopped["id"])
        self.assertEqual(len(task["revision"]["verified_steps"]), 2)
        self.assertTrue(all("approval" not in s for s in task["revision"]["verified_steps"]))
        self.assertEqual([s["action"]["type"] for s in task["plan"]], ["type_text", "click_element"])
        self.assertNotEqual(self.pending["pending_approval"]["action_hash"], task["pending_approval"]["action_hash"])
        with self.assertRaises(AppError):
            approve(self.plane, self.pending)
        with self.assertRaises(AppError):
            self.revise()
        approve(self.plane, task)
        wait_for(self.plane, task["id"], {"completed"})
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], ["改到周五"])
        self.assertEqual(self.plane.get_task(self.stopped["id"])["status"], "stopped")

    def test_revise_route_validates_goal_version_and_fixed_provider(self):
        server = ServerThread(self.plane).start()
        self.addCleanup(server.stop)
        path = f"/api/v1/tasks/{self.stopped['id']}/revise"
        version = self.stopped["version"]
        body = {"goal": "用计算器计算 2+3", "expected_version": version}
        for data, status in [({"goal": "test"}, 422), ({**body, "expected_version": True}, 422),
                             ({**body, "provider_id": "other"}, 422), ({**body, "expected_version": version - 1}, 409),
                             ({**body, "goal": ""}, 422), (body, 201), (body, 409)]:
            self.assertEqual(http_request(server.port, "POST", path, body=data)[0], status)

    def test_checkpoint_tamper_and_intervening_task_rejected(self):
        self.stopped["plan"][0]["action"]["app"] = "files"
        self.plane.repo.save_task(self.stopped)
        with self.assertRaises(AppError) as caught:
            self.revise()
        self.assertEqual(caught.exception.code, "REVISION_UNVERIFIED")
        self.plane.create_task(goal="计算 1+1")
        with self.assertRaises(AppError) as caught:
            self.revise()
        self.assertEqual(caught.exception.code, "REVISION_STALE")

    def test_interrupt_running_wait_and_change_goal(self):
        plan = Plan("等待", (PlanStep("等待", Action.from_dict({"type": "wait", "amount": 5})),))
        with patch("handrail.providers.DemoProvider.plan", return_value=plan):
            task = self.plane.create_task(goal="等待")
            wait_until(lambda: any(s["state"] == "running" for s in self.plane.get_task(task["id"])["plan"]))
            self.stopped = self.plane.stop_task(task["id"])
        wait_until(lambda: task["id"] not in self.plane._sessions)
        self.stopped = self.plane.get_task(task["id"])
        revised = self.revise("用计算器计算 2+3")
        self.assertEqual(revised["revision"]["verified_steps"], [])
        wait_for(self.plane, revised["id"], {"completed"})


class CapsuleTests(unittest.TestCase):
    def setUp(self):
        windows = patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
        windows.start()
        self.addCleanup(windows.stop)
        self.backend = FakeBackend(process="notepad.exe")
        self.borders = []
        self.driver = CapsuleInputDriver(backend=self.backend, allowed_apps=("notepad",),
                                         show_border=self.borders.append, type_delay=0, settle_delay=0, readback_wait=0)
        self.plane = ControlPlane(Repository(":memory:"), driver=self.driver)
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)

    def task(self, goal, mode="act"):
        task = self.plane.create_task(goal=goal, mode=mode)
        return wait_for(self.plane, task["id"], {"completed", "waiting_approval", "failed"})

    def test_guide_and_dry_run_never_dispatch(self):
        for mode in ("guide", "dry_run"):
            task = self.task("高亮“确定”", mode)
            self.assertEqual(task["status"], "completed", task.get("error_message"))
            self.assertEqual(self.borders[-1], {"x": 100, "y": 200, "width": 100, "height": 30})
        self.backend.hwnd += 1
        wait_until(lambda: self.borders[-1] is None)
        self.assertEqual(self.backend.calls, [])

    def test_no_selection_on_mask_or_wrong_app(self):
        self.backend.process = "other.exe"
        self.assertEqual(self.task("高亮“确定”", "guide")["error_code"], "APP_NOT_ALLOWED")
        self.backend.process = "notepad.exe"
        self.plane.update_privacy_mask(rules=[{"pattern": "notepad.exe", "mode": "mask_all"}])
        self.assertEqual(self.task("高亮“确定”", "guide")["error_code"], "APP_NOT_ALLOWED")
        with self.assertRaises(AppError):
            self.plane.create_task(goal="打开记事本")
        self.assertEqual(self.backend.observe_calls, 0)
        self.assertFalse(any(self.borders))

    def test_normalized_point_is_only_an_annotation(self):
        for mode in ("dry_run", "guide"):
            task = self.task("高亮坐标(0.5,0.5)", mode)
            self.assertEqual(task["status"], "completed", task.get("error_message"))
            self.assertEqual(task["plan"], [])
            self.assertIn("未点击", task["result_summary"])
            self.assertEqual(self.borders[-1], {"x": 584, "y": 346, "width": 33, "height": 33})
        with self.assertRaises(AppError):
            self.plane.create_task(goal="高亮坐标(0.5,0.5)")
        with self.assertRaises(AppError):
            self.plane.create_task(goal="高亮坐标(1.01,0)", mode="guide")
        self.backend.client = None
        self.assertEqual(self.task("高亮坐标(0,0)", "guide")["error_code"], "GUIDE_TARGET_CHANGED")
        self.assertFalse(self.backend.calls)

    def test_ambiguous_password_and_prohibited_goal(self):
        self.assertEqual(self.task("高亮“pwd”", "guide")["error_code"], "ELEMENT_AMBIGUOUS")
        self.backend.elements.append(dict(self.backend.elements[0], id="dup"))
        self.assertEqual(self.task("在当前记事本输入“hi”")["error_code"], "ELEMENT_AMBIGUOUS")
        for goal in ("高亮“确定”", "打开画图", "执行任意命令"):
            with self.assertRaises(AppError):
                self.plane.create_task(goal=goal)
        with self.assertRaises(AppError):
            self.plane.create_task(goal="打开记事本", provider_id="openai")
        self.assertFalse(self.backend.calls)

    def test_launch_requires_approval_and_skips_reading_previous_window(self):
        self.backend.process = "electron.exe"
        pending = self.task("打开记事本并输入“test”")
        self.assertEqual(pending["pending_approval"]["rule_id"], "approval.capsule_launch")
        self.assertEqual(self.backend.observe_calls, 0)
        self.assertFalse(self.backend.calls)

        def launch(alias):
            self.assertEqual(alias, "notepad")
            self.backend.hwnd += 1
            self.backend.pid += 1
            self.backend.process = "notepad.exe"
            return Mock(pid=self.backend.pid, poll=lambda: None)

        self.backend.launch = launch
        approve(self.plane, pending)
        step = wait_for(self.plane, pending["id"], {"waiting_approval", "failed"})
        self.assertEqual(step["status"], "waiting_approval", step.get("error_message"))
        self.assertEqual(step["pending_approval"]["rule_id"], "approval.capsule_input")
        self.assertFalse(self.backend.calls)
        stopped = self.plane.stop_task(step["id"])
        wait_until(lambda: step["id"] not in self.plane._sessions)
        revised = self.plane.revise_task(step["id"], goal="在当前记事本输入“new”", expected_version=stopped["version"])
        fresh = wait_for(self.plane, revised["id"], {"waiting_approval", "failed"})
        self.assertEqual(fresh["pending_approval"]["action"]["text"], "new")
        self.assertEqual(len(fresh["revision"]["verified_steps"]), 1)
        self.assertFalse(self.backend.calls)

    def test_obstruction_after_pointer_move_aborts_before_click(self):
        pending = self.task("在当前记事本输入“hello”")
        with patch("handrail.drivers.capsule_input.owns_point", side_effect=[True, False]):
            approve(self.plane, pending)
            result = wait_for(self.plane, pending["id"], {"failed"})
        self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
        self.assertEqual(len(self.backend.calls), 1)
        self.assertEqual(self.backend.unicode_sent, 0)

    def test_interrupted_typing_requires_manual_review_and_fresh_approval(self):
        pending = self.task("在当前记事本输入“hello”")
        task_id = pending["id"]
        self.backend.on_unicode = lambda index: self.plane.stop_task(task_id) if index == 1 else None
        with patch("handrail.drivers.capsule_input.owns_point", return_value=True):
            approve(self.plane, pending)
            wait_for(self.plane, task_id, {"stopped"})
            wait_until(lambda: task_id not in self.plane._sessions)
        stopped = self.plane.get_task(task_id)
        self.assertEqual(self.backend.unicode_sent, 2)
        self.assertIn("2/5", stopped["result_summary"])
        self.assertTrue(stopped["revision_review_required"])
        goal = "在当前记事本输入“llo!”"
        for text, review in [(goal, False), (goal, "yes"), (pending["goal"], True), ("打开记事本", True)]:
            with self.assertRaises(AppError):
                self.plane.revise_task(task_id, goal=text, expected_version=stopped["version"], reviewed_input=review)
        revised = self.plane.revise_task(task_id, goal=goal, expected_version=stopped["version"], reviewed_input=True)
        self.assertEqual(revised["revision"]["verified_steps"], [])
        fresh = wait_for(self.plane, revised["id"], {"waiting_approval"})
        self.assertEqual(fresh["pending_approval"]["action"]["text"], "llo!")
        self.assertEqual(self.backend.unicode_sent, 2)

    def test_input_after_approval_and_verified_readback(self):
        self.backend.read_values = ["", "hello"]
        pending = self.task("在当前记事本输入“hello”")
        self.assertEqual(pending["pending_approval"]["rule_id"], "approval.capsule_input")
        self.assertFalse(self.backend.calls)
        with patch("handrail.drivers.capsule_input.owns_point", return_value=True):
            approve(self.plane, pending)
            result = wait_for(self.plane, pending["id"], {"completed", "failed"})
        self.assertEqual(result["verification"], "verified", result)
        self.assertEqual(self.backend.unicode_sent, 5)

    def test_obstruction_or_target_change_aborts(self):
        for changed in (False, True):
            pending = self.task("在当前记事本输入“hello”")
            if changed:
                self.backend.hwnd += 1
            with patch("handrail.drivers.capsule_input.owns_point", return_value=False):
                approve(self.plane, pending)
                result = wait_for(self.plane, pending["id"], {"failed"})
                self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
            self.assertFalse(self.backend.calls)

    def test_document_switch_inside_same_window_aborts(self):
        pending = self.task("在当前记事本输入“hello”")
        self.backend.title = "另一篇文章 - 记事本"
        with patch("handrail.drivers.capsule_input.owns_point", return_value=True):
            approve(self.plane, pending)
            result = wait_for(self.plane, pending["id"], {"failed"})
        self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
        self.assertFalse(self.backend.calls)


class CapsuleMultiAppTests(unittest.TestCase):
    """Every launch creates a separate fake process and foreground window."""

    def setUp(self):
        windows = patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
        windows.start()
        self.addCleanup(windows.stop)
        hit_test = patch("handrail.drivers.capsule_input.owns_point", return_value=True)
        hit_test.start()
        self.addCleanup(hit_test.stop)
        self.backend = FakeBackend(process="electron.exe", title="OpenHandrail")
        self.backend.launch = self.launch
        self.launches = []
        driver = CapsuleInputDriver(backend=self.backend, allowed_apps=("mspaint", "notepad"),
                                    show_border=lambda box: None, type_delay=0, settle_delay=0, readback_wait=0)
        self.plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.task_id = self.plane.create_task(goal="打开画图然后打开记事本并输入“会议记录”")["id"]

    def launch(self, alias):
        self.backend.pid += 1
        self.backend.hwnd += 1
        self.backend.process = alias + ".exe"
        self.backend.title = {"mspaint": "画图", "notepad": "记事本"}[alias]
        self.launches.append(alias)
        return Mock(pid=self.backend.pid, poll=lambda: None)

    def pending(self, step):
        task = wait_for(self.plane, self.task_id, {"waiting_approval", "failed", "completed"})
        self.assertEqual(task["status"], "waiting_approval", task.get("error_message"))
        approval = task["pending_approval"]
        self.assertEqual(approval["step_seq"], step)
        self.assertEqual(approval["rule_id"], "approval.capsule_launch" if step < 2 else "approval.capsule_input")
        self.assertEqual(self.launches, ["mspaint", "notepad"][:step])
        self.assertEqual(self.backend.process, ("electron.exe", "mspaint.exe", "notepad.exe")[step])
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.backend.read_value_calls, [])
        return task

    def open_both(self):
        paint = self.pending(0)
        self.assertEqual(self.backend.observe_calls, 0)
        self.assertEqual(paint["pending_approval"]["action"]["app"], "mspaint")
        approve(self.plane, paint)
        notes = self.pending(1)
        self.assertEqual(notes["pending_approval"]["action"]["app"], "notepad")
        approve(self.plane, notes)
        typing = self.pending(2)
        self.assertEqual(typing["pending_approval"]["action"]["text"], "会议记录")
        self.assertEqual([s["source_app"] for s in typing["plan"]], ["desktop-launch", "mspaint.exe", "notepad.exe"])
        return typing

    def test_three_distinct_approvals_and_readback(self):
        typing = self.open_both()
        self.backend.read_values = ["", "会议记录"]
        approve(self.plane, typing)
        result = wait_for(self.plane, self.task_id, {"completed", "failed"})
        self.assertEqual(result["verification"], "verified", result.get("error_message"))
        self.assertEqual(result["checkpoint"]["verified_steps"], 3)
        self.assertTrue(all(s["approval"]["consumed"] for s in result["plan"]))
        self.assertEqual(len({s["approval"]["action_hash"] for s in result["plan"]}), 3)
        self.assertEqual(len(self.backend.read_value_calls), 2)
        self.assertEqual("".join(chr(call[1]) for call in self.backend.calls if call[0] == "unicode"), "会议记录")

    def test_foreground_switch_before_second_launch_prevents_launch(self):
        approve(self.plane, self.pending(0))
        notes = self.pending(1)
        self.backend.hwnd += 1
        approve(self.plane, notes)
        result = wait_for(self.plane, self.task_id, {"failed"})
        self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
        self.assertEqual(self.launches, ["mspaint"])
        self.assertFalse(self.backend.calls)

    def test_focus_loss_after_first_key_prevents_remaining_input(self):
        typing = self.open_both()
        self.backend.on_unicode = lambda index: setattr(self.backend, "focused", lambda: self.backend.elements[1])
        approve(self.plane, typing)
        result = wait_for(self.plane, self.task_id, {"failed"})
        self.assertEqual(result["error_code"], "FOCUS_CHANGED")
        self.assertEqual(self.backend.unicode_sent, 1)
        self.assertEqual(result["checkpoint"]["verified_steps"], 2)

    def test_document_switch_during_input_aborts_remaining_text(self):
        typing = self.open_both()
        self.backend.on_unicode = lambda _: setattr(self.backend, "title", "另一个文档 - 记事本")
        approve(self.plane, typing)
        result = wait_for(self.plane, self.task_id, {"failed"})
        self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
        self.assertEqual(self.backend.unicode_sent, 1)

    def test_unsaved_marker_is_not_a_tab_switch(self):
        typing = self.open_both()
        self.backend.on_unicode = lambda _: setattr(self.backend, "title", "*记事本")
        self.backend.read_values = ["", "会议记录"]
        approve(self.plane, typing)
        result = wait_for(self.plane, self.task_id, {"completed", "failed"})
        self.assertEqual(result["verification"], "verified")

    def test_revision_does_not_relaunch_or_reuse_pending_input_approval(self):
        old = self.open_both()
        stopped = self.plane.stop_task(self.task_id)
        wait_until(lambda: self.task_id not in self.plane._sessions)
        revised = self.plane.revise_task(self.task_id, goal="在当前记事本输入“新议程”",
                                         expected_version=stopped["version"])
        fresh = wait_for(self.plane, revised["id"], {"waiting_approval", "failed"})
        self.assertEqual(fresh["status"], "waiting_approval", fresh.get("error_message"))
        self.assertEqual([s["action"]["app"] for s in fresh["revision"]["verified_steps"]], ["mspaint", "notepad"])
        self.assertEqual(fresh["pending_approval"]["action"]["text"], "新议程")
        with self.assertRaises(AppError) as stale:
            approve(self.plane, old)
        self.assertEqual(stale.exception.code, "NO_PENDING_APPROVAL")
        with self.assertRaises(AppError) as mismatch:
            self.plane.resolve_approval(fresh["id"], step_seq=0, decision="approve_once",
                                        action_hash_value=old["pending_approval"]["action_hash"])
        self.assertEqual(mismatch.exception.code, "ACTION_HASH_MISMATCH")
        self.assertFalse(self.backend.calls)
        self.backend.read_values = ["", "新议程"]
        approve(self.plane, fresh)
        result = wait_for(self.plane, fresh["id"], {"completed", "failed"})
        self.assertEqual(result["verification"], "verified", result.get("error_message"))
        self.assertEqual(self.launches, ["mspaint", "notepad"])
        self.assertEqual(self.backend.unicode_sent, 3)


@unittest.skipUnless(sys.platform == "win32" and os.getenv("OPENHANDRAIL_TEST_INPUT") == "1",
                     "Interactive test in an isolated Win32 fixture only")
class LiveCapsuleTests(unittest.TestCase):
    def test_guide_and_approved_input(self):
        from tests.win32_input_fixture import InputFixtureWindow, user32
        from handrail.drivers.windows_input import Win32InputBackend

        window = InputFixtureWindow().start()
        self.addCleanup(window.close)
        if not window.bring_to_front():
            self.skipTest("No foreground lock")

        # Stand in only for the app name. Refuse to run against any other HWND or PID.
        class FixtureBackend(Win32InputBackend):
            sent = threading.Event()

            def send_unicode(self, unit):
                self.pin(super().foreground())
                super().send_unicode(unit)
                self.sent.set()

            def pin(self, info):
                if info["hwnd"] != window.hwnd or info["pid"] != os.getpid():
                    raise AppError("WRONG_FIXTURE", "Fixture lost focus.")
                return dict(info, process="notepad.exe")

            def foreground(self):
                return self.pin(super().foreground())

            def observe(self, *args):
                return self.pin(super().observe(*args))

        boxes = []
        backend = FixtureBackend()
        driver = CapsuleInputDriver(backend=backend, allowed_apps=("notepad",), show_border=boxes.append)
        plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        guide = plane.create_task(goal="高亮“编辑区”", mode="guide")
        result = wait_for(plane, guide["id"], {"completed", "failed"})
        self.assertTrue(boxes[-1], result)
        self.assertEqual(window.text(), "")
        task = plane.create_task(goal="在当前记事本输入“Capsule”")
        pending = wait_for(plane, task["id"], {"waiting_approval", "failed"})
        self.assertEqual(pending["status"], "waiting_approval", pending)
        self.assertEqual(window.text(), "")
        approve(plane, pending)
        result = wait_for(plane, task["id"], {"completed", "failed"})
        self.assertEqual(result["verification"], "verified", result)
        self.assertEqual(window.text(), "Capsule")

        # Measure Stop through worker termination, including the time to leave
        # the current keystroke. No physical hotkey or microphone in this test.
        # Avoid Windows interpreting consecutive automated approvals as a
        # double click selecting the previous word in the fixture.
        time.sleep(user32.GetDoubleClickTime() / 1000 + 0.05)
        backend.sent.clear()
        driver.type_delay = 0.04
        task = plane.create_task(goal="在当前记事本输入“interrupt this typing”")
        pending = wait_for(plane, task["id"], {"waiting_approval", "failed"})
        approve(plane, pending)
        self.assertTrue(backend.sent.wait(5))
        started = time.monotonic()
        plane.stop_task(task["id"])
        wait_until(lambda: task["id"] not in plane._sessions)
        latency = (time.monotonic() - started) * 1000
        print(f"capsule Stop to worker exit: {latency:.1f} ms")
        self.assertLess(latency, 500)
        self.assertTrue(plane.get_task(task["id"])["revision_review_required"])
        self.assertEqual(len(window.text()), len("Capsule") + 1)
