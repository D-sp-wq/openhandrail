import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import * as voice from "../voice";
import { makeTask, providersFixture, systemFixture } from "../test/fixtures";
import { DesktopCapsule } from "./DesktopCapsule";

afterEach(() => vi.unstubAllGlobals());

function setup(overrides: Partial<Parameters<typeof DesktopCapsule>[0]> = {}) {
  let talk: (down: boolean) => void = () => {};
  const shell = {
    hide: vi.fn(), console: vi.fn(), notifyApproval: vi.fn(), resize: vi.fn(),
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
  render(<DesktopCapsule {...props} />);
  return { shell, props, field: screen.getByLabelText("任务目标"), talk: (down: boolean) => talk(down) };
}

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
  expect(props.onCreate).toHaveBeenCalledWith({ goal: "计算 1+2", mode: "dry_run", provider_id: "demo" });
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
