"""Small, deterministic Windows workflows. Never interpret text inside quotes."""
from __future__ import annotations

import re

from .domain import MAX_PLAN_STEPS, Action, AppError, Observation, Plan, PlanStep
from .drivers.windows_input import SYSTEM_APPS

NAMES = {"记事本": "notepad", "画图": "mspaint", "字符映射表": "charmap"}
COMMAND = re.compile(
    r"打开(记事本|画图|字符映射表|[a-z][a-z0-9_-]{0,31})"
    r"(?:[，, ]*(?:并)?(?:向[“「]([^”」\r\n\t]{1,80})[”」])?"
    r"(输入|点击)[：:]?[“「]([^”」\r\n\t]{1,2000})[”」])?"
)
SEPARATOR = re.compile(r"\s*[，,；;]?\s*(?:然后|再|接着)\s*")


def parse_workflow(goal: str, apps):
    """Validate all aliases and grammar before the first action."""
    steps = []
    opened = set()
    pos = 0
    while True:
        match = COMMAND.match(goal, pos)
        if not match:
            raise AppError("WORKFLOW_UNSUPPORTED", "请按“打开别名并输入「文本」”填写，用“然后”连接。", status=422)
        name, field, operation, value = match.groups()
        app = NAMES.get(name, name)
        if app not in apps:
            raise AppError("APP_NOT_ALLOWED", f"电脑尚未授权{name}。", status=403)
        if app in opened or (operation and app in {"mspaint", "charmap"}):
            raise AppError("WORKFLOW_UNSUPPORTED", "每个别名只能使用一次。画图、字符映射表仅允许启动。", status=422)
        opened.add(app)
        steps.append(("open_app", app, "", ""))
        if operation == "点击":
            if field or len(value) > 80 or match.end() != len(goal) or app in SYSTEM_APPS:
                raise AppError("WORKFLOW_UNSUPPORTED", "点击限自定义应用的最后一步，需提供唯一按钮名。", status=422)
            steps.append(("click_element", app, value, ""))
        elif operation:
            steps.append(("type_text", app, field or "", value))
        if len(steps) > MAX_PLAN_STEPS:
            raise AppError("STEP_BUDGET_EXCEEDED", "工作流超过步数上限。", status=422)
        if match.end() == len(goal):
            return steps
        separator = SEPARATOR.match(goal, match.end())
        if not separator:
            raise AppError("WORKFLOW_UNSUPPORTED", "请用“然后”或“再”连接多个步骤。", status=422)
        pos = separator.end()


def plan_windows(goal: str, frame: Observation) -> Plan:
    state = frame.state or {}
    steps = parse_workflow(goal.strip(), state.get("available_apps", []))
    done = state.get("progress", {}).get("completed", [])
    index = len(done)
    if index >= len(steps):
        raise AppError("WORKFLOW_CHANGED", "执行进度不匹配。", status=409)
    for part, (kind, app, _, text) in zip(done, steps):
        action = part["action"]
        if (action["type"] != kind or (action.get("app") or action.get("text")) != (text or app)
                or part["verification"] != "verified"):
            raise AppError("WORKFLOW_CHANGED", "动作历史不匹配，拒绝继续。", status=409)
    kind, app, field, text = steps[index]
    name = next((name for name, alias in NAMES.items() if alias == app), app)
    process = state.get("app_names", SYSTEM_APPS).get(app)
    if kind == "open_app":
        title = "打开" + name
        if app not in SYSTEM_APPS:
            title += " · " + str(process)
        action = Action.from_dict({"type": kind, "app": app})
    else:
        roles = {"button"} if kind == "click_element" else {"edit", "document"}
        targets = [e for e in frame.elements if e.get("role") in roles
                   and not e.get("is_password") and e.get("enabled", True) and not e.get("offscreen")
                   and (not field or field in (e.get("name"), e.get("automation_id")))]
        if frame.app.lower() != process or len(targets) != 1 or state.get("truncated"):
            raise AppError("ELEMENT_AMBIGUOUS", "未找到唯一可用的目标控件，已停止。", status=409)
        title = name + " · " + ("输入文本" if text else "点击按钮")
        data = {"type": kind, "element_id": targets[0]["id"], "label": field or "编辑区"}
        if text:
            data["text"] = text
        action = Action.from_dict(data)
    return Plan(title, (PlanStep(title, action),), replan=index + 1 < len(steps))
