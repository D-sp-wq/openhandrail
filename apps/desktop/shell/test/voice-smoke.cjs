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
  assert(file && expected && process.env.OPENHANDRAIL_DESKTOP_VOICE_MODEL,
    "Set OPENHANDRAIL_DESKTOP_VOICE_MODEL and pass the WAV path and expected phrase.");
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
      const source = context.createBufferSource();
      source.buffer = await context.decodeAudioData(Uint8Array.from(atob(data), c => c.charCodeAt(0)).buffer);
      const sink = context.createMediaStreamDestination();
      source.connect(sink);
      window.sample = sink.stream;
      navigator.mediaDevices.getUserMedia = async () => {
        await context.resume();
        source.start(context.currentTime + 0.5);
        return sink.stream;
      };
    }, wav);
    await page.getByRole("button", { name: "语音对话" }).click();
    await page.getByRole("button", { name: "开启麦克风", exact: true }).click();
    await page.getByText(/已追加到草稿/).waitFor();
    assert((await goal.inputValue()).replace(/\s/g, "").includes(expected));
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !window.sample.active);
    assert.equal(await page.evaluate(async () => (await (await fetch("/api/v1/tasks")).json()).tasks.length), 0);
    console.log("Voice smoke passed: WAV, segmentation, offline recognition, draft only and Esc.");
  } finally {
    if (desktop) await desktop.close();
    if (path.dirname(profile) === path.resolve(os.tmpdir()) && path.basename(profile).startsWith("handrail-voice-")) {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
    }
  }
}
smoke().catch(error => { console.error(error); process.exitCode = 1; });
