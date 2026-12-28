"""Approval-only Windows workflows and bounded visual plans for the native capsule."""

from __future__ import annotations

import ctypes
import re
import threading
from ctypes import wintypes
from dataclasses import replace

from ..domain import Action, ActionResult, ActionType, AppError, ExecutionMode, Observation, Plan, PlanStep
from ..safety import SafetyPolicy
from ..workflows import parse_workflow, plan_windows
from .windows_input import (
    EDITABLE_ROLES, SYSTEM_APPS, InputError, click_point, coordinate_point, element_fingerprint,
    ensure_actionable, locate_element, verify_foreground,
)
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

    def __init__(self, *, allowed_apps, show_border, registered=None, **kwargs):
        for alias, window in (registered or {}).items():
            if (alias in SYSTEM_APPS or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", alias)
                    or not getattr(window, "hwnd", None) or not getattr(window, "pid", None)
                    or not callable(getattr(window, "poll", None)) or not callable(getattr(window, "activate", None))):
                raise ValueError("胶囊只接受已绑定的应用窗口。")
        super().__init__(allowed_apps=allowed_apps, registered=dict(registered or {}), **kwargs)
        self.show_border = show_border
        self.masked = lambda app: False
        self._border_stop = threading.Event()
        self._pending_action = None
        self._preview_rect = None
        self._continuous_apps = ()

    def capabilities(self):
        return replace(super().capabilities(), display_name="Windows 胶囊 · 逐步审批",
                       actions=("open_app", "type_text", "click_element", "click_at"),
                       description="授权应用启动、已绑定窗口切换、输入与按钮点击。坐标点击需视觉授权和截图复核。")

    def authorize_window(self, window):
        """A registration narrows access to the pinned HWND and live process, even for a built-in."""
        app = window.get("process", "").lower()
        if (not window.get("hwnd") or not window.get("pid") or window.get("minimized")
                or app not in self.app_names.values() or self.masked(app)):
            raise AppError("APP_NOT_ALLOWED", "请切换到已授权且未遮罩的目标窗口。", status=403)
        pinned = [(key, target) for key, target in self.registered.items() if target.name == app]
        if pinned:
            for key, target in pinned:
                if target.hwnd == window["hwnd"] and target.pid == window["pid"] and target.poll() is None:
                    return key
            raise AppError("TARGET_WINDOW_CHANGED", "当前窗口与本次绑定的窗口不符。", status=409)
        return next(alias for alias, name in self.app_names.items() if name == app)

    def validate_goal(self, goal, mode):
        if POINT.fullmatch(goal) or LOCATE.fullmatch(goal):
            if mode == ExecutionMode.ACT:
                raise AppError("GUIDE_ONLY", "高亮仅适用于指导或演练。", status=422)
        elif CURRENT.fullmatch(goal):
            if "notepad" not in self.allowed_apps:
                raise AppError("APP_NOT_ALLOWED", "本次未授权记事本。", status=403)
        else:
            steps = parse_workflow(goal, self.allowed_apps)
            for _, alias, _, _ in steps:
                if self.masked(self.app_names[alias]):
                    raise AppError("APP_NOT_ALLOWED", "目标应用已遮罩。", status=403)
                if alias in self.registered and self.registered[alias].poll() is not None:
                    raise AppError("TARGET_WINDOW_CHANGED", "已绑定窗口已关闭，请重新授权。", status=409)

    def validate_interrupted_input(self, goal, step):
        fresh = CURRENT.fullmatch(goal.strip()) if isinstance(goal, str) else None
        if not fresh or fresh[1] == step["action"]["text"]:
            raise AppError("REVISION_REPLAY", "请核对已输入的文字，用“在当前记事本输入”指定新的内容。", status=409)

    def observe(self, goal=None, *, allowed_apps=()):
        self.clear_highlight()
        before = self._get_backend().foreground()
        if not before.get("hwnd") or before.get("minimized"):
            raise AppError("TARGET_WINDOW_CHANGED", "未找到可用的前台窗口。", status=409)
        if (goal or "").startswith("打开"):
            # Launch does not need to enumerate the capsule or the previous app.
            return self._frame({"hwnd": before["hwnd"], "pid": before["pid"],
                                "process": "desktop-launch"}, bind=True)
        app = before["process"].lower()
        alias = self.authorize_window(before)
        if allowed_apps and alias not in allowed_apps:
            raise AppError("APP_NOT_ALLOWED", "请先切换到本次任务选定的窗口。", status=403)
        frame = super().observe(goal)
        try:
            verify_foreground(before, frame.state["window"])
            after = self._get_backend().foreground()
            verify_foreground(before, after)
        except InputError as exc:
            raise AppError(exc.code, exc.message, status=409) from exc
        self.authorize_window(after)
        if (frame.app.lower() != app or after["process"].lower() != app
                or before.get("title") != frame.state["window"]["title"] or after.get("title") != before.get("title")):
            raise AppError("TARGET_WINDOW_CHANGED", "目标应用已变化。", status=409)
        return frame

    def bind_plan(self, observation):
        super().bind_plan(observation)
        self._pending_action = None
        self._preview_rect = None
        self._continuous_apps = ()

    def visual_baseline(self, *, fresh=False):
        """Return only the bound UIA evidence, never the planning image or other apps."""
        if fresh:
            frame = self._read_visual_ui(threading.Event(), after_click=False)
            return replace(frame, state={"window": frame.state["window"]}, summary="", untrusted_content="")
        with self._lock:
            window = dict(self._window or {})
            return Observation(driver_id=self.capabilities().id, platform="windows",
                               app=window.get("process", ""), summary="", elements=self._snapshot,
                               state={"window": window})

    def observe_visual(self, goal, allowed_apps=()):
        # Free-form requests may start with 打开; never synthesize a desktop-launch frame here.
        frame = self.observe(allowed_apps=allowed_apps)
        self.validate_visual_observation(frame, allowed_apps)
        return frame

    def validate_visual_observation(self, frame, allowed_apps=()):
        window = frame.state["window"]
        alias = self.authorize_window(window)
        if frame.app.lower() != window["process"].lower() or (allowed_apps and alias not in allowed_apps):
            raise AppError("APP_NOT_ALLOWED", "当前前台窗口不在本次视觉任务授权范围。", status=403)
        if frame.state.get("truncated") or any(e.get("is_password") for e in frame.elements):
            raise AppError("CAPTURE_PRIVATE", "发现密码字段或控件树不完整，未发送画面。", status=403)
        return alias

    @staticmethod
    def _unique_control(elements, element_id):
        matches = [e for e in elements if e.get("id") == element_id]
        if len(matches) != 1:
            raise InputError("ELEMENT_AMBIGUOUS", "未找到唯一目标控件。")
        target = matches[0]
        if target.get("is_password"):
            raise InputError("PASSWORD_FIELD_BLOCKED", "拒绝操作密码字段。")
        ensure_actionable(target)
        if sum(element_fingerprint(e) == element_fingerprint(target) for e in elements) != 1:
            raise InputError("ELEMENT_AMBIGUOUS", "有多个同名且标识相同的控件。")
        return target

    def validate_visual_plan(self, plan, frame, mode, *, allowed_apps=()):
        self._pending_action = None
        self._continuous_apps = ()
        if allowed_apps and (mode != ExecutionMode.ACT or len(plan.steps) != 1):
            raise AppError("INVALID_VISUAL_PLAN", "连续视觉任务每轮必须单独规划一个执行动作。", status=422)
        if not allowed_apps and (plan.replan or plan.expected_effect is not None or len(plan.steps) > 1):
            raise AppError("INVALID_VISUAL_PLAN", "视觉规划仅允许当前窗口的一次动作。", status=422)
        if not plan.steps:
            return plan
        window = frame.state["window"]
        alias = self.validate_visual_observation(frame, allowed_apps)
        action = plan.steps[0].action
        if SafetyPolicy().evaluate(action, mode).prohibited:
            raise AppError("POLICY_PROHIBITED", "模型建议命中硬性禁止策略。", status=403)
        action = action.normalized()
        screen = frame.state["screen"]
        try:
            current = self._get_backend().foreground()
            verify_foreground(window, current)
            if current.get("title") != window.get("title") or self.authorize_window(current) != alias:
                raise InputError("TARGET_WINDOW_CHANGED", "规划期间目标窗口已变化。")
            if action.type == ActionType.OPEN_APP and allowed_apps:
                destination = action.app
                process = self.app_names.get(destination)
                if destination not in allowed_apps or not process or self.masked(process):
                    raise InputError("APP_NOT_ALLOWED", "目标应用未获本次视觉授权或已被遮罩。")
                if destination == alias:
                    raise InputError("INVALID_VISUAL_PLAN", "目标已经在前台，拒绝重复启动或切换。")
                pin = self.registered.get(destination)
                if pin and pin.poll() is not None:
                    raise InputError("TARGET_WINDOW_CHANGED", "目标绑定窗口已关闭，请重新授权。")
                if not pin and any(target.name == process for target in self.registered.values()):
                    raise InputError("APP_NOT_ALLOWED", "此应用已限定到指定窗口，请使用对应窗口别名。")
                title = f"{'切换到已绑定窗口' if pin else '启动应用'} {destination}（{process}）"
                action = replace(action, label=None)
            elif action.type == ActionType.CLICK_AT:
                client = self._get_backend().client_area(window["hwnd"])
                x, y = coordinate_point(action.x, action.y, client, screen["width"], screen["height"])
                self._check_point_controls(action, frame.elements, x, y)
                title = "定位坐标" if mode != ExecutionMode.ACT else "点击窗口内坐标"
            elif action.type in (ActionType.CLICK_ELEMENT, ActionType.TYPE_TEXT):
                target = self._unique_control(frame.elements, action.element_id)
                click_point(target, screen["width"], screen["height"])
                typing = action.type == ActionType.TYPE_TEXT
                if typing:
                    if alias != "notepad" and alias not in self.registered:
                        raise InputError("APP_NOT_ALLOWED", "输入仅限记事本或已绑定窗口。")
                    if target.get("role") not in EDITABLE_ROLES or any(c in action.text for c in "\r\n\t"):
                        raise InputError("ELEMENT_NOT_EDITABLE", "只允许向可编辑控件输入单行文字。")
                elif mode == ExecutionMode.ACT and target.get("role") != "button":
                    raise InputError("POLICY_PROHIBITED", "控件点击仅限已识别的按钮。")
                label = target.get("name") or target.get("automation_id") or action.element_id
                action = replace(action, label=label[:120])
                title = "定位控件" if mode != ExecutionMode.ACT else ("输入文字" if typing else "点击按钮")
            else:
                raise InputError("POLICY_PROHIBITED", "视觉任务不允许启动应用、按键或执行其它动作。")
        except InputError as exc:
            raise AppError(exc.code, exc.message, status=409) from exc
        if mode == ExecutionMode.ACT:
            self._pending_action = action
            self._continuous_apps = tuple(allowed_apps)
        return replace(plan, steps=(PlanStep(f"{alias} · {title}", action),))

    def _read_visual_ui(self, cancel_event, *, after_click):
        """Read the bound window without rebinding the approved action to the fresh controls."""
        window = self._window or {}
        alias = self.authorize_window(window)
        try:
            if after_click:
                self._settle(window, cancel_event)
            before = super()._check_target(window, cancel_event)
            if self.authorize_window(before) != alias or (not after_click and before.get("title") != window.get("title")):
                raise InputError("TARGET_WINDOW_CHANGED", "读取控件前无法确认原窗口。")
            info = self._fresh_elements()
            self._verify_frame(window, info)
            current = super()._check_target(window, cancel_event)
            root_id = (info.get("root") or {}).get("runtime_id")
            if (self.authorize_window(current) != alias or before.get("title") != info.get("title")
                    or current.get("title") != info.get("title")
                    or (window.get("runtime_id") and window["runtime_id"] != root_id)):
                raise InputError("TARGET_WINDOW_CHANGED", "读取控件期间窗口身份已变化。")
        except InputError as exc:
            raise AppError(exc.code, exc.message, status=409) from exc
        frame = self._frame(info, bind=False)
        if self.validate_visual_observation(frame, self._continuous_apps) != alias:
            raise AppError("TARGET_WINDOW_CHANGED", "观察到的窗口与审批目标不一致。", status=409)
        return frame

    def observe_after(self, action, goal, cancel_event):
        # Binding a newly launched window resets plan-local permissions.
        scope = self._continuous_apps
        if not scope:
            return super().observe_after(action, goal, cancel_event)
        if action.type in (ActionType.CLICK_ELEMENT, ActionType.CLICK_AT):
            # A click can remove the original button or change the title. Only the
            # continuous verifier can assess the new UI, and only in the same window.
            return self._read_visual_ui(cancel_event, after_click=True)
        frame = super().observe_after(action, goal, cancel_event)
        alias = self.validate_visual_observation(frame, scope)
        expected = action.app if action.type == ActionType.OPEN_APP else self.authorize_window(self._window)
        if alias != expected:
            raise AppError("TARGET_WINDOW_CHANGED", "动作后的前台窗口与审批目标不一致。", status=409)
        return frame

    def preview_rect(self, frame, action):
        """Map a UIA control from physical screen pixels to the captured client image."""
        if not action.element_id:
            return None
        target = self._unique_control(frame.elements, action.element_id)
        try:
            self._preview_rect = self._client_rect(target, frame.state["window"]["hwnd"])
        except InputError as exc:
            raise AppError(exc.code, exc.message, status=409) from exc
        return self._preview_rect

    def _client_rect(self, target, hwnd):
        area = self._get_backend().client_area(hwnd)
        if not area or area["width"] <= 0 or area["height"] <= 0:
            raise InputError("CLIENT_AREA_UNAVAILABLE", "无法确定目标在截图中的位置。")
        box = target["bounds"]
        x = (box["left"] + box["right"]) // 2 - area["left"]
        y = (box["top"] + box["bottom"]) // 2 - area["top"]
        if not (0 <= x < area["width"] and 0 <= y < area["height"]):
            raise InputError("ELEMENT_OFFSCREEN", "目标中心不在预览画面中，已停止。")
        left = max(0, box["left"] - area["left"])
        top = max(0, box["top"] - area["top"])
        right = min(area["width"], box["right"] - area["left"])
        bottom = min(area["height"], box["bottom"] - area["top"])
        return {"x": left / area["width"], "y": top / area["height"],
                "width": (right - left) / area["width"], "height": (bottom - top) / area["height"]}

    @staticmethod
    def _check_point_controls(action, elements, x, y):
        # A benign model-provided label must not hide a prohibited UIA target.
        for element in elements:
            bounds = element.get("bounds")
            if (not bounds or element.get("offscreen") or
                    not (bounds["left"] <= x < bounds["right"] and bounds["top"] <= y < bounds["bottom"])):
                continue
            ensure_actionable(element)
            decision = SafetyPolicy().evaluate(action, target=WindowsInputDriver._label(element))
            if element.get("is_password") or decision.prohibited:
                raise InputError("POLICY_PROHIBITED", "坐标位于禁止操作的控件内。")

    def plan(self, goal, frame, mode):
        self._pending_action = None
        plan = self._local_plan(goal, frame, mode)
        if mode == ExecutionMode.ACT and plan.steps:
            self._pending_action = plan.steps[0].action
        return plan

    def _local_plan(self, goal, frame, mode):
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
        # Runtime verifies approval and frame binding. Independently require an
        # exact match with this observation's one executable action, once only.
        with self._lock:
            pending, self._pending_action = self._pending_action, None
        if action != pending:
            return ActionResult(False, False, "动作不属于当前执行计划。", "POLICY_PROHIBITED")
        if action.type == ActionType.OPEN_APP:
            app = self.app_names.get(action.app)
            pinned = self.registered.get(action.app)
            allowed = app and not self.masked(app) and (not pinned or pinned.poll() is None)
        else:
            try:
                alias = self.authorize_window(self._window or {})
            except AppError as exc:
                return ActionResult(False, False, exc.message, exc.code)
            allowed = (
                (action.type == ActionType.TYPE_TEXT and (alias == "notepad" or alias in self.registered)
                 and not any(c in action.text for c in "\r\n\t"))
                or (action.type == ActionType.CLICK_ELEMENT
                    and any(e.get("id") == action.element_id and e.get("role") == "button" for e in self._snapshot))
                or action.type == ActionType.CLICK_AT
            )
        if not allowed:
            return ActionResult(False, False, "目标超出胶囊授权范围。", "POLICY_PROHIBITED")
        return super().execute(action, cancel_event)

    def _check_target(self, window, cancel_event):
        current = super()._check_target(window, cancel_event)
        if window.get("process") == "desktop-launch":
            return current
        try:
            alias = self.authorize_window(current)
        except AppError as exc:
            raise InputError(exc.code, exc.message) from exc
        if current.get("process", "").lower() != window.get("process", "").lower():
            raise InputError("TARGET_WINDOW_CHANGED", "前台进程已变化。")
        if window.get("process", "").lower() == "notepad.exe":
            title = window.get("title", "")
            # Notepad can mark unsaved edits after the first character.
            if current.get("title") not in (title, "*" + title, "● " + title):
                raise InputError("TARGET_WINDOW_CHANGED", "记事本文档已切换，已中止输入。")
        elif alias in self.registered and current.get("title") != window.get("title"):
            raise InputError("TARGET_WINDOW_CHANGED", "绑定窗口标题已变化。")
        return current

    def _resolve_target(self, element_id, snapshot):
        expected = self._unique_control(snapshot, element_id)
        fresh = self._fresh_elements()
        self._verify_frame(self._window or {}, fresh)
        if fresh.get("truncated"):
            raise InputError("ELEMENT_AMBIGUOUS", "复核时控件树不完整。")
        items = fresh.get("elements") or []
        item = locate_element(snapshot, items, element_id)
        target = self._unique_control(items, item["id"])
        if element_fingerprint(target) != element_fingerprint(expected):
            raise InputError("ELEMENT_CHANGED", "审批后控件的角色、名称或标识已变化。")
        if self._preview_rect and self._client_rect(target, self._window["hwnd"]) != self._preview_rect:
            raise InputError("ELEMENT_CHANGED", "目标已移出批准时的预览位置。")
        screen = fresh["screen"]
        return target, *click_point(target, screen["width"], screen["height"])

    def _click_at(self, action, window, screen, cancel_event):
        self._check_target(window, cancel_event)
        fresh = self._fresh_elements()
        self._verify_frame(window, fresh)
        if fresh.get("truncated") or any(e.get("is_password") for e in fresh["elements"]):
            raise InputError("POLICY_PROHIBITED", "窗口含密码字段或控件树不完整。")
        client = self._get_backend().client_area(window["hwnd"])
        x, y = coordinate_point(action.x, action.y, client, screen["width"], screen["height"])
        self._check_point_controls(action, fresh["elements"], x, y)
        return super()._click_at(action, window, screen, cancel_event)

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
        coords = ((action.get("x"), action.get("y")) if action.get("type") == ActionType.CLICK_AT
                  else (float(point[1]), float(point[2])) if point else None)
        if self.masked(frame.app):
            raise AppError("APP_NOT_ALLOWED", "隐私遮罩已阻止高亮。", status=403)
        if not coords and not action.get("element_id"):
            return
        target = next((e for e in frame.elements if e["id"] == action.get("element_id")), None)
        if not coords and (not target or target.get("is_password") or target.get("offscreen") or not target.get("enabled", True)):
            return
        backend = self._get_backend()
        window = frame.state["window"]
        screen = frame.state["screen"]
        try:
            anchor = backend.foreground()
            verify_foreground(window, anchor)
            self.authorize_window(anchor)
            if anchor.get("title") != window.get("title"):
                raise InputError("TARGET_WINDOW_CHANGED", "窗口标题已变化。")
            if coords:
                client = backend.client_area(window["hwnd"])
                px, py = coordinate_point(*coords, client, screen["width"], screen["height"])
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
                    self.authorize_window(now)
                    if now.get("rect") != box or now.get("title") != anchor.get("title") or self.masked(frame.app):
                        break
            except (AppError, InputError):
                pass
            finally:
                if not stop.is_set():
                    self.show_border(None)

        threading.Thread(target=monitor, daemon=True, name="handrail-guide").start()
