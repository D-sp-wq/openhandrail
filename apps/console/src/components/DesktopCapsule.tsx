import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUp, GripHorizontal, PanelsTopLeft, Square, X } from "lucide-react";
import { isActive, modeLabel, statusDetail, statusTone } from "../format";
import { capsuleIntent } from "../capsuleIntent";
import { CapsuleProgress } from "./CapsuleProgress";
import type { ExecutionMode, Task } from "../types";
import { ApprovalCard } from "./ApprovalCard";
import { Badge } from "./Badge";
import { BrandMark } from "./BrandMark";
import type { OverlayViewProps } from "./OverlayView";
import { VoiceButton } from "./VoiceButton";

declare global {
  interface Window {
    handrailWindow?: {
      hide(): void;
      yieldFocus(): void;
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
  onCreate: (input: Parameters<OverlayViewProps["onCreate"]>[0], source?: Task, reviewed?: boolean) => Promise<boolean>;
}) {
  const shell = window.handrailWindow!;
  const panel = useRef<HTMLElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const [goal, setGoal] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("act");
  const [provider, setProvider] = useState("demo");
  const [speaking, setSpeaking] = useState(false);
  const [reviseId, setReviseId] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const [recap, setRecap] = useState(0);
  const askHistory = task?.mode === "act" && task.plan.length > 0 &&
    /^(?:你)?刚才(?:点|做|操作)了什么[？?。]?$/.test(goal.replace(/\s/g, ""));
  const real = !!system?.driver.real_input;
  const intent = real ? capsuleIntent(goal) : { goal: goal.trim(), guide: false };
  const apps = system?.allowed_apps ?? [];
  const example = apps.includes("notepad")
    ? "在当前记事本输入“会议记录”" : apps.includes("charmap") ? "打开字符映射表" : "打开画图";
  const revision = task?.id === reviseId && task.status === "stopped" && task.can_revise ? task : undefined;
  const active = !!task && isActive(task.status);
  const approval = task?.status === "waiting_approval" ? task.pending_approval : null;
  const ready = providers.some(p => p.id === provider && p.config.configured);
  const guideOnly = intent.guide && mode === "act";
  const canCreate = !!goal.trim() && !active && !busyAction && !speaking && ready && !countdown &&
    !(revision && guideOnly) &&
    !task?.input_stopping && (!revision?.revision_review_required || reviewed);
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
    if (revision) field.current?.focus();
  }, [revision?.id]);

  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.repeat || event.isComposing || event.defaultPrevented) return;
      if (countdown) setCountdown(0);
      else if (active) {
        if (busyAction !== "stop") onControl("stop");
      } else if (!busyAction) shell.hide();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [shell, active, busyAction, onControl, countdown]);

  useEffect(() => {
    if (approval) shell.notifyApproval();
  }, [shell, approval?.action_hash]);

  async function create() {
    const runMode: ExecutionMode = guideOnly ? "guide" : mode;
    const input = { goal: intent.goal, mode: runMode, provider_id: provider };
    if (await (revision?.revision_review_required ? onCreate(input, revision, reviewed) : onCreate(input, revision))) {
      setGoal(draft => draft === goal ? "" : draft);
      setReviseId(null);
    }
  }

  function submit() {
    if (askHistory && !busyAction && !speaking && !countdown) {
      setRecap(n => n + 1);
      setGoal("");
      return;
    }
    if (!canCreate) return;
    if (real && /^(在当前|高亮)/.test(intent.goal)) setCountdown(3);
    else void create();
  }

  useEffect(() => {
    if (!countdown) return;
    if (active || busyAction) { setCountdown(0); return; }
    const cancel = () => { if (document.hidden) setCountdown(0); };
    document.addEventListener("visibilitychange", cancel);
    const timer = window.setTimeout(() => {
      if (countdown === 1 && !document.hidden) {
        shell.yieldFocus();
        void create();
      }
      setCountdown(countdown - 1);
    }, 1000);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", cancel);
    };
  }, [countdown, active, busyAction]);

  function prepareRevision() {
    if (!task) return;
    setReviewed(false);
    setReviseId(task.id);
    setProvider(task.provider_id);
    setMode(task.mode);
  }

  function revise() {
    prepareRevision();
    if (active) onControl("stop");
  }

  return (
    <main ref={panel} aria-label="OpenHandrail 悬浮胶囊" className="p-2">
      <section className="overflow-hidden rounded-[24px] border border-ink-950/15 bg-paper-50 shadow-md">
        <header className="capsule-drag flex items-center gap-2 bg-rail-900 px-3.5 py-2 text-white">
          <BrandMark className="size-7" />
          <strong className="text-sm">OpenHandrail</strong>
          <span className={real ? "rounded bg-danger-600 px-2 py-1 text-xs font-bold" : "text-xs text-rail-200"}>
            {real ? "真实桌面" : "沙盒"}
          </span>
          <GripHorizontal aria-hidden className="mx-auto size-5 text-rail-200/60" />
          <span className="text-xs text-rail-200">{summon?.enabled ? summon.hotkey_label : "托盘唤起"}</span>
          <button disabled={!!countdown} className="focus-ring rounded-lg p-2 hover:bg-white/15" aria-label="打开完整控制台"
            title="打开完整控制台" onClick={shell.console}><PanelsTopLeft className="size-4" /></button>
          <button className="focus-ring rounded-lg p-2 hover:bg-white/15" aria-label="隐藏到托盘"
            title="隐藏到托盘，任务继续" onClick={shell.hide}><X className="size-4" /></button>
        </header>

        <div className="px-4 pt-3 pb-3.5">
          {real && !approval && <div className="mb-2 text-xs leading-5 text-signal-700">
            本次授权 {apps.join("、")} · 仅本地指令，操作逐步审批
            {intent.guide || intent.goal !== goal.trim() ?
              <div className="max-h-24 overflow-auto break-words rounded-lg bg-rail-50 px-2 py-1 text-rail-900">
                {guideOnly && revision ? "定位请先选择「改为新任务」" :
                  `${intent.guide ? "只读定位" : "识别为"} · ${intent.goal}`}
              </div> :
              <div>{mode === "act" ? `示例：${example}，也可以问“编辑区在哪里？”` : "示例：高亮“编辑区”或高亮“控件名称”，提交后切回目标。"}</div>}
          </div>}
          {revision && <div className="mb-2 flex items-center justify-between rounded-xl bg-rail-50 px-3 py-2 text-xs text-rail-900">
            改口 · 已验证 {revision.current_step + (revision.revision?.verified_steps.length ?? 0)} 步，原审批失效。请填写接下来要做的事。
            <button disabled={!!countdown} className="focus-ring shrink-0 font-bold" onClick={() => setReviseId(null)}>改为新任务</button>
          </div>}
          {revision?.revision_review_required && <label className="mb-2 flex items-start gap-2 rounded-xl bg-signal-100 px-3 py-2 text-sm">
            <input type="checkbox" className="mt-1" checked={reviewed} disabled={!!countdown}
              onChange={event => setReviewed(event.target.checked)} />
            我已核对记事本中的文字。已写入的内容不会撤销，只输入接下来需要的文字。
          </label>}
          {!!countdown && <div role="status" className="mb-2 flex justify-between rounded-xl bg-signal-100 px-3 py-2 text-sm">
            请切回目标窗口，{countdown} 秒后读取控件
            <button className="focus-ring font-bold" onClick={() => setCountdown(0)}>取消</button>
          </div>}
          <div className={approval ? "hidden" : "flex items-center gap-3"}>
            <textarea aria-label="任务目标" ref={field} value={goal} rows={1} maxLength={2000} readOnly={!!countdown}
              className="max-h-36 min-w-0 flex-1 resize-none bg-transparent py-1.5 text-base leading-6 placeholder:text-ink-500 focus:outline-none"
              placeholder={revision ? "输入修改后的目标…" : "想让我做什么？"} onChange={event => setGoal(event.target.value)}
              onKeyDown={event => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  if (event.repeat) return;
                  if (!askHistory && active && task.mode === "act" && goal.trim() && !busyAction && !speaking) revise();
                  else submit();
                }
              }} />
            {active ? (
              <button type="button" onClick={() => onControl("stop")} disabled={busyAction === "stop"}
                className="focus-ring flex items-center gap-1.5 rounded-full bg-danger-600 px-3 py-2.5 text-sm font-bold text-white">
                <Square className="size-3 fill-current" />停止
              </button>
            ) : (
              <button type="button" onClick={submit} disabled={!canCreate} aria-label={revision ? "提交改口" : "开始任务"} title="提交 (Enter)"
                className="focus-ring grid size-10 shrink-0 place-items-center rounded-full bg-rail-700 text-white disabled:opacity-45">
                <ArrowUp aria-hidden className="size-5" />
              </button>
            )}
          </div>
          <div className={approval ? "hidden" : "mt-2 flex flex-wrap items-center gap-2 text-xs"}>
            <div className="flex rounded-full bg-ink-100 p-0.5" role="group" aria-label="运行模式">
              {(["act", "dry_run", "guide"] as const).map(item => (
                <button key={item} disabled={!!revision || !!countdown} aria-pressed={mode === item} onClick={() => setMode(item)}
                  className={`focus-ring rounded-full px-3 py-1.5 font-semibold ${mode === item ? "bg-white text-rail-700 shadow-sm" : "text-ink-700"}`}>
                  {modeLabel(item)}
                </button>
              ))}
            </div>
            <select aria-label="模型" disabled={real || !!revision} value={provider} onChange={event => setProvider(event.target.value)}
              className="focus-ring max-w-40 rounded-lg bg-transparent px-1 py-1.5 text-ink-700">
              {providers.map(p => <option key={p.id} value={p.id} disabled={!p.config.configured}>
                {p.id === "demo" ? real ? "本地指令" : "演示模型" : p.display_name}{p.config.configured ? "" : " · 未配置"}
              </option>)}
            </select>
            <span className="ml-auto text-ink-500">{askHistory ? "Enter 查看记录" :
              active ? task.mode === "act" && goal.trim() ? "Enter 打断改口" : "Esc 停止" : "Enter 提交"}</span>
          </div>
          {system?.voice?.enabled && <VoiceButton key={task?.id} voice={system.voice}
            busy={!!countdown || (!!busyAction && !(speaking && busyAction === "stop"))}
            onActive={setSpeaking}
            onInterrupt={active && task.mode === "act" ? () => onControl("stop") : undefined}
            onText={(text, interrupted) => {
              const input = field.current;
              if (!input || input.value.length + text.length > input.maxLength) return false;
              if (interrupted) prepareRevision();
              setGoal(input.value + text);
              return true;
            }} />}
          {task && (
            <div role="status" className={approval ? "text-sm" : "mt-3 border-t border-ink-950/10 pt-3 text-sm leading-5"}>
              <div className="flex items-center gap-2">
                <Badge tone={statusTone(task.status)} dot>{statusDetail(task.status, task.verification)}</Badge>
                <span className="min-w-0 truncate" title={task.goal}>{task.goal}</span>
                {!revision && ((active && task.mode === "act") || (task.status === "stopped" && task.can_revise)) &&
                  <button disabled={!!busyAction || !!countdown || speaking} onClick={revise}
                    className="focus-ring shrink-0 rounded-full bg-rail-100 px-3 py-1.5 text-xs font-bold text-rail-900">
                    {active ? "打断改口" : "改口继续"}
                  </button>}
                {approval && <button onClick={() => onControl("stop")} disabled={busyAction === "stop"}
                  className="focus-ring ml-auto shrink-0 rounded-full bg-danger-600 px-3 py-1.5 text-xs font-bold text-white">
                  停止 · Esc
                </button>}
              </div>
              {task.result_summary && <p className="mt-1.5 break-words text-ink-700">{task.result_summary}</p>}
              <CapsuleProgress key={task.id} task={task} request={recap} />
              {task.input_stopping && <p>正在确认已发送的文字，请稍候…</p>}
              {!task.input_stopping && task.status === "stopped" && task.mode === "act" && task.can_revise === false &&
                <p className="mt-1 text-xs text-signal-700">当前进度无法安全续接，请先核对已发生的操作，再新建任务。</p>}
              {task.mode !== "act" && task.plan.map(step =>
                <p className="mt-1 break-words text-xs text-ink-700" key={step.index}>{step.index + 1}. {step.title} · {step.result_summary}</p>)}
            </div>
          )}
          {(composerError || (actionError && !approval)) &&
            <p role="alert" className="mt-2 text-sm text-danger-700">{composerError || actionError}</p>}
        </div>
        {approval && task && <ApprovalCard compact key={approval.action_hash} taskId={task.id} approval={approval}
          busy={speaking || busyAction === "approve" || busyAction === "reject" || busyAction === "stop"}
          error={actionError} onResolve={onResolve} />}
      </section>
    </main>
  );
}
