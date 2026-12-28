import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { startRecording } from "../voice";
import { MicrophoneControls } from "./MicrophoneControls";

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

function fakeAudio() {
  const track = Object.assign(new EventTarget(), {
    stop: vi.fn(), getSettings: vi.fn(() => ({ deviceId: "usb" })),
  });
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  const getUserMedia = vi.fn().mockResolvedValue(stream);
  const enumerateDevices = vi.fn().mockResolvedValue([
    { kind: "audioinput", label: "有线耳机", deviceId: "usb" },
    { kind: "audioinput", label: "系统默认", deviceId: "default" },
    { kind: "audiooutput", label: "扬声器", deviceId: "output" },
  ]);
  const mediaDevices = Object.assign(new EventTarget(), { getUserMedia, enumerateDevices });
  vi.stubGlobal("navigator", { mediaDevices });
  const close = vi.fn(), fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("AudioContext", class {
    sampleRate = 16000;
    audioWorklet = { addModule: vi.fn() };
    resume = vi.fn();
    close = close;
    createMediaStreamSource = () => ({ connect: vi.fn() });
  });
  const port = { close: vi.fn(), onmessage: null as null | ((message: { data: ArrayBuffer }) => void) };
  vi.stubGlobal("AudioWorkletNode", class {
    port = port;
    disconnect = vi.fn();
  });
  const emit = (value: number) => {
    for (let i = 0; i < 13; i++) port.onmessage?.({ data: new Int16Array(128).fill(value).buffer });
  };
  return { close, fetch, track, port, emit, mediaDevices, getUserMedia, enumerateDevices };
}

const button = (name: string) => screen.getByRole("button", { name });
const meter = () => screen.getByLabelText("麦克风电平") as HTMLMeterElement;
const start = () => act(async () => fireEvent.click(button("测试麦克风")));

async function setup() {
  const audio = fakeAudio();
  vi.useFakeTimers();
  const onChange = vi.fn();
  const view = (deviceId = "", running = false) =>
    <MicrophoneControls deviceId={deviceId} running={running} level={75} onChange={onChange} />;
  const rendered = render(view());
  await act(async () => {});
  return { ...audio, ...rendered, view, onChange };
}

it("enumerates inputs without permission, explicitly selects one and tests only levels for five seconds", async () => {
  const { getUserMedia, onChange, rerender, view, track, close, emit, fetch } = await setup();
  expect(getUserMedia).not.toHaveBeenCalled();
  expect(screen.getAllByRole("option")).toHaveLength(2);
  fireEvent.change(screen.getByLabelText("输入麦克风"), { target: { value: "usb" } });
  expect(onChange).toHaveBeenCalledWith("usb");
  rerender(view("usb"));
  await start();
  expect(getUserMedia).toHaveBeenCalledExactlyOnceWith({ audio: {
    channelCount: 1, deviceId: { exact: "usb" }, echoCancellation: true, noiseSuppression: true, autoGainControl: true,
  } });
  expect(screen.getByLabelText("输入麦克风")).toBeDisabled();
  act(() => emit(2000));
  expect(meter().value).toBeGreaterThan(40);
  act(() => emit(0));
  expect(meter().value).toBe(0);
  act(() => vi.advanceTimersByTime(4999));
  expect(track.stop).not.toHaveBeenCalled();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.getByText(/已收到声音/)).toBeInTheDocument();
  expect(track.stop).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
  expect(fetch).not.toHaveBeenCalled();
});

it("diagnoses silent input and does not fall back if the selected device disappears", async () => {
  const { getUserMedia, rerender, view, emit, enumerateDevices, mediaDevices } = await setup();
  rerender(view("usb"));
  await start();
  act(() => emit(20));
  act(() => vi.advanceTimersByTime(5000));
  expect(screen.getByText(/未收到明显声音/)).toBeInTheDocument();
  enumerateDevices.mockResolvedValue([]);
  await act(async () => { mediaDevices.dispatchEvent(new Event("devicechange")); });
  expect(screen.getByText("所选设备不可用")).toBeInTheDocument();
  getUserMedia.mockRejectedValue(new DOMException("gone", "OverconstrainedError"));
  await start();
  expect(screen.getByText(/找不到所选麦克风/)).toBeInTheDocument();
  expect(getUserMedia).toHaveBeenCalledTimes(2);
});

it.each(["unmount", "blur", "stop", "disconnect", "dialogue"])("releases a diagnostic stream on %s", async action => {
  const { port, track, close, unmount, rerender, view, getUserMedia } = await setup();
  await start();
  expect(getUserMedia.mock.calls[0][0].audio).not.toHaveProperty("deviceId");
  if (action === "unmount") unmount();
  if (action === "blur") fireEvent.blur(window);
  if (action === "stop") fireEvent.click(button("停止测试"));
  if (action === "disconnect") {
    act(() => { track.dispatchEvent(new Event("ended")); });
    expect(screen.getByText(/麦克风已断开/)).toBeInTheDocument();
  }
  if (action === "dialogue") {
    await act(async () => rerender(view("", true)));
    expect(meter().value).toBe(75);
    expect(screen.queryByLabelText("输入麦克风")).not.toBeInTheDocument();
  }
  act(() => vi.advanceTimersByTime(30000));
  expect(getUserMedia).toHaveBeenCalledOnce();
  expect(track.stop).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
  expect(port.onmessage).toBeNull();
  expect(screen.queryByText(/检测完成/)).not.toBeInTheDocument();
});

it("reports denied access without exposing the native error or retrying", async () => {
  const { getUserMedia, close } = await setup();
  getUserMedia.mockRejectedValue(new DOMException("sensitive", "NotAllowedError"));
  await start();
  expect(screen.getByText(/麦克风权限未开启/)).toBeInTheDocument();
  expect(screen.queryByText(/sensitive/)).not.toBeInTheDocument();
  expect(getUserMedia).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
});

it("rejects and releases a different device returned in place of the selected microphone", async () => {
  const { track, close } = fakeAudio();
  await expect(startRecording(new AbortController().signal, vi.fn(), vi.fn(), { deviceId: "other" }))
    .rejects.toMatchObject({ name: "OverconstrainedError" });
  expect(track.stop).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
});
