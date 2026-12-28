from __future__ import annotations

import os
import threading
import time
import unittest
from typing import Any, Callable
from unittest import mock

from handrail.cli import _doctor_payload, build_driver
from handrail.domain import ALLOWED_KEYS, Action, Plan, PlanStep
from handrail.drivers.windows_input import (
    EXTENDED_KEYS,
    IS_WINDOWS,
    KEY_VK,
    WHEEL_DELTA,
    InputError,
    click_point,
    element_fingerprint,
    ensure_actionable,
    identity_matches,
    locate_element,
    scroll_delta,
    utf16_units,
    value_readback_verdict,
    verify_foreground,
    window_center,
)
from handrail.drivers.windows_input_driver import (
    ACTIONS,
    ACTION_RESULT_CONTRACT,
    CROSS_ACTION_REJECTIONS,
    DRIVER_ID,
    WindowsInputDriver,
    input_supported,
)
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.helpers import wait_for, wait_until

WINDOW = {"hwnd": 0x1234, "pid": 4242, "title": "无标题 - 记事本", "process": "notepad.exe"}


def sample_elements() -> list[dict[str, Any]]:
    return [
        {
            "id": "uia-0",
            "role": "edit",
            "name": "文本编辑器",
            "automation_id": "edit1",
            "is_password": False,
            "enabled": True,
            "offscreen": False,
            "depth": 1,
            "bounds": {"left": 100, "top": 100, "right": 300, "bottom": 140},
        },
        {
            "id": "uia-1",
            "role": "button",
            "name": "确定",
            "automation_id": "ok",
            "is_password": False,
            "enabled": True,
            "offscreen": False,
            "depth": 1,
            "bounds": {"left": 100, "top": 200, "right": 200, "bottom": 230},
        },
        {
            "id": "uia-2",
            "role": "edit",
            "name": "••••••",
            "automation_id": "pwd",
            "is_password": True,
            "enabled": True,
            "offscreen": False,
            "depth": 1,
            "bounds": {"left": 100, "top": 300, "right": 300, "bottom": 340},
        },
    ]


class FakeBackend:
    """In-memory stand-in for ``Win32InputBackend``; records every low-level call."""

    def __init__(self, elements: list[dict[str, Any]] | None = None, **window: Any) -> None:
        self.elements = sample_elements() if elements is None else [dict(item) for item in elements]
        self.hwnd = int(window.get("hwnd", WINDOW["hwnd"]))
        self.pid = int(window.get("pid", WINDOW["pid"]))
        self.title = str(window.get("title", WINDOW["title"]))
        self.process = str(window.get("process", WINDOW["process"]))
        self.screen = tuple(window.get("screen", (1920, 1080)))
        self.rect = window.get("rect", {"left": 100, "top": 50, "right": 1100, "bottom": 650})
        rect = self.rect if isinstance(self.rect, dict) else None
        default_client = (
            {
                "left": rect["left"] + 8,
                "top": rect["top"] + 32,
                "width": max(1, rect["right"] - rect["left"] - 16),
                "height": max(1, rect["bottom"] - rect["top"] - 40),
            }
            if rect
            else None
        )
        self.client = window.get("client", default_client)
        self.minimized = bool(window.get("minimized", False))
        self.calls: list[tuple[Any, ...]] = []
        self.cursor = (-1, -1)
        self.observe_calls = 0
        self.observe_error: Exception | None = None
        self.foreground_override: dict[str, Any] | None = None
        self.cursor_lie: tuple[int, int] | None = None
        self.reject_unicode_at: int | None = None
        self.unicode_sent = 0
        self.on_unicode: Callable[[int], None] | None = None
        self.on_click: Callable[[], None] | None = None
        self.read_value_calls: list[tuple[str, str, str]] = []
        self.read_values: list[Any] = []
        self.read_value_error: Exception | None = None

    def observe(self, max_depth: int, max_elements: int) -> dict[str, Any]:
        self.observe_calls += 1
        if self.observe_error is not None:
            raise self.observe_error
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "pid": self.pid,
            "process": self.process,
            "screen": {"width": self.screen[0], "height": self.screen[1]},
            "elements": [dict(item) for item in self.elements],
            "truncated": False,
        }

    def focused(self):
        return self.elements[0] if self.elements else None

    def read_value(self, fingerprint: tuple[str, str, str]) -> str | None:
        self.read_value_calls.append(tuple(fingerprint))
        if self.read_value_error is not None:
            raise self.read_value_error
        if self.read_values:
            return self.read_values.pop(0)
        return None

    def client_area(self, hwnd: int) -> dict[str, int] | None:
        return dict(self.client) if isinstance(self.client, dict) else None

    def foreground(self) -> dict[str, Any]:
        if self.foreground_override is not None:
            return dict(self.foreground_override)
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "pid": self.pid,
            "process": self.process,
            "minimized": self.minimized,
            "rect": dict(self.rect) if self.rect else None,
        }

    def cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def move_cursor(self, x: int, y: int) -> None:
        self.cursor = self.cursor_lie if self.cursor_lie is not None else (x, y)
        self.calls.append(("move", x, y))

    def click(self) -> None:
        self.calls.append(("click",))
        if self.on_click is not None:
            self.on_click()

    def send_unicode(self, unit: int) -> None:
        index = self.unicode_sent
        if self.reject_unicode_at is not None and index == self.reject_unicode_at:
            raise InputError("INPUT_REJECTED", "SendInput 只接受了 0/2 个事件（测试注入）。")
        self.unicode_sent += 1
        self.calls.append(("unicode", unit))
        if self.on_unicode is not None:
            self.on_unicode(index)

    def send_key(self, vk: int, extended: bool) -> None:
        self.calls.append(("key", vk, extended))

    def wheel(self, delta: int, horizontal: bool) -> None:
        self.calls.append(("wheel", delta, horizontal))

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]


def make_driver(backend: FakeBackend | None = None, **kwargs: Any) -> tuple[WindowsInputDriver, FakeBackend]:
    fake = backend if backend is not None else FakeBackend()
    driver = WindowsInputDriver(backend=fake, type_delay=0, settle_delay=0, readback_wait=0, **kwargs)
    return driver, fake


class LocateElementTests(unittest.TestCase):
    def test_same_id_and_fingerprint_returns_fresh_element(self) -> None:
        snapshot = sample_elements()
        fresh = sample_elements()
        fresh[0] = {**fresh[0], "bounds": {"left": 110, "top": 100, "right": 310, "bottom": 140}}
        located = locate_element(snapshot, fresh, "uia-0")
        self.assertEqual(located["bounds"]["left"], 110)

    def test_fingerprint_survives_id_drift_when_match_is_unique(self) -> None:
        snapshot = sample_elements()
        fresh = sample_elements()
        # A new control appears before the others, so every per-frame ID shifts.
        fresh.insert(0, {"id": "uia-0", "role": "text", "name": "新提示", "automation_id": "", "is_password": False})
        for index, item in enumerate(fresh):
            item["id"] = f"uia-{index}"
        located = locate_element(snapshot, fresh, "uia-1")  # was 确定 at uia-1, now uia-2
        self.assertEqual(located["name"], "确定")
        self.assertEqual(located["id"], "uia-2")

    def test_reused_id_with_changed_fingerprint_is_refused(self) -> None:
        snapshot = sample_elements()
        fresh = sample_elements()
        fresh[0]["name"] = "其他控件"
        with self.assertRaises(InputError) as ctx:
            locate_element(snapshot, fresh, "uia-0")
        self.assertEqual(ctx.exception.code, "ELEMENT_CHANGED")

    def test_fingerprint_fallback_requires_a_unique_match(self) -> None:
        snapshot = sample_elements()
        fresh = sample_elements()
        twin = {**fresh[1], "id": "uia-3"}
        fresh[1] = twin  # the old uia-1 slot no longer exists; two twins match instead
        fresh.append({**twin, "id": "uia-4"})
        with self.assertRaises(InputError) as ctx:
            locate_element(snapshot, fresh, "uia-1")
        self.assertEqual(ctx.exception.code, "ELEMENT_AMBIGUOUS")

    def test_same_id_with_unchanged_fingerprint_wins_over_duplicates(self) -> None:
        # Identical twins are indistinguishable by fingerprint; the fresh control
        # at the planned per-frame ID is still the best available identity.
        snapshot = sample_elements()
        fresh = sample_elements()
        fresh.append({**fresh[1], "id": "uia-3"})
        located = locate_element(snapshot, fresh, "uia-1")
        self.assertEqual(located["id"], "uia-1")

    def test_missing_snapshot_element_and_missing_fresh_match(self) -> None:
        snapshot = sample_elements()
        with self.assertRaises(InputError) as ctx:
            locate_element(snapshot, sample_elements(), "uia-99")
        self.assertEqual(ctx.exception.code, "ELEMENT_NOT_FOUND")

        fresh = [item for item in sample_elements() if item["id"] != "uia-0"]
        with self.assertRaises(InputError) as ctx:
            locate_element(snapshot, fresh, "uia-0")
        self.assertEqual(ctx.exception.code, "ELEMENT_CHANGED")

    def test_automation_id_distinguishes_same_named_controls(self) -> None:
        snapshot = sample_elements()
        fresh = sample_elements()
        twin = {**fresh[1], "id": "uia-3", "automation_id": "cancel", "name": "确定"}
        fresh.append(twin)
        located = locate_element(snapshot, fresh, "uia-1")
        self.assertEqual(located["automation_id"], "ok")

    def test_fingerprint_uses_role_name_and_automation_id(self) -> None:
        self.assertEqual(
            element_fingerprint({"role": "edit", "name": "x", "automation_id": "y", "depth": 7}),
            ("edit", "x", "y"),
        )


class RuntimeIdentityTests(unittest.TestCase):
    """Runtime-id identity lets a control be followed across renames and duplicate names."""

    def test_identity_prefers_runtime_id_when_both_sides_have_one(self) -> None:
        element = {"role": "edit", "name": "旧名", "automation_id": "edit1", "runtime_id": "42.100"}
        self.assertTrue(identity_matches(element, {**element, "name": "新名"}))
        self.assertFalse(identity_matches(element, {**element, "runtime_id": "42.200"}))
        # One side without a runtime id falls back to the fingerprint.
        no_rid = {"role": "edit", "name": "旧名", "automation_id": "edit1"}
        self.assertTrue(identity_matches(no_rid, {**no_rid, "runtime_id": "42.100"}))
        self.assertFalse(identity_matches(no_rid, {**no_rid, "name": "新名"}))

    def test_locate_element_follows_a_renamed_control_by_runtime_id(self) -> None:
        snapshot = sample_elements()
        snapshot[1]["runtime_id"] = "42.900"
        fresh = sample_elements()
        fresh[1]["runtime_id"] = "42.900"
        fresh[1]["name"] = "已改名"
        located = locate_element(snapshot, fresh, "uia-1")
        self.assertEqual(located["name"], "已改名")

    def test_locate_element_distinguishes_same_named_twins_by_runtime_id(self) -> None:
        snapshot = sample_elements()
        snapshot[1]["runtime_id"] = "42.901"
        fresh = sample_elements()
        planned = {**fresh[1], "id": "uia-3", "runtime_id": "42.901"}
        twin = {**fresh[1], "id": "uia-4", "runtime_id": "42.902"}
        fresh = [fresh[0], fresh[2], twin, planned]
        located = locate_element(snapshot, fresh, "uia-1")
        self.assertEqual(located["id"], "uia-3")
        self.assertEqual(located["runtime_id"], "42.901")

    def test_locate_element_refuses_a_recreated_control_with_a_new_runtime_id(self) -> None:
        snapshot = sample_elements()
        snapshot[1]["runtime_id"] = "42.901"
        fresh = sample_elements()
        fresh[1]["runtime_id"] = "42.999"
        with self.assertRaises(InputError) as ctx:
            locate_element(snapshot, fresh, "uia-1")
        self.assertEqual(ctx.exception.code, "ELEMENT_CHANGED")


class ClickPointTests(unittest.TestCase):
    def test_center_of_bounding_box(self) -> None:
        element = {"bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40}}
        self.assertEqual(click_point(element, 1920, 1080), (20, 30))

    def test_missing_or_degenerate_bounds_are_refused(self) -> None:
        bad = [
            None,
            {"left": 10, "top": 10, "right": 10, "bottom": 40},
            {"left": 10, "top": 40, "right": 30, "bottom": 40},
            {"left": True, "top": 0, "right": 10, "bottom": 10},
            {"left": 0, "top": 0, "right": "10", "bottom": 10},
            {"left": 0, "top": 0},
        ]
        for bounds in bad:
            with self.subTest(bounds=bounds):
                with self.assertRaises(InputError) as ctx:
                    click_point({"bounds": bounds}, 1920, 1080)
                self.assertEqual(ctx.exception.code, "ELEMENT_NOT_VISIBLE")

    def test_center_outside_primary_screen_is_refused(self) -> None:
        offscreen = {"bounds": {"left": -400, "top": 10, "right": -200, "bottom": 50}}
        with self.assertRaises(InputError) as ctx:
            click_point(offscreen, 1920, 1080)
        self.assertEqual(ctx.exception.code, "ELEMENT_OFFSCREEN")

        # Partially visible with the center on screen is allowed.
        partial = {"bounds": {"left": -100, "top": 10, "right": 101, "bottom": 50}}
        self.assertEqual(click_point(partial, 1920, 1080), (0, 30))


class ForegroundTests(unittest.TestCase):
    def test_same_window_is_accepted(self) -> None:
        verify_foreground(WINDOW, {"hwnd": WINDOW["hwnd"], "pid": WINDOW["pid"], "minimized": False})

    def test_changed_window_or_process_is_refused(self) -> None:
        for current in (
            {"hwnd": 0x9999, "pid": WINDOW["pid"], "minimized": False},
            {"hwnd": WINDOW["hwnd"], "pid": 1, "minimized": False},
            {"hwnd": 0, "pid": 0, "minimized": False},
        ):
            with self.subTest(current=current):
                with self.assertRaises(InputError) as ctx:
                    verify_foreground(WINDOW, current)
                self.assertEqual(ctx.exception.code, "TARGET_WINDOW_CHANGED")

    def test_minimized_window_is_refused(self) -> None:
        with self.assertRaises(InputError) as ctx:
            verify_foreground(WINDOW, {"hwnd": WINDOW["hwnd"], "pid": WINDOW["pid"], "minimized": True})
        self.assertEqual(ctx.exception.code, "TARGET_WINDOW_MINIMIZED")

    def test_unbound_observation_is_refused(self) -> None:
        with self.assertRaises(InputError) as ctx:
            verify_foreground({"hwnd": 0, "pid": 0}, {"hwnd": 0, "pid": 0, "minimized": False})
        self.assertEqual(ctx.exception.code, "TARGET_WINDOW_CHANGED")


class EncodingAndKeyTests(unittest.TestCase):
    def test_utf16_units_for_ascii_bmp_and_surrogate_pairs(self) -> None:
        self.assertEqual(utf16_units("A"), (0x41,))
        self.assertEqual(utf16_units("中"), (0x4E2D,))
        self.assertEqual(utf16_units("😀"), (0xD83D, 0xDE00))
        self.assertEqual(utf16_units("A中😀"), (0x41, 0x4E2D, 0xD83D, 0xDE00))
        self.assertEqual(utf16_units(""), ())
        with self.assertRaises(UnicodeEncodeError):
            utf16_units("\ud800")

    def test_key_map_covers_exactly_the_allowlisted_keys(self) -> None:
        self.assertEqual(set(KEY_VK), set(ALLOWED_KEYS))
        self.assertTrue(EXTENDED_KEYS <= set(KEY_VK))
        self.assertEqual(KEY_VK["ENTER"], 0x0D)
        self.assertEqual(KEY_VK["ARROW_DOWN"], 0x28)
        self.assertEqual(KEY_VK["ARROW_LEFT"], 0x25)

    def test_scroll_delta_maps_direction_and_amount(self) -> None:
        self.assertEqual(scroll_delta("up", 1), (False, WHEEL_DELTA))
        self.assertEqual(scroll_delta("down", 3), (False, -WHEEL_DELTA))
        self.assertEqual(scroll_delta("right", 2), (True, WHEEL_DELTA))
        self.assertEqual(scroll_delta("left", 1), (True, -WHEEL_DELTA))
        for direction, amount in (("up", 0), ("up", 11), ("up", True), ("up", "2"), ("diagonal", 1)):
            with self.subTest(direction=direction, amount=amount):
                with self.assertRaises(InputError) as ctx:
                    scroll_delta(direction, amount)
                self.assertEqual(ctx.exception.code, "INVALID_SCROLL")

    def test_window_center_uses_rect_and_refuses_missing_rect(self) -> None:
        rect = {"left": 100, "top": 50, "right": 1100, "bottom": 650}
        self.assertEqual(window_center(rect, 1920, 1080), (600, 350))
        with self.assertRaises(InputError) as ctx:
            window_center(None, 1920, 1080)
        self.assertEqual(ctx.exception.code, "WINDOW_RECT_UNAVAILABLE")


class ActionableTests(unittest.TestCase):
    def test_enabled_and_offscreen_flags_are_enforced(self) -> None:
        ensure_actionable({"enabled": True, "offscreen": False})
        ensure_actionable({})  # unknown flags are treated as actionable
        with self.assertRaises(InputError) as ctx:
            ensure_actionable({"enabled": False, "offscreen": False})
        self.assertEqual(ctx.exception.code, "ELEMENT_DISABLED")
        with self.assertRaises(InputError) as ctx:
            ensure_actionable({"enabled": True, "offscreen": True})
        self.assertEqual(ctx.exception.code, "ELEMENT_OFFSCREEN")


class ScriptedProvider:
    """Duck-typed ModelProvider returning a fixed plan of (title, action dict)."""

    def __init__(self, steps: list[tuple[str, dict[str, Any]]]) -> None:
        self._steps = steps

    def plan(self, goal: str, observation: Any) -> Plan:
        return Plan(
            summary="scripted plan for tests",
            steps=tuple(PlanStep(title, Action.from_dict(action)) for title, action in self._steps),
        )


def new_plane(driver: WindowsInputDriver, provider: ScriptedProvider) -> ControlPlane:
    plane = ControlPlane(Repository(":memory:"), driver=driver)
    plane._provider_locked = lambda provider_id: provider  # type: ignore[method-assign]
    return plane


@mock.patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
class WindowsInputDriverTests(unittest.TestCase):
    def test_capabilities_are_explicit_about_real_input_and_no_open_app(self) -> None:
        caps = WindowsInputDriver().capabilities()
        self.assertEqual(caps.id, DRIVER_ID)
        self.assertEqual(caps.id, "windows-input")
        self.assertTrue(caps.real_input)
        self.assertTrue(caps.experimental)
        self.assertEqual(caps.verification, "value_pattern")
        self.assertEqual(caps.actions, ACTIONS)
        self.assertNotIn("open_app", caps.actions)
        self.assertIn("uia_control_tree", caps.perception)

    def test_limits_are_clamped(self) -> None:
        driver = WindowsInputDriver(max_depth=0, max_elements=999)
        self.assertEqual(driver.max_depth, 1)
        self.assertEqual(driver.max_elements, 200)
        driver = WindowsInputDriver(max_depth=99, max_elements=0)
        self.assertEqual(driver.max_depth, 12)
        self.assertEqual(driver.max_elements, 1)

    def test_observe_binds_window_snapshot_and_exposes_supported_actions(self) -> None:
        driver, fake = make_driver()
        observation = driver.observe()
        self.assertEqual(observation.driver_id, DRIVER_ID)
        self.assertEqual(observation.app, "notepad.exe")
        self.assertEqual(len(observation.elements), 3)
        self.assertEqual(observation.state["supported_actions"], list(ACTIONS))
        self.assertTrue(observation.state["real_input"])
        self.assertTrue(observation.state["target_bound"])
        self.assertEqual(observation.state["window"]["hwnd"], WINDOW["hwnd"])
        self.assertIn("受控输入已绑定", observation.summary)
        self.assertIn("文本编辑器", observation.untrusted_content)

    def test_observe_maps_uia_errors_to_typed_app_errors(self) -> None:
        from handrail.domain import AppError
        from handrail.drivers.windows_uia import UiaError

        fake = FakeBackend()
        fake.observe_error = UiaError("UIA_UNAVAILABLE", "UIA 会话不可用")
        driver, _ = make_driver(fake)
        with self.assertRaises(AppError) as ctx:
            driver.observe()
        self.assertEqual(ctx.exception.code, "UIA_UNAVAILABLE")
        self.assertEqual(ctx.exception.status, 503)

        fake.observe_error = UiaError("UIA_CALL_FAILED", "调用失败")
        with self.assertRaises(AppError) as ctx:
            driver.observe()
        self.assertEqual(ctx.exception.status, 400)

    def test_execute_before_observe_is_refused(self) -> None:
        driver, fake = make_driver()
        result = driver.execute(Action.from_dict({"type": "press_key", "key": "ENTER"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "OBSERVATION_REQUIRED")
        self.assertEqual(fake.calls, [])

    def test_open_app_is_not_supported(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(Action.from_dict({"type": "open_app", "app": "notepad"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "UNSUPPORTED_ACTION")
        self.assertEqual(fake.calls, [])

    def test_wait_honours_stop_event(self) -> None:
        driver, fake = make_driver()
        result = driver.execute(Action.from_dict({"type": "wait", "amount": 0}), threading.Event())
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)

        cancel = threading.Event()
        cancel.set()
        stopped = driver.execute(Action.from_dict({"type": "wait", "amount": 1}), cancel)
        self.assertFalse(stopped.executed)
        self.assertEqual(stopped.error_code, "STOPPED")

    def test_click_rechecks_fresh_snapshot_and_never_claims_verification(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        self.assertEqual(fake.observe_calls, 1)
        result = driver.execute(
            Action.from_dict({"type": "click_element", "element_id": "uia-1", "label": "确定"}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        self.assertIn("未做状态验证", result.summary)
        self.assertIn("确定", result.summary)
        # A fresh UIA read precedes the click: uia-1 确定 -> center of (100,200)-(200,230) is (150,215).
        self.assertEqual(fake.observe_calls, 2)
        self.assertEqual(fake.calls, [("move", 150, 215), ("click",)])

    def test_click_refuses_when_foreground_window_changed(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.foreground_override = {"hwnd": 0x9999, "pid": 1, "minimized": False, "rect": fake.rect}
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "TARGET_WINDOW_CHANGED")
        self.assertEqual(fake.calls, [])

    def test_click_refuses_when_target_window_minimized(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.minimized = True
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "TARGET_WINDOW_MINIMIZED")
        self.assertEqual(fake.calls, [])

    def test_click_refuses_when_element_changed_or_ambiguous(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.elements[1]["name"] = "取消"
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_CHANGED")
        self.assertEqual(fake.calls, [])

        driver2, fake2 = make_driver()
        driver2.observe()
        twin = {**fake2.elements[1], "id": "uia-3"}
        fake2.elements[1] = twin
        fake2.elements.append({**twin, "id": "uia-4"})
        result = driver2.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_AMBIGUOUS")
        self.assertEqual(fake2.calls, [])

    def test_click_refuses_offscreen_element_and_never_moves_cursor(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.elements[1]["bounds"] = {"left": 5000, "top": 5000, "right": 5100, "bottom": 5100}
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_OFFSCREEN")
        self.assertEqual(fake.calls, [])

    def test_click_refuses_controls_reported_disabled_or_offscreen(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.elements[1]["enabled"] = False
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_DISABLED")
        self.assertEqual(fake.calls, [])

        driver2, fake2 = make_driver()
        driver2.observe()
        fake2.elements[1]["offscreen"] = True
        result = driver2.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_OFFSCREEN")
        self.assertEqual(fake2.calls, [])

    def test_type_text_refuses_disabled_field_without_input(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.elements[0]["enabled"] = False
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "hi"}), threading.Event()
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_DISABLED")
        self.assertEqual(fake.calls, [])

    def test_observation_timeout_is_reported_with_a_distinct_code(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        driver, fake = make_driver()
        driver.observe()
        fake.observe_error = UiaError("UIA_TIMEOUT", "UI Automation 观察超时（3 秒）")
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "OBSERVATION_TIMEOUT")
        self.assertEqual(fake.calls, [])

    def test_click_aborts_when_cursor_did_not_land_on_target(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.cursor_lie = (5, 5)
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "CURSOR_TARGET_MISMATCH")
        self.assertNotIn("click", fake.kinds())

    def test_click_stop_event_wins_before_any_input(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        cancel = threading.Event()
        cancel.set()
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), cancel)
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "STOPPED")
        self.assertEqual(fake.calls, [])

    def test_click_refuses_when_fresh_observation_fails(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        driver, fake = make_driver()
        driver.observe()
        fake.observe_error = UiaError("UIA_CALL_FAILED", "调用失败")
        result = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "OBSERVATION_FAILED")
        self.assertEqual(fake.calls, [])

    def test_type_text_clicks_to_focus_then_sends_utf16_units(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "A中😀", "label": "文本编辑器"}),
            threading.Event(),
        )
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        self.assertIn("3 个字符", result.summary)
        self.assertIn("4 个 UTF-16 单元", result.summary)
        self.assertEqual(
            fake.calls,
            [("move", 200, 120), ("click",), ("unicode", 0x41), ("unicode", 0x4E2D), ("unicode", 0xD83D), ("unicode", 0xDE00)],
        )

    def test_type_text_refuses_password_fields_without_any_input(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-2", "text": "hunter2"}), threading.Event()
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "PASSWORD_FIELD_BLOCKED")
        self.assertNotIn("hunter2", result.summary)
        self.assertEqual(fake.calls, [])

    def test_type_text_refuses_non_editable_roles(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-1", "text": "hello"}), threading.Event()
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_NOT_EDITABLE")
        self.assertEqual(fake.calls, [])

    def test_type_text_refuses_lone_surrogates_before_clicking(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "\ud800bad"}), threading.Event()
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "INVALID_TEXT")
        self.assertEqual(fake.calls, [])

    def test_type_text_stops_between_units_when_task_is_stopped(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        cancel = threading.Event()
        fake.on_unicode = lambda index: cancel.set()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "ABC"}), cancel
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "STOPPED")
        self.assertIn("已发送 1/3 个 UTF-16 单元后中止", result.summary)
        self.assertEqual([call for call in fake.calls if call[0] == "unicode"], [("unicode", 0x41)])

    def test_type_text_aborts_when_foreground_changes_mid_typing(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        calls = {"n": 0}

        def switch_window(_index: int) -> None:
            calls["n"] += 1
            fake.foreground_override = {"hwnd": 0x9999, "pid": 1, "minimized": False, "rect": fake.rect}

        fake.on_unicode = switch_window
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "AB"}), threading.Event()
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "TARGET_WINDOW_CHANGED")
        self.assertIn("已发送 1/2 个 UTF-16 单元后中止", result.summary)
        self.assertEqual([call for call in fake.calls if call[0] == "unicode"], [("unicode", 0x41)])

    def test_type_text_reports_partial_delivery_when_sendinput_rejects(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.reject_unicode_at = 1
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "ABC"}), threading.Event()
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "INPUT_REJECTED")
        self.assertIn("已发送 1/3 个 UTF-16 单元后", result.summary)
        self.assertIn("第 2 个字符被系统拒绝", result.summary)
        self.assertEqual([call for call in fake.calls if call[0] == "unicode"], [("unicode", 0x41)])

    def test_press_key_uses_allowlist_and_extended_flags(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(Action.from_dict({"type": "press_key", "key": "ENTER"}), threading.Event())
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        result = driver.execute(Action.from_dict({"type": "press_key", "key": "ARROW_DOWN"}), threading.Event())
        self.assertTrue(result.executed)
        self.assertEqual(fake.calls, [("key", 0x0D, False), ("key", 0x28, True)])

    def test_press_key_refuses_after_foreground_change(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.foreground_override = {"hwnd": 0x9999, "pid": 1, "minimized": False}
        result = driver.execute(Action.from_dict({"type": "press_key", "key": "TAB"}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "TARGET_WINDOW_CHANGED")
        self.assertEqual(fake.calls, [])

    def test_scroll_aims_at_window_center_and_sends_one_wheel_event_per_notch(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "scroll", "direction": "down", "amount": 3}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        self.assertEqual(
            fake.calls,
            [("move", 600, 350), ("wheel", -120, False), ("wheel", -120, False), ("wheel", -120, False)],
        )
        fake.calls.clear()
        result = driver.execute(Action.from_dict({"type": "scroll", "direction": "right", "amount": 1}), threading.Event())
        self.assertTrue(result.executed)
        self.assertEqual(fake.calls, [("move", 600, 350), ("wheel", 120, True)])

    def test_scroll_refuses_without_window_rect(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.rect = None
        result = driver.execute(Action.from_dict({"type": "scroll", "direction": "down", "amount": 1}), threading.Event())
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "WINDOW_RECT_UNAVAILABLE")
        self.assertEqual(fake.calls, [])

    def test_cli_build_driver_selects_windows_input_only_on_supported_platforms(self) -> None:
        with mock.patch("handrail.cli.input_supported", return_value=True):
            self.assertIsInstance(build_driver("windows-input"), WindowsInputDriver)
        with mock.patch("handrail.cli.input_supported", return_value=False):
            with self.assertRaises(ValueError):
                build_driver("windows-input")

    def test_doctor_payload_reports_controlled_input_preview_only(self) -> None:
        from pathlib import Path

        payload = _doctor_payload(Path("."), Path("."))
        block = payload["input_control"]
        self.assertEqual(block["status"], "preview" if input_supported() else "unavailable")
        self.assertEqual(block["supported"], input_supported())
        self.assertTrue(block["real_input"])
        self.assertNotIn("open_app", block["actions"])
        self.assertIn("windows-input", block["note"])
        self.assertEqual(payload["release_channel"], "v0.4-beta")
        # The read-only observer block stays accurate: it is not an input capability.
        self.assertFalse(payload["uia_observer"]["real_input"])


class ValueReadbackVerdictTests(unittest.TestCase):
    def test_verdict_requires_exactly_before_plus_typed(self) -> None:
        self.assertEqual(value_readback_verdict("", "hi", "hi"), "match")
        self.assertEqual(value_readback_verdict("ab", "中文", "ab中文"), "match")
        self.assertEqual(value_readback_verdict("", "hi", "hi "), "mismatch")
        self.assertEqual(value_readback_verdict("ab", "hi", "hi"), "mismatch")
        self.assertEqual(value_readback_verdict("ab", "hi", "ab"), "mismatch")
        self.assertEqual(value_readback_verdict(None, "hi", "hi"), "unavailable")
        self.assertEqual(value_readback_verdict("", "hi", None), "unavailable")
        self.assertEqual(value_readback_verdict(123, "hi", "123hi"), "unavailable")


@mock.patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
class ValueReadbackTests(unittest.TestCase):
    """type_text is verified only when the ValuePattern readback equals before + text."""

    def test_type_text_is_verified_when_readback_matches(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.read_values = ["", "你好"]
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "你好"}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertTrue(result.verified)
        self.assertIsNone(result.error_code)
        self.assertIn("ValuePattern 文本读回一致", result.summary)
        self.assertIn("已通过状态验证", result.summary)
        fingerprint = ("edit", "文本编辑器", "edit1")
        self.assertEqual(fake.read_value_calls, [fingerprint, fingerprint])
        self.assertEqual(
            [call for call in fake.calls if call[0] == "unicode"], [("unicode", 0x4F60), ("unicode", 0x597D)]
        )

    def test_verified_readback_accepts_pre_existing_text(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.read_values = ["已有", "已有追加"]
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "追加"}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertTrue(result.verified)

    def test_readback_mismatch_stays_unverified_without_echoing_text(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.read_values = ["TOPSECRET-BEFORE", "TOPSECRET-BEFORE" + "嗯" + "!"]
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "嗯"}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        self.assertIn("ValuePattern 文本读回与预期不一致", result.summary)
        self.assertIn("未通过状态验证", result.summary)
        self.assertNotIn("TOPSECRET", result.summary)
        self.assertNotIn("嗯", result.summary)

    def test_type_text_stays_unverified_when_readback_is_unavailable(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "abc"}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        self.assertIn("未能通过 ValuePattern 读回控件文本", result.summary)
        self.assertIn("未做状态验证", result.summary)
        self.assertEqual(len(fake.read_value_calls), 2)

    def test_readback_errors_do_not_break_or_verify_type_text(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.read_value_error = RuntimeError("TOPSECRET boom")
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "abc"}), threading.Event()
        )
        self.assertTrue(result.executed)
        self.assertFalse(result.verified)
        self.assertIn("未能通过 ValuePattern 读回控件文本", result.summary)
        self.assertNotIn("TOPSECRET", result.summary)

    def test_password_refusal_never_reads_the_value_pattern(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-2", "text": "hunter2"}), threading.Event()
        )
        self.assertEqual(result.error_code, "PASSWORD_FIELD_BLOCKED")
        self.assertEqual(fake.read_value_calls, [])

    def test_readback_is_skipped_when_typing_aborts(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        fake.read_values = ["", "ignored"]
        cancel = threading.Event()
        fake.on_unicode = lambda index: cancel.set()
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": "uia-0", "text": "ABC"}), cancel
        )
        self.assertEqual(result.error_code, "STOPPED")
        self.assertFalse(result.verified)
        self.assertEqual(len(fake.read_value_calls), 1)  # only the "before" read
        self.assertEqual(fake.read_values, ["ignored"])

    def test_readback_is_only_used_by_type_text(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        for payload in (
            {"type": "click_element", "element_id": "uia-1"},
            {"type": "press_key", "key": "TAB"},
            {"type": "scroll", "direction": "down", "amount": 1},
            {"type": "wait", "amount": 0},
        ):
            result = driver.execute(Action.from_dict(payload), threading.Event())
            self.assertTrue(result.executed, payload)
            self.assertFalse(result.verified, payload)
        self.assertEqual(fake.read_value_calls, [])


@mock.patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
class ActionResultContractTests(unittest.TestCase):
    """The declared ActionResult contract matches what execute() actually returns."""

    def test_contract_declares_every_advertised_action(self) -> None:
        self.assertEqual(set(ACTION_RESULT_CONTRACT), set(ACTIONS))
        self.assertEqual(ACTION_RESULT_CONTRACT["wait"], frozenset({"STOPPED"}))
        all_codes = set().union(*ACTION_RESULT_CONTRACT.values())
        self.assertTrue(all(code and code == code.upper() for code in all_codes))
        self.assertFalse(all_codes & CROSS_ACTION_REJECTIONS)
        self.assertEqual(CROSS_ACTION_REJECTIONS, {"UNSUPPORTED_ACTION", "UNSUPPORTED_PLATFORM"})

    def test_observation_timeout_belongs_only_to_the_reobserving_actions(self) -> None:
        self.assertIn("OBSERVATION_TIMEOUT", ACTION_RESULT_CONTRACT["click_element"])
        self.assertIn("OBSERVATION_TIMEOUT", ACTION_RESULT_CONTRACT["type_text"])
        for action_type in ("press_key", "scroll", "wait"):
            self.assertNotIn("OBSERVATION_TIMEOUT", ACTION_RESULT_CONTRACT[action_type])
        self.assertLessEqual(
            {"OBSERVATION_TIMEOUT", "OBSERVATION_FAILED", "SCREEN_UNKNOWN"},
            ACTION_RESULT_CONTRACT["click_element"] & ACTION_RESULT_CONTRACT["type_text"],
        )

    def test_success_and_cross_action_rejection_shapes(self) -> None:
        driver, fake = make_driver()
        driver.observe()
        ok = driver.execute(Action.from_dict({"type": "click_element", "element_id": "uia-1"}), threading.Event())
        self.assertTrue(ok.executed)
        self.assertFalse(ok.verified)
        self.assertIsNone(ok.error_code)
        self.assertTrue(ok.summary)

        rejected = driver.execute(Action.from_dict({"type": "open_app", "app": "notepad"}), threading.Event())
        self.assertFalse(rejected.executed)
        self.assertFalse(rejected.verified)
        self.assertIn(rejected.error_code, CROSS_ACTION_REJECTIONS)
        self.assertEqual(fake.calls, [("move", 150, 215), ("click",)])

    def test_observation_timeout_failure_matches_the_declared_contract(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        for action_type, payload in (
            ("click_element", {"type": "click_element", "element_id": "uia-1"}),
            ("type_text", {"type": "type_text", "element_id": "uia-0", "text": "hi"}),
        ):
            with self.subTest(action=action_type):
                driver, fake = make_driver()
                driver.observe()
                fake.observe_error = UiaError("UIA_TIMEOUT", "UI Automation 观察超时（3 秒）")
                result = driver.execute(Action.from_dict(payload), threading.Event())
                self.assertFalse(result.executed)
                self.assertFalse(result.verified)
                self.assertEqual(result.error_code, "OBSERVATION_TIMEOUT")
                self.assertIn(result.error_code, ACTION_RESULT_CONTRACT[action_type])
                self.assertIn("重新观察失败", result.summary)
                self.assertEqual(fake.calls, [])

    def test_actions_that_do_not_reobserve_ignore_a_backend_observation_timeout(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        driver, fake = make_driver()
        driver.observe()
        fake.observe_error = UiaError("UIA_TIMEOUT", "UI Automation 观察超时（3 秒）")
        for payload in (
            {"type": "press_key", "key": "TAB"},
            {"type": "scroll", "direction": "down", "amount": 1},
            {"type": "wait", "amount": 0},
        ):
            with self.subTest(action=payload["type"]):
                result = driver.execute(Action.from_dict(payload), threading.Event())
                self.assertTrue(result.executed)
                self.assertIsNone(result.error_code)
                self.assertNotIn("OBSERVATION_TIMEOUT", ACTION_RESULT_CONTRACT[payload["type"]])
        # press_key / scroll / wait never re-observe, so the armed timeout stays untouched.
        self.assertEqual(fake.observe_calls, 1)


@mock.patch("handrail.drivers.windows_input_driver.IS_WINDOWS", True)
class InputDriverControlPlaneTests(unittest.TestCase):
    def test_multi_step_plan_executes_and_stays_unverified(self) -> None:
        driver, fake = make_driver()
        provider = ScriptedProvider(
            [
                ("输入文本", {"type": "type_text", "element_id": "uia-0", "text": "你好"}),
                ("按退格", {"type": "press_key", "key": "BACKSPACE"}),
            ]
        )
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="在文本编辑器里输入你好", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(task["verification"], "unverified")
            self.assertIn("不视为已验证完成", task["result_summary"])
            self.assertTrue(all(step["state"] == "done" for step in task["plan"]))
            self.assertTrue(all(step["verification"] == "unverified" for step in task["plan"]))
            self.assertTrue(all("未做状态验证" in step["result_summary"] for step in task["plan"]))
            unicode_units = [call[1] for call in fake.calls if call[0] == "unicode"]
            self.assertEqual(unicode_units, list(utf16_units("你好")))
            self.assertIn(("key", 0x08, False), fake.calls)
            events = plane.get_events(task["id"])["events"]
            completed = [e["payload"] for e in events if e["type"] == "action.completed"]
            self.assertEqual(len(completed), 2)
            self.assertTrue(all(item["executed"] and item["verified"] is False for item in completed))
            info = plane.system_info()
            self.assertEqual(info["input_control"]["enabled"], True)
            self.assertEqual(info["input_control"]["real_desktop_input"], True)
            contract = info["input_control"]["result_contract"]
            self.assertEqual(set(contract), set(ACTIONS))
            self.assertIn("OBSERVATION_TIMEOUT", contract["click_element"])
            self.assertIn("OBSERVATION_TIMEOUT", contract["type_text"])
            self.assertNotIn("OBSERVATION_TIMEOUT", contract["wait"])
            self.assertEqual(info["uia_observer"]["enabled"], True)
        finally:
            plane.shutdown()

    def test_password_field_plan_fails_without_sending_any_input(self) -> None:
        driver, fake = make_driver()
        provider = ScriptedProvider([("填写密码", {"type": "type_text", "element_id": "uia-2", "text": "hunter2"})])
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="填写登录表单", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "PASSWORD_FIELD_BLOCKED")
            self.assertEqual(task["verification"], "unverified")
            step = task["plan"][0]
            self.assertEqual(step["state"], "failed")
            self.assertEqual(step["error_code"], "PASSWORD_FIELD_BLOCKED")
            self.assertTrue(all(item["state"] != "running" for item in task["plan"]))
            self.assertEqual(fake.calls, [])
            self.assertNotIn("hunter2", task["error_message"])
        finally:
            plane.shutdown()

    def test_hard_blocked_click_never_reaches_the_input_driver(self) -> None:
        driver, fake = make_driver()
        provider = ScriptedProvider(
            [("删除", {"type": "click_element", "element_id": "uia-1", "label": "永久删除文件"})]
        )
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="删除文件", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "POLICY_PROHIBITED")
            self.assertEqual(fake.calls, [])
        finally:
            plane.shutdown()

    def test_external_side_effect_click_waits_for_one_time_approval(self) -> None:
        driver, fake = make_driver()
        provider = ScriptedProvider(
            [("发送", {"type": "click_element", "element_id": "uia-1", "label": "发送消息"})]
        )
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="发送一条消息", mode="act", provider_id="demo")
            waiting = wait_for(plane, created["id"], {"waiting_approval", "failed", "completed"})
            self.assertEqual(waiting["status"], "waiting_approval")
            self.assertEqual(waiting["plan"][0]["decision"], "require_approval")
            self.assertEqual(waiting["plan"][0]["rule_id"], "approval.external_side_effect")
            self.assertEqual(fake.calls, [])
            pending = waiting["pending_approval"]
            plane.resolve_approval(
                waiting["id"],
                step_seq=pending["step_seq"],
                action_hash_value=pending["action_hash"],
                decision="approve_once",
            )
            task = wait_for(plane, waiting["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(task["verification"], "unverified")
            self.assertEqual(fake.calls, [("move", 150, 215), ("click",)])
        finally:
            plane.shutdown()

    def test_stop_during_typing_aborts_remaining_input_and_keeps_stopped_status(self) -> None:
        driver, fake = make_driver()
        provider = ScriptedProvider([("输入文本", {"type": "type_text", "element_id": "uia-0", "text": "ABCDE"})])
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="在文本编辑器里输入 ABCDE", mode="act", provider_id="demo")
            task_id = created["id"]
            holder: dict[str, Any] = {}

            def stop_after_first(_index: int) -> None:
                if "task" not in holder:
                    holder["task"] = plane.stop_task(task_id)

            fake.on_unicode = stop_after_first
            task = wait_for(plane, task_id, {"stopped", "failed", "completed"})
            self.assertEqual(task["status"], "stopped")
            self.assertEqual(task["verification"], "unverified")
            self.assertEqual(task["error_code"], None)
            step = task["plan"][0]
            self.assertEqual(step["state"], "failed")
            self.assertEqual(step["error_code"], "STOPPED")
            self.assertIn("已发送 1/5 个 UTF-16 单元后中止", step["result_summary"])
            unicode_units = [call[1] for call in fake.calls if call[0] == "unicode"]
            self.assertEqual(unicode_units, [0x41])
        finally:
            plane.shutdown()

    def test_plan_with_open_app_fails_honestly_before_any_input(self) -> None:
        driver, fake = make_driver()
        provider = ScriptedProvider([("打开记事本", {"type": "open_app", "app": "notepad"})])
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="打开记事本", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "UNSUPPORTED_ACTION")
            step = task["plan"][0]
            self.assertEqual(step["state"], "failed")
            self.assertEqual(step["error_code"], "UNSUPPORTED_ACTION")
            self.assertEqual(fake.calls, [])
        finally:
            plane.shutdown()

    def test_observation_timeout_fails_task_with_the_contract_error_code(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        driver, fake = make_driver()

        class ArmTimeoutOnPlan(ScriptedProvider):
            def plan(self, goal: str, observation: Any) -> Plan:
                # The planning observation succeeded; the next (pre-action) one times out.
                fake.observe_error = UiaError("UIA_TIMEOUT", "UI Automation 观察超时（3 秒）")
                return super().plan(goal, observation)

        provider = ArmTimeoutOnPlan(
            [
                ("点击确定", {"type": "click_element", "element_id": "uia-1", "label": "确定"}),
                ("再按 Tab", {"type": "press_key", "key": "TAB"}),
            ]
        )
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="点击确定", mode="act", provider_id="demo")
            task_id = created["id"]
            task = wait_for(plane, task_id, {"completed", "failed", "stopped"})

            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "OBSERVATION_TIMEOUT")
            self.assertEqual(task["verification"], "unverified")
            self.assertIn("第 1 步未执行：", task["error_message"])
            self.assertIn("重新观察失败：UI Automation 观察超时", task["error_message"])
            self.assertEqual(task["result_summary"], task["error_message"])

            plan = task["plan"]
            self.assertEqual(plan[0]["state"], "failed")
            self.assertEqual(plan[0]["error_code"], "OBSERVATION_TIMEOUT")
            self.assertEqual(plan[0]["verification"], "unverified")
            self.assertEqual(plan[0]["result_summary"], task["error_message"])
            self.assertEqual(plan[1]["state"], "pending")
            self.assertIsNone(plan[1]["error_code"])
            self.assertTrue(all(step["state"] != "running" for step in plan))
            self.assertEqual(task["current_step"], 0)

            # The driver returned a contract failure: no input primitive was called.
            self.assertEqual(fake.calls, [])
            self.assertEqual(fake.observe_calls, 2)  # planning observation + timed-out re-observation
            self.assertIn("OBSERVATION_TIMEOUT", ACTION_RESULT_CONTRACT["click_element"])

            events = plane.get_events(task_id)["events"]
            completed = [event["payload"] for event in events if event["type"] == "action.completed"]
            self.assertEqual(len(completed), 1)
            self.assertFalse(completed[0]["executed"])
            self.assertFalse(completed[0]["verified"])
            self.assertEqual(completed[0]["error_code"], "OBSERVATION_TIMEOUT")
            self.assertIn("重新观察失败", completed[0]["summary"])
            failed = [event for event in events if event["type"] == "task.failed"]
            self.assertEqual(len(failed), 1)
            self.assertEqual(failed[0]["payload"]["error_code"], "OBSERVATION_TIMEOUT")
            self.assertEqual(failed[0]["payload"]["step_seq"], 0)
        finally:
            plane.shutdown()

    def test_post_click_timeout_records_delivery_without_starting_step_two(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        driver, fake = make_driver()
        provider = ScriptedProvider(
            [
                ("第一次点击", {"type": "click_element", "element_id": "uia-1", "label": "确定"}),
                ("第二次点击", {"type": "click_element", "element_id": "uia-1", "label": "确定"}),
            ]
        )
        plane = new_plane(driver, provider)
        try:
            # Arm the timeout only after the first real click has been delivered.
            fake.on_click = lambda: setattr(
                fake, "observe_error", UiaError("UIA_TIMEOUT", "UI Automation 观察超时（3 秒）")
            )
            created = plane.create_task(goal="连续点击两次", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})

            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "OBSERVATION_TIMEOUT")
            plan = task["plan"]
            self.assertEqual(plan[0]["state"], "done")
            self.assertEqual(plan[0]["verification"], "unverified")
            self.assertEqual(plan[0]["error_code"], "OBSERVATION_TIMEOUT")
            self.assertIn("动作已送达", plan[0]["result_summary"])
            self.assertEqual(plan[1]["state"], "pending")
            self.assertIsNone(plan[1]["executed_at"])
            self.assertFalse(task["can_recover"])
            self.assertIsNone(task["checkpoint"])
            self.assertTrue(all(step["state"] != "running" for step in plan))
            self.assertEqual(task["current_step"], 1)
            # Only the first click's pointer move + click reached the backend.
            self.assertEqual(fake.calls, [("move", 150, 215), ("click",)])
        finally:
            plane.shutdown()

    def test_initial_observation_timeout_fails_task_before_any_plan(self) -> None:
        from handrail.drivers.windows_uia import UiaError

        driver, fake = make_driver()
        fake.observe_error = UiaError("UIA_TIMEOUT", "UI Automation 观察超时（3 秒）")
        provider = ScriptedProvider([("点击确定", {"type": "click_element", "element_id": "uia-1", "label": "确定"})])
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="点击确定", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})

            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "UIA_TIMEOUT")
            self.assertEqual(task["verification"], "unverified")
            self.assertEqual(task["plan"], [])
            self.assertEqual(task["total_steps"], 0)
            self.assertEqual(fake.calls, [])
            self.assertEqual(fake.observe_calls, 1)
            events = plane.get_events(task["id"])["events"]
            failed = [event for event in events if event["type"] == "task.failed"]
            self.assertEqual(len(failed), 1)
            self.assertEqual(failed[0]["payload"]["error_code"], "UIA_TIMEOUT")
            self.assertIsNone(failed[0]["payload"]["step_seq"])
            self.assertFalse([event for event in events if event["type"] == "action.started"])
        finally:
            plane.shutdown()

    def test_result_contract_is_empty_for_drivers_other_than_windows_input(self) -> None:
        plane = ControlPlane(Repository(":memory:"))
        try:
            info = plane.system_info()["input_control"]
            self.assertFalse(info["enabled"])
            self.assertEqual(info["actions"], [])
            self.assertEqual(info["result_contract"], {})
        finally:
            plane.shutdown()

    def test_type_text_verified_plan_completes_as_verified(self) -> None:
        driver, fake = make_driver()
        fake.read_values = ["", "你好"]
        provider = ScriptedProvider([("输入文本", {"type": "type_text", "element_id": "uia-0", "text": "你好"})])
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="在文本编辑器里输入你好", mode="act", provider_id="demo")
            task_id = created["id"]
            task = wait_for(plane, task_id, {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(task["verification"], "verified")
            self.assertEqual(task["plan"][0]["state"], "done")
            self.assertEqual(task["plan"][0]["verification"], "verified")
            self.assertNotIn("不视为已验证完成", task["result_summary"])
            events = plane.get_events(task_id)["events"]
            completed = [event["payload"] for event in events if event["type"] == "action.completed"]
            self.assertEqual(len(completed), 1)
            self.assertTrue(completed[0]["executed"])
            self.assertTrue(completed[0]["verified"])
            self.assertEqual(plane.system_info()["driver"]["verification"], "value_pattern")
        finally:
            plane.shutdown()

    def test_mixed_plan_stays_unverified_even_when_type_text_is_verified(self) -> None:
        driver, fake = make_driver()
        fake.read_values = ["", "你好"]
        provider = ScriptedProvider(
            [
                ("输入文本", {"type": "type_text", "element_id": "uia-0", "text": "你好"}),
                ("按退格", {"type": "press_key", "key": "BACKSPACE"}),
            ]
        )
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="在文本编辑器里输入你好", mode="act", provider_id="demo")
            task_id = created["id"]
            task = wait_for(plane, task_id, {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(task["verification"], "unverified")
            self.assertIn("不视为已验证完成", task["result_summary"])
            self.assertEqual(task["plan"][0]["verification"], "verified")
            self.assertEqual(task["plan"][1]["verification"], "unverified")
            events = plane.get_events(task_id)["events"]
            completed = [event["payload"] for event in events if event["type"] == "action.completed"]
            self.assertEqual([item["verified"] for item in completed], [True, False])
        finally:
            plane.shutdown()

    def test_readback_mismatch_completes_task_as_unverified(self) -> None:
        driver, fake = make_driver()
        fake.read_values = ["", "被应用改写的内容"]
        provider = ScriptedProvider([("输入文本", {"type": "type_text", "element_id": "uia-0", "text": "你好"})])
        plane = new_plane(driver, provider)
        try:
            created = plane.create_task(goal="在文本编辑器里输入你好", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(task["verification"], "unverified")
            self.assertIn("不视为已验证完成", task["result_summary"])
            self.assertEqual(task["plan"][0]["state"], "done")
            self.assertEqual(task["plan"][0]["verification"], "unverified")
            self.assertIn("读回与预期不一致", task["plan"][0]["result_summary"])
        finally:
            plane.shutdown()


@unittest.skipUnless(
    IS_WINDOWS and os.environ.get("OPENHANDRAIL_TEST_INPUT") == "1",
    "真实 Windows 受控输入集成测试默认跳过（需显式设置 OPENHANDRAIL_TEST_INPUT=1）",
)
class WindowsInputLiveTests(unittest.TestCase):
    """Opt-in live test: drives a self-created native window with real SendInput."""

    window: Any = None

    @classmethod
    def setUpClass(cls) -> None:
        from tests.win32_input_fixture import InputFixtureWindow

        cls.window = InputFixtureWindow().start()
        if not cls.window.bring_to_front():
            cls.window.close()
            cls.window = None
            raise unittest.SkipTest("无法把测试窗口带到前台（前台锁定），跳过真实输入测试")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.window is not None:
            cls.window.close()

    def setUp(self) -> None:
        self.window.clear()
        if not self.window.bring_to_front():
            self.skipTest("测试窗口未能保持前台")

    def _edit(self, observation: Any) -> dict[str, Any]:
        return next(e for e in observation.elements if e["role"] == "edit" and not e["is_password"])

    def test_click_at_reaches_the_real_window_at_normalized_client_coordinate(self) -> None:
        driver = WindowsInputDriver()
        observation = driver.observe()
        button = next(e for e in observation.elements if e["role"] == "button" and e["name"] == "确定")
        bounds = button["bounds"]
        center_x = bounds["left"] + (bounds["right"] - bounds["left"]) // 2
        center_y = bounds["top"] + (bounds["bottom"] - bounds["top"]) // 2
        client = driver._get_backend().client_area(self.window.hwnd)
        self.assertIsNotNone(client)
        assert client is not None
        x = (center_x - client["left"]) / max(1, client["width"] - 1)
        y = (center_y - client["top"]) / max(1, client["height"] - 1)
        self.assertTrue(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0, (x, y, client, bounds))
        action = Action.from_dict({"type": "click_at", "x": round(x, 5), "y": round(y, 5), "label": "确定"})
        before = self.window.click_count()
        result = driver.execute(action, threading.Event())
        self.assertTrue(result.executed, result.summary)
        self.assertFalse(result.verified)
        wait_until(lambda: self.window.click_count() == before + 1, timeout=2.0, message="coordinate click not observed")

    def test_live_post_action_reads_the_same_window_and_control(self) -> None:
        driver = WindowsInputDriver()
        original = driver.observe()
        edit = self._edit(original)
        action = Action.from_dict({"type": "type_text", "element_id": edit["id"], "text": "frame"})
        cancel = threading.Event()
        result = driver.execute(action, cancel)
        self.assertTrue(result.verified, result.summary)
        observed = driver.observe_after(action, "", cancel)
        self.assertEqual(observed.state["window"]["hwnd"], self.window.hwnd)
        self.assertEqual(self._edit(observed)["runtime_id"], edit["runtime_id"])
        self.assertEqual(self.window.text(), "frame")

    def test_observe_reports_the_fixture_window_as_bound_target(self) -> None:
        driver = WindowsInputDriver()
        observation = driver.observe()
        self.assertEqual(observation.driver_id, DRIVER_ID)
        self.assertTrue(observation.state["supported"])
        self.assertTrue(observation.state["target_bound"])
        self.assertEqual(observation.state["window"]["hwnd"], self.window.hwnd)
        roles = [e["role"] for e in observation.elements]
        self.assertIn("edit", roles)
        self.assertIn("button", roles)
        self.assertTrue(any(e["is_password"] and e["name"] == "••••••" for e in observation.elements))
        self.assertTrue(all(isinstance(e["enabled"], bool) and isinstance(e["offscreen"], bool) for e in observation.elements))

    def test_disabled_button_is_reported_and_refused(self) -> None:
        driver = WindowsInputDriver()
        observation = driver.observe()
        disabled = next(e for e in observation.elements if e["role"] == "button" and e["name"] == "不可用")
        self.assertIs(disabled["enabled"], False)
        self.assertIs(disabled["offscreen"], False)
        enabled = next(e for e in observation.elements if e["role"] == "button" and e["name"] == "确定")
        self.assertIs(enabled["enabled"], True)
        result = driver.execute(
            Action.from_dict({"type": "click_element", "element_id": disabled["id"], "label": "不可用"}),
            threading.Event(),
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "ELEMENT_DISABLED")
        self.assertEqual(self.window.click_count(), 0)

    def test_type_text_press_key_and_click_reach_the_real_window(self) -> None:
        driver = WindowsInputDriver()
        observation = driver.observe()
        edit = self._edit(observation)
        button = next(e for e in observation.elements if e["role"] == "button" and e["name"] == "确定")

        typed = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": edit["id"], "text": "Hello 世界 123", "label": "输入框"}),
            threading.Event(),
        )
        self.assertTrue(typed.executed, typed.summary)
        self.assertTrue(typed.verified, typed.summary)
        self.assertIn("ValuePattern 文本读回一致", typed.summary)
        wait_until(lambda: self.window.text() == "Hello 世界 123", timeout=2.0, message="typed text not observed")

        erased = driver.execute(Action.from_dict({"type": "press_key", "key": "BACKSPACE"}), threading.Event())
        self.assertTrue(erased.executed, erased.summary)
        wait_until(lambda: self.window.text() == "Hello 世界 12", timeout=2.0, message="backspace not observed")

        before = self.window.click_count()
        clicked = driver.execute(
            Action.from_dict({"type": "click_element", "element_id": button["id"], "label": "确定"}), threading.Event()
        )
        self.assertTrue(clicked.executed, clicked.summary)
        self.assertFalse(clicked.verified)
        wait_until(lambda: self.window.click_count() == before + 1, timeout=2.0, message="button click not observed")

        scrolled = driver.execute(
            Action.from_dict({"type": "scroll", "direction": "down", "amount": 1}), threading.Event()
        )
        self.assertTrue(scrolled.executed, scrolled.summary)
        self.assertFalse(scrolled.verified)

    def test_password_field_is_refused_on_real_uia_flags(self) -> None:
        driver = WindowsInputDriver()
        observation = driver.observe()
        password = next(e for e in observation.elements if e["is_password"])
        self.assertEqual(password["name"], "••••••")
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": password["id"], "text": "hunter2"}),
            threading.Event(),
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "PASSWORD_FIELD_BLOCKED")
        self.assertNotIn("hunter2", result.summary)
        self.assertEqual(self.window.password_text(), "")

    def test_stop_during_typing_aborts_remaining_input_with_bounded_latency(self) -> None:
        driver = WindowsInputDriver(type_delay=0.004, settle_delay=0.05)
        observation = driver.observe()
        edit = self._edit(observation)
        cancel = threading.Event()
        outcome: dict[str, Any] = {}

        def run() -> None:
            outcome["result"] = driver.execute(
                Action.from_dict({"type": "type_text", "element_id": edit["id"], "text": "x" * 400}), cancel
            )

        worker = threading.Thread(target=run)
        worker.start()
        wait_until(lambda: len(self.window.text()) >= 20, timeout=3.0, message="typing did not start")
        time.sleep(0.03)
        before = len(self.window.text())
        started = time.perf_counter()
        cancel.set()
        worker.join(timeout=3.0)
        self.assertFalse(worker.is_alive(), "execute() did not return after stop")
        latency = time.perf_counter() - started

        result = outcome["result"]
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "STOPPED")
        self.assertIn("个 UTF-16 单元后中止", result.summary)
        after = len(self.window.text())
        self.assertLessEqual(after - before, 1, "more than one character was sent after stop was set")
        self.assertLess(after, 400)
        self.assertLess(latency, 0.5, f"stop took {latency * 1000:.1f} ms")
        time.sleep(0.15)
        self.assertEqual(len(self.window.text()), after, "input continued after execute() returned")

    def test_valuepattern_readback_detects_mismatch(self) -> None:
        driver = WindowsInputDriver(type_delay=0.002, settle_delay=0.03)
        observation = driver.observe()
        edit = self._edit(observation)
        # A single-line EDIT drops the newline: the field ends up as "AB".
        result = driver.execute(
            Action.from_dict({"type": "type_text", "element_id": edit["id"], "text": "A\nB"}), threading.Event()
        )
        self.assertTrue(result.executed, result.summary)
        self.assertFalse(result.verified)
        self.assertIn("读回与预期不一致", result.summary)
        wait_until(lambda: self.window.text() == "AB", timeout=2.0, message="newline text not observed")

    def test_focused_password_field_never_yields_a_value_readback(self) -> None:
        from handrail.drivers import windows_uia

        driver = WindowsInputDriver()
        observation = driver.observe()
        password = next(e for e in observation.elements if e["is_password"])
        clicked = driver.execute(
            Action.from_dict({"type": "click_element", "element_id": password["id"]}), threading.Event()
        )
        self.assertTrue(clicked.executed, clicked.summary)

        def password_focused() -> bool:
            with windows_uia._Session() as session:
                focused = session.focused_element()
                if not focused:
                    return False
                try:
                    info = session.describe(focused)
                    return bool(info.get("is_password")) and info.get("automation_id") == "103"
                finally:
                    windows_uia._release(focused)

        wait_until(password_focused, timeout=2.0, message="password field did not receive focus")
        self.assertIsNone(windows_uia.read_focused_value(("edit", "••••••", "103"), timeout=1.0))

    def test_runtime_ids_are_stable_and_distinct(self) -> None:
        driver = WindowsInputDriver()
        first = driver.observe()
        second = driver.observe()

        def controls(observation: Any) -> dict[tuple[str, str, str], str]:
            return {
                (e["role"], e["automation_id"], e["name"]): e["runtime_id"]
                for e in observation.elements
                if e["automation_id"] in {"101", "102", "103"}
            }

        a, b = controls(first), controls(second)
        self.assertEqual(set(a), set(b))
        self.assertEqual(len(a), 3)
        for key, runtime_id in a.items():
            self.assertTrue(runtime_id, f"{key} has no runtime id")
            self.assertEqual(runtime_id, b[key], f"{key} runtime id changed between observations")
        self.assertEqual(len(set(a.values())), 3, "distinct controls should have distinct runtime ids")

    def test_renamed_button_is_still_resolved_by_runtime_id(self) -> None:
        driver = WindowsInputDriver()
        observation = driver.observe()
        button = next(e for e in observation.elements if e["role"] == "button" and e["name"] == "确定")
        self.assertTrue(button["runtime_id"])
        before = self.window.click_count()
        self.window.set_button_text("已改名")
        try:
            result = driver.execute(
                Action.from_dict({"type": "click_element", "element_id": button["id"], "label": "确定"}),
                threading.Event(),
            )
            self.assertTrue(result.executed, result.summary)
            wait_until(lambda: self.window.click_count() == before + 1, timeout=2.0, message="renamed button was not clicked")
        finally:
            self.window.set_button_text("确定")


class DomainActionCompatibilityTests(unittest.TestCase):
    """旧动作序列化与 action_hash 必须完全不变；剪贴板动作按白名单校验。"""

    def test_legacy_actions_serialize_and_hash_unchanged(self) -> None:
        from handrail.domain import action_hash, canonical_json, sha256_hex

        cases = [
            ({"type": "open_app", "app": "calculator"}, {"type": "open_app", "app": "calculator"}),
            (
                {"type": "click_element", "element_id": "el-1", "label": "按钮"},
                {"type": "click_element", "element_id": "el-1", "label": "按钮"},
            ),
            (
                {"type": "type_text", "element_id": "el-1", "text": "你好", "label": "输入框"},
                {"type": "type_text", "element_id": "el-1", "text": "你好", "label": "输入框"},
            ),
            ({"type": "press_key", "key": "ENTER"}, {"type": "press_key", "key": "ENTER"}),
            ({"type": "scroll", "direction": "up", "amount": 2}, {"type": "scroll", "direction": "up", "amount": 2}),
            ({"type": "wait", "amount": 3}, {"type": "wait", "amount": 3}),
            ({"type": "click_at", "x": 0.25, "y": 0.5, "label": "位置"}, {"type": "click_at", "x": 0.25, "y": 0.5, "label": "位置"}),
        ]
        for raw, expected in cases:
            action = Action.from_dict(raw)
            self.assertEqual(action.to_dict(), expected)
            manual = sha256_hex(canonical_json({"v": 1, "task_id": "task-x", "step_seq": 1, "action": expected}))
            self.assertEqual(action_hash("task-x", 1, action), manual)

    def test_clipboard_actions_validate_without_leaking_content(self) -> None:
        from handrail.domain import AppError, MAX_CLIPBOARD_LENGTH

        self.assertEqual(Action.from_dict({"type": "clipboard_read"}).to_dict(), {"type": "clipboard_read"})
        write = Action.from_dict({"type": "clipboard_write", "content": "hello"})
        # 原文仅存在于内存 Action，不进入 to_dict（不落盘、不参与 action_hash）。
        self.assertEqual(write.to_dict(), {"type": "clipboard_write"})
        self.assertEqual(write.content, "hello")

        bad_actions = [
            {"type": "clipboard_write", "content": ""},
            {"type": "clipboard_write", "content": "x" * (MAX_CLIPBOARD_LENGTH + 1)},
            {"type": "clipboard_write", "content": "password=abc"},
            {"type": "clipboard_write", "content": "ok", "text": "x"},
            {"type": "clipboard_read", "content": "x"},
            {"type": "press_key", "key": "ENTER", "content": "x"},
            {"type": "click_element", "element_id": "el-1", "label": "x", "unknown_field": 1},
        ]
        for bad in bad_actions:
            with self.assertRaises(AppError):
                Action.from_dict(bad)


if __name__ == "__main__":
    unittest.main()
