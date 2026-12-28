"""Linux controlled input driver (preview, ADR 0027).

``LinuxInputDriver`` (id ``linux-input``) extends the platform-independent
``ControlledInputBase`` control loop. It is **default off** and must be
explicitly selected (``handrail serve --driver linux-input``) and enabled; it
refuses to construct on any non-Linux host (no silent fallback).

Honesty rules (spec 5.2):
- On a non-Linux host the constructor raises ``ValueError``.
- The XTest backend is capability-probed (``libXtst``/X11). Under a Wayland
  session X11 global injection is restricted, which is reported explicitly
  instead of failing to inject with a fabricated success. When the backend is
  not available or validated on real hardware, the hooks raise
  ``INPUT_UNAVAILABLE``; the shared loop never reports ``verified`` falsely.
"""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Any

from ..domain import Action, ActionType, ActionResult, DriverCapabilities, Observation
from .base import DesktopDriver
from .controlled_input import ControlledInputBase, ControlledInputError, TargetContext

DRIVER_ID = "linux-input"
IS_LINUX = sys.platform.startswith("linux")
ACTIONS = ("click_element", "click_at", "type_text", "press_key", "scroll")
_WAYLAND_RESTRICTION = "Wayland 会话下 X11 全局注入受限；请改用 X11 会话或提供 XDG Portal 授权。"


def linux_input_supported() -> bool:
    """True only on Linux where an XTest backend could exist."""

    return IS_LINUX


def input_session_type() -> str:
    """Return ``"wayland"`` / ``"x11"`` / ``"unknown"`` from the environment."""

    value = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    if value in {"wayland", "x11"}:
        return value
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def _probe_xtest() -> bool:
    if not IS_LINUX:
        return False
    try:
        ctypes.CDLL("libXtst.so.6")
        ctypes.CDLL("libX11.so.6")
        return True
    except OSError:
        return False


class _LinuxInputBackend:
    """Default Linux backend: XTest capability probe + honest degradation."""

    def platform_supported(self) -> bool:
        return IS_LINUX

    def available(self) -> bool:
        return _probe_xtest()

    def foreground(self) -> dict[str, Any]:
        raise ControlledInputError("INPUT_UNAVAILABLE", "Linux XTest 前台窗口探测尚未在真机验证。")

    def verify(self, window: dict[str, Any], snapshot: dict[str, Any]) -> None:
        if int(window.get("pid") or 0) != int(snapshot.get("pid") or 0):
            raise ControlledInputError("ELEMENT_CHANGED", "前台目标窗口已变化，动作已中止。")

    def inject(self, event: Any) -> None:
        raise ControlledInputError("INPUT_UNAVAILABLE", "Linux XTest 注入后端尚未在真机验证。")

    def readback(self, target: dict[str, Any] | None) -> str | None:
        return None


class LinuxInputDriver(ControlledInputBase, DesktopDriver):
    """Controlled Linux input backend sharing the cross-platform control loop."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        backend: Any | None = None,
        allowed_apps: tuple[str, ...] = (),
        registered: Any = None,
    ) -> None:
        if not IS_LINUX:
            raise ValueError("linux-input 驱动仅在 Linux 上可用。")
        super().__init__(enabled=enabled)
        self._backend = backend or _LinuxInputBackend()
        self.allowed_apps = tuple(allowed_apps)
        self.registered = registered or {}
        self._window: dict[str, Any] = {}
        self._snapshot: tuple[dict[str, Any], ...] = ()

    # ---------------------------------------------------------- DesktopDriver
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="Linux 受控输入 (Preview)",
            platform="linux",
            description=(
                "在受控输入基类上实现 Linux XTest 后端：默认关闭、显式启用；"
                "每个原子事件前复核前台窗口与停止信号，目标变化零额外输入返回 ELEMENT_CHANGED；"
                "拒绝密码字段/禁用/离屏/越界目标；Wayland 会话限制显式声明。"
                "真实 XTest 注入尚未在真机实测。"
            ),
            real_input=True,
            perception=("at_spi_tree", "frontmost_app_metadata"),
            actions=ACTIONS,
            verification="readback",
            experimental=True,
            source_driver=DRIVER_ID,
        )

    def observe(self, goal: str | None = None) -> Observation:
        return Observation(
            driver_id=DRIVER_ID,
            platform="linux",
            app="frontmost-application",
            summary="Linux 受控输入预览：只读观察请用 linux-atspi；真实输入后端尚未实测。",
            state={
                "supported": True,
                "real_input": True,
                "enabled": self.enabled,
                "actions": list(ACTIONS),
                "session_type": input_session_type(),
            },
        )

    def bind_plan(self, observation: Observation) -> None:
        self._window = dict((observation.state or {}).get("window") or {})
        self._snapshot = observation.elements

    def execute(self, action: Action, cancel_event: Any) -> ActionResult:
        if not self.enabled:
            return ActionResult(False, False, "Linux 受控输入驱动未启用，拒绝任何真实输入。", "INPUT_DISABLED")
        try:
            ctx = self._build_context(action)
        except ControlledInputError as exc:
            return ActionResult(False, False, exc.message, exc.code)
        return self.run(action, ctx, cancel_event)

    # ---------------------------------------------------------- 平台钩子委托
    def foreground(self) -> dict[str, Any]:
        return self._backend.foreground()

    def verify(self, window: dict[str, Any], snapshot: dict[str, Any]) -> None:
        self._backend.verify(window, snapshot)

    def inject(self, event: Any) -> None:
        self._backend.inject(event)

    def readback(self, target: dict[str, Any] | None) -> str | None:
        return self._backend.readback(target)

    # ------------------------------------------------------------------ helpers
    def _build_context(self, action: Action) -> TargetContext:
        target = None
        expect = None
        if action.type in {ActionType.CLICK_ELEMENT.value, ActionType.TYPE_TEXT.value}:
            target = next((e for e in self._snapshot if e.get("id") == action.element_id), None)
            if target is None:
                raise ControlledInputError("ELEMENT_NOT_FOUND", "目标元素不在已绑定的观察快照中。")
        if action.type == ActionType.TYPE_TEXT.value:
            expect = f"{self._readback_baseline(target) or ''}{action.text or ''}"
        events = self._events_for(action)
        return TargetContext(
            window=self._window,
            target=target,
            screen=None,
            events=events,
            label=action.label or action.element_id or action.type,
            expect=expect,
        )

    def _readback_baseline(self, target: dict[str, Any] | None) -> str | None:
        try:
            return self._backend.readback(target)
        except Exception:
            return None

    @staticmethod
    def _events_for(action: Action) -> tuple[Any, ...]:
        if action.type == ActionType.TYPE_TEXT.value:
            return tuple(("char", ch) for ch in (action.text or ""))
        if action.type == ActionType.PRESS_KEY.value:
            return (("key", action.key or ""),)
        if action.type == ActionType.SCROLL.value:
            return tuple(("scroll", action.direction, 1) for _ in range(int(action.amount or 0)))
        if action.type == ActionType.CLICK_AT.value:
            return (("click_at", action.x, action.y),)
        return (("click",),)


def linux_input_status() -> dict[str, Any]:
    """Honest availability + session restriction status for doctor/system."""

    session_type = input_session_type()
    if not IS_LINUX:
        return {
            "supported": False,
            "available": False,
            "session_type": session_type,
            "status": "unsupported",
            "real_input": True,
            "restricted": [],
            "reason": "仅在 Linux 上可用",
            "note": "Linux 受控输入仅在 Linux 上可用。",
        }
    available = _probe_xtest()
    restricted = [_WAYLAND_RESTRICTION] if session_type == "wayland" else []
    return {
        "supported": True,
        "available": available,
        "session_type": session_type,
        "status": "preview" if available and not restricted else "unavailable",
        "real_input": True,
        "restricted": restricted,
        "reason": "" if available else "无法加载 libXtst/libX11（XTest）",
        "note": (
            "默认关闭、显式启用（--driver linux-input）；逐事件复核前台目标与停止信号，"
            "拒绝密码/禁用/离屏/越界目标。真实 XTest 注入尚未在真机实测。"
        ),
    }