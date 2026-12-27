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
                patch.dict(backend.os.environ, OPENHANDRAIL_DESKTOP_VOICE_MODEL="", OPENHANDRAIL_CAPSULE_APPS=""),
                patch.object(sys, "stdin") as channel,
                redirect_stdout(output),
            ):
                channel.buffer.read.side_effect = parent_read
                backend.main()
            channel.buffer.read.assert_called_once()
            with self.assertRaises(OSError):
                http_request(json.loads(output.getvalue())["port"], "GET", "/api/v1/health")

    def test_only_registered_chord_is_polled_until_release(self):
        pressed = Mock(side_effect=[0x8000] * 3 + [0])
        with patch.object(backend.ctypes, "windll", create=True) as loader, patch.object(backend, "emit") as emit:
            loader.user32.GetAsyncKeyState = pressed
            backend.push_to_talk(threading.Event())
            self.assertEqual([call.args[0] for call in pressed.call_args_list], [0x11, 0x12, ord("V"), 0x11])
            self.assertEqual([call.args[0] for call in emit.call_args_list], ["talk-start", "talk-end"])
