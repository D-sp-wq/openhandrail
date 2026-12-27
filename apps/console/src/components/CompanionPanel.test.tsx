import { act, fireEvent, render, screen } from "@testing-library/react";
import { WindowCapture } from "./WindowCapture";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { CompanionPanel } from "./CompanionPanel";
import { Dictation } from "./Dictation";

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("keeps preview, desktop control and action approval separate", async () => {
  const user = userEvent.setup();
  const device = { id: "dev", name: "测试手机", fingerprint: "af01234567891234", expires_at: 123456789,
    last_seen: 1, online: true, scopes: [] };
  const state = { origin: "https://pc.example", devices: [device], online: true, pairing: false,
    desktop_apps: ["notepad"], preview_apps: ["notepad.exe"], stream_enabled: true };
  vi.spyOn(api, "devices").mockResolvedValue(state);
  const manage = vi.spyOn(api, "manageDevice").mockResolvedValue({ ...state, devices: [] });
  render(<CompanionPanel />);
  const desktop = await screen.findByLabelText(/真实桌面/);
  await user.click(desktop);
  expect(screen.getByLabelText("暂停、继续与停止")).toBeChecked();
  expect(screen.getByLabelText("逐次审批")).not.toBeChecked();
  expect(screen.getByLabelText(/读取 OCR/)).not.toBeChecked();
  expect(screen.getByLabelText(/请求主屏连续画面/)).not.toBeChecked();
  await user.click(screen.getByLabelText("暂停、继续与停止"));
  expect(desktop).not.toBeChecked();
  await user.click(screen.getByLabelText(/读取 OCR/));
  await user.click(screen.getByText("确认配对"));
  expect(manage).toHaveBeenCalledWith("confirm", { id: "dev", scopes: ["view_screen_preview"] });
});

it("cancels pending capture and only creates a draft after explicit selection", async () => {
  vi.useFakeTimers();
  const draft = vi.fn();
  const capture = vi.spyOn(api, "capture").mockResolvedValue({ app: "notepad.exe", text: "周五\n复盘",
    width: 400, height: 200, mask_count: 0, jpeg: "abc", status: "ok" });
  render(<WindowCapture vision={{ apps: ["notepad.exe"], mask_count: 0, ocr_context: false }} canWrite draft={draft}/>);
  fireEvent.click(screen.getByText("3 秒后截图"));
  fireEvent.click(screen.getByText("取消截图"));
  await act(() => vi.advanceTimersByTimeAsync(3100));
  expect(capture).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("3 秒后截图"));
  await act(() => vi.advanceTimersByTimeAsync(3100));
  expect(capture).toHaveBeenCalledWith(true);
  expect(draft).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("生成记事本任务草稿"));
  expect(draft).toHaveBeenCalledWith("打开记事本并输入“周五 复盘”");
  fireEvent.click(screen.getByText("清除预览"));
  expect(screen.queryByRole("img")).toBeNull();
});

it("shows the device fingerprint and grants only checked scopes", async () => {
  const user = userEvent.setup();
  const device = { id: "dev", name: "测试手机", fingerprint: "af01234567891234", expires_at: 123456789,
    last_seen: 1, online: true, scopes: [] };
  const state = { origin: "https://pc.example", devices: [device], online: true, pairing: false };
  vi.spyOn(api, "devices").mockResolvedValue(state);
  const manage = vi.spyOn(api, "manageDevice").mockResolvedValue({ ...state, devices: [] });
  render(<CompanionPanel />);
  expect(await screen.findByText(device.fingerprint)).toBeVisible();
  expect(screen.getByRole("checkbox", { name: "逐次审批" })).not.toBeChecked();
  await user.click(screen.getByRole("checkbox", { name: "暂停、继续与停止" }));
  await user.click(screen.getByRole("button", { name: "确认配对" }));
  expect(manage).toHaveBeenCalledWith("confirm", { id: "dev", scopes: ["control_task"] });
});

it("never starts a recognizer without local support", async () => {
  const start = vi.fn();
  vi.stubGlobal("SpeechRecognition", class { start = start; });
  render(<Dictation busy={false} onText={vi.fn()} onListen={vi.fn()} />);
  await userEvent.click(screen.getByText("本地听写"));
  expect(start).not.toHaveBeenCalled();
  expect(screen.getByRole("status")).toHaveTextContent("未启用云端识别");
});

it("dictates only final results with local processing enabled", async () => {
  const text = vi.fn();
  vi.stubGlobal("SpeechRecognition", class {
    processLocally = false;
    onresult!: (event: object) => void;
    start() {
      if (this.processLocally) this.onresult({ results: [{ isFinal: true, 0: { transcript: "便签" } }] });
    }
  });
  render(<Dictation busy={false} onText={text} onListen={vi.fn()} />);
  await userEvent.click(screen.getByText("本地听写"));
  expect(text).toHaveBeenCalledWith("便签");
});
