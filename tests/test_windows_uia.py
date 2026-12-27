from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from handrail.cli import _doctor_payload, build_driver
from handrail.domain import Action, ActionResult, AppError, Observation
from handrail.drivers.sandbox import SandboxDriver
from handrail.drivers.windows_uia import (
    CONTROL_TYPE_NAMES,
    DEFAULT_OBSERVE_TIMEOUT,
    IS_WINDOWS,
    UiaError,
    is_expected_readback_target,
    run_with_timeout,
    sanitize_element,
    screen_summary,
    shape_elements,
    walk_tree,
)
from handrail.drivers.windows_uia_driver import DRIVER_ID, WindowsUiaObserverDriver, uia_supported
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.helpers import new_plane, wait_for


class SanitizeElementTests(unittest.TestCase):
    def test_enabled_and_offscreen_defaults_and_pass_through(self) -> None:
        default = sanitize_element({"role": "button", "name": "确定"})
        self.assertIs(default["enabled"], True)
        self.assertIs(default["offscreen"], False)
        flagged = sanitize_element({"role": "button", "name": "确定", "enabled": False, "offscreen": True})
        self.assertIs(flagged["enabled"], False)
        self.assertIs(flagged["offscreen"], True)

    def test_password_field_name_is_masked(self) -> None:
        element = sanitize_element(
            {"role": "edit", "name": "hunter2", "automation_id": "pwd", "is_password": True, "depth": 2}
        )
        self.assertTrue(element["is_password"])
        self.assertEqual(element["name"], "••••••")
        self.assertNotIn("hunter2", element["name"])

    def test_runtime_id_defaults_to_empty_and_is_capped(self) -> None:
        default = sanitize_element({"role": "button", "name": "确定"})
        self.assertEqual(default["runtime_id"], "")
        kept = sanitize_element({"role": "button", "name": "确定", "runtime_id": "42.1234"})
        self.assertEqual(kept["runtime_id"], "42.1234")
        capped = sanitize_element({"role": "button", "name": "确定", "runtime_id": "9" * 200})
        self.assertEqual(len(capped["runtime_id"]), 64)
        self.assertEqual(sanitize_element({"role": "button", "runtime_id": 123})["runtime_id"], "123")

    def test_lengths_are_capped_and_bounds_validated(self) -> None:
        element = sanitize_element(
            {
                "role": "button",
                "name": "标" * 400,
                "automation_id": "a" * 200,
                "bounds": {"left": 1, "top": 2, "right": 3, "bottom": 4},
            }
        )
        self.assertEqual(len(element["name"]), 160)
        self.assertEqual(len(element["automation_id"]), 64)
        self.assertEqual(element["bounds"], {"left": 1, "top": 2, "right": 3, "bottom": 4})

        for bad in (
            {"left": True, "top": 0, "right": 1, "bottom": 1},
            {"left": 0, "top": 0, "right": "1", "bottom": 1},
            {"left": 0, "top": 0},
            None,
            "nope",
        ):
            self.assertIsNone(sanitize_element({"role": "pane", "bounds": bad})["bounds"])

    def test_control_type_names_cover_core_roles(self) -> None:
        self.assertEqual(CONTROL_TYPE_NAMES[50000], "button")
        self.assertEqual(CONTROL_TYPE_NAMES[50004], "edit")
        self.assertEqual(CONTROL_TYPE_NAMES[50032], "window")
        self.assertEqual(CONTROL_TYPE_NAMES[50033], "pane")
        self.assertEqual(CONTROL_TYPE_NAMES[50030], "document")

    def test_password_mask_hides_length_and_non_password_names_are_kept(self) -> None:
        short = sanitize_element({"role": "edit", "name": "ab", "is_password": True})
        long = sanitize_element({"role": "edit", "name": "secret-" * 100, "is_password": True})
        self.assertEqual(short["name"], "••••••")
        self.assertEqual(long["name"], "••••••")
        # Mask length must not depend on the original name length.
        self.assertEqual(len(short["name"]), len(long["name"]))
        self.assertTrue(short["is_password"] and long["is_password"])

        plain = sanitize_element({"role": "edit", "name": "用户名", "is_password": False})
        self.assertEqual(plain["name"], "用户名")
        self.assertFalse(plain["is_password"])


class PasswordRedactionPipelineTests(unittest.TestCase):
    """walk_tree -> shape_elements -> screen_summary never carries a raw password name."""

    def test_password_names_never_reach_elements_summary_or_untrusted_content(self) -> None:
        raw_nodes = {
            1: {"role": "edit", "name": "hunter2", "automation_id": "pwd-1", "is_password": True},
            2: {"role": "button", "name": "登录", "automation_id": "login", "is_password": False},
        }
        children_map = {0: [1, 2], 1: [], 2: []}
        released: list[int] = []

        walked, _ = walk_tree(
            0,
            describe=lambda token: sanitize_element(raw_nodes[token]),
            children=lambda token: list(children_map[token]),
            release=released.append,
            max_depth=4,
            max_elements=10,
        )
        shaped, truncated = shape_elements(walked, max_elements=10)
        summary_text = screen_summary(shaped)

        self.assertFalse(truncated)
        self.assertEqual([e["role"] for e in shaped], ["edit", "button"])
        self.assertEqual(shaped[0]["name"], "••••••")
        self.assertEqual(shaped[1]["name"], "登录")
        self.assertTrue(shaped[0]["is_password"])
        self.assertEqual(shaped[0]["automation_id"], "pwd-1")
        self.assertNotIn("hunter2", summary_text)
        self.assertIn("••••••", summary_text)
        self.assertIn("登录", summary_text)
        self.assertEqual(sorted(released), [1, 2])


class RunWithTimeoutTests(unittest.TestCase):
    def test_returns_value_when_callable_completes(self) -> None:
        self.assertEqual(run_with_timeout(lambda: 42, 1.0), 42)

    def test_propagates_callable_exception(self) -> None:
        def boom() -> int:
            raise UiaError("UIA_CALL_FAILED", "调用失败")

        with self.assertRaises(UiaError):
            run_with_timeout(boom, 1.0)

    def test_raises_timeout_promptly_and_stops_waiting(self) -> None:
        release = threading.Event()
        started = threading.Event()

        def slow() -> str:
            started.set()
            release.wait(5.0)
            return "late"

        try:
            began = time.monotonic()
            with self.assertRaises(TimeoutError):
                run_with_timeout(slow, 0.05)
            elapsed = time.monotonic() - began
            self.assertTrue(started.is_set())
            self.assertLess(elapsed, 1.0)
        finally:
            release.set()

    def test_none_timeout_runs_inline(self) -> None:
        self.assertEqual(run_with_timeout(lambda: "v", None), "v")

    def test_default_timeout_constant_is_positive(self) -> None:
        self.assertGreater(DEFAULT_OBSERVE_TIMEOUT, 0)


class ReadbackTargetTests(unittest.TestCase):
    def test_only_matching_non_password_controls_are_read(self) -> None:
        info = sanitize_element(
            {"role": "edit", "name": "文本编辑器", "automation_id": "edit1", "is_password": False}
        )
        fingerprint = ("edit", "文本编辑器", "edit1")
        self.assertTrue(is_expected_readback_target(info, fingerprint))
        self.assertFalse(is_expected_readback_target(info, ("edit", "其他名称", "edit1")))
        self.assertFalse(is_expected_readback_target(info, ("button", "文本编辑器", "edit1")))
        self.assertFalse(is_expected_readback_target(info, ("edit", "文本编辑器", "other")))

    def test_password_fields_are_never_read_even_when_the_fingerprint_matches(self) -> None:
        info = sanitize_element({"role": "edit", "name": "秘密", "automation_id": "pwd", "is_password": True})
        self.assertIs(info["is_password"], True)
        self.assertEqual(info["name"], "••••••")
        self.assertFalse(is_expected_readback_target(info, ("edit", "••••••", "pwd")))
        self.assertFalse(is_expected_readback_target(info, ("edit", "秘密", "pwd")))

    def test_unnamed_edit_is_matched_by_role_and_automation_id(self) -> None:
        info = sanitize_element({"role": "edit", "name": "", "automation_id": "101", "is_password": False})
        self.assertTrue(is_expected_readback_target(info, ("edit", "", "101")))
        self.assertFalse(is_expected_readback_target(info, ("edit", "x", "101")))


class ShapeElementsTests(unittest.TestCase):
    def test_unnamed_containers_are_dropped_and_ids_are_sequential(self) -> None:
        raw = [
            {"role": "group", "name": "", "depth": 1},
            {"role": "button", "name": "保存", "depth": 2},
            {"role": "pane", "name": "", "depth": 2},
            {"role": "group", "name": "工具栏", "depth": 2},
            {"role": "edit", "name": "", "depth": 3},
        ]
        kept, truncated = shape_elements(raw)
        self.assertFalse(truncated)
        self.assertEqual([e["name"] for e in kept], ["保存", "工具栏", ""])
        self.assertEqual([e["id"] for e in kept], ["uia-0", "uia-1", "uia-2"])
        self.assertTrue(all(e["role"] != "pane" for e in kept))

    def test_max_elements_caps_output(self) -> None:
        raw = [{"role": "button", "name": f"b{i}", "depth": 1} for i in range(5)]
        kept, truncated = shape_elements(raw, max_elements=3)
        self.assertTrue(truncated)
        self.assertEqual(len(kept), 3)
        self.assertEqual(kept[-1]["id"], "uia-2")

    def test_unnamed_containers_do_not_consume_the_element_budget(self) -> None:
        raw = [
            {"role": "pane", "name": "", "depth": 1},
            {"role": "button", "name": "b0", "depth": 1},
            {"role": "group", "name": "", "depth": 1},
            {"role": "button", "name": "b1", "depth": 1},
            {"role": "button", "name": "b2", "depth": 1},
        ]
        kept, truncated = shape_elements(raw, max_elements=2)
        self.assertEqual([e["name"] for e in kept], ["b0", "b1"])
        self.assertEqual([e["id"] for e in kept], ["uia-0", "uia-1"])
        self.assertTrue(truncated)

    def test_screen_summary_caps_characters(self) -> None:
        elements = [{"name": "按钮一"}, {"name": ""}, {"name": "按钮二"}]
        self.assertEqual(screen_summary(elements), "按钮一\n按钮二")
        self.assertEqual(len(screen_summary([{"name": "x" * 50}], max_chars=10)), 10)


class WalkTreeTests(unittest.TestCase):
    def setUp(self) -> None:
        # 0 -> [1, 2]; 1 -> [3, 4]; 2 -> [5]
        self.children_map: dict[int, list[int]] = {0: [1, 2], 1: [3, 4], 2: [5], 3: [], 4: [], 5: []}
        self.released: list[int] = []
        self.described: list[int] = []

    def _walk(self, *, max_depth: int = 5, max_elements: int = 50):
        def describe(element: int) -> dict[str, Any]:
            self.described.append(element)
            return {"role": "button", "name": f"n{element}"}

        return walk_tree(
            0,
            describe=describe,
            children=lambda element: list(self.children_map[element]),
            release=self.released.append,
            max_depth=max_depth,
            max_elements=max_elements,
        )

    def test_preorder_order_and_depths(self) -> None:
        elements, truncated = self._walk()
        self.assertFalse(truncated)
        self.assertEqual([e["name"] for e in elements], ["n1", "n3", "n4", "n2", "n5"])
        self.assertEqual([e["depth"] for e in elements], [1, 2, 2, 1, 2])
        self.assertEqual(sorted(self.released), [1, 2, 3, 4, 5])
        self.assertEqual(len(self.released), 5)  # root itself is not owned/released

    def test_max_elements_caps_output_and_releases_every_handle_once(self) -> None:
        elements, truncated = self._walk(max_elements=2)
        self.assertTrue(truncated)
        self.assertEqual([e["name"] for e in elements], ["n1", "n3"])
        # Node 2's children were never fetched once the cap was reached, so
        # every handle that was created is released exactly once.
        self.assertEqual(sorted(self.released), [1, 2, 3, 4])
        self.assertEqual(len(self.released), 4)

    def test_depth_limit_reports_truncation_and_releases_boundary_children(self) -> None:
        elements, truncated = self._walk(max_depth=1)
        self.assertTrue(truncated)
        self.assertEqual([e["name"] for e in elements], ["n1", "n2"])
        self.assertEqual(sorted(self.released), [1, 2, 3, 4, 5])
        self.assertEqual(len(self.released), 5)

    def test_depth_limit_without_deeper_nodes_is_not_truncated(self) -> None:
        self.children_map = {0: [1], 1: []}
        elements, truncated = self._walk(max_depth=1)
        self.assertFalse(truncated)
        self.assertEqual([e["name"] for e in elements], ["n1"])
        self.assertEqual(self.released, [1])

    def test_empty_tree(self) -> None:
        self.children_map = {0: []}
        elements, truncated = self._walk()
        self.assertEqual(elements, [])
        self.assertFalse(truncated)
        self.assertEqual(self.released, [])

    def test_nodes_deeper_than_the_depth_limit_are_excluded(self) -> None:
        self.children_map = {0: [1, 2], 1: [3, 4], 2: [5], 3: [6], 4: [], 5: [], 6: []}
        elements, truncated = self._walk(max_depth=2)
        self.assertTrue(truncated)
        self.assertEqual([e["name"] for e in elements], ["n1", "n3", "n4", "n2", "n5"])
        self.assertNotIn("n6", [e["name"] for e in elements])
        self.assertTrue(all(e["depth"] <= 2 for e in elements))
        # The depth-3 handle was discovered only to report truncation; it is released too.
        self.assertEqual(sorted(self.released), [1, 2, 3, 4, 5, 6])
        self.assertEqual(len(self.released), 6)

    def test_exact_element_capacity_is_not_marked_truncated(self) -> None:
        self.children_map = {0: [1, 2], 1: [], 2: []}
        elements, truncated = self._walk(max_elements=2)
        self.assertFalse(truncated)
        self.assertEqual([e["name"] for e in elements], ["n1", "n2"])
        self.assertEqual(sorted(self.released), [1, 2])


class WindowsUiaDriverTests(unittest.TestCase):
    def test_capabilities_are_read_only_and_actionless(self) -> None:
        driver = WindowsUiaObserverDriver()
        caps = driver.capabilities()
        self.assertEqual(caps.id, DRIVER_ID)
        self.assertEqual(caps.id, "windows-uia")
        self.assertFalse(caps.real_input)
        self.assertEqual(caps.actions, ())
        self.assertEqual(caps.verification, "none")
        self.assertTrue(caps.experimental)
        self.assertIn("uia_control_tree", caps.perception)

    def test_execute_is_refused_with_driver_read_only(self) -> None:
        driver = WindowsUiaObserverDriver()
        with self.assertRaises(AppError) as ctx:
            driver.execute(Action.from_dict({"type": "wait", "amount": 1}), threading.Event())
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")

    def test_uia_supported_matches_platform(self) -> None:
        self.assertEqual(uia_supported(), IS_WINDOWS)

    def test_driver_clamps_depth_and_element_caps(self) -> None:
        upper = WindowsUiaObserverDriver(max_depth=99, max_elements=999)
        self.assertEqual((upper.max_depth, upper.max_elements), (12, 200))
        lower = WindowsUiaObserverDriver(max_depth=0, max_elements=-5)
        self.assertEqual((lower.max_depth, lower.max_elements), (1, 1))
        default = WindowsUiaObserverDriver()
        self.assertEqual((default.max_depth, default.max_elements), (10, 80))

    @unittest.skipUnless(not IS_WINDOWS, "仅在非 Windows 平台验证降级路径")
    def test_non_windows_observe_reports_unsupported(self) -> None:
        observation = WindowsUiaObserverDriver().observe()
        self.assertEqual(observation.platform, "non-windows")
        self.assertEqual(observation.app, "unsupported")
        self.assertFalse(observation.state["supported"])
        self.assertEqual(observation.elements, ())


class WindowsUiaDriverObservationTests(unittest.TestCase):
    """Driver-level observation shaping with a stubbed UIA reader (runs on every platform)."""

    @staticmethod
    def _info(*, truncated: bool) -> dict[str, Any]:
        return {
            "hwnd": 1234,
            "title": "无标题 - 记事本",
            "pid": 4321,
            "process": "notepad.exe",
            "screen": {"width": 1280, "height": 800},
            "root": {"role": "window", "name": "无标题 - 记事本", "depth": 0},
            "elements": [
                {
                    "id": "uia-0",
                    "role": "edit",
                    "name": "••••••",
                    "automation_id": "pwd",
                    "is_password": True,
                    "depth": 1,
                    "bounds": None,
                },
                {
                    "id": "uia-1",
                    "role": "button",
                    "name": "登录",
                    "automation_id": "login",
                    "is_password": False,
                    "depth": 1,
                    "bounds": {"left": 0, "top": 0, "right": 10, "bottom": 10},
                },
            ],
            "truncated": truncated,
        }

    def test_observe_forwards_clamped_caps_and_reports_truncation(self) -> None:
        driver = WindowsUiaObserverDriver(max_depth=50, max_elements=500)
        with mock.patch("handrail.drivers.windows_uia_driver.IS_WINDOWS", True), mock.patch(
            "handrail.drivers.windows_uia_driver.observe_foreground",
            return_value=self._info(truncated=True),
        ) as reader:
            observation = driver.observe()

        reader.assert_called_once_with(max_depth=12, max_elements=200, timeout=DEFAULT_OBSERVE_TIMEOUT)
        self.assertTrue(observation.state["truncated"])
        self.assertEqual(observation.state["element_count"], 2)
        self.assertEqual(len(observation.elements), 2)
        self.assertIn("截断", observation.summary)
        self.assertEqual(observation.app, "notepad.exe")
        self.assertEqual(
            observation.state["window"],
            {"hwnd": 1234, "title": "无标题 - 记事本", "process": "notepad.exe", "pid": 4321},
        )
        self.assertEqual(observation.state["screen"], {"width": 1280, "height": 800})

    def test_observe_without_truncation_is_not_marked_truncated(self) -> None:
        with mock.patch("handrail.drivers.windows_uia_driver.IS_WINDOWS", True), mock.patch(
            "handrail.drivers.windows_uia_driver.observe_foreground",
            return_value=self._info(truncated=False),
        ):
            observation = WindowsUiaObserverDriver().observe()

        self.assertFalse(observation.state["truncated"])
        self.assertNotIn("截断", observation.summary)
        self.assertIn("2 个控件", observation.summary)
        self.assertEqual(observation.elements[0]["name"], "••••••")

    def test_observe_maps_uia_errors_to_typed_app_errors(self) -> None:
        with mock.patch("handrail.drivers.windows_uia_driver.IS_WINDOWS", True):
            with mock.patch(
                "handrail.drivers.windows_uia_driver.observe_foreground",
                side_effect=UiaError("UIA_UNAVAILABLE", "UIA 会话不可用"),
            ):
                with self.assertRaises(AppError) as ctx:
                    WindowsUiaObserverDriver().observe()
            self.assertEqual(ctx.exception.code, "UIA_UNAVAILABLE")
            self.assertEqual(ctx.exception.status, 503)

            with mock.patch(
                "handrail.drivers.windows_uia_driver.observe_foreground",
                side_effect=UiaError("UIA_CALL_FAILED", "调用失败"),
            ):
                with self.assertRaises(AppError) as ctx:
                    WindowsUiaObserverDriver().observe()
            self.assertEqual(ctx.exception.code, "UIA_CALL_FAILED")
            self.assertEqual(ctx.exception.status, 400)

            with mock.patch(
                "handrail.drivers.windows_uia_driver.observe_foreground",
                side_effect=UiaError("UIA_TIMEOUT", "观察超时"),
            ):
                with self.assertRaises(AppError) as ctx:
                    WindowsUiaObserverDriver().observe()
            self.assertEqual(ctx.exception.code, "UIA_TIMEOUT")
            self.assertEqual(ctx.exception.status, 503)

    def test_configured_timeout_is_forwarded_to_the_observer(self) -> None:
        driver = WindowsUiaObserverDriver(timeout=1.5)
        with mock.patch("handrail.drivers.windows_uia_driver.IS_WINDOWS", True), mock.patch(
            "handrail.drivers.windows_uia_driver.observe_foreground",
            return_value=self._info(truncated=False),
        ) as reader:
            driver.observe()
        reader.assert_called_once_with(max_depth=10, max_elements=80, timeout=1.5)


class ReadOnlyDriverControlPlaneTests(unittest.TestCase):
    """A UIA-shaped read-only driver can plan but never executes."""

    class FakeUiaDriver(WindowsUiaObserverDriver):
        def observe(self, goal: str | None = None) -> Observation:
            return Observation(
                driver_id=DRIVER_ID,
                platform="windows",
                app="notepad.exe",
                summary="Windows 前台窗口「无标题 - 记事本」（notepad.exe）：共 1 个控件。",
                elements=(
                    {
                        "id": "uia-0",
                        "role": "button",
                        "name": "最小化",
                        "automation_id": "",
                        "is_password": False,
                        "depth": 1,
                        "bounds": {"left": 0, "top": 0, "right": 30, "bottom": 30},
                    },
                ),
                state={"supported": True, "read_only": True, "element_count": 1, "truncated": False},
                untrusted_content="无标题 - 记事本\n最小化",
            )

    def test_dry_run_plans_from_observation_without_executing(self) -> None:
        plane = ControlPlane(Repository(":memory:"), driver=self.FakeUiaDriver())
        try:
            created = plane.create_task(goal="用计算器计算 2 + 3", mode="dry_run", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(task["verification"], "dry_run")
            observation_events = [
                e for e in plane.get_events(task["id"])["events"] if e["type"] == "observation.captured"
            ]
            self.assertEqual(len(observation_events), 1)
            self.assertEqual(observation_events[0]["payload"]["driver_id"], DRIVER_ID)
            self.assertEqual(observation_events[0]["payload"]["element_count"], 1)
            self.assertEqual(plane.system_info()["uia_observer"]["enabled"], True)
        finally:
            plane.shutdown()

    def test_act_mode_fails_honestly_with_driver_read_only(self) -> None:
        plane = ControlPlane(Repository(":memory:"), driver=self.FakeUiaDriver())
        try:
            created = plane.create_task(goal="用计算器计算 2 + 3", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "DRIVER_READ_ONLY")
            self.assertEqual(task["verification"], "unverified")
            self.assertIn("Windows UI Automation 只读观察驱动不支持执行动作", task["error_message"])
            step = task["plan"][0]
            self.assertEqual(step["state"], "failed")
            self.assertEqual(step["error_code"], "DRIVER_READ_ONLY")
            self.assertEqual(step["result_summary"], task["error_message"])
            self.assertEqual(step["verification"], "unverified")
            # Audit invariant: a failed task must never keep a step in "running".
            self.assertTrue(all(item["state"] != "running" for item in task["plan"]))
            self.assertTrue(all(item["state"] == "pending" for item in task["plan"][1:]))
            failed_events = [
                e for e in plane.get_events(task["id"])["events"] if e["type"] == "task.failed"
            ]
            self.assertEqual(len(failed_events), 1)
            self.assertEqual(failed_events[0]["payload"]["error_code"], "DRIVER_READ_ONLY")
            self.assertEqual(failed_events[0]["payload"]["step_seq"], 0)
        finally:
            plane.shutdown()

    class FailOnSecondStepDriver(SandboxDriver):
        """First execute succeeds; the second call raises like a read-only refusal."""

        def __init__(self) -> None:
            super().__init__()
            self.calls = 0
            self.error_message = "第 2 步被只读驱动拒绝（测试替身）。"

        def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
            self.calls += 1
            if self.calls == 1:
                # The first step must actually change the observed application.
                super().execute(action, cancel_event)
                return ActionResult(executed=True, verified=True, summary="第 1 步执行成功（测试替身）。")
            raise AppError("DRIVER_READ_ONLY", self.error_message, status=400)

    class CrashingDriver(FakeUiaDriver):
        """Simulates a driver bug that escapes as a non-AppError exception."""

        def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
            raise RuntimeError("模拟驱动崩溃")

    def test_step_audit_marks_only_the_step_that_was_running(self) -> None:
        driver = self.FailOnSecondStepDriver()
        plane = ControlPlane(Repository(":memory:"), driver=driver)
        try:
            created = plane.create_task(goal="用计算器计算 2 + 3", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})

            self.assertEqual(driver.calls, 2)
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "DRIVER_READ_ONLY")
            self.assertEqual(task["verification"], "unverified")
            self.assertEqual(task["error_message"], driver.error_message)

            plan = task["plan"]
            self.assertGreaterEqual(len(plan), 3)
            # Step 0 finished before the driver raised: its audit fields stay intact.
            self.assertEqual(plan[0]["state"], "done")
            self.assertEqual(plan[0]["verification"], "verified")
            self.assertIsNone(plan[0]["error_code"])
            self.assertEqual(plan[0]["result_summary"], "第 1 步执行成功（测试替身）。")
            # Only step 1 was running when the exception escaped -> only it is failed.
            self.assertEqual(plan[1]["state"], "failed")
            self.assertEqual(plan[1]["error_code"], "DRIVER_READ_ONLY")
            self.assertEqual(plan[1]["result_summary"], driver.error_message)
            self.assertEqual(plan[1]["verification"], "unverified")
            self.assertTrue(all(item["state"] == "pending" for item in plan[2:]))
            self.assertTrue(all(item["state"] != "running" for item in plan))

            failed_events = [
                e for e in plane.get_events(task["id"])["events"] if e["type"] == "task.failed"
            ]
            self.assertEqual(len(failed_events), 1)
            self.assertEqual(failed_events[0]["payload"]["step_seq"], 1)
            self.assertEqual(failed_events[0]["payload"]["error_code"], "DRIVER_READ_ONLY")
            # No later action was attempted.
            started = [
                e["payload"]["step_seq"]
                for e in plane.get_events(task["id"])["events"]
                if e["type"] == "action.started"
            ]
            self.assertEqual(started, [0, 1])
        finally:
            plane.shutdown()

    def test_unexpected_driver_exception_still_marks_the_running_step_failed(self) -> None:
        plane = ControlPlane(Repository(":memory:"), driver=self.CrashingDriver())
        try:
            with self.assertLogs("handrail.runtime", level="ERROR") as logs:
                created = plane.create_task(goal="用计算器计算 2 + 3", mode="act", provider_id="demo")
                task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "INTERNAL_ERROR")
            self.assertEqual(task["plan"][0]["state"], "failed")
            self.assertEqual(task["plan"][0]["error_code"], "INTERNAL_ERROR")
            self.assertTrue(all(item["state"] != "running" for item in task["plan"]))
            self.assertTrue(any("Unexpected task worker failure" in line for line in logs.output))
        finally:
            plane.shutdown()

    def test_default_sandbox_system_info_reports_uia_disabled(self) -> None:
        info = new_plane().system_info()
        self.assertFalse(info["uia_observer"]["enabled"])
        self.assertEqual(info["uia_observer"]["real_desktop_input"], False)
        self.assertEqual(info["uia_observer"]["supported"], IS_WINDOWS)
        self.assertEqual(info["uia_observer"]["status"], "preview" if IS_WINDOWS else "unavailable")


class CliDriverSelectionTests(unittest.TestCase):
    def test_sandbox_is_default_and_unknown_driver_is_rejected(self) -> None:
        self.assertIsInstance(build_driver("sandbox"), SandboxDriver)
        with self.assertRaises(ValueError):
            build_driver("does-not-exist")

    def test_windows_only_drivers_are_rejected_on_other_platforms(self) -> None:
        if IS_WINDOWS:
            self.assertIsInstance(build_driver("windows-uia"), WindowsUiaObserverDriver)
        else:
            with self.assertRaises(ValueError):
                build_driver("windows-uia")
            with self.assertRaises(ValueError):
                build_driver("windows-probe")

    def test_doctor_payload_reports_uia_observer_preview_without_capturing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = _doctor_payload(Path(tmp), Path(tmp))
        self.assertIn("uia_observer", payload)
        observer = payload["uia_observer"]
        self.assertEqual(observer["supported"], IS_WINDOWS)
        self.assertFalse(observer["real_input"])
        self.assertEqual(observer["status"], "preview" if IS_WINDOWS else "unavailable")
        self.assertIn("note", observer)


@unittest.skipUnless(
    IS_WINDOWS and os.environ.get("OPENHANDRAIL_TEST_UIA") == "1",
    "真实 Windows UIA 观察集成测试默认跳过（需显式设置 OPENHANDRAIL_TEST_UIA=1）",
)
class WindowsUiaLiveObservationTests(unittest.TestCase):
    """Opt-in live test: reads only the foreground window's control tree."""

    def test_observation_is_bounded_shaped_and_read_only(self) -> None:
        driver = WindowsUiaObserverDriver(max_depth=4, max_elements=20)
        observation = driver.observe()
        self.assertEqual(observation.driver_id, DRIVER_ID)
        self.assertEqual(observation.platform, "windows")
        self.assertTrue(observation.state["supported"])
        self.assertTrue(observation.state["read_only"])
        self.assertLessEqual(len(observation.elements), 20)
        self.assertEqual(observation.state["element_count"], len(observation.elements))
        for index, element in enumerate(observation.elements):
            self.assertEqual(element["id"], f"uia-{index}")
            self.assertIn("role", element)
            self.assertIsInstance(element["name"], str)
            self.assertLessEqual(len(element["name"]), 160)
            self.assertGreaterEqual(element["depth"], 1)
            self.assertIsInstance(element["is_password"], bool)
            if element["is_password"]:
                self.assertEqual(element["name"], "••••••")
        self.assertLessEqual(len(observation.untrusted_content), 2000)
        self.assertFalse(driver.capabilities().real_input)


if __name__ == "__main__":
    unittest.main()
