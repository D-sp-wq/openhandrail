"""Read-only macOS Accessibility observer driver (preview, ADR 0023).

Exposes the focused application window's AXUIElement tree as an ``Observation``
and *never* executes actions: ``capabilities().actions`` is empty and
``execute`` raises ``DRIVER_READ_ONLY``. It must be selected explicitly
(``handrail serve --driver macos-ax``).
"""

from __future__ import annotations

import threading
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from .a11y_tree import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_ELEMENTS,
    DEFAULT_OBSERVE_TIMEOUT,
    screen_summary,
)
from .base import DesktopDriver
from .macos_ax import (
    DRIVER_ID,
    IS_MACOS,
    AxError,
    observe_foreground,
)


def ax_supported() -> bool:
    """True when the macOS AX read-only bridge can run on this platform."""

    return IS_MACOS


class MacosAxObserverDriver(DesktopDriver):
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
            display_name="macOS Accessibility 只读观察 (Preview)",
            platform="macos",
            description=(
                "只读枚举前台应用焦点的 macOS Accessibility (AXUIElement) 控件树（角色、名称、标识、边界、密码标记、Enabled），"
                "单次观察有深度/数量上限与超时；不截图、不注入键鼠、不调用任何 AX 动作接口，execute 直接拒绝。"
                "需要辅助功能（TCC）授权。"
            ),
            real_input=False,
            perception=("ax_control_tree", "foreground_window_metadata", "display_metrics"),
            actions=(),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        if not IS_MACOS:
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-macos",
                app="unsupported",
                summary="macOS Accessibility 观察仅在 macOS 上可用。",
                state={"supported": False, "read_only": True},
            )
        try:
            info = observe_foreground(
                max_depth=self.max_depth, max_elements=self.max_elements, timeout=self.timeout
            )
        except AxError as exc:
            status = 403 if exc.code == "MACOS_AX_PERMISSION_DENIED" else (
                503 if exc.code in {"MACOS_AX_UNAVAILABLE", "MACOS_AX_TIMEOUT"} else 400
            )
            raise AppError(exc.code, exc.message, status=status) from exc

        elements = tuple(info["elements"])
        title = str(info.get("title") or "")
        process = str(info.get("process") or "")
        truncated = bool(info.get("truncated"))
        app = process or "foreground-window"
        state: dict[str, Any] = {
            "supported": True,
            "read_only": True,
            "permissions": info.get("permissions") or {"accessibility_trusted": True},
            "window": {
                "title": title,
                "process": process,
                "pid": int(info.get("pid") or 0),
                "role": str(info.get("role") or "window"),
            },
            "screen": info.get("screen") or {"width": 0, "height": 0},
            "element_count": len(elements),
            "truncated": truncated,
        }
        display_title = title or "<无标题>"
        display_process = process or "未知进程"
        if elements:
            suffix = "；已按数量/深度上限截断。" if truncated else "。"
            summary = (
                f"macOS 前台窗口「{display_title}」（{display_process}）："
                f"AXUIElement 只读读取到 {len(elements)} 个控件{suffix}"
            )
        else:
            summary = (
                f"macOS 前台窗口「{display_title}」（{display_process}）："
                "未读取到可暴露的 AXUIElement 控件。"
            )
        untrusted = "\n".join(part for part in (title, screen_summary(list(elements))) if part)
        return Observation(
            driver_id=DRIVER_ID,
            platform="macos",
            app=app,
            summary=summary,
            elements=elements,
            state=state,
            untrusted_content=untrusted[:2000],
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "macOS Accessibility 只读观察驱动不支持执行动作；CGEvent 输入预览尚未实现（需单独 ADR 与真机实测）。",
            status=400,
        )
