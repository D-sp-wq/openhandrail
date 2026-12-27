import { Hand, Play, SlidersHorizontal, X } from "lucide-react";
import type { ProviderInfo } from "../types";
import { Button } from "./Button";

/** 关闭标记只存本地浏览器，不含任何个人信息；API Key 永不写入浏览器存储。 */
export const ONBOARDING_DISMISSED_KEY = "openhandrail.onboarding.dismissed.v1";

export function onboardingDismissed(storage: Pick<Storage, "getItem">): boolean {
  try {
    return storage.getItem(ONBOARDING_DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

export function dismissOnboarding(storage: Pick<Storage, "setItem">): void {
  try {
    storage.setItem(ONBOARDING_DISMISSED_KEY, "1");
  } catch {
    // 存储不可用时仅本次隐藏，不影响使用。
  }
}

/**
 * 首次打开的判定：没有任务历史、且除演示 Provider 外没有已配置的模型。
 * 任一条件不满足都不再打扰（老用户、已配置模型的用户直接进正题）。
 */
export function shouldShowOnboarding(input: {
  taskCount: number;
  providers: ProviderInfo[];
  dismissed: boolean;
}): boolean {
  if (input.dismissed || input.taskCount > 0) return false;
  return !input.providers.some(
    (provider) => provider.id !== "demo" && provider.config.configured,
  );
}

interface OnboardingCardProps {
  busy: boolean;
  onTryDemo: () => void;
  onOpenProviderSettings: () => void;
  onOpenSystemSettings: () => void;
  onDismiss: () => void;
}

/**
 * 三步新手引导：①免 Key 体验（与首屏免 Key 入口同一动作，引导可见时
 * 首屏入口隐藏，避免重复）②配置自己的模型（可选）③审批与紧急停止。
 */
export function OnboardingCard({
  busy,
  onTryDemo,
  onOpenProviderSettings,
  onOpenSystemSettings,
  onDismiss,
}: OnboardingCardProps) {
  const steps = [
    {
      title: "先免 Key 体验一遍",
      body: "用演示 Provider 在沙盒里走完计划、策略、逐次审批与状态验证。不联网、不碰真实桌面，发送一步会暂停等你批准。",
      action: (
        <Button variant="amber" size="sm" disabled={busy} onClick={onTryDemo}>
          <Play className="size-4" aria-hidden="true" />
          免 Key 一键体验
        </Button>
      ),
    },
    {
      title: "再配置自己的模型（可选）",
      body: "接入 OpenAI、Claude、Gemini、DeepSeek 或本机 Ollama 等。Key 默认只存服务进程内存；不配置也能一直用演示 Provider。",
      action: (
        <Button variant="secondary" size="sm" onClick={onOpenProviderSettings}>
          <SlidersHorizontal className="size-4" aria-hidden="true" />
          打开模型设置
        </Button>
      ),
    },
    {
      title: "最后了解审批与紧急停止",
      body: "发送、提交等外部副作用逐次审批；支付、删除等硬性禁止，审批也绕不过。Windows 上 Ctrl+Alt+Shift+Escape 可紧急停止全部任务，只停不启。当前是 v0.3 Alpha 预览，默认沙盒，真实桌面输入默认关闭。",
      action: (
        <Button variant="secondary" size="sm" onClick={onOpenSystemSettings}>
          <Hand className="size-4" aria-hidden="true" />
          查看环境与安全
        </Button>
      ),
    },
  ];

  return (
    <section
      aria-label="新手引导"
      className="relative rounded-[1.75rem] border border-rail-500/30 bg-rail-50/70 p-5 shadow-card sm:p-6"
    >
      <button
        type="button"
        aria-label="关闭新手引导"
        onClick={onDismiss}
        className="focus-ring absolute right-4 top-4 inline-flex size-8 items-center justify-center rounded-lg text-ink-500 transition hover:bg-white hover:text-ink-950"
      >
        <X className="size-4" aria-hidden="true" />
      </button>
      <h2 className="text-lg font-bold tracking-tight text-ink-950">三步上手 OpenHandrail</h2>
      <p className="mt-1 text-sm leading-6 text-ink-600">
        先过护栏，再动桌面。按顺序来，或者直接关掉自己探索。
      </p>
      <ol className="mt-4 grid gap-3 md:grid-cols-3">
        {steps.map((step, index) => (
          <li
            key={step.title}
            className="flex flex-col rounded-2xl border border-ink-950/10 bg-white/85 p-4"
          >
            <span className="text-[11px] font-bold uppercase tracking-[0.18em] text-rail-700">
              第 {index + 1} 步
            </span>
            <h3 className="mt-1.5 text-sm font-bold text-ink-950">{step.title}</h3>
            <p className="mt-1.5 flex-1 text-xs leading-5 text-ink-600">{step.body}</p>
            <div className="mt-3">{step.action}</div>
          </li>
        ))}
      </ol>
      <div className="mt-4 flex justify-end">
        <Button variant="ghost" size="sm" onClick={onDismiss}>
          知道了，不再提示
        </Button>
      </div>
    </section>
  );
}
