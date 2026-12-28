"use strict";

// Feed a local WAV to the real recording pipeline without opening a microphone.
// The phrase should be a draft (e.g. 请帮我打开记事本), not a local stop/status command.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { _electron: electron } = require("playwright-core");

async function smoke() {
  const [file, expected] = process.argv.slice(2);
  assert(file && expected, "Pass the WAV path and expected phrase. Requires bundled or configured Vosk.");
  const wav = fs.readFileSync(file).toString("base64");
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "handrail-voice-"));
  let desktop;
  try {
    const args = ["--user-data-dir=" + profile];
    if (!process.env.HANDRAIL_TEST_BINARY) args.push(".");
    desktop = await electron.launch({ executablePath: process.env.HANDRAIL_TEST_BINARY || require("electron"),
      args, env: { ...process.env, OPENHANDRAIL_DESKTOP_PTT: "" }, timeout: 20000 });
    const page = await desktop.firstWindow({ timeout: 15000 });
    page.setDefaultTimeout(12000);
    const goal = page.getByLabel("任务目标");
    await goal.waitFor();
    await page.evaluate(async data => {
      const context = new AudioContext();
      const buffer = await context.decodeAudioData(Uint8Array.from(atob(data), c => c.charCodeAt(0)).buffer);
      const sink = context.createMediaStreamDestination();
      window.feed = () => {
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(sink);
        source.start(context.currentTime + 0.5);
      };
      // A silent, indefinitely speaking test voice. Only new microphone
      // frames can cause the first reply to be interrupted.
      window.interruptions = window.replies = 0;
      Object.defineProperty(window, "SpeechSynthesisUtterance", { value: class {} });
      Object.defineProperty(window, "speechSynthesis", { value: Object.assign(new EventTarget(), {
        getVoices: () => [{ localService: true, lang: "zh-CN" }],
        speak: () => window.replies++,
        cancel: () => window.interruptions++,
      }) });
      window.sample = sink.stream;
      navigator.mediaDevices.getUserMedia = async () => {
        await context.resume();
        window.feed();
        return sink.stream;
      };
    }, wav);
    await page.getByRole("button", { name: "语音对话" }).click();
    await page.getByLabel("本机播报", { exact: true }).check();
    await page.getByRole("button", { name: "开启麦克风", exact: true }).click();
    await page.getByText(/已追加到草稿/).waitFor();
    assert((await goal.inputValue()).replace(/\s/g, "").includes(expected));
    await page.waitForFunction(() => window.replies === 1);
    await page.evaluate(() => window.feed());
    await page.waitForFunction(() => window.interruptions === 1 && window.replies === 2);
    assert.equal((await goal.inputValue()).replace(/\s/g, "").split(expected).length, 3);
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !window.sample.active);
    assert.equal(await page.evaluate(async () => (await (await fetch("/api/v1/tasks")).json()).tasks.length), 0);
    console.log("Voice smoke passed: WAV, Vosk, interruption during simulated speech, draft only and Esc.");
  } finally {
    if (desktop) await desktop.close();
    if (path.dirname(profile) === path.resolve(os.tmpdir()) && path.basename(profile).startsWith("handrail-voice-")) {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
    }
  }
}
smoke().catch(error => { console.error(error); process.exitCode = 1; });
