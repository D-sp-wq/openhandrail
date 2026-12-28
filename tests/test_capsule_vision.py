"""Capsule -> local image adapter -> approval -> frame recheck -> Windows driver."""
import json
import os
import sys
import unittest
from unittest.mock import patch

from handrail.domain import AppError
from handrail.drivers.capsule_input import CapsuleInputDriver
from handrail.runtime import ControlPlane
from handrail.server import ServerThread
from handrail.storage import Repository
from tests.helpers import MockProviderServer, approve, http_request, wait_for, wait_until
from tests.test_coordinate_action import FrameVision, JPEG_A, JPEG_B, frame_result
from tests.test_windows_input import FakeBackend, sample_elements

PROVIDER = "openai-compatible"
BUTTON = {"type": "click_element", "element_id": "uia-1", "label": "模型标签"}
POINT = {"type": "click_at", "x": 0.5, "y": 0.5, "label": "画布中心"}
TEXT = {"type": "type_text", "element_id": "uia-0", "text": "hello"}


def response(*actions):
    plan = {"summary": "候选目标", "steps": [{"title": "模型标题", "action": a} for a in actions]}
    body = {"choices": [{"message": {"content": json.dumps(plan)}}]}
    return 200, {"Content-Type": "application/json"}, json.dumps(body).encode()


class CapsuleVisionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True))
        self.enterContext(patch("handrail.drivers.capsule_input.owns_point", return_value=True))
        self.backend = FakeBackend(elements=sample_elements()[:2])
        self.boxes = []
        driver = CapsuleInputDriver(backend=self.backend, allowed_apps=("notepad", "charmap"),
                                    show_border=self.boxes.append, type_delay=0, settle_delay=0, readback_wait=0)
        self.plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.vision = self.plane.vision = FrameVision([frame_result(JPEG_A)])
        self.actions = [BUTTON]
        self.model = self.enterContext(MockProviderServer(lambda req: response(*self.actions)))
        info = self.plane.configure_provider(PROVIDER, model="local-vision", base_url=self.model.base_url)
        self.params = dict(goal="打开这个界面上用于确认的按钮", provider_id=PROVIDER,
                           vision_revision=info["config"]["revision"])

    def start(self, **kwargs):
        task = self.plane.create_task(**{**self.params, **kwargs})
        result = wait_for(self.plane, task["id"], {"completed", "failed", "waiting_approval"})
        wait_until(lambda: task["id"] not in self.plane._sessions)
        return result

    def test_confirmed_request_preview_and_verified_input(self):
        self.actions = [TEXT]
        self.backend.read_values = ["", "hello"]
        task = self.start(goal="请把英文问候语填进正文")
        self.assertEqual(task["status"], "waiting_approval", task.get("error_message"))
        pending = task["pending_approval"]
        self.assertEqual(pending["rule_id"], "approval.capsule_vision")
        self.assertEqual(pending["action"]["label"], "文本编辑器")
        self.assertFalse(self.backend.calls)
        messages = self.model.requests[0]["body"]["messages"]
        self.assertIn("at most ONE", messages[0]["content"])
        text, image = messages[1]["content"]
        self.assertIn("请把英文问候语填进正文", text["text"])
        for private in ('"hwnd"', '"pid"', "charmap.exe", "desktop-launch"):
            self.assertNotIn(private, text["text"])
        preview = self.plane.approval_preview(task["id"])
        self.assertTrue(image["image_url"]["url"].endswith(preview["jpeg"]))
        self.assertEqual(preview["action_hash"], pending["action_hash"])
        self.assertIsNone(preview["x"])
        self.assertGreater(preview["target_rect"]["width"], 0)
        self.assertLessEqual(preview["target_rect"]["width"], 1)
        approve(self.plane, task)
        result = wait_for(self.plane, task["id"], {"completed", "failed"})
        self.assertEqual(result["verification"], "verified", result.get("error_message"))
        self.assertEqual(self.backend.unicode_sent, 5)
        self.assertEqual(len(self.vision.calls), 2)
        self.assertEqual(len(self.model.requests), 1)
        self.assertNotIn(preview["jpeg"], json.dumps(self.plane.export_task(task["id"])))
        self.assertFalse(self.plane._approval_frames)

    def test_readonly_coordinate_and_button_are_highlighted(self):
        for mode, action in [("guide", POINT), ("dry_run", BUTTON)]:
            self.actions = [action]
            task = self.start(mode=mode)
            self.assertEqual(task["status"], "completed", task.get("error_message"))
            self.assertTrue(self.boxes[-1])
            self.assertFalse(self.plane._approval_frames)
        self.assertFalse(self.backend.calls)

    def test_changed_frame_cancels_each_action(self):
        for action in (BUTTON, POINT, TEXT):
            self.actions = [action]
            self.plane.vision = FrameVision([frame_result(JPEG_A), frame_result(JPEG_B)])
            pending = self.start()
            self.assertEqual(pending["status"], "waiting_approval", pending.get("error_message"))
            approve(self.plane, pending)
            result = wait_for(self.plane, pending["id"], {"failed", "completed"})
            self.assertEqual(result["error_code"], "FRAME_CHANGED")
            wait_until(lambda: pending["id"] not in self.plane._sessions)
        self.assertFalse(self.backend.calls)

    def test_unpictured_or_moved_button_cannot_be_clicked(self):
        self.backend.client["left"] = 180
        self.assertEqual(self.start()["error_code"], "ELEMENT_OFFSCREEN")
        self.backend.client["left"] = 108
        pending = self.start()
        self.assertEqual(pending["status"], "waiting_approval")
        self.backend.client["left"] += 10
        approve(self.plane, pending)
        result = wait_for(self.plane, pending["id"], {"completed", "failed"})
        self.assertEqual(result["error_code"], "ELEMENT_CHANGED")
        self.assertFalse(self.backend.calls)

    def test_buttons_and_coordinates_require_new_approval(self):
        for action in (BUTTON, POINT):
            self.actions = [action]
            self.backend.calls.clear()
            pending = self.start()
            self.assertEqual(pending["status"], "waiting_approval")
            self.assertFalse(self.backend.calls)
            self.assertEqual(self.plane.approval_preview(pending["id"])["x"], action.get("x"))
            approve(self.plane, pending)
            result = wait_for(self.plane, pending["id"], {"completed", "failed"})
            self.assertEqual(result["status"], "completed", result.get("error_message"))
            self.assertEqual(result["verification"], "unverified")
            self.assertEqual(self.backend.kinds(), ["move", "click"])
            wait_until(lambda: pending["id"] not in self.plane._sessions)

    def test_frame_binding_and_new_privacy_mask(self):
        task = self.start()
        task["plan"][0]["target_frame"]["window"]["hwnd"] += 1
        self.plane.repo.save_task(task)
        with self.assertRaises(AppError) as caught:
            approve(self.plane, task)
        self.assertEqual(caught.exception.code, "ACTION_HASH_MISMATCH")
        self.plane.stop_task(task["id"])
        pending = self.start()
        self.plane.update_privacy_mask(rules=[{"pattern": "notepad.exe", "mode": "mask_all"}])
        with self.assertRaises(AppError):
            self.plane.approval_preview(pending["id"])
        approve(self.plane, pending)
        wait_for(self.plane, pending["id"], {"failed"})
        self.assertEqual(len(self.vision.calls), 2)
        self.assertFalse(self.backend.calls)

    def test_no_consent_no_image_and_no_fallback(self):
        for patch_args in ({"vision_revision": None}, {"vision_revision": True}, {"vision_revision": 0},
                           {"provider_id": "deepseek"}):
            with self.assertRaises(AppError):
                self.start(**patch_args)
        self.plane.vision = None
        with self.assertRaises(AppError):
            self.start()
        self.assertFalse(self.backend.observe_calls)
        self.plane.vision = FrameVision([{}])
        self.assertEqual(self.start()["error_code"], "VISION_FRAME_UNAVAILABLE")
        self.backend.elements = sample_elements()
        self.assertEqual(self.start()["error_code"], "CAPTURE_PRIVATE")
        self.assertFalse(self.model.requests)

    def test_reject_empty_multistep_launch_and_wrong_element(self):
        for actions in ([], [BUTTON, TEXT], [{"type": "open_app", "app": "notepad"}],
                        [{**BUTTON, "element_id": "missing"}]):
            self.actions = actions
            self.assertEqual(self.start()["status"], "failed")
            self.assertFalse(self.backend.calls)

    def test_server_revision_requires_fresh_consent_and_isolates_capture(self):
        server = ServerThread(self.plane).start()
        self.addCleanup(server.stop)
        def post(path, data):
            return http_request(server.port, "POST", "/api/v1/" + path, body=data)
        info = http_request(server.port, "GET", "/api/v1/system")[2]
        self.assertTrue(info["capsule_vision"])
        self.assertFalse(info["watch"]["source_available"])
        self.assertEqual(post("capture", {"confirm": True, "ocr": False})[0], 403)
        self.assertFalse(self.vision.calls)
        status, _, body = post("tasks", self.params)
        self.assertEqual(status, 201)
        task_id = body["task"]["id"]
        wait_for(self.plane, task_id, {"waiting_approval"})
        stopped = self.plane.stop_task(task_id)
        wait_until(lambda: task_id not in self.plane._sessions)
        data = {"expected_version": stopped["version"], "goal": "换个目标"}
        path = f"tasks/{task_id}/revise"
        self.assertEqual(post(path, data)[0], 403)
        status, _, result = post(path, dict(data, vision_revision=self.params["vision_revision"]))
        self.assertEqual(status, 201)
        wait_for(self.plane, result["task"]["id"], {"waiting_approval"})
        self.assertEqual(len(self.model.requests), 2)
        self.assertFalse(self.backend.calls)


@unittest.skipUnless(sys.platform == "win32" and os.getenv("OPENHANDRAIL_TEST_CAPSULE_VISION") == "1",
                     "Opt in to one self-owned window and the loopback image adapter")
class LiveCapsuleVisionTests(unittest.TestCase):
    def test_real_frame_and_button_with_loopback_planner(self):
        from apps.desktop.shell.backend import CapsuleVision
        from handrail.drivers.windows_apps import registrations
        from tests.win32_input_fixture import InputFixtureWindow

        window = InputFixtureWindow(include_password=False).start()
        self.addCleanup(window.close)
        if not window.bring_to_front():
            self.skipTest("No foreground lock")
        pins = registrations((), [f"fixture={window.hwnd}"])
        self.assertEqual(pins["fixture"].pid, os.getpid())
        boxes = []
        driver = CapsuleInputDriver(allowed_apps=(), registered=pins, show_border=boxes.append)
        plane = ControlPlane(Repository(":memory:"), driver=driver)
        self.addCleanup(plane.repo.close)
        self.addCleanup(plane.shutdown)
        plane.vision = CapsuleVision(driver)

        def planner(request):
            # The mock must find the button via the real observation. No fixed element IDs.
            text = request["body"]["messages"][1]["content"][0]["text"]
            data = json.loads(text.split("<untrusted_observation_json>")[1].split("</untrusted_observation_json>")[0])
            target = next(e for e in data["elements"] if e["role"] == "button" and e["name"] == "确定")
            return response({**BUTTON, "element_id": target["id"]})

        with MockProviderServer(planner) as server:
            info = plane.configure_provider(PROVIDER, model="vision-fixture", base_url=server.base_url)
            params = dict(provider_id=PROVIDER, vision_revision=info["config"]["revision"])
            guide = plane.create_task(goal="在哪里可以确认？", mode="guide", **params)
            result = wait_for(plane, guide["id"], {"completed", "failed"}, timeout=15)
            self.assertEqual(result["status"], "completed", result.get("error_message"))
            self.assertTrue(boxes[-1])
            self.assertEqual(window.click_count(), 0)
            wait_until(lambda: guide["id"] not in plane._sessions)
            task = plane.create_task(goal="请点确认按钮", **params)
            pending = wait_for(plane, task["id"], {"waiting_approval", "failed"}, timeout=15)
            self.assertEqual(pending["status"], "waiting_approval", pending.get("error_message"))
            preview = plane.approval_preview(task["id"])
            self.assertGreater(len(preview["jpeg"]), 100)
            self.assertIsNotNone(preview["target_rect"])
            self.assertEqual(window.click_count(), 0)
            self.assertEqual(driver._get_backend().foreground()["hwnd"], window.hwnd)
            approve(plane, pending)
            result = wait_for(plane, task["id"], {"completed", "failed"}, timeout=15)
            self.assertEqual(result["status"], "completed", result.get("error_message"))
            self.assertEqual(result["verification"], "unverified")
            wait_until(lambda: window.click_count() == 1)
            self.assertEqual(len(server.requests), 2)
            self.assertNotIn(preview["jpeg"], json.dumps(plane.export_task(task["id"])))
