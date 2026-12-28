"""Local, approval-only Windows workflows for the native capsule (ADR 0021)."""

from __future__ import annotations

import ctypes
import re
import threading
from ctypes import wintypes
from dataclasses import replace

from ..domain import Action, ActionResult, ActionType, AppError, ExecutionMode, Plan, PlanStep
from ..workflows import parse_workflow, plan_windows
from .windows_input import EDITABLE_ROLES, InputError, click_point, coordinate_point, verify_foreground
from .windows_input_driver import WindowsInputDriver

CURRENT = re.compile(r"在当前记事本输入[：:]?[“「]([^”」\r\n\t]{1,2000})[”」]")
LOCATE = re.compile(r"高亮[“「]([^”」\r\n\t]{1,80})[”」]")
UNIT = r"(0(?:\.[0-9]{1,5})?|1(?:\.0{1,5})?)"
POINT = re.compile(rf"高亮坐标[（(] *{UNIT} *[,，] *{UNIT} *[）)]")


def owns_point(hwnd: int, x: int, y: int) -> bool:
    """A topmost capsule or another window must never receive a click."""
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    hit = user.WindowFromPoint(wintypes.POINT(x, y))
    return bool(hit and user.GetAncestor(hit, 2) == hwnd)  # GA_ROOT


class CapsuleInputDriver(WindowsInputDriver):
    capsule_input = True

    def __init__(self, *, allowed_apps, show_border, **kwargs):
        super().__init__(allowed_apps=allowed_apps, **kwargs)
        self.show_border = show_border
        self.masked = lambda app: False
        self._border_stop = threading.Event()

    def capabilities(self):
        return replace(super().capabilities(), display_name="Windows 胶囊 · 逐步审批",
                       actions=("open_app", "type_text"),
                       description="仅支持授权系统应用启动、记事本输入和只读控件定位。")

    def validate_goal(self, goal, mode):
        if POINT.fullmatch(goal) or LOCATE.fullmatch(goal):
            if mode == ExecutionMode.ACT:
                raise AppError("GUIDE_ONLY", "高亮仅适用于指导或演练。", status=422)
        elif CURRENT.fullmatch(goal):
            if "notepad" not in self.allowed_apps:
                raise AppError("APP_NOT_ALLOWED", "本次未授权记事本。", status=403)
        else:
            steps = parse_workflow(goal, self.allowed_apps)
            if any(self.masked(self.app_names[alias]) for _, alias, _, _ in steps):
                raise AppError("APP_NOT_ALLOWED", "目标应用已遮罩。", status=403)

    def validate_interrupted_input(self, goal, step):
        fresh = CURRENT.fullmatch(goal.strip()) if isinstance(goal, str) else None
        if not fresh or fresh[1] == step["action"]["text"]:
            raise AppError("REVISION_REPLAY", "请核对已输入的文字，用“在当前记事本输入”指定新的内容。", status=409)

    def observe(self, goal=None):
        self.clear_highlight()
        before = self._get_backend().foreground()
        if not before.get("hwnd") or before.get("minimized"):
            raise AppError("TARGET_WINDOW_CHANGED", "未找到可用的前台窗口。", status=409)
        if (goal or "").startswith("打开"):
            # Launch does not need to enumerate the capsule or the previous app.
            return self._frame({"hwnd": before["hwnd"], "pid": before["pid"],
                                "process": "desktop-launch"}, bind=True)
        app = before["process"].lower()
        if app not in self.app_names.values() or self.masked(app):
            raise AppError("APP_NOT_ALLOWED", "请切换到已授权且未遮罩的目标窗口。", status=403)
        frame = super().observe(goal)
        try:
            verify_foreground(before, frame.state["window"])
            verify_foreground(before, self._get_backend().foreground())
        except InputError as exc:
            raise AppError(exc.code, exc.message, status=409) from exc
        if frame.app.lower() != app:
            raise AppError("TARGET_WINDOW_CHANGED", "目标应用已变化。", status=409)
        return frame

    def plan(self, goal, frame, mode):
        self.validate_goal(goal, mode)
        if self.masked(frame.app):
            raise AppError("APP_NOT_ALLOWED", "隐私遮罩已阻止操作。", status=403)
        if goal.startswith("打开"):
            return plan_windows(goal, frame)
        if POINT.fullmatch(goal):
            # A guide annotation never becomes an executable click_at action.
            return Plan("已标注窗口内的坐标，未点击。切换窗口或 5 秒后取消高亮。", ())
        current = CURRENT.fullmatch(goal)
        if current and frame.app.lower() != "notepad.exe":
            raise AppError("TARGET_WINDOW_CHANGED", "请先切换到记事本。", status=409)
        name = "编辑区" if current else LOCATE.fullmatch(goal)[1]
        targets = [e for e in frame.elements if not e.get("is_password") and not e.get("offscreen")
                   and e.get("enabled", True) and (e.get("role") in EDITABLE_ROLES if name == "编辑区"
                   else name in (e.get("name"), e.get("automation_id")))]
        if frame.state.get("truncated") or len(targets) != 1:
            raise AppError("ELEMENT_AMBIGUOUS", "未找到唯一可见且可用的目标，请核对控件名称。", status=409)
        action = {"type": "click_element", "element_id": targets[0]["id"], "label": name}
        if current:
            action.update(type="type_text", text=current[1])
        title = "在当前记事本输入" if current else f"定位{name}"
        return Plan(title, (PlanStep(title, Action.from_dict(action)),))

    def execute(self, action, cancel_event):
        self.clear_highlight()
        app = self.app_names.get(action.app) if action.type == ActionType.OPEN_APP else "notepad.exe"
        if (not app or self.masked(app) or action.type not in (ActionType.OPEN_APP, ActionType.TYPE_TEXT)
                or (action.type == ActionType.TYPE_TEXT and (
                    "notepad" not in self.allowed_apps or (self._window or {}).get("process", "").lower() != app))):
            return ActionResult(False, False, "目标超出胶囊授权范围。", "POLICY_PROHIBITED")
        return super().execute(action, cancel_event)

    def _check_target(self, window, cancel_event):
        current = super()._check_target(window, cancel_event)
        if window.get("process", "").lower() == "notepad.exe":
            title = window.get("title", "")
            # Notepad can mark unsaved edits after the first character.
            if current.get("title") not in (title, "*" + title, "● " + title):
                raise InputError("TARGET_WINDOW_CHANGED", "记事本文档已切换，已中止输入。")
        if window.get("process") != "desktop-launch" and self.masked(current["process"]):
            raise InputError("POLICY_PROHIBITED", "目标应用已遮罩。")
        return current

    def _check_click_target(self, window, x, y):
        if self._get_backend().foreground().get("title") != window.get("title"):
            raise InputError("TARGET_WINDOW_CHANGED", "目标窗口标题已变化，请重新确认文档。")
        if not owns_point(window["hwnd"], x, y):
            raise InputError("TARGET_WINDOW_CHANGED", "输入位置被其它窗口遮挡，请移开后重试。")

    def clear_highlight(self):
        self._border_stop.set()
        self.show_border(None)

    def highlight(self, action, frame, goal):
        point = POINT.fullmatch(goal)
        if self.masked(frame.app):
            raise AppError("APP_NOT_ALLOWED", "隐私遮罩已阻止高亮。", status=403)
        if not point and not action.get("element_id"):
            return
        target = next((e for e in frame.elements if e["id"] == action.get("element_id")), None)
        if not point and (not target or target.get("is_password") or target.get("offscreen") or not target.get("enabled", True)):
            return
        backend = self._get_backend()
        window = frame.state["window"]
        screen = frame.state["screen"]
        try:
            anchor = backend.foreground()
            verify_foreground(window, anchor)
            if anchor.get("title") != window.get("title"):
                raise InputError("TARGET_WINDOW_CHANGED", "窗口标题已变化。")
            if point:
                client = backend.client_area(window["hwnd"])
                px, py = coordinate_point(float(point[1]), float(point[2]), client, screen["width"], screen["height"])
                bounds = {"left": max(client["left"], px - 16), "top": max(client["top"], py - 16),
                          "right": min(client["left"] + client["width"], px + 17),
                          "bottom": min(client["top"] + client["height"], py + 17)}
                verify_foreground(window, backend.foreground())
            else:
                click_point(target, screen["width"], screen["height"])
                bounds = target["bounds"]
        except (InputError, KeyError) as exc:
            raise AppError("GUIDE_TARGET_CHANGED", "无法确认屏幕目标，未显示高亮。", status=409) from exc
        box = dict(anchor.get("rect") or {})
        x, y = max(0, bounds["left"], box.get("left", 0)), max(0, bounds["top"], box.get("top", 0))
        right = min(screen["width"], bounds["right"], box.get("right", screen["width"]))
        bottom = min(screen["height"], bounds["bottom"], box.get("bottom", screen["height"]))
        if right - x < 6 or bottom - y < 6:
            raise AppError("GUIDE_OFFSCREEN", "目标超出窗口范围。", status=409)
        stop = self._border_stop = threading.Event()
        self.show_border({"x": x, "y": y, "width": right - x, "height": bottom - y})

        def monitor():
            try:
                for _ in range(50):
                    if stop.wait(0.1):
                        return
                    now = backend.foreground()
                    verify_foreground(window, now)
                    if now.get("rect") != box or now.get("title") != anchor.get("title") or self.masked(frame.app):
                        break
            except InputError:
                pass
            finally:
                if not stop.is_set():
                    self.show_border(None)

        threading.Thread(target=monitor, daemon=True, name="handrail-guide").start()
