import { useCallback, useEffect, useRef, useState } from "react";
import { CircleAlert, LoaderCircle, Plus, Settings2 } from "lucide-react";
import { api, ApiError } from "./api";
import type { ProviderInfo, SystemInfo, Task, TaskEvent, TaskSummary } from "./types";
import { errorMessage, isTerminal, shortId, statusDetail } from "./format";
import { BrandMark } from "./components/BrandMark";
import { Button } from "./components/Button";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { HistorySidebar } from "./components/HistorySidebar";
import {
  OnboardingCard,
  dismissOnboarding,
  onboardingDismissed,
  shouldShowOnboarding,
} from "./components/OnboardingCard";
import { OverlayView } from "./components/OverlayView";
import { DesktopCapsule } from "./components/DesktopCapsule";
import { SettingsDialog } from "./components/SettingsDialog";
import { TaskComposer } from "./components/TaskComposer";
import { TaskView } from "./components/TaskView";

/** 紧凑悬浮模式开关：唤起热键打开 `/?overlay=1`（见 ADR 0011）。 */
export function isOverlayMode(search: string): boolean {
  return new URLSearchParams(search).get("overlay") === "1";
}

interface DialogState {
  tab: "providers" | "system";
  providerId: string;
}

export default function App() {
  const [overlay] = useState(() => isOverlayMode(window.location.search));
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const providerRefresh = useRef(0);
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);

  const [view, setView] = useState<"composer" | "task">("composer");
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [activeTask, setActiveTask] = useState<Task | null>(null);
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const eventCursorRef = useRef(0);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [composerError, setComposerError] = useState<string | null>(null);

  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [onboardingClosed, setOnboardingClosed] = useState(() =>
    onboardingDismissed(window.localStorage),
  );
  const [clearOpen, setClearOpen] = useState(false);
  const [clearBusy, setClearBusy] = useState(false);
  const [clearError, setClearError] = useState<string | null>(null);

  const refreshTasks = useCallback(async () => {
    try {
      setTasks(await api.listTasks());
    } catch {
      // A transient refresh failure must not overwrite the current task view.
    }
  }, []);

  const refreshProviders = useCallback(async () => {
    const request = ++providerRefresh.current;
    const list = await api.listProviders();
    // A summon and a focus event can both request settings. Never restore an
    // older destination after the user already reviewed the newer one.
    if (request === providerRefresh.current) setProviders(list);
  }, []);

  // Approval and stop responses can arrive after a newer poll, or after the
  // user has switched to another task. Never resurrect the old approval.
  const updateTask = useCallback((next: Task) => {
    setActiveTask(current => current?.id === next.id && current.version <= next.version ? next : current);
  }, []);

  const boot = useCallback(async () => {
    setBooting(true);
    setBootError(null);
    try {
      const [systemInfo, providerList, taskList] = await Promise.all([
        api.getSystem(),
        api.listProviders(),
        api.listTasks(),
      ]);
      setSystem(systemInfo);
      setProviders(providerList);
      setTasks(taskList);
      if (overlay) {
        // 悬浮模式被唤起时优先呈现进行中的任务（含等待审批），便于立即处理。
        const current = taskList.find((task) => !isTerminal(task.status));
        if (current) {
          setView("task");
          setActiveTaskId(current.id);
        }
      }
    } catch (error) {
      setBootError(errorMessage(error));
    } finally {
      setBooting(false);
    }
  }, [overlay]);

  useEffect(() => {
    void boot();
  }, [boot]);

  // The desktop console can create a task while the capsule is hidden.
  useEffect(() => {
    if (!window.handrailWindow || !overlay) return;
    let cancelled = false;
    let pending = false;
    const sync = async () => {
      if (pending || busyAction || (activeTaskId && (!activeTask || !isTerminal(activeTask.status)))) return;
      pending = true;
      try {
        const latest = await api.listTasks();
        const current = latest.find(task => !isTerminal(task.status));
        if (!cancelled && current) {
          setView("task");
          setActiveTaskId(current.id);
        }
      } catch {
        // The next tick retries without clearing the user's draft.
      } finally {
        pending = false;
      }
    };
    const timer = window.setInterval(sync, 1800);
    // Returning from the settings window by clicking the capsule does not
    // trigger the tray/hotkey event. Refresh the consent destination too.
    const refresh = () => {
      void sync();
      void refreshProviders().catch(() => {});
    };
    const remove = window.handrailWindow.onSummon(refresh);
    window.addEventListener("focus", refresh);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      remove();
    };
  }, [overlay, activeTaskId, activeTask?.status, busyAction, refreshProviders]);

  // Load a selected task and its full event history once.
  useEffect(() => {
    if (view !== "task" || !activeTaskId) return;
    let cancelled = false;
    eventCursorRef.current = 0;
    setEvents([]);
    setActiveTask(null);
    setActionError(null);
    void (async () => {
      try {
        const [task, eventPage] = await Promise.all([
          api.getTask(activeTaskId),
          api.getEvents(activeTaskId, 0),
        ]);
        if (cancelled) return;
        setActiveTask(task);
        setEvents(eventPage.events);
        eventCursorRef.current = eventPage.next_cursor;
      } catch (error) {
        if (cancelled) return;
        setActionError(errorMessage(error));
        setBootError(null);
        void refreshTasks();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [view, activeTaskId, refreshTasks]);

  // Cursor-based polling while a task can still make progress on the server.
  useEffect(() => {
    if (view !== "task" || !activeTaskId || !activeTask) return;
    if (isTerminal(activeTask.status) && !activeTask.can_recover && !activeTask.input_stopping) return;

    let cancelled = false;
    let timer: number | undefined;
    const tick = async () => {
      if (cancelled) return;
      try {
        const [task, eventPage] = await Promise.all([
          api.getTask(activeTaskId),
          api.getEvents(activeTaskId, eventCursorRef.current),
        ]);
        if (cancelled) return;
        updateTask(task);
        if (eventPage.events.length > 0) {
          setEvents((previous) => [...previous, ...eventPage.events]);
          eventCursorRef.current = Math.max(eventCursorRef.current, eventPage.next_cursor);
        }
        if (isTerminal(task.status) && !task.can_recover && !task.input_stopping) {
          void refreshTasks();
          return;
        }
      } catch (error) {
        if (!cancelled) setActionError(errorMessage(error));
      }
      if (!cancelled) timer = window.setTimeout(tick, 450);
    };
    timer = window.setTimeout(tick, 280);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [view, activeTaskId, activeTask?.status, activeTask?.can_recover, activeTask?.input_stopping, refreshTasks, updateTask]);

  useEffect(() => {
    if (view === "task" && activeTask) {
      document.title = `${shortId(activeTask.id)} · ${statusDetail(activeTask.status, activeTask.verification)} · OpenHandrail`;
    } else {
      document.title = "OpenHandrail · 有护栏的桌面智能体";
    }
  }, [view, activeTask]);

  const goComposer = () => {
    setView("composer");
    setActiveTaskId(null);
    setActiveTask(null);
    setEvents([]);
    setActionError(null);
    setComposerError(null);
    eventCursorRef.current = 0;
    window.scrollTo(0, 0);
  };

  const selectTask = (taskId: string) => {
    if (view === "task" && activeTaskId === taskId) return;
    setView("task");
    setActiveTaskId(taskId);
    window.scrollTo(0, 0);
  };

  const handleCreate = async (input: Parameters<typeof api.createTask>[0], source?: Task, reviewed?: boolean) => {
    setBusyAction("create");
    setComposerError(null);
    try {
      // A stopped wait may finish writing its cancellation record after Stop returns.
      const stopped = source?.plan.some(step => step.state === "running") ? await api.getTask(source.id) : source;
      const task = stopped
        ? await api.reviseTask(stopped, input.goal, reviewed, input.vision_revision, input.vision_apps)
        : await api.createTask(input);
      setView("task");
      setActiveTaskId(task.id);
      eventCursorRef.current = 0;
      setEvents([]);
      await refreshTasks();
      window.scrollTo(0, 0);
      return true;
    } catch (error) {
      setComposerError(errorMessage(error));
      if (source) await reloadActiveTask(source.id);
      return false;
    } finally {
      setBusyAction(null);
    }
  };

  const reloadActiveTask = async (taskId: string) => {
    try {
      updateTask(await api.getTask(taskId));
    } catch {
      // Keep the original action error visible; the poller will retry.
    }
  };

  const handleControl = async (command: "pause" | "resume" | "stop" | "recover") => {
    if (!activeTask) return;
    setBusyAction(command);
    setActionError(null);
    try {
      const updated = command === "recover"
        ? await api.controlTask(activeTask.id, command, activeTask.version)
        : await api.controlTask(activeTask.id, command);
      updateTask(updated);
      await refreshTasks();
    } catch (error) {
      setActionError(errorMessage(error));
      if (error instanceof ApiError) await reloadActiveTask(activeTask.id);
    } finally {
      setBusyAction(null);
    }
  };

  const handleResolve = async (decision: "approve_once" | "reject") => {
    if (!activeTask?.pending_approval) return;
    const pending = activeTask.pending_approval;
    setBusyAction(decision === "approve_once" ? "approve" : "reject");
    setActionError(null);
    try {
      const updated = await api.resolveApproval(activeTask.id, {
        decision,
        step_seq: pending.step_seq,
        action_hash: pending.action_hash,
        expected_version: activeTask.version,
      });
      updateTask(updated);
      await refreshTasks();
    } catch (error) {
      setActionError(errorMessage(error));
      if (error instanceof ApiError) await reloadActiveTask(activeTask.id);
    } finally {
      setBusyAction(null);
    }
  };

  const openSettings = (tab: "providers" | "system", providerId = "demo") => {
    setDialog({ tab, providerId });
  };

  const requestClear = () => {
    setClearError(null);
    setClearOpen(true);
  };

  const confirmClear = async () => {
    setClearBusy(true);
    setClearError(null);
    try {
      await api.clearTasks();
      setClearOpen(false);
      setTasks([]);
      setActiveTaskId(null);
      setActiveTask(null);
      setEvents([]);
      setView("composer");
      window.scrollTo(0, 0);
    } catch (error) {
      setClearError(errorMessage(error));
      await refreshTasks();
    } finally {
      setClearBusy(false);
    }
  };

  if (booting && !system) {
    return (
      <div className="paper-grid flex min-h-dvh items-center justify-center p-6">
        <div className="flex flex-col items-center text-center">
          <BrandMark className="size-14 shadow-card" />
          <div className="mt-4 flex items-center gap-2 text-sm font-semibold text-ink-800">
            <LoaderCircle className="size-4 animate-spin text-rail-600" aria-hidden="true" />
            正在连接本机控制面…
          </div>
          <p className="mt-2 text-xs text-ink-500">仅访问 127.0.0.1，不会加载外部资源。</p>
        </div>
      </div>
    );
  }

  if (bootError && !system) {
    return (
      <div className="paper-grid flex min-h-dvh items-center justify-center p-6">
        <div className="w-full max-w-md rounded-[1.75rem] border border-danger-500/25 bg-paper-50 p-6 text-center shadow-lift">
          <BrandMark className="mx-auto size-12" />
          <h1 className="mt-4 text-xl font-black tracking-tight text-ink-950">无法连接本地服务</h1>
          <p className="mt-2 flex items-start justify-center gap-2 text-sm leading-6 text-danger-700">
            <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
            {bootError}
          </p>
          <p className="mt-3 text-xs leading-5 text-ink-500">
            请确认已在本机启动 <code className="rounded bg-ink-950/5 px-1.5 py-0.5">handrail serve</code>。
          </p>
          <Button className="mt-5 w-full" onClick={() => void boot()}>
            重新连接
          </Button>
        </div>
      </div>
    );
  }

  if (overlay) {
    const Surface = window.handrailWindow ? DesktopCapsule : OverlayView;
    return (
      <Surface
        providers={providers}
        system={system}
        task={view === "task" ? activeTask : null}
        busyAction={busyAction ?? (activeTaskId && activeTask?.id !== activeTaskId && !actionError ? "load" : null)}
        composerError={composerError}
        actionError={actionError}
        onCreate={handleCreate}
        onControl={(command) => void handleControl(command)}
        onResolve={(decision) => void handleResolve(decision)}
      />
    );
  }

  const showOnboarding = shouldShowOnboarding({
    taskCount: tasks.length,
    providers,
    dismissed: onboardingClosed,
  });

  return (
    <div className="paper-grid min-h-dvh lg:flex">
      <HistorySidebar
        tasks={tasks}
        activeTaskId={activeTaskId}
        view={view}
        system={system}
        onNewTask={goComposer}
        onSelectTask={selectTask}
        onOpenSettings={openSettings}
        onRequestClear={requestClear}
      />

      <div className="min-w-0 flex-1">
        <header className="sidebar-texture sticky top-0 z-30 border-b border-white/10 px-4 py-3 text-paper-50 lg:hidden">
          <div className="flex items-center justify-between gap-3">
            <button
              type="button"
              onClick={goComposer}
              className="focus-ring flex items-center gap-2.5 rounded-xl text-left"
            >
              <BrandMark className="size-8" />
              <span>
                <span className="block text-sm font-extrabold leading-tight tracking-tight">OpenHandrail</span>
                <span className="block text-[9px] font-semibold uppercase tracking-[0.18em] text-paper-200/55">
                  Desktop agent, guarded
                </span>
              </span>
            </button>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                aria-label="新建任务"
                onClick={goComposer}
                className="focus-ring inline-flex size-10 items-center justify-center rounded-lg bg-signal-100 text-ink-950 transition hover:bg-white"
              >
                <Plus className="size-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                aria-label="模型与安全设置"
                onClick={() => openSettings("providers")}
                className="focus-ring inline-flex size-10 items-center justify-center rounded-lg bg-white/10 text-paper-50 transition hover:bg-white/18"
              >
                <Settings2 className="size-4" aria-hidden="true" />
              </button>
            </div>
          </div>
          <div className="mt-2.5">
            <label htmlFor="mobile-task-switcher" className="sr-only">
              切换任务或新建任务
            </label>
            <select
              id="mobile-task-switcher"
              value={view === "task" && activeTaskId ? activeTaskId : "__new__"}
              onChange={(event) => {
                if (event.target.value === "__new__") goComposer();
                else selectTask(event.target.value);
              }}
              className="h-10 w-full rounded-lg border border-white/15 bg-white/10 px-2.5 text-xs font-medium text-paper-50 focus:border-white/40 focus:outline-none"
            >
              <option value="__new__" className="text-ink-950">
                ＋ 新建任务
              </option>
              {tasks.map((task) => (
                <option key={task.id} value={task.id} className="text-ink-950">
                  [{statusDetail(task.status, task.verification)}]{" "}
                  {task.goal.length > 34 ? `${task.goal.slice(0, 34)}…` : task.goal}
                </option>
              ))}
            </select>
          </div>
        </header>

        <main>
          {view === "composer" ? (
            <>
            {showOnboarding ? (
              <div className="mx-auto w-full max-w-[1240px] px-4 pt-5 sm:px-6 lg:px-10 lg:pt-10">
                <OnboardingCard
                  busy={busyAction === "create"}
                  onTryDemo={() =>
                    void handleCreate({
                      goal: "在便签写入“周报要点”并保存草稿，然后给团队发送消息：周报已更新",
                      mode: "act",
                      provider_id: "demo",
                    })
                  }
                  onOpenProviderSettings={() => openSettings("providers")}
                  onOpenSystemSettings={() => openSettings("system")}
                  onDismiss={() => {
                    dismissOnboarding(window.localStorage);
                    setOnboardingClosed(true);
                  }}
                />
              </div>
            ) : null}
            <TaskComposer
              providers={providers}
              driverName={system?.driver.display_name ?? "确定性沙盒 (Demo Sandbox)"}
              realInput={system?.driver.real_input ?? false}
              vision={system?.vision}
              driverId={system?.driver.id}
              allowedApps={system?.allowed_apps}
              dictation={system?.local_dictation}
              voice={system?.voice}
              busy={busyAction === "create"}
              showDemoEntry={!showOnboarding}
              error={composerError}
              onCreate={(input) => void handleCreate(input)}
              onOpenSettings={(providerId) => openSettings("providers", providerId)}
            />
            </>
          ) : activeTask ? (
            <TaskView
              task={activeTask}
              events={events}
              driverName={system?.driver.display_name ?? "确定性沙盒 (Demo Sandbox)"}
              busyAction={busyAction}
              actionError={actionError}
              onControl={(command) => void handleControl(command)}
              onResolve={(decision) => void handleResolve(decision)}
            />
          ) : (
            <div className="mx-auto flex min-h-[55dvh] w-full max-w-[900px] flex-col items-center justify-center px-6 text-center">
              {actionError ? (
                <div className="w-full max-w-md rounded-2xl border border-danger-500/25 bg-danger-50 p-5 text-sm text-danger-700">
                  <CircleAlert className="mx-auto mb-2 size-5" aria-hidden="true" />
                  {actionError}
                  <Button className="mt-4 w-full" variant="secondary" onClick={goComposer}>
                    返回任务输入
                  </Button>
                </div>
              ) : (
                <>
                  <LoaderCircle className="size-6 animate-spin text-rail-600" aria-hidden="true" />
                  <p className="mt-3 text-sm font-semibold text-ink-700">正在加载任务记录…</p>
                </>
              )}
            </div>
          )}
        </main>

        <footer className="border-t border-ink-950/8 px-4 py-6 text-center text-[11px] leading-5 text-ink-500 sm:px-6">
          <p>
            OpenHandrail · 独立开源项目，与 OpenAI 无关联 · Apache-2.0 许可 ·{" "}
            <a
              href="https://github.com/D-sp-wq/openhandrail"
              target="_blank"
              rel="noreferrer"
              className="font-semibold text-rail-700 underline-offset-2 hover:underline"
            >
              GitHub
            </a>{" "}
            ·{" "}
            <a
              href="https://github.com/D-sp-wq/openhandrail/blob/main/docs/security-model.md"
              target="_blank"
              rel="noreferrer"
              className="font-semibold text-rail-700 underline-offset-2 hover:underline"
            >
              安全边界
            </a>
          </p>
        </footer>
      </div>

      <SettingsDialog
        open={dialog !== null}
        tab={dialog?.tab ?? "providers"}
        initialProviderId={dialog?.providerId ?? "demo"}
        providers={providers}
        system={system}
        onClose={() => setDialog(null)}
        onTabChange={(tab) => setDialog((previous) => (previous ? { ...previous, tab } : null))}
        onProvidersChanged={refreshProviders}
      />

      {clearOpen ? (
        <ConfirmDialog
          title="清空全部本地任务记录？"
          description="这会永久删除本地 SQLite 中的全部任务、步骤时间线和审计事件，无法撤销。模型 Provider 配置与密钥不受影响。"
          confirmLabel="清空全部记录"
          busy={clearBusy}
          error={clearError}
          onConfirm={() => void confirmClear()}
          onClose={() => {
            if (!clearBusy) setClearOpen(false);
          }}
        />
      ) : null}
    </div>
  );
}
