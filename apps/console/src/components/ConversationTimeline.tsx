import { useState, type ReactNode } from "react";
import {
  CircleCheck,
  Eye,
  ListChecks,
  LoaderCircle,
  MessageSquareText,
  Play,
  SendHorizonal,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import type { Task, TaskEvent } from "../types";
import {
  eventDetail,
  formatTime,
  isTerminal,
  verificationLabel,
  verificationTone,
} from "../format";
import { Badge } from "./Badge";
import { Button } from "./Button";

/**
 * 对话式任务流（ADR 0017）：把既有任务/事件渲染成「边聊边干活」的时间线。
 * 纯展示层——复用现有 API 与审计事件，不新增执行路径，不改变审批与
 * 安全语义；审批卡仍是原 ApprovalCard，只是内嵌进对话流。真语音对话
 * 不在本轮：离线语音仍是接口（见 voice.py），此处为文字对话。
 */

export type ConversationPhase =
  | "user"
  | "observe"
  | "plan"
  | "approval"
  | "execute"
  | "verify"
  | "receipt"
  | "notice";

export interface ConversationEntry {
  key: string;
  phase: ConversationPhase;
  title: string;
  detail: string;
  timestamp: string | null;
}

const PHASE_LABEL: Record<ConversationPhase, string> = {
  user: "你",
  observe: "观察",
  plan: "规划",
  approval: "审批",
  execute: "执行",
  verify: "复核",
  receipt: "结果回执",
  notice: "状态",
};

const EVENT_PHASE: Record<string, { phase: ConversationPhase; title: string }> = {
  "observation.captured": { phase: "observe", title: "我先看一下当前环境" },
  "task.planning": { phase: "plan", title: "正在规划怎么做" },
  "plan.created": { phase: "plan", title: "计划好了" },
  "plan.replanned": { phase: "plan", title: "剩余步骤已重新规划" },
  "task.started": { phase: "execute", title: "开始执行" },
  "action.started": { phase: "execute", title: "执行一步" },
  "action.completed": { phase: "execute", title: "这一步有结果了" },
  "observation.checked": { phase: "verify", title: "动作后复核" },
  "observation.failed": { phase: "verify", title: "复核未通过" },
  "approval.required": { phase: "approval", title: "这一步需要你批准" },
  "approval.resolved": { phase: "approval", title: "审批已处理" },
  "policy.blocked": { phase: "notice", title: "这一步被安全策略拦截" },
  "task.paused": { phase: "notice", title: "任务已暂停" },
  "task.resumed": { phase: "notice", title: "任务继续" },
  "checkpoint.saved": { phase: "notice", title: "已记录检查点" },
};

/** 由任务与审计事件构建对话条目（纯函数，便于测试）。 */
export function buildConversationEntries(task: Task, events: TaskEvent[]): ConversationEntry[] {
  const entries: ConversationEntry[] = [
    {
      key: "user-goal",
      phase: "user",
      title: task.goal,
      detail: "",
      timestamp: task.created_at,
    },
  ];
  for (const event of events) {
    if (event.type === "task.created") continue; // 已由用户消息呈现
    if (event.type === "task.completed" || event.type === "task.failed" || event.type === "task.stopped") {
      continue; // 终局统一由结果回执呈现（带验证状态）
    }
    const mapped = EVENT_PHASE[event.type];
    if (!mapped) continue;
    entries.push({
      key: `event-${event.seq}`,
      phase: mapped.phase,
      title: mapped.title,
      detail: eventDetail(event),
      timestamp: event.timestamp,
    });
  }
  if (isTerminal(task.status)) {
    const title =
      task.status === "completed"
        ? task.verification === "verified"
          ? "做完了，并通过环境状态验证"
          : "任务结束，结果见验证状态"
        : task.status === "failed"
          ? "没能完成，已安全停下"
          : "已按你的要求停止";
    entries.push({
      key: "receipt",
      phase: "receipt",
      title,
      detail: task.result_summary || task.error_message || "",
      timestamp: task.updated_at,
    });
  } else if (task.status === "waiting_approval") {
    entries.push({
      key: "waiting-approval",
      phase: "approval",
      title: "等你批准后我再继续",
      detail: task.pending_approval?.action_summary ?? "",
      timestamp: task.pending_approval?.requested_at ?? task.updated_at,
    });
  }
  return entries;
}

/** 多轮追问：引用上一任务目标与结果，拼成新任务目标（截断防超限）。 */
export function composeFollowUpGoal(task: Task, followUp: string): string {
  const context = [
    `上一任务：「${task.goal.slice(0, 300)}」`,
    task.result_summary ? `上一任务结果：${task.result_summary.slice(0, 300)}` : "",
    `验证状态：${verificationLabel(task.verification)}`,
  ]
    .filter(Boolean)
    .join("；");
  return `基于上一任务继续。${context}。新的要求：${followUp.trim()}`.slice(0, 2000);
}

function PhaseIcon({ phase }: { phase: ConversationPhase }) {
  const cls = "size-4";
  switch (phase) {
    case "user":
      return <MessageSquareText className={cls} aria-hidden="true" />;
    case "observe":
      return <Eye className={cls} aria-hidden="true" />;
    case "plan":
      return <ListChecks className={cls} aria-hidden="true" />;
    case "approval":
      return <ShieldAlert className={cls} aria-hidden="true" />;
    case "execute":
      return <Play className={cls} aria-hidden="true" />;
    case "verify":
      return <ShieldCheck className={cls} aria-hidden="true" />;
    case "receipt":
      return <CircleCheck className={cls} aria-hidden="true" />;
    default:
      return <TriangleAlert className={cls} aria-hidden="true" />;
  }
}

interface ConversationTimelineProps {
  task: Task;
  events: TaskEvent[];
  /** 内嵌的审批卡（原 ApprovalCard），等待审批时渲染在对话流末尾。 */
  approvalSlot?: ReactNode;
  /** 多轮追问：以引用上一任务上下文的新目标创建任务。 */
  onFollowUp?: (goal: string) => void;
  followUpBusy?: boolean;
  compact?: boolean;
}

export function ConversationTimeline({
  task,
  events,
  approvalSlot,
  onFollowUp,
  followUpBusy = false,
  compact = false,
}: ConversationTimelineProps) {
  const entries = buildConversationEntries(task, events);
  const [draft, setDraft] = useState("");
  const showFollowUp = Boolean(onFollowUp) && isTerminal(task.status);

  const submitFollowUp = () => {
    if (!draft.trim() || followUpBusy || !onFollowUp) return;
    onFollowUp(composeFollowUpGoal(task, draft));
    setDraft("");
  };

  return (
    <section
      aria-label="对话时间线"
      className="rounded-[1.75rem] border border-ink-950/10 bg-paper-50/95 p-5 shadow-card sm:p-7"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-bold tracking-tight text-ink-950">对话</h2>
        <span className="text-xs text-ink-500">边聊边干活 · 审批与验证不打折</span>
      </div>

      <ol className="mt-4 space-y-3">
        {entries.map((entry) => {
          const isUser = entry.phase === "user";
          return (
            <li key={entry.key} className={`flex gap-3 ${isUser ? "flex-row-reverse" : ""}`}>
              <span
                className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full border ${
                  isUser
                    ? "border-ink-950 bg-ink-950 text-paper-50"
                    : entry.phase === "approval"
                      ? "border-signal-500/40 bg-signal-50 text-signal-700"
                      : entry.phase === "receipt"
                        ? "border-rail-500/30 bg-rail-50 text-rail-700"
                        : "border-ink-950/12 bg-white text-ink-600"
                }`}
              >
                <PhaseIcon phase={entry.phase} />
              </span>
              <div
                className={`min-w-0 max-w-[85%] rounded-2xl border px-4 py-3 ${
                  isUser
                    ? "border-ink-950 bg-ink-950 text-paper-50"
                    : "border-ink-950/10 bg-white/85 text-ink-900"
                }`}
              >
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span
                    className={`text-[11px] font-bold uppercase tracking-[0.14em] ${
                      isUser ? "text-paper-200/70" : "text-rail-700"
                    }`}
                  >
                    {PHASE_LABEL[entry.phase]}
                  </span>
                  {entry.timestamp ? (
                    <time
                      className={`font-mono text-[10px] ${isUser ? "text-paper-200/60" : "text-ink-500"}`}
                      dateTime={entry.timestamp}
                    >
                      {formatTime(entry.timestamp)}
                    </time>
                  ) : null}
                  {entry.phase === "receipt" ? (
                    <Badge tone={verificationTone(task.verification)}>
                      验证状态：{verificationLabel(task.verification)}
                    </Badge>
                  ) : null}
                </div>
                <p className="mt-1 break-words text-sm font-semibold leading-6">{entry.title}</p>
                {entry.detail && entry.detail !== entry.title ? (
                  <p
                    className={`mt-0.5 break-words text-sm leading-6 ${
                      isUser ? "text-paper-200/85" : "text-ink-600"
                    }`}
                  >
                    {entry.detail}
                  </p>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>

      {!isTerminal(task.status) && task.status !== "waiting_approval" && !compact ? (
        <p className="mt-3 flex items-center gap-2 text-xs text-ink-500" role="status">
          <LoaderCircle className="size-3.5 animate-spin text-rail-600" aria-hidden="true" />
          正在处理，状态会实时播报在这里。
        </p>
      ) : null}

      {approvalSlot ? <div className="mt-4">{approvalSlot}</div> : null}

      {showFollowUp ? (
        <div className="mt-4 border-t border-ink-950/8 pt-4">
          <label htmlFor={`follow-up-${task.id}`} className="text-xs font-semibold text-ink-700">
            基于这个任务继续聊（新任务会引用上面的目标与结果）
          </label>
          <div className="mt-2 flex gap-2">
            <input
              id={`follow-up-${task.id}`}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") submitFollowUp();
              }}
              placeholder="例如：把结果再整理成三行发给团队"
              className="h-11 min-w-0 flex-1 rounded-xl border border-ink-950/15 bg-white px-3.5 text-sm text-ink-950 placeholder:text-ink-400 focus:border-rail-500/50 focus:outline-none"
            />
            <Button
              variant="primary"
              size="md"
              disabled={!draft.trim() || followUpBusy}
              onClick={submitFollowUp}
            >
              <SendHorizonal className="size-4" aria-hidden="true" />
              {followUpBusy ? "发送中…" : "继续"}
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
