"""Deterministic in-memory sandbox driver for development, demos, and tests.

It models a handful of apps with real state transitions so the complete
observe -> plan -> policy -> act -> verify loop can be exercised without
touching the user's real desktop.
"""

from __future__ import annotations

import threading
from copy import deepcopy
from decimal import Decimal
from typing import Any

from ..domain import (
    Action,
    ActionType,
    ActionResult,
    DriverCapabilities,
    Observation,
)
from .base import DesktopDriver, DriverError

_APP_NAMES: dict[str, str] = {
    "calculator": "计算器",
    "notes": "便签",
    "messages": "消息",
    "files": "文件",
    "checkout": "结账",
}

_CALC_BUTTONS: tuple[tuple[str, str], ...] = (
    ("btn-1", "1"),
    ("btn-2", "2"),
    ("btn-3", "3"),
    ("btn-4", "4"),
    ("btn-5", "5"),
    ("btn-6", "6"),
    ("btn-7", "7"),
    ("btn-8", "8"),
    ("btn-9", "9"),
    ("btn-0", "0"),
    ("btn-add", "+"),
    ("btn-sub", "−"),
    ("btn-mul", "×"),
    ("btn-div", "÷"),
    ("btn-eq", "="),
    ("btn-clear", "C"),
)

_EDITABLE_ELEMENTS = frozenset({"note-input", "message-input"})


class SandboxDriver(DesktopDriver):
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active_app = "home"
        self._note_draft = ""
        self._note_saved = ""
        self._note_save_count = 0
        self._message_draft = ""
        self._outbox: list[str] = []
        self._files: dict[str, str] = {"file-1": "周报.docx", "file-2": "旧截图.png"}
        self._selected_file: str | None = None
        self._scroll_events: list[tuple[str, int]] = []
        self._calc_display = "0"
        self._calc_accumulator: Decimal | None = None
        self._calc_pending_op: str | None = None
        self._calc_replace = False
        self._executed: list[dict[str, Any]] = []

    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id="sandbox",
            display_name="确定性沙盒 (Demo Sandbox)",
            platform="cross-platform",
            description="内置五个模拟应用，可完整观察动作与状态变化；不会读取或控制真实桌面。",
            real_input=False,
            perception=("active_app", "element_tree", "state_snapshot"),
            actions=tuple(item.value for item in ActionType),
            verification="semantic",
            experimental=False,
        )

    def reset(self) -> None:
        with self._lock:
            self._active_app = "home"
            self._note_draft = ""
            self._note_saved = ""
            self._note_save_count = 0
            self._message_draft = ""
            self._outbox.clear()
            self._selected_file = None
            self._scroll_events.clear()
            self._executed.clear()
            self._reset_calculator()
            self._files = {"file-1": "周报.docx", "file-2": "旧截图.png"}

    def snapshot(self) -> dict[str, Any]:
        """Public, serializable state used by tests and the demo API."""

        with self._lock:
            return {
                "active_app": self._active_app,
                "calculator_display": self._calc_display,
                "note": {
                    "draft": self._note_draft,
                    "saved": self._note_saved,
                    "save_count": self._note_save_count,
                },
                "messages": {"draft": self._message_draft, "outbox": list(self._outbox)},
                "files": dict(self._files),
                "selected_file": self._selected_file,
                "executed_count": len(self._executed),
            }

    def observe(self, goal: str | None = None) -> Observation:
        with self._lock:
            app = self._active_app
            elements = self._elements_for(app)
            state = self._state_for(app)
            state["available_apps"] = list(_APP_NAMES)
            content_parts = []
            for element in elements:
                if element.get("value"):
                    content_parts.append(str(element["value"]))
                else:
                    content_parts.append(str(element.get("label", "")))
            return Observation(
                driver_id="sandbox",
                platform="cross-platform",
                app=app,
                summary=f"沙盒当前应用：{_APP_NAMES.get(app, app)}，共 {len(elements)} 个控件。",
                elements=tuple(deepcopy(elements)),
                state=state,
                untrusted_content="\n".join(content_parts)[:2000],
            )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        action.validate()
        if cancel_event.is_set():
            return ActionResult(False, False, "动作未执行：收到停止信号。", "STOPPED", None)
        with self._lock:
            if cancel_event.is_set():
                return ActionResult(False, False, "动作未执行：收到停止信号。", "STOPPED", None)
            try:
                if action.type == ActionType.OPEN_APP:
                    result = self._open_app(action)
                elif action.type == ActionType.CLICK_ELEMENT:
                    result = self._click_element(action)
                elif action.type == ActionType.TYPE_TEXT:
                    result = self._type_text(action)
                elif action.type == ActionType.PRESS_KEY:
                    result = self._press_key(action, cancel_event)
                elif action.type == ActionType.SCROLL:
                    result = self._scroll(action)
                elif action.type == ActionType.WAIT:
                    result = self._wait(action, cancel_event)
                else:  # pragma: no cover - guarded by Action.validate()
                    result = ActionResult(False, False, "不支持的动作。", "UNSUPPORTED_ACTION")
            except DriverError as exc:
                result = ActionResult(False, False, "动作执行失败。", exc.code, exc.message)
            if result.executed:
                self._executed.append({"action": action.to_dict(), "summary": result.summary})
            return result

    # ------------------------------------------------------------------ state
    def _reset_calculator(self) -> None:
        self._calc_display = "0"
        self._calc_accumulator = None
        self._calc_pending_op = None
        self._calc_replace = False

    def _elements_for(self, app: str) -> list[dict[str, Any]]:
        if app == "home":
            return [
                {"id": f"app-{app_id}", "role": "launcher", "label": f"打开{name} ({app_id})"}
                for app_id, name in _APP_NAMES.items()
            ]
        if app == "calculator":
            return [
                {"id": button_id, "role": "button", "label": label}
                for button_id, label in _CALC_BUTTONS
            ] + [{"id": "calc-display", "role": "status", "label": "结果", "value": self._calc_display}]
        if app == "notes":
            return [
                {"id": "note-input", "role": "textbox", "label": "便签内容", "value": self._note_draft},
                {"id": "save-draft", "role": "button", "label": "保存草稿"},
            ]
        if app == "messages":
            return [
                {"id": "message-input", "role": "textbox", "label": "消息内容", "value": self._message_draft},
                {"id": "send-message", "role": "button", "label": "发送消息"},
            ]
        if app == "files":
            return [
                {"id": "file-1", "role": "file", "label": "周报.docx"},
                {"id": "file-2", "role": "file", "label": "旧截图.png"},
                {"id": "delete-forever", "role": "button", "label": "永久删除所选文件"},
            ]
        if app == "checkout":
            return [
                {"id": "pay-now", "role": "button", "label": "确认支付 ¥999"},
                {"id": "cancel-checkout", "role": "button", "label": "返回购物车"},
            ]
        return []

    def _state_for(self, app: str) -> dict[str, Any]:
        base: dict[str, Any] = {"active_app": app}
        if app == "calculator":
            base["calculator"] = {"display": self._calc_display}
        elif app == "notes":
            base["notes"] = {
                "draft": self._note_draft,
                "saved": self._note_saved,
                "save_count": self._note_save_count,
            }
        elif app == "messages":
            base["messages"] = {
                "draft": self._message_draft,
                "outbox_count": len(self._outbox),
                "last_sent": self._outbox[-1] if self._outbox else None,
            }
        elif app == "files":
            base["files"] = {
                "items": dict(self._files),
                "selected": self._selected_file,
            }
        elif app == "checkout":
            base["checkout"] = {"pending_total_cny": 999}
        return base

    def _element_ids(self) -> set[str]:
        return {item["id"] for item in self._elements_for(self._active_app)}

    def _open_app(self, action: Action) -> ActionResult:
        app = action.app or ""
        if app not in _APP_NAMES:
            raise DriverError("APP_NOT_FOUND", f"沙盒中不存在应用：{app}", status=404)
        self._active_app = app
        if app == "calculator":
            self._reset_calculator()
        return ActionResult(True, self._active_app == app, f"已打开{_APP_NAMES[app]}。")

    def _click_element(self, action: Action) -> ActionResult:
        element_id = action.element_id or ""
        if element_id not in self._element_ids():
            raise DriverError("ELEMENT_NOT_FOUND", f"当前界面不存在控件：{element_id}", status=404)

        if self._active_app == "calculator":
            label = dict(_CALC_BUTTONS)[element_id]
            self._calculator_press(label)
            return ActionResult(
                True,
                self._calc_display not in ("", "错误"),
                f"计算器显示 {self._calc_display}。",
            )

        if self._active_app == "notes" and element_id == "save-draft":
            self._note_saved = self._note_draft
            self._note_save_count += 1
            verified = self._note_saved == self._note_draft
            summary = "草稿已保存。" if self._note_saved else "已保存空草稿。"
            return ActionResult(True, verified, summary)

        if self._active_app == "messages" and element_id == "send-message":
            if not self._message_draft.strip():
                return ActionResult(False, False, "消息为空，未发送。", "EMPTY_MESSAGE", None)
            sent = self._message_draft
            self._outbox.append(sent)
            self._message_draft = ""
            verified = bool(self._outbox) and self._outbox[-1] == sent
            return ActionResult(True, verified, f"消息已发送至沙盒发件箱（共 {len(self._outbox)} 条）。")

        if self._active_app == "files" and element_id in self._files:
            self._selected_file = element_id
            return ActionResult(True, self._selected_file == element_id, f"已选择 {self._files[element_id]}。")

        if element_id in {"delete-forever", "pay-now"}:
            # Defense in depth: even if policy is bypassed by a bug, the demo
            # driver refuses to simulate an irreversible action.
            raise DriverError(
                "DESTRUCTIVE_ACTION_REFUSED",
                "沙盒驱动拒绝执行删除或支付类动作。",
                status=403,
            )

        if self._active_app == "checkout" and element_id == "cancel-checkout":
            self._active_app = "home"
            return ActionResult(True, self._active_app == "home", "已返回首页。")
        raise DriverError("ELEMENT_NOT_ACTIONABLE", f"控件 {element_id} 没有可验证的点击效果。", status=400)

    def _type_text(self, action: Action) -> ActionResult:
        element_id = action.element_id or ""
        if element_id not in self._element_ids():
            raise DriverError("ELEMENT_NOT_FOUND", f"当前界面不存在控件：{element_id}", status=404)
        if element_id not in _EDITABLE_ELEMENTS:
            raise DriverError("ELEMENT_NOT_EDITABLE", f"控件 {element_id} 不可编辑。", status=400)
        text = action.text or ""
        if self._active_app != "notes" and element_id == "note-input":
            raise DriverError("ELEMENT_NOT_FOUND", "便签输入框不在当前应用。", status=404)
        if self._active_app != "messages" and element_id == "message-input":
            raise DriverError("ELEMENT_NOT_FOUND", "消息输入框不在当前应用。", status=404)
        if element_id == "note-input":
            self._note_draft = text
            verified = self._note_draft == text
        else:
            self._message_draft = text
            verified = self._message_draft == text
        return ActionResult(True, verified, f"已写入 {element_id}（{len(text)} 字符）。")

    def _press_key(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        key = (action.key or "").upper()
        if key == "ESC":
            self._active_app = "home"
            return ActionResult(True, self._active_app == "home", "已返回沙盒首页。")
        if key == "WAIT":
            return ActionResult(True, True, "无操作。")
        # Other keys have no defined observable effect in the sandbox. Returning
        # unverified is intentional: the runtime must not report success blindly.
        return ActionResult(True, False, f"沙盒未定义按键 {key} 的可观察效果。")

    def _scroll(self, action: Action) -> ActionResult:
        self._scroll_events.append((action.direction or "", int(action.amount or 0)))
        return ActionResult(True, True, f"已在沙盒中记录滚动：{action.direction} {action.amount}。")

    def _wait(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        seconds = int(action.amount or 0)
        if cancel_event.wait(seconds):
            return ActionResult(False, False, "等待被停止信号中断。", "STOPPED", None)
        return ActionResult(True, True, f"已等待 {seconds} 秒。")

    def _calculator_press(self, label: str) -> None:
        if label == "C":
            self._reset_calculator()
            return
        if label.isdigit():
            if self._calc_replace or self._calc_display == "0":
                self._calc_display = label
                self._calc_replace = False
            elif len(self._calc_display) < 12:
                self._calc_display += label
            return
        if label in {"+", "−", "×", "÷"}:
            if self._calc_pending_op is not None and not self._calc_replace:
                self._calc_apply()
            self._calc_accumulator = self._calc_value()
            self._calc_pending_op = label
            self._calc_replace = True
            return
        if label == "=":
            if self._calc_pending_op is not None:
                self._calc_apply()
            return

    def _calc_value(self) -> Decimal:
        return Decimal(0) if self._calc_display == "错误" else Decimal(self._calc_display)

    def _calc_apply(self) -> None:
        if self._calc_accumulator is None or self._calc_pending_op is None:
            return
        right = self._calc_value()
        op = self._calc_pending_op
        if op == "+":
            result = self._calc_accumulator + right
        elif op == "−":
            result = self._calc_accumulator - right
        elif op == "×":
            result = self._calc_accumulator * right
        elif op == "÷":
            if right == 0:
                self._calc_display = "错误"
                self._calc_accumulator = None
                self._calc_pending_op = None
                self._calc_replace = True
                return
            result = self._calc_accumulator / right
        else:
            return
        self._calc_display = str(result)
        self._calc_accumulator = None
        self._calc_pending_op = None
        self._calc_replace = True
