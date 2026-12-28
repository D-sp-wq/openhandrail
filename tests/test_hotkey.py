"""Tests for the global emergency-stop hotkey and ``ControlPlane.emergency_stop``.

Default runs are cross-platform and never register a real hotkey. Live tests
(real ``RegisterHotKey`` + ``SendInput`` keystrokes) are skipped unless
``OPENHANDRAIL_TEST_HOTKEY=1`` on Windows.
"""

from __future__ import annotations

import io
import os
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any

from handrail.cli import _build_parser, _doctor_payload, main
from handrail.domain import (
    Action,
    ActionResult,
    AppError,
    DriverCapabilities,
    Observation,
    Plan,
    PlanStep,
)
from handrail.drivers.base import DesktopDriver
from handrail.hotkey import (
    DEFAULT_HOTKEY,
    DEFAULT_SUMMON_HOTKEY,
    IS_WINDOWS,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    EmergencyHotkey,
    GlobalHotkey,
    HotkeyBackend,
    HotkeyError,
    LinuxHotkey,
    MacHotkey,
    SummonHotkey,
    hotkey_supported,
    open_overlay,
    overlay_url,
    parse_hotkey,
    parse_hotkey_setting,
    probe_hotkey,
    validate_hotkey_pair,
)
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.helpers import event_types, new_plane, wait_for, wait_until

LIVE_HOTKEY = os.environ.get("OPENHANDRAIL_TEST_HOTKEY") == "1"


class FixedPlanProvider:
    """Duck-typed provider that always returns the same scripted plan."""

    def __init__(self, steps: list[tuple[str, dict[str, Any]]]) -> None:
        self._steps = steps

    def plan(self, goal: str, observation: Any) -> Plan:
        return Plan(
            summary="scripted plan for hotkey tests",
            steps=tuple(PlanStep(title, Action.from_dict(action)) for title, action in self._steps),
        )


class BlockingDriver(DesktopDriver):
    """``execute`` blocks until the cancel event is set and records when it observed it."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.finished = threading.Event()
        self.cancelled_at: float | None = None
        self.calls: list[str] = []

    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id="blocking-test",
            display_name="Blocking test driver",
            platform="test",
            description="blocks in execute until cancelled",
            real_input=False,
            perception=("test",),
            actions=("wait",),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        return Observation(driver_id="blocking-test", platform="test", app="blocking", summary="阻塞观察")

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        self.calls.append(action.type)
        self.entered.set()
        if cancel_event.wait(5.0):
            self.cancelled_at = time.monotonic()
            self.finished.set()
            return ActionResult(False, False, "执行被停止信号中断。", "STOPPED")
        self.finished.set()
        return ActionResult(True, False, "等待完成；未做状态验证。")


def make_blocking_plane(driver: BlockingDriver | None = None) -> tuple[ControlPlane, BlockingDriver]:
    blocking = driver or BlockingDriver()
    provider = FixedPlanProvider([("等待", {"type": "wait", "amount": 1}), ("再等待", {"type": "wait", "amount": 1})])
    plane = ControlPlane(Repository(":memory:"), driver=blocking)
    plane._provider_locked = lambda provider_id: provider  # type: ignore[method-assign]
    return plane, blocking


class HotkeyParsingTests(unittest.TestCase):
    def test_default_spec_parses_to_canonical_hotkey(self) -> None:
        hk = parse_hotkey(DEFAULT_HOTKEY)
        self.assertEqual(hk.modifiers, frozenset({"ctrl", "alt", "shift"}))
        self.assertEqual(hk.key, "escape")
        self.assertEqual(hk.spec, "ctrl+alt+shift+escape")
        self.assertEqual(hk.display, "Ctrl+Alt+Shift+Escape")

    def test_order_case_and_aliases_are_normalized(self) -> None:
        hk = parse_hotkey("  Shift + CTRL + Alt + Esc ")
        self.assertEqual(hk.spec, "ctrl+alt+shift+escape")
        self.assertEqual(hk.display, "Ctrl+Alt+Shift+Escape")
        self.assertEqual(parse_hotkey("Control+F9").spec, "ctrl+f9")
        self.assertEqual(parse_hotkey("alt+space").spec, "alt+space")
        self.assertEqual(parse_hotkey("shift+0").display, "Shift+0")
        self.assertEqual(parse_hotkey("alt+F11").display, "Alt+F11")

    def test_win32_values_match_register_hotkey_constants(self) -> None:
        hk = parse_hotkey("ctrl+alt+shift+escape")
        self.assertEqual(hk.win32_modifiers, MOD_CONTROL | MOD_ALT | MOD_SHIFT)
        self.assertEqual(hk.win32_vk, 0x1B)
        self.assertEqual(parse_hotkey("ctrl+a").win32_vk, 0x41)
        self.assertEqual(parse_hotkey("ctrl+f1").win32_vk, 0x70)
        self.assertEqual(parse_hotkey("ctrl+f11").win32_vk, 0x7A)
        self.assertEqual(parse_hotkey("ctrl+space").win32_vk, 0x20)
        self.assertEqual(parse_hotkey("ctrl+0").win32_vk, 0x30)
        self.assertEqual(parse_hotkey("shift+f5").win32_modifiers, MOD_SHIFT)
        self.assertEqual(parse_hotkey("alt+f5").win32_modifiers, MOD_ALT)
        self.assertEqual(MOD_NOREPEAT, 0x4000)

    def test_invalid_specs_are_rejected_with_stable_code(self) -> None:
        for spec in (
            "",
            "   ",
            "escape",
            "ctrl",
            "ctrl+alt",
            "ctrl+ctrl+a",
            "win+a",
            "meta+a",
            "ctrl+f12",
            "ctrl+a+b",
            "ctrl+foo",
            "ctrl++a",
            "ctrl+alt+shift+esc+",
            None,
            123,
        ):
            with self.subTest(spec=spec):
                with self.assertRaises(HotkeyError) as ctx:
                    parse_hotkey(spec)
                self.assertEqual(ctx.exception.code, "INVALID_HOTKEY")
                self.assertTrue(ctx.exception.message)

    def test_off_values_disable_the_hotkey_setting(self) -> None:
        for value in ("off", "OFF", " none ", "Disabled"):
            with self.subTest(value=value):
                self.assertIsNone(parse_hotkey_setting(value))
        parsed = parse_hotkey_setting("ctrl+alt+shift+f9")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.spec, "ctrl+alt+shift+f9")
        with self.assertRaises(HotkeyError):
            parse_hotkey_setting("ctrl")

    def test_supported_flag_matches_platform(self) -> None:
        self.assertEqual(hotkey_supported(), IS_WINDOWS)


class SummonHotkeyTests(unittest.TestCase):
    def test_default_summon_spec_and_display(self) -> None:
        self.assertEqual(DEFAULT_SUMMON_HOTKEY, "ctrl+alt+space")
        hk = SummonHotkey()
        self.assertEqual(hk.hotkey.spec, "ctrl+alt+space")
        self.assertEqual(hk.hotkey.display, "Ctrl+Alt+Space")
        self.assertEqual(hk.hotkey.win32_vk, 0x20)
        self.assertNotEqual(hk.hotkey.spec, parse_hotkey(DEFAULT_HOTKEY).spec)
        self.assertIsInstance(hk, GlobalHotkey)
        self.assertIsInstance(EmergencyHotkey(), GlobalHotkey)

    def test_summon_setting_off_and_custom(self) -> None:
        self.assertIsNone(parse_hotkey_setting("off"))
        parsed = parse_hotkey_setting("Alt+Ctrl+Space")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.spec, DEFAULT_SUMMON_HOTKEY)
        with self.assertRaises(HotkeyError):
            SummonHotkey("space")

    def test_conflicting_pair_is_rejected_after_normalization(self) -> None:
        with self.assertRaises(HotkeyError) as ctx:
            validate_hotkey_pair(parse_hotkey("alt+ctrl+space"), parse_hotkey(DEFAULT_SUMMON_HOTKEY))
        self.assertEqual(ctx.exception.code, "HOTKEY_CONFLICT")
        self.assertIn("不能相同", ctx.exception.message)
        # 默认组合互不冲突；任一关闭（None）也不冲突。
        validate_hotkey_pair(parse_hotkey(DEFAULT_HOTKEY), parse_hotkey(DEFAULT_SUMMON_HOTKEY))
        validate_hotkey_pair(None, parse_hotkey(DEFAULT_SUMMON_HOTKEY))
        validate_hotkey_pair(parse_hotkey(DEFAULT_HOTKEY), None)
        validate_hotkey_pair(None, None)

    def test_open_overlay_only_opens_the_loopback_overlay_url(self) -> None:
        opened: list[str] = []
        url = open_overlay(8787, opener=opened.append)
        self.assertEqual(url, "http://127.0.0.1:8787/?overlay=1")
        self.assertEqual(opened, [url])
        self.assertEqual(overlay_url(9001), "http://127.0.0.1:9001/?overlay=1")

    def test_summon_trigger_opens_overlay_and_records_status(self) -> None:
        opened: list[str] = []
        hk = SummonHotkey(on_trigger=lambda: open_overlay(8787, opener=opened.append))
        hk.trigger()
        self.assertEqual(opened, ["http://127.0.0.1:8787/?overlay=1"])
        status = hk.status()
        self.assertEqual(status["hotkey"], DEFAULT_SUMMON_HOTKEY)
        self.assertEqual(status["hotkey_label"], "Ctrl+Alt+Space")
        self.assertEqual(status["trigger_count"], 1)
        self.assertIsNone(status["error_message"])
        hk.stop()

    def test_summon_callback_failure_is_contained(self) -> None:
        def boom() -> None:
            raise RuntimeError("boom")

        hk = SummonHotkey(on_trigger=boom)
        hk.trigger()  # must not raise
        self.assertIn("唤起悬浮窗回调", hk.status()["error_message"])
        self.assertNotIn("boom", hk.status()["error_message"])


class EmergencyHotkeyStateTests(unittest.TestCase):
    def test_trigger_records_and_calls_the_callback(self) -> None:
        calls: list[float] = []
        hk = EmergencyHotkey("ctrl+alt+shift+f9", on_trigger=lambda: calls.append(time.monotonic()))
        status = hk.status()
        self.assertEqual(status["supported"], IS_WINDOWS)
        self.assertFalse(status["enabled"])
        self.assertEqual(status["hotkey"], "ctrl+alt+shift+f9")
        self.assertEqual(status["hotkey_label"], "Ctrl+Alt+Shift+F9")
        self.assertEqual(status["trigger_count"], 0)
        self.assertIsNone(status["last_triggered_at"])
        self.assertIsNone(status["error_code"])
        self.assertIsNone(status["error_message"])

        hk.trigger()
        hk.trigger()
        self.assertEqual(len(calls), 2)
        status = hk.status()
        self.assertEqual(status["trigger_count"], 2)
        self.assertIsNotNone(status["last_triggered_at"])
        self.assertEqual(status["last_triggered_at"].endswith("Z"), True)

    def test_callback_failure_never_raises_and_is_reported(self) -> None:
        calls: list[int] = []

        def boom() -> None:
            calls.append(1)
            raise RuntimeError("boom")

        hk = EmergencyHotkey("ctrl+alt+shift+f9", on_trigger=boom)
        hk.trigger()  # must not raise
        self.assertEqual(calls, [1])
        status = hk.status()
        self.assertEqual(status["trigger_count"], 1)
        self.assertIn("回调", status["error_message"])
        self.assertNotIn("boom", status["error_message"])

        ok = EmergencyHotkey("ctrl+alt+shift+f9", on_trigger=lambda: calls.append(2))
        ok.trigger()
        self.assertIsNone(ok.status()["error_message"])

    def test_trigger_without_callback_and_stop_without_start_are_safe(self) -> None:
        hk = EmergencyHotkey("ctrl+alt+shift+f9")
        hk.trigger()
        self.assertEqual(hk.status()["trigger_count"], 1)
        hk.stop()
        hk.stop()
        self.assertFalse(hk.status()["enabled"])

    def test_invalid_spec_raises_on_construction(self) -> None:
        with self.assertRaises(HotkeyError):
            EmergencyHotkey("ctrl+ctrl+a")
        with self.assertRaises(HotkeyError):
            EmergencyHotkey("escape")

    def test_start_accepts_a_parsed_hotkey(self) -> None:
        hk = EmergencyHotkey(parse_hotkey("Ctrl+Alt+Shift+F9"))
        self.assertEqual(hk.status()["hotkey"], "ctrl+alt+shift+f9")
        self.assertEqual(hk.hotkey.display, "Ctrl+Alt+Shift+F9")


@unittest.skipIf(IS_WINDOWS, "仅在非 Windows 平台验证降级路径")
class NonWindowsHotkeyTests(unittest.TestCase):
    def test_start_reports_unsupported_platform(self) -> None:
        hk = EmergencyHotkey("ctrl+alt+shift+f9")
        self.assertFalse(hk.start(0.1))
        status = hk.status()
        self.assertFalse(status["supported"])
        self.assertFalse(status["enabled"])
        self.assertEqual(status["error_code"], "UNSUPPORTED_PLATFORM")
        hk.stop()

    def test_summon_start_reports_unsupported_platform(self) -> None:
        hk = SummonHotkey()
        self.assertFalse(hk.start(0.1))
        status = hk.status()
        self.assertFalse(status["supported"])
        self.assertFalse(status["enabled"])
        self.assertEqual(status["error_code"], "UNSUPPORTED_PLATFORM")
        self.assertIn("唤起热键", status["error_message"])
        hk.stop()

    def test_probe_reports_unsupported_platform(self) -> None:
        result = probe_hotkey("ctrl+alt+shift+f9")
        self.assertFalse(result["supported"])
        self.assertFalse(result["available"])
        self.assertEqual(result["error_code"], "UNSUPPORTED_PLATFORM")


class ControlPlaneEmergencyStopTests(unittest.TestCase):
    def test_emergency_stop_stops_a_running_task_and_records_audit(self) -> None:
        plane, driver = make_blocking_plane()
        try:
            created = plane.create_task(goal="阻塞任务", mode="act", provider_id="demo")
            task_id = created["id"]
            self.assertTrue(driver.entered.wait(2.0))
            started = time.monotonic()
            result = plane.emergency_stop()
            self.assertEqual(result["by"], "emergency_hotkey")
            self.assertEqual(result["stopped_count"], 1)
            self.assertEqual(result["stopped_task_ids"], [task_id])
            self.assertIsNotNone(result["triggered_at"])

            self.assertTrue(driver.finished.wait(1.0))
            self.assertIsNotNone(driver.cancelled_at)
            self.assertLess(driver.cancelled_at - started, 0.5)
            # Stop sets the task status before the worker records the driver's result.
            wait_until(lambda: "action.completed" in event_types(plane, task_id))
            task = wait_for(plane, task_id, {"stopped", "failed", "completed"})
            self.assertEqual(task["status"], "stopped")
            self.assertEqual(task["verification"], "unverified")
            self.assertIsNone(task["error_code"])
            self.assertIn("紧急停止", task["result_summary"])
            self.assertEqual(task["plan"][0]["state"], "failed")
            self.assertEqual(task["plan"][0]["error_code"], "STOPPED")
            self.assertEqual(task["plan"][1]["state"], "pending")

            self.assertEqual(driver.calls, ["wait"])

            events = plane.get_events(task_id)["events"]
            stopped_events = [event for event in events if event["type"] == "task.stopped"]
            self.assertEqual(len(stopped_events), 1)
            self.assertEqual(stopped_events[0]["payload"]["by"], "emergency_hotkey")
            info = plane.system_info()["emergency_stop"]
            self.assertEqual(info["emergency_stop_count"], 1)
            self.assertIsNotNone(info["last_emergency_stop_at"])
        finally:
            plane.shutdown()

    def test_emergency_stop_stops_queued_tasks_too(self) -> None:
        plane, driver = make_blocking_plane()
        try:
            first = plane.create_task(goal="阻塞任务", mode="act", provider_id="demo")
            self.assertTrue(driver.entered.wait(2.0))
            second = plane.create_task(goal="排队任务", mode="act", provider_id="demo")
            self.assertEqual(plane.get_task(second["id"])["status"], "queued")
            result = plane.emergency_stop()
            self.assertEqual(result["stopped_count"], 2)
            self.assertEqual(set(result["stopped_task_ids"]), {first["id"], second["id"]})
            self.assertEqual(plane.get_task(first["id"])["status"], "stopped")
            queued = plane.get_task(second["id"])
            self.assertEqual(queued["status"], "stopped")
            self.assertIn("紧急停止", queued["result_summary"])
            self.assertEqual(queued["plan"], [])
            self.assertEqual(driver.calls, ["wait"])
            stopped_event = next(
                event for event in plane.get_events(second["id"])["events"] if event["type"] == "task.stopped"
            )
            self.assertEqual(stopped_event["payload"]["by"], "emergency_hotkey")
            self.assertNotIn("action.started", [event["type"] for event in plane.get_events(second["id"])["events"]])
        finally:
            plane.shutdown()

    def test_emergency_stop_cancels_waiting_approval_and_invalidates_it(self) -> None:
        plane = new_plane()
        try:
            created = plane.create_task(goal="给团队发送消息：紧急停止后不要发送", mode="act", provider_id="demo")
            waiting = wait_for(plane, created["id"], {"waiting_approval"})
            pending = waiting["pending_approval"]
            result = plane.emergency_stop()
            self.assertEqual(result["stopped_count"], 1)
            stopped = plane.get_task(waiting["id"])
            self.assertEqual(stopped["status"], "stopped")
            self.assertIsNone(stopped["pending_approval"])
            self.assertEqual(stopped["plan"][2]["state"], "pending")
            self.assertEqual(stopped["plan"][2]["result_summary"], "任务已停止，动作未执行。")
            with self.assertRaises(AppError) as ctx:
                plane.resolve_approval(
                    waiting["id"],
                    step_seq=pending["step_seq"],
                    action_hash_value=pending["action_hash"],
                    decision="approve_once",
                )
            self.assertEqual(ctx.exception.code, "NO_PENDING_APPROVAL")
            self.assertEqual(plane.driver.snapshot()["messages"]["outbox"], [])
        finally:
            plane.shutdown()

    def test_emergency_stop_cancels_a_paused_task(self) -> None:
        plane, driver = make_blocking_plane()
        try:
            created = plane.create_task(goal="阻塞任务", mode="act", provider_id="demo")
            self.assertTrue(driver.entered.wait(2.0))
            paused = plane.pause_task(created["id"])
            self.assertEqual(paused["status"], "paused")
            result = plane.emergency_stop()
            self.assertEqual(result["stopped_count"], 1)
            task = wait_for(plane, created["id"], {"stopped", "failed", "completed"})
            self.assertEqual(task["status"], "stopped")
            self.assertIn("紧急停止", task["result_summary"])
            self.assertTrue(driver.finished.wait(1.0))
        finally:
            plane.shutdown()

    def test_emergency_stop_with_nothing_active_is_a_no_op_and_not_a_latch(self) -> None:
        plane = new_plane()
        try:
            result = plane.emergency_stop()
            self.assertEqual(result["stopped_count"], 0)
            self.assertEqual(result["stopped_task_ids"], [])
            self.assertEqual(result["by"], "emergency_hotkey")
            self.assertIsNotNone(result["triggered_at"])
            plane.emergency_stop(by="manual")
            info = plane.system_info()["emergency_stop"]
            self.assertEqual(info["emergency_stop_count"], 2)
            self.assertIsNotNone(info["last_emergency_stop_at"])
            # A new task after the emergency stop still runs normally.
            created = plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="demo")
            done = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(done["status"], "completed")
            self.assertEqual(done["verification"], "verified")
        finally:
            plane.shutdown()

    def test_system_info_reports_emergency_stop_state_without_a_controller(self) -> None:
        plane = new_plane()
        try:
            info = plane.system_info()["emergency_stop"]
            self.assertEqual(info["supported"], IS_WINDOWS)
            self.assertFalse(info["enabled"])
            self.assertIsNone(info["hotkey"])
            self.assertIsNone(info["hotkey_label"])
            self.assertEqual(info["default_hotkey"], DEFAULT_HOTKEY)
            self.assertEqual(info["trigger_count"], 0)
            self.assertIsNone(info["last_triggered_at"])
            self.assertIsNone(info["last_emergency_stop_at"])
            self.assertEqual(info["emergency_stop_count"], 0)
            self.assertIsNone(info["error_code"])
            self.assertIsNone(info["error_message"])
        finally:
            plane.shutdown()

    def test_attached_controller_status_is_exposed_and_stopped_on_shutdown(self) -> None:
        class FakeController:
            def __init__(self) -> None:
                self.stop_calls = 0

            def status(self) -> dict[str, Any]:
                return {
                    "supported": True,
                    "enabled": True,
                    "hotkey": "ctrl+alt+shift+f9",
                    "hotkey_label": "Ctrl+Alt+Shift+F9",
                    "trigger_count": 2,
                    "last_triggered_at": "2026-12-27T00:00:00.000Z",
                    "error_code": None,
                    "error_message": None,
                }

            def stop(self) -> None:
                self.stop_calls += 1

        plane = new_plane()
        controller = FakeController()
        plane.attach_emergency_hotkey(controller)
        info = plane.system_info()["emergency_stop"]
        self.assertTrue(info["enabled"])
        self.assertEqual(info["hotkey"], "ctrl+alt+shift+f9")
        self.assertEqual(info["trigger_count"], 2)
        self.assertEqual(info["default_hotkey"], DEFAULT_HOTKEY)
        self.assertIsNone(info["last_emergency_stop_at"])
        plane.shutdown()
        self.assertEqual(controller.stop_calls, 1)

    def test_system_info_reports_summon_hotkey_state_without_a_controller(self) -> None:
        plane = new_plane()
        try:
            info = plane.system_info()["summon_hotkey"]
            self.assertEqual(info["supported"], IS_WINDOWS)
            self.assertFalse(info["enabled"])
            self.assertIsNone(info["hotkey"])
            self.assertIsNone(info["hotkey_label"])
            self.assertEqual(info["default_hotkey"], DEFAULT_SUMMON_HOTKEY)
            self.assertEqual(info["trigger_count"], 0)
            self.assertIsNone(info["last_triggered_at"])
            self.assertIsNone(info["error_code"])
            self.assertIsNone(info["error_message"])
        finally:
            plane.shutdown()

    def test_attached_summon_controller_status_is_exposed_and_stopped_on_shutdown(self) -> None:
        class FakeController:
            def __init__(self) -> None:
                self.stop_calls = 0

            def status(self) -> dict[str, Any]:
                return {
                    "supported": True,
                    "enabled": True,
                    "hotkey": "ctrl+alt+space",
                    "hotkey_label": "Ctrl+Alt+Space",
                    "trigger_count": 3,
                    "last_triggered_at": "2026-12-27T00:00:00.000Z",
                    "error_code": None,
                    "error_message": None,
                }

            def stop(self) -> None:
                self.stop_calls += 1

        plane = new_plane()
        controller = FakeController()
        plane.attach_summon_hotkey(controller)
        info = plane.system_info()["summon_hotkey"]
        self.assertTrue(info["enabled"])
        self.assertEqual(info["hotkey"], "ctrl+alt+space")
        self.assertEqual(info["trigger_count"], 3)
        self.assertEqual(info["default_hotkey"], DEFAULT_SUMMON_HOTKEY)
        plane.shutdown()
        self.assertEqual(controller.stop_calls, 1)

    def test_hotkey_trigger_invokes_emergency_stop(self) -> None:
        plane = new_plane()
        hk = EmergencyHotkey("ctrl+alt+shift+f9", on_trigger=lambda: plane.emergency_stop(by="emergency_hotkey"))
        plane.attach_emergency_hotkey(hk)
        try:
            hk.trigger()
            info = plane.system_info()["emergency_stop"]
            self.assertEqual(info["trigger_count"], 1)
            self.assertEqual(info["emergency_stop_count"], 1)
            self.assertIsNotNone(info["last_triggered_at"])
            self.assertIsNotNone(info["last_emergency_stop_at"])
            self.assertFalse(info["enabled"])  # never started on Windows, always False elsewhere
        finally:
            plane.shutdown()


class HotkeyCliTests(unittest.TestCase):
    def test_parser_defaults_to_the_documented_hotkey_and_accepts_off(self) -> None:
        parser = _build_parser()
        self.assertEqual(parser.parse_args(["serve"]).stop_hotkey, DEFAULT_HOTKEY)
        self.assertEqual(parser.parse_args(["serve", "--stop-hotkey", "off"]).stop_hotkey, "off")
        self.assertEqual(parser.parse_args(["serve", "--stop-hotkey", "ctrl+alt+shift+f9"]).stop_hotkey, "ctrl+alt+shift+f9")

    def test_serve_rejects_an_invalid_hotkey_before_starting(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main(["serve", "--stop-hotkey", "ctrl"])
        self.assertEqual(code, 2)
        self.assertIn("热键", stderr.getvalue())

    def test_parser_defaults_to_the_documented_summon_hotkey_and_accepts_off(self) -> None:
        parser = _build_parser()
        self.assertEqual(parser.parse_args(["serve"]).summon_hotkey, DEFAULT_SUMMON_HOTKEY)
        self.assertEqual(parser.parse_args(["serve", "--summon-hotkey", "off"]).summon_hotkey, "off")
        self.assertEqual(
            parser.parse_args(["serve", "--summon-hotkey", "ctrl+alt+f9"]).summon_hotkey,
            "ctrl+alt+f9",
        )

    def test_serve_rejects_invalid_or_conflicting_summon_hotkey_before_starting(self) -> None:
        for argv in (
            ["serve", "--summon-hotkey", "ctrl"],
            ["serve", "--summon-hotkey", DEFAULT_HOTKEY],
            ["serve", "--stop-hotkey", DEFAULT_SUMMON_HOTKEY],
            ["serve", "--stop-hotkey", "alt+ctrl+space", "--summon-hotkey", "ctrl+alt+space"],
        ):
            with self.subTest(argv=argv):
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    code = main(argv)
                self.assertEqual(code, 2)
                self.assertIn("热键", stderr.getvalue())

    def test_doctor_payload_reports_emergency_stop_capability(self) -> None:
        payload = _doctor_payload(Path("."), Path("."))
        emergency = payload["emergency_stop"]
        self.assertEqual(emergency["supported"], IS_WINDOWS)
        self.assertEqual(emergency["default_hotkey"], DEFAULT_HOTKEY)
        self.assertEqual(emergency["default_hotkey_label"], "Ctrl+Alt+Shift+Escape")
        self.assertIn("note", emergency)
        if not IS_WINDOWS:
            self.assertFalse(emergency["default_hotkey_available"])
            self.assertEqual(emergency["error_code"], "UNSUPPORTED_PLATFORM")
        summon = payload["summon_hotkey"]
        self.assertEqual(summon["supported"], IS_WINDOWS)
        self.assertEqual(summon["default_hotkey"], DEFAULT_SUMMON_HOTKEY)
        self.assertEqual(summon["default_hotkey_label"], "Ctrl+Alt+Space")
        self.assertIn("overlay=1", summon["note"])
        if not IS_WINDOWS:
            self.assertFalse(summon["default_hotkey_available"])
            self.assertEqual(summon["error_code"], "UNSUPPORTED_PLATFORM")


# ---------------------------------------------------------------------------
# Live Windows tests: real RegisterHotKey + SendInput keystrokes (opt-in only)
# ---------------------------------------------------------------------------

if IS_WINDOWS:  # pragma: no cover - exercised only on Windows

    import ctypes
    from ctypes import wintypes

    _ULONG_PTR = ctypes.c_size_t

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _MODIFIER_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10}

    def _send_hotkey(hotkey: Any) -> bool:
        """Press the modifier keys + key through SendInput so RegisterHotKey fires."""

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT

        def key(vk: int, up: bool = False) -> Any:
            return _INPUT(type=1, ki=_KEYBDINPUT(vk, 0, 0x0002 if up else 0, 0, 0))

        modifiers = [name for name in ("ctrl", "alt", "shift") if name in hotkey.modifiers]
        sequence: list[tuple[int, bool]] = [(_MODIFIER_VK[name], False) for name in modifiers]
        sequence.append((hotkey.win32_vk, False))
        sequence.append((hotkey.win32_vk, True))
        sequence.extend((_MODIFIER_VK[name], True) for name in reversed(modifiers))
        array = (_INPUT * len(sequence))(*(key(vk, up) for vk, up in sequence))
        sent = int(user32.SendInput(len(sequence), array, ctypes.sizeof(_INPUT)))
        return sent == len(sequence)


@unittest.skipUnless(LIVE_HOTKEY and IS_WINDOWS, "真实 Windows 热键集成测试默认跳过（需显式设置 OPENHANDRAIL_TEST_HOTKEY=1）")
class HotkeyLiveTests(unittest.TestCase):
    def test_register_conflict_is_reported_and_release_allows_reuse(self) -> None:
        first = EmergencyHotkey("ctrl+alt+shift+f8")
        second = EmergencyHotkey("ctrl+alt+shift+f8")
        try:
            self.assertTrue(first.start(), first.status())
            self.assertTrue(first.status()["enabled"])
            self.assertFalse(second.start(0.5))
            status = second.status()
            self.assertFalse(status["enabled"])
            self.assertEqual(status["error_code"], "HOTKEY_ALREADY_REGISTERED")
            self.assertIn("1409", status["error_message"])
            first.stop()
            self.assertFalse(first.status()["enabled"])
            self.assertTrue(second.start(), second.status())
            self.assertTrue(second.status()["enabled"])
            self.assertIsNone(second.status()["error_code"])
        finally:
            first.stop()
            second.stop()

    def test_simulated_hotkey_triggers_the_callback(self) -> None:
        hits: list[float] = []
        hk = EmergencyHotkey("ctrl+alt+shift+f9", on_trigger=lambda: hits.append(time.monotonic()))
        try:
            self.assertTrue(hk.start(), hk.status())
            self.assertTrue(_send_hotkey(hk.hotkey))
            wait_until(lambda: len(hits) == 1, timeout=2.0, message="hotkey did not trigger")
            status = hk.status()
            self.assertEqual(status["trigger_count"], 1)
            self.assertIsNotNone(status["last_triggered_at"])
        finally:
            hk.stop()

    def test_probe_reports_availability_and_conflicts(self) -> None:
        hk = EmergencyHotkey("ctrl+alt+shift+f7")
        try:
            free = probe_hotkey("ctrl+alt+shift+f7")
            self.assertTrue(free["supported"])
            self.assertTrue(free["available"], free)
            self.assertIsNone(free["error_code"])
            self.assertTrue(hk.start(), hk.status())
            busy = probe_hotkey("ctrl+alt+shift+f7")
            self.assertFalse(busy["available"])
            self.assertEqual(busy["error_code"], "HOTKEY_ALREADY_REGISTERED")
        finally:
            hk.stop()
        after = probe_hotkey("ctrl+alt+shift+f7")
        self.assertTrue(after["available"], after)

    def test_real_hotkey_stops_a_blocked_task_within_latency_budget(self) -> None:
        plane, driver = make_blocking_plane()
        hk = EmergencyHotkey(
            "ctrl+alt+shift+f10", on_trigger=lambda: plane.emergency_stop(by="emergency_hotkey")
        )
        try:
            created = plane.create_task(goal="阻塞任务", mode="act", provider_id="demo")
            task_id = created["id"]
            self.assertTrue(driver.entered.wait(2.0))
            self.assertTrue(hk.start(), hk.status())
            plane.attach_emergency_hotkey(hk)
            pressed_at = time.monotonic()
            self.assertTrue(_send_hotkey(hk.hotkey))
            task = wait_for(plane, task_id, {"stopped"}, timeout=2.0)
            self.assertEqual(task["status"], "stopped")
            self.assertIn("紧急停止", task["result_summary"])
            self.assertTrue(driver.finished.wait(1.0))
            self.assertIsNotNone(driver.cancelled_at)
            latency_ms = ((driver.cancelled_at or time.monotonic()) - pressed_at) * 1000
            print(f"\n[hotkey] SendInput → task cancel: {latency_ms:.1f} ms")
            self.assertLess(latency_ms, 500.0)
            events = plane.get_events(task_id)["events"]
            stopped_event = next(event for event in events if event["type"] == "task.stopped")
            self.assertEqual(stopped_event["payload"]["by"], "emergency_hotkey")
            info = plane.system_info()["emergency_stop"]
            self.assertTrue(info["enabled"])
            self.assertEqual(info["hotkey"], "ctrl+alt+shift+f10")
            self.assertEqual(info["trigger_count"], 1)
            self.assertEqual(info["emergency_stop_count"], 1)
        finally:
            hk.stop()
            plane.shutdown()


class HotkeyBackendPortTests(unittest.TestCase):
    def test_concrete_controls_implement_the_port(self) -> None:
        self.assertIsInstance(EmergencyHotkey(), HotkeyBackend)
        self.assertIsInstance(SummonHotkey(), HotkeyBackend)

    def test_parse_hotkey_is_still_pure_and_conflicts_are_refused(self) -> None:
        self.assertEqual(parse_hotkey("Ctrl + Alt + Shift + Esc").spec, "ctrl+alt+shift+escape")
        with self.assertRaises(HotkeyError):
            validate_hotkey_pair(parse_hotkey("ctrl+alt+space"), parse_hotkey("ctrl+alt+space"))

    def test_mac_hotkey_reports_unavailable_honestly(self) -> None:
        hk = MacHotkey("ctrl+alt+shift+f9")
        self.assertFalse(hk.start(0.1))
        status = hk.status()
        self.assertFalse(status["enabled"])
        self.assertTrue(status["error_code"])
        self.assertTrue(status["reason"])
        if not status["supported"]:
            self.assertEqual(status["error_code"], "UNSUPPORTED_PLATFORM")
        else:
            self.assertEqual(status["error_code"], "HOTKEY_BACKEND_UNAVAILABLE")

    def test_linux_hotkey_reports_unavailable_honestly(self) -> None:
        hk = LinuxHotkey("ctrl+alt+shift+f9")
        self.assertFalse(hk.start(0.1))
        status = hk.status()
        self.assertFalse(status["enabled"])
        self.assertTrue(status["error_code"])
        self.assertTrue(status["reason"])
        if not status["supported"]:
            self.assertEqual(status["error_code"], "UNSUPPORTED_PLATFORM")
        else:
            self.assertEqual(status["error_code"], "HOTKEY_BACKEND_UNAVAILABLE")

    def test_emergency_hotkey_is_deny_only(self) -> None:
        plane = new_plane()
        try:
            hk = EmergencyHotkey(
                "ctrl+alt+shift+f9",
                on_trigger=lambda: plane.emergency_stop(by="emergency_hotkey"),
            )
            plane.attach_emergency_hotkey(hk)
            hk.trigger()
            hk.trigger()
            info = plane.emergency_stop_info()
            self.assertEqual(info["trigger_count"], 2)
            self.assertEqual(info["emergency_stop_count"], 2)
            # 急停只停不启：全程未创建任何任务。
            self.assertEqual(plane.repo.unfinished_tasks(), [])
        finally:
            plane.shutdown()


if __name__ == "__main__":
    unittest.main()
