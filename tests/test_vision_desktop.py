import json
import secrets
import time
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from handrail.companion import Companion
from handrail.domain import AppError
from handrail.drivers.windows_vision import WindowVision
from handrail.drivers.windows_apps import registrations, InputError
from handrail.drivers.desktop_stream import DesktopStream
from handrail.workflows import parse_workflow
from handrail.runtime import ControlPlane
from handrail.server import ServerThread
from handrail.storage import Repository
from tests.helpers import http_request, wait_for
from tests.test_replanning import LaunchBackend, segment
from tests.test_windows_input import make_driver


class VisionTests(unittest.TestCase):
    def test_registration_verifies_path_and_file_before_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "editor.exe"
            path.write_bytes(b"original")
            for item in ("bad", "a=editor.exe", "notepad=" + str(path), "a=" + str(path) + " --args"):
                with self.assertRaises(ValueError):
                    registrations([item], [])
            editor = registrations(["editor=" + str(path)], [])["editor"]
            path.write_bytes(b"changed")
            with self.assertRaises(InputError):
                editor.activate(threading.Event())

    def test_validate_whole_workflow(self):
        for goal in ("打开editor并点击“确定”然后打开browser", "打开editor然后打开other",
                     "打开editor并点击“确定”然后执行指令", "打开editor并输入“a”然后打开editor"):
            with self.assertRaises(AppError):
                parse_workflow(goal, ["editor", "browser"])
        self.assertEqual(parse_workflow("打开editor并输入“然后打开browser”", ["editor"])[-1][-1],
                         "然后打开browser")

    def setUp(self):
        self.frame = dict(hwnd=123, pid=1, process="notepad.exe", root={"runtime_id": "stable"},
                          elements=[], title="Notes")
        self.inspect = patch("handrail.drivers.windows_vision.observe_foreground", return_value=self.frame).start()
        self.run = patch("handrail.drivers.windows_vision.subprocess.run",
                         return_value=Mock(stdout=b'{"text":"private OCR","status":"ok","jpeg":"jpeg"}')).start()
        self.addCleanup(patch.stopall)
        self.vision = WindowVision(["Notepad.exe"], ["1,2,300,40"], context=True, helper=Path(__file__))

    def test_denied_before_capture(self):
        for changes in ({"truncated": True}, {"elements": [{"is_password": True}]},
                        {"root": {}}, {"process": "unknown.exe"}, {"pid": 0}):
            self.inspect.return_value = {**self.frame, **changes}
            with self.assertRaises(AppError):
                self.vision.capture()
        self.run.assert_not_called()

    def test_mask_and_identity(self):
        with self.assertRaises(AppError) as error:
            self.vision.capture(expected=dict(self.frame, title="Other document"))
        self.assertEqual(error.exception.code, "TARGET_WINDOW_CHANGED")
        self.run.assert_not_called()
        result = self.vision.capture()
        self.assertEqual(result["app"], "notepad.exe")
        self.assertEqual(self.run.call_args.args[0][-6:], ["ocr", "preview", "1", "2", "300", "40"])
        for bad in ("1,2,0,1", "-1,0,1,2", "1,2,3", "1,2,3,x"):
            with self.assertRaises(ValueError):
                WindowVision(["notepad.exe"], [bad], helper=Path(__file__))
        self.inspect.side_effect = [self.frame, dict(self.frame, pid=42)]
        with self.assertRaises(AppError) as error:
            self.vision.capture()
        self.assertEqual(error.exception.code, "TARGET_WINDOW_CHANGED")

    def test_api_opt_in(self):
        plane = ControlPlane(Repository(":memory:"))
        server = ServerThread(plane).start()
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        self.addCleanup(server.stop)
        def post(data):
            return http_request(server.port, "POST", "/api/v1/capture", body=data)
        data = {"confirm": True, "ocr": True}
        self.assertEqual(post(data)[0], 404)
        plane.vision = self.vision
        self.assertEqual(post({"ocr": True})[0], 422)
        status, headers, body = post(data)
        self.assertEqual((status, headers["cache-control"], body["text"]), (200, "no-store", "private OCR"))
        self.assertEqual(plane.list_tasks(), [])

    @patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
    def test_ocr_context_never_enters_raw_audit(self):
        driver, _ = make_driver(LaunchBackend(hwnd=123, pid=1, process="notepad.exe", title="Notes"))
        plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        plane.vision = self.vision
        planner = Mock()
        planner.plan.return_value = segment({"type": "wait", "amount": 1})
        plane._provider_locked = lambda _: planner
        tid = plane.create_task(goal="检查窗口", mode="dry_run", provider_id="openai")["id"]
        task = wait_for(plane, tid, {"completed", "failed"})
        self.assertEqual(task["status"], "completed", task["error_message"])
        self.assertEqual(planner.plan.call_args.args[1].state["ocr_text"], "private OCR")
        self.assertNotIn("private OCR", json.dumps(plane.export_task(tid)))
        self.assertEqual(self.run.call_args.args[0][-5], "skip")


@patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.driver, self.fake = make_driver(LaunchBackend(), allowed_apps=("notepad", "charmap"))
        self.plane = ControlPlane(Repository(":memory:"), driver=self.driver)
        self.plane.vision = Mock(apps=["notepad.exe"])
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.bridge = Companion(self.plane, "https://pc", "a" * 64, desktop=True)
        self.addCleanup(self.bridge.close)
        self.device = ""
        ticket = self.bridge.admin("pair", {})["qr"]["ticket"]
        self.device = self.call("claim", ticket=ticket, name="Android")["device"]["id"]

    def call(self, op, **data):
        return self.bridge.message("b" * 64, dict(instance=self.bridge.instance, op=op,
            device_id=self.device, nonce=secrets.token_hex(16), issued_at=int(time.time()), **data))

    def grant(self, *scopes):
        self.bridge.admin("confirm", dict(id=self.device, scopes=list(scopes)))

    def submit(self, goal="打开记事本并输入“hello”", target="desktop"):
        return self.call("submit", goal=goal, target=target, mode="act",
                         idempotency_key=secrets.token_hex(16))["task"]["id"]

    def approve(self, tid):
        task = wait_for(self.plane, tid, {"waiting_approval", "failed"})
        self.assertEqual(task["status"], "waiting_approval", task["error_message"])
        pending = task["pending_approval"]
        self.assertEqual(pending["rule_id"], "approval.mobile_desktop")
        self.call("approve_once", task_id=tid, expected_version=task["version"],
                  action_hash=pending["action_hash"], step_seq=pending["step_seq"])

    def test_real_driver_default_deny_and_sandbox_isolation(self):
        with self.assertRaises(ValueError):
            Companion(self.plane, "https://pc", "a" * 64)
        with self.assertRaises(AppError):
            self.grant("desktop_control")
        self.grant("control_task", "approve_action")
        with self.assertRaises(AppError):
            self.submit()
        with self.assertRaises(AppError):
            self.call("preview", confirm=True)
        tid = self.submit("计算 3 + 4", "sandbox")
        done = wait_for(self.plane, tid, {"completed", "failed"})
        self.assertEqual((done["driver_id"], done["verification"]), ("sandbox", "verified"))
        self.assertFalse(self.fake.calls)

    def test_only_whitelisted_chain_after_approvals(self):
        self.grant("desktop_control", "control_task", "approve_action")
        for bad in ("打开画图", "打开记事本然后执行脚本", "打开记事本然后打开记事本", "打开记事本输入“a\nb”"):
            with self.assertRaises(AppError):
                self.submit(bad)
        self.assertFalse(self.plane.list_tasks())
        self.fake.read_values = ["", "hello"]
        tid = self.submit("打开字符映射表，然后打开记事本并输入“hello”")
        self.assertFalse(self.fake.calls)
        for _ in range(3):
            self.approve(tid)
        done = wait_for(self.plane, tid, {"completed", "failed"})
        self.assertEqual((done["status"], done["verification"]), ("completed", "verified"), done["error_message"])
        self.assertEqual(self.fake.kinds().count("launch"), 2)
        self.assertEqual(self.fake.unicode_sent, 5)
        self.assertTrue(all(step["approval"]["consumed"] for step in done["plan"]))
        public = self.call("detail", task_id=tid)["task"]
        self.assertNotIn("checkpoint", public)
        self.assertNotIn("segment_app", public)
        self.assertNotIn("source_app", public["plan"][0])

    def test_preview_only_needs_confirmation_is_rate_limited_and_cannot_act(self):
        self.grant("view_screen_preview")
        self.assertEqual(self.call("status")["desktop_apps"], [])
        self.plane.vision.capture.return_value = {"jpeg": "first"}
        with self.assertRaises(AppError):
            self.call("preview", confirm=False)
        self.assertEqual(self.call("preview", confirm=True)["jpeg"], "first")
        with self.assertRaises(AppError) as error:
            self.call("preview", confirm=True)
        self.assertEqual(error.exception.code, "RATE_LIMITED")
        self.plane.vision.capture.assert_called_once()
        with self.assertRaises(AppError):
            self.submit()
        self.assertFalse(self.fake.calls)

    def test_revoke_during_capture_drops_frame_and_stops_task(self):
        self.grant("desktop_control", "control_task", "view_screen_preview")
        tid = self.submit()
        wait_for(self.plane, tid, {"waiting_approval"})
        def capture():
            self.bridge.admin("revoke", {"id": self.device})
            return {"jpeg": "private"}
        self.plane.vision.capture.side_effect = capture
        with self.assertRaises(AppError) as error:
            self.call("preview", confirm=True)
        self.assertEqual(error.exception.code, "DEVICE_REVOKED")
        self.assertEqual(self.plane.get_task(tid)["status"], "stopped")
        self.assertFalse(self.fake.calls)

    def test_stream_is_separate_and_emergency_stop_ends_it(self):
        self.plane.stream = DesktopStream(launch=Mock())
        self.grant("control_task", "desktop_control", "view_screen_preview")
        with self.assertRaises(AppError):
            self.call("stream_start", confirm=True)
        self.plane.stream.launch.assert_not_called()
        stream = self.plane.stream
        stream.owner = self.device
        stream.process = proc = Mock()
        proc.poll.return_value = None
        stream.latest = {"jpeg": "private"}
        self.plane.emergency_stop()
        proc.terminate.assert_called_once()
        self.assertIsNone(stream.latest)

    def test_stream_lease_and_device_binding(self):
        stream = self.plane.stream = DesktopStream(launch=Mock())
        self.grant("view_desktop_stream")
        with self.assertRaises(AppError):
            self.call("stream_start", confirm=False)
        stream.owner, stream.token = self.device, "token"
        stream.process = proc = Mock()
        proc.poll.return_value = None
        stream.sent = None
        stream.last = time.monotonic()
        stream.deadline = stream.last + 60
        stream.latest = {"seq": 1, "jpeg": "private"}
        stream.sequence = 1
        with self.assertRaises(AppError):
            stream.pull("other", "token", 0)
        self.assertEqual(self.call("stream_frame", stream="token")["jpeg"], "private")
        with self.assertRaises(AppError):
            self.call("stream_frame", stream="token")
        stream.last -= 7
        self.call("status")
        self.assertIsNone(stream.owner)
        proc.terminate.assert_called_once()

    def test_named_field_and_unique_button(self):
        self.driver.registered["editor"] = Mock(hwnd=None)
        self.driver.registered["editor"].activate.side_effect = lambda _: self.fake.launch("editor")
        self.driver.allowed_apps += ("editor",)
        self.driver.app_names["editor"] = "editor.exe"
        self.grant("control_task", "desktop_control", "approve_action")
        self.fake.read_values = ["", "hello"]
        tid = self.submit("打开editor并向“edit1”输入“hello”")
        self.approve(tid)
        self.approve(tid)
        self.assertEqual(wait_for(self.plane, tid, {"completed", "failed"})["verification"], "verified")
        tid = self.submit("打开editor并点击“确定”")
        self.approve(tid)
        self.approve(tid)
        task = wait_for(self.plane, tid, {"completed", "failed"})
        self.assertEqual((task["status"], task["verification"]), ("completed", "unverified"))
        self.fake.elements.append(dict(self.fake.elements[1], id="other"))
        tid = self.submit("打开editor并点击“确定”")
        self.approve(tid)
        self.assertEqual(wait_for(self.plane, tid, {"failed"})["error_code"], "ELEMENT_AMBIGUOUS")

    def test_heartbeat_expiry_prevents_approval(self):
        self.grant("desktop_control", "control_task", "approve_action")
        tid = self.submit()
        wait_for(self.plane, tid, {"waiting_approval"})
        self.bridge.devices[self.device].last_activity -= 16
        self.call("status")
        self.assertEqual(self.plane.get_task(tid)["status"], "stopped")
        self.assertFalse(self.fake.calls)

    def test_live_input_interrupted_by_disconnect(self):
        self.grant("desktop_control", "control_task", "approve_action")
        self.fake.on_unicode = lambda index: self.call("disconnect") if index == 0 else None
        tid = self.submit()
        self.approve(tid)
        self.approve(tid)
        wait_for(self.plane, tid, {"stopped"})
        self.assertEqual(self.fake.unicode_sent, 1)
