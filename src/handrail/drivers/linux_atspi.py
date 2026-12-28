"""Read-only Linux AT-SPI2 accessibility observer (preview, ADR 0023).

Standard library only: ``ctypes`` loads ``libatspi.so.0`` (AT-SPI2 C API) and
walks the active top-level window of the accessibility registry. Only
properties are read (role, name, process id, states, extents); there is no
action, no ``AtspiAction`` call, no input injection, no screenshot and no
clipboard access. Everything is bounded by depth/element caps and a timeout,
and password roles are masked and never descended into.

Honest limits (see docs/roadmap.md support matrix):
- Requires an enabled AT-SPI accessibility bus (``AT_SPI_BUS_ADDRESS`` or a
  session bus with ``org.a11y.Bus``); otherwise observation fails with
  ``LINUX_ATSPI_UNAVAILABLE`` instead of falling back silently.
- Wayland: only observation is attempted (via AT-SPI); there is no X11/Wayland
  input preview in this module. XWayland-only facilities are not assumed.
- State enum values follow the stable AT-SPI2 ABI (ACTIVE=1, ENABLED=8,
  SHOWING=25). Not yet verified on real Linux desktops.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import re
import sys
from typing import Any, Protocol

from .a11y_tree import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_ELEMENTS,
    DEFAULT_OBSERVE_TIMEOUT,
    A11yObserverError,
    clip_text,
    clean_bounds,
    run_with_timeout,
    walk_a11y_tree,
)
from .linux_probe import x11_screen_metrics

IS_LINUX = sys.platform.startswith("linux")
DRIVER_ID = "linux-atspi"

WINDOW_ROLES = frozenset({"window", "dialog"})
# AT-SPI2 AtspiStateType ABI values.
STATE_ACTIVE = 1
STATE_ENABLED = 8
STATE_SHOWING = 25

_ROLE_MAP: dict[str, str] = {
    "push button": "button",
    "button": "button",
    "toggle button": "toggle_button",
    "entry": "edit",
    "text": "text",
    "label": "text",
    "password text": "edit",
    "frame": "window",
    "window": "window",
    "dialog": "dialog",
    "alert": "dialog",
    "file chooser": "dialog",
    "menu item": "menu_item",
    "check box": "check_box",
    "radio button": "radio_button",
    "page tab": "tab",
    "page tab list": "tab",
    "link": "hyperlink",
    "panel": "pane",
    "filler": "pane",
    "scroll pane": "pane",
    "list item": "list_item",
    "list": "list",
    "tree item": "tree_item",
    "tree table": "tree",
    "table cell": "data_item",
    "table": "table",
    "scroll bar": "scroll_bar",
    "slider": "slider",
    "combo box": "combo_box",
    "menu": "menu",
    "menu bar": "menu_bar",
    "tool bar": "tool_bar",
    "status bar": "status_bar",
    "progress bar": "progress_bar",
    "image": "image",
    "icon": "image",
    "canvas": "custom",
    "document frame": "document",
    "document web": "document",
    "edit bar": "edit",
    "paragraph": "text",
    "heading": "text",
    "section": "group",
}


class AtspiError(A11yObserverError):
    """Typed AT-SPI observation failure."""


def normalize_role(raw: Any) -> str:
    text = clip_text(raw, 64).strip().lower()
    if text in _ROLE_MAP:
        return _ROLE_MAP[text]
    cleaned = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return cleaned or "custom"


class AtspiBackend(Protocol):
    """Minimal handle API a backend must expose (real FFI or test fake)."""

    def desktop(self) -> Any: ...
    def children(self, node: Any) -> list[Any]: ...
    def release(self, node: Any) -> None: ...
    def describe(self, node: Any) -> dict[str, Any]: ...


def select_active_window(
    apps: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Pick the active top-level window from app descriptors (pure).

    Each app is ``{name, pid, windows: [{role, title, active, showing, ...}]}``.
    Prefers a showing window with ``active=True``; falls back to the first
    showing window-role candidate so observation still works on registries that
    omit the ACTIVE state.
    """

    fallback: tuple[dict[str, Any], dict[str, Any]] | None = None
    for app in apps:
        for window in app.get("windows", []):
            if not isinstance(window, dict):
                continue
            if window.get("showing") is False:
                continue
            if window.get("active") is True:
                return app, window
            if fallback is None and window.get("role") in WINDOW_ROLES:
                fallback = (app, window)
    return fallback


def _process_name(pid: int, fallback: str) -> str:
    if pid > 0:
        try:
            with open(f"/proc/{int(pid)}/comm", "r", encoding="utf-8", errors="replace") as handle:
                name = handle.read(120).strip()
            if name:
                return name
        except OSError:
            pass
    return fallback or "linux-app"


def _load_library(candidates: tuple[str, ...]) -> ctypes.CDLL | None:
    for name in candidates:
        if not name:
            continue
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


class _AtspiCtypesBackend:
    """Thin libatspi / libgobject binding used only on real Linux sessions."""

    def __init__(self) -> None:
        atspi_name = ""
        for candidate in ("libatspi.so.0", ctypes.util.find_library("atspi-2") or "",
                          ctypes.util.find_library("atspi") or "", "libatspi.so"):
            if candidate:
                try:
                    self.lib = ctypes.CDLL(candidate)
                    atspi_name = candidate
                    break
                except OSError:
                    continue
        else:
            raise AtspiError(
                "LINUX_ATSPI_UNAVAILABLE",
                "未找到 AT-SPI2 运行库（libatspi）：请安装 atspi2 运行库后重试。",
            )
        del atspi_name
        gobject = _load_library(("libgobject-2.0.so.0", ctypes.util.find_library("gobject-2.0") or ""))
        glib = _load_library(("libglib-2.0.so.0", ctypes.util.find_library("glib-2.0") or ""))
        self._unref_fn = None
        self._free_fn = None
        if gobject is not None:
            try:
                gobject.g_object_unref.argtypes = [ctypes.c_void_p]
                gobject.g_object_unref.restype = None
                self._unref_fn = gobject.g_object_unref
            except AttributeError:
                pass
        if glib is not None:
            try:
                glib.g_free.argtypes = [ctypes.c_void_p]
                glib.g_free.restype = None
                self._free_fn = glib.g_free
            except AttributeError:
                pass
        lib = self.lib
        lib.atspi_get_desktop.argtypes = [ctypes.c_int]
        lib.atspi_get_desktop.restype = ctypes.c_void_p
        lib.atspi_accessible_get_child_count.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.atspi_accessible_get_child_count.restype = ctypes.c_int
        lib.atspi_accessible_get_child_at_index.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        lib.atspi_accessible_get_child_at_index.restype = ctypes.c_void_p
        lib.atspi_accessible_get_name.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.atspi_accessible_get_name.restype = ctypes.c_void_p
        lib.atspi_accessible_get_role_name.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.atspi_accessible_get_role_name.restype = ctypes.c_void_p
        lib.atspi_accessible_get_process_id.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.atspi_accessible_get_process_id.restype = ctypes.c_uint
        lib.atspi_accessible_get_state_set.argtypes = [ctypes.c_void_p]
        lib.atspi_accessible_get_state_set.restype = ctypes.c_void_p
        lib.atspi_state_set_contains.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.atspi_state_set_contains.restype = ctypes.c_int
        lib.atspi_accessible_get_component_iface.argtypes = [ctypes.c_void_p]
        lib.atspi_accessible_get_component_iface.restype = ctypes.c_void_p
        lib.atspi_component_get_extents.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_void_p,
        ]
        lib.atspi_component_get_extents.restype = None

    def desktop(self) -> Any:
        return self.lib.atspi_get_desktop(0) or None

    def children(self, node: Any) -> list[Any]:
        count = int(self.lib.atspi_accessible_get_child_count(node, None))
        if count <= 0:
            return []
        result: list[Any] = []
        for index in range(min(count, 500)):
            child = self.lib.atspi_accessible_get_child_at_index(node, index, None)
            if child:
                result.append(child)
        return result

    def release(self, node: Any) -> None:
        if self._unref_fn is not None and node:
            self._unref_fn(node)

    def _take_string(self, pointer: Any) -> str:
        if not pointer:
            return ""
        try:
            raw = ctypes.cast(pointer, ctypes.c_char_p).value or b""
            return raw.decode("utf-8", errors="replace")
        finally:
            if self._free_fn is not None:
                self._free_fn(pointer)

    def _state(self, node: Any, state: int, *, default: bool = False) -> bool:
        state_set = self.lib.atspi_accessible_get_state_set(node)
        if not state_set:
            return default
        try:
            return bool(self.lib.atspi_state_set_contains(state_set, int(state)))
        finally:
            if self._unref_fn is not None:
                self._unref_fn(state_set)

    def _extents(self, node: Any) -> dict[str, int] | None:
        component = self.lib.atspi_accessible_get_component_iface(node)
        if not component:
            return None
        try:
            x = ctypes.c_int(0)
            y = ctypes.c_int(0)
            width = ctypes.c_int(0)
            height = ctypes.c_int(0)
            self.lib.atspi_component_get_extents(
                component, 0, ctypes.byref(x), ctypes.byref(y), ctypes.byref(width), ctypes.byref(height), None
            )
            return clean_bounds(x.value, y.value, width.value, height.value)
        finally:
            if self._unref_fn is not None:
                self._unref_fn(component)

    def describe(self, node: Any) -> dict[str, Any]:
        raw_role = self._take_string(self.lib.atspi_accessible_get_role_name(node, None))
        name = self._take_string(self.lib.atspi_accessible_get_name(node, None))
        is_password = "password" in raw_role.lower()
        return {
            "role": normalize_role(raw_role),
            "name": name,
            "automation_id": "",
            "bounds": self._extents(node),
            "is_password": is_password,
            "enabled": self._state(node, STATE_ENABLED, default=True),
            "offscreen": not self._state(node, STATE_SHOWING, default=True),
            "active": self._state(node, STATE_ACTIVE, default=False),
            "pid": int(self.lib.atspi_accessible_get_process_id(node, None)),
        }


def observe_foreground(
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
    timeout: float = DEFAULT_OBSERVE_TIMEOUT,
    backend: AtspiBackend | None = None,
    screen: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Observe the active top-level window through an AT-SPI2 backend.

    ``backend`` is injectable for unit tests; production callers use the real
    libatspi binding. Returns plain sanitized data and never raises anything
    except :class:`AtspiError` (or timeout mapped to it).
    """

    def run() -> dict[str, Any]:
        instance: AtspiBackend
        if backend is None:
            if not IS_LINUX:
                raise AtspiError("LINUX_ATSPI_UNAVAILABLE", "Linux AT-SPI 观察仅在 Linux 上可用。")
            instance = _AtspiCtypesBackend()
        else:
            instance = backend
        root = instance.desktop()
        if not root:
            raise AtspiError(
                "LINUX_ATSPI_UNAVAILABLE",
                "AT-SPI 无障碍总线不可用：请确认已启用辅助功能总线（如 GNOME 的 org.a11y.Bus）后重试。",
            )
        apps_handles = instance.children(root)
        app_descriptors: list[dict[str, Any]] = []
        handles_by_app: list[tuple[Any, list[Any]]] = []
        released: set[Any] = set()

        def handle_key(handle: Any) -> Any:
            return handle if isinstance(handle, int) else id(handle)

        def release_once(handle: Any) -> None:
            key = handle_key(handle)
            if key in released:
                return
            released.add(key)
            instance.release(handle)

        resolved_screen = screen if isinstance(screen, dict) else None
        try:
            for app in apps_handles:
                app_info = instance.describe(app)
                window_handles = instance.children(app)
                handles_by_app.append((app, window_handles))
                windows: list[dict[str, Any]] = []
                for window in window_handles:
                    try:
                        info = instance.describe(window)
                    except Exception:
                        release_once(window)
                        continue
                    if info.get("role") in WINDOW_ROLES:
                        windows.append(
                            {
                                "role": info["role"],
                                "title": clip_text(info.get("name"), 160),
                                "active": info.get("active") is True,
                                "showing": info.get("offscreen") is False,
                                "pid": int(info.get("pid") or 0),
                                "handle": window,
                            }
                        )
                    else:
                        release_once(window)
                app_descriptors.append(
                    {"name": clip_text(app_info.get("name"), 160), "pid": int(app_info.get("pid") or 0),
                     "windows": windows}
                )
            chosen = select_active_window(app_descriptors)
            if chosen is None:
                return {
                    "title": "",
                    "process": "",
                    "pid": 0,
                    "role": "",
                    "app": "foreground",
                    "elements": (),
                    "truncated": False,
                    "screen": resolved_screen if resolved_screen is not None else x11_screen_metrics(),
                }
            app_info, window_info = chosen
            kept_window = window_info["handle"]
            kept_key = handle_key(kept_window)
            for _app, window_handles in handles_by_app:
                for window in window_handles:
                    if handle_key(window) != kept_key:
                        release_once(window)
            try:
                elements, truncated = walk_a11y_tree(
                    kept_window,
                    describe=instance.describe,
                    children=instance.children,
                    release=instance.release,
                    max_depth=max_depth,
                    max_elements=max_elements,
                    id_prefix="atspi",
                )
            finally:
                release_once(kept_window)
            pid = int(window_info.get("pid") or app_info.get("pid") or 0)
            app_name = clip_text(app_info.get("name"), 120) or "linux-app"
            process = _process_name(pid, app_name)
            title = window_info.get("title") or app_name
            return {
                "title": title,
                "process": process,
                "pid": pid,
                "role": window_info.get("role") or "window",
                "app": process,
                "elements": elements,
                "truncated": truncated,
                "screen": resolved_screen if resolved_screen is not None else x11_screen_metrics(),
            }
        finally:
            for app, window_handles in handles_by_app:
                for window in window_handles:
                    if handle_key(window) not in released:
                        try:
                            release_once(window)
                        except Exception:
                            pass
            for app, _window_handles in handles_by_app:
                try:
                    instance.release(app)
                except Exception:
                    pass

    try:
        return run_with_timeout(run, timeout, name="handrail-atspi")
    except TimeoutError as exc:
        raise AtspiError("LINUX_ATSPI_TIMEOUT", f"AT-SPI 观察未在 {timeout:g} 秒内完成。") from exc
    except AtspiError:
        raise
    except Exception as exc:
        raise AtspiError("LINUX_ATSPI_FAILED", f"AT-SPI 观察失败：{exc}") from exc
