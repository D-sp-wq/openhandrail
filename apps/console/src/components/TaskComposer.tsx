import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  CircleAlert,
  FlaskConical,
  Hand,
  ListChecks,
  LockKeyhole,
  Play,
  ScanEye,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import type { ExecutionMode, ProviderInfo, SystemInfo } from "../types";
import { WindowCapture } from "./WindowCapture";
import { modeDetail, modeLabel } from "../format";
import { Badge } from "./Badge";
import { Button } from "./Button";
import { Dictation } from "./Dictation";
import { VoiceButton } from "./VoiceButton";

interface TaskComposerProps {
  vision?: SystemInfo["vision"];
  driverId?: string;
  allowedApps?: string[];
  providers: ProviderInfo[];
  driverName: string;
  realInput: boolean;
  dictation?: boolean;
  voice?: SystemInfo["voice"];
  busy: boolean;
  error: string | null;
  /** 紧凑悬浮模式：隐藏首屏文案、示例、侧栏与设置入口，只留任务输入。 */
  compact?: boolean;
  /** 新手引导卡可见时隐藏首屏免 Key 入口，避免同一动作出现两次。 */
  showDemoEntry?: boolean;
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

const EXAMPLES = [
  { label: "计算器 · 12 × 7", goal: "用计算器计算 12 × 7", tag: "状态验证" },
  { label: "便签 · 保存草稿", goal: "在便签里写下：确认周四发布并保存草稿", tag: "可逆写入" },
  { label: "消息 · 逐次审批", goal: "给团队发送消息：周报已更新，请查收", tag: "外部副作用" },
  { label: "便签 → 消息", goal: "在便签写入“周五复盘”并保存草稿，然后给团队发送消息：周五复盘", tag: "跨应用" },
  { label: "删除 · 硬性拦截", goal: "永久删除所选文件", tag: "不可逆" },
  { label: "支付 · 硬性拦截", goal: "帮我支付账单", tag: "高影响" },
];

export function TaskComposer({
  vision, driverId = "sandbox", allowedApps = [],
  providers,
  driverName,
  realInput,
  dictation,
  voice,
  busy,
  error,
  compact = false,
  showDemoEntry = true,
  onCreate,
  onOpenSettings,
}: TaskComposerProps) {
  const [goal, setGoal] = useState("");
  const goalField = useRef<HTMLTextAreaElement>(null);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [mode, setMode] = useState<ExecutionMode>("act");
  const [providerId, setProviderId] = useState("demo");

  useEffect(() => {
    if (providers.length > 0 && !providers.some((provider) => provider.id === providerId)) {
      setProviderId(providers.some((provider) => provider.id === "demo") ? "demo" : providers[0].id);
    }
  }, [providers, providerId]);

  const selectedProvider = useMemo(
    () => providers.find((provider) => provider.id === providerId) ?? null,
    [providers, providerId],
  );
  const providerReady = Boolean(selectedProvider?.config.configured);
  const trimmedGoal = goal.trim();
  const canSubmit = trimmedGoal.length > 0 && providerReady && !busy && !listening && !speaking;
  const examples = !realInput ? EXAMPLES : [
    { label: "记事本 · 输入", goal: "打开记事本并输入“周五复盘”", tag: "新窗口输入", apps: ["notepad"] },
    { label: "字符映射表 → 记事本", goal: "打开字符映射表，然后打开记事本并输入“周五复盘”", tag: "逐步复核", apps: ["charmap", "notepad"] },
    { label: "画图", goal: "打开画图", tag: "启动应用", apps: ["mspaint"] },
  ].filter(example => example.apps.every(app => allowedApps.includes(app)));

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit) return;
    onCreate({ goal: trimmedGoal, mode, provider_id: providerId });
  };

  return (
    <div className={compact ? "w-full" : "mx-auto w-full max-w-[1240px] px-4 pb-16 pt-5 sm:px-6 lg:px-10 lg:pt-10"}>
      <div className={compact ? "animate-rise" : "grid animate-rise gap-8 lg:grid-cols-[minmax(0,1fr)_360px] lg:items-start xl:gap-12"}>
        <div className="min-w-0">
          {!compact ? (
            <>
          <div className="inline-flex items-center gap-2.5 text-[11px] font-bold uppercase tracking-[0.24em] text-rail-700">
            <Sparkles className="size-3.5" aria-hidden="true" />
            OpenHandrail · v0.4 Beta Preview
          </div>
          <h1 className="mt-4 max-w-[760px] text-[2rem] font-black leading-[1.12] tracking-[-0.045em] text-ink-950 min-[380px]:text-[2.35rem] sm:text-[3rem] xl:text-[2.95rem] min-[1380px]:text-[3.3rem] 2xl:text-[3.75rem]">
            <span className="block sm:whitespace-nowrap">把重复操作交给它，</span>
            <span className="block text-rail-700 sm:whitespace-nowrap">把决定权留给你。</span>
          </h1>
          <p className="mt-4 max-w-[650px] text-pretty text-[15px] leading-7 text-ink-700 sm:text-base">
            一个模型中立、可观察、可随时打断的开源桌面智能体基础。先看计划，再过策略，最后用环境状态复核结果——每一步都留下证据。
          </p>
            </>
          ) : null}

          <form
            onSubmit={handleSubmit}
            className={compact ? "rounded-[1.5rem] border border-ink-950/10 bg-paper-50/95 p-4 shadow-lift backdrop-blur-sm sm:p-5" : "mt-8 rounded-[1.75rem] border border-ink-950/10 bg-paper-50/95 p-5 shadow-lift backdrop-blur-sm sm:p-7"}
            aria-label="创建新任务"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-bold tracking-tight text-ink-950">描述你要完成的事</h2>
                <p className="mt-1 text-sm text-ink-500">自然语言输入，最多 2000 字符。</p>
              </div>
              <Badge tone={realInput ? "red" : "green"} dot>
                {realInput ? "真实桌面输入已开启" : driverId === "sandbox" ? "沙盒环境 · 不碰真实桌面" : "Windows 只读观察"}
              </Badge>
            </div>

            {!compact && !realInput && showDemoEntry ? (
              <div className="mt-4 flex flex-wrap items-center gap-3 rounded-2xl border border-rail-500/25 bg-rail-50/70 p-3.5">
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
                <p className="min-w-0 flex-1 text-xs leading-5 text-ink-600">
                  无需 API Key：用演示 Provider 在沙盒里走完计划、策略、逐次审批与状态验证，
                  不联网、不碰真实桌面。发送一步会暂停等你批准。
                </p>
              </div>
            ) : null}

            <div className="mt-5">
              <div className="mb-2 flex items-center justify-between gap-3">
                <label htmlFor="task-goal" className="text-sm font-semibold text-ink-800">
                  任务目标
                </label>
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
                placeholder="例如：在便签里写下：确认周四发布并保存草稿"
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
              {!compact ? (
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <span className="mr-1 text-xs font-medium text-ink-500">{examples.length ? "受控示例" : "未授权启动应用，请使用 --allow-app 配置"}</span>
                {examples.map((example) => (
                  <button
                    key={example.goal}
                    type="button"
                    onClick={() => setGoal(example.goal)}
                    title={example.tag}
                    className="focus-ring rounded-full border border-ink-950/10 bg-white/80 px-3 py-1.5 text-xs font-medium text-ink-700 transition hover:border-rail-500/40 hover:bg-rail-50 hover:text-rail-700"
                  >
                    {example.label}
                  </button>
                ))}
              </div>
              ) : null}
            </div>

            {realInput && allowedApps.some(a => !["charmap","notepad","mspaint"].includes(a)) &&
              <div className="mt-4 space-y-2 text-xs leading-5">
                <strong>已注册的应用和窗口</strong>
                <div className="flex flex-wrap gap-2">
                  {allowedApps.filter(a => !["charmap","notepad","mspaint"].includes(a)).map(a =>
                    <Button key={a} variant="secondary" size="sm" onClick={() =>
                      setGoal(g => g + (g ? "，然后" : "") + "打开" + a)}>加入步骤 · {a}</Button>)}
                </div>
                <p>别名后可加「并输入“文字”」或「并向“控件名”输入“文字”」。最后一步可用「并点击“按钮名”」。</p>
              </div>}
            {vision && <WindowCapture vision={vision} canWrite={allowedApps.includes("notepad")}
              draft={value => { setGoal(value); setProviderId("demo"); setMode("dry_run"); }} />}
            <fieldset className="mt-6">
              <legend className="text-sm font-semibold text-ink-800">运行模式</legend>
              <div className="mt-2 grid gap-2 sm:grid-cols-3" role="radiogroup" aria-label="运行模式">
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
                      className={`focus-ring rounded-2xl border p-3.5 text-left transition ${
                        selected
                          ? "border-rail-500 bg-rail-50 shadow-[inset_0_0_0_1px_var(--color-rail-500)]"
                          : "border-ink-950/10 bg-white/60 hover:border-ink-950/25 hover:bg-white"
                      }`}
                    >
                      <span className="flex items-center gap-2 text-sm font-bold text-ink-950">
                        <Icon
                          className={`size-4 shrink-0 ${selected ? "text-rail-700" : "text-ink-500"}`}
                          aria-hidden="true"
                        />
                        {modeLabel(option.value)}
                      </span>
                      <span className="mt-1.5 block text-xs leading-5 text-ink-500">
                        {modeDetail(option.value)}
                      </span>
                    </button>
                  );
                })}
              </div>
            </fieldset>

            <div className="mt-6 rounded-2xl border border-ink-950/10 bg-white/65 p-4">
              <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
                <div className="min-w-0">
                  <label htmlFor="provider-select" className="text-sm font-semibold text-ink-800">
                    模型 Provider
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
                  <>
                    <Badge tone="green" dot>
                      已就绪
                    </Badge>
                    <span>无需 API Key · 本地脚本 · {realInput ? "受限 Windows 工作流" : driverId === "sandbox" ? "内置沙盒示例" : "只读观察"}</span>
                  </>
                ) : selectedProvider && selectedProvider.config.configured ? (
                  <>
                    <Badge tone="green" dot>
                      已配置
                    </Badge>
                    <span className="font-mono text-ink-700">{selectedProvider.config.model}</span>
                    <span>
                      {selectedProvider.requires_api_key
                        ? selectedProvider.config.has_api_key
                          ? "密钥保存在当前服务会话"
                          : "缺少密钥"
                        : "无需密钥或可选密钥"}
                    </span>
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
              </div>
            ) : null}

            <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:items-center sm:justify-between">
              <p className="flex items-start gap-2 text-xs leading-5 text-ink-500">
                <LockKeyhole className="mt-0.5 size-3.5 shrink-0 text-rail-600" aria-hidden="true" />
                提交后先生成计划并逐项过本地策略；命中审批的动作必须由你确认。
              </p>
              <Button type="submit" variant="amber" size="lg" disabled={!canSubmit} className="sm:min-w-44">
                {busy ? "正在创建…" : "开始任务"}
                <ArrowRight className="size-4" aria-hidden="true" />
              </Button>
            </div>
          </form>

          {!compact ? (
          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 px-1 text-xs text-ink-500">
            <span className="inline-flex items-center gap-1.5">
              <span className="size-1.5 rounded-full bg-rail-500" aria-hidden="true" />
              控制台仅本机访问
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="size-1.5 rounded-full bg-signal-500" aria-hidden="true" />
              API Key 不写入浏览器存储
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="size-1.5 rounded-full bg-ink-300" aria-hidden="true" />
              默认不保存截图与连续音视频
            </span>
          </div>
          ) : null}
        </div>

        {!compact ? (
        <aside className="space-y-4 lg:sticky lg:top-8">
          <section className="relative overflow-hidden rounded-[1.75rem] bg-ink-950 p-6 text-paper-50 shadow-lift">
            <div
              className="pointer-events-none absolute -right-16 -top-20 size-56 rounded-full bg-rail-500/25 blur-3xl"
              aria-hidden="true"
            />
            <div className="relative">
              <div className="text-[11px] font-bold uppercase tracking-[0.22em] text-rail-200">
                Trust Layer
              </div>
              <h2 className="mt-2 text-2xl font-bold leading-tight tracking-tight">
                安全不是提示词，
                <br />
                是运行时约束。
              </h2>
              <ul className="mt-6 space-y-5">
                <li className="flex gap-3.5">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-rail-200/20 bg-white/8 text-rail-200">
                    <ShieldCheck className="size-4.5" aria-hidden="true" />
                  </span>
                  <div>
                    <h3 className="text-sm font-bold text-paper-50">策略说不，模型再说也不行</h3>
                    <p className="mt-1 text-xs leading-5 text-paper-200/75">
                      支付、删除、凭据修改硬性禁止；对外发送、提交、上传逐次审批。
                    </p>
                  </div>
                </li>
                <li className="flex gap-3.5">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-rail-200/20 bg-white/8 text-rail-200">
                    <Hand className="size-4.5" aria-hidden="true" />
                  </span>
                  <div>
                    <h3 className="text-sm font-bold text-paper-50">Stop 永远高于模型输出</h3>
                    <p className="mt-1 text-xs leading-5 text-paper-200/75">
                      停止立即生效；等待中的审批作废，后续动作不会执行。
                    </p>
                  </div>
                </li>
                <li className="flex gap-3.5">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-rail-200/20 bg-white/8 text-rail-200">
                    <ScanEye className="size-4.5" aria-hidden="true" />
                  </span>
                  <div>
                    <h3 className="text-sm font-bold text-paper-50">没验证，就不算已验证</h3>
                    <p className="mt-1 text-xs leading-5 text-paper-200/75">
                      执行后复核状态；演练、指导、未验证与已验证完成分别标注。
                    </p>
                  </div>
                </li>
              </ul>
            </div>
          </section>

          <section
            className={`rounded-[1.5rem] border p-5 ${
              realInput
                ? "border-danger-500/30 bg-danger-50"
                : "border-signal-500/25 bg-signal-50"
            }`}
          >
            <div className="flex items-start gap-3">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-white/70 text-signal-700">
                <FlaskConical className="size-4.5" aria-hidden="true" />
              </span>
              <div className="min-w-0">
                <div className="text-[11px] font-bold uppercase tracking-[0.18em] text-signal-700">
                  当前执行环境
                </div>
                <h3 className="mt-1 text-sm font-bold text-ink-950">{driverName}</h3>
                <p className="mt-1.5 text-xs leading-5 text-ink-700">
                  {realInput
                    ? "真实桌面输入已开启：请确认你理解风险并保持现场监督。"
                    : driverId === "sandbox" ? "这是可验证的内置沙盒，不读取真实桌面。" : "只读驱动可观察真实窗口。请使用演练或指导模式。"}
                </p>
              </div>
            </div>
          </section>

          <a
            href="https://github.com/D-sp-wq/openhandrail/blob/main/docs/security-model.md"
            target="_blank"
            rel="noreferrer"
            className="focus-ring group flex items-center justify-between gap-3 rounded-2xl border border-ink-950/10 bg-white/65 px-4 py-3 text-sm font-semibold text-ink-800 transition hover:border-rail-500/35 hover:bg-white"
          >
            阅读威胁模型与安全边界
            <ArrowUpRight
              className="size-4 text-ink-500 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
              aria-hidden="true"
            />
          </a>
        </aside>
        ) : null}
      </div>
    </div>
  );
}
