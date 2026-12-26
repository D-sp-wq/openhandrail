from __future__ import annotations

import threading
import unittest

from handrail.domain import Action, AppError
from handrail.drivers.windows_probe import WindowsProbeDriver, probe_supported


class WindowsProbeTests(unittest.TestCase):
    def test_probe_is_read_only_and_never_injects_input(self) -> None:
        driver = WindowsProbeDriver()
        caps = driver.capabilities()
        self.assertFalse(caps.real_input)
        self.assertEqual(caps.actions, ())
        self.assertEqual(caps.id, "windows-probe")

        observation = driver.observe()
        if probe_supported():
            self.assertEqual(observation.platform, "windows")
            self.assertTrue(observation.state["supported"])
            self.assertGreater(observation.state["screen"]["width"], 0)
            self.assertGreater(observation.state["screen"]["height"], 0)
            self.assertIsInstance(observation.state["foreground"]["title"], str)
            self.assertLessEqual(len(observation.state["foreground"]["title"]), 160)
        else:
            self.assertEqual(observation.platform, "non-windows")
            self.assertFalse(observation.state["supported"])

        with self.assertRaises(AppError) as ctx:
            driver.execute(Action.from_dict({"type": "open_app", "app": "notes"}), threading.Event())
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")


if __name__ == "__main__":
    unittest.main()
