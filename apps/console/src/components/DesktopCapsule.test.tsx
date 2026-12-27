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

it("only appends on push-to-talk release and lets Escape cancel first", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  vi.spyOn(voice, "startRecording").mockResolvedValue(() => new Blob(["test"]));
  const transcribe = vi.spyOn(api, "transcribe").mockResolvedValue({ text: "计算 2+3" });
  const { talk, shell, field, props } = setup({ system: {
    ...systemFixture, voice: { ...systemFixture.voice!, enabled: true, state: "ready", engine_available: true },
  } });
  await act(async () => talk(true));
  fireEvent.keyDown(window, { key: "Escape" });
  await act(async () => talk(false));
  expect(transcribe).not.toHaveBeenCalled();
  expect(shell.hide).not.toHaveBeenCalled();
  await act(async () => talk(true));
  await act(async () => talk(false));
  expect(field).toHaveValue("计算 2+3");
  expect(props.onCreate).not.toHaveBeenCalled();
});
