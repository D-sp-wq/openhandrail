import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowRight,
  CircleAlert,
  ListChecks,
  Play,
  ScanEye,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import type { ExecutionMode, ProviderInfo, SystemInfo } from "../types";
import { WindowCapture } from "./WindowCapture";
import { modeLabel } from "../format";
import { Badge } from "./Badge";
import { Button } from "./Button";
import { Dictation } from "./Dictation";
import { VoiceButton } from "./VoiceButton";
import { Workbench } from "./Workbench";

interface TaskComposerProps {
  initialDraft?: { goal: string; providerId: string; mode: ExecutionMode };
  vision?: SystemInfo["vision"];
  driverId?: string;
  allowedApps?: string[];
  providers: ProviderInfo[];
  realInput: boolean;
  dictation?: boolean;
  voice?: SystemInfo["voice"];
  busy: boolean;
  error: string | null;
  /** 紧凑悬浮模式：隐藏首屏入口、侧栏与设置入口，只留任务输入。 */
  compact?: boolean;
  onCreate: (input: { goal: string; mode: ExecutionMode; provider_id: string }) => void;
  onOpenSettings: (providerId: string) => void;
}

interface ModeOption {
  value: ExecutionMode;
  icon: LucideIcon;
}

const MODE_OPTIONS: ModeOption[] = [
  { value: "act", icon: Play },
  { value: "dry_run", icon: ScanEye },
  { value: "guide", icon: ListChecks },
];

const preferenceKey = "openhandrail.lastProvider";

export function alternativeProvider(providers: ProviderInfo[]) {
  const real = providers.filter(p => p.id !== "demo");
  return real.find(p => p.config.configured) ?? real[0];
}

function endpoint(provider: ProviderInfo) {
  try { return new URL(provider.config.base_url || provider.default_base_url).origin; }
  catch { return ""; }
}

function preference(provider: ProviderInfo) {
  // Older servers cannot identify custom paths. Never restore these by origin alone.
  const { base_url, endpoint_id, model, revision } = provider.config;
  if (!endpoint_id && base_url && base_url !== provider.default_base_url) return "";
  return JSON.stringify([provider.id, model, endpoint(provider), endpoint_id ?? "default", revision]);
}

function preferredProvider(providers: ProviderInfo[]) {
  try {
    const saved = localStorage.getItem(preferenceKey);
    const match = providers.find(p => saved && p.config.configured && preference(p) === saved);
    if (match) return match.id;
  } catch { /* Storage is optional. */ }
  return providers.find(p => p.id === "demo")?.id ?? providers[0]?.id ?? "";
}

export function TaskComposer({
  initialDraft, vision, driverId = "sandbox", allowedApps = [],
  providers,
  realInput,
  dictation,
  voice,
  busy,
  error,
  compact = false,
  onCreate,
  onOpenSettings,
}: TaskComposerProps) {
  const [goal, setGoal] = useState(initialDraft?.goal ?? "");
  const alternative = alternativeProvider(providers);
  const goalField = useRef<HTMLTextAreaElement>(null);
  const [listening, setListening] = useState(false);
  const [workspace, setWorkspace] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [mode, setMode] = useState<ExecutionMode>(initialDraft?.mode ?? "act");
  const [providerId, setProviderId] = useState(() => compact ? "demo" : initialDraft?.providerId ?? preferredProvider(providers));

  useEffect(() => {
    if (providers.length > 0 && !providers.some((provider) => provider.id === providerId)) {
      setProviderId(preferredProvider(providers));
    }
  }, [providers, providerId]);

  const selectedProvider = useMemo(
    () => providers.find((provider) => provider.id === providerId) ?? null,
    [providers, providerId],
  );
  const providerReady = Boolean(selectedProvider?.config.configured);
  const trimmedGoal = goal.trim();
  const canSubmit = trimmedGoal.length > 0 && providerReady && !busy && !listening && !speaking;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit) return;
    if (!compact && selectedProvider) {
      try { localStorage.setItem(preferenceKey, preference(selectedProvider)); } catch { /* Storage is optional. */ }
    }
    onCreate({ goal: trimmedGoal, mode, provider_id: providerId });
  };

  return (
    <div className={compact ? "w-full" : "mx-auto w-full max-w-[860px] px-4 pb-16 pt-8 sm:px-6 lg:px-10 lg:pt-14"}>
      {!compact && <nav aria-label="任务类型" className="mb-5 flex flex-wrap gap-1 rounded-2xl border border-ink-950/10 bg-white/60 p-1.5 sm:w-fit">
        {["桌面任务", "网页与文档"].map((name, index) =>
          <button type="button" key={name} disabled={busy || listening || speaking}
            aria-pressed={workspace === !!index} onClick={() => setWorkspace(!!index)}
            className="focus-ring grow rounded-xl px-5 py-2 text-sm font-semibold text-ink-700 hover:bg-rail-50 aria-pressed:bg-rail-900 aria-pressed:text-white">
            {name}
          </button>)}
      </nav>}
      {!compact && <div hidden={!workspace}>
        <Workbench active={workspace} providers={providers} onSettings={onOpenSettings} />
      </div>}
      <div className="animate-rise" hidden={workspace}>
        <form
          onSubmit={handleSubmit}
          className={compact ? "rounded-[1.5rem] border border-ink-950/10 bg-paper-50/95 p-4 shadow-lift backdrop-blur-sm sm:p-5" : "rounded-[1.75rem] border border-ink-950/10 bg-paper-50/95 p-5 shadow-lift backdrop-blur-sm sm:p-7"}
          aria-label="创建新任务"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <label htmlFor="task-goal" className="text-sm font-semibold text-ink-800">
              任务目标
            </label>
            <Badge tone={realInput ? "red" : "green"} dot>
              {realInput ? "真实桌面" : driverId === "sandbox" ? "沙盒" : "只读观察"}
            </Badge>
          </div>

          {!compact && !realInput ? (
            <div className="mt-4">
              <Button
                variant="amber"
                disabled={busy || speaking || listening}
                onClick={() =>
                  onCreate({
                    goal: "在便签写入“周报要点”并保存草稿，然后给团队发送消息：周报已更新",
                    mode: "act",
                    provider_id: "demo",
                  })
                }
              >
                <Play className="size-4" aria-hidden="true" />
                免 Key 一键体验
              </Button>
            </div>
          ) : null}

          <div className="mt-4">
            <div className="mb-2 flex items-center justify-end gap-3">
              <span className="font-mono text-[11px] text-ink-500" aria-live="polite">
                {goal.length} / 2000
              </span>
            </div>
            <textarea
              ref={goalField}
              id="task-goal"
              name="goal"
              rows={compact ? 3 : 4}
              maxLength={2000}
              value={goal}
              onChange={(event) => setGoal(event.target.value)}
              placeholder="输入任务…"
              className="w-full resize-y rounded-2xl border border-ink-950/15 bg-white px-4 py-3.5 text-[15px] leading-7 text-ink-950 placeholder:text-ink-500/55 focus:border-rail-500 focus:outline-none focus:ring-4 focus:ring-rail-500/10"
            />
            {(compact || voice?.enabled) && (
              <VoiceButton voice={voice} busy={busy || listening} onActive={setSpeaking}
                onText={text => {
                  const field = goalField.current;
                  if (!field || field.value.length + text.length > field.maxLength) return false;
                  setGoal(field.value + text);
                  return true;
                }} />
            )}
            {dictation && <Dictation busy={busy || speaking} onListen={setListening}
              onText={text => setGoal(previous => (previous + text).slice(0, 2000))} />}
          </div>

          {realInput && allowedApps.length > 0 &&
            <div className="mt-4 space-y-2 text-xs leading-5">
              <strong>已注册的应用和窗口</strong>
              <div className="flex flex-wrap gap-2">
                {allowedApps.map(a =>
                  <Button key={a} variant="secondary" size="sm" onClick={() =>
                    setGoal(g => g + (g ? "，然后" : "") + "打开" + a)}>加入步骤 · {a}</Button>)}
              </div>
              <p>别名后可加「并输入“文字”」或「并向“控件名”输入“文字”」。最后一步可用「并点击“按钮名”」。</p>
            </div>}
          {vision && <WindowCapture vision={vision} canWrite={allowedApps.includes("notepad")}
            draft={value => { setGoal(value); setProviderId("demo"); setMode("dry_run"); }} />}
          <fieldset className="mt-6">
            <legend className="text-sm font-semibold text-ink-800">运行模式</legend>
            <div className="mt-2 flex flex-wrap gap-1.5 rounded-2xl border border-ink-950/10 bg-white/60 p-1.5" role="radiogroup" aria-label="运行模式">
              {MODE_OPTIONS.map((option) => {
                const Icon = option.icon;
                const selected = mode === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    onClick={() => setMode(option.value)}
                    className={`focus-ring flex flex-1 items-center justify-center gap-2 rounded-xl px-3 py-2.5 text-sm font-bold transition ${
                      selected
                        ? "bg-rail-50 text-rail-700 shadow-[inset_0_0_0_1px_var(--color-rail-500)]"
                        : "text-ink-500 hover:bg-white hover:text-ink-950"
                    }`}
                  >
                    <Icon className="size-4 shrink-0" aria-hidden="true" />
                    {modeLabel(option.value)}
                  </button>
                );
              })}
            </div>
          </fieldset>

          <div className="mt-6 rounded-2xl border border-ink-950/10 bg-white/65 p-4">
            <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
              <div className="min-w-0">
                <label htmlFor="provider-select" className="text-sm font-semibold text-ink-800">
                  模型
                </label>
                <select
                  id="provider-select"
                  value={providerId}
                  onChange={(event) => setProviderId(event.target.value)}
                  className="mt-2 h-11 w-full rounded-xl border border-ink-950/15 bg-white px-3 text-sm font-medium text-ink-950 focus:border-rail-500 focus:outline-none focus:ring-4 focus:ring-rail-500/10"
                >
                  {providers.map((provider) => (
                    <option key={provider.id} value={provider.id}>
                      {provider.display_name}
                      {provider.config.configured ? "" : "（未配置）"}
                    </option>
                  ))}
                </select>
              </div>
              {!compact ? (
                <Button variant="secondary" onClick={() => onOpenSettings(providerId)}>
                  <SlidersHorizontal className="size-4" aria-hidden="true" />
                  模型设置
                </Button>
              ) : null}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-500">
              {selectedProvider?.id === "demo" ? (
                <Badge tone="green" dot>
                  演示模式 · 仅支持内置任务
                </Badge>
              ) : selectedProvider && selectedProvider.config.configured ? (
                <>
                  <Badge tone="green" dot>
                    已配置
                  </Badge>
                  <span className="font-mono text-ink-700">{selectedProvider.config.model}</span>
                  <span>{endpoint(selectedProvider)}</span>
                </>
              ) : (
                <>
                  <Badge tone="amber" dot>
                    未配置
                  </Badge>
                  <span>{compact ? "该 Provider 未配置；请打开完整控制台的“模型设置”填写模型 ID 与凭据。" : "先在“模型设置”中填写模型 ID 与凭据，再发起真实模型任务。"}</span>
                </>
              )}
              {selectedProvider && selectedProvider.id !== "demo" ? (
                <span className="w-full text-ink-500/90">
                  将向所选服务发送任务目标及当前驱动的观察信息，请确认其中不含敏感内容。
                </span>
              ) : null}
            </div>
          </div>

          {error ? (
            <div
              role="alert"
              className="mt-4 flex items-start gap-2.5 rounded-2xl border border-danger-500/25 bg-danger-50 px-4 py-3 text-sm leading-6 text-danger-700"
            >
              <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
              {!compact && providerId === "demo" && alternative && (
                <Button variant="secondary" onClick={() => alternative.config.configured ? setProviderId(alternative.id) : onOpenSettings(alternative.id)}>
                  {alternative.config.configured ? "切换至 " + alternative.display_name : "配置其他模型"}
                </Button>
              )}
            </div>
          ) : null}

          <div className="mt-6 flex justify-end">
            <Button type="submit" variant="amber" size="lg" disabled={!canSubmit} className="sm:min-w-44">
              {busy ? "正在创建…" : "开始任务"}
              <ArrowRight className="size-4" aria-hidden="true" />
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
