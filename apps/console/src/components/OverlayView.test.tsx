import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { isOverlayMode } from "../App";
import { api } from "../api";
import * as voice from "../voice";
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
  const ready = {
    ...systemFixture,
    voice: { ...systemFixture.voice!, state: "ready" as const, enabled: true, engine_available: true },
  };

  it("appends a reviewed voice draft and never submits it", async () => {
    const audio = new Blob(["test"]);
    vi.spyOn(voice, "startRecording").mockResolvedValue(() => audio);
    const transcribe = vi.spyOn(api, "transcribe").mockResolvedValue({ text: "打开记事本" });
    const props = renderOverlay({ system: ready });
    const button = screen.getByRole("button", { name: /按住说话/ });
    const field = screen.getByLabelText("任务目标");
    fireEvent.change(field, { target: { value: "先" } });
    fireEvent.keyDown(button, { key: " " });
    await screen.findByText("录音中");
    expect(screen.getByRole("button", { name: /开始任务/ })).toBeDisabled();
    expect(transcribe).not.toHaveBeenCalled();
    fireEvent.keyUp(button, { key: " " });
    await screen.findByText(/已追加到草稿/);
    expect(transcribe).toHaveBeenCalledWith(audio, expect.any(AbortSignal));
    expect(field).toHaveValue("先打开记事本");
    expect(props.onCreate).not.toHaveBeenCalled();
    expect(props.onResolve).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /开始任务/ })).toBeEnabled();
  });

  it("cancels a pending result with Escape without closing or editing the draft", async () => {
    vi.spyOn(voice, "startRecording").mockResolvedValue(() => new Blob(["test"]));
    let resolve!: (value: { text: string }) => void;
    const transcribe = vi.spyOn(api, "transcribe").mockImplementation(() => new Promise(done => { resolve = done; }));
    const close = vi.spyOn(window, "close").mockImplementation(() => {});
    renderOverlay({ system: ready });
    const button = screen.getByRole("button", { name: /按住说话/ });
    fireEvent.keyDown(button, { key: "Enter" });
    await screen.findByText("录音中");
    fireEvent.keyUp(button, { key: "Enter" });
    await screen.findByText("识别中…");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    expect(transcribe.mock.calls[0][1].aborted).toBe(true);
    await act(async () => resolve({ text: "迟到的结果" }));
    expect(screen.getByLabelText("任务目标")).toHaveValue("");
  });

  it("cancels on early release and ignores permission granted later", async () => {
    let resolve!: (stop: () => Blob) => void;
    const recording = vi.spyOn(voice, "startRecording").mockImplementation(() => new Promise(done => { resolve = done; }));
    const transcribe = vi.spyOn(api, "transcribe");
    renderOverlay({ system: ready });
    const button = screen.getByRole("button", { name: /按住说话/ });
    fireEvent.keyDown(button, { key: " " });
    fireEvent.keyUp(button, { key: " " });
    expect(recording.mock.calls[0][0].aborted).toBe(true);
    await act(async () => resolve(() => new Blob(["test"])));
    expect(transcribe).not.toHaveBeenCalled();
    expect(screen.queryByText("录音中")).not.toBeInTheDocument();
  });

  it("keeps the original draft when appending would truncate a command", async () => {
    vi.spyOn(voice, "startRecording").mockResolvedValue(() => new Blob(["test"]));
    vi.spyOn(api, "transcribe").mockResolvedValue({ text: "不要发送" });
    renderOverlay({ system: ready });
    const button = screen.getByRole("button", { name: /按住说话/ });
    const field = screen.getByLabelText("任务目标");
    fireEvent.keyDown(button, { key: " " });
    await screen.findByText("录音中");
    fireEvent.change(field, { target: { value: "字".repeat(1999) } });
    fireEvent.keyUp(button, { key: " " });
    await screen.findByText(/已保留原草稿/);
    expect(field).toHaveValue("字".repeat(1999));
  });

  it("renders only the compact composer without hero, examples or settings", () => {
    renderOverlay();
    expect(screen.getByText("OpenHandrail 悬浮模式")).toBeInTheDocument();
    expect(screen.getByLabelText("任务目标")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /开始任务/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "关闭悬浮窗" })).toBeInTheDocument();
    // 离线语音默认关闭时禁用并说明降级。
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
describe("OverlayView 只读引导标注（ADR 0032）", () => {
  const annotations = [
    {
      element_id: "save-draft",
      index_or_grid: "1",
      bbox: [0, 0, 0.2, 0.1],
      source: "perception",
      confidence: 0.95,
      uncertain: false,
    },
    {
      element_id: "send-message",
      index_or_grid: "r2c2",
      bbox: [0.4, 0.4, 0.1, 0.1],
      source: "uia",
      confidence: 0.3,
      uncertain: true,
    },
  ];

  it("只读渲染编号/网格、来源与置信度，叠加层鼠标穿透且不抢焦点", () => {
    renderOverlay({ annotations });
    const layer = screen.getByTestId("overlay-annotations");
    expect(layer).toHaveAttribute("aria-hidden", "true");
    expect(layer.style.pointerEvents).toBe("none");
    expect(layer.className).toContain("pointer-events-none");
    expect(screen.getAllByTestId("overlay-annotation")).toHaveLength(2);
    // 编号与网格
    expect(screen.getByText("1")).toBeInTheDocument();
    expect(screen.getByText("r2c2")).toBeInTheDocument();
    // 来源与置信度（低置信度标“不确定”）
    expect(screen.getByText("perception")).toBeInTheDocument();
    expect(screen.getByText("uia")).toBeInTheDocument();
    expect(screen.getByText("95%")).toBeInTheDocument();
    expect(screen.getByText("不确定")).toBeInTheDocument();
    // 叠加层不含可聚焦控件（不抢焦点）。
    expect(layer.querySelectorAll("button, a, input, [tabindex]")).toHaveLength(0);
  });

  it("没有标注时不渲染叠加层", () => {
    renderOverlay();
    expect(screen.queryByTestId("overlay-annotations")).not.toBeInTheDocument();
  });
});
