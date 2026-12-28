"""Read-only macOS capability probe (ADR 0023).

Standard library only: ``ctypes`` calls CoreGraphics ``CGWindowListCopyWindowInfo``
and display metrics to report the frontmost normal window metadata (owner,
title, pid, bounds) and main-display size. No screenshot, no Accessibility
tree, no input injection. Titles may be empty when Screen Recording permission
is not granted; that is reported honestly instead of guessing.

Not yet verified on real macOS hardware (see docs/roadmap.md support matrix).
"""

from __future__ import annotations

import ctypes
import sys
import threading
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from .base import DesktopDriver

IS_MACOS = sys.platform == "darwin"
DRIVER_ID = "macos-probe"

_CG_WINDOW_LIST_OPTION = 1 | 16  # OnScreenOnly | ExcludeDesktopElements
_KCF_NUMBER_SINT64 = 4
_KCF_STRING_ENCODING_UTF8 = 0x08000100
_MAX_TITLE = 160


def probe_supported() -> bool:
    """True when this process runs on macOS."""

    return IS_MACOS


def select_frontmost_window(windows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the frontmost normal window from CGWindowList order (pure).

    ``CGWindowListCopyWindowInfo`` returns windows front-to-back; the first
    entry with ``layer == 0`` and usable bounds is the foreground window.
    """

    for window in windows:
        if not isinstance(window, dict):
            continue
        if int(window.get("layer") or 0) != 0:
            continue
        bounds = window.get("bounds")
        if not isinstance(bounds, dict):
            continue
        if int(bounds.get("right", 0)) <= int(bounds.get("left", 0)):
            continue
        if int(bounds.get("bottom", 0)) <= int(bounds.get("top", 0)):
            continue
        return window
    return None


def _load_frameworks():
    core_foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    core_graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    return core_foundation, core_graphics


def _cf_string_to_py(cf: Any, ref: Any, limit: int = _MAX_TITLE) -> str:
    if not ref:
        return ""
    cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
    cf.CFStringGetLength.restype = ctypes.c_long
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    length = int(cf.CFStringGetLength(ref))
    if length <= 0:
        return ""
    size = int(cf.CFStringGetMaximumSizeForEncoding(min(length, limit), _KCF_STRING_ENCODING_UTF8)) + 1
    buffer = ctypes.create_string_buffer(max(size, 8))
    if not cf.CFStringGetCString(ref, buffer, len(buffer), _KCF_STRING_ENCODING_UTF8):
        return ""
    return buffer.value.decode("utf-8", errors="replace")[:limit]


def _cf_number_to_py(cf: Any, ref: Any) -> int | None:
    if not ref:
        return None
    cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
    cf.CFGetTypeID.restype = ctypes.c_ulong
    cf.CFNumberGetTypeID.argtypes = []
    cf.CFNumberGetTypeID.restype = ctypes.c_ulong
    if cf.CFGetTypeID(ref) != cf.CFNumberGetTypeID():
        return None
    cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    out = ctypes.c_int64(0)
    if not cf.CFNumberGetValue(ref, _KCF_NUMBER_SINT64, ctypes.byref(out)):
        return None
    return int(out.value)


def _create_key(cf: Any, name: str):
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    return cf.CFStringCreateWithCString(None, name.encode("utf-8"), _KCF_STRING_ENCODING_UTF8)


def foreground_window_snapshot() -> dict[str, Any]:
    """Return non-sensitive foreground window metadata without capturing pixels."""

    if not IS_MACOS:
        raise AppError("UNSUPPORTED_PLATFORM", "macOS 探针仅在 macOS 上可用。", status=400)
    try:
        cf, cg = _load_frameworks()
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
        cg.CGMainDisplayID.argtypes = []
        cg.CGMainDisplayID.restype = ctypes.c_uint32
        cg.CGDisplayPixelsWide.argtypes = [ctypes.c_uint32]
        cg.CGDisplayPixelsWide.restype = ctypes.c_size_t
        cg.CGDisplayPixelsHigh.argtypes = [ctypes.c_uint32]
        cg.CGDisplayPixelsHigh.restype = ctypes.c_size_t

        keys = {
            name: _create_key(cf, name)
            for name in (
                "kCGWindowLayer",
                "kCGWindowOwnerName",
                "kCGWindowName",
                "kCGWindowOwnerPID",
                "kCGWindowBounds",
                "X",
                "Y",
                "Width",
                "Height",
            )
        }
        raw_windows: list[dict[str, Any]] = []
        array = None
        try:
            array = cg.CGWindowListCopyWindowInfo(_CG_WINDOW_LIST_OPTION, 0)
            if array:
                count = min(int(cf.CFArrayGetCount(array)), 200)
                for index in range(count):
                    entry = cf.CFArrayGetValueAtIndex(array, index)
                    if not entry:
                        continue
                    layer = _cf_number_to_py(cf, cf.CFDictionaryGetValue(entry, keys["kCGWindowLayer"]))
                    if layer != 0:
                        continue
                    owner = _cf_string_to_py(cf, cf.CFDictionaryGetValue(entry, keys["kCGWindowOwnerName"]))
                    title = _cf_string_to_py(cf, cf.CFDictionaryGetValue(entry, keys["kCGWindowName"]))
                    pid = _cf_number_to_py(cf, cf.CFDictionaryGetValue(entry, keys["kCGWindowOwnerPID"])) or 0
                    bounds_ref = cf.CFDictionaryGetValue(entry, keys["kCGWindowBounds"])
                    bounds: dict[str, int] | None = None
                    if bounds_ref:
                        x = _cf_number_to_py(cf, cf.CFDictionaryGetValue(bounds_ref, keys["X"])) or 0
                        y = _cf_number_to_py(cf, cf.CFDictionaryGetValue(bounds_ref, keys["Y"])) or 0
                        width = _cf_number_to_py(cf, cf.CFDictionaryGetValue(bounds_ref, keys["Width"])) or 0
                        height = _cf_number_to_py(cf, cf.CFDictionaryGetValue(bounds_ref, keys["Height"])) or 0
                        bounds = {"left": x, "top": y, "right": x + width, "bottom": y + height}
                    raw_windows.append(
                        {
                            "layer": int(layer or 0),
                            "owner": owner[:120],
                            "title": title,
                            "pid": int(pid),
                            "bounds": bounds,
                        }
                    )
        finally:
            for key in keys.values():
                if key:
                    cf.CFRelease(key)
            if array:
                cf.CFRelease(array)
        chosen = select_frontmost_window(raw_windows)
        display = int(cg.CGMainDisplayID())
        return {
            "screen": {
                "width": int(cg.CGDisplayPixelsWide(display)),
                "height": int(cg.CGDisplayPixelsHigh(display)),
            },
            "foreground": {
                "has_window": chosen is not None,
                "title": str((chosen or {}).get("title") or ""),
                "owner": str((chosen or {}).get("owner") or ""),
                "pid": int((chosen or {}).get("pid") or 0),
                "rect": (chosen or {}).get("bounds") or {"left": 0, "top": 0, "right": 0, "bottom": 0},
            },
        }
    except AppError:
        raise
    except Exception as exc:
        raise AppError("MACOS_PROBE_FAILED", f"macOS 只读探针读取失败：{exc}", status=503) from exc


class MacosProbeDriver(DesktopDriver):
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="macOS 只读探针 (Preview)",
            platform="macos",
            description=(
                "只读取主屏尺寸与最前普通窗口的元数据（属主/标题/pid/边界）；"
                "不截图、不读取 Accessibility 树、不注入键鼠、不修改系统。"
            ),
            real_input=False,
            perception=("display_metrics", "foreground_window_metadata"),
            actions=(),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        if not probe_supported():
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-macos",
                app="unsupported",
                summary="macOS 探针仅在 macOS 上可用。",
                state={"supported": False},
            )
        info = foreground_window_snapshot()
        foreground = info["foreground"]
        title = str(foreground.get("title") or "")
        owner = str(foreground.get("owner") or "")
        return Observation(
            driver_id=DRIVER_ID,
            platform="macos",
            app="foreground",
            summary=(
                f"屏幕 {info['screen']['width']}×{info['screen']['height']}，"
                f"前台窗口：{title or '<无标题>'}（{owner or '未知应用'}）。"
            ),
            state={"supported": True, **info},
            untrusted_content=title[:160],
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "macOS 只读探针不支持执行动作；输入驱动尚未实现（见 ADR 0023）。",
            status=400,
        )
