"""Read-only macOS Accessibility (AXUIElement) observer (preview, ADR 0023).

Standard library only: ``ctypes`` calls the ApplicationServices
``AXUIElement`` API to read the focused application/window tree (role,
subrole, title, description, identifier, position/size, enabled). It never
uses ``AXUIElementSetAttributeValue``, never calls ``AXUIElementPerformAction``,
never captures pixels and never injects input.

Honest limits:
- Requires TCC Accessibility permission for the hosting terminal/app; without
  it observation raises ``MACOS_AX_PERMISSION_DENIED`` with guidance instead
  of returning an empty tree.
- Bounded by depth/element caps and a timeout; password fields
  (``AXSecureTextField``) are masked and never descended into.
- Not yet verified on real macOS hardware (see docs/roadmap.md).
"""

from __future__ import annotations

import ctypes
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

IS_MACOS = sys.platform == "darwin"
DRIVER_ID = "macos-ax"

_AX_ERROR_API_DISABLED = -25211  # kAXErrorAPIDisabled
_KAX_POINT_TYPE = 1
_KAX_SIZE_TYPE = 2
_UTF8 = 0x08000100

_AX_ROLE_MAP: dict[str, str] = {
    "AXButton": "button",
    "AXTextField": "edit",
    "AXTextArea": "edit",
    "AXSearchField": "edit",
    "AXSecureTextField": "edit",
    "AXStaticText": "text",
    "AXCheckBox": "check_box",
    "AXRadioButton": "radio_button",
    "AXPopUpButton": "combo_box",
    "AXComboBox": "combo_box",
    "AXMenuItem": "menu_item",
    "AXMenuBar": "menu_bar",
    "AXMenu": "menu",
    "AXWindow": "window",
    "AXSheet": "dialog",
    "AXGroup": "group",
    "AXScrollArea": "scroll_area",
    "AXSplitGroup": "split_group",
    "AXToolbar": "tool_bar",
    "AXTabGroup": "tab",
    "AXOutline": "tree",
    "AXRow": "list_item",
    "AXImage": "image",
    "AXSlider": "slider",
    "AXProgressIndicator": "progress_bar",
    "AXTable": "table",
    "AXLayoutArea": "layout_area",
    "AXList": "list",
    "AXDisclosureTriangle": "button",
    "AXIncrementor": "spinner",
}


class AxError(A11yObserverError):
    """Typed macOS Accessibility observation failure."""


class MacosAxBackend(Protocol):
    """Minimal AX handle API (real ctypes FFI or test fake)."""

    def trusted(self) -> bool: ...
    def create_system_wide(self) -> Any: ...
    def focused_application(self, system: Any) -> Any: ...
    def focused_window(self, app: Any) -> Any: ...
    def pid_of(self, app: Any) -> int: ...
    def release(self, node: Any) -> None: ...
    def describe(self, node: Any) -> dict[str, Any]: ...
    def children(self, node: Any) -> list[Any]: ...
    def screen_size(self) -> dict[str, int]: ...


def normalize_ax_role(raw: Any) -> str:
    """Map an AX role string (e.g. ``AXButton``) to the shared vocabulary."""

    text = clip_text(raw, 64).strip()
    if text in _AX_ROLE_MAP:
        return _AX_ROLE_MAP[text]
    name = text[2:] if text.startswith("AX") and len(text) > 2 else text
    cleaned = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", cleaned).strip("_")
    return cleaned or "custom"


_PERMISSION_GUIDANCE = (
    "请在 系统设置 → 隐私与安全性 → 辅助功能 中勾选运行 OpenHandrail 的终端/应用，"
    "然后重启该终端后再试。"
)


def permission_report(
    *, trusted: bool | None, screen_capture: bool | None, supported: bool
) -> dict[str, Any]:
    """Format TCC permission status without ever triggering a prompt."""

    if not supported:
        return {
            "supported": False,
            "accessibility_trusted": None,
            "screen_capture": None,
            "guidance": "仅 macOS 可用。",
        }
    guidance: list[str] = []
    if trusted is False:
        guidance.append(f"未授权辅助功能：{_PERMISSION_GUIDANCE}")
    if screen_capture is False:
        guidance.append(
            "未授权屏幕录制：如需未来截图/视觉功能，请在 系统设置 → 隐私与安全性 → 屏幕录制 中授权。"
        )
    return {
        "supported": True,
        "accessibility_trusted": trusted,
        "screen_capture": screen_capture,
        "guidance": "；".join(guidance) if guidance else "辅助功能权限已就绪。",
    }


def _probe_accessibility_trusted() -> bool:
    if not IS_MACOS:
        return False
    try:
        ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.argtypes = []
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(ax.AXIsProcessTrusted())
    except Exception:
        return False


def _probe_screen_capture() -> bool | None:
    if not IS_MACOS:
        return None
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        fn = getattr(cg, "CGPreflightScreenCaptureAccess", None)
        if fn is None:
            return None
        fn.argtypes = []
        fn.restype = ctypes.c_bool
        return bool(fn())
    except Exception:
        return None


def macos_permissions() -> dict[str, Any]:
    """Best-effort TCC permission report for doctor / system status."""

    if not IS_MACOS:
        return permission_report(trusted=None, screen_capture=None, supported=False)
    return permission_report(
        trusted=_probe_accessibility_trusted(),
        screen_capture=_probe_screen_capture(),
        supported=True,
    )


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _MacosAxCtypesBackend:
    """Thin AXUIElement / CoreFoundation binding used only on real macOS."""

    _ATTRS = (
        "AXRole",
        "AXSubrole",
        "AXTitle",
        "AXDescription",
        "AXIdentifier",
        "AXPosition",
        "AXSize",
        "AXEnabled",
        "AXChildren",
        "AXFocusedApplication",
        "AXFocusedWindow",
        "AXMainWindow",
    )

    def __init__(self) -> None:
        try:
            self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            self.ax = ctypes.CDLL(
                "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
            )
        except OSError as exc:
            raise AxError("MACOS_AX_UNAVAILABLE", f"无法加载 macOS AX 框架：{exc}") from exc
        cf, ax = self.cf, self.ax
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        cf.CFRetain.argtypes = [ctypes.c_void_p]
        cf.CFRetain.restype = ctypes.c_void_p
        cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFStringGetTypeID.argtypes = []
        cf.CFStringGetTypeID.restype = ctypes.c_ulong
        cf.CFArrayGetTypeID.argtypes = []
        cf.CFArrayGetTypeID.restype = ctypes.c_ulong
        cf.CFBooleanGetTypeID.argtypes = []
        cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        cf.CFBooleanGetValue.restype = ctypes.c_bool
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
        cf.CFStringGetLength.restype = ctypes.c_long
        cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        ax.AXUIElementCreateSystemWide.argtypes = []
        ax.AXUIElementCreateSystemWide.restype = ctypes.c_void_p
        ax.AXUIElementCopyAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementGetPid.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        ax.AXUIElementGetPid.restype = ctypes.c_int32
        ax.AXIsProcessTrusted.argtypes = []
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        ax.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p]
        ax.AXValueGetValue.restype = ctypes.c_bool
        self._attr_cf: dict[str, Any] = {}
        for name in self._ATTRS:
            ref = cf.CFStringCreateWithCString(None, name.encode("utf-8"), _UTF8)
            if ref:
                self._attr_cf[name] = ref

    def trusted(self) -> bool:
        try:
            return bool(self.ax.AXIsProcessTrusted())
        except Exception:
            return False

    def create_system_wide(self) -> Any:
        system = self.ax.AXUIElementCreateSystemWide()
        if not system:
            raise AxError("MACOS_AX_FAILED", "无法创建系统级 AXUIElement。")
        return system

    def _copy_attr(self, element: Any, name: str) -> Any:
        attr = self._attr_cf.get(name)
        if not attr or not element:
            return None
        out = ctypes.c_void_p(0)
        err = int(self.ax.AXUIElementCopyAttributeValue(element, attr, ctypes.byref(out)))
        if err == _AX_ERROR_API_DISABLED:
            raise AxError(
                "MACOS_AX_PERMISSION_DENIED",
                f"macOS 辅助功能权限未授权：{_PERMISSION_GUIDANCE}",
            )
        if err != 0 or not out.value:
            return None
        return out.value

    def focused_application(self, system: Any) -> Any:
        return self._copy_attr(system, "AXFocusedApplication")

    def focused_window(self, app: Any) -> Any:
        window = self._copy_attr(app, "AXFocusedWindow")
        if window:
            return window
        window = self._copy_attr(app, "AXMainWindow")
        return window or None

    def pid_of(self, app: Any) -> int:
        pid = ctypes.c_int(0)
        if int(self.ax.AXUIElementGetPid(app, ctypes.byref(pid))) == 0:
            return int(pid.value)
        return 0

    def release(self, node: Any) -> None:
        if node:
            self.cf.CFRelease(node)

    def _string(self, element: Any, name: str) -> str:
        ref = self._copy_attr(element, name)
        if not ref:
            return ""
        try:
            if int(self.cf.CFGetTypeID(ref)) != int(self.cf.CFStringGetTypeID()):
                return ""
            length = int(self.cf.CFStringGetLength(ref))
            if length <= 0:
                return ""
            size = int(self.cf.CFStringGetMaximumSizeForEncoding(min(length, 160), _UTF8)) + 1
            buffer = ctypes.create_string_buffer(max(size, 8))
            if not self.cf.CFStringGetCString(ref, buffer, len(buffer), _UTF8):
                return ""
            return buffer.value.decode("utf-8", errors="replace")[:160]
        finally:
            self.cf.CFRelease(ref)

    def _bool(self, element: Any, name: str, default: bool) -> bool:
        ref = self._copy_attr(element, name)
        if not ref:
            return default
        try:
            if int(self.cf.CFGetTypeID(ref)) != int(self.cf.CFBooleanGetTypeID()):
                return default
            return bool(self.cf.CFBooleanGetValue(ref))
        finally:
            self.cf.CFRelease(ref)

    def _rect(self, element: Any) -> dict[str, int] | None:
        pos_ref = self._copy_attr(element, "AXPosition")
        size_ref = self._copy_attr(element, "AXSize")
        try:
            if not pos_ref or not size_ref:
                return None
            point = _CGPoint()
            size = _CGSize()
            if not self.ax.AXValueGetValue(pos_ref, _KAX_POINT_TYPE, ctypes.byref(point)):
                return None
            if not self.ax.AXValueGetValue(size_ref, _KAX_SIZE_TYPE, ctypes.byref(size)):
                return None
            return clean_bounds(point.x, point.y, size.width, size.height)
        finally:
            if pos_ref:
                self.cf.CFRelease(pos_ref)
            if size_ref:
                self.cf.CFRelease(size_ref)

    def children(self, node: Any) -> list[Any]:
        ref = self._copy_attr(node, "AXChildren")
        if not ref:
            return []
        try:
            if int(self.cf.CFGetTypeID(ref)) != int(self.cf.CFArrayGetTypeID()):
                return []
            count = min(max(int(self.cf.CFArrayGetCount(ref)), 0), 200)
            result: list[Any] = []
            for index in range(count):
                child = self.cf.CFArrayGetValueAtIndex(ref, index)
                if child:
                    retained = self.cf.CFRetain(child)
                    result.append(retained or child)
            return result
        finally:
            self.cf.CFRelease(ref)

    def screen_size(self) -> dict[str, int]:
        try:
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cg.CGMainDisplayID.argtypes = []
            cg.CGMainDisplayID.restype = ctypes.c_uint32
            cg.CGDisplayPixelsWide.argtypes = [ctypes.c_uint32]
            cg.CGDisplayPixelsWide.restype = ctypes.c_size_t
            cg.CGDisplayPixelsHigh.argtypes = [ctypes.c_uint32]
            cg.CGDisplayPixelsHigh.restype = ctypes.c_size_t
            display = int(cg.CGMainDisplayID())
            return {"width": int(cg.CGDisplayPixelsWide(display)), "height": int(cg.CGDisplayPixelsHigh(display))}
        except Exception:
            return {"width": 0, "height": 0}

    def describe(self, node: Any) -> dict[str, Any]:
        role_raw = self._string(node, "AXRole")
        subrole = self._string(node, "AXSubrole")
        name = self._string(node, "AXTitle") or self._string(node, "AXDescription")
        is_password = subrole == "AXSecureTextField" or role_raw == "AXSecureTextField"
        return {
            "role": normalize_ax_role(role_raw),
            "name": name,
            "automation_id": self._string(node, "AXIdentifier"),
            "bounds": self._rect(node),
            "is_password": is_password,
            "enabled": self._bool(node, "AXEnabled", True),
            "offscreen": False,
        }


def _empty_result(screen: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": "",
        "process": "",
        "pid": 0,
        "role": "",
        "app": "foreground",
        "elements": (),
        "truncated": False,
        "screen": screen,
        "permissions": {"accessibility_trusted": True},
    }


def observe_foreground(
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
    timeout: float = DEFAULT_OBSERVE_TIMEOUT,
    backend: MacosAxBackend | None = None,
    screen: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Observe the focused application window through an AX backend."""

    resolved_screen: dict[str, Any] | None = screen if isinstance(screen, dict) else None

    def run() -> dict[str, Any]:
        instance: MacosAxBackend
        if backend is None:
            if not IS_MACOS:
                raise AxError("MACOS_AX_UNAVAILABLE", "macOS AX 观察仅在 macOS 上可用。")
            instance = _MacosAxCtypesBackend()
        else:
            instance = backend
        if not instance.trusted():
            raise AxError(
                "MACOS_AX_PERMISSION_DENIED",
                f"macOS 辅助功能权限未授权：{_PERMISSION_GUIDANCE}",
            )
        screen_info = resolved_screen if resolved_screen is not None else instance.screen_size()
        system = instance.create_system_wide()
        try:
            app = instance.focused_application(system)
        finally:
            instance.release(system)
        if not app:
            return _empty_result(screen_info)
        try:
            pid = instance.pid_of(app)
            app_info = instance.describe(app)
            app_name = clip_text(app_info.get("name"), 120) or "macos-app"
            window = instance.focused_window(app)
            if not window:
                result = _empty_result(screen_info)
                result.update({"title": app_name, "process": app_name, "pid": pid, "app": app_name})
                return result
            try:
                win_info = instance.describe(window)
                title = clip_text(win_info.get("name"), 160) or app_name
                elements, truncated = walk_a11y_tree(
                    window,
                    describe=instance.describe,
                    children=instance.children,
                    release=instance.release,
                    max_depth=max_depth,
                    max_elements=max_elements,
                    id_prefix="ax",
                )
            finally:
                instance.release(window)
            return {
                "title": title,
                "process": app_name,
                "pid": pid,
                "role": "window",
                "app": app_name,
                "elements": elements,
                "truncated": truncated,
                "screen": screen_info,
                "permissions": {"accessibility_trusted": True},
            }
        finally:
            instance.release(app)

    try:
        return run_with_timeout(run, timeout, name="handrail-ax")
    except TimeoutError as exc:
        raise AxError("MACOS_AX_TIMEOUT", f"AX 观察未在 {timeout:g} 秒内完成。") from exc
    except AxError:
        raise
    except Exception as exc:
        raise AxError("MACOS_AX_FAILED", f"AX 观察失败：{exc}") from exc
