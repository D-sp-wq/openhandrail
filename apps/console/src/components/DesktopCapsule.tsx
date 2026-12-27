import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUp, GripHorizontal, PanelsTopLeft, Square, X } from "lucide-react";
import { isActive, modeLabel, statusDetail, statusTone } from "../format";
import type { ExecutionMode } from "../types";
import { ApprovalCard } from "./ApprovalCard";
import { Badge } from "./Badge";
import { BrandMark } from "./BrandMark";
import type { OverlayViewProps } from "./OverlayView";
import { VoiceButton } from "./VoiceButton";

declare global {
  interface Window {
    handrailWindow?: {
      hide(): void;
      console(): void;
      resize(height: number): void;
      notifyApproval(): void;
      talkEnabled: boolean;
      onTalk(callback: (down: boolean) => void): () => void;
      onSummon(callback: () => void): () => void;
    };
  }
}

export function DesktopCapsule({
  providers, system, task, busyAction, composerError, actionError, onCreate, onControl, onResolve,
}: Omit<OverlayViewProps, "onCreate"> & {
  onCreate: (input: Parameters<OverlayViewProps["onCreate"]>[0]) => Promise<boolean>;
}) {
  const shell = window.handrailWindow!;
  const panel = useRef<HTMLElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const [goal, setGoal] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("act");
  const [provider, setProvider] = useState("demo");
  const [speaking, setSpeaking] = useState(false);
  const active = !!task && isActive(task.status);
  const approval = task?.status === "waiting_approval" ? task.pending_approval : null;
  const ready = providers.some(p => p.id === provider && p.config.configured);
  const canCreate = !!goal.trim() && !active && !busyAction && !speaking && ready;
  const summon = system?.summon_hotkey;

  useLayoutEffect(() => {
    const element = panel.current!;
    const measure = () => shell.resize(element.offsetHeight);
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    measure();
    return () => observer.disconnect();
  }, [shell]);

  useEffect(() => {
    const focus = () => field.current?.focus();
    focus();
    return shell.onSummon(focus);
  }, [shell]);

  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.repeat || event.isComposing || event.defaultPrevented) return;
      if (active) {
        if (busyAction !== "stop") onControl("stop");
      } else if (!busyAction) shell.hide();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [shell, active, busyAction, onControl]);

  useEffect(() => {
    if (approval) shell.notifyApproval();
  }, [shell, approval?.action_hash]);

  async function submit() {
    if (canCreate && await onCreate({ goal: goal.trim(), mode, provider_id: provider })) {
      setGoal(draft => draft === goal ? "" : draft);
    }
  }

  return (
    <main ref={panel} aria-label="OpenHandrail 悬浮胶囊" className="p-2">
      <section className="overflow-hidden rounded-[24px] border border-ink-950/15 bg-paper-50 shadow-md">
        <header className="capsule-drag flex items-center gap-2 bg-rail-900 px-3.5 py-2 text-white">
          <BrandMark className="size-7" />
          <strong className="text-sm">OpenHandrail</strong>
          <span className="text-xs text-rail-200">沙盒</span>
          <GripHorizontal aria-hidden className="mx-auto size-5 text-rail-200/60" />
          <span className="text-xs text-rail-200">{summon?.enabled ? summon.hotkey_label : "托盘唤起"}</span>
          <button className="focus-ring rounded-lg p-2 hover:bg-white/15" aria-label="打开完整控制台"
            title="打开完整控制台" onClick={shell.console}><PanelsTopLeft className="size-4" /></button>
          <button className="focus-ring rounded-lg p-2 hover:bg-white/15" aria-label="隐藏到托盘"
            title="隐藏到托盘，任务继续" onClick={shell.hide}><X className="size-4" /></button>
        </header>

        <div className="px-4 pt-3 pb-3.5">
          <div className={approval ? "hidden" : "flex items-center gap-3"}>
            <textarea aria-label="任务目标" ref={field} value={goal} rows={1} maxLength={2000}
              className="max-h-36 min-w-0 flex-1 resize-none bg-transparent py-1.5 text-base leading-6 placeholder:text-ink-500 focus:outline-none"
              placeholder="想让我做什么？" onChange={event => setGoal(event.target.value)}
              onKeyDown={event => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  if (!event.repeat) submit();
                }
              }} />
            {active ? (
              <button type="button" onClick={() => onControl("stop")} disabled={busyAction === "stop"}
                className="focus-ring flex items-center gap-1.5 rounded-full bg-danger-600 px-3 py-2.5 text-sm font-bold text-white">
                <Square className="size-3 fill-current" />停止
              </button>
            ) : (
              <button type="button" onClick={submit} disabled={!canCreate} aria-label="开始任务" title="开始任务 (Enter)"
                className="focus-ring grid size-10 shrink-0 place-items-center rounded-full bg-rail-700 text-white disabled:opacity-45">
                <ArrowUp aria-hidden className="size-5" />
              </button>
            )}
          </div>
          <div className={approval ? "hidden" : "mt-2 flex flex-wrap items-center gap-2 text-xs"}>
            <div className="flex rounded-full bg-ink-100 p-0.5" role="group" aria-label="运行模式">
              {(["act", "dry_run", "guide"] as const).map(item => (
                <button key={item} aria-pressed={mode === item} onClick={() => setMode(item)}
                  className={`focus-ring rounded-full px-3 py-1.5 font-semibold ${mode === item ? "bg-white text-rail-700 shadow-sm" : "text-ink-700"}`}>
                  {modeLabel(item)}
                </button>
              ))}
            </div>
            <select aria-label="模型" value={provider} onChange={event => setProvider(event.target.value)}
              className="focus-ring max-w-40 rounded-lg bg-transparent px-1 py-1.5 text-ink-700">
              {providers.map(p => <option key={p.id} value={p.id} disabled={!p.config.configured}>
                {p.id === "demo" ? "演示模型" : p.display_name}{p.config.configured ? "" : " · 未配置"}
              </option>)}
            </select>
            <span className="ml-auto text-ink-500">{active ? "Esc 停止" : "Enter 提交"}</span>
          </div>
          {system?.voice?.enabled && <VoiceButton voice={system.voice} busy={!!busyAction || !!approval} onActive={setSpeaking}
            onText={text => {
              const input = field.current;
              if (!input || input.value.length + text.length > input.maxLength) return false;
              setGoal(input.value + text);
              return true;
            }} />}
          {task && (
            <div role="status" className={approval ? "text-sm" : "mt-3 border-t border-ink-950/10 pt-3 text-sm leading-5"}>
              <div className="flex items-center gap-2">
                <Badge tone={statusTone(task.status)} dot>{statusDetail(task.status, task.verification)}</Badge>
                <span className="min-w-0 truncate" title={task.goal}>{task.goal}</span>
                {approval && <button onClick={() => onControl("stop")} disabled={busyAction === "stop"}
                  className="focus-ring ml-auto shrink-0 rounded-full bg-danger-600 px-3 py-1.5 text-xs font-bold text-white">
                  停止 · Esc
                </button>}
              </div>
              {task.result_summary && <p className="mt-1.5 break-words text-ink-700">{task.result_summary}</p>}
            </div>
          )}
          {(composerError || (actionError && !approval)) &&
            <p role="alert" className="mt-2 text-sm text-danger-700">{composerError || actionError}</p>}
        </div>
        {approval && task && <ApprovalCard compact key={approval.action_hash} taskId={task.id} approval={approval}
          busy={busyAction === "approve" || busyAction === "reject" || busyAction === "stop"}
          error={actionError} onResolve={onResolve} />}
      </section>
    </main>
  );
}
