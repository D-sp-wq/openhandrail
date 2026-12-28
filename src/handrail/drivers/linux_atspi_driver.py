"""Read-only Linux AT-SPI2 observer driver (preview, ADR 0023).

Exposes the active top-level window's accessibility tree as an ``Observation``
and *never* executes actions: ``capabilities().actions`` is empty and
``execute`` raises ``DRIVER_READ_ONLY``. It does not capture the screen, does
not call ``AtspiAction`` and does not inject input. It must be selected
explicitly (``handrail serve --driver linux-atspi``).
"""

from __future__ import annotations

import threading
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from .base import DesktopDriver
from .linux_atspi import (
    DRIVER_ID,
    IS_LINUX,
    AtspiError,
    observe_foreground,
)
from .a11y_tree import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_ELEMENTS,
    DEFAULT_OBSERVE_TIMEOUT,
    screen_summary,
)


def atspi_supported() -> bool:
    """True when the Linux AT-SPI2 read-only bridge can run on this platform."""

    return IS_LINUX


def _session_type() -> str:
    import os

    declared = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    if declared in {"x11", "wayland"}:
        return declared
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


class LinuxAtspiObserverDriver(DesktopDriver):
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
            display_name="Linux AT-SPI2 只读观察 (Preview)",
            platform="linux",
            description=(
                "只读枚举活动顶层窗口的 AT-SPI2 无障碍控件树（角色、名称、边界、密码标记、Enabled、Offscreen），"
                "单次观察有深度/数量上限与超时；不截图、不注入键鼠、不调用任何动作接口，execute 直接拒绝。"
                "需要已启用的 AT-SPI 无障碍总线；Wayland 仅尝试观察，不支持输入。"
            ),
            real_input=False,
            perception=("atspi_control_tree", "foreground_window_metadata", "display_metrics"),
            actions=(),
            verification="none",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        if not IS_LINUX:
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-linux",
                app="unsupported",
                summary="Linux AT-SPI 观察仅在 Linux 上可用。",
                state={"supported": False, "read_only": True},
            )
        try:
            info = observe_foreground(
                max_depth=self.max_depth, max_elements=self.max_elements, timeout=self.timeout
            )
        except AtspiError as exc:
            status = 503 if exc.code in {"LINUX_ATSPI_UNAVAILABLE", "LINUX_ATSPI_TIMEOUT"} else 400
            raise AppError(exc.code, exc.message, status=status) from exc

        elements = tuple(info["elements"])
        title = str(info.get("title") or "")
        process = str(info.get("process") or "")
        truncated = bool(info.get("truncated"))
        app = process or "foreground-window"
        state: dict[str, Any] = {
            "supported": True,
            "read_only": True,
            "session_type": _session_type(),
            "window": {
                "title": title,
                "process": process,
                "pid": int(info.get("pid") or 0),
                "role": str(info.get("role") or "window"),
            },
            "screen": info.get("screen") or {"width": 0, "height": 0, "source": "unavailable"},
            "element_count": len(elements),
            "truncated": truncated,
        }
        display_title = title or "<无标题>"
        display_process = process or "未知进程"
        if elements:
            suffix = "；已按数量/深度上限截断。" if truncated else "。"
            summary = (
                f"Linux 活动窗口「{display_title}」（{display_process}）："
                f"AT-SPI2 只读读取到 {len(elements)} 个控件{suffix}"
            )
        else:
            summary = (
                f"Linux 活动窗口「{display_title}」（{display_process}）："
                "未读取到可暴露的 AT-SPI2 控件。"
            )
        untrusted = "\n".join(part for part in (title, screen_summary(list(elements))) if part)
        return Observation(
            driver_id=DRIVER_ID,
            platform="linux",
            app=app,
            summary=summary,
            elements=elements,
            state=state,
            untrusted_content=untrusted[:2000],
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "Linux AT-SPI 只读观察驱动不支持执行动作；X11 XTest / Wayland 门户输入预览尚未实现（见 ADR 0023）。",
            status=400,
        )
