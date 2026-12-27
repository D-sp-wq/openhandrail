import { History, Plus, Settings2, ShieldCheck, Trash2 } from "lucide-react";
import type { SystemInfo, TaskStatus, TaskSummary } from "../types";
import { formatTime, isActive, shortId, statusDetail } from "../format";
import { BrandMark } from "./BrandMark";
import { Button } from "./Button";

interface HistorySidebarProps {
  tasks: TaskSummary[];
  activeTaskId: string | null;
  view: "composer" | "task";
  system: SystemInfo | null;
  onNewTask: () => void;
  onSelectTask: (taskId: string) => void;
  onOpenSettings: (tab: "providers" | "system") => void;
  onRequestClear: () => void;
}

const statusDot: Record<TaskStatus, string> = {
  queued: "bg-paper-200/45",
  planning: "bg-rail-200",
  running: "bg-rail-200",
  waiting_approval: "bg-signal-200",
  paused: "bg-sky-200",
  completed: "bg-emerald-300",
  failed: "bg-red-300",
  stopped: "bg-paper-200/45",
};

export function HistorySidebar({
  tasks,
  activeTaskId,
  view,
  system,
  onNewTask,
  onSelectTask,
  onOpenSettings,
  onRequestClear,
}: HistorySidebarProps) {
  const hasActive = tasks.some((task) => isActive(task.status));
  const clearDisabled = tasks.length === 0 || hasActive;

  return (
    <aside className="sidebar-texture hidden min-h-dvh w-[292px] shrink-0 flex-col border-r border-white/8 px-4 py-5 text-paper-50 lg:sticky lg:top-0 lg:flex lg:h-dvh lg:shadow-sidebar">
      <div className="flex items-center gap-3 px-2">
        <BrandMark className="size-10 shrink-0 drop-shadow-sm" />
        <div className="min-w-0">
          <div className="text-[16px] font-extrabold leading-tight tracking-[-0.02em]">OpenHandrail</div>
          <div className="mt-0.5 text-[9px] font-semibold uppercase tracking-[0.2em] text-paper-200/55">
            Desktop agent, guarded
          </div>
        </div>
      </div>

      <Button
        variant={view === "composer" ? "sidebar" : "sidebarAmber"}
        size="md"
        className="mt-6 w-full justify-between px-4"
        onClick={onNewTask}
      >
        <span className="flex items-center gap-2">
          <Plus className="size-4" aria-hidden="true" />
          新建任务
        </span>
        <span className="rounded-md bg-ink-950/10 px-1.5 py-0.5 font-mono text-[10px] font-bold tracking-wider text-ink-700">
          TASK
        </span>
      </Button>

      <div className="mt-7 flex items-center justify-between px-2">
        <div className="flex items-center gap-2">
          <History className="size-3.5 text-paper-200/55" aria-hidden="true" />
          <span className="text-[11px] font-bold uppercase tracking-[0.18em] text-paper-200/60">
            最近任务
          </span>
          <span className="rounded-full bg-white/8 px-1.5 py-0.5 font-mono text-[10px] text-paper-200/70">
            {tasks.length}
          </span>
        </div>
        <button
          type="button"
          aria-label="清空历史记录"
          title={
            clearDisabled
              ? tasks.length === 0
                ? "暂无历史记录"
                : "请先停止进行中的任务"
              : "清空历史记录"
          }
          disabled={clearDisabled}
          onClick={onRequestClear}
          className="focus-ring inline-flex size-8 items-center justify-center rounded-lg text-paper-200/55 transition hover:bg-white/10 hover:text-paper-50 disabled:cursor-not-allowed disabled:opacity-30"
        >
          <Trash2 className="size-4" aria-hidden="true" />
        </button>
      </div>

      <nav className="mt-2 min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-1" aria-label="任务历史">
        {tasks.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-white/12 bg-white/[0.025] px-4 py-6 text-center">
            <div className="mx-auto flex size-9 items-center justify-center rounded-xl bg-white/6 text-paper-200/65">
              <History className="size-4" aria-hidden="true" />
            </div>
            <p className="mt-2.5 text-xs font-semibold text-paper-100">还没有任务</p>
            <p className="mt-1 text-[11px] leading-5 text-paper-200/50">
              从右侧选一个受控示例，或直接描述你的任务。
            </p>
          </div>
        ) : (
          tasks.map((task) => {
            const selected = view === "task" && task.id === activeTaskId;
            return (
              <button
                key={task.id}
                type="button"
                onClick={() => onSelectTask(task.id)}
                aria-current={selected ? "true" : undefined}
                className={`focus-ring relative block w-full overflow-hidden rounded-xl border px-3 py-2.5 text-left transition ${
                  selected
                    ? "border-signal-200/30 bg-white/12 text-paper-50"
                    : "border-white/5 bg-white/[0.035] text-paper-100 hover:border-white/15 hover:bg-white/[0.07]"
                }`}
              >
                {selected ? (
                  <span
                    className="absolute inset-y-2.5 left-0 w-0.5 rounded-full bg-signal-200"
                    aria-hidden="true"
                  />
                ) : null}
                <div className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-1.5 text-[11px] font-semibold text-paper-200/70">
                    <span
                      className={`size-1.5 shrink-0 rounded-full ${statusDot[task.status]}`}
                      aria-hidden="true"
                    />
                    <span className="truncate">
                      {statusDetail(task.status, task.verification)}
                    </span>
                  </span>
                  <time className="shrink-0 font-mono text-[10px] text-paper-200/40">
                    {formatTime(task.updated_at, true)}
                  </time>
                </div>
                <p className="mt-1.5 line-clamp-2 text-[13px] font-medium leading-5 text-paper-50/90">
                  {task.driver_id === "windows-input" && <strong>Windows · </strong>}{task.goal}
                </p>
                <div className="mt-1.5 flex items-center justify-between gap-2 text-[10px] text-paper-200/40">
                  <span className="font-mono">{shortId(task.id)}</span>
                  {task.total_steps > 0 ? (
                    <span>
                      {Math.min(task.current_step, task.total_steps)}/{task.total_steps} 步
                    </span>
                  ) : null}
                </div>
              </button>
            );
          })
        )}
      </nav>

      <div className="mt-4 rounded-2xl border border-white/10 bg-black/15 p-3.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-bold uppercase tracking-[0.18em] text-paper-200/50">
            Runtime boundary
          </span>
          <span className="size-2 rounded-full bg-rail-200 shadow-[0_0_0_4px_rgba(181,224,217,0.1)]" aria-hidden="true" />
        </div>
        <p className="mt-2 text-xs font-bold text-paper-50">
          本机回环 ·{" "}
          {system?.driver.real_input
            ? "受控输入已启用"
            : system?.driver.id === "sandbox" || !system
              ? "沙盒驱动"
              : "只读观察驱动"}
        </p>
        <p className="mt-1 text-[11px] leading-5 text-paper-200/55">
          {system?.driver.real_input
            ? system.remote_pairing === "enabled" ? "手机网关在线，已授权设备可逐步控制获准应用。" : "真实键鼠仅作用于已观察的前台窗口。"
            : system?.remote_pairing === "enabled"
              ? (system.remote_transport === "relay" ? "公网中继" : "局域网") + " · 沙盒任务" + (system.stream_enabled ? " · 可请求主屏共享" : "")
              : "不注入真实键鼠。手机网关未连接。"}
        </p>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <Button variant="sidebar" size="sm" onClick={() => onOpenSettings("providers")}>
          <Settings2 className="size-3.5" aria-hidden="true" />
          模型设置
        </Button>
        <Button variant="sidebar" size="sm" onClick={() => onOpenSettings("system")}>
          <ShieldCheck className="size-3.5" aria-hidden="true" />
          安全边界
        </Button>
      </div>

      <div className="mt-3 flex items-center justify-between px-1 text-[10px] text-paper-200/40">
        <span>v{system?.version ?? "0.3.0a6"} · Apache-2.0</span>
        <a
          href="https://github.com/D-sp-wq/openhandrail"
          target="_blank"
          rel="noreferrer"
          className="focus-ring rounded text-paper-200/70 underline-offset-2 transition hover:text-paper-50 hover:underline"
        >
          GitHub ↗
        </a>
      </div>
    </aside>
  );
}
