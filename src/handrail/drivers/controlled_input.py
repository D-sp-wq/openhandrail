"""Platform-independent controlled-input base (ADR 0027, spec 5.2).

``ControlledInputBase`` factors the安全-critical control loop that the Windows
``windows-input`` driver implements inline into one reusable template method so
the macOS/Linux input backends share exactly the same "前置校验→逐事件复核→注入→
回读验证" semantics:

* 前置校验：驱动显式启用；动作在 ``ActionType`` 白名单内；拒绝密码字段
  (``PASSWORD_FIELD_BLOCKED``)、禁用 (``ELEMENT_DISABLED``)、离屏
  (``ELEMENT_OFFSCREEN``) 与越界 (``ELEMENT_OUT_OF_BOUNDS``) 目标。
* 每原子事件前复核：检查 ``cancel_event``（``STOPPED``）并重新核对前台窗口
  与计划时绑定的窗口（``verify`` 钩子），目标变化立即零额外输入返回
  ``ELEMENT_CHANGED``。
* 注入：调用平台 ``inject`` 钩子注入单个原子事件。
* 回读验证：注入完成后调用 ``readback`` 与 ``ctx.expect`` 比对，一致标
  ``verified`` 否则诚实标 ``unverified``（绝不虚报）。

子类只需实现 ``foreground`` / ``verify`` / ``inject`` / ``readback`` 四个钩子，
平台差异被完全屏蔽；返回值统一为 ``ActionResult``。
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..domain import Action, ActionType, ActionResult

#: 模板方法默认允许的动作白名单（剪贴板动作不经此基类注入）。
SUPPORTED_ACTIONS = frozenset(
    {
        ActionType.CLICK_ELEMENT.value,
        ActionType.CLICK_AT.value,
        ActionType.TYPE_TEXT.value,
        ActionType.PRESS_KEY.value,
        ActionType.SCROLL.value,
    }
)

#: 需要逐字/逐点处理元素目标的动作（前置校验会检查其密码/禁用/离屏/越界）。
_ELEMENT_ACTIONS = frozenset({ActionType.CLICK_ELEMENT.value, ActionType.TYPE_TEXT.value})


class ControlledInputError(RuntimeError):
    """Typed refusal from the controlled-input layer (never a crash)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class TargetContext:
    """Everything the template needs for one action's atomic-event batch.

    ``window`` is the window observed at plan time (``verify`` compares it with
    the live foreground). ``target`` is the element snapshot for element actions
    (carries ``is_password`` / ``enabled`` / ``offscreen`` / ``bounds``).
    ``screen`` bounds the ``ELEMENT_OUT_OF_BOUNDS`` check. ``events`` are the
    per-event payloads handed to ``inject``. ``expect`` is the optional expected
    readback used to decide ``verified`` vs ``unverified``.
    """

    window: dict[str, Any] = field(default_factory=dict)
    target: dict[str, Any] | None = None
    screen: dict[str, Any] | None = None
    events: tuple[Any, ...] = ()
    label: str = ""
    expect: str | None = None


class ControlledInputBase(ABC):
    """Template-method base for platform input backends (ADR 0027)."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        allowed_actions: frozenset[str] | set[str] = SUPPORTED_ACTIONS,
    ) -> None:
        # 默认关闭、显式启用：未启用时拒绝一切真实输入。
        self.enabled = bool(enabled)
        self.allowed_actions = frozenset(allowed_actions)

    # --------------------------------------------------------------- 平台钩子
    @abstractmethod
    def foreground(self) -> dict[str, Any]:
        """Return the current foreground window descriptor."""

        raise NotImplementedError

    @abstractmethod
    def verify(self, window: dict[str, Any], snapshot: dict[str, Any]) -> None:
        """Raise ``ControlledInputError('ELEMENT_CHANGED', ...)`` on target drift."""

        raise NotImplementedError

    @abstractmethod
    def inject(self, event: Any) -> None:
        """Inject one atomic event; raise ``ControlledInputError`` on refusal."""

        raise NotImplementedError

    def readback(self, target: dict[str, Any] | None) -> str | None:
        """Best-effort read-only readback; return ``None`` when unavailable."""

        return None

    # ----------------------------------------------------------- 模板方法
    def run(self, action: Action, ctx: TargetContext, cancel_event: threading.Event) -> ActionResult:
        """Run one action through the shared controlled-input control loop."""

        try:
            self._precheck(action, ctx)
        except ControlledInputError as exc:
            return ActionResult(False, False, exc.message, exc.code)

        baseline = self._safe_readback(ctx.target)
        delivered = 0
        total = len(ctx.events)
        for event in ctx.events:
            try:
                self._check_stop(cancel_event)
                current = self.foreground()
                self.verify(current, ctx.window)
            except ControlledInputError as exc:
                return ActionResult(
                    False,
                    False,
                    f"已注入 {delivered}/{total} 个事件后中止：{exc.message}",
                    exc.code,
                )
            try:
                self.inject(event)
            except ControlledInputError as exc:
                return ActionResult(
                    False,
                    False,
                    f"已注入 {delivered}/{total} 个事件后，第 {delivered + 1} 个被拒绝：{exc.message}",
                    exc.code,
                )
            delivered += 1

        after = self._safe_readback(ctx.target)
        verified = self._verify_readback(ctx, after, baseline)
        summary = f"已向「{ctx.label or '目标'}」注入 {delivered} 个事件；"
        if verified:
            return ActionResult(True, True, summary + "回读一致，已通过状态验证。")
        return ActionResult(True, False, summary + "无法回读或回读不一致，未做状态验证。")

    # ------------------------------------------------------------- 内部实现
    def _precheck(self, action: Action, ctx: TargetContext) -> None:
        if not self.enabled:
            raise ControlledInputError("INPUT_DISABLED", "受控输入驱动未启用，拒绝任何真实输入。")
        if action.type not in self.allowed_actions:
            raise ControlledInputError(
                "UNSUPPORTED_ACTION", f"{action.type} 不在受控输入白名单内，已拒绝。"
            )
        if action.type in _ELEMENT_ACTIONS:
            target = ctx.target or {}
            if target.get("is_password"):
                raise ControlledInputError("PASSWORD_FIELD_BLOCKED", "目标是密码字段，拒绝受控输入。")
            if target.get("enabled") is False:
                raise ControlledInputError("ELEMENT_DISABLED", "控件被标记为不可用（enabled=false），拒绝操作。")
            if target.get("offscreen"):
                raise ControlledInputError("ELEMENT_OFFSCREEN", "控件被标记为离屏（offscreen），拒绝操作。")
        if self._out_of_bounds(ctx):
            raise ControlledInputError("ELEMENT_OUT_OF_BOUNDS", "目标边界超出屏幕范围，拒绝操作。")

    @staticmethod
    def _out_of_bounds(ctx: TargetContext) -> bool:
        bounds = (ctx.target or {}).get("bounds")
        screen = ctx.screen or {}
        if not isinstance(bounds, dict) or not screen:
            return False
        try:
            left = int(bounds.get("left"))
            top = int(bounds.get("top"))
            right = int(bounds.get("right"))
            bottom = int(bounds.get("bottom"))
            width = int(screen.get("width"))
            height = int(screen.get("height"))
        except (TypeError, ValueError):
            return False
        if right <= left or bottom <= top:
            return True
        return right < 0 or bottom < 0 or left >= width or top >= height

    @staticmethod
    def _check_stop(cancel_event: threading.Event) -> None:
        if cancel_event.is_set():
            raise ControlledInputError("STOPPED", "收到停止信号，动作已中止。")

    def _safe_readback(self, target: dict[str, Any] | None) -> str | None:
        try:
            value = self.readback(target)
        except ControlledInputError:
            raise
        except Exception:
            return None
        return value if isinstance(value, str) else None

    @staticmethod
    def _verify_readback(ctx: TargetContext, after: str | None, baseline: str | None) -> bool:
        if ctx.expect is None or after is None:
            return False
        return after == ctx.expect