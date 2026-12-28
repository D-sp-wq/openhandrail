"""只读跨平台桌面感知驱动测试（macOS AX / Linux AT-SPI2，ADR 0026）。

标准库 unittest（项目未使用 pytest）。真机 TCC / AT-SPI2 只读用例通过环境
变量 opt-in（``OPENHANDRAIL_TEST_AX=1`` / ``OPENHANDRAIL_TEST_ATSPI=1``），
默认跳过。
"""

from __future__ import annotations

import os
import time
import unittest

from handrail.domain import Action, AppError
from handrail.drivers._accessibility_common import (
    PASSWORD_MASK,
    sanitize_element,
    shape_elements,
    walk_tree,
)
from handrail.drivers.linux_atspi_driver import (
    AtSpiError,
    LinuxAtSpiObserver,
    linux_atspi_status,
    linux_atspi_supported,
)
from handrail.drivers.macos_ax_driver import (
    AxError,
    MacAccessibilityObserver,
    macos_ax_status,
    macos_ax_supported,
)
from handrail.privacy_mask import AppMaskRule, MaskConfig


def _fake_info(**overrides):
    info = {
        "app": "com.example.Editor",
        "title": "编辑器",
        "truncated": False,
        "elements": [
            {
                "role": "window",
                "name": "主窗口",
                "identifier": "win-1",
                "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600},
                "enabled": True,
                "offscreen": False,
                "depth": 1,
            },
            {
                "role": "button",
                "name": "保存",
                "identifier": "btn-save",
                "bounds": {"left": 10, "top": 10, "right": 90, "bottom": 40},
                "depth": 2,
            },
            {
                "role": "edit",
                "name": "密码",
                "identifier": "pwd",
                "is_password": True,
                "value": "hunter2",
                "depth": 2,
            },
        ],
    }
    info.update(overrides)
    return info


class FakeBackend:
    """Injectable backend used to exercise the driver mapping on any platform."""

    def __init__(
        self,
        *,
        platform_supported: bool = True,
        permission: str = "granted",
        info=None,
        delay: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self._platform_supported = platform_supported
        self._permission = permission
        self._info = info if info is not None else _fake_info()
        self._delay = delay
        self._error = error

    def platform_supported(self) -> bool:
        return self._platform_supported

    def permission(self) -> str:
        return self._permission

    def observe(self, *, max_depth: int, max_elements: int):
        if self._delay:
            time.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._info


class CommonHelperTests(unittest.TestCase):
    def test_sanitize_masks_password_and_cleans_bounds(self) -> None:
        element = sanitize_element(
            {
                "role": "edit",
                "name": "Secret",
                "identifier": "pwd",
                "is_password": True,
                "value": "hunter2",
                "bounds": {"left": "x", "top": 0, "right": 1, "bottom": 1},
            }
        )
        self.assertEqual(element["name"], PASSWORD_MASK)
        self.assertTrue(element["is_password"])
        self.assertNotIn("value", element)
        self.assertIsNone(element["bounds"])

    def test_walk_tree_marks_truncated_when_depth_exceeded(self) -> None:
        def make_chain(depth):
            node = {"role": "leaf", "children": []}
            for _ in range(depth):
                node = {"role": "group", "children": [node]}
            return node

        root = make_chain(6)
        elements, truncated = walk_tree(
            root,
            describe=lambda node: {"role": node["role"], "name": ""},
            children=lambda node: node["children"],
            max_depth=3,
            max_elements=80,
        )
        self.assertTrue(truncated)
        self.assertTrue(all(item["depth"] <= 3 for item in elements))

    def test_walk_tree_marks_truncated_when_count_exceeded(self) -> None:
        root = {"role": "root", "children": [{"role": "item", "children": []} for _ in range(10)]}
        elements, truncated = walk_tree(
            root,
            describe=lambda node: {"role": node["role"], "name": ""},
            children=lambda node: node["children"],
            max_depth=4,
            max_elements=3,
        )
        self.assertTrue(truncated)
        self.assertEqual(len(elements), 3)

    def test_shape_elements_assigns_ids_and_caps(self) -> None:
        kept, truncated = shape_elements([{"role": "a"}] * 5, prefix="ax", max_elements=2)
        self.assertTrue(truncated)
        self.assertEqual([item["id"] for item in kept], ["ax-0", "ax-1"])


class MacObserverTests(unittest.TestCase):
    def test_capabilities_declare_read_only_darwin(self) -> None:
        caps = MacAccessibilityObserver(backend=FakeBackend()).capabilities()
        self.assertEqual(caps.id, "macos-ax")
        self.assertEqual(caps.platform, "darwin")
        self.assertEqual(caps.actions, ())
        self.assertFalse(caps.real_input)
        self.assertEqual(caps.verification, "none")
        self.assertEqual(caps.source_driver, "macos-ax")

    def test_element_mapping_and_password_redaction(self) -> None:
        observation = MacAccessibilityObserver(backend=FakeBackend()).observe()
        self.assertEqual(observation.driver_id, "macos-ax")
        self.assertEqual(observation.platform, "darwin")
        self.assertEqual(len(observation.elements), 3)
        first = observation.elements[0]
        self.assertEqual(first["id"], "ax-0")
        for key in ("role", "name", "identifier", "is_password", "enabled", "offscreen", "bounds"):
            self.assertIn(key, first)
        password = next(e for e in observation.elements if e["is_password"])
        self.assertEqual(password["name"], PASSWORD_MASK)
        self.assertNotIn("hunter2", str(observation.to_untrusted_dict()))

    def test_truncated_flag_propagates(self) -> None:
        observation = MacAccessibilityObserver(
            backend=FakeBackend(info=_fake_info(truncated=True))
        ).observe()
        self.assertTrue(observation.state["truncated"])

    def test_permission_denied_raises_stable_code(self) -> None:
        with self.assertRaises(AppError) as ctx:
            MacAccessibilityObserver(backend=FakeBackend(permission="denied")).observe()
        self.assertEqual(ctx.exception.code, "AX_PERMISSION_DENIED")
        self.assertEqual(ctx.exception.status, 503)

    def test_permission_unknown_degrades_to_denied(self) -> None:
        with self.assertRaises(AppError) as ctx:
            MacAccessibilityObserver(backend=FakeBackend(permission="unknown")).observe()
        self.assertEqual(ctx.exception.code, "AX_PERMISSION_DENIED")

    def test_timeout_raises_ax_timeout(self) -> None:
        driver = MacAccessibilityObserver(backend=FakeBackend(delay=0.5), timeout=0.05)
        with self.assertRaises(AppError) as ctx:
            driver.observe()
        self.assertEqual(ctx.exception.code, "AX_TIMEOUT")
        self.assertEqual(ctx.exception.status, 503)

    def test_backend_error_maps_to_stable_code(self) -> None:
        driver = MacAccessibilityObserver(
            backend=FakeBackend(error=AxError("AX_UNAVAILABLE", "框架不可用"))
        )
        with self.assertRaises(AppError) as ctx:
            driver.observe()
        self.assertEqual(ctx.exception.code, "AX_UNAVAILABLE")
        self.assertEqual(ctx.exception.status, 503)

    def test_execute_is_read_only(self) -> None:
        action = Action.from_dict({"type": "press_key", "key": "ENTER"})
        with self.assertRaises(AppError) as ctx:
            MacAccessibilityObserver(backend=FakeBackend()).execute(action, None)
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")

    def test_unsupported_platform_returns_unsupported_observation(self) -> None:
        observation = MacAccessibilityObserver(
            backend=FakeBackend(platform_supported=False)
        ).observe()
        self.assertFalse(observation.state["supported"])
        self.assertEqual(observation.platform, "non-darwin")

    def test_privacy_mask_deny_and_mask_all(self) -> None:
        deny = MaskConfig(rules=(AppMaskRule("com.example.editor", "deny"),))
        observation = MacAccessibilityObserver(
            backend=FakeBackend(info=_fake_info(app="com.example.Editor")), mask_config=deny
        ).observe()
        self.assertEqual(observation.elements, ())
        self.assertIn("deny", observation.summary)

        mask_all = MaskConfig(rules=(AppMaskRule("*", "mask_all"),))
        observation = MacAccessibilityObserver(
            backend=FakeBackend(), mask_config=mask_all
        ).observe()
        for element in observation.elements:
            self.assertEqual(element["name"], PASSWORD_MASK)


class LinuxObserverTests(unittest.TestCase):
    def test_capabilities_declare_read_only_linux(self) -> None:
        caps = LinuxAtSpiObserver(backend=FakeBackend()).capabilities()
        self.assertEqual(caps.id, "linux-atspi")
        self.assertEqual(caps.platform, "linux")
        self.assertEqual(caps.actions, ())
        self.assertFalse(caps.real_input)
        self.assertEqual(caps.source_driver, "linux-atspi")

    def test_element_mapping_and_password_redaction(self) -> None:
        observation = LinuxAtSpiObserver(backend=FakeBackend()).observe()
        self.assertEqual(observation.driver_id, "linux-atspi")
        self.assertEqual(observation.platform, "linux")
        first = observation.elements[0]
        self.assertEqual(first["id"], "atspi-0")
        password = next(e for e in observation.elements if e["is_password"])
        self.assertEqual(password["name"], PASSWORD_MASK)
        self.assertNotIn("hunter2", str(observation.to_untrusted_dict()))

    def test_truncated_flag_propagates(self) -> None:
        observation = LinuxAtSpiObserver(
            backend=FakeBackend(info=_fake_info(truncated=True))
        ).observe()
        self.assertTrue(observation.state["truncated"])

    def test_atspi_unavailable_raises_stable_code(self) -> None:
        driver = LinuxAtSpiObserver(
            backend=FakeBackend(error=AtSpiError("ATSPI_UNAVAILABLE", "总线不可用"))
        )
        with self.assertRaises(AppError) as ctx:
            driver.observe()
        self.assertEqual(ctx.exception.code, "ATSPI_UNAVAILABLE")
        self.assertEqual(ctx.exception.status, 503)

    def test_timeout_raises_atspi_timeout(self) -> None:
        driver = LinuxAtSpiObserver(backend=FakeBackend(delay=0.5), timeout=0.05)
        with self.assertRaises(AppError) as ctx:
            driver.observe()
        self.assertEqual(ctx.exception.code, "ATSPI_TIMEOUT")
        self.assertEqual(ctx.exception.status, 503)

    def test_execute_is_read_only(self) -> None:
        action = Action.from_dict({"type": "press_key", "key": "ENTER"})
        with self.assertRaises(AppError) as ctx:
            LinuxAtSpiObserver(backend=FakeBackend()).execute(action, None)
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")

    def test_wayland_restriction_is_declared(self) -> None:
        observation = LinuxAtSpiObserver(
            backend=FakeBackend(info=_fake_info(session_type="wayland"))
        ).observe()
        self.assertEqual(observation.state["session_type"], "wayland")
        self.assertTrue(observation.state["restricted"])
        self.assertIn("Wayland", observation.summary)

    def test_unsupported_platform_returns_unsupported_observation(self) -> None:
        observation = LinuxAtSpiObserver(
            backend=FakeBackend(platform_supported=False)
        ).observe()
        self.assertFalse(observation.state["supported"])
        self.assertEqual(observation.platform, "non-linux")

    def test_privacy_mask_deny(self) -> None:
        deny = MaskConfig(rules=(AppMaskRule("com.example.editor", "deny"),))
        observation = LinuxAtSpiObserver(
            backend=FakeBackend(info=_fake_info(app="com.example.Editor")), mask_config=deny
        ).observe()
        self.assertEqual(observation.elements, ())
        self.assertIn("deny", observation.summary)


class StatusReportingTests(unittest.TestCase):
    def test_macos_status_honest_on_non_macos(self) -> None:
        if not macos_ax_supported():
            status = macos_ax_status()
            self.assertFalse(status["supported"])
            self.assertEqual(status["status"], "unsupported")
            self.assertIn("macOS", status["reason"])

    def test_linux_status_honest_on_non_linux(self) -> None:
        if not linux_atspi_supported():
            status = linux_atspi_status()
            self.assertFalse(status["supported"])
            self.assertEqual(status["status"], "unsupported")
            self.assertIn("Linux", status["reason"])


@unittest.skipUnless(
    os.environ.get("OPENHANDRAIL_TEST_AX") == "1" and macos_ax_supported(),
    "真机 macOS Accessibility 只读用例需 OPENHANDRAIL_TEST_AX=1 且运行于 macOS",
)
class MacRealIntegrationTests(unittest.TestCase):
    def test_real_observe_does_not_crash(self) -> None:
        observation = MacAccessibilityObserver().observe()
        self.assertEqual(observation.driver_id, "macos-ax")


@unittest.skipUnless(
    os.environ.get("OPENHANDRAIL_TEST_ATSPI") == "1" and linux_atspi_supported(),
    "真机 Linux AT-SPI2 只读用例需 OPENHANDRAIL_TEST_ATSPI=1 且运行于 Linux",
)
class LinuxRealIntegrationTests(unittest.TestCase):
    def test_real_observe_does_not_crash(self) -> None:
        observation = LinuxAtSpiObserver().observe()
        self.assertEqual(observation.driver_id, "linux-atspi")


if __name__ == "__main__":
    unittest.main()