import { useEffect, useState } from "react";
import { CircleAlert, Square, X } from "lucide-react";
import type { ExecutionMode, OverlayAnnotation, ProviderInfo, SystemInfo, Task } from "../types";
import { isActive, statusDetail, statusTone } from "../format";
import { ApprovalCard } from "./ApprovalCard";
import { Badge } from "./Badge";
import { BrandMark } from "./BrandMark";
import { Button } from "./Button";
import { TaskComposer } from "./TaskComposer";

export interface OverlayViewProps {
  providers: ProviderInfo[];
  system: SystemInfo | null;
  task: Task | null;
  busyAction: string | null;
  composerError: string | null;
  actionError: string | null;
  onCreate: (input: { goal: string; mode: ExecutionMode; provider_id: string }) => void;
  onControl: (command: "pause" | "resume" | "stop" | "recover") => void;
  onResolve: (decision: "approve_once" | "reject") => void;
  /**
   * 只读屏幕引导标注（ADR 0032）。为空/未传时不渲染叠加层。
   * 叠加层鼠标穿透、不抢焦点、不注入输入；仅展示编号/网格、来源与置信度。
   */
  annotations?: OverlayAnnotation[];
}

/**
 * 紧凑悬浮模式（`?overlay=1`）：只保留任务输入、当前任务状态、审批卡与停止。
 * 不渲染侧边栏/历史/设置；审批仍走原有 ApprovalCard 与服务端校验，
 * 唤起热键本身不能创建、批准或执行任务（见 ADR 0011）。
 */
export function OverlayView({
  providers,
  system,
  task,
  busyAction,
  composerError,
  actionError,
  onCreate,
  onControl,
  onResolve,
  annotations = [],
}: OverlayViewProps) {
  const [closeHint, setCloseHint] = useState(false);

  const requestClose = () => {
    window.close();
    // 浏览器只允许脚本关闭自己打开的窗口；若仍停留在此页，提示手动关闭。
    window.setTimeout(() => setCloseHint(true), 300);
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") requestClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const approval = task?.status === "waiting_approval" ? task.pending_approval : null;
  const approvalBusy = busyAction === "approve" || busyAction === "reject";

  return (
    <div className="paper-grid min-h-dvh">
      {annotations.length > 0 ? (
        <div
          data-testid="overlay-annotations"
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-40 select-none"
          style={{ pointerEvents: "none" }}
        >
          {annotations.map((item) => {
            const bbox = Array.isArray(item.bbox) && item.bbox.length === 4 ? item.bbox : [0, 0, 0, 0];
            const [x, y, w, h] = bbox;
            const confidenceLabel = item.uncertain ? "不确定" : `${Math.round(item.confidence * 100)}%`;
            return (
              <div
                key={`${item.element_id}-${item.index_or_grid}`}
                data-testid="overlay-annotation"
                className="absolute rounded-md border-2 border-sky-400/80 bg-sky-400/10"
                style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}
              >
                <span
                  data-testid="overlay-badge"
                  className="absolute -left-1 -top-2 inline-flex items-center rounded-full bg-sky-500 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white"
                >
                  {item.index_or_grid}
                </span>
                <span className="absolute left-1 top-4 inline-flex flex-col gap-0.5">
                  <span data-testid="overlay-source" className="rounded bg-ink-950/70 px-1 py-0.5 text-[10px] leading-none text-paper-50">
                    {item.source}
                  </span>
                  <span
                    data-testid="overlay-confidence"
                    className={`rounded px-1 py-0.5 text-[10px] leading-none ${item.uncertain ? "bg-amber-500/90 text-white" : "bg-emerald-500/90 text-white"}`}
                  >
                    {confidenceLabel}
                  </span>
                </span>
              </div>
            );
          })}
        </div>
      ) : null}
      <header className="sidebar-texture sticky top-0 z-30 border-b border-white/10 px-4 py-3 text-paper-50">
        <div className="mx-auto flex w-full max-w-[720px] items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <BrandMark className="size-8" />
              <span className="block text-sm font-extrabold leading-tight tracking-tight">
                OpenHandrail 悬浮模式
              </span>
            </div>
          <button
            type="button"
            aria-label="关闭悬浮窗"
            onClick={requestClose}
            className="focus-ring inline-flex size-10 shrink-0 items-center justify-center rounded-lg bg-white/10 text-paper-50 transition hover:bg-white/18"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[720px] px-4 pb-10 pt-4 sm:px-6">
        {closeHint ? (
          <p role="status" className="mb-3 rounded-xl border border-ink-950/10 bg-white/80 px-3.5 py-2.5 text-xs leading-5 text-ink-700">
            浏览器未允许自动关闭此页面，请手动关闭当前标签页；任务与审批状态不受影响。
          </p>
        ) : null}

        <TaskComposer
          key={task?.id ?? "new-task"}
          compact
          providers={providers}
          realInput={system?.driver.real_input ?? false}
          vision={system?.vision}
          driverId={system?.driver.id}
          allowedApps={system?.allowed_apps}
          dictation={system?.local_dictation}
          voice={system?.voice}
          busy={busyAction === "create"}
          error={composerError}
          onCreate={onCreate}
          onOpenSettings={() => undefined}
        />

        {task ? (
          <section aria-label="当前任务" className="mt-4 space-y-4">
            <div className="rounded-[1.5rem] border border-ink-950/10 bg-paper-50/95 p-4 shadow-card sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={statusTone(task.status)} dot>
                      {statusDetail(task.status, task.verification)}
                    </Badge>
                    <span className="text-xs text-ink-500">当前任务</span>
                  </div>
                  <p className="mt-2 break-words text-sm font-bold leading-6 text-ink-950">{task.goal}</p>
                  {task.result_summary ? (
                    <p className="mt-1.5 text-sm leading-6 text-ink-700">{task.result_summary}</p>
                  ) : null}
                </div>
                {isActive(task.status) ? (
                  <Button
                    variant="dangerSolid"
                    size="md"
                    disabled={busyAction === "stop"}
                    onClick={() => onControl("stop")}
                    title="立即停止任务；后续动作与审批将失效"
                  >
                    <Square className="size-3.5 fill-current" aria-hidden="true" />
                    {busyAction === "stop" ? "停止中…" : "停止"}
                  </Button>
                ) : null}
              </div>
              {actionError && !approval ? (
                <div
                  role="alert"
                  className="mt-3 flex items-start gap-2.5 rounded-2xl border border-danger-500/25 bg-danger-50 px-4 py-3 text-sm leading-6 text-danger-700"
                >
                  <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
                  <span>{actionError}</span>
                </div>
              ) : null}
            </div>

            {approval ? (
              <ApprovalCard
                key={task.id + approval.action_hash + task.version}
                approval={approval}
                busy={approvalBusy}
                error={actionError}
                onResolve={onResolve}
                taskId={task.id}
              />
            ) : null}
          </section>
        ) : null}
      </main>
    </div>
  );
}
