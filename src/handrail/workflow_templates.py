"""Workflow templates compiled from verified task trajectories.

借鉴 OpenAdapt（MIT）/ Skyvern（AGPL-3.0）「录制 → 编译 → 回放」的
产品原理自行实现，未复制任何竞品代码（Skyvern 代码因 AGPL 不可并入，
仅借原理）。回放不是免审批：模板步在回放时走同一 ControlPlane 管线，
策略重新分级、外部副作用仍逐次审批、硬禁止仍拦截。
"""

from __future__ import annotations

import re
from typing import Any

from .domain import MAX_TASK_STEPS, Action, AppError, isoformat, new_id

TEMPLATE_SCHEMA = "openhandrail.workflow-template/v1"
_VAR_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_PLACEHOLDER_RE = re.compile(r"\{\{([a-z][a-z0-9_]{0,31})\}\}")


def compile_template(task: dict[str, Any], name: str) -> dict[str, Any]:
    """Compile a completed, verified task into a parameterized template.

    Only done+verified steps are recorded (the receipt). ``type_text``
    payloads become variables (``text_1``…) with the original as default,
    so replay can substitute recipient/body text without re-planning.
    """
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise AppError("INVALID_WORKFLOW_NAME", "工作流名称必须是 1–80 字符。", status=422)
    if task.get("status") != "completed" or task.get("verification") != "verified":
        raise AppError(
            "WORKFLOW_NOT_VERIFIED",
            "只有已完成且验证通过的任务才能编译为工作流模板。",
            status=409,
        )
    steps: list[dict[str, Any]] = []
    variables: dict[str, dict[str, str]] = {}
    for step in task.get("plan", []):
        if step.get("state") != "done" or step.get("verification") != "verified":
            raise AppError(
                "WORKFLOW_NOT_VERIFIED",
                "任务包含未验证步骤，拒绝编译为工作流模板。",
                status=409,
            )
        action = Action.from_dict(step["action"]).normalized().to_dict()
        if action["type"] == "type_text":
            var = f"text_{len(variables) + 1}"
            variables[var] = {"default": action["text"], "label": step.get("title", var)}
            action["text"] = "{{" + var + "}}"
        steps.append({"title": step["title"], "action": action})
    if not steps or len(steps) > MAX_TASK_STEPS:
        raise AppError("WORKFLOW_EMPTY", "任务没有可编译的已验证步骤。", status=409)
    return {
        "schema": TEMPLATE_SCHEMA,
        "id": new_id("wf"),
        "name": name.strip(),
        "created_at": isoformat(),
        "source_task_id": task["id"],
        "source_goal": task["goal"],
        "driver_id": task["driver_id"],
        "variables": variables,
        "steps": steps,
        "receipt": {"verified_steps": len(steps), "verification": "verified"},
        "notice": "回放走同一策略/审批管线：外部副作用仍逐次审批，硬禁止仍拦截；模板不是免审批凭证。",
    }


def render_steps(template: dict[str, Any], params: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Substitute variables and re-validate every action from scratch."""
    params = params or {}
    if not isinstance(params, dict):
        raise AppError("INVALID_WORKFLOW_PARAMS", "params 必须是对象。", status=422)
    variables = template.get("variables", {})
    unknown = set(params) - set(variables)
    if unknown:
        raise AppError(
            "INVALID_WORKFLOW_PARAMS",
            f"未知变量：{', '.join(sorted(str(k) for k in unknown))}",
            status=422,
        )
    values: dict[str, str] = {}
    for var, spec in variables.items():
        if not _VAR_RE.fullmatch(var):
            raise AppError("WORKFLOW_CORRUPT", "模板变量名不合法。", status=422)
        value = params.get(var, spec.get("default", ""))
        if not isinstance(value, str) or not value:
            raise AppError("INVALID_WORKFLOW_PARAMS", f"变量 {var} 必须是非空文本。", status=422)
        values[var] = value
    rendered: list[dict[str, Any]] = []
    for step in template.get("steps", []):
        action = dict(step["action"])
        if action.get("type") == "type_text":
            text = _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), action["text"])
            if _PLACEHOLDER_RE.search(text):
                raise AppError("WORKFLOW_CORRUPT", "模板包含未声明的变量占位符。", status=422)
            action["text"] = text
        # Full re-validation: a tampered template cannot smuggle fields.
        rendered.append({"title": step["title"], "action": Action.from_dict(action).normalized().to_dict()})
    if not rendered or len(rendered) > MAX_TASK_STEPS:
        raise AppError("WORKFLOW_CORRUPT", "模板步骤数不合法。", status=422)
    return rendered
