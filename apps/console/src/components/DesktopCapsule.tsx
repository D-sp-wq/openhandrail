import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUp, AudioLines, GripHorizontal, PanelsTopLeft, Square, X } from "lucide-react";
import { isActive, modeLabel, statusDetail, statusTone } from "../format";
import { capsuleIntent } from "../capsuleIntent";
import { CapsuleProgress } from "./CapsuleProgress";
import type { api } from "../api";
import type { ExecutionMode, Task } from "../types";
import { ApprovalCard } from "./ApprovalCard";
import { Badge } from "./Badge";
import { BrandMark } from "./BrandMark";
import { Button } from "./Button";
import type { OverlayViewProps } from "./OverlayView";
import { VoiceButton } from "./VoiceButton";
import { VoiceDialogue } from "./VoiceDialogue";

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
  onCreate: (input: Parameters<typeof api.createTask>[0], source?: Task, reviewed?: boolean) => Promise<boolean>;
}) {
  const shell = window.handrailWindow!;
  const panel = useRef<HTMLElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const [goal, setGoal] = useState("");
  const [mode, setMode] = useState<ExecutionMode>("act");
  const [provider, setProvider] = useState("demo");
  const [speaking, setSpeaking] = useState(false);
  const [dialogueTask, setDialogueTask] = useState<string | null>(null);
  const dialogue = dialogueTask === (task?.id ?? "") && system?.voice?.state === "ready";
  const [reviseId, setReviseId] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const [cancelApproval, setCancelApproval] = useState(0);
  const [transfer, setTransfer] = useState<string | null>(null);
  // null is single-step. An empty selection must never fall back to all apps.
  const [visionApps, setVisionApps] = useState<string[] | null>(null);
  const [recap, setRecap] = useState(0);
  const askHistory = task?.mode === "act" && task.plan.length > 0 &&
    /^(?:你)?刚才(?:点|做|操作)了什么[？?。]?$/.test(goal.replace(/\s/g, ""));
  const real = !!system?.driver.real_input;
  const selected = providers.find(p => p.id === provider);
  const visionEnabled = real && system?.capsule_vision === true;
  const visual = real && provider !== "demo";
  const choices = providers.filter(p => !real || p.id === "demo" || (visionEnabled && p.supports_image_input));
  const intent = real && !visual ? capsuleIntent(goal) : { goal: goal.trim(), guide: false };
  const apps = system?.allowed_apps ?? [];
  const revision = task?.id === reviseId && task.status === "stopped" && task.can_revise ? task : undefined;
  const active = !!task && isActive(task.status);
  const approval = task?.status === "waiting_approval" ? task.pending_approval : null;
  const scopeChoices = revision ? apps.filter(alias => revision.vision_apps?.includes(alias)) : apps;
  const continuous = visual && mode === "act" && visionApps !== null;
  const scope = continuous ? scopeChoices.filter(alias => visionApps.includes(alias)) : undefined;
  const ready = !!selected?.config.configured && (!visual || (visionEnabled && selected.supports_image_input &&
    !!selected.config.model && !!selected.config.base_url && Number.isInteger(selected.config.revision)));
  const guideOnly = intent.guide && mode === "act";
  const canStart = !!goal.trim() && !active && !busyAction && !speaking && !dialogue && ready &&
    !(revision && guideOnly) && (!continuous || !!scope?.length) &&
    !task?.input_stopping && (!revision?.revision_review_required || reviewed);
  const locked = !!countdown || transfer !== null;
  const canCreate = canStart && !locked;
  // Bind consent to the exact draft and destination. A provider refresh can
  // happen while a previous consent panel or return-to-window timer is open.
  const transferKey = visual && canStart ? JSON.stringify([provider, selected?.config.revision,
    selected?.config.model, selected?.config.base_url, apps, scope, goal, mode, task?.id, revision?.version]) : null;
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
    // A failed interruption or another task taking over must not turn a
    // scoped revision into a fresh continuous task with the old selection.
    if (reviseId && (task?.id !== reviseId || (!active && !revision && !task.input_stopping))) {
      setReviseId(null);
      setVisionApps(null);
    }
  }, [reviseId, task?.id, active, revision, task?.input_stopping]);

  function stop() {
    setCancelApproval(n => n + 1);
    if (busyAction !== "stop") onControl("stop");
  }

  function hide() {
    setDialogueTask(null);
    cancelTransfer();
    setCancelApproval(n => n + 1);
    shell.hide();
  }

  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.repeat || event.isComposing || event.defaultPrevented) return;
      if (locked) cancelTransfer();
      else if (active) stop();
      else if (!busyAction) shell.hide();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [shell, active, busyAction, onControl, locked]);

  useEffect(() => {
    if (approval) shell.notifyApproval();
  }, [shell, approval?.action_hash]);

  async function create() {
    const runMode: ExecutionMode = guideOnly ? "guide" : mode;
    const input = { goal: intent.goal, mode: runMode, provider_id: provider,
      ...(visual ? { vision_revision: selected?.config.revision } : {}),
      ...(scope ? { vision_apps: scope } : {}) };
    if (await (revision?.revision_review_required ? onCreate(input, revision, reviewed) : onCreate(input, revision))) {
      setGoal(draft => draft === goal ? "" : draft);
      setReviseId(null);
      setVisionApps(null);
    }
  }

  function submit() {
    if (dialogue) return;
    if (askHistory && !busyAction && !speaking && !locked) {
      setRecap(n => n + 1);
      setGoal("");
      return;
    }
    if (!canCreate) return;
    if (visual) setTransfer(transferKey);
    else if (real && /^(在当前|高亮)/.test(intent.goal)) setCountdown(3);
    else void create();
  }

  function cancelTransfer() {
    setTransfer(null);
    setCountdown(0);
  }

  useEffect(() => {
    if (!locked) return;
    if (!canStart || transfer !== transferKey) { cancelTransfer(); return; }
    const cancel = () => { if (document.hidden) cancelTransfer(); };
    document.addEventListener("visibilitychange", cancel);
    const timer = countdown ? window.setTimeout(() => {
      if (countdown === 1 && !document.hidden) {
        shell.yieldFocus();
        void create();
      }
      if (countdown === 1) setTransfer(null);
      setCountdown(countdown - 1);
    }, 1000) : undefined;
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", cancel);
    };
  }, [countdown, canStart, transfer, transferKey, locked]);

  function prepareRevision() {
    if (!task) return;
    setReviewed(false);
    setReviseId(task.id);
    setProvider(task.provider_id);
    setMode(task.mode);
    setVisionApps(task.vision_apps?.length ? task.vision_apps : null);
  }

  function revise() {
    prepareRevision();
    if (active) stop();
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
          <button disabled={locked} className="focus-ring rounded-lg p-2 hover:bg-white/15" aria-label="打开完整控制台"
            title="打开完整控制台" onClick={() => { setDialogueTask(null); shell.console(); }}><PanelsTopLeft className="size-4" /></button>
          <button className="focus-ring rounded-lg p-2 hover:bg-white/15" aria-label="隐藏到托盘"
            title="隐藏到托盘，取消倒计时，任务继续" onClick={hide}><X className="size-4" /></button>
        </header>

        <div className="px-4 pt-3 pb-3.5">
          {real && !active && !locked && <div className="mb-2 break-words text-xs leading-5 text-signal-700">
            桌面授权 {apps.join("、")} · {visual ? "视觉规划" : "本地指令"} · 操作逐步审批
            {visual ? <div>{ready ? continuous ? "每轮分析所选范围内的当前窗口，提交前确认截图发送范围。" :
              "仅分析当前已授权窗口，提交前确认截图发送范围。" : "请在完整控制台配置视觉模型，或切回本地指令。"}</div>
            : intent.guide || intent.goal !== goal.trim() ?
              <div className="max-h-24 overflow-auto break-words rounded-lg bg-rail-50 px-2 py-1 text-rail-900">
                {guideOnly && revision ? "定位请先选择「改为新任务」" :
                  `${intent.guide ? "只读定位" : "识别为"} · ${intent.goal}`}
              </div> : null}
            {visionEnabled && !visual && !choices.some(p => p.id !== "demo" && p.config.configured) &&
              <div>在完整控制台配置支持图像输入的模型，即可选择视觉规划。</div>}
          </div>}
          {revision && <div className="mb-2 flex items-center justify-between rounded-xl bg-rail-50 px-3 py-2 text-xs text-rail-900">
            改口 · 已验证 {revision.current_step + (revision.revision?.verified_steps.length ?? 0)} 步，原审批失效。请填写接下来要做的事。
            <button disabled={locked} className="focus-ring shrink-0 font-bold"
              onClick={() => { setReviseId(null); setVisionApps(null); }}>改为新任务</button>
          </div>}
          {revision?.revision_review_required && <label className="mb-2 flex items-start gap-2 rounded-xl bg-signal-100 px-3 py-2 text-sm">
            <input type="checkbox" className="mt-1" checked={reviewed} disabled={locked}
              onChange={event => setReviewed(event.target.checked)} />
            我已核对目标窗口中的文字。已写入的内容不会撤销，只输入接下来需要的文字。
          </label>}
          {transfer && transfer === transferKey && !countdown && selected &&
            <section aria-label="确认视觉规划" className="mb-3 space-y-2 rounded-xl border border-signal-500/30 bg-signal-50 p-3 text-sm leading-5">
              <h2 className="font-semibold">{scope ? "允许本任务连续发送窗口截图吗？" : "允许这次发送窗口截图吗？"}</h2>
              <div className="break-all text-xs text-ink-700">
                {selected.display_name} · {selected.config.model}
                <div className="font-mono" dir="ltr">{selected.config.base_url}</div>
              </div>
              {scope ? <>
                <p className="break-words font-semibold">本任务仅限 {scope.join("、")}</p>
                <p>请在 3 秒内切回所选应用。每轮会向上述模型发送当前授权窗口的截图、控件信息、任务目标和进度，最多发送 8 次。数据可能离开本机。</p>
                <p className="text-xs font-semibold text-signal-700">失败后最多自动重新规划 2 次。每次操作都需预览和单独批准，包括切换应用。</p>
              </> : <>
                <p>确认后有 3 秒切回已授权窗口。目标、窗口截图、控件信息将发送给上述模型，可能离开本机。</p>
                <p className="text-xs font-semibold text-signal-700">{mode === "act" ? "只规划下一步，执行前另行审批。" : "仅提供指导或演练，不执行操作。"}</p>
              </>}
              <div className="flex justify-end gap-2">
                <Button size="sm" variant="secondary" onClick={cancelTransfer}>取消</Button>
                <Button size="sm" variant="amber" onClick={() => setCountdown(3)}>
                  {scope ? "仅本任务允许连续发送" : "仅本次允许发送"}
                </Button>
              </div>
            </section>}
          {!!countdown && <div role="status" className="mb-2 flex justify-between rounded-xl bg-signal-100 px-3 py-2 text-sm">
            请切回目标窗口，{countdown} 秒后{visual ? "截图并发送给模型" : "读取控件"}
            <button className="focus-ring font-bold" onClick={cancelTransfer}>取消</button>
          </div>}
          <div className={approval ? "hidden" : "flex items-center gap-3"}>
            <textarea aria-label="任务目标" ref={field} value={goal} rows={1} maxLength={2000} readOnly={locked}
              className="max-h-36 min-w-0 flex-1 resize-none bg-transparent py-1.5 text-base leading-6 placeholder:text-ink-500 focus:outline-none"
              placeholder={revision ? "输入修改后的目标…" : "想让我做什么？"} onChange={event => setGoal(event.target.value)}
              onKeyDown={event => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  if (event.repeat || dialogue) return;
                  if (!askHistory && active && task.mode === "act" && goal.trim() && !busyAction && !speaking) revise();
                  else submit();
                }
              }} />
            {active ? (
              <button type="button" onClick={stop} disabled={busyAction === "stop"}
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
                <button key={item} disabled={active || !!revision || locked} aria-pressed={(active ? task.mode : mode) === item}
                  onClick={() => { setMode(item); if (item !== mode) setVisionApps(null); }}
                  className={`focus-ring rounded-full px-3 py-1.5 font-semibold ${(active ? task.mode : mode) === item ? "bg-white text-rail-700 shadow-sm" : "text-ink-700"}`}>
                  {modeLabel(item)}
                </button>
              ))}
            </div>
            <select aria-label="模型" disabled={active || (real && !visionEnabled && !visual) || !!revision || locked} value={active ? task.provider_id : provider}
              onChange={event => { setProvider(event.target.value); setVisionApps(null); }}
              className="focus-ring max-w-40 rounded-lg bg-transparent px-1 py-1.5 text-ink-700">
              {choices.map(p => <option key={p.id} value={p.id} disabled={!p.config.configured}>
                {p.id === "demo" ? real ? "本地指令" : "演示模型" : real ? `视觉 · ${p.display_name}` : p.display_name}{p.config.configured ? "" : " · 未配置"}
              </option>)}
            </select>
            <span className="ml-auto text-ink-500">{dialogue ? "Esc 退出对话" : locked ? "Esc 取消" : askHistory ? "Enter 查看记录" :
              active ? task.mode === "act" && goal.trim() ? "Enter 打断改口" : "Esc 停止" :
              visual ? "Enter 核对发送范围" : "Enter 提交"}</span>
          </div>
          {visual && mode === "act" && !active && !locked && (!revision || continuous) &&
            <div className="mt-2 rounded-xl bg-rail-50 px-3 py-2 text-xs leading-5 text-rail-900">
              <label className="flex items-center gap-2 font-semibold">
                <input type="checkbox" className="focus-ring accent-rail-700" checked={continuous} disabled={!!revision}
                  onChange={e => setVisionApps(e.target.checked ? [] : null)} />
                连续视觉规划
                <span className="font-normal">{revision ? "改口可缩小范围" : "最多 8 轮，逐步审批"}</span>
              </label>
              {scope && <fieldset className="mt-1">
                <legend>{scope.length ? "本任务允许的应用，含起始窗口" : "请至少选择一个应用，包含起始窗口"}</legend>
                <div className="mt-1 flex max-h-24 flex-wrap gap-1.5 overflow-auto">
                  {scopeChoices.map(alias => <label key={alias} className="flex items-center gap-1.5 rounded-md bg-white px-2 py-1">
                    <input type="checkbox" checked={scope.includes(alias)} className="focus-ring accent-rail-700"
                      onChange={e => setVisionApps(e.target.checked ? [...scope, alias] : scope.filter(a => a !== alias))} />
                    {alias}
                  </label>)}
                </div>
              </fieldset>}
            </div>}
          {system?.voice?.enabled && !dialogue && <VoiceButton key={task?.id} voice={system.voice}
            busy={locked || (!!busyAction && !(speaking && busyAction === "stop"))}
            onActive={setSpeaking}
            onInterrupt={active && task.mode === "act" ? stop : undefined}
            onText={(text, interrupted) => {
              const input = field.current;
              if (!input || input.value.length + text.length > input.maxLength) return false;
              if (interrupted) prepareRevision();
              setGoal(input.value + text);
              return true;
            }} />}
          {system?.voice?.state === "ready" && (dialogue ?
            <VoiceDialogue language={system.voice.language} providers={providers} task={task}
              streaming={system.voice.streaming === true}
              onClose={() => setDialogueTask(null)} onStop={stop}
              onDraft={(text, correction) => {
                const input = field.current;
                if (!input || input.value.length + text.length > input.maxLength) return false;
                if (correction) prepareRevision();
                setGoal(input.value + text);
                return true;
              }} /> :
            <button className="focus-ring mt-1 inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-semibold text-rail-700 hover:bg-rail-50 disabled:opacity-50"
              disabled={locked || speaking || !!busyAction || task?.input_stopping}
              onClick={() => { setCancelApproval(n => n + 1); setDialogueTask(task?.id ?? ""); }}>
              <AudioLines aria-hidden className="size-4" />语音对话
            </button>)}
          {task && (
            <div role="status" className={approval ? "text-sm" : "mt-3 border-t border-ink-950/10 pt-3 text-sm leading-5"}>
              <div className="flex items-center gap-2">
                <Badge tone={statusTone(task.status)} dot>{statusDetail(task.status, task.verification)}</Badge>
                <span className="min-w-0 truncate" title={task.goal}>{task.goal}</span>
                {!revision && ((active && task.mode === "act") || (task.status === "stopped" && task.can_revise)) &&
                  <button disabled={!!busyAction || locked || speaking} onClick={revise}
                    className="focus-ring shrink-0 rounded-full bg-rail-100 px-3 py-1.5 text-xs font-bold text-rail-900">
                    {active ? "打断改口" : "改口继续"}
                  </button>}
                {approval && <button onClick={stop} disabled={busyAction === "stop"}
                  className="focus-ring ml-auto shrink-0 rounded-full bg-danger-600 px-3 py-1.5 text-xs font-bold text-white">
                  {dialogue ? "停止任务" : "停止 · Esc"}
                </button>}
              </div>
              {!!task.vision_apps?.length && <div className="mt-1.5 break-words text-xs leading-5 text-rail-900">
                <p className="font-semibold">连续规划 {task.vision_rounds ?? 0}/8 轮 · 自动重新规划 {task.vision_retries ?? 0}/2 次</p>
                <p>任务范围 {task.vision_apps.join("、")}</p>
              </div>}
              {task.result_summary && <p className="mt-1.5 break-words text-ink-700">{task.result_summary}</p>}
              {task.status === "failed" && task.error_message && task.error_message !== task.result_summary &&
                <p className="mt-1 break-words text-xs text-danger-700">{task.error_message}</p>}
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
          cancelCountdown={cancelApproval}
          busy={dialogue || speaking || busyAction === "approve" || busyAction === "reject" || busyAction === "stop"}
          error={actionError} onResolve={onResolve} />}
      </section>
    </main>
  );
}
