import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Eye,
  CircleAlert,
  CircleCheck,
  Cpu,
  Database,
  FlaskConical,
  Globe,
  LockKeyhole,
  PlugZap,
  Save,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { api, type ProviderConfigInput } from "../api";
import type { ProviderInfo, SystemInfo } from "../types";
import { errorMessage } from "../format";
import { Badge } from "./Badge";
import { Button } from "./Button";
import { CompanionPanel } from "./CompanionPanel";
import { PrivacyMaskCard } from "./PrivacyMaskCard";
import { WatchCard } from "./WatchCard";

type Tab = "providers" | "system";
type Busy = "save" | "test" | "clear" | null;

interface SettingsDialogProps {
  open: boolean;
  tab: Tab;
  initialProviderId?: string;
  providers: ProviderInfo[];
  system: SystemInfo | null;
  onClose: () => void;
  onTabChange: (tab: Tab) => void;
  onProvidersChanged: () => Promise<void>;
}

const inputClass =
  "mt-2 h-11 w-full rounded-xl border border-ink-950/15 bg-white px-3 text-sm text-ink-950 placeholder:text-ink-500/50 focus:border-rail-500 focus:outline-none focus:ring-4 focus:ring-rail-500/10";

const hardBlockLabels: Record<string, string> = {
  "hard_block.financial": "支付、交易与资金转移",
  "hard_block.irreversible_delete": "永久删除、格式化与不可逆清除",
  "hard_block.credentials": "密码、凭据与账号安全设置",
};

const approvalRuleLabels: Record<string, string> = {
  "approval.external_side_effect": "发送消息、提交表单、发布、上传等对外副作用",
  "approval.terminal_submit": "终端类应用中的回车/空格提交",
};

function SystemCard({
  icon,
  title,
  children,
}: {
  icon: ReactNode;
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded-2xl border border-ink-950/10 bg-white/70 p-4 sm:p-5">
      <h3 className="flex items-center gap-2 text-sm font-bold text-ink-950">
        <span className="text-rail-700">{icon}</span>
        {title}
      </h3>
      <div className="mt-3 text-sm leading-6 text-ink-600">{children}</div>
    </section>
  );
}

export function SettingsDialog({
  open,
  tab,
  initialProviderId,
  providers,
  system,
  onClose,
  onTabChange,
  onProvidersChanged,
}: SettingsDialogProps) {
  const [activeTab, setActiveTab] = useState<Tab>(tab);
  const [selectedId, setSelectedId] = useState("demo");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState<Busy>(null);
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setActiveTab(tab);
    const preferred =
      providers.find((provider) => provider.id === initialProviderId) ??
      providers.find((provider) => provider.id === "demo") ??
      providers[0];
    setSelectedId(preferred?.id ?? "demo");
    // Opening the dialog should reset to the provider requested by the caller.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, tab, initialProviderId]);

  useEffect(() => {
    if (!open) return;
    const selected = providers.find((provider) => provider.id === selectedId);
    if (!selected) return;
    setModel(selected.config.model || selected.default_model || "");
    setBaseUrl(selected.config.base_url || selected.default_base_url || "");
    setApiKey("");
    setRemember(false);
    setMessage(null);
    setBusy(null);
    // Deliberately keyed by selection/visibility: saving refreshes providers and
    // must not wipe the inline success message or re-enable stale form state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, selectedId]);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const timer = window.setTimeout(() => {
      if (!dialogRef.current?.contains(document.activeElement)) closeRef.current?.focus();
    }, 20);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
    };
    // Only visibility should re-run this lifecycle effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);


  const selected = providers.find((provider) => provider.id === selectedId) ?? null;
  const [connection, setConnection] = useState("尚未测试");
  const probe = useRef(0);
  useEffect(() => {
    probe.current++;
    setBusy(current => current === "test" ? null : current);
    setConnection("尚未测试");
  }, [open, selectedId, model, baseUrl, apiKey, selected?.config.revision]);

  if (!open) return null;
  const isDemo = selected?.id === "demo";
  const keyringAvailable = Boolean(system?.credential_vault.remember_key_supported);
  const vaultLabel = system?.credential_vault.label ?? "系统凭据库";

  const switchTab = (next: Tab) => {
    if (busy) return;
    setActiveTab(next);
    onTabChange(next);
  };

  const selectProvider = (providerId: string) => {
    if (busy || providerId === selectedId) return;
    setSelectedId(providerId);
  };

  const handleSave = async () => {
    if (!selected || isDemo) return;
    if (!model.trim()) {
      setMessage({ tone: "error", text: "请先填写模型 ID。" });
      return;
    }
    setBusy("save");
    setMessage(null);
    try {
      const input: ProviderConfigInput = {
        model: model.trim(),
        base_url: baseUrl.trim(),
      };
      if (apiKey.trim()) input.api_key = apiKey.trim();
      if (remember && keyringAvailable) input.remember_key = true;
      const updated = await api.configureProvider(selected.id, input);
      await onProvidersChanged();
      setModel(updated.config.model);
      setBaseUrl(updated.config.base_url);
      setApiKey("");
      setRemember(false);
      setMessage({
        tone: "success",
        text: updated.config.has_api_key
          ? updated.config.key_source === "keyring"
            ? `已保存，密钥已交给 ${vaultLabel}，重启服务后仍可用。`
            : "已保存，密钥仅保留在当前服务会话内存，重启即失效。"
          : "已保存配置（该 Provider 无需密钥或密钥可选）。",
      });
    } catch (error) {
      setMessage({ tone: "error", text: errorMessage(error) });
    } finally {
      setBusy(null);
    }
  };

  const handleTest = async () => {
    const attempt = ++probe.current;
    if (!selected) return;
    if (!isDemo && !model.trim()) {
      setMessage({ tone: "error", text: "请先填写模型 ID 再测试连接。" });
      return;
    }
    setBusy("test");
    setMessage(null);
    try {
      const input: { model?: string; base_url?: string; api_key?: string } = {};
      if (model.trim()) input.model = model.trim();
      if (baseUrl.trim()) input.base_url = baseUrl.trim();
      if (apiKey.trim()) input.api_key = apiKey.trim();
      const result = await api.testProvider(selected.id, input);
      if (attempt !== probe.current) return;
      setConnection(result.ok ? "连接成功" : "连接失败");
      setMessage({ tone: result.ok ? "success" : "error", text: result.message });
    } catch (error) {
      if (attempt !== probe.current) return;
      setConnection("连接失败");
      setMessage({ tone: "error", text: errorMessage(error) });
    } finally {
      if (attempt === probe.current) setBusy(null);
    }
  };

  const handleClearKey = async () => {
    if (!selected || isDemo) return;
    setBusy("clear");
    setMessage(null);
    try {
      await api.configureProvider(selected.id, { clear_api_key: true });
      await onProvidersChanged();
      setApiKey("");
      setRemember(false);
      setMessage({
        tone: "success",
        text: keyringAvailable
          ? `已清除该 Provider 的会话密钥与 ${vaultLabel}中的持久条目（如有）；需要时请重新输入。`
          : "已清除该 Provider 保存的密钥；需要时请重新输入。",
      });
    } catch (error) {
      setMessage({ tone: "error", text: errorMessage(error) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-ink-950/60 p-0 backdrop-blur-[3px] sm:items-center sm:p-5"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        data-testid="settings-dialog"
        className="flex max-h-[94dvh] w-full max-w-[1020px] animate-rise flex-col overflow-hidden rounded-t-[1.75rem] border border-white/25 bg-paper-50 shadow-lift sm:max-h-[90dvh] sm:rounded-[1.75rem]"
      >
        <header className="flex items-center justify-between gap-3 border-b border-ink-950/8 px-4 py-3 sm:px-6 sm:py-4">
          <div className="flex min-w-0 items-center gap-1.5 rounded-xl bg-ink-950/[0.045] p-1" role="tablist" aria-label="设置分区">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "providers"}
              onClick={() => switchTab("providers")}
              className={`focus-ring inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm font-semibold transition ${
                activeTab === "providers"
                  ? "bg-white text-ink-950 shadow-sm"
                  : "text-ink-600 hover:text-ink-950"
              }`}
            >
              <SlidersHorizontal className="size-4" aria-hidden="true" />
              模型设置
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "system"}
              onClick={() => switchTab("system")}
              className={`focus-ring inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm font-semibold transition ${
                activeTab === "system"
                  ? "bg-white text-ink-950 shadow-sm"
                  : "text-ink-600 hover:text-ink-950"
              }`}
            >
              <ShieldCheck className="size-4" aria-hidden="true" />
              安全与环境
            </button>
          </div>
          <button
            ref={closeRef}
            type="button"
            aria-label="关闭设置"
            onClick={onClose}
            className="focus-ring inline-flex size-10 shrink-0 items-center justify-center rounded-xl text-ink-600 transition hover:bg-ink-950/6 hover:text-ink-950"
          >
            <X className="size-5" aria-hidden="true" />
          </button>
        </header>

        {activeTab === "providers" ? (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto">
              <h2 id="settings-title" className="sr-only">模型设置</h2>
              <div className="grid md:grid-cols-[245px_minmax(0,1fr)]">
                <div
                  className="flex gap-2 overflow-x-auto border-b border-ink-950/8 p-4 md:flex-col md:overflow-visible md:border-b-0 md:border-r md:p-4"
                  role="listbox"
                  aria-label="选择模型 Provider"
                >
                  {providers.map((provider) => {
                    const active = provider.id === selectedId;
                    const ready = provider.config.configured;
                    return (
                      <button
                        key={provider.id}
                        type="button"
                        role="option"
                        aria-selected={active}
                        onClick={() => selectProvider(provider.id)}
                        className={`focus-ring min-w-[185px] shrink-0 rounded-xl border px-3 py-2.5 text-left transition md:w-full md:min-w-0 ${
                          active
                            ? "border-rail-500/35 bg-rail-50 shadow-[inset_0_0_0_1px_rgba(31,122,112,0.18)]"
                            : "border-transparent bg-transparent hover:border-ink-950/10 hover:bg-white/75"
                        }`}
                      >
                        <span className="flex items-center gap-2">
                          <span
                            className={`size-1.5 shrink-0 rounded-full ${
                              ready ? "bg-rail-500" : "bg-ink-300"
                            }`}
                            aria-hidden="true"
                          />
                          <span className="line-clamp-2 text-[13px] font-bold leading-5 text-ink-950">
                            {provider.display_name}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>

                {selected ? (
                  <div className="min-w-0 p-5 sm:p-7">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <h3 className="text-lg font-black tracking-tight text-ink-950">
                          {selected.display_name}
                        </h3>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <Badge tone={selected.config.configured ? "green" : "slate"} dot>
                          {selected.config.configured ? "已配置" : "未配置"}
                        </Badge>
                      </div>
                    </div>

                    {!isDemo && (
                      <div className="mt-2 flex flex-wrap gap-3 text-xs text-ink-600">
                        <span>连接：{busy === "test" ? "测试中…" : connection}</span>
                        <details><summary>技术详情</summary>{selected.live_validated ? "适配器已实测" : "适配器待实测"}</details>
                        <span>图像输入：{selected.supports_image_input ? "支持" : "不支持"}</span>
                      </div>
                    )}
                    {isDemo ? (
                      <div className="mt-5 rounded-2xl border border-rail-500/20 bg-rail-50 p-4">
                        <div className="flex items-start gap-3">
                          <FlaskConical className="mt-0.5 size-4.5 shrink-0 text-rail-700" aria-hidden="true" />
                          <p className="text-sm font-bold text-ink-950">无需任何配置，直接可用</p>
                        </div>
                      </div>
                    ) : (
                      <div className="mt-5 space-y-4">
                        <div className="grid gap-3 sm:grid-cols-2">
                          <div>
                            <label htmlFor="settings-model" className="text-xs font-bold text-ink-800">
                              模型 ID <span className="text-danger-600">*</span>
                            </label>
                            <input
                              id="settings-model"
                              value={model}
                              onChange={(event) => { setMessage(null); setModel(event.target.value); }}
                              maxLength={160}
                              spellCheck={false}
                              autoComplete="off"
                              placeholder={
                                selected.id === "openai-compatible"
                                  ? "例如：qwen3.5:9b"
                                  : "填写供应商控制台中的模型 ID"
                              }
                              className={`${inputClass} font-mono`}
                            />
                          </div>
                          <div>
                            <label htmlFor="settings-base-url" className="text-xs font-bold text-ink-800">
                              Base URL
                            </label>
                            <input
                              id="settings-base-url"
                              value={baseUrl}
                              onChange={(event) => { setMessage(null); setBaseUrl(event.target.value); }}
                              maxLength={500}
                              spellCheck={false}
                              autoComplete="off"
                              placeholder={selected.default_base_url || "https://…"}
                              className={`${inputClass} font-mono text-xs`}
                            />
                          </div>
                        </div>

                        <div>
                          <div className="flex items-center justify-between gap-3">
                            <label htmlFor="settings-api-key" className="text-xs font-bold text-ink-800">
                              API Key{" "}
                              {selected.requires_api_key ? (
                                <span className="text-danger-600">*</span>
                              ) : (
                                <span className="font-normal text-ink-500">（可选）</span>
                              )}
                            </label>
                            {selected.config.has_api_key ? (
                              <Badge tone="green" dot>
                                已有密钥 ·{" "}
                                {selected.config.key_source === "keyring" ? "系统凭据库" : "当前会话"}
                              </Badge>
                            ) : null}
                          </div>
                          <input
                            id="settings-api-key"
                            type="password"
                            value={apiKey}
                            onChange={(event) => { setMessage(null); setApiKey(event.target.value); }}
                            maxLength={4096}
                            spellCheck={false}
                            autoComplete="new-password"
                            placeholder={
                              selected.config.has_api_key
                                ? selected.config.key_source === "keyring"
                                  ? "已保存在系统凭据库；留空则沿用当前密钥"
                                  : "已保存密钥；留空则沿用当前密钥"
                                : selected.requires_api_key
                                  ? "输入 API Key（仅发送到本机服务）"
                                  : "可选：本地服务通常不需要"
                            }
                            className={`${inputClass} font-mono`}
                          />
                        </div>

                        {keyringAvailable ? (
                          <div className="space-y-2.5">
                            <label className="flex items-start gap-2.5 rounded-xl border border-ink-950/8 bg-white/65 px-3.5 py-3 text-xs leading-5 text-ink-600">
                              <input
                                id="settings-remember-key"
                                type="checkbox"
                                checked={remember}
                                onChange={(event) => setRemember(event.target.checked)}
                                disabled={busy !== null}
                                className="mt-0.5 size-4 shrink-0 rounded border-ink-950/25 accent-rail-600"
                              />
                              <span>
                                记住密钥到 {vaultLabel}（当前系统用户）。不勾选时，新输入的密钥仅保留在当前服务进程内存，重启即失效。已有会话密钥时，可勾选并留空输入框将其保存。
                              </span>
                            </label>
                          </div>
                        ) : (
                          <p className="flex items-start gap-2 rounded-xl border border-ink-950/8 bg-white/65 px-3.5 py-3 text-xs leading-5 text-ink-500">
                            <LockKeyhole className="mt-0.5 size-3.5 shrink-0 text-rail-700" aria-hidden="true" />
                            密钥只保存在当前服务进程内存，重启即失效。{system?.credential_vault.note ?? "当前平台未检测到已验证的系统凭据库适配器。"}
                          </p>
                        )}

                        <p className="text-xs leading-5 text-ink-500">
                          非本机 Base URL 必须使用 HTTPS；本机 Ollama / LM Studio 可使用 http://127.0.0.1。
                          “测试连接”会向模型发送一条很短的请求，可能产生少量费用。
                        </p>
                      </div>
                    )}

                    {message ? (
                      <div
                        role={message.tone === "error" ? "alert" : "status"}
                        className={`mt-4 flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-sm leading-6 ${
                          message.tone === "error"
                            ? "border-danger-500/25 bg-danger-50 text-danger-700"
                            : "border-rail-500/25 bg-rail-50 text-rail-700"
                        }`}
                      >
                        {message.tone === "error" ? (
                          <CircleAlert className="mt-1 size-4 shrink-0" aria-hidden="true" />
                        ) : (
                          <CircleCheck className="mt-1 size-4 shrink-0" aria-hidden="true" />
                        )}
                        <span>{message.text}</span>
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <div className="p-7 text-sm text-ink-500">没有可配置的 Provider。</div>
                )}
              </div>
            </div>

            <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-ink-950/8 bg-paper-100/60 px-5 py-4 sm:px-7">
              <div className="flex flex-wrap items-center gap-2">
                {selected && !isDemo && selected.config.has_api_key ? (
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={busy !== null}
                    onClick={handleClearKey}
                  >
                    <Trash2 className="size-4" aria-hidden="true" />
                    {busy === "clear" ? "清除中…" : "清除密钥"}
                  </Button>
                ) : null}
                <Button variant="secondary" size="sm" disabled={busy !== null || !selected} onClick={handleTest}>
                  <PlugZap className="size-4" aria-hidden="true" />
                  {busy === "test" ? "测试中…" : isDemo ? "测试演示 Provider" : "测试连接"}
                </Button>
                {selected && !isDemo ? (
                  <Button variant="primary" size="sm" disabled={busy !== null} onClick={handleSave}>
                    <Save className="size-4" aria-hidden="true" />
                    {busy === "save" ? "保存中…" : "保存配置"}
                  </Button>
                ) : null}
              </div>
            </footer>
          </>
        ) : (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto p-5 sm:p-7">
              <h2 id="settings-title" className="text-xl font-black tracking-tight text-ink-950">
                边界与运行环境
              </h2>

              {!system ? (
                <p className="mt-5 text-sm text-ink-500">系统信息尚未加载。</p>
              ) : (
                <div className="mt-5 grid gap-4 md:grid-cols-2">
                  <SystemCard icon={<Globe className="size-4" aria-hidden="true" />} title="网络与访问边界">
                    <div className="flex flex-wrap gap-1.5">
                      <Badge tone="green" dot>
                        本机回环
                      </Badge>
                      <Badge tone="amber">手机网关{system.remote_pairing === "enabled" ? "已启用" : system.remote_pairing === "offline" ? "离线" : "已关闭"}</Badge>
                      {system.remote_transport && <Badge tone="amber">{system.remote_transport === "relay" ? "公网中继" : "局域网"}</Badge>}
                      {system.stream_enabled && <Badge tone="red">可请求主屏共享</Badge>}
                    </div>
                    {["enabled", "offline"].includes(system.remote_pairing) ? <CompanionPanel /> :
                      <p className="mt-3">手机网关未开启。可在启动服务时开启手机配对。</p>}
                  </SystemCard>

                  <SystemCard icon={<Cpu className="size-4" aria-hidden="true" />} title="当前执行驱动">
                    <p className="font-semibold text-ink-900">{system.driver.display_name}</p>
                    <p className="mt-1">{system.driver.description}</p>
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      <Badge tone={system.driver.real_input ? "red" : "green"}>
                        真实输入：{system.driver.real_input ? "开启" : "关闭"}
                      </Badge>
                      <Badge tone="slate">平台：{system.driver.platform}</Badge>
                    </div>
                  </SystemCard>

                  <SystemCard icon={<MonitorIcon />} title="快捷键与授权">
                    <p className="mt-1.5">
                      当前主机：<span className="font-semibold text-ink-900">{system.platform}</span> · Python {system.python}
                    </p>
                    <p className="mt-1.5">
                      全局紧急停止热键：
                      <span className="font-semibold text-ink-900">
                        {system.emergency_stop.enabled
                          ? `已启用（${system.emergency_stop.hotkey_label ?? system.emergency_stop.hotkey}）`
                          : system.emergency_stop.error_code
                            ? `未启用（${system.emergency_stop.error_message ?? system.emergency_stop.error_code}）`
                            : system.emergency_stop.supported
                              ? `未启用（默认 ${system.emergency_stop.default_hotkey}）`
                              : "当前平台不可用（仅 Windows）"}
                      </span>
                      ；按下后立即停止所有活跃任务（只停不启，不依赖控制台在前台）。
                    </p>
                    <p className="mt-1.5">
                      全局唤起热键：
                      <span className="font-semibold text-ink-900">
                        {system.summon_hotkey.enabled
                          ? `已启用（${system.summon_hotkey.hotkey_label ?? system.summon_hotkey.hotkey}）`
                          : system.summon_hotkey.error_code
                            ? `未启用（${system.summon_hotkey.error_message ?? system.summon_hotkey.error_code}）`
                            : system.summon_hotkey.supported
                              ? `未启用（默认 ${system.summon_hotkey.default_hotkey}）`
                              : "当前平台不可用（仅 Windows）"}
                      </span>
                      ；按下仅打开本机控制台悬浮模式，不能创建/批准/执行任务。
                    </p>
                    <p className="mt-1.5 text-ink-500">
                      {system.vision ? "已允许单次截取 " + system.vision.apps.join("、") + "，遮罩 " + system.vision.mask_count + " 处。" : "窗口截图与 OCR 默认关闭。"}
                      {system.input_control.allowed_apps?.length
                        ? `已授权启动并复核新窗口的应用有 ${system.input_control.allowed_apps.join("、")}。`
                        : "未授权启动应用，仅能操作已绑定的前台窗口。"}
                    </p>
                    <p className="mt-1.5">
                      视觉输入：
                      <span className="font-semibold text-ink-900">
                        {system.vision_input?.enabled
                          ? `已启用（授权进程：${system.vision_input.capture_apps.join("、") || "无"}）`
                          : "默认关闭"}
                      </span>
                      ；截图仅内存、不落盘，失败/超时降级为无图规划，仅对支持图像输入的模型附带
                      {system.vision_input?.providers_with_image_input.length
                        ? `（${system.vision_input.providers_with_image_input.join(" / ")}）`
                        : ""}
                      。
                    </p>
                  </SystemCard>

                  <SystemCard icon={<Database className="size-4" aria-hidden="true" />} title="凭据与本地数据">
                    <ul className="space-y-1.5 text-xs leading-5">
                      <li>
                        凭据库：{system.credential_vault.label}；跨重启保存：
                        {system.credential_vault.persistent_keyring_enabled ? "可用（显式“记住密钥”才写入）" : "不可用（仅进程内存）"}
                      </li>
                      <li>保存截图 {system.storage.screenshots_persisted ? "是" : "否"} · 主屏连续画面{system.stream_enabled ? "可在本机确认后共享，包含其他应用与通知" : "关闭"}</li>
                      <li>历史导出包含任务文本与审计事件，可查看、导出与清除。</li>
                    </ul>
                  </SystemCard>

                  <SystemCard icon={<ShieldAlert className="size-4" aria-hidden="true" />} title="硬性禁止（审批也不可绕过）">
                    <ul className="space-y-2">
                      {system.safety.hard_block_rules.map((rule) => (
                        <li key={rule} className="flex items-start gap-2 text-xs leading-5">
                          <span className="mt-2 size-1.5 shrink-0 rounded-full bg-danger-500" aria-hidden="true" />
                          <span className="font-semibold text-ink-900">{hardBlockLabels[rule] ?? rule}</span>
                        </li>
                      ))}
                    </ul>
                  </SystemCard>

                  <SystemCard icon={<ShieldCheck className="size-4" aria-hidden="true" />} title="需要逐次人工审批">
                    <ul className="space-y-3">
                      {system.safety.approval_rules.map((rule) => (
                        <li key={rule} className="flex items-start gap-2 text-xs leading-5">
                          <span className="mt-2 size-1.5 shrink-0 rounded-full bg-signal-500" aria-hidden="true" />
                          <span className="font-semibold text-ink-900">{approvalRuleLabels[rule] ?? rule}</span>
                        </li>
                      ))}
                    </ul>
                    <p className="mt-3 text-xs leading-5 text-ink-500">
                      审批默认 {system.limits.approval_ttl_seconds} 秒过期且仅可使用一次。动作变化或任务停止后立即失效。
                    </p>
                  </SystemCard>

                  <SystemCard icon={<LockKeyhole className="size-4" aria-hidden="true" />} title="运行限制">
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      <div className="rounded-xl bg-ink-950/[0.04] px-3 py-2">
                        <div className="text-ink-500">任务目标</div>
                        <div className="mt-0.5 font-mono font-semibold text-ink-900">≤ {system.limits.max_goal_length} 字符</div>
                      </div>
                      <div className="rounded-xl bg-ink-950/[0.04] px-3 py-2">
                        <div className="text-ink-500">计划步骤</div>
                        <div className="mt-0.5 font-mono font-semibold text-ink-900">≤ {system.limits.max_plan_steps} 步</div>
                      </div>
                      <div className="rounded-xl bg-ink-950/[0.04] px-3 py-2">
                        <div className="text-ink-500">活跃任务</div>
                        <div className="mt-0.5 font-mono font-semibold text-ink-900">≤ {system.limits.max_active_tasks} 个</div>
                      </div>
                      <div className="rounded-xl bg-ink-950/[0.04] px-3 py-2">
                        <div className="text-ink-500">审批有效期</div>
                        <div className="mt-0.5 font-mono font-semibold text-ink-900">{system.limits.approval_ttl_seconds} 秒</div>
                      </div>
                    </div>
                  </SystemCard>

                  <SystemCard icon={<ShieldCheck className="size-4" aria-hidden="true" />} title="按应用隐私遮罩">
                    <PrivacyMaskCard initial={system.privacy_mask} />
                  </SystemCard>

                  <SystemCard icon={<Eye className="size-4" aria-hidden="true" />} title="事件驱动 watch">
                    <WatchCard initial={system.watch} />
                  </SystemCard>

                  <SystemCard icon={<Cpu className="size-4" aria-hidden="true" />} title="离线语音与浏览器 DOM（只读预览）">
                    <p className="text-xs leading-5">
                      离线语音：{system.voice
                        ? `${system.voice.state === "ready" ? system.voice.engine + " · " + system.voice.language : "未就绪"} · 分级 ${system.voice.tier}。${system.voice.hint}`
                        : "状态未知。"}
                      音频不联网、不落盘；识别文本仅填入草稿。
                    </p>
                    {system.voice ? (
                      <ul className="mt-2 space-y-1 text-xs leading-5 text-ink-600">
                        {system.voice.tiers.map((tier) => (
                          <li key={tier.id}>
                            {tier.label}：{tier.approx_size}，{tier.languages}；{tier.licence_note}。
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    <p className="mt-2 text-xs leading-5">
                      浏览器 DOM 只读观察：{system.browser_dom
                        ? `${system.browser_dom.enabled ? "已启用" : "默认关闭"}。${system.browser_dom.note}`
                        : "状态未知。"}
                    </p>
                  </SystemCard>
                </div>
              )}
            </div>
            <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-ink-950/8 bg-paper-100/60 px-5 py-4 sm:px-7">
              <a
                href="https://github.com/D-sp-wq/openhandrail/blob/main/docs/security-model.md"
                target="_blank"
                rel="noreferrer"
                className="focus-ring inline-flex items-center gap-1.5 rounded-lg text-sm font-semibold text-rail-700 underline-offset-2 hover:underline"
              >
                阅读完整安全文档
              </a>
            </footer>
          </>
        )}
      </div>
    </div>
  );
}

function MonitorIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      className="size-4"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="4" width="18" height="12" rx="2" />
      <path d="M8 20h8M12 16v4" />
    </svg>
  );
}
