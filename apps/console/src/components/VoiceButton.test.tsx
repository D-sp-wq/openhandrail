import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import * as audio from "../voice";
import type { StreamFrame } from "../voice";
import { VoiceButton } from "./VoiceButton";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const readyVoice = {
  schema: "openhandrail.voice/v1",
  enabled: true,
  state: "ready" as const,
  engine: "vosk",
  language: "zh-CN",
  engine_available: true,
  tier: "lite",
  tiers: [],
  network: "never",
  audio_persisted: false,
  streaming: true,
  hint: "",
};

it("renders streaming partials and only appends the final transcript to the draft", async () => {
  vi.stubGlobal("handrailWindow", undefined);
  vi.spyOn(audio, "startRecording").mockResolvedValue(() => new Blob(["pcm"]));
  let resolveStream!: (frame: StreamFrame) => void;
  const stream = vi.spyOn(api, "streamTranscribe").mockImplementation((_audio, _signal, onFrame) => {
    onFrame?.({ text: "打开记事本", final: false });
    return new Promise(resolve => { resolveStream = resolve; });
  });
  const onText = vi.fn(() => true);
  render(
    <VoiceButton voice={readyVoice} busy={false} onActive={vi.fn()} onText={onText} />,
  );
  const button = screen.getByRole("button", { name: /按住说话/ });
  fireEvent.keyDown(button, { key: " " });
  await screen.findByText("录音中");
  fireEvent.keyUp(button, { key: " " });
  await screen.findByText(/识别中：打开记事本/);
  expect(onText).not.toHaveBeenCalled();
  await act(async () => resolveStream({ text: "打开记事本", final: true }));
  await screen.findByText(/已追加到草稿，提交前请核对/);
  expect(stream).toHaveBeenCalledOnce();
  expect(onText).toHaveBeenCalledWith("打开记事本", false);
});

it("keeps the legacy one-shot path when the engine does not advertise streaming", async () => {
  vi.stubGlobal("handrailWindow", undefined);
  vi.spyOn(audio, "startRecording").mockResolvedValue(() => new Blob(["pcm"]));
  const transcribe = vi.spyOn(api, "transcribe").mockResolvedValue({ text: "写下周报" });
  const stream = vi.spyOn(api, "streamTranscribe");
  const onText = vi.fn(() => true);
  render(
    <VoiceButton voice={{ ...readyVoice, streaming: false }} busy={false} onActive={vi.fn()} onText={onText} />,
  );
  const button = screen.getByRole("button", { name: /按住说话/ });
  fireEvent.keyDown(button, { key: " " });
  await screen.findByText("录音中");
  fireEvent.keyUp(button, { key: " " });
  await screen.findByText(/已追加到草稿，提交前请核对/);
  expect(stream).not.toHaveBeenCalled();
  expect(transcribe).toHaveBeenCalledOnce();
  expect(onText).toHaveBeenCalledWith("写下周报", false);
});