"""Read-only macOS Accessibility (AX) observer driver (preview, ADR 0026).

This adapter exposes the frontmost application's Accessibility control tree as
an ``Observation`` and *never* executes actions: ``capabilities().actions`` is
empty and ``execute`` raises ``DRIVER_READ_ONLY``. It does not capture the
screen and does not inject keyboard/mouse events.

Honesty rules (spec 5.1 / design 2.2.2(A)):
- Platform gate: only available on macOS; on any other platform ``observe``
  reports "unsupported" instead of pretending an empty desktop.
- TCC permission is checked first via the Accessibility API. If the permission
  cannot be confirmed (denied *or* the framework cannot be loaded) the driver
  raises ``AX_PERMISSION_DENIED`` rather than returning a misleading empty tree.
- Reads are bounded by depth, element count and a wall-clock timeout
  (``AX_TIMEOUT``); truncation is marked with ``truncated``.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from ..privacy_mask import MaskConfig, apply_mask_to_observation
from ._accessibility_common import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_ELEMENTS,
    run_with_timeout,
    role_to_snake,
    sanitize_element,
    shape_elements,
    walk_tree,
)
from .base import DesktopDriver

DRIVER_ID = "macos-ax"
IS_DARWIN = sys.platform == "darwin"
DEFAULT_OBSERVE_TIMEOUT = 3.0
ELEMENT_ID_PREFIX = "ax"

_CF_UTF8 = 0x08000100
_AX_VALUE_CGPOINT = 1
_AX_VALUE_CGSIZE = 2


class AxError(RuntimeError):
    """Raised when the Accessibility bridge cannot be initialised or queried."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def macos_ax_supported() -> bool:
    """True only on macOS where the Accessibility framework exists."""

    return IS_DARWIN


def macos_ax_permission() -> str:
    """Return ``"granted"`` / ``"denied"`` / ``"unknown"`` (never raises)."""

    if not IS_DARWIN:
        return "unknown"
    try:
        framework = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        framework.AXIsProcessTrusted.restype = ctypes.c_bool
        framework.AXIsProcessTrusted.argtypes = []
        return "granted" if bool(framework.AXIsProcessTrusted()) else "denied"
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# ctypes bridge (only reached on macOS; degrades to AxError honestly)
# ---------------------------------------------------------------------------
class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _AxNode:
    """Owns a +1 reference to an ``AXUIElementRef`` and releases it on GC."""

    __slots__ = ("_bridge", "_ptr")

    def __init__(self, bridge: "_AxBridge", ptr: int) -> None:
        self._bridge = bridge
        self._ptr = int(ptr)

    @property
    def ptr(self) -> int:
        return self._ptr

    def __del__(self) -> None:  # pragma: no cover - GC dependent
        try:
            self._bridge.cf.CFRelease(self._ptr)
        except Exception:
            pass


class _AxBridge:
    def __init__(self) -> None:
        try:
            self.app = ctypes.CDLL(
                "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
            )
            self.cf = ctypes.CDLL(
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
            )
        except OSError as exc:
            raise AxError("AX_UNAVAILABLE", f"无法加载 Accessibility/CoreFoundation 框架：{exc}") from exc
        try:
            self._bind()
        except Exception as exc:  # pragma: no cover - macOS only
            raise AxError("AX_UNAVAILABLE", f"无法绑定 Accessibility 符号：{exc}") from exc

    def _bind(self) -> None:  # pragma: no cover - macOS only
        app, cf = self.app, self.cf
        app.AXUIElementCreateSystemWide.restype = ctypes.c_void_p
        app.AXUIElementCopyAttributeValue.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        ]
        app.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        app.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p]
        app.AXValueGetValue.restype = ctypes.c_bool
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
        cf.CFStringGetLength.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        cf.CFBooleanGetValue.restype = ctypes.c_bool
        cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        cf.CFRetain.argtypes = [ctypes.c_void_p]
        cf.CFRetain.restype = ctypes.c_void_p
        self._t_string = cf.CFStringGetTypeID()
        self._t_array = cf.CFArrayGetTypeID()
        self._t_bool = cf.CFBooleanGetTypeID()

    def _attr(self, elem: int, name: str) -> int | None:  # pragma: no cover - macOS only
        key = self.cf.CFStringCreateWithCString(None, name.encode("utf-8"), _CF_UTF8)
        out = ctypes.c_void_p()
        err = self.app.AXUIElementCopyAttributeValue(elem, key, ctypes.byref(out))
        self.cf.CFRelease(key)
        if err != 0 or not out.value:
            return None
        return int(out.value)

    def _string(self, elem: int, name: str) -> str:  # pragma: no cover - macOS only
        ref = self._attr(elem, name)
        if not ref:
            return ""
        try:
            if self.cf.CFGetTypeID(ref) != self._t_string:
                return ""
            length = int(self.cf.CFStringGetLength(ref))
            size = (length + 1) * 4
            buffer = ctypes.create_string_buffer(size)
            if self.cf.CFStringGetCString(ref, buffer, size, _CF_UTF8):
                return buffer.value.decode("utf-8", "replace")
            return ""
        finally:
            self.cf.CFRelease(ref)

    def _bool(self, elem: int, name: str, default: bool = False) -> bool:  # pragma: no cover
        ref = self._attr(elem, name)
        if not ref:
            return default
        try:
            if self.cf.CFGetTypeID(ref) != self._t_bool:
                return default
            return bool(self.cf.CFBooleanGetValue(ref))
        finally:
            self.cf.CFRelease(ref)

    def _bounds(self, elem: int) -> dict[str, int] | None:  # pragma: no cover - macOS only
        pos = self._attr(elem, "AXPosition")
        size = self._attr(elem, "AXSize")
        try:
            if not pos or not size:
                return None
            point = _CGPoint()
            bounds_size = _CGSize()
            if not self.app.AXValueGetValue(pos, _AX_VALUE_CGPOINT, ctypes.byref(point)):
                return None
            if not self.app.AXValueGetValue(size, _AX_VALUE_CGSIZE, ctypes.byref(bounds_size)):
                return None
            width, height = int(bounds_size.width), int(bounds_size.height)
            if width <= 0 or height <= 0:
                return None
            left, top = int(point.x), int(point.y)
            return {"left": left, "top": top, "right": left + width, "bottom": top + height}
        finally:
            if pos:
                self.cf.CFRelease(pos)
            if size:
                self.cf.CFRelease(size)

    def _children(self, elem: int) -> list[int]:  # pragma: no cover - macOS only
        ref = self._attr(elem, "AXChildren")
        if not ref:
            return []
        try:
            if self.cf.CFGetTypeID(ref) != self._t_array:
                return []
            count = min(int(self.cf.CFArrayGetCount(ref)), 500)
            kids: list[int] = []
            for index in range(count):
                child = self.cf.CFArrayGetValueAtIndex(ref, index)
                if child:
                    self.cf.CFRetain(child)
                    kids.append(int(child))
            return kids
        finally:
            self.cf.CFRelease(ref)

    def describe(self, node: _AxNode) -> dict[str, Any]:  # pragma: no cover - macOS only
        elem = node.ptr
        role = role_to_snake(self._string(elem, "AXRole"))
        subrole = self._string(elem, "AXSubrole")
        name = (
            self._string(elem, "AXTitle")
            or self._string(elem, "AXDescription")
            or self._string(elem, "AXHelp")
        )
        identifier = self._string(elem, "AXIdentifier")
        is_password = subrole == "AXSecureTextField" or "password" in role or "secure" in subrole.lower()
        return {
            "role": role,
            "name": name,
            "identifier": identifier,
            "is_password": is_password,
            "enabled": self._bool(elem, "AXEnabled", True),
            "offscreen": self._bool(elem, "AXHidden", False),
            "bounds": self._bounds(elem),
        }

    def children(self, node: _AxNode) -> list[_AxNode]:  # pragma: no cover - macOS only
        return [_AxNode(self, child) for child in self._children(node.ptr)]


def _collect_ax_tree(*, max_depth: int, max_elements: int) -> dict[str, Any]:  # pragma: no cover - macOS
    bridge = _AxBridge()
    system_ptr = bridge.app.AXUIElementCreateSystemWide()
    if not system_ptr:
        raise AxError("AX_UNAVAILABLE", "无法创建 AX 系统级元素。")
    system_node = _AxNode(bridge, system_ptr)
    app_name = ""
    focused = bridge._attr(system_ptr, "AXFocusedApplication")
    if focused:
        root_node = _AxNode(bridge, focused)
        app_name = bridge._string(focused, "AXTitle")
    else:
        root_node = system_node
    try:
        raws, truncated = walk_tree(
            root_node,
            describe=bridge.describe,
            children=bridge.children,
            max_depth=max_depth,
            max_elements=max_elements,
        )
    except AxError:
        raise
    except Exception as exc:
        raise AxError("AX_UNAVAILABLE", f"读取 Accessibility 控件树失败：{exc}") from exc
    return {
        "app": app_name or "frontmost-application",
        "title": app_name,
        "elements": raws,
        "truncated": truncated,
    }


class _MacAxBackend:
    """Default backend: real AX bridge via ctypes, degrading to ``AxError``."""

    def platform_supported(self) -> bool:
        return IS_DARWIN

    def permission(self) -> str:
        return macos_ax_permission()

    def observe(self, *, max_depth: int, max_elements: int) -> dict[str, Any]:
        if not IS_DARWIN:
            raise AxError("AX_UNSUPPORTED_PLATFORM", "macOS Accessibility 观察仅在 macOS 上可用。")
        return _collect_ax_tree(max_depth=max_depth, max_elements=max_elements)


class MacAccessibilityObserver(DesktopDriver):
    def __init__(
        self,
        *,
        backend: Any | None = None,
        mask_config: MaskConfig | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_elements: int = DEFAULT_MAX_ELEMENTS,
        timeout: float = DEFAULT_OBSERVE_TIMEOUT,
    ) -> None:
        self._backend = backend or _MacAxBackend()
        self.mask_config = mask_config
        self.max_depth = max(1, min(int(max_depth), 12))
        self.max_elements = max(1, min(int(max_elements), 200))
        self.timeout = float(timeout)

    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="macOS Accessibility 只读观察 (Preview)",
            platform="darwin",
            description=(
                "只读枚举前台应用 Accessibility 控件树（角色、名称、标识、边界、密码标记、"
                "Enabled、离屏），单次观察有深度/数量上限与 3 秒超时；不截图、不注入键鼠，"
                "execute 直接拒绝。需在系统设置授予辅助功能（TCC）权限。"
            ),
            real_input=False,
            perception=("ax_control_tree", "frontmost_app_metadata"),
            actions=(),
            verification="none",
            experimental=True,
            source_driver=DRIVER_ID,
        )

    def observe(self, goal: str | None = None) -> Observation:
        backend = self._backend
        if not backend.platform_supported():
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-darwin",
                app="unsupported",
                summary="macOS Accessibility 观察仅在 macOS 上可用。",
                state={"supported": False, "read_only": True},
            )
        permission = backend.permission()
        if permission != "granted":
            reason = (
                "未授予辅助功能（TCC）权限"
                if permission == "denied"
                else "无法确认辅助功能（TCC）授权状态"
            )
            raise AppError(
                "AX_PERMISSION_DENIED",
                f"{reason}。请在「系统设置 > 隐私与安全性 > 辅助功能」中授权 OpenHandrail 后重试。",
                status=503,
            )
        try:
            info = run_with_timeout(
                lambda: backend.observe(max_depth=self.max_depth, max_elements=self.max_elements),
                self.timeout,
            )
        except TimeoutError as exc:
            raise AppError(
                "AX_TIMEOUT",
                f"Accessibility 观察超时（{self.timeout:g} 秒）：目标应用可能无响应，已放弃本次观察。",
                status=503,
            ) from exc
        except AxError as exc:
            status = 503 if exc.code in {"AX_UNAVAILABLE", "AX_TIMEOUT"} else 400
            raise AppError(exc.code, exc.message, status=status) from exc

        observation = self._build_observation(info)
        if self.mask_config is not None:
            observation, _detail = apply_mask_to_observation(observation, self.mask_config)
        return observation

    def _build_observation(self, info: dict[str, Any]) -> Observation:
        raw_elements = list(info.get("elements") or [])
        sanitized = [sanitize_element(element) for element in raw_elements]
        shaped, shaped_truncated = shape_elements(
            sanitized, prefix=ELEMENT_ID_PREFIX, max_elements=self.max_elements
        )
        truncated = bool(info.get("truncated")) or shaped_truncated
        app = str(info.get("app") or info.get("title") or "unknown")
        title = str(info.get("title") or app)
        display = title or "<无标题>"
        if shaped:
            suffix = "；已按深度/数量上限截断。" if truncated else "。"
            summary = (
                f"macOS 前台应用「{display}」：Accessibility 只读读取到 {len(shaped)} 个控件{suffix}"
            )
        else:
            summary = f"macOS 前台应用「{display}」：未读取到可暴露的 Accessibility 控件。"
        untrusted = "\n".join(
            str(element.get("name"))
            for element in shaped
            if element.get("name") and not element.get("is_password")
        )[:2000]
        state: dict[str, Any] = {
            "supported": True,
            "read_only": True,
            "truncated": truncated,
            "element_count": len(shaped),
            "window": {"title": title, "app": app},
        }
        return Observation(
            driver_id=DRIVER_ID,
            platform="darwin",
            app=app,
            summary=summary,
            elements=tuple(shaped),
            state=state,
            untrusted_content=untrusted,
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "macOS Accessibility 只读观察驱动不支持执行动作；真实输入驱动另见路线图。",
            status=400,
        )


def macos_ax_status() -> dict[str, Any]:
    """Honest availability + permission status for doctor/system reporting."""

    if not IS_DARWIN:
        return {
            "supported": False,
            "available": False,
            "permission": "unknown",
            "status": "unsupported",
            "real_input": False,
            "reason": "仅在 macOS 上可用",
            "note": "macOS Accessibility 只读观察仅在 macOS 上可用。",
        }
    permission = macos_ax_permission()
    available = permission == "granted"
    reason = ""
    if not available:
        reason = "未授予辅助功能（TCC）权限" if permission == "denied" else "无法检测辅助功能授权状态"
    return {
        "supported": True,
        "available": available,
        "permission": permission,
        "status": "preview" if available else "unavailable",
        "real_input": False,
        "reason": reason,
        "note": (
            "只读枚举前台应用 Accessibility 控件树（不截图、不注入输入）；"
            "需 handrail serve --driver macos-ax 显式选择，并在「系统设置 > 隐私与安全性 > 辅助功能」"
            "授予权限。真实 TCC 授权与控件读取尚未实测。"
        ),
    }