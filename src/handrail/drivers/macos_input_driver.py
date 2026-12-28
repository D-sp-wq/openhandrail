"""macOS controlled input driver (preview, ADR 0027).

``MacInputDriver`` (id ``macos-input``) extends the platform-independent
``ControlledInputBase`` control loop and wires the macOS backend through its
``foreground`` / ``verify`` / ``inject`` / ``readback`` hooks. It is **default
off** and must be explicitly selected (``handrail serve --driver macos-input``)
and enabled; it refuses to construct on any non-macOS host (no silent
fallback).

Honesty rules (spec 5.2):
- On a non-macOS host the constructor raises ``ValueError`` rather than
  pretending to be a real input device.
- The CGEvent/Quartz bridge is capability-probed. When the framework is not
  loadable — or the injection path has not been validated on real hardware —
  the hooks raise ``INPUT_UNAVAILABLE`` instead of fabricating a success. The
  shared loop never reports ``verified`` without a real readback.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Any

from ..domain import Action, ActionType, ActionResult, DriverCapabilities, Observation
from .base import DesktopDriver
from .controlled_input import ControlledInputBase, ControlledInputError, TargetContext

DRIVER_ID = "macos-input"
IS_DARWIN = sys.platform == "darwin"
ACTIONS = ("click_element", "click_at", "type_text", "press_key", "scroll")
_QUARTZ_PATH = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"


def macos_input_supported() -> bool:
    """True only on macOS where a Quartz/CGEvent backend could exist."""

    return IS_DARWIN


def _probe_quartz() -> bool:
    if not IS_DARWIN:
        return False
    try:
        ctypes.CDLL(_QUARTZ_PATH)
        return True
    except OSError:
        return False


class _MacInputBackend:
    """Default macOS backend: capability probe + honest degradation."""

    def platform_supported(self) -> bool:
        return IS_DARWIN

    def available(self) -> bool:
        return _probe_quartz()

    def foreground(self) -> dict[str, Any]:
        raise ControlledInputError("INPUT_UNAVAILABLE", "macOS CGEvent 前台窗口探测尚未在真机验证。")

    def verify(self, window: dict[str, Any], snapshot: dict[str, Any]) -> None:
        if int(window.get("pid") or 0) != int(snapshot.get("pid") or 0):
            raise ControlledInputError("ELEMENT_CHANGED", "前台目标窗口已变化，动作已中止。")

    def inject(self, event: Any) -> None:
        raise ControlledInputError("INPUT_UNAVAILABLE", "macOS CGEvent 注入后端尚未在真机验证。")

    def readback(self, target: dict[str, Any] | None) -> str | None:
        return None


class MacInputDriver(ControlledInputBase, DesktopDriver):
    """Controlled macOS input backend sharing the cross-platform control loop."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        backend: Any | None = None,
        allowed_apps: tuple[str, ...] = (),
        registered: Any = None,
    ) -> None:
        if not IS_DARWIN:
            raise ValueError("macos-input 驱动仅在 macOS 上可用。")
        super().__init__(enabled=enabled)
        self._backend = backend or _MacInputBackend()
        self.allowed_apps = tuple(allowed_apps)
        self.registered = registered or {}
        self._window: dict[str, Any] = {}
        self._snapshot: tuple[dict[str, Any], ...] = ()

    # ---------------------------------------------------------- DesktopDriver
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="macOS 受控输入 (Preview)",
            platform="darwin",
            description=(
                "在受控输入基类上实现 macOS CGEvent 后端：默认关闭、显式启用；"
                "每个原子事件前复核前台窗口与停止信号，目标变化零额外输入返回 ELEMENT_CHANGED；"
                "拒绝密码字段/禁用/离屏/越界目标；回读不可用诚实标记 unverified。"
                "真实 CGEvent 注入尚未在真机实测。"
            ),
            real_input=True,
            perception=("ax_control_tree", "frontmost_app_metadata"),
            actions=ACTIONS,
            verification="readback",
            experimental=True,
            source_driver=DRIVER_ID,
        )

    def observe(self, goal: str | None = None) -> Observation:
        return Observation(
            driver_id=DRIVER_ID,
            platform="darwin",
            app="frontmost-application",
            summary="macOS 受控输入预览：只读观察请用 macos-ax；真实输入后端尚未实测。",
            state={
                "supported": True,
                "real_input": True,
                "enabled": self.enabled,
                "actions": list(ACTIONS),
            },
        )

    def bind_plan(self, observation: Observation) -> None:
        self._window = dict((observation.state or {}).get("window") or {})
        self._snapshot = observation.elements

    def execute(self, action: Action, cancel_event: Any) -> ActionResult:
        if not self.enabled:
            return ActionResult(False, False, "macOS 受控输入驱动未启用，拒绝任何真实输入。", "INPUT_DISABLED")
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


def macos_input_status() -> dict[str, Any]:
    """Honest availability status for doctor/system reporting."""

    if not IS_DARWIN:
        return {
            "supported": False,
            "available": False,
            "status": "unsupported",
            "real_input": True,
            "reason": "仅在 macOS 上可用",
            "note": "macOS 受控输入仅在 macOS 上可用。",
        }
    available = _probe_quartz()
    return {
        "supported": True,
        "available": available,
        "status": "preview" if available else "unavailable",
        "real_input": True,
        "reason": "" if available else "无法加载 CoreGraphics（Quartz）框架",
        "note": (
            "默认关闭、显式启用（--driver macos-input）；逐事件复核前台目标与停止信号，"
            "拒绝密码/禁用/离屏/越界目标。真实 CGEvent 注入尚未在真机实测。"
        ),
    }