"""Read-only Linux session/display probe (ADR 0023).

No input, no screenshot, no Accessibility tree: this adapter only reports
what the local session exposes — session type (X11 / Wayland / unknown),
desktop name, whether a display server and an AT-SPI accessibility bus look
configured, and X11 screen metrics when ``libX11`` can be queried.

Everything here is best-effort and fail-closed: on non-Linux platforms the
probe reports ``supported: false`` and never loads a shared library.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
import threading
from collections.abc import Mapping
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from .base import DesktopDriver

IS_LINUX = sys.platform.startswith("linux")
DRIVER_ID = "linux-probe"


def probe_supported() -> bool:
    """True when this process runs on Linux."""

    return IS_LINUX


def _x11_library_name() -> str:
    try:
        return str(ctypes.util.find_library("X11") or "")
    except Exception:
        return ""


def _atspi_library_name() -> str:
    if not IS_LINUX:
        return ""
    for candidate in ("atspi-2", "atspi"):
        try:
            found = ctypes.util.find_library(candidate)
        except Exception:
            found = None
        if found:
            return str(found)
    for soname in ("libatspi.so.0", "libatspi.so"):
        try:
            ctypes.CDLL(soname)
            return soname
        except OSError:
            continue
    return ""


def x11_screen_metrics() -> dict[str, Any]:
    """Best-effort X11 screen metrics via libX11; empty when unavailable.

    Wayland sessions without XWayland have no usable X display; the result is
    reported as unavailable instead of guessing.
    """

    if not IS_LINUX or not os.environ.get("DISPLAY"):
        return {"width": 0, "height": 0, "source": "unavailable"}
    try:
        name = _x11_library_name()
        lib = ctypes.CDLL(name or "libX11.so.6")
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
        lib.XDefaultScreen.restype = ctypes.c_int
        lib.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XDisplayWidth.restype = ctypes.c_int
        lib.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XDisplayHeight.restype = ctypes.c_int
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        lib.XCloseDisplay.restype = ctypes.c_int
        display = lib.XOpenDisplay(None)
        if not display:
            return {"width": 0, "height": 0, "source": "unavailable"}
        try:
            screen = int(lib.XDefaultScreen(display))
            width = int(lib.XDisplayWidth(display, screen))
            height = int(lib.XDisplayHeight(display, screen))
        finally:
            lib.XCloseDisplay(display)
        if width <= 0 or height <= 0:
            return {"width": 0, "height": 0, "source": "unavailable"}
        return {"width": width, "height": height, "source": "x11"}
    except Exception:
        return {"width": 0, "height": 0, "source": "unavailable"}


def session_snapshot(
    env: Mapping[str, str] | None = None, *, screen: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Describe the Linux display/accessibility environment (pure + injectable).

    ``env`` defaults to ``os.environ``; ``screen`` defaults to a live X11
    query so callers can avoid touching libX11 in tests.
    """

    if not IS_LINUX:
        return {
            "supported": False,
            "session_type": "unsupported",
            "desktop": "",
            "display": False,
            "wayland_display": False,
            "atspi_bus": False,
            "atspi_library": "",
            "x11_library": "",
            "screen": {"width": 0, "height": 0, "source": "unavailable"},
            "note": "Linux 探针仅在 Linux 上可用。",
        }
    source = os.environ if env is None else env
    has_display = bool(source.get("DISPLAY"))
    has_wayland = bool(source.get("WAYLAND_DISPLAY"))
    declared = (source.get("XDG_SESSION_TYPE") or "").strip().lower()
    if declared in {"x11", "wayland"}:
        session_type = declared
    elif has_wayland:
        session_type = "wayland"
    elif has_display:
        session_type = "x11"
    else:
        session_type = "unknown"
    atspi_bus = bool(source.get("AT_SPI_BUS_ADDRESS") or source.get("DBUS_SESSION_BUS_ADDRESS"))
    metrics = screen if isinstance(screen, dict) else x11_screen_metrics()
    return {
        "supported": True,
        "session_type": session_type,
        "desktop": (source.get("XDG_CURRENT_DESKTOP") or "")[:120],
        "display": has_display,
        "wayland_display": has_wayland,
        "atspi_bus": atspi_bus,
        "atspi_library": _atspi_library_name(),
        "x11_library": _x11_library_name(),
        "screen": metrics,
        "note": (
            "仅读取会话环境；Wayland 下无 XWayland 时屏幕尺寸不可得，"
            "AT-SPI 观察请使用 --driver linux-atspi。"
        ),
    }


class LinuxProbeDriver(DesktopDriver):
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="Linux 只读探针 (Preview)",
            platform="linux",
            description=(
                "只读取会话类型（X11/Wayland）、桌面名、显示服务与 AT-SPI 总线配置；"
                "不截图、不注入键鼠、不读取界面控件树、不修改系统。"
            ),
            real_input=False,
            perception=("display_metrics", "session_metadata"),
            actions=(),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        if not probe_supported():
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-linux",
                app="unsupported",
                summary="Linux 探针仅在 Linux 上可用。",
                state={"supported": False},
            )
        info = session_snapshot()
        screen = info["screen"]
        if screen.get("source") == "x11":
            screen_text = f"屏幕 {screen['width']}×{screen['height']}（X11）"
        else:
            screen_text = "屏幕尺寸不可得（无可用 X11 显示）"
        desktop = info["desktop"] or "未知桌面"
        return Observation(
            driver_id=DRIVER_ID,
            platform="linux",
            app="foreground",
            summary=f"Linux 会话 {info['session_type']}，桌面 {desktop}，{screen_text}。",
            state={"supported": True, **info},
            untrusted_content=str(info["desktop"]),
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "Linux 只读探针不支持执行动作；输入驱动尚未实现（见 ADR 0023）。",
            status=400,
        )
