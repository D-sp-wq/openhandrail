"""Checkpoint metadata and plan-segment invariants. No raw frames or readback text."""
from __future__ import annotations

from dataclasses import replace

from .domain import (
    MAX_PLAN_STEPS, MAX_TASK_STEPS, Action, ActionType, AppError, Observation, Plan, canonical_json,
    isoformat, sha256_hex,
)


def frame_digest(frame: Observation) -> str:
    # Recovery is deliberately stricter than input targeting. Even a changed
    # title, app state or control layout requires a new user task.
    return sha256_hex(canonical_json(frame.to_untrusted_dict()))


def prefix_digest(task: dict) -> str:
    return sha256_hex(canonical_json({
        "id": task["id"], "goal": task["goal"], "mode": task["mode"],
        "driver": task["driver_id"], "provider": task["provider_id"],
        **({"revision": task["revision"]} if task.get("revision") else {}),
        "completed": task["plan"][:task["current_step"]],
    }))


def capture(task: dict, frame: Observation) -> dict:
    done = task["plan"][:task["current_step"]]
    verified_steps = sum(1 for s in done if s["state"] == "done" and s["verification"] == "verified")
    return {
        "next_step": len(done),
        "segment_index": len(done) // MAX_PLAN_STEPS,
        "completed_steps": len(done),
        "verified_steps": verified_steps,
        "remaining_step_budget": MAX_TASK_STEPS - len(done) - len(task.get("revision", {}).get("verified_steps", [])),
        "remaining_goal": task["goal"],
        "observed_at": isoformat(),
        "app": frame.app,
        "verified": verified_steps == len(done),
        "frame_digest": frame_digest(frame),
        "prefix_digest": prefix_digest(task),
    }


def with_progress(frame: Observation, completed: list[dict], prior: list[dict] | None = None) -> Observation:
    progress = {
        "completed": [{"step_seq": s["index"], "action": s["action"], "verification": s["verification"]}
                      for s in completed],
        "remaining_steps": MAX_TASK_STEPS - len(completed),
        "segment_step_limit": MAX_PLAN_STEPS,
    }
    if prior:
        progress["prior_verified"] = [s["action"] for s in prior]
        progress["remaining_steps"] -= len(prior)
    return replace(frame, state={**(frame.state or {}), "progress": progress})


def validate_segment(plan: Plan, completed: list[dict], app: str, *, visual_alias: str | None = None) -> None:
    if len(completed) + len(plan.steps) > MAX_TASK_STEPS:
        raise AppError("STEP_BUDGET_EXCEEDED", "重规划超过任务的总步数上限。")
    if not completed:
        return
    if not plan.steps:
        raise AppError("REPLAN_EMPTY", "重规划没有给出后续动作，未确认任务完成。")
    for item in plan.steps:
        action = item.action.normalized()
        for step in completed:
            old = Action.from_dict(step["action"]).normalized()
            if old.type != action.type or action.type == ActionType.WAIT:
                continue
            if (visual_alias and step.get("source_alias") and step["rule_id"] == "approval.capsule_vision"
                    and step["verification"] == "verified"):
                # A visual round has a fresh observation and a fresh approval.
                # Aliases distinguish pinned windows of the same executable.
                if action.type == ActionType.OPEN_APP:
                    if old.app != action.app:
                        continue
                elif step["source_alias"] != visual_alias:
                    continue
                elif action.type in (ActionType.TYPE_TEXT, ActionType.CLICK_ELEMENT):
                    # UIA IDs are assigned on each read. A renumbered control
                    # alone must not let the planner replay a previous effect.
                    if old.element_id != action.element_id and old.label != action.label:
                        continue
            # Labels are model-controlled. Comparing them would let a renamed
            # step repeat a launch or a write. Never replay an external effect.
            same = (old.app == action.app if action.type == ActionType.OPEN_APP else
                    step["source_app"] == app and (
                        (action.type == ActionType.TYPE_TEXT and old.text == action.text)
                        or (action.type == ActionType.CLICK_ELEMENT and old.element_id == action.element_id)
                        or (action.type == ActionType.PRESS_KEY and old.key == action.key)
                        or (action.type == ActionType.CLICK_AT and old.x == action.x and old.y == action.y)))
            distinct = ((step["rule_id"] in {"approval.mobile_desktop", "approval.registered_app", "approval.capsule_launch"}
                         and (action.type == ActionType.OPEN_APP or
                              (action.type == ActionType.TYPE_TEXT and step["source_app"] != app)))
                        or (action.type == ActionType.CLICK_AT and not same))
            if same or (step["decision"] == "require_approval" and not distinct):
                raise AppError("REPLAN_REPLAY", "后续计划可能重复已执行动作，已拒绝执行。")


def verify_observed_target(frame: Observation, action: Action, previous_app: str) -> None:
    if action.type == ActionType.OPEN_APP:
        # windows-input verifies the exact launched child PID and HWND itself.
        if frame.driver_id != "windows-input" and frame.app != action.app:
            raise AppError("TARGET_WINDOW_CHANGED", "启动后观察到的应用与计划不符。")
    elif frame.app != previous_app and not (
        frame.driver_id == "sandbox" and action.type == ActionType.PRESS_KEY and action.key == "ESC"
        and frame.app == "home"
    ):
        raise AppError("TARGET_WINDOW_CHANGED", "动作后的目标应用发生变化。")
    if action.element_id and frame.driver_id == "sandbox":
        target = next((e for e in frame.elements if e["id"] == action.element_id), None)
        if not target:
            raise AppError("ELEMENT_CHANGED", "操作后的目标控件已消失。")
        if target.get("enabled") is False or target.get("offscreen"):
            raise AppError("ELEMENT_DISABLED" if target.get("enabled") is False else "ELEMENT_OFFSCREEN",
                           "操作后的控件不可用。")
