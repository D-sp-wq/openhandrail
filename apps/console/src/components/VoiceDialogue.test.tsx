import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { makeTask, providersFixture, systemFixture } from "../test/fixtures";
import * as audio from "../voice";
import { DesktopCapsule } from "./DesktopCapsule";

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

const loud = new Int16Array(128).fill(2000).buffer;
const silence = new Int16Array(128).buffer;

function phrase(push: (frame: ArrayBuffer) => void) {
  for (let i = 0; i < 25; i++) push(loud);
  for (let i = 0; i < 80; i++) push(silence);
}

it("stops a microphone stream granted after the user has already cancelled", async () => {
  const close = vi.fn();
  const track = { stop: vi.fn() };
  const source = vi.fn();
  vi.stubGlobal("AudioContext", class {
    sampleRate = 16000;
    audioWorklet = { addModule: vi.fn() };
    resume = vi.fn();
    close = close;
    createMediaStreamSource = source;
  });
  let grant!: (stream: unknown) => void;
  const request = vi.fn(() => new Promise(resolve => { grant = resolve; }));
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: request } });
  const mic = new AbortController();
  const recording = audio.startRecording(mic.signal, vi.fn());
  await vi.waitFor(() => expect(request).toHaveBeenCalledOnce());
  mic.abort();
  grant({ getTracks: () => [track] });
  await expect(recording).rejects.toMatchObject({ name: "AbortError" });
  expect(track.stop).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
  expect(source).not.toHaveBeenCalled();
});

it("segments short phrases, retains bounded lead-in and caps continuous audio at 30 s", () => {
  const begin = vi.fn(), end = vi.fn();
  const detector = audio.createPhraseDetector(begin, end);
  for (let i = 0; i < 500; i++) detector.push(silence);
  detector.push(loud);
  for (let i = 0; i < 100; i++) detector.push(silence);
  expect(begin).not.toHaveBeenCalled();
  phrase(detector.push);
  expect(end.mock.calls[0][0].size).toBeLessThan(32000 * 1.1);
  expect(end.mock.calls[0][0].size).toBeGreaterThan(32000 * 0.8);
  for (let i = 0; i < 3750; i++) detector.push(loud);
  expect(end.mock.calls[1][0].size).toBe(30 * 32000);
  expect(begin).toHaveBeenCalledTimes(2);
});

const button = (name: string | RegExp) => screen.getByRole("button", { name });

function setup(task: ReturnType<typeof makeTask> | null = null) {
  const shell = { hide: vi.fn(), console: vi.fn(), resize: vi.fn(), onSummon: () => () => {}, notifyApproval: vi.fn() };
  vi.stubGlobal("handrailWindow", shell);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  const mic = vi.spyOn(audio, "startRecording").mockResolvedValue(() => new Blob());
  const transcribe = vi.spyOn(api, "transcribe");
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ reply: "总结" }) });
  vi.stubGlobal("fetch", fetch);
  const [local, model] = providersFixture;
  const configured = { ...model, config: { ...model.config, configured: true, revision: 2, model: "chat" } };
  const props = {
    providers: [local, configured], task, busyAction: null, composerError: null, actionError: null,
    system: { ...systemFixture, voice: { ...systemFixture.voice!, enabled: true, state: "ready" as const } },
    onControl: vi.fn(), onResolve: vi.fn(), onCreate: vi.fn(),
  };
  const { rerender } = render(<DesktopCapsule {...props} />);
  fireEvent.click(button("语音对话"));
  const start = async (remote = false) => {
    if (remote) fireEvent.change(screen.getByLabelText("对话模型"), { target: { value: model.id } });
    await act(async () => fireEvent.click(button(remote ? /允许本次对话/ : "开启麦克风")));
  };
  const say = async (text: string) => {
    transcribe.mockResolvedValueOnce({ text });
    await act(async () => phrase(mic.mock.calls[0][2]!));
  };
  return { mic, fetch, say, start, transcribe, shell, props, configured, rerender, field: screen.getByLabelText("任务目标") };
}

it("listens only on request, handles successive phrases locally and never auto-submits", async () => {
  const { mic, fetch, start, say, field, props, shell } = setup();
  expect(mic).not.toHaveBeenCalled();
  await start();
  await say("进 度 如 何？");
  expect(screen.getByText("当前没有任务。")).toBeInTheDocument();
  await say("会议记录");
  await say("下午三点");
  expect(field).toHaveValue("会议记录下午三点");
  fireEvent.keyDown(field, { key: "Enter" });
  expect(props.onCreate).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.keyDown(window, { key: "Escape" });
  expect(mic.mock.calls[0][0].aborted).toBe(true);
  expect(shell.hide).not.toHaveBeenCalled();
  expect(button("开始任务")).toBeEnabled();
});

it("stops the task for an explicit correction without approving or sending the draft", async () => {
  const { props, field, start, say } = setup(makeTask({ status: "running", mode: "act" }));
  await start();
  await say("批准");
  expect(props.onResolve).not.toHaveBeenCalled();
  await say("改 成 打开记事本");
  expect(props.onControl).toHaveBeenCalledWith("stop");
  expect(field).toHaveValue("打开记事本");
  expect(props.onCreate).not.toHaveBeenCalled();
});

it("confirms the destination before sending, only includes the latest three pairs and drafts on request", async () => {
  const { mic, fetch, field, say, configured, props } = setup();
  fireEvent.change(screen.getByLabelText("对话模型"), { target: { value: configured.id } });
  expect(screen.getByText(configured.config.base_url)).toBeInTheDocument();
  expect(mic).not.toHaveBeenCalled();
  await act(async () => fireEvent.click(button(/允许本次对话/)));
  await say("进度如何");
  for (let i = 1; i <= 5; i++) await say("提问" + i);
  expect(fetch).toHaveBeenCalledTimes(5);
  const [url, options] = fetch.mock.calls[4];
  expect(url).toBe("/api/v1/voice/dialogue");
  expect(options.redirect).toBe("error");
  const request = JSON.parse(options.body);
  expect(request).toMatchObject({ provider_id: configured.id, revision: 2 });
  expect(request.turns).toHaveLength(7);
  expect(request.turns[0]).toEqual({ role: "user", text: "提问2" });
  expect(field).toHaveValue("");
  fireEvent.click(button("追加回答到草稿"));
  expect(field).toHaveValue("总结");
  expect(props.onCreate).not.toHaveBeenCalled();
  expect(mic.mock.calls[0][0].aborted).toBe(true);
});

it("interrupts an outstanding model turn and drops a late reply", async () => {
  const { start, fetch, say } = setup();
  let resolve!: (value: unknown) => void;
  fetch.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  await start(true);
  await say("第一个问题");
  await say("第二个问题");
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => resolve({ ok: true, json: async () => ({ reply: "旧回答" }) }));
  expect(screen.queryByText("旧回答")).toBeNull();
  expect(JSON.parse(fetch.mock.calls[1][1].body).turns).toEqual([{ role: "user", text: "第二个问题" }]);
});

it("does not submit a pending model turn if the user returns to local mode", async () => {
  const { start, fetch, say, mic } = setup();
  let resolve!: (value: unknown) => void;
  fetch.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  await start(true);
  await say("第一个问题");
  fireEvent.click(button("结束对话"));
  expect(mic.mock.calls[0][0].aborted).toBe(true);
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  fireEvent.click(button("语音对话"));
  await start();
  await act(async () => resolve({ ok: true, json: async () => ({ reply: "旧回答" }) }));
  expect(screen.queryByText("旧回答")).toBeNull();
  expect(screen.getByText(/仅本机识别/)).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledOnce();
});

it("invalidates consent during local transcription if the model changes", async () => {
  const { mic, fetch, start, transcribe, configured, props, rerender } = setup();
  let resolve!: (value: { text: string }) => void;
  transcribe.mockReturnValue(new Promise(done => { resolve = done; }));
  await start(true);
  act(() => phrase(mic.mock.calls[0][2]!));
  const next = { ...configured, config: { ...configured.config, revision: 3 } };
  rerender(<DesktopCapsule {...props} providers={[providersFixture[0], next]} />);
  expect(mic.mock.calls[0][0].aborted).toBe(true);
  await act(async () => resolve({ text: "旧问题" }));
  expect(fetch).not.toHaveBeenCalled();
});

it.each(["blur", "hidden", "idle", "task"])("releases the microphone on %s", async action => {
  vi.useFakeTimers();
  const { mic, start, props, rerender } = setup();
  await start();
  if (action === "blur") fireEvent.blur(window);
  if (action === "hidden") {
    vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    fireEvent(document, new Event("visibilitychange"));
  }
  if (action === "idle") act(() => vi.advanceTimersByTime(60001));
  if (action === "task") rerender(<DesktopCapsule {...props} task={makeTask({ id: "new" })} />);
  expect(mic.mock.calls[0][0].aborted).toBe(true);
});

it("only uses a local synthesizer and discards feedback during speech", async () => {
  vi.useFakeTimers();
  const speak = vi.fn(), cancel = vi.fn();
  const lang = systemFixture.voice!.language;
  vi.stubGlobal("SpeechSynthesisUtterance", class {});
  vi.stubGlobal("speechSynthesis", {
    getVoices: () => [{ lang, localService: false }, { lang, localService: true }],
    addEventListener: vi.fn(), removeEventListener: vi.fn(), speak, cancel,
  });
  const { start, say, transcribe, mic } = setup();
  fireEvent.click(screen.getByLabelText("本机播报"));
  await start();
  await say("进度如何");
  expect(speak.mock.calls[0][0].voice.localService).toBe(true);
  act(() => phrase(mic.mock.calls[0][2]!));
  expect(transcribe).toHaveBeenCalledOnce();
  fireEvent.click(button("打断回答"));
  expect(cancel).toHaveBeenCalledOnce();
  act(() => phrase(mic.mock.calls[0][2]!));
  expect(transcribe).toHaveBeenCalledOnce();
  act(() => vi.advanceTimersByTime(240));
  expect(screen.getByText("正在听")).toBeInTheDocument();
});

it("does not synthesize speech if the selected local voice disappears mid-session", async () => {
  let local = true;
  const speak = vi.fn();
  vi.stubGlobal("SpeechSynthesisUtterance", class {});
  vi.stubGlobal("speechSynthesis", {
    getVoices: () => [{ lang: systemFixture.voice!.language, localService: local }],
    addEventListener: vi.fn(), removeEventListener: vi.fn(), speak,
  });
  const { start, say } = setup();
  fireEvent.click(screen.getByLabelText("本机播报"));
  await start();
  local = false;
  await say("进度如何");
  expect(speak).not.toHaveBeenCalled();
  expect(screen.getByText("正在听")).toBeInTheDocument();
});

it("clears a stale reply and never reopens the microphone when the provider is removed", async () => {
  const { mic, start, say, props, rerender } = setup();
  await start(true);
  await say("帮我想个标题");
  expect(button("追加回答到草稿")).toBeEnabled();
  rerender(<DesktopCapsule {...props} providers={[providersFixture[0]]} />);
  expect(mic.mock.calls[0][0].aborted).toBe(true);
  expect(screen.queryByText("追加回答到草稿")).toBeNull();
  expect(screen.queryByText("总结")).toBeNull();
  expect(button("开启麦克风")).toBeEnabled();
  expect(mic).toHaveBeenCalledOnce();
});

it("releases a suspended microphone even if audio frames vanish in mid-phrase", async () => {
  vi.useFakeTimers();
  const { mic, start, transcribe } = setup();
  await start();
  act(() => {
    for (let i = 0; i < 25; i++) mic.mock.calls[0][2]!(loud);
    vi.advanceTimersByTime(35001);
  });
  expect(mic.mock.calls[0][0].aborted).toBe(true);
  expect(transcribe).not.toHaveBeenCalled();
});

it("drops a late transcript when switching to the dashboard", async () => {
  const { mic, fetch, start, transcribe, shell } = setup();
  let resolve!: (value: { text: string }) => void;
  transcribe.mockReturnValue(new Promise(done => { resolve = done; }));
  await start(true);
  act(() => phrase(mic.mock.calls[0][2]!));
  fireEvent.click(button("打开完整控制台"));
  expect(shell.console).toHaveBeenCalledOnce();
  expect(mic.mock.calls[0][0].aborted).toBe(true);
  await act(async () => resolve({ text: "旧问题" }));
  expect(fetch).not.toHaveBeenCalled();
});

it("cancels the approval countdown on opening dialogue and never accepts spoken approval", async () => {
  vi.useFakeTimers();
  const task = makeTask({ status: "waiting_approval", pending_approval: {
    step_seq: 0, title: "输入", action: { type: "type_text", text: "内容" }, action_summary: "输入文字",
    action_hash: "a".repeat(64), risk: "external_side_effect", rule_id: "approval.capsule_input", reasons: [],
    requested_at: new Date().toISOString(), expires_at: new Date(Date.now() + 60000).toISOString(),
  } });
  const { props, say, start, fetch } = setup(task);
  fireEvent.click(button("返回"));
  fireEvent.click(button("3 秒后批准这一次"));
  expect(button("取消倒计时")).toBeEnabled();
  fireEvent.click(button("语音对话"));
  await start(true);
  await say("确认");
  expect(button("3 秒后批准这一次")).toBeDisabled();
  fireEvent.keyDown(window, { key: "Escape" });
  act(() => vi.advanceTimersByTime(3500));
  expect(props.onResolve).not.toHaveBeenCalled();
  expect(props.onControl).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
});
