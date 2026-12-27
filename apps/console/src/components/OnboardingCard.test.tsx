import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { providersFixture } from "../test/fixtures";
import {
  ONBOARDING_DISMISSED_KEY,
  OnboardingCard,
  dismissOnboarding,
  onboardingDismissed,
  shouldShowOnboarding,
} from "./OnboardingCard";

function renderCard(overrides: Partial<Parameters<typeof OnboardingCard>[0]> = {}) {
  const props = {
    busy: false,
    onTryDemo: vi.fn(),
    onOpenProviderSettings: vi.fn(),
    onOpenSystemSettings: vi.fn(),
    onDismiss: vi.fn(),
    ...overrides,
  };
  render(<OnboardingCard {...props} />);
  return props;
}

describe("OnboardingCard", () => {
  it("renders the three steps with honest sandbox/preview wording", () => {
    renderCard();
    expect(screen.getByText("三步上手 OpenHandrail")).toBeInTheDocument();
    expect(screen.getByText("先免 Key 体验一遍")).toBeInTheDocument();
    expect(screen.getByText("再配置自己的模型（可选）")).toBeInTheDocument();
    expect(screen.getByText("最后了解审批与紧急停止")).toBeInTheDocument();
    expect(screen.getByText(/不联网、不碰真实桌面/)).toBeInTheDocument();
    expect(screen.getByText(/Ctrl\+Alt\+Shift\+Escape/)).toBeInTheDocument();
    expect(screen.getByText(/Alpha 预览/)).toBeInTheDocument();
  });

  it("wires each step action and both dismiss controls", async () => {
    const user = userEvent.setup();
    const props = renderCard();
    await user.click(screen.getByRole("button", { name: /免 Key 一键体验/ }));
    expect(props.onTryDemo).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: /打开模型设置/ }));
    expect(props.onOpenProviderSettings).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: /查看环境与安全/ }));
    expect(props.onOpenSystemSettings).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: /知道了，不再提示/ }));
    expect(props.onDismiss).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "关闭新手引导" }));
    expect(props.onDismiss).toHaveBeenCalledTimes(2);
  });

  it("disables the demo action while busy", () => {
    renderCard({ busy: true });
    expect(screen.getByRole("button", { name: /免 Key 一键体验/ })).toBeDisabled();
  });
});

describe("shouldShowOnboarding", () => {
  it("shows for a fresh user with only the demo provider configured", () => {
    expect(
      shouldShowOnboarding({ taskCount: 0, providers: providersFixture, dismissed: false }),
    ).toBe(true);
  });

  it("hides after dismissal, with task history, or with a configured model", () => {
    expect(
      shouldShowOnboarding({ taskCount: 0, providers: providersFixture, dismissed: true }),
    ).toBe(false);
    expect(
      shouldShowOnboarding({ taskCount: 1, providers: providersFixture, dismissed: false }),
    ).toBe(false);
    const configured = providersFixture.map((provider) =>
      provider.id === "demo"
        ? provider
        : { ...provider, config: { ...provider.config, configured: true } },
    );
    expect(shouldShowOnboarding({ taskCount: 0, providers: configured, dismissed: false })).toBe(
      false,
    );
  });

  it("persists dismissal in local storage only", () => {
    window.localStorage.removeItem(ONBOARDING_DISMISSED_KEY);
    expect(onboardingDismissed(window.localStorage)).toBe(false);
    dismissOnboarding(window.localStorage);
    expect(onboardingDismissed(window.localStorage)).toBe(true);
    window.localStorage.removeItem(ONBOARDING_DISMISSED_KEY);
  });
});
