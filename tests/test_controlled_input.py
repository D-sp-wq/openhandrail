from __future__ import annotations

import sys
import threading
import unittest
from unittest import mock

from handrail.domain import Action
from handrail.drivers.controlled_input import ControlledInputBase, ControlledInputError, TargetContext
from handrail.drivers.linux_input_driver import (
    LinuxInputDriver,
    linux_input_status,
    linux_input_supported,
)
from handrail.drivers.macos_input_driver import (
    MacInputDriver,
    macos_input_status,
    macos_input_supported,
)

WINDOW = {"hwnd": 1, "pid": 10}


class FakeControlledInput(ControlledInputBase):
    """In-memory stand-in that records every injected event."""

    def __init__(
        self,
        *,
        foregrounds: list[dict] | None = None,
        enabled: bool = True,
        inject_error: tuple[str, str] | None = None,
        readback_value: str | None = None,
    ) -> None:
        super().__init__(enabled=enabled)
        self._foregrounds = foregrounds or [dict(WINDOW)]
        self._index = 0
        self.injected: list = []
        self._inject_error = inject_error
        self._readback_value = readback_value

    def foreground(self) -> dict:
        idx = min(self._index, len(self._foregrounds) - 1)
        self._index += 1
        return dict(self._foregrounds[idx])

    def verify(self, window: dict, snapshot: dict) -> None:
        if (int(window.get("hwnd") or 0) != int(snapshot.get("hwnd") or 0)
                or int(window.get("pid") or 0) != int(snapshot.get("pid") or 0)):
            raise ControlledInputError("ELEMENT_CHANGED", "前台目标窗口已变化，动作已中止。")

    def inject(self, event) -> None:
        if self._inject_error is not None:
            raise ControlledInputError(*self._inject_error)
        self.injected.append(event)

    def readback(self, target):
        return self._readback_value


def click_action() -> Action:
    return Action.from_dict({"type": "click_element", "element_id": "el-1", "label": "按钮"})


def ctx(events, *, target=None, screen=None, expect=None) -> TargetContext:
    return TargetContext(
        window=dict(WINDOW),
        target=target,
        screen=screen,
        events=tuple(events),
        label="按钮",
        expect=expect,
    )


class ControlledInputBaseTests(unittest.TestCase):
    def test_disabled_driver_rejects_all_input(self) -> None:
        driver = FakeControlledInput(enabled=False)
        result = driver.run(click_action(), ctx(["ev"]), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "INPUT_DISABLED")
        self.assertEqual(driver.injected, [])

    def test_action_outside_whitelist_is_rejected(self) -> None:
        driver = FakeControlledInput()
        action = Action.from_dict({"type": "open_app", "app": "calculator"})
        result = driver.run(action, ctx([]), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "UNSUPPORTED_ACTION")
        self.assertEqual(driver.injected, [])

    def test_password_target_is_blocked(self) -> None:
        driver = FakeControlledInput()
        result = driver.run(click_action(), ctx(["ev"], target={"is_password": True}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "PASSWORD_FIELD_BLOCKED")
        self.assertEqual(driver.injected, [])

    def test_disabled_target_is_refused(self) -> None:
        driver = FakeControlledInput()
        result = driver.run(click_action(), ctx(["ev"], target={"enabled": False}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_DISABLED")

    def test_offscreen_target_is_refused(self) -> None:
        driver = FakeControlledInput()
        result = driver.run(click_action(), ctx(["ev"], target={"offscreen": True}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_OFFSCREEN")

    def test_out_of_bounds_target_is_refused(self) -> None:
        driver = FakeControlledInput()
        target = {"bounds": {"left": 2000, "top": 10, "right": 2100, "bottom": 40}}
        result = driver.run(click_action(), ctx(["ev"], target=target, screen={"width": 1000, "height": 800}),
                            threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_OUT_OF_BOUNDS")
        self.assertEqual(driver.injected, [])

    def test_target_change_before_first_event_means_zero_input(self) -> None:
        driver = FakeControlledInput(foregrounds=[{"hwnd": 2, "pid": 99}])
        result = driver.run(click_action(), ctx(["a", "b"]), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_CHANGED")
        self.assertEqual(driver.injected, [])

    def test_target_change_mid_events_stops_further_injection(self) -> None:
        driver = FakeControlledInput(foregrounds=[dict(WINDOW), {"hwnd": 2, "pid": 10}])
        result = driver.run(click_action(), ctx(["a", "b", "c"]), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_CHANGED")
        self.assertEqual(driver.injected, ["a"])

    def test_successful_readback_marks_verified(self) -> None:
        driver = FakeControlledInput(foregrounds=[dict(WINDOW), dict(WINDOW)], readback_value="xyz")
        result = driver.run(click_action(), ctx(["a", "b"], expect="xyz"), threading.Event())
        self.assertTrue(result.executed)
        self.assertTrue(result.verified)
        self.assertEqual(driver.injected, ["a", "b"])

    def test_missing_readback_is_honestly_unverified(self) -> None:
        driver = FakeControlledInput(foregrounds=[dict(WINDOW)], readback_value=None)
        result = driver.run(click_action(), ctx(["a"], expect="xyz"), threading.Event())
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)

    def test_stop_event_before_loop_means_zero_input(self) -> None:
        driver = FakeControlledInput()
        cancel = threading.Event()
        cancel.set()
        result = driver.run(click_action(), ctx(["a", "b"]), cancel)
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "STOPPED")
        self.assertEqual(driver.injected, [])

    def test_inject_error_is_reported(self) -> None:
        driver = FakeControlledInput(inject_error=("INPUT_REJECTED", "系统拒绝注入。"))
        result = driver.run(click_action(), ctx(["a"]), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "INPUT_REJECTED")


class CrossPlatformInputDriverTests(unittest.TestCase):
    def test_probes_reflect_host(self) -> None:
        for supported, status, native in (
            (macos_input_supported, macos_input_status, sys.platform == "darwin"),
            (linux_input_supported, linux_input_status, sys.platform.startswith("linux")),
        ):
            with self.subTest(probe=supported.__name__):
                self.assertEqual(supported(), native)
                report = status()
                self.assertEqual(report["supported"], native)
                if native:
                    self.assertIn(report["status"], ("preview", "unavailable"))
                else:
                    self.assertEqual(report["status"], "unsupported")
                    self.assertFalse(report["available"])

    def test_constructing_wrong_platform_driver_raises(self) -> None:
        with mock.patch("handrail.drivers.macos_input_driver.IS_DARWIN", False), self.assertRaises(ValueError):
            MacInputDriver()
        with mock.patch("handrail.drivers.linux_input_driver.IS_LINUX", False), self.assertRaises(ValueError):
            LinuxInputDriver()


if __name__ == "__main__":
    unittest.main()
