"""Controlled Windows input preview driver (``windows-input``).

Explicit opt-in only (``handrail serve --driver windows-input``). Before every
atomic input event the driver re-verifies that the foreground window is still
the window observed at plan time, re-resolves element targets from a fresh
read-only UI Automation snapshot (UIA runtime id when available, otherwise the
role/name/AutomationId fingerprint), refuses password fields, checks the cursor
landed on the intended pixel, and stops between events when the task is
cancelled. It never calls UI Automation
write or action methods (no Invoke / SetValue / SetFocus); the only pattern
use is the read-only ``ValuePattern.get_Value`` readback for ``type_text``.

Scope of this preview: a single foreground window whose layout stays stable
between planning and execution. ``open_app`` is not supported because the
planner works from a single observation taken before any step runs.

``type_text`` additionally reads the focused control's UIA ``ValuePattern``
text before and after typing (read-only ``get_Value``, never ``SetValue``,
never password fields): a successful match marks that one step as verified;
every other action, and every unconfirmed readback, stays unverified.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from ..domain import Action, ActionType, ActionResult, AppError, DriverCapabilities, Observation
from .base import DesktopDriver
from .windows_input import (
    EDITABLE_ROLES,
    EXTENDED_KEYS,
    IS_WINDOWS,
    KEY_VK,
    InputError,
    click_point,
    element_fingerprint,
    ensure_actionable,
    locate_element,
    scroll_delta,
    utf16_units,
    value_readback_verdict,
    verify_foreground,
    window_center,
)
from .windows_uia import DEFAULT_OBSERVE_TIMEOUT, UiaError, screen_summary

DRIVER_ID = "windows-input"
DEFAULT_MAX_DEPTH = 10
DEFAULT_MAX_ELEMENTS = 80
ACTIONS = ("click_element", "type_text", "press_key", "scroll", "wait")
DEFAULT_TYPE_DELAY = 0.004
DEFAULT_SETTLE_DELAY = 0.06
DEFAULT_READBACK_WAIT = 0.3

# ---------------------------------------------------------------------------
# ActionResult contract (what ``execute`` may return for each advertised action)
# ---------------------------------------------------------------------------
# Every result carries executed / verified / summary. A success has
# executed=True and error_code=None. A failure has executed=False, a
# non-empty summary (stating partial delivery when relevant) and one of the
# stable error codes declared below for that action.
#
# ``verified`` is True only for a successful ``type_text`` whose UIA
# ValuePattern text readback equals ``before + text``; every other action,
# and every unconfirmed readback, stays verified=False.
#
# ``OBSERVATION_TIMEOUT`` is reserved for the mandatory pre-action UIA
# re-observation exceeding ``observe_timeout``. Only the two element-targeted
# actions (``click_element`` / ``type_text``) re-observe, so only they can
# return it; ``press_key`` / ``scroll`` / ``wait`` never do. ``open_app``,
# unknown action types and non-Windows hosts are refused with
# ``CROSS_ACTION_REJECTIONS`` instead of a per-action code.
_PRE_INPUT_CODES = frozenset(
    {
        "OBSERVATION_REQUIRED",
        "STOPPED",
        "TARGET_WINDOW_CHANGED",
        "TARGET_WINDOW_MINIMIZED",
        "INPUT_UNAVAILABLE",
        "INPUT_REJECTED",
    }
)
_OBSERVATION_CODES = frozenset(
    {
        "SCREEN_UNKNOWN",
        "OBSERVATION_FAILED",
        "OBSERVATION_TIMEOUT",
        "ELEMENT_NOT_FOUND",
        "ELEMENT_CHANGED",
        "ELEMENT_AMBIGUOUS",
        "ELEMENT_NOT_VISIBLE",
        "ELEMENT_OFFSCREEN",
        "ELEMENT_DISABLED",
        "CURSOR_TARGET_MISMATCH",
    }
)
ACTION_RESULT_CONTRACT: dict[str, frozenset[str]] = {
    "click_element": _PRE_INPUT_CODES | _OBSERVATION_CODES,
    "type_text": _PRE_INPUT_CODES
    | _OBSERVATION_CODES
    | frozenset({"INVALID_TEXT", "PASSWORD_FIELD_BLOCKED", "ELEMENT_NOT_EDITABLE"}),
    "press_key": _PRE_INPUT_CODES | frozenset({"UNSUPPORTED_KEY"}),
    "scroll": _PRE_INPUT_CODES
    | frozenset(
        {
            "INVALID_SCROLL",
            "SCREEN_UNKNOWN",
            "WINDOW_RECT_UNAVAILABLE",
            "ELEMENT_NOT_VISIBLE",
            "ELEMENT_OFFSCREEN",
            "CURSOR_TARGET_MISMATCH",
        }
    ),
    "wait": frozenset({"STOPPED"}),
}
CROSS_ACTION_REJECTIONS = frozenset({"UNSUPPORTED_ACTION", "UNSUPPORTED_PLATFORM"})


def input_supported() -> bool:
    """True when the standard-library SendInput backend can run on this platform."""

    return IS_WINDOWS


class WindowsInputDriver(DesktopDriver):
    def __init__(
        self,
        *,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_elements: int = DEFAULT_MAX_ELEMENTS,
        backend: Any = None,
        type_delay: float = DEFAULT_TYPE_DELAY,
        settle_delay: float = DEFAULT_SETTLE_DELAY,
        observe_timeout: float = DEFAULT_OBSERVE_TIMEOUT,
        readback_wait: float = DEFAULT_READBACK_WAIT,
    ) -> None:
        self.max_depth = max(1, min(int(max_depth), 12))
        self.max_elements = max(1, min(int(max_elements), 200))
        self._backend = backend
        self.type_delay = max(0.0, float(type_delay))
        self.settle_delay = max(0.0, float(settle_delay))
        self.observe_timeout = float(observe_timeout)
        self.readback_wait = max(0.0, float(readback_wait))
        self._lock = threading.RLock()
        self._window: dict[str, Any] | None = None
        self._snapshot: tuple[dict[str, Any], ...] = ()
        self._screen: dict[str, Any] = {}

    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="Windows 受控输入 (Preview)",
            platform="windows",
            description=(
                "仅对任务观察到的前台窗口，用 SendInput 执行白名单动作（点击/输入/按键/滚动/等待）；"
                "每个输入事件前复核前台窗口，元素按只读 UIA 重新观察的 runtime id（缺失时用指纹）匹配（并拒绝 offscreen/不可用控件），"
                "密码字段拒绝输入；type_text 在可读回时用只读 ValuePattern 文本读回校验，其余动作不做状态验证；"
                "不截图、不调用任何 UIA 写入或动作方法。"
            ),
            real_input=True,
            perception=("uia_control_tree", "foreground_window_metadata", "display_metrics"),
            actions=ACTIONS,
            verification="value_pattern",
            experimental=True,
        )

    # ------------------------------------------------------------- observe
    def observe(self, goal: str | None = None) -> Observation:
        if not IS_WINDOWS:
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-windows",
                app="unsupported",
                summary="Windows 受控输入仅在 Windows 上可用。",
                state={"supported": False, "real_input": True},
            )
        try:
            info = self._get_backend().observe(self.max_depth, self.max_elements)
        except UiaError as exc:
            raise AppError(exc.code, exc.message, status=503 if exc.code == "UIA_UNAVAILABLE" else 400) from exc
        except InputError as exc:
            raise AppError(exc.code, exc.message, status=400) from exc

        elements = tuple(dict(item) for item in info.get("elements") or ())
        title = str(info.get("title") or "")
        process = str(info.get("process") or "")
        truncated = bool(info.get("truncated"))
        hwnd = int(info.get("hwnd") or 0)
        pid = int(info.get("pid") or 0)
        screen = info.get("screen") if isinstance(info.get("screen"), dict) else {}
        app = process or "foreground-window"
        with self._lock:
            self._window = {"hwnd": hwnd, "pid": pid, "title": title, "process": process}
            self._snapshot = elements
            self._screen = dict(screen)
        state: dict[str, Any] = {
            "supported": True,
            "read_only": False,
            "real_input": True,
            "window": {"title": title, "process": process, "pid": pid, "hwnd": hwnd},
            "target_bound": bool(hwnd),
            "screen": screen,
            "element_count": len(elements),
            "truncated": truncated,
            "supported_actions": list(ACTIONS),
        }

        display_title = title or "<无标题>"
        display_process = process or "未知进程"
        bound = "受控输入已绑定到当前窗口（每次输入前复核）。" if hwnd else "当前没有前台窗口，未绑定输入目标。"
        if elements:
            suffix = "；已按数量/深度上限截断。" if truncated else "。"
            summary = (
                f"Windows 前台窗口「{display_title}」（{display_process}）："
                f"UI Automation 读取到 {len(elements)} 个控件{suffix}{bound}"
            )
        else:
            summary = (
                f"Windows 前台窗口「{display_title}」（{display_process}）："
                f"未读取到可暴露的 UI Automation 控件。{bound}"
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

    # ------------------------------------------------------------- execute
    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        action_type = action.type
        if action_type == ActionType.WAIT.value:
            return self._wait(action, cancel_event)
        if not IS_WINDOWS:
            return ActionResult(False, False, "Windows 受控输入仅在 Windows 上可用。", "UNSUPPORTED_PLATFORM")
        if action_type == ActionType.OPEN_APP.value:
            return ActionResult(
                False,
                False,
                "windows-input 预览不支持 open_app：单次观察规划无法定位新打开窗口的控件；请先把目标窗口置于前台。",
                "UNSUPPORTED_ACTION",
            )
        with self._lock:
            window = dict(self._window) if self._window else None
            snapshot = self._snapshot
            screen = dict(self._screen)
        if not window or int(window.get("hwnd") or 0) <= 0:
            return ActionResult(
                False,
                False,
                "尚未绑定前台窗口（没有成功观察或当前没有前台窗口），拒绝执行输入。",
                "OBSERVATION_REQUIRED",
            )
        try:
            if action_type == ActionType.CLICK_ELEMENT.value:
                return self._click(action, window, snapshot, cancel_event)
            if action_type == ActionType.TYPE_TEXT.value:
                return self._type_text(action, window, snapshot, cancel_event)
            if action_type == ActionType.PRESS_KEY.value:
                return self._press_key(action, window, cancel_event)
            if action_type == ActionType.SCROLL.value:
                return self._scroll(action, window, screen, cancel_event)
        except InputError as exc:
            return ActionResult(False, False, exc.message, exc.code)
        return ActionResult(False, False, f"windows-input 预览不支持动作：{action_type}", "UNSUPPORTED_ACTION")

    # ------------------------------------------------------------- helpers
    def _get_backend(self) -> Any:
        if self._backend is None:
            from .windows_input import Win32InputBackend

            self._backend = Win32InputBackend(observe_timeout=self.observe_timeout)
        return self._backend

    def _check_target(self, window: dict[str, Any], cancel_event: threading.Event) -> dict[str, Any]:
        if cancel_event.is_set():
            raise InputError("STOPPED", "收到停止信号，动作已中止。")
        try:
            current = self._get_backend().foreground()
        except InputError:
            raise
        except Exception as exc:  # pragma: no cover - defensive containment
            raise InputError("INPUT_UNAVAILABLE", f"无法读取前台窗口：{exc}") from exc
        verify_foreground(window, current)
        return current

    def _fresh_elements(self) -> dict[str, Any]:
        try:
            return self._get_backend().observe(self.max_depth, self.max_elements)
        except UiaError as exc:
            code = "OBSERVATION_TIMEOUT" if exc.code == "UIA_TIMEOUT" else "OBSERVATION_FAILED"
            raise InputError(code, f"动作前重新观察失败：{exc.message}") from exc
        except OSError as exc:
            raise InputError("OBSERVATION_FAILED", f"动作前重新观察失败：{exc}") from exc

    def _resolve_target(self, element_id: str, snapshot: tuple[dict[str, Any], ...]) -> tuple[dict[str, Any], int, int]:
        fresh = self._fresh_elements()
        element = locate_element(snapshot, fresh.get("elements") or [], element_id)
        screen = fresh.get("screen") or {}
        width = int(screen.get("width") or 0)
        height = int(screen.get("height") or 0)
        if width <= 0 or height <= 0:
            raise InputError("SCREEN_UNKNOWN", "重新观察没有返回屏幕尺寸，已放弃输入。")
        x, y = click_point(element, width, height)
        return element, x, y

    def _read_value(self, element: dict[str, Any]) -> str | None:
        """Best-effort read-only ValuePattern readback; never raises, never echoes text."""

        try:
            value = self._get_backend().read_value(element_fingerprint(element))
        except Exception:
            return None
        return value if isinstance(value, str) else None

    def _click_point(self, x: int, y: int, window: dict[str, Any], cancel_event: threading.Event) -> None:
        backend = self._get_backend()
        backend.move_cursor(x, y)
        actual_x, actual_y = backend.cursor_pos()
        if abs(actual_x - x) > 1 or abs(actual_y - y) > 1:
            raise InputError(
                "CURSOR_TARGET_MISMATCH",
                f"鼠标指针未落在目标点 ({x}, {y})（实际 ({actual_x}, {actual_y})），已放弃点击。",
            )
        self._check_target(window, cancel_event)
        backend.click()

    def _settle(self, window: dict[str, Any], cancel_event: threading.Event) -> None:
        deadline = time.monotonic() + self.settle_delay
        while True:
            if cancel_event.is_set():
                raise InputError("STOPPED", "收到停止信号，动作已中止。")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.01, remaining))

    # ------------------------------------------------------------ actions
    def _click(
        self,
        action: Action,
        window: dict[str, Any],
        snapshot: tuple[dict[str, Any], ...],
        cancel_event: threading.Event,
    ) -> ActionResult:
        self._check_target(window, cancel_event)
        element, x, y = self._resolve_target(action.element_id or "", snapshot)
        ensure_actionable(element)
        self._check_target(window, cancel_event)
        self._click_point(x, y, window, cancel_event)
        label = str(element.get("name") or action.label or action.element_id)
        return ActionResult(
            True,
            False,
            f"已点击当前窗口的「{label}」（{element.get('role')}，坐标 {x},{y}）；未做状态验证。",
        )

    def _type_text(
        self,
        action: Action,
        window: dict[str, Any],
        snapshot: tuple[dict[str, Any], ...],
        cancel_event: threading.Event,
    ) -> ActionResult:
        text = action.text or ""
        try:
            units = utf16_units(text)
        except UnicodeEncodeError:
            return ActionResult(
                False, False, "文本包含无法编码为 UTF-16 的字符（孤立代理项），未执行输入。", "INVALID_TEXT"
            )
        clicked = False
        before_value: str | None = None
        try:
            self._check_target(window, cancel_event)
            element, x, y = self._resolve_target(action.element_id or "", snapshot)
            if element.get("is_password"):
                raise InputError("PASSWORD_FIELD_BLOCKED", "目标是密码字段；受控输入驱动拒绝向密码字段输入任何文本。")
            ensure_actionable(element)
            role = str(element.get("role") or "")
            if role not in EDITABLE_ROLES:
                raise InputError(
                    "ELEMENT_NOT_EDITABLE",
                    f"目标控件角色为 {role}，不是可编辑字段（仅允许 edit/document）；未执行输入。",
                )
            self._check_target(window, cancel_event)
            self._click_point(x, y, window, cancel_event)  # focus the field with one verified click
            clicked = True
            self._settle(window, cancel_event)
            before_value = self._read_value(element)
        except InputError as exc:
            if clicked:
                return ActionResult(
                    False, False, f"已单击目标输入框以获得焦点，随后{exc.message}未发送任何字符。", exc.code
                )
            return ActionResult(False, False, exc.message, exc.code)

        label = str(element.get("name") or action.label or action.element_id)
        delivered = 0
        for unit in units:
            try:
                self._check_target(window, cancel_event)
            except InputError as exc:
                return ActionResult(
                    False,
                    False,
                    f"已发送 {delivered}/{len(units)} 个 UTF-16 单元后中止：{exc.message}剩余输入未发送（此前已单击目标输入框）。",
                    exc.code,
                )
            try:
                self._get_backend().send_unicode(unit)
            except InputError as exc:
                return ActionResult(
                    False,
                    False,
                    f"已发送 {delivered}/{len(units)} 个 UTF-16 单元后，第 {delivered + 1} 个字符被系统拒绝：{exc.message}",
                    exc.code,
                )
            delivered += 1
            if self.type_delay:
                time.sleep(self.type_delay)
        after_value = self._read_value(element)
        verdict = value_readback_verdict(before_value, text, after_value)
        # The target UI thread may not have processed the last keystrokes yet:
        # on a mismatch, re-read for a short bounded time before giving up.
        deadline = time.monotonic() + self.readback_wait
        while verdict == "mismatch" and time.monotonic() < deadline:
            if cancel_event.wait(min(0.05, max(0.0, deadline - time.monotonic()))):
                break
            after_value = self._read_value(element)
            verdict = value_readback_verdict(before_value, text, after_value)
        summary = f"已向「{label}」发送 {len(text)} 个字符（{len(units)} 个 UTF-16 单元）；"
        if verdict == "match":
            return ActionResult(True, True, summary + "UI Automation ValuePattern 文本读回一致，已通过状态验证。")
        if verdict == "mismatch":
            return ActionResult(True, False, summary + "UI Automation ValuePattern 文本读回与预期不一致，未通过状态验证。")
        return ActionResult(
            True,
            False,
            summary + "未能通过 ValuePattern 读回控件文本（不可用、焦点已离开或读回超时），未做状态验证。",
        )

    def _press_key(self, action: Action, window: dict[str, Any], cancel_event: threading.Event) -> ActionResult:
        key = (action.key or "").upper()
        vk = KEY_VK.get(key)
        if vk is None:
            return ActionResult(False, False, f"按键 {key} 不在受控输入白名单内。", "UNSUPPORTED_KEY")
        self._check_target(window, cancel_event)
        self._get_backend().send_key(vk, key in EXTENDED_KEYS)
        return ActionResult(True, False, f"已向前台窗口发送按键 {key}；未做状态验证。")

    def _scroll(
        self,
        action: Action,
        window: dict[str, Any],
        screen: dict[str, Any],
        cancel_event: threading.Event,
    ) -> ActionResult:
        horizontal, delta = scroll_delta(action.direction or "", action.amount)
        width = int(screen.get("width") or 0)
        height = int(screen.get("height") or 0)
        if width <= 0 or height <= 0:
            raise InputError("SCREEN_UNKNOWN", "没有屏幕尺寸信息，已放弃滚动。")
        current = self._check_target(window, cancel_event)
        x, y = window_center(current.get("rect"), width, height)
        backend = self._get_backend()
        backend.move_cursor(x, y)
        actual_x, actual_y = backend.cursor_pos()
        if abs(actual_x - x) > 1 or abs(actual_y - y) > 1:
            raise InputError(
                "CURSOR_TARGET_MISMATCH",
                f"鼠标指针未落在窗口中心 ({x}, {y})（实际 ({actual_x}, {actual_y})），已放弃滚动。",
            )
        amount = int(action.amount or 0)
        for _ in range(amount):
            self._check_target(window, cancel_event)
            backend.wheel(delta, horizontal)
        return ActionResult(True, False, f"已在当前窗口滚动 {amount} 格（{action.direction}）；未做状态验证。")

    def _wait(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        seconds = int(action.amount or 0)
        if cancel_event.wait(seconds):
            return ActionResult(False, False, "等待被停止信号中断。", "STOPPED", None)
        return ActionResult(True, False, f"已等待 {seconds} 秒（无状态变化）。")
