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
  env.OPENHANDRAIL_DESKTOP_DISABLE_VOICE = "1";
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
    // The first ready-to-show handler clears any previous border. Wait for it
    // before drawing the test highlight, even when the DOM is already ready.
    await native.evaluate(win => win.isVisible() || new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Capsule did not appear")), 8000);
      win.once("show", () => { clearTimeout(timer); resolve(true); });
    }));
    assert.ok(await native.evaluate(win => win.isAlwaysOnTop()));
    if (process.platform === "win32") {
      const result = await desktop.evaluate(async ({ app, BrowserWindow, screen }) => {
        const fromApp = process.getBuiltinModule("node:module").createRequire(app.getAppPath() + "/main.cjs");
        const marker = fromApp("./highlight.cjs");
        const original = BrowserWindow.getAllWindows()[0];
        const focus = BrowserWindow.getFocusedWindow();
        marker.highlight(screen.dipToScreenRect(null, { x: 50, y: 60, width: 180, height: 60 }));
        await new Promise(resolve => setTimeout(resolve, 300));
        const borders = BrowserWindow.getAllWindows().filter(win => win !== original);
        if (!borders.length) throw new Error("Highlight did not appear");
        const rects = borders.map(win => ({ ...win.getBounds(), visible: win.isVisible(), focusable: win.isFocusable(),
          hwnd: win.getNativeWindowHandle().readUInt32LE() }));
        const region = fromApp("node:child_process").execFileSync("python", ["-c", `
import ctypes as c, sys
user, gdi = c.windll.user32, c.windll.gdi32
h = c.c_void_p(int(sys.argv[1]))
gdi.CreateRectRgn.restype = c.c_void_p
r = c.c_void_p(gdi.CreateRectRgn(0, 0, 0, 0))
assert user.GetWindowRgn(h, r) == 3  # COMPLEXREGION
assert gdi.PtInRegion(r, 1, 1) and not gdi.PtInRegion(r, 40, 20)
assert user.GetWindowLongW(h, -20) & 0x20  # WS_EX_TRANSPARENT
print("ok")
`, String(rects[0].hwnd)], { windowsHide: true, encoding: "utf8" });
        const preserved = focus === BrowserWindow.getFocusedWindow();
        await new Promise(resolve => setTimeout(resolve, 5000));
        return { preserved, rects, region, remaining: BrowserWindow.getAllWindows().length };
      });
      assert.equal(result.preserved, true);
      assert.equal(result.rects.length, 1);
      assert.ok(result.rects[0].visible && !result.rects[0].focusable);
      assert.equal(result.region.trim(), "ok");
      assert.equal(result.remaining, 1);
      await page.evaluate(() => window.handrailWindow.yieldFocus());
      await new Promise(resolve => setTimeout(resolve, 200));
      const avoided = await desktop.evaluate(async ({ app, BrowserWindow, screen }) => {
        const fromApp = process.getBuiltinModule("node:module").createRequire(app.getAppPath() + "/main.cjs");
        const marker = fromApp("./highlight.cjs");
        const win = BrowserWindow.getAllWindows()[0];
        if (win.isVisible()) return false;
        const { x, y } = win.getBounds();
        marker.highlight(screen.dipToScreenRect(null, { x, y, width: 100, height: 40 }));
        await new Promise(resolve => setTimeout(resolve, 2000));
        const moved = win.getBounds();
        marker.clearBorder();
        return win.isVisible() && !win.isFocused() && (moved.y >= y + 40 || moved.x >= x + 100 ||
          moved.y + moved.height <= y || moved.x + moved.width <= x);
      });
      assert.ok(avoided, "Capsule must return beside the target without taking focus");
      await desktop.evaluate(({ app }) => app.emit("second-instance"));
    }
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
    await page.getByRole("button", { name: "改口继续" }).click();
    await field.fill("给团队发送消息：改到周五");
    await capture("revision");
    await field.press("Enter");
    await page.getByRole("button", { name: "批准这一次" }).click();
    await page.getByTestId("approval-card").waitFor({ state: "detached" });
    await page.getByRole("button", { name: "开始任务" }).waitFor();
    const states = await page.evaluate(async () => (await (await fetch("/api/v1/tasks")).json()).tasks.map(t => t.status));
    assert.deepEqual(states, ["completed", "stopped"]);
    const revised = await page.evaluate(async () => {
      const { tasks } = await (await fetch("/api/v1/tasks")).json();
      return (await (await fetch("/api/v1/tasks/" + tasks[0].id)).json()).task;
    });
    assert.equal(revised.revision.verified_steps.length, 2);
    assert.equal(revised.plan[0].action.text, "改到周五");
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
