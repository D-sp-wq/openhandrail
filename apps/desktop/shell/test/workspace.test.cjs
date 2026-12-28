"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { EventEmitter } = require("node:events");
const { mountWorkspace, webURL, actionDescription, saveOffice } = require("../browser-workspace.cjs");

const page = {
  url: "https://example.test/articles",
  revision: "first",
  elements: [{ id: "b1", role: "link", name: "文章" }, { id: "b2", role: "textbox", name: "搜索" }],
};

test("workspace only accepts explicit credential-free HTTP(S) pages", () => {
  for (const input of ["file:///tmp", "data:,x", "javascript:void(0)", "https://u:p@example.test",
    "http://example.test\\foo", "https://example.test\n", "//example.test", "invalid", null]) {
    assert.equal(webURL(input), null);
  }
  assert.equal(webURL(page.url).origin, "https://example.test");
  assert.equal(webURL("http://127.0.0.1:8000").port, "8000");
});

test("native approval describes only fresh and well-formed actions", () => {
  const click = { type: "click", revision: "first", id: "b1" };
  const fill = { type: "fill", revision: "first", id: "b2", text: "报告" };
  assert.match(actionDescription(click, page), /文章/);
  assert.match(actionDescription(fill, page), /搜索.+\n内容：报告/);
  for (const bad of [{ ...click, revision: "stale" }, { ...click, id: "b2" },
    { ...click, url: page.url }, { ...fill, id: "b1" }, { ...fill, text: "a\nb" },
    { ...fill, text: " " }, { ...fill, text: "a".repeat(501) }, { ...fill, text: "\u202e" },
    { type: "scroll", revision: "first", direction: "left" }]) {
    assert.throws(() => actionDescription(bad, page));
  }
});

test("office rejects mismatched or malformed archives before opening the picker", async () => {
  const dialog = { showSaveDialog: () => assert.fail("unexpected picker") };
  for (const data of ["", "aGVsbG8=", Buffer.from("PK\x03\x04[Content_Types].xmlword/document.xml").toString("base64")]) {
    await assert.rejects(saveOffice({}, dialog, "docx", data), /类型不匹配|8 MiB/);
  }
});

test("only the dashboard main frame may call workspace IPC, navigation voids an in-flight approval", async () => {
  const commands = new Map();
  const ipcMain = { handle: (key, fn) => commands.set(key, fn) };
  const session = { fromPartition: () => ({
    setPermissionCheckHandler() {}, setPermissionRequestHandler() {}, on() {},
    webRequest: { onBeforeRequest() {}, onHeadersReceived() {} },
  }) };
  let remote;
  class BrowserWindow extends EventEmitter {
    constructor() {
      super();
      remote = this;
      this.webContents = Object.assign(new EventEmitter(), {
        getURL: () => page.url, setWindowOpenHandler() {}, isDestroyed: () => false,
        executeJavaScriptInIsolatedWorld: async (_, [{ code }]) => {
          assert.match(code, /"revision":"[^"]+"}\)$/);
          return { ...page, revision: code.match(/"revision":"([^"]+)"}\)$/)[1] };
        },
      });
    }
    isDestroyed() { return false; }
    isMinimized() { return false; }
    loadURL() {}
    show() {}
  }
  const service = "http://127.0.0.1:9000";
  const owner = Object.assign(new EventEmitter(), {
    webContents: { mainFrame: { url: service + "/" } }, isDestroyed: () => false,
  });
  const event = { sender: owner.webContents, senderFrame: owner.webContents.mainFrame };
  const dialog = { showMessageBox: async (_, options) => {
    assert.equal(options.defaultId, 0);
    assert.equal(options.cancelId, 0);
    remote.webContents.emit("did-start-navigation", { isMainFrame: true });
    return { response: 1 };
  } };
  mountWorkspace({ ipcMain, dialog, BrowserWindow, session }, service, () => owner);
  const open = commands.get("workspace:open");
  for (const bad of [{ ...event, sender: {} }, { ...event, senderFrame: null },
    { ...event, senderFrame: { url: service + "/" } }]) {
    assert.match((await open(bad, page.url)).error, /桌面控制台/);
  }
  assert.match((await open(event, service)).error, /网页地址/);
  const { result } = await open(event, page.url);
  const action = { type: "click", revision: result.revision, id: "b1" };
  assert.match((await commands.get("workspace:act")(event, action)).error, /变化/);
  assert.match((await commands.get("workspace:act")(event, action)).error, /失效/);
});
