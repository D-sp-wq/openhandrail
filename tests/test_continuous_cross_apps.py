"""Exercise the real provider/approval loop with two simulated Windows apps."""

import json
import unittest
from unittest.mock import Mock, patch

from handrail.domain import AppError
from handrail.drivers.capsule_input import CapsuleInputDriver
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.helpers import MockProviderServer, approve, wait_for, wait_until
from tests.test_coordinate_action import FrameVision, JPEG_A, JPEG_B, frame_result
from tests.test_windows_input import FakeBackend, sample_elements


class ContinuousCrossAppTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True))
        self.enterContext(patch("handrail.drivers.capsule_input.owns_point", return_value=True))
        self.backend = FakeBackend(elements=sample_elements()[:1])
        self.source = self.backend.hwnd
        self.pin = Mock(hwnd=self.source + 1, pid=self.backend.pid + 1)
        self.pin.name = "editor.exe"
        self.pin.poll.return_value = None
        self.pin.activate.side_effect = self.activate
        self.backend.read_values = ["", "甲", "", "乙"]
        self.typed = []
        self.backend.on_unicode = lambda _: self.typed.append((self.backend.hwnd, self.backend.calls[-1][1]))
        driver = CapsuleInputDriver(backend=self.backend, allowed_apps=("notepad", "mspaint"),
                                    registered={"editor": self.pin}, show_border=lambda _: None,
                                    type_delay=0, settle_delay=0, readback_wait=0, observe_timeout=0.1)
        self.plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        # The initial capture and approval recheck must agree for each action.
        self.vision = self.plane.vision = FrameVision(
            [frame_result(jpeg) for jpeg in (JPEG_A, JPEG_A, JPEG_B, JPEG_B, JPEG_A, JPEG_A)],
            apps=("notepad.exe", "editor.exe", "mspaint.exe"),
        )
        self.actions = [
            {"type": "type_text", "element_id": "uia-0", "text": "甲"},
            {"type": "open_app", "app": "editor"},
            {"type": "type_text", "element_id": "editor-field", "text": "乙"},
        ]
        self.model = self.enterContext(MockProviderServer(self.propose))
        provider = "openai-compatible"
        info = self.plane.configure_provider(provider, model="local-test", base_url=self.model.base_url)
        self.params = dict(goal="先在记事本输入甲，再切到 editor 输入乙", provider_id=provider,
                           vision_revision=info["config"]["revision"], vision_apps=["notepad", "editor"])

    def activate(self, cancel):
        self.backend.hwnd, self.backend.pid = self.pin.hwnd, self.pin.pid
        self.backend.process, self.backend.title = self.pin.name, "Editor"
        self.backend.elements = [dict(sample_elements()[0], id="editor-field", name="正文")]
        return self.pin

    def propose(self, request):
        index = len(self.model.requests) - 1
        steps = [{"title": "下一步", "action": self.actions[index]}] if index < len(self.actions) else []
        plan = {"summary": "下一步", "steps": steps, "replan": index + 1 < len(self.actions)}
        body = {"choices": [{"message": {"content": json.dumps(plan)}}]}
        return 200, {"Content-Type": "application/json"}, json.dumps(body).encode()

    def settled(self, task, status):
        result = wait_for(self.plane, task["id"], {"waiting_approval", "completed", "failed", "stopped"})
        wait_until(lambda: task["id"] not in self.plane._sessions)
        self.assertEqual(result["status"], status, result.get("error_message"))
        return result

    def pending(self, previous=None):
        task = self.plane.create_task(**self.params) if previous is None else approve(self.plane, previous)
        result = self.settled(task, "waiting_approval")
        index = result["current_step"]
        approval = result["pending_approval"]
        self.assertEqual(approval["step_seq"], index)
        self.assertEqual(approval["rule_id"], "approval.capsule_vision")
        self.assertEqual(approval["action"]["type"], self.actions[index]["type"])
        self.assertEqual(result["vision_rounds"], index + 1)
        self.assertEqual(len(self.model.requests), index + 1)
        preview = self.plane.approval_preview(result["id"])
        self.assertEqual(preview["action_hash"], approval["action_hash"])
        text, image = self.model.requests[index]["body"]["messages"][1]["content"]
        self.assertTrue(image["image_url"]["url"].endswith(preview["jpeg"]))
        observation = json.loads(text["text"].split("<untrusted_observation_json>")[1]
                                 .split("</untrusted_observation_json>")[0])
        state = observation["state"]
        self.assertEqual(state["vision_apps"], self.params["vision_apps"])
        self.assertEqual(state["active_alias"], "editor" if index == 2 else "notepad")
        self.assertEqual(len(state["progress"]), index)
        self.assertNotIn("mspaint", text["text"])
        self.assertNotIn('"hwnd"', text["text"])
        self.assertNotIn('"pid"', text["text"])
        return result

    def test_separate_approval_and_observation_for_each_window_and_write(self):
        first = self.pending()
        self.assertFalse(self.backend.calls)
        switch = self.pending(first)
        self.assertEqual(self.typed, [(self.source, ord("甲"))])
        self.pin.activate.assert_not_called()
        with self.assertRaises(AppError) as stale:
            approve(self.plane, first)
        self.assertEqual(stale.exception.code, "ACTION_HASH_MISMATCH")
        second = self.pending(switch)
        self.pin.activate.assert_called_once()
        self.assertEqual(self.typed, [(self.source, ord("甲"))])
        result = self.settled(approve(self.plane, second), "completed")
        self.assertEqual(self.typed, [(self.source, ord("甲")), (self.pin.hwnd, ord("乙"))])
        self.assertEqual(result["verification"], "verified")
        self.assertEqual(result["checkpoint"]["verified_steps"], 3)
        self.assertEqual(result["vision_retries"], 0)
        self.assertEqual(len(self.model.requests), 3)
        self.assertEqual([call["expected"]["hwnd"] for call in self.vision.calls],
                         [self.source] * 4 + [self.pin.hwnd] * 2)
        self.assertFalse(self.plane._approval_frames)

    def test_stop_cancels_switch_and_invalidates_preview(self):
        switch = self.pending(self.pending())
        stopped = self.plane.stop_task(switch["id"])
        self.assertEqual(stopped["current_step"], 1)
        self.assertTrue(stopped["can_revise"])
        with self.assertRaises(AppError):
            self.plane.approval_preview(switch["id"])
        with self.assertRaises(AppError):
            approve(self.plane, switch)
        self.pin.activate.assert_not_called()
        self.assertEqual(len(self.model.requests), 2)
        self.assertEqual(self.typed, [(self.source, ord("甲"))])

    def test_unselected_foreground_is_never_captured(self):
        self.params["vision_apps"] = ["editor"]
        result = self.settled(self.plane.create_task(**self.params), "failed")
        self.assertEqual(result["error_code"], "APP_NOT_ALLOWED")
        self.assertFalse(self.vision.calls)
        self.assertFalse(self.model.requests)
        self.assertFalse(self.backend.calls)

    def test_shell_grant_does_not_expand_task_scope(self):
        self.actions[1] = {"type": "open_app", "app": "mspaint"}
        self.backend.launch = Mock()
        result = self.settled(approve(self.plane, self.pending()), "failed")
        self.assertEqual(result["error_code"], "APP_NOT_ALLOWED")
        self.assertEqual(result["vision_retries"], 0)
        self.backend.launch.assert_not_called()
        self.assertEqual(len(self.model.requests), 2)

    def test_closed_destination_after_preview_never_activates(self):
        switch = self.pending(self.pending())
        self.pin.poll.return_value = 1
        result = self.settled(approve(self.plane, switch), "failed")
        self.assertEqual(result["vision_retries"], 0)
        self.pin.activate.assert_not_called()
        self.assertEqual(len(self.model.requests), 2)
        self.assertEqual(self.typed, [(self.source, ord("甲"))])

    def test_new_password_field_after_activation_blocks_destination_capture(self):
        switch = self.pending(self.pending())

        def activate_private_window(cancel):
            pin = self.activate(cancel)
            self.backend.elements.append(sample_elements()[-1])
            return pin

        self.pin.activate.side_effect = activate_private_window
        result = self.settled(approve(self.plane, switch), "failed")
        self.assertEqual(result["error_code"], "CAPTURE_PRIVATE")
        self.pin.activate.assert_called_once()
        self.assertEqual([call["expected"]["hwnd"] for call in self.vision.calls], [self.source] * 4)
        self.assertEqual(len(self.model.requests), 2)
        self.assertEqual(self.typed, [(self.source, ord("甲"))])

    def test_replacing_destination_after_switch_cannot_redirect_second_write(self):
        second = self.pending(self.pending(self.pending()))
        self.backend.hwnd += 1  # Same PID, title and controls, different window.
        result = self.settled(approve(self.plane, second), "failed")
        self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
        self.assertEqual(result["vision_retries"], 0)
        self.assertEqual(len(self.model.requests), 3)
        self.assertEqual(self.typed, [(self.source, ord("甲"))])

    def test_lost_foreground_after_dispatch_blocks_next_observation_and_replay(self):
        first = self.pending()
        self.backend.on_unicode = lambda _: setattr(self.backend, "hwnd", self.source + 100)
        result = self.settled(approve(self.plane, first), "failed")
        self.assertEqual(result["error_code"], "TARGET_WINDOW_CHANGED")
        self.assertEqual(result["vision_retries"], 0)
        self.assertEqual(self.backend.unicode_sent, 1)
        self.assertEqual(len(self.vision.calls), 2)
        self.assertEqual(len(self.model.requests), 1)
        self.pin.activate.assert_not_called()

    def test_failed_readback_stops_before_switch_without_resending_text(self):
        self.backend.read_values = ["", "不同"]
        result = self.settled(approve(self.plane, self.pending()), "failed")
        self.assertEqual(result["plan"][0]["verification"], "unverified")
        self.assertEqual(result["vision_retries"], 0)
        self.assertEqual(self.typed, [(self.source, ord("甲"))])
        self.assertEqual(len(self.model.requests), 1)
        self.pin.activate.assert_not_called()
