import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { isOverlayMode } from "../App";
import { makeTask, providersFixture, systemFixture } from "../test/fixtures";
import { OverlayView } from "./OverlayView";

function renderOverlay(overrides: Partial<Parameters<typeof OverlayView>[0]> = {}) {
  const props = {
    providers: providersFixture,
    system: systemFixture,
    task: null,
    busyAction: null,
    composerError: null,
    actionError: null,
    onCreate: vi.fn(),
    onControl: vi.fn(),
    onResolve: vi.fn(),
    ...overrides,
  };
  render(<OverlayView {...props} />);
  return props;
}

describe("isOverlayMode", () => {
  it("only enables the compact overlay for overlay=1", () => {
    expect(isOverlayMode("?overlay=1")).toBe(true);
    expect(isOverlayMode("?overlay=0")).toBe(false);
    expect(isOverlayMode("")).toBe(false);
    expect(isOverlayMode("?foo=1")).toBe(false);
  });
});

describe("OverlayView", () => {
  it("renders only the compact composer without hero, examples or settings", () => {
    renderOverlay();
    expect(screen.getByText("OpenHandrail 悬浮模式")).toBeInTheDocument();
    expect(screen.getByText("描述你要完成的事")).toBeInTheDocument();
    expect(screen.getByLabelText("任务目标")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /开始任务/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "关闭悬浮窗" })).toBeInTheDocument();
    // 离线语音预留按钮：默认关闭时禁用并说明降级，不联网。
    expect(screen.getByRole("button", { name: "离线语音输入" })).toBeDisabled();
    expect(screen.getByText(/离线语音默认关闭/)).toBeInTheDocument();
    // 完整控制台的首屏文案、受控示例、信任侧栏与设置入口都不出现。
    expect(screen.queryByText(/把重复操作交给它/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /便签 · 保存草稿/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/安全不是提示词/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /模型设置/ })).not.toBeInTheDocument();
  });

  it("shows current task status, approval card and stop for a waiting task", async () => {
    const user = userEvent.setup();
    const task = makeTask({
      goal: "给团队发送消息：周报已更新",
      status: "waiting_approval",
      verification: "unverified",
      result_summary: "",
      pending_approval: {
        step_seq: 2,
        title: "点击发送（需要逐次审批）",
        action: { type: "click_element", element_id: "send-message", label: "发送消息" },
        action_summary: "点击 [发送消息]（send-message）",
        action_hash: "b".repeat(64),
        risk: "external_side_effect",
        rule_id: "approval.external_side_effect",
        reasons: ["该动作可能向外部发送内容。"],
        requested_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + 120_000).toISOString(),
      },
    });
    const props = renderOverlay({ task });

    expect(screen.getByText("等待审批")).toBeInTheDocument();
    expect(screen.getByText("给团队发送消息：周报已更新")).toBeInTheDocument();
    expect(screen.getByTestId("approval-card")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /批准这一次/ }));
    expect(props.onResolve).toHaveBeenCalledWith("approve_once");

    await user.click(screen.getByRole("button", { name: /^停止$/ }));
    expect(props.onControl).toHaveBeenCalledWith("stop");
  });

  it("hides the stop button once the task is terminal", () => {
    renderOverlay({ task: makeTask({ status: "completed" }) });
    expect(screen.getByText("当前任务")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^停止$/ })).not.toBeInTheDocument();
    expect(screen.queryByTestId("approval-card")).not.toBeInTheDocument();
  });

  it("closes on Escape and hints when the browser refuses window.close", async () => {
    const close = vi.fn();
    vi.stubGlobal("close", close);
    try {
      renderOverlay();
      fireEvent.keyDown(window, { key: "Escape" });
      expect(close).toHaveBeenCalledTimes(1);
      expect(
        await screen.findByText(/浏览器未允许自动关闭此页面/, {}, { timeout: 2000 }),
      ).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
