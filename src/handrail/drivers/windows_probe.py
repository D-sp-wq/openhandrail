"""Read-only Windows capability probe.

This adapter intentionally has no input methods. It proves the platform
boundary on Windows without capturing the screen or controlling the desktop.
Full UI Automation and input drivers remain tracked roadmap work.
"""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from .base import DesktopDriver


def probe_supported() -> bool:
    return os.name == "nt"


class WindowsProbeDriver(DesktopDriver):
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id="windows-probe",
            display_name="Windows 只读探针 (Preview)",
            platform="windows",
            description="只读取屏幕尺寸与前台窗口元数据；不截图、不注入键鼠、不修改系统。",
            real_input=False,
            perception=("display_metrics", "foreground_window_metadata"),
            actions=(),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        if not probe_supported():
            return Observation(
                driver_id="windows-probe",
                platform="non-windows",
                app="unsupported",
                summary="Windows 探针仅在 Windows 上可用。",
                state={"supported": False},
            )
        info = foreground_window_snapshot()
        return Observation(
            driver_id="windows-probe",
            platform="windows",
            app="foreground",
            summary=(
                f"屏幕 {info['screen']['width']}×{info['screen']['height']}，"
                f"前台窗口：{info['foreground']['title'] or '<无标题>'}。"
            ),
            state={"supported": True, **info},
            untrusted_content=info["foreground"]["title"],
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "Windows 只读探针不支持执行动作；真实输入驱动尚在路线图中。",
            status=400,
        )


def foreground_window_snapshot() -> dict[str, Any]:
    """Return non-sensitive window metadata without capturing pixels."""

    if not probe_supported():
        raise AppError("UNSUPPORTED_PLATFORM", "Windows 探针仅在 Windows 上可用。", status=400)

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    hwnd = user32.GetForegroundWindow()
    title = ""
    rect_data: dict[str, int] = {"left": 0, "top": 0, "right": 0, "bottom": 0}
    pid = 0
    if hwnd:
        length = max(0, min(160, user32.GetWindowTextLengthW(hwnd)))
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value[:160]
        rect = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            rect_data = {
                "left": int(rect.left),
                "top": int(rect.top),
                "right": int(rect.right),
                "bottom": int(rect.bottom),
            }
        process_id = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        pid = int(process_id.value)

    return {
        "screen": {
            "width": int(user32.GetSystemMetrics(0)),
            "height": int(user32.GetSystemMetrics(1)),
        },
        "foreground": {
            "has_window": bool(hwnd),
            "title": title,
            "pid": pid,
            "rect": rect_data,
        },
    }
