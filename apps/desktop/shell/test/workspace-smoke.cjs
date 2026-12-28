"use strict";

// Interactive Electron test. No external requests, profile data or real dialogs.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { _electron: electron } = require("playwright-core");

async function smoke() {
  const requests = [];
  const web = http.createServer((request, response) => {
    requests.push(request.url);
    response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    response.end('<title>资料</title><h1>公开正文</h1>' +
      '<input placeholder="搜索"><input aria-label="预填" value="MASKED"><textarea>HIDDEN</textarea>' +
      '<button onclick="document.querySelector(\'h1\').textContent=\'结果\'">查看详情</button>' +
      '<table><tr><th>城市</th><th>金额</th></tr><tr><td>北京</td><td>200</td></tr></table>' +
      '<a href="/more?secret=1">更多</a><a href="/articles">文章</a><button>删除订单</button>' +
      '<a href="/%E5%88%A0%E9%99%A4">打开</a><p>https://guest:EXAMPLE@localhost/private?SECRET=42</p>' +
      '<form><button>搜索</button></form><div hidden>INVISIBLE</div>' +
      '<a id="external" href="http://localhost:' + web.address().port + '/external">跨站</a>' +
      '<a href="javascript:alert(1)">风险</a><input type="hidden" value="API_KEY">' +
      '<div style="height:2000px"></div>');
  });
  await new Promise(resolve => web.listen(0, "127.0.0.1", resolve));
  const url = "http://127.0.0.1:" + web.address().port + "/";
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "handrail-workspace-"));
  let desktop;
  try {
    const args = ["--user-data-dir=" + profile];
    if (!process.env.HANDRAIL_TEST_BINARY) args.push(".");
    desktop = await electron.launch({
      executablePath: process.env.HANDRAIL_TEST_BINARY || require("electron"), args,
      env: { ...process.env, OPENHANDRAIL_DESKTOP_VOICE_MODEL: "", OPENHANDRAIL_DESKTOP_DISABLE_VOICE: "1" }, timeout: 20000,
    });
    const capsule = await desktop.firstWindow({ timeout: 15000 });
    await capsule.getByLabel("任务目标").waitFor({ timeout: 10000 });
    assert.ok(await capsule.evaluate(() => !window.handrailBrowser && !window.handrailOffice));
    const ready = desktop.waitForEvent("window", { timeout: 8000 });
    await capsule.evaluate(() => window.handrailWindow.console());
    const dashboard = await ready;
    await dashboard.waitForFunction(() => !!window.handrailBrowser, null, { timeout: 8000 });
    assert.ok(await dashboard.evaluate(() => !window.handrailWindow && !!window.handrailOffice));
    const open = address => dashboard.evaluate(address => window.handrailBrowser.open(address), address);
    const inspect = () => dashboard.evaluate(() => window.handrailBrowser.inspect());
    const act = action => dashboard.evaluate(action => window.handrailBrowser.act(action), action);
    await assert.rejects(open(dashboard.url()));
    await assert.rejects(open("file:///not-allowed"));
    const remoteReady = desktop.waitForEvent("window", { timeout: 8000 });
    let page = await open(url + "?PRIVATE=123#secret");
    const remote = await remoteReady;
    assert.ok(await remote.evaluate(() => !window.handrailWindow && !window.handrailBrowser &&
      !window.handrailOffice && !window.require && !window.process));
    assert.equal(page.url, url);
    assert.equal(page.truncated, false);
    assert.deepEqual(page.rows, [["城市", "金额"], ["北京", "200"]]);
    assert.deepEqual(page.elements.map(x => x.name), ["搜索", "查看详情", "文章"]);
    assert.doesNotMatch(JSON.stringify(page), /PRIVATE|MASKED|HIDDEN|INVISIBLE|API_KEY|EXAMPLE|SECRET/);
    // Generate files through the current service, then exercise the desktop
    // save bridge with temporary paths and a stubbed native picker.
    for (const kind of ["docx", "xlsx"]) {
      const data = await dashboard.evaluate(async body => {
        const response = await fetch("/api/v1/office/write", {
          method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
        });
        if (!response.ok) throw new Error("Office write failed " + response.status);
        return (await response.json()).data;
      }, { kind, title: page.title, text: page.text, rows: page.rows });
      const save = type => dashboard.evaluate(({ type, data }) => window.handrailOffice.save(type, data), { type, data });
      await desktop.evaluate(({ dialog }) => { dialog.showSaveDialog = async () => ({ canceled: true }); });
      assert.equal(await save(kind), false);
      const file = path.join(profile, "output." + kind);
      await desktop.evaluate(({ dialog }, filePath) => {
        dialog.showSaveDialog = async () => ({ canceled: false, filePath });
      }, file);
      await assert.rejects(save(kind === "docx" ? "xlsx" : "docx"), /不匹配/);
      assert.equal(await save(kind), true);
      await assert.rejects(save(kind), /已存在/);
      assert.equal(fs.readFileSync(file).toString("base64"), data);
    }
    const click = () => ({ type: "click", revision: page.revision, id: page.elements.find(x => x.role === "button").id });
    await desktop.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 0 }); });
    await assert.rejects(act(click()), /取消/);
    await assert.rejects(act(click()), /失效/);
    await desktop.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1 }); });
    page = await inspect();
    await remote.evaluate(() => {
      const button = document.querySelector("button");
      button.replaceWith(button.cloneNode(true));
    });
    await assert.rejects(act(click()), /变化/);
    page = await inspect();
    assert.match(page.text, /公开正文/);
    page = await act({ type: "fill", revision: page.revision, id: page.elements[0].id, text: "示例" });
    assert.equal(await remote.locator("input").first().inputValue(), "示例");
    assert.doesNotMatch(JSON.stringify(page), /示例/);
    page = await act(click());
    assert.match(page.text, /结果/);
    assert.equal(await remote.evaluate(() => window.open("/popup") === null), true);
    assert.equal(await remote.evaluate(() => fetch("/post", { method: "POST" }).then(() => true, () => false)), false);
    await remote.evaluate(() => document.forms[0].submit());
    await remote.evaluate(() => document.getElementById("external").click());
    await new Promise(resolve => setTimeout(resolve, 150));
    assert.ok(remote.url().startsWith(url));
    for (const blocked of ["/external", "/post", "/popup"]) assert.ok(!requests.includes(blocked));
    page = await inspect();
    page = await act({ type: "click", revision: page.revision, id: page.elements.find(x => x.role === "link").id });
    assert.equal(page.url, url + "articles");
    await act({ type: "scroll", revision: page.revision, direction: "down" });
    assert.ok(await remote.evaluate(() => scrollY > 0));
    await remote.evaluate(() => {
      document.title = "名".repeat(160);
      const table = document.querySelector("table");
      for (let i = 0; i < 20; i++) table.insertRow().insertCell().textContent = "值".repeat(2001);
    });
    page = await inspect();
    assert.equal(page.truncated, true);
    assert.equal(page.title.length, 120);
    assert.ok(page.rows.flat().every(cell => cell.length <= 2000));
    assert.equal(page.rows.flat().join("").length, 32000);
    // Verify the packaged console can carry a real page table through the editor
    // into a new Office file, then read that exact file through the file input.
    await dashboard.getByRole("button", { name: "网页与文档" }).click({ timeout: 5000 });
    await dashboard.getByRole("button", { name: "重新读取", exact: true }).click();
    const cell = dashboard.getByLabel("第 2 行第 2 列", { exact: true });
    await cell.waitFor({ timeout: 5000 });
    assert.equal(await cell.inputValue(), "200");
    await dashboard.getByRole("button", { name: "移除第 3 行", exact: true }).click();
    await cell.fill("300");
    const edited = path.join(profile, "edited.xlsx");
    await desktop.evaluate(({ dialog }, filePath) => {
      dialog.showSaveDialog = async () => ({ canceled: false, filePath });
    }, edited);
    await dashboard.getByRole("button", { name: "导出 Excel" }).click();
    await dashboard.getByText("已另存新文件。").waitFor({ timeout: 5000 });
    await cell.fill("400");
    await dashboard.getByLabel("选择 Office 文件").setInputFiles(edited);
    await dashboard.getByText(/已读取静态正文/).waitFor({ timeout: 5000 });
    assert.equal(await cell.inputValue(), "300");
    if (process.env.HANDRAIL_SCREENSHOTS) {
      await dashboard.screenshot({ path: path.join(process.env.HANDRAIL_SCREENSHOTS, "workspace.png") });
    }
    await remote.evaluate(() => { document.querySelector("input").type = "password"; });
    await assert.rejects(inspect(), /敏感/);
    await assert.rejects(act(click()), /失效/);
    await remote.close();
    await assert.rejects(inspect());
    console.log("Workspace smoke passed: isolation, approvals, actions, navigation, limits and Office save.");
  } finally {
    web.close();
    if (desktop) await desktop.close();
    if (path.dirname(profile) === path.resolve(os.tmpdir()) && path.basename(profile).startsWith("handrail-workspace-")) {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
    }
  }
}
smoke().catch(error => { console.error(error); process.exitCode = 1; });
