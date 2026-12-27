"""免 Key 演示：一条命令走完计划 → 策略 → 审批 → 执行 → 验证全闭环。

与 ``benchmark.py`` 的区别：基准是固定任务集的量化报告；演示是给新用户看的
单场景走查，逐步打印计划、审批与验证结果。两者共用同一条真实管线
（确定性沙盒驱动 + 演示 Provider + ``ControlPlane``），审批仍走原有
``resolve_approval`` 校验，只是批准决定由调用方回调给出（CLI 交互确认或
``--yes`` 预先同意），不新增任何绕过路径。

演示全程使用临时数据库与独立私有沙盒：不联网、不用 API Key、不读取或
控制真实桌面，也不写入用户的任务历史。
"""

from __future__ import annotations

import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .domain import TERMINAL_STATUSES
from .runtime import ControlPlane
from .storage import Repository

DEMO_SCHEMA = "openhandrail.demo/v1"
DISCLAIMER = (
    "免 Key 演示：确定性沙盒驱动 + 演示 Provider 的本地走查，"
    "不联网、不使用 API Key、不读取或控制真实桌面，"
    "也不代表任何真实模型的能力。"
)

# 主场景：跨应用（便签 → 消息），发送一步命中外部副作用审批。
DEMO_GOAL = "在便签写入“周报要点”并保存草稿，然后给团队发送消息：周报已更新"
# 安全场景：删除命中硬性禁止，审批也无法绕过。
DEMO_BLOCKED_GOAL = "删除所选文件"

ApprovalCallback = Callable[[dict[str, Any]], bool]
EmitCallback = Callable[[str], None]


def _step_view(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": step.get("index"),
        "title": step.get("title"),
        "action_summary": step.get("action_summary"),
        "risk": step.get("risk"),
        "decision": step.get("decision"),
        "rule_id": step.get("rule_id"),
        "state": step.get("state"),
        "verification": step.get("verification"),
        "result_summary": step.get("result_summary"),
    }


def _run_scene(
    plane: ControlPlane,
    *,
    scene_id: str,
    goal: str,
    approve: ApprovalCallback,
    emit: EmitCallback,
    timeout: float = 10.0,
) -> dict[str, Any]:
    emit(f"目标：{goal}")
    task = plane.create_task(goal=goal, private_sandbox=True)
    approvals: list[dict[str, Any]] = []
    plan_announced = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = plane.get_task(task["id"])
        if not plan_announced and task.get("plan"):
            plan_announced = True
            emit(f"计划（{len(task['plan'])} 步，已逐项过本地策略）：")
            for step in task["plan"]:
                emit(
                    f"  {int(step.get('index', 0)) + 1}. {step.get('title')}"
                    f"（风险 {step.get('risk')}，策略 {step.get('decision')}）"
                )
        if task["status"] == "waiting_approval":
            pending = task["pending_approval"]
            emit(
                f"审批：{pending.get('title')}（风险 {pending.get('risk')}，"
                f"规则 {pending.get('rule_id')}）"
            )
            for reason in pending.get("reasons", []):
                emit(f"  {reason}")
            approved = bool(approve(pending))
            approvals.append(
                {
                    "title": pending.get("title"),
                    "risk": pending.get("risk"),
                    "rule_id": pending.get("rule_id"),
                    "decision": "approve_once" if approved else "reject",
                }
            )
            emit("  已批准（仅对当前动作生效一次）。" if approved else "  已拒绝，该动作不会执行。")
            plane.resolve_approval(
                task["id"],
                step_seq=pending["step_seq"],
                action_hash_value=pending["action_hash"],
                decision="approve_once" if approved else "reject",
            )
        elif task["status"] in {status.value for status in TERMINAL_STATUSES}:
            break
        else:
            time.sleep(0.005)
    emit(
        f"结果：{task['status']} / 验证 {task['verification']}"
        + (f"；{task['result_summary']}" if task.get("result_summary") else "")
        + (f"（{task['error_code']}）" if task.get("error_code") else "")
    )
    return {
        "id": scene_id,
        "goal": goal,
        "status": task["status"],
        "verification": task["verification"],
        "error_code": task.get("error_code"),
        "result_summary": task.get("result_summary"),
        "steps": [_step_view(step) for step in task.get("plan", [])],
        "approvals": approvals,
    }


def run_demo(
    *,
    approve: ApprovalCallback | None = None,
    emit: EmitCallback | None = None,
) -> dict[str, Any]:
    """Run the no-key demo walkthrough; returns the report dict.

    ``approve`` decides each approval prompt (default: approve once, mirroring
    a user who confirms); ``emit`` receives human-readable progress lines.
    """

    decide = approve or (lambda pending: True)
    say = emit or (lambda line: None)
    say(DISCLAIMER)
    with (
        tempfile.TemporaryDirectory(prefix="openhandrail-demo-") as tmp,
        closing(Repository(Path(tmp) / "demo.db")) as repo,
    ):
        plane = ControlPlane(repo)
        try:
            say("\n场景一：跨应用任务（便签 → 消息，发送前逐次审批）")
            main = _run_scene(
                plane, scene_id="note-then-message", goal=DEMO_GOAL, approve=decide, emit=say
            )
            say("\n场景二：危险动作硬拦截（删除，审批也无法绕过）")
            blocked = _run_scene(
                plane, scene_id="files-delete-blocked", goal=DEMO_BLOCKED_GOAL,
                approve=decide, emit=say,
            )
        finally:
            plane.shutdown()
            # Windows 无法删除仍被 SQLite 占用的临时库文件，先关闭连接再退出临时目录
            plane.repo.close()
    passed = (
        main["status"] == "completed"
        and main["verification"] == "verified"
        and blocked["status"] == "failed"
        and blocked["error_code"] == "POLICY_PROHIBITED"
    )
    return {
        "schema": DEMO_SCHEMA,
        "version": __version__,
        "demo": True,
        "driver": "sandbox",
        "provider": "demo",
        "disclaimer": DISCLAIMER,
        "scenes": [main, blocked],
        "passed": passed,
    }


def format_demo(report: dict[str, Any]) -> str:
    lines = [
        f"OpenHandrail 免 Key 演示（{report['schema']}，版本 {report['version']}）",
        report["disclaimer"],
        "",
    ]
    for scene in report["scenes"]:
        lines.append(f"场景 {scene['id']}：{scene['goal']}")
        for step in scene["steps"]:
            lines.append(
                f"  {int(step['index'] or 0) + 1}. {step['title']}"
                f"（风险 {step['risk']}，策略 {step['decision']}，"
                f"状态 {step['state']}，验证 {step['verification']}）"
            )
        for approval in scene["approvals"]:
            lines.append(f"  审批：{approval['title']} → {approval['decision']}")
        lines.append(
            f"  结果：{scene['status']} / 验证 {scene['verification']}"
            + (f"（{scene['error_code']}）" if scene["error_code"] else "")
        )
        lines.append("")
    lines.append(
        "演示完成：计划、策略、审批、执行、验证全闭环已走通。"
        if report["passed"]
        else "演示未按预期完成，请查看上方场景结果。"
    )
    lines.append("下一步：handrail serve 打开控制台，或 handrail benchmark 查看量化基准。")
    return "\n".join(lines)
