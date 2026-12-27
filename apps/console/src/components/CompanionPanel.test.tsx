import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { CompanionPanel } from "./CompanionPanel";
import { Dictation } from "./Dictation";

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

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
