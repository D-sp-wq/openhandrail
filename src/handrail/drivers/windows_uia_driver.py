"""Read-only Windows UI Automation observer driver (preview).

This adapter exposes the foreground window's UI Automation control tree as an
``Observation`` and *never* executes actions: ``capabilities().actions`` is
empty and ``execute`` raises ``DRIVER_READ_ONLY``. It does not capture the
screen and does not call any UIA control pattern (no Invoke / SetValue /
SetFocus). It must be selected explicitly (``handrail serve --driver windows-uia``).
"""

from __future__ import annotations

import threading
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from .base import DesktopDriver
from .windows_uia import DEFAULT_OBSERVE_TIMEOUT, IS_WINDOWS, UiaError, observe_foreground, screen_summary

DRIVER_ID = "windows-uia"
DEFAULT_MAX_DEPTH = 10
DEFAULT_MAX_ELEMENTS = 80


def uia_supported() -> bool:
    """True when the standard-library UIA bridge can run on this platform."""

    return IS_WINDOWS


class WindowsUiaObserverDriver(DesktopDriver):
    def __init__(
        self,
        *,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_elements: int = DEFAULT_MAX_ELEMENTS,
        timeout: float = DEFAULT_OBSERVE_TIMEOUT,
    ) -> None:
        self.max_depth = max(1, min(int(max_depth), 12))
        self.max_elements = max(1, min(int(max_elements), 200))
        self.timeout = float(timeout)

    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="Windows UI Automation 只读观察 (Preview)",
            platform="windows",
            description=(
                "只读枚举前台窗口的 UI Automation 控件树（角色、名称、AutomationId、RuntimeId、"
                "边界矩形、密码标记、Enabled、Offscreen），单次观察有超时上限；"
                "不截图、不注入键鼠、不调用任何控制模式，execute 直接拒绝。"
            ),
            real_input=False,
            perception=("uia_control_tree", "foreground_window_metadata", "display_metrics"),
            actions=(),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        if not IS_WINDOWS:
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-windows",
                app="unsupported",
                summary="Windows UI Automation 观察仅在 Windows 上可用。",
                state={"supported": False, "read_only": True},
            )
        try:
            info = observe_foreground(max_depth=self.max_depth, max_elements=self.max_elements, timeout=self.timeout)
        except UiaError as exc:
            raise AppError(
                exc.code,
                exc.message,
                status=503 if exc.code in {"UIA_UNAVAILABLE", "UIA_TIMEOUT"} else 400,
            ) from exc

        elements = tuple(info["elements"])
        title = str(info.get("title") or "")
        process = str(info.get("process") or "")
        truncated = bool(info.get("truncated"))
        app = process or "foreground-window"
        state: dict[str, Any] = {
            "supported": True,
            "read_only": True,
            "window": {
                "hwnd": int(info.get("hwnd") or 0),
                "title": title,
                "process": process,
                "pid": int(info.get("pid") or 0),
            },
            "screen": info.get("screen") or {},
            "element_count": len(elements),
            "truncated": truncated,
        }
        display_title = title or "<无标题>"
        display_process = process or "未知进程"
        if elements:
            suffix = "；已按数量/深度上限截断。" if truncated else "。"
            summary = (
                f"Windows 前台窗口「{display_title}」（{display_process}）："
                f"UI Automation 只读读取到 {len(elements)} 个控件{suffix}"
            )
        else:
            summary = (
                f"Windows 前台窗口「{display_title}」（{display_process}）："
                "未读取到可暴露的 UI Automation 控件。"
            )
        untrusted = "\n".join(part for part in (title, screen_summary(list(elements), max_chars=1200)) if part)
        return Observation(
            driver_id=DRIVER_ID,
            platform="windows",
            app=app,
            summary=summary,
            elements=elements,
            state=state,
            untrusted_content=untrusted[:2000],
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "Windows UI Automation 只读观察驱动不支持执行动作；真实输入驱动尚在路线图中。",
            status=400,
        )
