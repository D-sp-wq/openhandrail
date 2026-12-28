import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import * as voice from "../voice";
import { makeTask, providersFixture, systemFixture } from "../test/fixtures";
import { DesktopCapsule } from "./DesktopCapsule";

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

function setup(overrides: Partial<Parameters<typeof DesktopCapsule>[0]> = {}) {
  let talk: (down: boolean) => void = () => {};
  const shell = {
    hide: vi.fn(), yieldFocus: vi.fn(), console: vi.fn(), notifyApproval: vi.fn(), resize: vi.fn(),
    onSummon: () => () => {}, talkEnabled: true,
    onTalk: (callback: typeof talk) => { talk = callback; return () => {}; },
  };
  vi.stubGlobal("handrailWindow", shell);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  const props = {
    providers: providersFixture, system: systemFixture, task: null, busyAction: null,
    composerError: null, actionError: null, onControl: vi.fn(), onResolve: vi.fn(),
    onCreate: vi.fn().mockResolvedValue(true), ...overrides,
  };
  const { rerender } = render(<DesktopCapsule {...props} />);
  return { shell, props, rerender, field: screen.getByLabelText("任务目标"), talk: (down: boolean) => talk(down) };
}

function visionSetup(task: ReturnType<typeof makeTask> | null = null, apps = ["editor"]) {
  const [local, model] = providersFixture;
  const configured = { ...model, config: { ...model.config, configured: true, model: "screen-model",
    base_url: "https://example.test/v1", revision: 0 } };
  return setup({
    task,
    providers: [local, configured, { ...configured, id: "text", display_name: "Text", supports_image_input: false },
      { ...model, id: "unset", display_name: "Unset" }],
    system: { ...systemFixture, allowed_apps: apps, capsule_windows: ["editor"], capsule_vision: true,
      driver: { ...systemFixture.driver, real_input: true } },
  });
}

it("stays local by default and can activate an explicitly bound window", async () => {
  const { field, props } = visionSetup();
  expect(screen.getByLabelText("模型")).toHaveValue("demo");
  expect(screen.queryByRole("option", { name: /Text/ })).toBeNull();
  expect(screen.getByRole("option", { name: /Unset/ })).toBeDisabled();
  expect(screen.getByText(/打开editor并点击/)).toBeInTheDocument();
  const goal = "打开editor并点击“确定”";
  fireEvent.change(field, { target: { value: goal } });
  await act(async () => fireEvent.keyDown(field, { key: "Enter" }));
  expect(props.onCreate).toHaveBeenCalledWith({ goal, mode: "act", provider_id: "demo" }, undefined);
});

it.each(["act", "guide"])("needs explicit consent before every visual %s and keeps the original prompt", async mode => {
  vi.useFakeTimers();
  const { field, props, shell } = visionSetup();
  fireEvent.change(screen.getByLabelText("模型"), { target: { value: "openai" } });
  if (mode === "guide") fireEvent.click(screen.getByRole("button", { name: "指导" }));
  const goal = "编辑区在哪里？";
  fireEvent.change(field, { target: { value: goal } });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(screen.getByText("https://example.test/v1")).toBeInTheDocument();
  expect(screen.getByText(/OpenAI · screen-model/)).toBeInTheDocument();
  expect(screen.getByText(/截图、控件信息/)).toBeInTheDocument();
  expect(screen.getByLabelText("模型")).toBeDisabled();
  fireEvent.keyDown(field, { key: "Enter" });
  await act(async () => vi.advanceTimersByTimeAsync(4000));
  expect(shell.yieldFocus).not.toHaveBeenCalled();
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("仅本次允许发送"));
  await act(async () => vi.advanceTimersByTimeAsync(1000));
  fireEvent.keyDown(window, { key: "Escape" });
  expect(shell.hide).not.toHaveBeenCalled();
  await act(async () => vi.advanceTimersByTimeAsync(4000));
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.keyDown(field, { key: "Enter" });
  fireEvent.click(screen.getByText("仅本次允许发送"));
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(shell.yieldFocus).toHaveBeenCalledOnce();
  expect(props.onCreate).toHaveBeenCalledWith({ goal, mode, provider_id: "openai", vision_revision: 0 }, undefined);
  fireEvent.change(field, { target: { value: goal } });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(screen.getByText("仅本次允许发送")).toBeInTheDocument();
  expect(props.onCreate).toHaveBeenCalledOnce();
});

it("requires a task scope and separate consent for continuous visual execution, then resets it", async () => {
  vi.useFakeTimers();
  const { field, props, shell } = visionSetup(null, ["editor", "notepad", "mspaint"]);
  expect(screen.queryByRole("checkbox", { name: /连续视觉规划/ })).toBeNull();
  fireEvent.change(screen.getByLabelText("模型"), { target: { value: "openai" } });
  const continuous = () => screen.getByRole("checkbox", { name: /连续视觉规划/ });
  expect(continuous()).not.toBeChecked();
  fireEvent.click(continuous());
  const goal = "切换到记事本并输入周报";
  fireEvent.change(field, { target: { value: goal } });
  const submit = screen.getByRole("button", { name: "开始任务" });
  expect(submit).toBeDisabled();
  fireEvent.keyDown(field, { key: "Enter" });
  expect(screen.queryByLabelText("确认视觉规划")).toBeNull();
  fireEvent.click(screen.getByLabelText("notepad"));
  fireEvent.click(screen.getByLabelText("editor"));
  fireEvent.click(submit);
  expect(screen.getByLabelText("确认视觉规划")).not.toHaveTextContent("mspaint");
  expect(screen.getByText("本任务仅限 editor、notepad")).toBeInTheDocument();
  expect(screen.getByText(/最多发送 8 次/)).toBeInTheDocument();
  expect(screen.getByText(/最多自动重新规划 2 次/)).toBeInTheDocument();
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("仅本任务允许连续发送"));
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(shell.yieldFocus).toHaveBeenCalledOnce();
  expect(props.onCreate).toHaveBeenCalledWith({
    goal, mode: "act", provider_id: "openai", vision_revision: 0, vision_apps: ["editor", "notepad"],
  }, undefined);
  expect(continuous()).not.toBeChecked();
});

it("cancels continuous transfer if the grant changes and never includes scope in guidance", async () => {
  vi.useFakeTimers();
  const { props, field, rerender, shell } = visionSetup(null, ["editor", "notepad"]);
  fireEvent.change(screen.getByLabelText("模型"), { target: { value: "openai" } });
  fireEvent.click(screen.getByRole("checkbox", { name: /连续视觉规划/ }));
  fireEvent.click(screen.getByLabelText("editor"));
  fireEvent.click(screen.getByLabelText("notepad"));
  fireEvent.change(field, { target: { value: "请找编辑区" } });
  fireEvent.keyDown(field, { key: "Enter" });
  fireEvent.click(screen.getByText("仅本任务允许连续发送"));
  rerender(<DesktopCapsule {...props} system={{ ...props.system!, allowed_apps: ["editor"] }} />);
  await act(async () => vi.advanceTimersByTimeAsync(4000));
  expect(shell.yieldFocus).not.toHaveBeenCalled();
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "指导" }));
  expect(screen.queryByRole("checkbox", { name: /连续视觉规划/ })).toBeNull();
  fireEvent.keyDown(field, { key: "Enter" });
  fireEvent.click(screen.getByText("仅本次允许发送"));
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(props.onCreate).toHaveBeenCalledWith({
    goal: "请找编辑区", mode: "guide", provider_id: "openai", vision_revision: 0,
  }, undefined);
});

it("shows replanning progress, stops execution and requires new consent within the old scope", async () => {
  vi.useFakeTimers();
  const task = makeTask({ status: "planning", provider_id: "openai", vision_apps: ["editor", "notepad"],
    vision_rounds: 3, vision_retries: 1 });
  const { field, props, rerender } = visionSetup(task, ["editor", "mspaint", "notepad"]);
  expect(screen.getByText(/连续规划 3\/8 轮 · 自动重新规划 1\/2 次/)).toBeInTheDocument();
  expect(screen.getByText("任务范围 editor、notepad")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "打断改口" }));
  expect(props.onControl).toHaveBeenCalledWith("stop");
  const stopped = { ...task, status: "stopped" as const, can_revise: true, version: task.version + 1 };
  rerender(<DesktopCapsule {...props} task={stopped} />);
  expect(screen.getByRole("checkbox", { name: /连续视觉规划/ })).toBeDisabled();
  expect(screen.queryByLabelText("mspaint")).toBeNull();
  fireEvent.click(screen.getByLabelText("notepad"));
  fireEvent.change(field, { target: { value: "只在当前窗口写入" } });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(screen.getByText("本任务仅限 editor")).toBeInTheDocument();
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("仅本任务允许连续发送"));
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(props.onCreate).toHaveBeenCalledWith(expect.objectContaining({
    vision_revision: 0, vision_apps: ["editor"],
  }), stopped);
});

it("drops a continuous scope when a stopped task cannot be revised", () => {
  const task = makeTask({ status: "running", provider_id: "openai", vision_apps: ["editor"] });
  const { props, rerender, field } = visionSetup(task, ["editor", "notepad"]);
  expect(screen.getByLabelText("模型")).toHaveValue("openai");
  fireEvent.change(field, { target: { value: "请换个目标" } });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(props.onControl).toHaveBeenCalledWith("stop");
  rerender(<DesktopCapsule {...props} task={{ ...task, status: "stopped", can_revise: false }} />);
  expect(screen.getByRole("checkbox", { name: /连续视觉规划/ })).not.toBeChecked();
  expect(screen.queryByLabelText("editor")).toBeNull();
  expect(field).toHaveValue("请换个目标");
  expect(props.onCreate).not.toHaveBeenCalled();
});

it("cancels a pending screenshot immediately when hidden without a visibility event", async () => {
  vi.useFakeTimers();
  const { props, field, shell } = visionSetup();
  fireEvent.change(screen.getByLabelText("模型"), { target: { value: "openai" } });
  fireEvent.click(screen.getByRole("checkbox", { name: /连续视觉规划/ }));
  fireEvent.click(screen.getByLabelText("editor"));
  fireEvent.change(field, { target: { value: "帮我找到按钮" } });
  fireEvent.keyDown(field, { key: "Enter" });
  fireEvent.click(screen.getByText("仅本任务允许连续发送"));
  fireEvent.click(screen.getByLabelText("隐藏到托盘"));
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(shell.hide).toHaveBeenCalledOnce();
  expect(shell.yieldFocus).not.toHaveBeenCalled();
  expect(props.onCreate).not.toHaveBeenCalled();
  expect(field).toHaveValue("帮我找到按钮");
});

it.each(["停止 · Esc", "打断改口", "隐藏到托盘"])("cancels a switch countdown locally on %s", async label => {
  vi.useFakeTimers();
  const hash = "b".repeat(64);
  const task = makeTask({ status: "waiting_approval", provider_id: "openai", vision_apps: ["editor", "notepad"],
    pending_approval: {
      step_seq: 0, title: "切换应用", action: { type: "open_app", app: "notepad" }, action_summary: "打开记事本",
      action_hash: hash, risk: "reversible_write", rule_id: "approval.capsule_vision", reasons: [], replan: true,
      requested_at: new Date().toISOString(), expires_at: new Date(Date.now() + 60_000).toISOString(),
    } });
  const preview = vi.spyOn(api, "approvalPreview").mockResolvedValue({
    task_id: task.id, step_seq: 0, action_hash: hash, mime: "image/jpeg",
    width: 640, height: 480, jpeg: "AAAA", frames_persisted: false, x: null, y: null,
  });
  try {
    const { shell, props } = visionSetup(task, ["editor", "notepad"]);
    await act(async () => {});
    fireEvent.load(screen.getByAltText("切换前的窗口预览"));
    fireEvent.click(screen.getByText("3 秒后批准这一次"));
    expect(screen.getByText("取消倒计时")).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: label }));
    await act(async () => vi.advanceTimersByTimeAsync(3100));
    if (label === "隐藏到托盘") expect(shell.hide).toHaveBeenCalledOnce();
    else expect(props.onControl).toHaveBeenCalledWith("stop");
    expect(props.onResolve).not.toHaveBeenCalled();
    expect(shell.yieldFocus).not.toHaveBeenCalled();
    expect(preview).toHaveBeenCalledOnce();
  } finally { preview.mockRestore(); }
});

it("invalidates consent on a provider refresh, including for a revision", async () => {
  vi.useFakeTimers();
  const task = makeTask({ status: "stopped", mode: "act", provider_id: "openai", can_revise: true });
  const { props, field, rerender } = visionSetup(task);
  fireEvent.click(screen.getByRole("button", { name: "改口继续" }));
  expect(screen.queryByRole("checkbox", { name: /连续视觉规划/ })).toBeNull();
  fireEvent.change(field, { target: { value: "换成右边的按钮" } });
  fireEvent.keyDown(field, { key: "Enter" });
  fireEvent.click(screen.getByText("仅本次允许发送"));
  const next = props.providers.map(p => ({ ...p, config: { ...p.config, revision: 1, base_url: "https://new.test/" } }));
  rerender(<DesktopCapsule {...props} providers={next} />);
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.keyDown(field, { key: "Enter" });
  expect(screen.getByText("https://new.test/")).toBeInTheDocument();
  fireEvent.click(screen.getByText("仅本次允许发送"));
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(props.onCreate).toHaveBeenCalledWith(expect.objectContaining({ vision_revision: 1 }), task);
});

it("interrupts first and submits a revision only after the user confirms", async () => {
  const task = makeTask({ status: "running", mode: "act" });
  const { props, field, rerender } = setup({ task });
  fireEvent.click(screen.getByRole("button", { name: "打断改口" }));
  expect(props.onControl).toHaveBeenCalledWith("stop");
  const stopped = { ...task, status: "stopped" as const, can_revise: true, version: task.version + 1 };
  rerender(<DesktopCapsule {...props} task={stopped} />);
  expect(screen.getByLabelText("模型")).toBeDisabled();
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: "新目标" } });
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "提交改口" })));
  expect(props.onCreate).toHaveBeenCalledWith(expect.objectContaining({ goal: "新目标" }), stopped);
});

it("answers a progress question locally without stopping or submitting", () => {
  const { field, props } = setup({ task: makeTask({ status: "running" }) });
  fireEvent.change(field, { target: { value: "你刚才点了什么？" } });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(screen.getByText("已打开计算器。").closest("details")).toHaveAttribute("open");
  expect(props.onCreate).not.toHaveBeenCalled();
  expect(props.onControl).not.toHaveBeenCalled();
});

it("requires acknowledgement of partial input before revising", () => {
  const task = makeTask({ status: "stopped", mode: "act", can_revise: true, revision_review_required: true });
  const { field } = setup({ task });
  fireEvent.click(screen.getByRole("button", { name: "改口继续" }));
  fireEvent.change(field, { target: { value: "在当前记事本输入“后续”" } });
  const submit = screen.getByRole("button", { name: "提交改口" });
  expect(submit).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox", { name: /我已核对/ }));
  expect(submit).toBeEnabled();
});

it("lets the user cancel before reading a real target and yields focus on submission", async () => {
  vi.useFakeTimers();
  const { props, field, shell } = setup({ system: { ...systemFixture, allowed_apps: ["notepad"],
    driver: { ...systemFixture.driver, real_input: true } } });
  expect(screen.getByText("真实桌面")).toBeInTheDocument();
  expect(screen.getByLabelText("模型")).toBeDisabled();
  fireEvent.change(field, { target: { value: "在当前记事本输入“hello”" } });
  fireEvent.keyDown(field, { key: "Enter" });
  fireEvent.keyDown(window, { key: "Escape" });
  await act(async () => vi.advanceTimersByTimeAsync(3000));
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.keyDown(field, { key: "Enter" });
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(shell.yieldFocus).toHaveBeenCalledOnce();
  expect(props.onCreate).toHaveBeenCalledOnce();
});

it("converts a location question to a read-only request and previews multi-app actions", async () => {
  vi.useFakeTimers();
  const { props, field } = setup({ system: { ...systemFixture, allowed_apps: ["notepad", "mspaint"],
    driver: { ...systemFixture.driver, real_input: true } } });
  fireEvent.change(field, { target: { value: "编辑区在哪里？" } });
  expect(screen.getByText(/只读定位 · 高亮/)).toBeInTheDocument();
  fireEvent.keyDown(field, { key: "Enter" });
  for (let i = 0; i < 3; i++) await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(props.onCreate).toHaveBeenCalledWith({ goal: "高亮“编辑区”", mode: "guide", provider_id: "demo" }, undefined);
  fireEvent.change(field, { target: { value: "先打开画图，再打开记事本写下你好" } });
  expect(screen.getByText(/识别为 · 打开画图然后打开记事本并输入“你好”/)).toBeInTheDocument();
  await act(async () => fireEvent.keyDown(field, { key: "Enter" }));
  expect(props.onCreate).toHaveBeenLastCalledWith({ goal: "打开画图然后打开记事本并输入“你好”", mode: "act", provider_id: "demo" }, undefined);
});

it("keeps IME confirmation and Shift+Enter separate from submission", async () => {
  const { shell, field, props } = setup();
  fireEvent.change(field, { target: { value: "计算 1+2" } });
  fireEvent.keyDown(field, { key: "Enter", isComposing: true });
  fireEvent.keyDown(field, { key: "Enter", shiftKey: true });
  fireEvent.keyDown(window, { key: "Escape" });
  expect(shell.hide).toHaveBeenCalledOnce();
  expect(props.onCreate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "演练" }));
  fireEvent.keyDown(field, { key: "Enter" });
  expect(props.onCreate).toHaveBeenCalledWith({ goal: "计算 1+2", mode: "dry_run", provider_id: "demo" }, undefined);
  await waitFor(() => expect(field).toHaveValue(""));
});

it("stops an active task without hiding the capsule or approving", () => {
  const { shell, props } = setup({ task: makeTask({ status: "running" }) });
  fireEvent.keyDown(window, { key: "Escape" });
  expect(props.onControl).toHaveBeenCalledWith("stop");
  expect(shell.hide).not.toHaveBeenCalled();
  expect(props.onResolve).not.toHaveBeenCalled();
});

function withVoice(task: ReturnType<typeof makeTask> | null, text: string) {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  vi.spyOn(voice, "startRecording").mockResolvedValue(() => new Blob(["test"]));
  const transcribe = vi.spyOn(api, "transcribe").mockResolvedValue({ text });
  return { transcribe, ...setup({ task, system: {
    ...systemFixture, voice: { ...systemFixture.voice!, enabled: true, state: "ready", engine_available: true },
  } }) };
}

it("only appends on push-to-talk release and lets Escape cancel first", async () => {
  const { talk, shell, field, props, transcribe } = withVoice(null, "计算 2+3");
  await act(async () => talk(true));
  fireEvent.keyDown(window, { key: "Escape" });
  await act(async () => talk(false));
  expect(transcribe).not.toHaveBeenCalled();
  expect(shell.hide).not.toHaveBeenCalled();
  await act(async () => talk(true));
  await act(async () => talk(false));
  expect(field).toHaveValue("计算 2+3");
  expect(props.onCreate).not.toHaveBeenCalled();
  expect(props.onControl).not.toHaveBeenCalled();
});

it("stops on voice key-down and keeps recording until release across the stop response", async () => {
  const task = makeTask({ status: "running" });
  const { talk, field, props, rerender, transcribe } = withVoice(task, "改到周五");
  await act(async () => talk(true));
  expect(props.onControl).toHaveBeenCalledWith("stop");
  expect(transcribe).not.toHaveBeenCalled();
  rerender(<DesktopCapsule {...props} busyAction="stop" />);
  const stopped = { ...task, status: "stopped" as const, version: task.version + 1, can_revise: true };
  rerender(<DesktopCapsule {...props} task={stopped} />);
  await act(async () => talk(false));
  expect(field).toHaveValue("改到周五");
  expect(props.onControl).toHaveBeenCalledOnce();
  expect(props.onCreate).not.toHaveBeenCalled();
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "提交改口" })));
  expect(props.onCreate).toHaveBeenCalledWith(expect.objectContaining({ goal: "改到周五" }), stopped);
});

it("interrupts a pending desktop approval and cancels its countdown", async () => {
  vi.useFakeTimers();
  const task = makeTask({ status: "waiting_approval", pending_approval: {
    step_seq: 0, title: "输入", action: { type: "type_text", text: "原内容" }, action_summary: "输入文字",
    action_hash: "a".repeat(64), risk: "external_side_effect", rule_id: "approval.capsule_input", reasons: [],
    requested_at: new Date().toISOString(), expires_at: new Date(Date.now() + 60_000).toISOString(),
  } });
  const { shell, field, props, rerender } = withVoice(task, "新内容");
  fireEvent.click(screen.getByText("3 秒后批准这一次"));
  const button = screen.getByRole("button", { name: "按住打断改口" });
  button.focus();
  await act(async () => fireEvent.keyDown(button, { key: " " }));
  expect(props.onControl).toHaveBeenCalledWith("stop");
  act(() => { vi.advanceTimersByTime(3500); });
  expect(props.onResolve).not.toHaveBeenCalled();
  expect(shell.yieldFocus).not.toHaveBeenCalled();
  rerender(<DesktopCapsule {...props} task={{ ...task, status: "stopped", can_revise: true, pending_approval: null }} />);
  expect(button).toHaveFocus();
  await act(async () => fireEvent.keyUp(button, { key: " " }));
  expect(field).toHaveValue("新内容");
  expect(props.onCreate).not.toHaveBeenCalled();
});

it.each(["停", "停 止。", "停一下", "Stop!"])("preserves the draft on a stop-only utterance (%s)", async text => {
  const { talk, props, field } = withVoice(makeTask({ status: "running" }), text);
  fireEvent.change(field, { target: { value: "未提交" } });
  await act(async () => talk(true));
  await act(async () => talk(false));
  expect(field).toHaveValue("未提交");
  expect(props.onControl).toHaveBeenCalledWith("stop");
  expect(props.onCreate).not.toHaveBeenCalled();
});

it("discards an outstanding transcription when a different task takes over", async () => {
  const { talk, field, props, rerender, transcribe } = withVoice(makeTask({ status: "running" }), "旧内容");
  let resolve!: (value: { text: string }) => void;
  transcribe.mockReturnValue(new Promise(done => { resolve = done; }));
  await act(async () => talk(true));
  await act(async () => talk(false));
  rerender(<DesktopCapsule {...props} task={makeTask({ id: "other", status: "running" })} />);
  expect(transcribe.mock.calls[0][1].aborted).toBe(true);
  await act(async () => resolve({ text: "旧内容" }));
  expect(field).toHaveValue("");
  expect(props.onControl).toHaveBeenCalledOnce();
});

it("keeps a typed interruption as a draft until its second confirmation", () => {
  const task = makeTask({ status: "running" });
  const { field, props, rerender } = setup({ task });
  fireEvent.change(field, { target: { value: "新计划" } });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(props.onControl).toHaveBeenCalledWith("stop");
  rerender(<DesktopCapsule {...props} task={{ ...task, status: "stopped", can_revise: true }} />);
  expect(screen.getByRole("button", { name: "提交改口" })).toBeEnabled();
  expect(field).toHaveValue("新计划");
  expect(props.onCreate).not.toHaveBeenCalled();
});
