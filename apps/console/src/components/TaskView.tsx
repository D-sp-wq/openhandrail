import {
  ChevronDown,
  ChevronRight,
  Circle,
  CircleAlert,
  CircleCheck,
  CircleX,
  Clock3,
  Download,
  Eye,
  FileJson,
  History,
  Info,
  ListChecks,
  LoaderCircle,
  Pause,
  Play,
  ShieldAlert,
  ShieldCheck,
  Square,
  TriangleAlert,
} from "lucide-react";
import type { ReactNode } from "react";
import type { PlanStep, StepState, Task, TaskEvent } from "../types";
import { api } from "../api";
import {
  decisionLabel,
  decisionTone,
  eventDetail,
  eventLabel,
  formatTime,
  isActive,
  isTerminal,
  modeDetail,
  modeLabel,
  riskLabel,
  riskTone,
  shortId,
  stepStateLabel,
  stepStateTone,
  verificationLabel,
  verificationTone,
} from "../format";
import { ApprovalCard } from "./ApprovalCard";
import { Badge } from "./Badge";
import { ConversationTimeline } from "./ConversationTimeline";
import { Button } from "./Button";

interface TaskViewProps {
  task: Task;
  events: TaskEvent[];
  driverName: string;
  busyAction: string | null;
  actionError: string | null;
  onControl: (command: "pause" | "resume" | "stop" | "recover") => void;
  onResolve: (decision: "approve_once" | "reject") => void;
  onFollowUp?: (goal: string) => void;
  followUpBusy?: boolean;
}

interface ResultBanner {
  tone: "green" | "amber" | "red" | "slate" | "blue" | "violet";
  title: string;
  detail: string;
  code: string | null;
}

const bannerClasses: Record<ResultBanner["tone"], string> = {
  green: "border-rail-500/25 bg-rail-50 text-rail-700",
  amber: "border-signal-500/30 bg-signal-50 text-signal-700",
  red: "border-danger-500/30 bg-danger-50 text-danger-700",
  slate: "border-ink-950/12 bg-paper-200/70 text-ink-700",
  blue: "border-sky-600/25 bg-sky-50 text-sky-700",
  violet: "border-violet-600/25 bg-violet-50 text-violet-700",
};

const stepIconTone: Record<StepState, string> = {
  pending: "border-ink-950/15 bg-paper-50 text-ink-500",
  planned: "border-sky-600/25 bg-sky-50 text-sky-700",
  running: "border-rail-500/35 bg-rail-50 text-rail-700",
  waiting_approval: "border-signal-500/40 bg-signal-50 text-signal-700",
  approved_once: "border-signal-500/40 bg-signal-50 text-signal-700",
  done: "border-rail-500/30 bg-rail-50 text-rail-700",
  failed: "border-danger-500/35 bg-danger-50 text-danger-700",
  rejected: "border-danger-500/35 bg-danger-50 text-danger-700",
  guide: "border-violet-600/30 bg-violet-50 text-violet-700",
};

const stepCardTone: Record<StepState, string> = {
  pending: "border-ink-950/10 bg-white/60",
  planned: "border-sky-600/20 bg-white/80",
  running: "border-rail-500/35 bg-white shadow-[0_16px_36px_-28px_rgba(31,122,112,0.6)]",
  waiting_approval: "border-signal-500/35 bg-white shadow-[0_16px_36px_-28px_rgba(197,106,22,0.55)]",
  approved_once: "border-signal-500/35 bg-white",
  done: "border-rail-500/20 bg-white/85",
  failed: "border-danger-500/25 bg-danger-50/35",
  rejected: "border-danger-500/25 bg-danger-50/35",
  guide: "border-violet-600/20 bg-white/80",
};

function resultBanner(task: Task): ResultBanner | null {
  if (!isTerminal(task.status)) return null;
  if (task.status === "failed") {
    return {
      tone: "red",
      title: "任务安全失败，未继续执行",
      detail: task.result_summary || task.error_message || "任务未能完成。",
      code: task.error_code,
    };
  }
  if (task.status === "stopped") {
    return {
      tone: "slate",
      title: "任务已停止",
      detail: task.result_summary || "后续动作与等待中的审批已取消。",
      code: null,
    };
  }
  switch (task.verification) {
    case "verified":
      return {
        tone: "green",
        title: "已执行，并通过环境状态验证",
        detail: task.result_summary || "全部动作均已执行并由执行环境复核。",
        code: null,
      };
    case "dry_run":
      return {
        tone: "blue",
        title: "演练完成，没有执行任何动作",
        detail: task.result_summary || "仅生成计划预览，桌面状态未被修改。",
        code: null,
      };
    case "guide_only":
      return {
        tone: "violet",
        title: "指导步骤已生成，没有执行任何动作",
        detail: task.result_summary || "请按计划步骤由你本人操作。",
        code: null,
      };
    case "unverified":
      return {
        tone: "amber",
        title: "任务已结束，但结果未通过状态验证",
        detail: task.result_summary || "未验证的动作不会被报告为已验证完成。",
        code: null,
      };
    default:
      return {
        tone: "slate",
        title: "任务已结束",
        detail: task.result_summary || "未提供额外结果说明。",
        code: null,
      };
  }
}

function StepStateIcon({ state, verification }: { state: StepState; verification: PlanStep["verification"] }) {
  if (state === "running") {
    return <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />;
  }
  if (state === "pending") return <Circle className="size-4" aria-hidden="true" />;
  if (state === "planned") return <Eye className="size-4" aria-hidden="true" />;
  if (state === "waiting_approval" || state === "approved_once") {
    return <ShieldAlert className="size-4" aria-hidden="true" />;
  }
  if (state === "guide") return <ListChecks className="size-4" aria-hidden="true" />;
  if (state === "failed" || state === "rejected") return <CircleX className="size-4" aria-hidden="true" />;
  if (state === "done") {
    return verification === "verified" ? (
      <CircleCheck className="size-4" aria-hidden="true" />
    ) : (
      <TriangleAlert className="size-4" aria-hidden="true" />
    );
  }
  return <Circle className="size-4" aria-hidden="true" />;
}

function eventDotClass(type: string): string {
  if (type === "task.failed" || type === "policy.blocked") return "bg-danger-500";
  if (type === "approval.required" || type === "approval.resolved") return "bg-signal-500";
  if (type === "task.completed" || type === "action.completed") return "bg-rail-500";
  if (type === "task.stopped" || type === "task.paused") return "bg-ink-500";
  return "bg-ink-200";
}

function ContextRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-ink-950/8 py-2.5 last:border-b-0">
      <dt className="shrink-0 text-xs text-ink-500">{label}</dt>
      <dd className="min-w-0 break-words text-right text-xs font-semibold text-ink-900">{children}</dd>
    </div>
  );
}

export function TaskView({
  task,
  events,
  driverName,
  busyAction,
  actionError,
  onControl,
  onResolve,
  onFollowUp,
  followUpBusy,
}: TaskViewProps) {
  const banner = resultBanner(task);
  const active = isActive(task.status);
  const canPause = task.status === "planning" || task.status === "running";
  const canResume = task.status === "paused";
  const canStop = active;
  const controlsBusy = busyAction === "pause" || busyAction === "resume" || busyAction === "stop";
  const approval = task.status === "waiting_approval" ? task.pending_approval : null;
  const approvalBusy = busyAction === "approve" || busyAction === "reject";

  const controlError = actionError && !approval ? actionError : null;

  return (
    <div className="mx-auto w-full max-w-[1200px] px-4 pb-16 pt-5 sm:px-6 lg:px-10 lg:pt-8">
      <div className="animate-rise space-y-5">
        <header className="rounded-[1.75rem] border border-ink-950/10 bg-paper-50/95 p-5 shadow-card sm:p-7">
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-ink-500">
            <span>任务工作台</span>
            <ChevronRight className="size-3.5" aria-hidden="true" />
            <code className="text-ink-700">{shortId(task.id)}</code>
          </div>

          <div className="mt-4 grid gap-6 xl:grid-cols-[minmax(0,1fr)_auto] xl:items-start">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="dark">{modeLabel(task.mode)}模式</Badge>
                {task.status === "waiting_approval" ? (
                  <Badge tone="amber" dot className="animate-pulse-soft">
                    人工把关中
                  </Badge>
                ) : null}
                {task.status === "queued" || task.status === "planning" || task.status === "running" ? (
                  <Badge tone="green" dot>
                    任务进行中
                  </Badge>
                ) : null}
                <Badge tone={verificationTone(task.verification)}>
                  {verificationLabel(task.verification)}
                </Badge>
              </div>
              <h1 className="mt-4 break-words text-balance text-2xl font-black leading-snug tracking-[-0.025em] text-ink-950 sm:text-[2rem]">
                {task.goal}
              </h1>
              <p className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-500">
                <span className="inline-flex items-center gap-1.5">
                  <Clock3 className="size-3.5" aria-hidden="true" />
                  创建 {formatTime(task.created_at, true)}
                </span>
                <span>更新 {formatTime(task.updated_at, true)}</span>
                <span className="font-mono">{task.provider_label}</span>
                <span className="font-mono">v{task.version}</span>
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2 xl:justify-end">
              {canPause ? (
                <Button
                  variant="secondary"
                  size="md"
                  disabled={controlsBusy}
                  onClick={() => onControl("pause")}
                >
                  <Pause className="size-4" aria-hidden="true" />
                  {busyAction === "pause" ? "暂停中…" : "暂停"}
                </Button>
              ) : null}
              {canResume ? (
                <Button
                  variant="primary"
                  size="md"
                  disabled={controlsBusy}
                  onClick={() => onControl("resume")}
                >
                  <Play className="size-4" aria-hidden="true" />
                  {busyAction === "resume" ? "继续中…" : "继续任务"}
                </Button>
              ) : null}
              {canStop ? (
                <Button
                  variant="dangerSolid"
                  size="md"
                  disabled={controlsBusy}
                  onClick={() => onControl("stop")}
                  title="立即停止任务；后续动作与审批将失效"
                >
                  <Square className="size-3.5 fill-current" aria-hidden="true" />
                  {busyAction === "stop" ? "停止中…" : "停止"}
                </Button>
              ) : null}
            </div>
          </div>
        </header>

        {controlError ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-2xl border border-danger-500/25 bg-danger-50 px-4 py-3 text-sm leading-6 text-danger-700"
          >
            <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
            <span>{controlError}</span>
          </div>
        ) : null}

        {task.checkpoint && <section aria-label="任务检查点" className="rounded-2xl border border-ink-950/10 bg-white/75 p-4 text-sm text-ink-700">
          <div className="flex flex-wrap items-center gap-2">
            <strong>检查点 · 第 {task.checkpoint.next_step} 步后</strong>
            <Badge tone={task.checkpoint.verified ? "green" : "amber"}>
              {task.checkpoint.verified ? "此前步骤已验证" : "含未验证步骤"}
            </Badge>
            <span>{task.checkpoint.app} · {formatTime(task.checkpoint.observed_at, true)}</span>
          </div>
          {task.status === "failed" && task.can_recover && <>
            <p className="my-3 leading-6">仅可恢复一次。将重新检查当前环境并规划剩余步骤，随后执行新计划。需审批的动作仍会暂停。</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" disabled={!!busyAction} onClick={() => onControl("recover")}>从检查点恢复并执行</Button>
              <Button size="sm" variant="secondary" disabled={!!busyAction} onClick={() => onControl("stop")}>放弃恢复</Button>
            </div>
          </>}
        </section>}

        <ConversationTimeline
          task={task}
          events={events}
          onFollowUp={onFollowUp}
          followUpBusy={followUpBusy}
          approvalSlot={
            approval ? (
              <ApprovalCard
                key={task.id + approval.action_hash + task.version}
                approval={approval}
                busy={approvalBusy}
                error={actionError}
                onResolve={onResolve}
              />
            ) : null
          }
        />

        {banner ? (
          <section
            role="status"
            className={`flex items-start gap-3.5 rounded-[1.5rem] border px-5 py-4 ${bannerClasses[banner.tone]}`}
          >
            <span className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl bg-white/65">
              {banner.tone === "red" ? (
                <CircleAlert className="size-4.5" aria-hidden="true" />
              ) : banner.tone === "green" ? (
                <ShieldCheck className="size-4.5" aria-hidden="true" />
              ) : banner.tone === "blue" || banner.tone === "violet" ? (
                <Eye className="size-4.5" aria-hidden="true" />
              ) : (
                <Info className="size-4.5" aria-hidden="true" />
              )}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-bold text-ink-950 sm:text-base">{banner.title}</h2>
                {banner.code ? (
                  <code className="rounded-md bg-white/60 px-2 py-0.5 text-[11px] font-semibold">
                    {banner.code}
                  </code>
                ) : null}
              </div>
              <p className="mt-1 text-sm leading-6 text-ink-700">{banner.detail}</p>
            </div>
          </section>
        ) : null}

        <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_310px] xl:items-start">
          <div className="min-w-0 space-y-5">
            <section className="rounded-[1.75rem] border border-ink-950/10 bg-paper-50/95 p-5 shadow-card sm:p-7">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="text-[11px] font-bold uppercase tracking-[0.2em] text-rail-700">
                    Execution plan
                  </div>
                  <h2 className="mt-1 text-xl font-bold tracking-tight text-ink-950">执行计划与状态</h2>
                </div>
                <Badge tone={task.total_steps > 0 ? "neutral" : "slate"}>
                  {task.total_steps > 0
                    ? `${Math.min(task.current_step, task.total_steps)} / ${task.total_steps} 步已执行`
                    : task.status === "waiting_approval"
                      ? "等待审批"
                      : "尚未生成计划"}
                </Badge>
              </div>
              {task.plan_summary ? (
                <p className="mt-3 max-w-3xl text-sm leading-6 text-ink-600">{task.plan_summary}</p>
              ) : null}

              {task.plan.length === 0 ? (
                <div className="mt-5 flex items-center gap-3 rounded-2xl border border-dashed border-ink-950/15 bg-white/55 px-4 py-5 text-sm text-ink-600">
                  {active && task.status !== "paused" ? (
                    <LoaderCircle className="size-4 shrink-0 animate-spin text-rail-600" aria-hidden="true" />
                  ) : (
                    <Info className="size-4 shrink-0 text-ink-500" aria-hidden="true" />
                  )}
                  <span>
                    {task.status === "queued"
                      ? "任务正在排队，取得执行权后会先观察环境再生成计划。"
                      : task.status === "planning"
                        ? "正在观察当前环境并生成受限计划…"
                        : task.status === "paused"
                          ? "任务已暂停，继续后会接着生成计划。"
                          : "没有可展示的计划步骤。"}
                  </span>
                </div>
              ) : (
                <ol className="mt-5 space-y-3" aria-label="执行步骤">
                  {task.plan.map((step) => {
                    const showReasons =
                      step.reasons.length > 0 &&
                      (step.decision !== "allow" ||
                        step.state === "waiting_approval" ||
                        step.state === "approved_once");
                    return (
                      <li
                        key={step.index}
                        className={`rounded-2xl border p-4 transition sm:p-4.5 ${stepCardTone[step.state]}`}
                      >
                        <div className="flex items-start gap-3.5">
                          <span
                            className={`mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-full border ${stepIconTone[step.state]}`}
                          >
                            <StepStateIcon state={step.state} verification={step.verification} />
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-start justify-between gap-2.5">
                              <div className="min-w-0">
                                <div className="font-mono text-[10px] font-semibold tracking-[0.12em] text-ink-500">
                                  STEP {String(step.index + 1).padStart(2, "0")}
                                </div>
                                <h3 className="mt-0.5 text-sm font-bold leading-6 text-ink-950 sm:text-[15px]">
                                  {step.title}
                                </h3>
                              </div>
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge tone={stepStateTone(step.state)} dot>
                                  {stepStateLabel(step.state)}
                                </Badge>
                                <Badge tone={riskTone(step.risk)}>{riskLabel(step.risk)}</Badge>
                                {step.decision !== "allow" ? (
                                  <Badge tone={decisionTone(step.decision)}>
                                    {decisionLabel(step.decision)}
                                  </Badge>
                                ) : null}
                              </div>
                            </div>

                            <div className="mt-2.5 break-words rounded-xl border border-ink-950/8 bg-ink-950/[0.04] px-3 py-2 font-mono text-xs leading-5 text-ink-800">
                              {step.action_summary}
                            </div>

                            {showReasons ? (
                              <ul className="mt-2.5 space-y-1">
                                {step.reasons.map((reason) => (
                                  <li
                                    key={reason}
                                    className="flex items-start gap-2 text-xs leading-5 text-ink-600"
                                  >
                                    <span
                                      className={`mt-2 size-1.5 shrink-0 rounded-full ${
                                        step.decision === "prohibit" || step.state === "failed"
                                          ? "bg-danger-500"
                                          : "bg-signal-500"
                                      }`}
                                      aria-hidden="true"
                                    />
                                    {reason}
                                  </li>
                                ))}
                              </ul>
                            ) : null}

                            <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-ink-500">
                              {step.result_summary ? (
                                <span className="leading-5 text-ink-600">{step.result_summary}</span>
                              ) : null}
                              {step.state === "done" || step.executed_at ? (
                                <Badge tone={verificationTone(step.verification)}>
                                  {verificationLabel(step.verification)}
                                </Badge>
                              ) : null}
                              {step.error_code ? (
                                <code className="font-semibold text-danger-700">{step.error_code}</code>
                              ) : null}
                            </div>
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ol>
              )}
            </section>

            <details className="group rounded-[1.5rem] border border-ink-950/10 bg-paper-50/80 px-5 py-4 sm:px-6">
              <summary className="focus-ring flex cursor-pointer list-none items-center justify-between gap-3 rounded-lg py-1 text-sm font-bold text-ink-900">
                <span className="flex items-center gap-2">
                  <History className="size-4 text-rail-700" aria-hidden="true" />
                  审计事件流
                  <span className="rounded-full bg-ink-950/6 px-2 py-0.5 font-mono text-[11px] font-semibold text-ink-600">
                    {events.length}
                  </span>
                </span>
                <ChevronDown
                  className="size-4 text-ink-500 transition-transform group-open:rotate-180"
                  aria-hidden="true"
                />
              </summary>
              {events.length === 0 ? (
                <p className="mt-3 border-t border-ink-950/8 pt-3 text-xs text-ink-500">暂时没有事件。</p>
              ) : (
                <ol className="mt-3 max-h-[390px] space-y-0 overflow-y-auto border-t border-ink-950/8 pt-2 pr-1">
                  {events.map((event) => {
                    const detail = eventDetail(event);
                    return (
                      <li key={event.seq} className="flex gap-3 py-2.5">
                        <span className="mt-1 flex w-7 shrink-0 flex-col items-center">
                          <span
                            className={`mt-1 size-2 rounded-full ring-4 ring-paper-50 ${eventDotClass(event.type)}`}
                            aria-hidden="true"
                          />
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                            <span className="text-xs font-semibold text-ink-900">
                              {eventLabel(event.type)}
                            </span>
                            <time className="font-mono text-[10px] text-ink-500" dateTime={event.timestamp}>
                              {formatTime(event.timestamp)}
                            </time>
                          </div>
                          {detail ? (
                            <p className="mt-0.5 break-words text-xs leading-5 text-ink-600">{detail}</p>
                          ) : null}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              )}
            </details>
          </div>

          <aside className="space-y-4 xl:sticky xl:top-6">
            <section className="rounded-[1.5rem] border border-ink-950/10 bg-paper-50/95 p-5 shadow-card">
              <div className="flex items-center gap-2">
                <Info className="size-4 text-rail-700" aria-hidden="true" />
                <h2 className="text-sm font-bold text-ink-950">运行上下文</h2>
              </div>
              <dl className="mt-3">
                <ContextRow label="Provider">
                  <span className="font-mono">{task.provider_label}</span>
                </ContextRow>
                <ContextRow label="模型">
                  <span className="font-mono">{task.provider_model || "—"}</span>
                </ContextRow>
                <ContextRow label="驱动">
                  <span>{driverName}</span>
                </ContextRow>
                <ContextRow label="模式">
                  <Badge tone="dark">{modeLabel(task.mode)}</Badge>
                </ContextRow>
                <ContextRow label="当前步骤">
                  <span className="font-mono">
                    {task.total_steps > 0
                      ? `${Math.min(task.current_step, task.total_steps)} / ${task.total_steps}`
                      : "—"}
                  </span>
                </ContextRow>
                <ContextRow label="任务版本">
                  <span className="font-mono">v{task.version}</span>
                </ContextRow>
                <ContextRow label="任务 ID">
                  <code className="break-all text-[11px] font-medium">{task.id}</code>
                </ContextRow>
              </dl>
              <p className="mt-3 rounded-xl border border-ink-950/8 bg-white/60 px-3 py-2.5 text-xs leading-5 text-ink-600">
                {modeDetail(task.mode)}
              </p>
              <a
                href={api.exportUrl(task.id)}
                download
                className="focus-ring mt-4 flex h-10 items-center justify-center gap-2 rounded-xl border border-ink-950/15 bg-white text-sm font-semibold text-ink-900 transition hover:border-rail-500/40 hover:bg-rail-50"
              >
                <Download className="size-4" aria-hidden="true" />
                导出任务记录 JSON
              </a>
              <p className="mt-2 text-[11px] leading-5 text-ink-500">
                导出包含任务文本与审计事件，不包含 API Key。
              </p>
            </section>

            <section className="overflow-hidden rounded-[1.5rem] bg-ink-950 p-5 text-paper-50 shadow-card">
              <div className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-[0.18em] text-rail-200">
                <FileJson className="size-3.5" aria-hidden="true" />
                Local boundary
              </div>
              <h2 className="mt-2 text-lg font-bold tracking-tight">只在本机工作</h2>
              <ul className="mt-3 space-y-2.5 text-xs leading-5 text-paper-200/80">
                <li className="flex gap-2">
                  <span className="mt-2 size-1 shrink-0 rounded-full bg-rail-200" aria-hidden="true" />
                  服务只绑定 127.0.0.1，远程配对与中继尚未启用。
                </li>
                <li className="flex gap-2">
                  <span className="mt-2 size-1 shrink-0 rounded-full bg-rail-200" aria-hidden="true" />
                  默认沙盒驱动不截图、不注入键鼠、不读取真实文件。
                </li>
                <li className="flex gap-2">
                  <span className="mt-2 size-1 shrink-0 rounded-full bg-rail-200" aria-hidden="true" />
                  Stop 立即可用；等待中的审批会随任务停止而失效。
                </li>
              </ul>
            </section>
          </aside>
        </div>
      </div>
    </div>
  );
}
