import type {
  ExecutionMode,
  PolicyDecision,
  RiskLevel,
  StepState,
  TaskEvent,
  TaskStatus,
  VerificationStatus,
} from "./types";

export type Tone = "neutral" | "green" | "amber" | "red" | "blue" | "violet" | "slate" | "dark";

export const TERMINAL_STATUSES: readonly TaskStatus[] = ["completed", "failed", "stopped"];
export const ACTIVE_STATUSES: readonly TaskStatus[] = [
  "queued",
  "planning",
  "running",
  "waiting_approval",
  "paused",
];

export function isTerminal(status: TaskStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}

export function isActive(status: TaskStatus): boolean {
  return ACTIVE_STATUSES.includes(status);
}

export function statusLabel(status: TaskStatus): string {
  switch (status) {
    case "queued":
      return "排队中";
    case "planning":
      return "规划中";
    case "running":
      return "执行中";
    case "waiting_approval":
      return "等待审批";
    case "paused":
      return "已暂停";
    case "completed":
      return "已结束";
    case "failed":
      return "未完成";
    case "stopped":
      return "已停止";
  }
}

export function statusTone(status: TaskStatus): Tone {
  switch (status) {
    case "running":
    case "planning":
      return "green";
    case "waiting_approval":
      return "amber";
    case "paused":
      return "blue";
    case "queued":
      return "slate";
    case "completed":
      return "green";
    case "failed":
      return "red";
    case "stopped":
      return "slate";
  }
}

export function statusDetail(status: TaskStatus, verification: VerificationStatus): string {
  if (status === "failed") return "安全失败";
  if (status === "stopped") return "已停止";
  if (status === "completed") return verificationLabel(verification);
  return statusLabel(status);
}

export function riskLabel(risk: RiskLevel): string {
  switch (risk) {
    case "read_only":
      return "只读";
    case "reversible_write":
      return "可逆写入";
    case "external_side_effect":
      return "外部副作用";
    case "irreversible":
      return "不可逆 / 禁止";
  }
}

export function riskTone(risk: RiskLevel): Tone {
  switch (risk) {
    case "read_only":
      return "slate";
    case "reversible_write":
      return "blue";
    case "external_side_effect":
      return "amber";
    case "irreversible":
      return "red";
  }
}

export function decisionLabel(decision: PolicyDecision): string {
  switch (decision) {
    case "allow":
      return "允许";
    case "require_approval":
      return "需审批";
    case "prohibit":
      return "硬性禁止";
  }
}

export function decisionTone(decision: PolicyDecision): Tone {
  switch (decision) {
    case "allow":
      return "neutral";
    case "require_approval":
      return "amber";
    case "prohibit":
      return "red";
  }
}

export function verificationLabel(verification: VerificationStatus): string {
  switch (verification) {
    case "verified":
      return "状态已验证";
    case "unverified":
      return "未验证";
    case "dry_run":
      return "仅演练";
    case "guide_only":
      return "仅指导";
    case "not_applicable":
      return "不适用";
  }
}

export function verificationTone(verification: VerificationStatus): Tone {
  switch (verification) {
    case "verified":
      return "green";
    case "unverified":
      return "amber";
    case "dry_run":
      return "blue";
    case "guide_only":
      return "violet";
    case "not_applicable":
      return "slate";
  }
}

export function modeLabel(mode: ExecutionMode): string {
  switch (mode) {
    case "act":
      return "执行";
    case "dry_run":
      return "演练";
    case "guide":
      return "指导";
  }
}

export function modeDetail(mode: ExecutionMode): string {
  switch (mode) {
    case "act":
      return "按策略执行；高风险动作逐次审批。";
    case "dry_run":
      return "只生成计划，不执行任何动作。";
    case "guide":
      return "给出操作步骤，由你自己完成。";
  }
}

export function stepStateLabel(state: StepState): string {
  switch (state) {
    case "pending":
      return "待执行";
    case "planned":
      return "已演练";
    case "running":
      return "执行中";
    case "waiting_approval":
      return "等待审批";
    case "approved_once":
      return "已批准一次";
    case "done":
      return "已完成";
    case "failed":
      return "失败 / 被拦截";
    case "rejected":
      return "已拒绝";
    case "guide":
      return "指导步骤";
  }
}

export function stepStateTone(state: StepState): Tone {
  switch (state) {
    case "done":
      return "green";
    case "running":
      return "green";
    case "waiting_approval":
      return "amber";
    case "approved_once":
      return "amber";
    case "failed":
      return "red";
    case "rejected":
      return "red";
    case "planned":
      return "blue";
    case "guide":
      return "violet";
    case "pending":
      return "slate";
  }
}

export function formatTime(iso: string, withDate = false): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const options: Intl.DateTimeFormatOptions = withDate
    ? { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }
    : { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false };
  return new Intl.DateTimeFormat("zh-CN", options).format(date);
}

export function formatClock(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(safe / 60);
  const seconds = safe % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

export function shortId(id: string): string {
  if (id.length <= 14) return id;
  return `${id.slice(0, 7)}…${id.slice(-6)}`;
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "操作失败，请稍后重试。";
}

export function eventLabel(type: string): string {
  const labels: Record<string, string> = {
    "task.created": "任务已创建",
    "task.planning": "开始规划",
    "observation.captured": "观察环境",
    "observation.checked": "动作后复核",
    "observation.failed": "动作后复核失败",
    "checkpoint.saved": "记录检查点",
    "checkpoint.recovery_requested": "用户请求恢复",
    "checkpoint.invalidated": "已取消恢复资格",
    "plan.replanned": "已重新规划剩余步骤",
    "plan.created": "计划已生成",
    "policy.blocked": "策略已拦截",
    "task.started": "开始执行",
    "action.started": "执行动作",
    "task.revised": "已改口，原任务保持停止",
    "task.revision_started": "按新目标重新规划",
    "action.completed": "动作结果",
    "approval.required": "等待人工审批",
    "approval.resolved": "审批已处理",
    "task.paused": "任务已暂停",
    "task.resumed": "任务已继续",
    "task.stopped": "用户已停止",
    "task.completed": "任务结束",
    "task.failed": "任务安全失败",
  };
  return labels[type] ?? type;
}

function payloadText(value: unknown): string {
  return typeof value === "string" ? value : value === null || value === undefined ? "" : String(value);
}

export function eventDetail(event: TaskEvent): string {
  const p = event.payload;
  switch (event.type) {
    case "task.created":
      return [payloadText(p.mode), payloadText(p.provider_id), payloadText(p.goal_preview)]
        .filter(Boolean)
        .join(" · ");
    case "task.planning":
      return `${payloadText(p.provider_id)} → ${payloadText(p.driver_id)}`;
    case "observation.captured": {
      const count = payloadText(p.element_count);
      return `${payloadText(p.summary)}${count ? ` · ${count} 个控件` : ""}`;
    }
    case "checkpoint.saved":
      return `第 ${payloadText(p.next_step)} 步后 · ${payloadText(p.app)} · ${p.verified ? "已验证" : "含未验证步骤"}`;
    case "checkpoint.invalidated":
      return payloadText(p.reason);
    case "checkpoint.recovery_requested":
      return `保留前 ${payloadText(p.next_step)} 步，重新观察`;
    case "observation.checked":
      return `已检查目标 · ${payloadText(p.element_count)} 个控件`;
    case "observation.failed":
      return payloadText(p.error_code);
    case "plan.replanned":
    case "plan.created": {
      const count = payloadText(p.step_count);
      return [count ? `${count} 个步骤` : "", payloadText(p.summary)].filter(Boolean).join(" · ");
    }
    case "policy.blocked":
      return [payloadText(p.action_summary), payloadText(p.rule_id)].filter(Boolean).join(" · ");
    case "task.started":
      return `${payloadText(p.step_count)} 个步骤 · ${payloadText(p.mode)}`;
    case "task.revised":
      return payloadText(p.next_task_id);
    case "task.revision_started":
      return `承接 ${payloadText(p.verified_steps)} 个已验证步骤，审批重新确认`;
    case "action.started":
    case "action.completed":
      return [payloadText(p.action_summary) || payloadText(p.summary), payloadText(p.error_code)]
        .filter(Boolean)
        .join(" · ");
    case "approval.required":
      return payloadText(p.action_summary);
    case "approval.resolved": {
      const decision = payloadText(p.decision);
      const map: Record<string, string> = {
        approve_once: "批准一次",
        reject: "拒绝",
        expired: "已过期",
      };
      return `${map[decision] ?? decision} · 步骤 #${Number(p.step_seq) + 1}`;
    }
    case "task.completed":
      return [payloadText(p.verification), payloadText(p.result_summary)].filter(Boolean).join(" · ");
    case "task.failed":
      return [payloadText(p.error_code), payloadText(p.error_message)].filter(Boolean).join(" · ");
    case "task.stopped":
      return `步骤 #${Number(p.step_seq) + 1} 之后不再执行`;
    default:
      return "";
  }
}
