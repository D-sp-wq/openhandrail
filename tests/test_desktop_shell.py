"""Exercise the desktop process without registering any keys or accessing a microphone."""

import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from apps.desktop.shell import backend
from handrail.domain import AppError
from tests.helpers import http_request


class DesktopShellTests(unittest.TestCase):
    def test_service_lifetime_and_loopback_guards(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "index.html").write_text("desktop", encoding="utf-8")
            output = io.StringIO()

            def parent_read(size):
                self.assertEqual(size, 1)
                hello = json.loads(output.getvalue())
                self.assertFalse(hello["ptt"])
                self.assertFalse(hello["voice"])
                port = hello["port"]
                status, headers, system = http_request(port, "GET", "/api/v1/system")
                self.assertEqual(status, 200)
                self.assertEqual(system["driver"]["id"], "sandbox")
                self.assertFalse(system["driver"]["real_input"])
                self.assertIn("microphone=()", headers["permissions-policy"])
                self.assertEqual(http_request(port, "GET", "/api/v1/system", headers={"Host": "example.org"})[0], 403)
                self.assertEqual(http_request(port, "POST", "/api/v1/tasks", body={"goal": "test"},
                                              headers={"Origin": "https://example.org"})[0], 403)
                self.assertEqual(http_request(port, "GET", "/api/v1/tasks")[2]["tasks"], [])
                return b""

            with (
                patch.object(backend, "default_data_dir", return_value=root),
                patch.object(backend, "default_web_dir", return_value=root),
                patch.object(backend, "hotkey_supported", return_value=False),
                patch.dict(backend.os.environ, OPENHANDRAIL_DESKTOP_VOICE_MODEL="", OPENHANDRAIL_CAPSULE_APPS="",
                           OPENHANDRAIL_CAPSULE_WINDOWS="", OPENHANDRAIL_CAPSULE_VISION=""),
                patch.object(sys, "stdin") as channel,
                redirect_stdout(output),
            ):
                channel.buffer.read.side_effect = parent_read
                backend.main()
            channel.buffer.read.assert_called_once()
            with self.assertRaises(OSError):
                http_request(json.loads(output.getvalue())["port"], "GET", "/api/v1/health")

    def test_window_only_grant_does_not_enable_vision_or_accept_programs(self):
        pin = Mock(hwnd=123, pid=45)
        pin.name = "writer.exe"
        with (
            patch.object(sys, "platform", "win32"),
            patch.dict(backend.os.environ, OPENHANDRAIL_CAPSULE_APPS="", OPENHANDRAIL_CAPSULE_WINDOWS="editor=123",
                       OPENHANDRAIL_CAPSULE_VISION=""),
            patch("handrail.drivers.windows_apps.Window", return_value=pin) as register,
            patch("handrail.drivers.windows_apps.Program") as program,
        ):
            driver, vision = backend.desktop_driver()
            self.assertIsNone(vision)
            self.assertEqual(driver.app_names, {"editor": "writer.exe"})
            register.assert_called_once_with("123")
            program.assert_not_called()

    def test_vision_applies_driver_window_identity_checks(self):
        pin = Mock(hwnd=123, pid=45)
        pin.name = "writer.exe"
        pin.poll.return_value = None
        snapshot = (123, 45, "writer.exe", "root", "document")
        with (
            patch.object(sys, "platform", "win32"),
            patch.dict(backend.os.environ, OPENHANDRAIL_CAPSULE_APPS="notepad", OPENHANDRAIL_CAPSULE_WINDOWS="editor=123",
                       OPENHANDRAIL_CAPSULE_VISION="1"),
            patch.object(backend, "registrations", return_value={"editor": pin}) as register,
            patch("handrail.drivers.windows_vision.helper_path", return_value=Path(__file__)),
            patch.object(backend.WindowVision, "_inspect", return_value=snapshot) as inspect,
            patch("handrail.drivers.windows_vision.subprocess.run") as helper,
        ):
            driver, vision = backend.desktop_driver()
            register.assert_called_once_with((), ["editor=123"])
            self.assertTrue(vision.vision)
            self.assertEqual(vision.apps, ["notepad.exe", "writer.exe"])
            self.assertEqual(vision._inspect(), snapshot)
            inspect.return_value = (999, *snapshot[1:])
            with self.assertRaises(AppError):
                vision.capture()
            inspect.return_value = snapshot
            pin.poll.return_value = 1
            with self.assertRaises(AppError):
                vision.capture()
            pin.poll.return_value = None
            driver.masked = lambda app: True
            with self.assertRaises(AppError):
                vision.capture()
            helper.assert_not_called()

    def test_invalid_desktop_grants_cannot_create_a_driver(self):
        for platform, apps, windows, vision in [
            ("win32", "", "", "1"), ("win32", "custom.exe", "", ""), ("win32", "notepad", "", "yes"),
            ("win32", "", "a=123,b=123", ""), ("linux", "notepad", "", "1"), ("darwin", "", "a=123", ""),
        ]:
            with (
                self.subTest(platform=platform, apps=apps, windows=windows, vision=vision),
                patch.object(sys, "platform", platform),
                patch.dict(backend.os.environ, OPENHANDRAIL_CAPSULE_APPS=apps, OPENHANDRAIL_CAPSULE_WINDOWS=windows,
                           OPENHANDRAIL_CAPSULE_VISION=vision),
                patch.object(backend, "registrations") as register,
                self.assertRaises(ValueError),
            ):
                backend.desktop_driver()
            register.assert_not_called()

    def test_only_registered_chord_is_polled_until_release(self):
        pressed = Mock(side_effect=[0x8000] * 3 + [0])
        with patch.object(backend.ctypes, "windll", create=True) as loader, patch.object(backend, "emit") as emit:
            loader.user32.GetAsyncKeyState = pressed
            backend.push_to_talk(threading.Event())
            self.assertEqual([call.args[0] for call in pressed.call_args_list], [0x11, 0x12, ord("V"), 0x11])
            self.assertEqual([call.args[0] for call in emit.call_args_list], ["talk-start", "talk-end"])
