// Interactive smoke test with a temporary profile, the real service and only sandbox tasks.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { _electron: electron } = require("playwright-core");

async function smoke() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "handrail-smoke-"));
  const executablePath = process.env.HANDRAIL_TEST_BINARY || require("electron");
  const args = [`--user-data-dir=${profile}`];
  if (!process.env.HANDRAIL_TEST_BINARY) args.push(".");
  const env = { ...process.env };
  delete env.OPENHANDRAIL_DESKTOP_VOICE_MODEL;
  const desktop = await electron.launch({ executablePath, args, env, timeout: 20000 });
  let origin;
  try {
    const page = await desktop.firstWindow({ timeout: 15000 });
    page.setDefaultTimeout(8000);
    page.on("pageerror", error => console.error(error.message));
    const field = page.getByLabel("任务目标");
    await field.waitFor();
    origin = new URL(page.url()).origin;
    const info = await page.evaluate(async () => (await fetch("/api/v1/system")).json());
    assert.equal(info.driver.id, "sandbox");
    assert.equal(info.voice.enabled, false);
    assert.equal(info.driver.real_input, false);
    const invalid = await fetch(origin + "/api/v1/tasks", {
      method: "POST", headers: { Origin: "https://example.invalid", "Content-Type": "application/json" },
      body: JSON.stringify({ goal: "test" }),
    });
    assert.equal(invalid.status, 403);
    assert.match(invalid.headers.get("content-security-policy"), /connect-src 'self'/);
    assert.match(invalid.headers.get("permissions-policy"), /microphone=\(\)/);
    const native = await desktop.browserWindow(page);
    assert.ok(await native.evaluate(win => win.isAlwaysOnTop()));
    assert.equal(await page.evaluate(() => typeof window.require), "undefined");
    assert.equal(await page.evaluate(() => window.open("https://example.invalid") === null), true);
    assert.equal(await page.evaluate(async () => (await (await fetch("/api/v1/tasks")).json()).tasks.length), 0);
    const capture = async name => {
      if (process.env.HANDRAIL_SCREENSHOTS) {
        await page.screenshot({ path: path.join(process.env.HANDRAIL_SCREENSHOTS, name + ".png") });
      }
    };
    await field.fill("给团队发送消息：周报已更新");
    await capture("capsule");
    await field.press("Enter");
    await page.getByTestId("approval-card").waitFor();
    await capture("approval");
    await page.keyboard.press("Escape");
    await page.getByText("已停止", { exact: true }).first().waitFor();
    assert.equal(await field.inputValue(), "");
    await field.fill("给团队发送消息：周报已更新");
    await field.press("Enter");
    await page.getByRole("button", { name: "批准这一次" }).click();
    await page.getByTestId("approval-card").waitFor({ state: "detached" });
    await page.getByRole("button", { name: "开始任务" }).waitFor();
    const states = await page.evaluate(async () => (await (await fetch("/api/v1/tasks")).json()).tasks.map(t => t.status));
    assert.deepEqual(states, ["completed", "stopped"]);
    await field.fill("尚未提交的草稿");
    await page.keyboard.press("Escape");
    await new Promise(resolve => setTimeout(resolve, 200));
    assert.equal(await native.evaluate(win => win.isVisible()), false);
    await desktop.evaluate(({ app }) => app.emit("second-instance"));
    assert.equal(await field.inputValue(), "尚未提交的草稿");
    assert.ok(await native.evaluate(win => win.isVisible()));
    const consoleReady = desktop.waitForEvent("window", { timeout: 8000 });
    await page.getByLabel("打开完整控制台").click();
    const dashboard = await consoleReady;
    await dashboard.getByLabel("任务目标").waitFor({ timeout: 8000 });
    assert.equal(new URL(dashboard.url()).origin, origin);
    assert.equal(await dashboard.evaluate(() => typeof window.handrailWindow), "undefined");
    console.log("Desktop smoke passed: isolation, stop, approval, tray hide, summon, console.");
  } finally {
    await desktop.close();
    if (path.dirname(path.resolve(profile)) === path.resolve(os.tmpdir()) &&
        path.basename(profile).startsWith("handrail-smoke-")) {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
    }
  }
  await assert.rejects(fetch(origin + "/api/v1/health", { signal: AbortSignal.timeout(1500) }));
  console.log("Service stopped.");
}

smoke().catch(error => { console.error(error); process.exitCode = 1; });
