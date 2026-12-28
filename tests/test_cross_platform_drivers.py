"""macOS / Linux 只读驱动（ADR 0023）：树形状化、权限/错误映射、平台门控与 CLI。"""

from __future__ import annotations

import io
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from handrail.cli import _build_parser, _doctor_payload, build_driver, main
from handrail.domain import Action, AppError
from handrail.drivers import linux_atspi, linux_probe, macos_ax, macos_probe
from handrail.drivers.a11y_tree import PASSWORD_MASK, run_with_timeout, walk_a11y_tree
from handrail.drivers.linux_atspi import AtspiError, normalize_role, observe_foreground as observe_linux, select_active_window
from handrail.drivers.linux_atspi_driver import LinuxAtspiObserverDriver, atspi_supported
from handrail.drivers.linux_probe import LinuxProbeDriver, probe_supported as linux_supported, session_snapshot
from handrail.drivers.macos_ax import AxError, normalize_ax_role, observe_foreground as observe_macos, permission_report
from handrail.drivers.macos_ax_driver import MacosAxObserverDriver, ax_supported
from handrail.drivers.macos_probe import MacosProbeDriver, probe_supported as macos_supported, select_frontmost_window


def _walk(tree: dict, *, max_depth: int = 10, max_elements: int = 20, prefix: str = "ax") -> tuple:
    released: list[str] = []

    def describe(node: dict) -> dict:
        return {k: v for k, v in node.items() if k not in {"key", "children"}}

    def children(node: dict) -> list[dict]:
        return list(node.get("children", []))

    def release(node: dict) -> None:
        released.append(node["key"])

    elements, truncated = walk_a11y_tree(
        tree, describe=describe, children=children, release=release,
        max_depth=max_depth, max_elements=max_elements, id_prefix=prefix,
    )
    return elements, truncated, released


class A11yTreeTests(unittest.TestCase):
    def test_masks_passwords_never_descends_and_drops_unnamed_containers(self) -> None:
        tree = {
            "key": "root", "role": "window", "name": "Root",
            "children": [
                {"key": "btn", "role": "button", "name": "确定"},
                {"key": "grp", "role": "group", "name": "", "children": [
                    {"key": "edit", "role": "edit", "name": "输入" + "x" * 300,
                     "automation_id": "id-" + "y" * 100,
                     "bounds": {"left": 10, "top": 20, "right": 110, "bottom": 50}},
                ]},
                {"key": "pwd", "role": "edit", "name": "secret", "is_password": True,
                 "children": [{"key": "pwd-child", "role": "button", "name": "show"}]},
            ],
        }
        elements, truncated, released = _walk(tree, prefix="atspi")
        self.assertFalse(truncated)
        self.assertEqual([e["id"] for e in elements], ["atspi-0", "atspi-1", "atspi-2"])
        names = [e["name"] for e in elements]
        self.assertEqual(names[0], "确定")
        self.assertEqual(names[2], PASSWORD_MASK)
        self.assertEqual(len(names[1]), 160)
        self.assertEqual(elements[1]["automation_id"], "id-" + "y" * 61)
        self.assertEqual(elements[1]["bounds"], {"left": 10, "top": 20, "right": 110, "bottom": 50})
        self.assertEqual(elements[1]["depth"], 2)
        self.assertTrue(elements[2]["is_password"])
        self.assertEqual(elements[2]["automation_id"], "")
        self.assertNotIn("pwd-child", released)
        self.assertNotIn("show", names)
        self.assertEqual(set(released), {"btn", "grp", "edit", "pwd"})

    def test_keeps_named_groups_and_honours_element_cap_and_bad_nodes(self) -> None:
        tree = {
            "key": "root", "role": "window", "name": "Root",
            "children": [
                {"key": "g", "role": "group", "name": "工具栏", "children": [
                    {"key": "a", "role": "button", "name": "A"},
                    {"key": "b", "role": "button", "name": "B"},
                ]},
                {"key": "bad", "role": "button", "name": "boom", "explode": True},
                {"key": "c", "role": "button", "name": "C"},
            ],
        }

        def describe(node: dict) -> dict:
            if node.get("explode"):
                raise RuntimeError("boom")
            return {k: v for k, v in node.items() if k not in {"key", "children"}}

        released: list[str] = []
        elements, truncated = walk_a11y_tree(
            tree, describe=describe, children=lambda n: list(n.get("children", [])),
            release=lambda n: released.append(n["key"]), max_depth=5, max_elements=2, id_prefix="ax",
        )
        self.assertEqual([e["name"] for e in elements], ["工具栏", "A"])
        self.assertTrue(truncated)
        self.assertEqual(set(released), {"g", "a", "b", "bad", "c"})

    def test_run_with_timeout_inline_and_timeout(self) -> None:
        self.assertEqual(run_with_timeout(lambda: 7, None), 7)
        self.assertEqual(run_with_timeout(lambda: 8, 0), 8)
        with self.assertRaises(TimeoutError):
            run_with_timeout(lambda: time.sleep(0.2), 0.01)


class MacosProbeTests(unittest.TestCase):
    def test_select_frontmost_window_skips_non_zero_layers_and_bad_bounds(self) -> None:
        windows = [
            {"layer": 25, "owner": "WindowServer", "title": "", "pid": 1,
             "bounds": {"left": 0, "top": 0, "right": 100, "bottom": 20}},
            {"layer": 0, "owner": "Broken", "title": "x", "pid": 2, "bounds": {"left": 5, "top": 5, "right": 5, "bottom": 9}},
            {"layer": 0, "owner": "Notes", "title": "备忘录", "pid": 3,
             "bounds": {"left": 10, "top": 20, "right": 810, "bottom": 620}},
            {"layer": 0, "owner": "Safari", "title": "网页", "pid": 4,
             "bounds": {"left": 0, "top": 0, "right": 500, "bottom": 400}},
        ]
        chosen = select_frontmost_window(windows)
        self.assertEqual(chosen["owner"], "Notes")
        self.assertIsNone(select_frontmost_window(windows[:2]))
        self.assertIsNone(select_frontmost_window([]))

    def test_driver_unsupported_and_read_only_paths(self) -> None:
        driver = MacosProbeDriver()
        caps = driver.capabilities()
        self.assertEqual((caps.id, caps.platform, caps.actions, caps.real_input, caps.experimental),
                         ("macos-probe", "macos", (), False, True))
        with patch.object(macos_probe, "probe_supported", return_value=False):
            observation = driver.observe()
        self.assertEqual(observation.platform, "non-macos")
        self.assertFalse(observation.state["supported"])
        with self.assertRaises(AppError) as ctx:
            driver.execute(Action.from_dict({"type": "wait", "amount": 0}), threading.Event())
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")

    def test_driver_supported_path_maps_snapshot_to_observation(self) -> None:
        snapshot = {
            "screen": {"width": 1440, "height": 900},
            "foreground": {"has_window": True, "title": "备忘录", "owner": "Notes", "pid": 77,
                           "rect": {"left": 10, "top": 20, "right": 810, "bottom": 620}},
        }
        with patch.object(macos_probe, "probe_supported", return_value=True), \
                patch.object(macos_probe, "foreground_window_snapshot", return_value=snapshot):
            observation = MacosProbeDriver().observe()
        self.assertEqual(observation.platform, "macos")
        self.assertEqual(observation.driver_id, "macos-probe")
        self.assertTrue(observation.state["supported"])
        self.assertIn("1440×900", observation.summary)
        self.assertIn("备忘录", observation.summary)
        self.assertEqual(observation.untrusted_content, "备忘录")

    @unittest.skipIf(macos_probe.IS_MACOS, "仅验证非 macOS 平台的诚实拒绝")
    def test_real_probe_refuses_on_non_macos(self) -> None:
        with self.assertRaises(AppError) as ctx:
            macos_probe.foreground_window_snapshot()
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_PLATFORM")


class FakeAxBackend:
    def __init__(self, nodes: dict[str, dict], *, trusted: bool = True):
        self.nodes = nodes
        self.trusted_flag = trusted
        self.released: list[str] = []

    def trusted(self) -> bool:
        return self.trusted_flag

    def create_system_wide(self):
        return "system"

    def focused_application(self, system):
        return "app"

    def focused_window(self, app):
        return "win"

    def pid_of(self, app) -> int:
        return 4242

    def release(self, node) -> None:
        self.released.append(node if isinstance(node, str) else str(node))

    def describe(self, node) -> dict:
        raw = {k: v for k, v in self.nodes[node].items() if k != "children"}
        raw["role"] = normalize_ax_role(raw.get("role"))
        if raw.get("subrole") == "AXSecureTextField":
            raw["is_password"] = True
        return raw

    def children(self, node) -> list:
        return list(self.nodes[node].get("children", []))

    def screen_size(self) -> dict:
        return {"width": 1440, "height": 900}


class MacosAxTests(unittest.TestCase):
    def test_role_mapping(self) -> None:
        self.assertEqual(normalize_ax_role("AXButton"), "button")
        self.assertEqual(normalize_ax_role("AXTextField"), "edit")
        self.assertEqual(normalize_ax_role("AXStaticText"), "text")
        self.assertEqual(normalize_ax_role("AXSecureTextField"), "edit")
        self.assertEqual(normalize_ax_role("AXFancyWidget"), "fancy_widget")
        self.assertEqual(normalize_ax_role(""), "custom")

    def _nodes(self) -> dict[str, dict]:
        return {
            "app": {"role": "AXApplication", "name": "Notes.app", "enabled": True},
            "win": {"role": "AXWindow", "name": "备忘录", "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600},
                    "children": ["btn", "pwd", "grp"]},
            "btn": {"role": "AXButton", "name": "新建", "automation_id": "new-note"},
            "pwd": {"role": "AXTextField", "subrole": "AXSecureTextField", "name": "口令", "is_password": True,
                    "children": ["secret-child"]},
            "grp": {"role": "AXGroup", "name": "", "children": ["edit"]},
            "edit": {"role": "AXTextArea", "name": "正文"},
            "secret-child": {"role": "AXButton", "name": "显示"},
        }

    def test_observe_maps_tree_masks_password_and_releases_handles(self) -> None:
        backend = FakeAxBackend(self._nodes())
        info = observe_macos(backend=backend, screen={"width": 1440, "height": 900})
        self.assertEqual(info["title"], "备忘录")
        self.assertEqual((info["process"], info["pid"], info["role"]), ("Notes.app", 4242, "window"))
        self.assertTrue(info["permissions"]["accessibility_trusted"])
        names = [e["name"] for e in info["elements"]]
        self.assertEqual(names, ["新建", PASSWORD_MASK, "正文"])
        self.assertEqual([e["id"] for e in info["elements"]], ["ax-0", "ax-1", "ax-2"])
        self.assertTrue(info["elements"][1]["is_password"])
        self.assertNotIn("secret-child", backend.released)
        self.assertEqual(set(backend.released), {"system", "btn", "pwd", "grp", "edit", "win", "app"})

    def test_permission_denied_and_timeout_errors(self) -> None:
        backend = FakeAxBackend(self._nodes(), trusted=False)
        with self.assertRaises(AxError) as ctx:
            observe_macos(backend=backend)
        self.assertEqual(ctx.exception.code, "MACOS_AX_PERMISSION_DENIED")
        self.assertIn("系统设置", ctx.exception.message)

        class SlowAxBackend(FakeAxBackend):
            def trusted(self) -> bool:
                time.sleep(0.2)
                return True

        with self.assertRaises(AxError) as ctx:
            observe_macos(backend=SlowAxBackend(self._nodes()), timeout=0.01)
        self.assertEqual(ctx.exception.code, "MACOS_AX_TIMEOUT")

    def test_driver_mapping_errors_and_unsupported_platform(self) -> None:
        driver = MacosAxObserverDriver()
        caps = driver.capabilities()
        self.assertEqual((caps.id, caps.platform, caps.actions, caps.real_input), ("macos-ax", "macos", (), False))
        with patch("handrail.drivers.macos_ax_driver.IS_MACOS", False):
            observation = driver.observe()
        self.assertEqual((observation.platform, observation.state["supported"]), ("non-macos", False))
        sample = {
            "title": "备忘录", "process": "Notes.app", "pid": 4242, "role": "window",
            "elements": ({"id": "ax-0", "role": "button", "name": "新建", "automation_id": "",
                          "runtime_id": "", "is_password": False, "enabled": True,
                          "offscreen": False, "depth": 1, "bounds": None},),
            "truncated": False, "screen": {"width": 1440, "height": 900},
            "permissions": {"accessibility_trusted": True},
        }
        with patch("handrail.drivers.macos_ax_driver.IS_MACOS", True), \
                patch("handrail.drivers.macos_ax_driver.observe_foreground", return_value=sample):
            observation = driver.observe()
        self.assertEqual(observation.platform, "macos")
        self.assertEqual(observation.app, "Notes.app")
        self.assertIn("AXUIElement 只读读取到 1 个控件", observation.summary)
        self.assertEqual(observation.state["window"]["pid"], 4242)
        self.assertIn("新建", observation.untrusted_content)

        for code, expected_status in (("MACOS_AX_PERMISSION_DENIED", 403), ("MACOS_AX_TIMEOUT", 503),
                                      ("MACOS_AX_UNAVAILABLE", 503), ("MACOS_AX_FAILED", 400)):
            with self.subTest(code=code):
                with patch("handrail.drivers.macos_ax_driver.IS_MACOS", True), \
                        patch("handrail.drivers.macos_ax_driver.observe_foreground",
                              side_effect=AxError(code, "x")):
                    with self.assertRaises(AppError) as ctx:
                        driver.observe()
                    self.assertEqual((ctx.exception.code, ctx.exception.status), (code, expected_status))

        with self.assertRaises(AppError) as ctx:
            driver.execute(Action.from_dict({"type": "wait", "amount": 0}), threading.Event())
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")

    def test_permission_report_and_macos_permissions_shape(self) -> None:
        self.assertFalse(permission_report(trusted=None, screen_capture=None, supported=False)["supported"])
        untrusted = permission_report(trusted=False, screen_capture=None, supported=True)
        self.assertIn("系统设置", untrusted["guidance"])
        screen = permission_report(trusted=True, screen_capture=False, supported=True)
        self.assertIn("屏幕录制", screen["guidance"])
        self.assertIn("就绪", permission_report(trusted=True, screen_capture=True, supported=True)["guidance"])
        with patch.object(macos_ax, "IS_MACOS", True), \
                patch.object(macos_ax, "_probe_accessibility_trusted", return_value=True), \
                patch.object(macos_ax, "_probe_screen_capture", return_value=False):
            report = macos_ax.macos_permissions()
        self.assertEqual((report["supported"], report["accessibility_trusted"], report["screen_capture"]),
                         (True, True, False))
        if not macos_ax.IS_MACOS:
            self.assertFalse(macos_ax.macos_permissions()["supported"])


class LinuxProbeTests(unittest.TestCase):
    def test_session_snapshot_classifies_x11_wayland_and_unknown(self) -> None:
        screen = {"width": 1366, "height": 768, "source": "x11"}
        with patch.object(linux_probe, "IS_LINUX", True):
            wayland = session_snapshot(
                {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
                 "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
                 "XDG_CURRENT_DESKTOP": "GNOME"}, screen=screen,
            )
            self.assertTrue(wayland["supported"])
            self.assertEqual(wayland["session_type"], "wayland")
            self.assertTrue(wayland["wayland_display"])
            self.assertFalse(wayland["display"])
            self.assertTrue(wayland["atspi_bus"])
            self.assertEqual(wayland["desktop"], "GNOME")
            self.assertEqual(wayland["screen"], screen)
            self.assertIsInstance(wayland["atspi_library"], str)
            self.assertIsInstance(wayland["x11_library"], str)
            x11 = session_snapshot({"DISPLAY": ":0"}, screen=screen)
            self.assertEqual((x11["session_type"], x11["display"]), ("x11", True))
            unknown = session_snapshot({}, screen={"width": 0, "height": 0, "source": "unavailable"})
            self.assertEqual(unknown["session_type"], "unknown")
        if not linux_probe.IS_LINUX:
            self.assertFalse(session_snapshot({})["supported"])

    def test_driver_unsupported_supported_and_read_only_paths(self) -> None:
        driver = LinuxProbeDriver()
        caps = driver.capabilities()
        self.assertEqual((caps.id, caps.platform, caps.actions, caps.real_input, caps.experimental),
                         ("linux-probe", "linux", (), False, True))
        with patch.object(linux_probe, "probe_supported", return_value=False):
            observation = driver.observe()
        self.assertEqual((observation.platform, observation.state["supported"]), ("non-linux", False))
        sample = {
            "supported": True, "session_type": "x11", "desktop": "GNOME", "display": True,
            "wayland_display": False, "atspi_bus": True, "atspi_library": "libatspi.so.0",
            "x11_library": "libX11.so.6", "screen": {"width": 1920, "height": 1080, "source": "x11"},
            "note": "x",
        }
        with patch.object(linux_probe, "probe_supported", return_value=True), \
                patch.object(linux_probe, "session_snapshot", return_value=sample):
            observation = driver.observe()
        self.assertEqual(observation.platform, "linux")
        self.assertIn("会话 x11", observation.summary)
        self.assertIn("1920×1080", observation.summary)
        self.assertIn("GNOME", observation.summary)
        with self.assertRaises(AppError) as ctx:
            driver.execute(Action.from_dict({"type": "wait", "amount": 0}), threading.Event())
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")
        metrics = linux_probe.x11_screen_metrics()
        self.assertEqual(set(metrics), {"width", "height", "source"})


class FakeAtspiBackend:
    def __init__(self, info: dict[str, dict], tree: dict[str, list[str]], *, desktop="root"):
        self.info = info
        self.tree = tree
        self.root = desktop
        self.released: list[str] = []

    def desktop(self):
        return self.root

    def children(self, node) -> list:
        return list(self.tree.get(node, []))

    def release(self, node) -> None:
        self.released.append(node)

    def describe(self, node) -> dict:
        return dict(self.info[node])


class LinuxAtspiTests(unittest.TestCase):
    def test_role_mapping_and_active_window_selection(self) -> None:
        self.assertEqual(normalize_role("push button"), "button")
        self.assertEqual(normalize_role("entry"), "edit")
        self.assertEqual(normalize_role("password text"), "edit")
        self.assertEqual(normalize_role("frame"), "window")
        self.assertEqual(normalize_role("Weird Role!"), "weird_role")
        self.assertEqual(normalize_role(""), "custom")
        apps = [
            {"name": "a", "pid": 1, "windows": [{"role": "window", "title": "hidden", "active": True, "showing": False}]},
            {"name": "b", "pid": 2, "windows": [{"role": "window", "title": "first", "active": False, "showing": True}]},
            {"name": "c", "pid": 3, "windows": [{"role": "window", "title": "active", "active": True, "showing": True},
                                               {"role": "window", "title": "other", "active": True, "showing": True}]},
        ]
        chosen = select_active_window(apps)
        self.assertEqual((chosen[0]["name"], chosen[1]["title"]), ("c", "active"))
        fallback = select_active_window([apps[1]])
        self.assertEqual(fallback[1]["title"], "first")
        self.assertIsNone(select_active_window([]))
        self.assertIsNone(select_active_window([apps[0]]))

    def _backend(self) -> FakeAtspiBackend:
        info = {
            "root": {"role": "desktop frame", "name": "desktop", "pid": 0, "bounds": None, "is_password": False,
                     "enabled": True, "offscreen": False, "active": False},
            "app1": {"role": "application", "name": "gnome-terminal", "pid": 100, "bounds": None,
                     "is_password": False, "enabled": True, "offscreen": False, "active": False},
            "w1": {"role": "window", "name": "终端", "pid": 100, "bounds": {"left": 0, "top": 0, "right": 400, "bottom": 300},
                   "is_password": False, "enabled": True, "offscreen": False, "active": False},
            "w2": {"role": "window", "name": "目标窗口", "pid": 999999, "bounds": {"left": 50, "top": 60, "right": 850, "bottom": 660},
                   "is_password": False, "enabled": True, "offscreen": False, "active": True},
            "btn": {"role": "button", "name": "确定", "pid": 0, "bounds": {"left": 100, "top": 100, "right": 180, "bottom": 130},
                    "is_password": False, "enabled": True, "offscreen": False, "active": False},
            "pwd": {"role": "edit", "name": "口令", "pid": 0, "bounds": {"left": 100, "top": 150, "right": 280, "bottom": 180},
                    "is_password": True, "enabled": True, "offscreen": False, "active": False},
            "grp": {"role": "pane", "name": "", "pid": 0, "bounds": None, "is_password": False,
                    "enabled": True, "offscreen": True, "active": False},
            "edit": {"role": "edit", "name": "输入框", "pid": 0, "bounds": {"left": 100, "top": 200, "right": 400, "bottom": 230},
                     "is_password": False, "enabled": True, "offscreen": True, "active": False},
            "w3": {"role": "window", "name": "其它", "pid": 200, "bounds": {"left": 0, "top": 0, "right": 300, "bottom": 200},
                   "is_password": False, "enabled": True, "offscreen": False, "active": False},
            "app2": {"role": "application", "name": "other-app", "pid": 200, "bounds": None,
                     "is_password": False, "enabled": True, "offscreen": False, "active": False},
        }
        tree = {
            "root": ["app1", "app2"],
            "app1": ["w1", "w2"],
            "app2": ["w3"],
            "w2": ["btn", "pwd", "grp", "ghost"],
            "grp": ["edit"],
            "pwd": ["secret-child"],
            "edit": [],
        }
        info["ghost"] = {"role": "pane", "name": "", "pid": 0, "bounds": None, "is_password": False,
                         "enabled": True, "offscreen": False, "active": False}
        return FakeAtspiBackend(info, tree)

    def test_observe_selects_active_window_masks_password_and_releases(self) -> None:
        backend = self._backend()
        info = observe_linux(backend=backend, screen={"width": 1366, "height": 768, "source": "x11"})
        self.assertEqual((info["title"], info["role"], info["pid"]), ("目标窗口", "window", 999999))
        self.assertEqual(info["process"], "gnome-terminal")
        self.assertEqual([e["id"] for e in info["elements"]], ["atspi-0", "atspi-1", "atspi-2"])
        self.assertEqual([e["name"] for e in info["elements"]], ["确定", PASSWORD_MASK, "输入框"])
        self.assertTrue(info["elements"][1]["is_password"])
        self.assertTrue(info["elements"][2]["offscreen"])
        self.assertEqual(info["screen"], {"width": 1366, "height": 768, "source": "x11"})
        self.assertNotIn("secret-child", backend.released)
        for expected in ("w1", "w3", "w2", "btn", "pwd", "grp", "edit", "ghost", "app1", "app2"):
            self.assertIn(expected, backend.released)

    def test_observe_unavailable_and_timeout_errors(self) -> None:
        backend = self._backend()
        backend.root = None
        with self.assertRaises(AtspiError) as ctx:
            observe_linux(backend=backend, screen={})
        self.assertEqual(ctx.exception.code, "LINUX_ATSPI_UNAVAILABLE")

        class SlowAtspiBackend(FakeAtspiBackend):
            def desktop(self):
                time.sleep(0.2)
                return super().desktop()

        with self.assertRaises(AtspiError) as ctx:
            observe_linux(backend=SlowAtspiBackend(self._backend().info, self._backend().tree), timeout=0.01)
        self.assertEqual(ctx.exception.code, "LINUX_ATSPI_TIMEOUT")

    def test_driver_mapping_errors_and_unsupported_platform(self) -> None:
        driver = LinuxAtspiObserverDriver()
        caps = driver.capabilities()
        self.assertEqual((caps.id, caps.platform, caps.actions, caps.real_input), ("linux-atspi", "linux", (), False))
        with patch("handrail.drivers.linux_atspi_driver.IS_LINUX", False):
            observation = driver.observe()
        self.assertEqual((observation.platform, observation.state["supported"]), ("non-linux", False))
        sample = {
            "title": "目标窗口", "process": "gnome-terminal", "pid": 100, "role": "window",
            "elements": ({"id": "atspi-0", "role": "button", "name": "确定", "automation_id": "",
                          "runtime_id": "", "is_password": False, "enabled": True,
                          "offscreen": False, "depth": 1, "bounds": None},),
            "truncated": False, "screen": {"width": 1366, "height": 768, "source": "x11"},
        }
        with patch("handrail.drivers.linux_atspi_driver.IS_LINUX", True), \
                patch("handrail.drivers.linux_atspi_driver.observe_foreground", return_value=sample):
            observation = driver.observe()
        self.assertEqual(observation.platform, "linux")
        self.assertEqual(observation.app, "gnome-terminal")
        self.assertIn("AT-SPI2 只读读取到 1 个控件", observation.summary)
        self.assertEqual(observation.state["window"]["title"], "目标窗口")
        for code, expected_status in (("LINUX_ATSPI_UNAVAILABLE", 503), ("LINUX_ATSPI_TIMEOUT", 503),
                                      ("LINUX_ATSPI_FAILED", 400)):
            with self.subTest(code=code):
                with patch("handrail.drivers.linux_atspi_driver.IS_LINUX", True), \
                        patch("handrail.drivers.linux_atspi_driver.observe_foreground",
                              side_effect=AtspiError(code, "x")):
                    with self.assertRaises(AppError) as ctx:
                        driver.observe()
                    self.assertEqual((ctx.exception.code, ctx.exception.status), (code, expected_status))
        with self.assertRaises(AppError) as ctx:
            driver.execute(Action.from_dict({"type": "wait", "amount": 0}), threading.Event())
        self.assertEqual(ctx.exception.code, "DRIVER_READ_ONLY")


class CrossPlatformCliTests(unittest.TestCase):
    def test_build_driver_platform_gates(self) -> None:
        expectations = (
            ("macos-probe", macos_supported()),
            ("macos-ax", ax_supported()),
            ("linux-probe", linux_supported()),
            ("linux-atspi", atspi_supported()),
        )
        for name, supported in expectations:
            with self.subTest(driver=name):
                if supported:
                    driver = build_driver(name)
                    self.assertEqual(driver.capabilities().id, name)
                else:
                    with self.assertRaises(ValueError) as ctx:
                        build_driver(name)
                    self.assertIn("仅在", str(ctx.exception))
        args = _build_parser().parse_args(["serve", "--driver", "linux-atspi"])
        self.assertEqual(args.driver, "linux-atspi")

    def test_doctor_payload_and_output_include_cross_platform_status(self) -> None:
        payload = _doctor_payload(Path("."), Path("."))
        cross = payload["cross_platform"]
        macos = cross["macos"]
        linux = cross["linux"]
        for key in ("supported", "probe_driver", "ax_driver", "ax_supported", "permissions", "input_preview", "note"):
            self.assertIn(key, macos)
        for key in ("accessibility_trusted", "screen_capture", "guidance"):
            self.assertIn(key, macos["permissions"])
        for key in ("supported", "probe_driver", "atspi_driver", "atspi_supported", "session", "input_preview", "note"):
            self.assertIn(key, linux)
        for key in ("session_type", "display", "wayland_display", "atspi_bus", "screen"):
            self.assertIn(key, linux["session"])
        self.assertIs(macos["input_preview"], False)
        self.assertIs(linux["input_preview"], False)
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(["doctor"])
        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("macOS 只读驱动", out)
        self.assertIn("Linux 只读驱动", out)


if __name__ == "__main__":
    unittest.main()
