"use strict";

const { randomUUID } = require("node:crypto");
const { writeFile } = require("node:fs/promises");
const { basename, extname, isAbsolute } = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");
const visit = require("./browser-page.cjs");
const { createOfficeSession, OfficeError } = require("./live-office.cjs");

class WorkspaceError extends Error {}
function reject(message) { throw new WorkspaceError(message); }

function webURL(raw) {
  if (typeof raw !== "string" || raw.length > 4096 || !/^https?:\/\//i.test(raw) ||
      /[\x00-\x1f\\\x7f]/.test(raw)) return null;
  try {
    const url = new URL(raw);
    if (url.username || url.password || !url.hostname) return null;
    return url;
  } catch { return null; }
}

function actionDescription(action, page) {
  if (!page || !action || action.revision !== page.revision) reject("网页快照已失效，请重新读取。");
  const only = (...keys) => Object.keys(action).every(key => ["type", "revision", ...keys].includes(key));
  if (action.type === "scroll" && only("direction") && ["up", "down"].includes(action.direction)) {
    return action.direction === "up" ? "向上滚动" : "向下滚动";
  }
  const item = page.elements.find(el => el.id === action.id);
  if (action.type === "click" && only("id") && ["button", "link"].includes(item?.role)) {
    return (item.role === "link" ? "打开站内链接" : "点击按钮") + "「" + item.name + "」";
  }
  if (action.type === "fill" && only("id", "text") && item?.role === "textbox" &&
      typeof action.text === "string" && action.text.trim() && action.text.length <= 500 &&
      !/[\x00-\x1f\x7f\u2028-\u202e\u2066-\u2069]/.test(action.text)) {
    return "填写空白文本框「" + item.name + "」\n内容：" + action.text;
  }
  reject("动作或目标不可用。填写仅支持空白文本框和不超过 500 字的单行内容。");
}

function officeBytes(kind, data) {
  const limit = 8 * 1024 * 1024;
  if (!["docx", "xlsx"].includes(kind) || typeof data !== "string" ||
      data.length > Math.ceil(limit / 3) * 4 || data.length % 4 || !/^[a-zA-Z0-9+/]+={0,2}$/.test(data)) {
    reject("请选择 8 MiB 以内的 DOCX 或 XLSX 文件。");
  }
  const bytes = Buffer.from(data, "base64");
  // Only the bounded, comment-free ZIP layout produced by office.write_office.
  // Check the directory, never inflate files in the Electron main process.
  const end = bytes.length - 22;
  const invalid = () => reject("文件内容与 Office 类型不匹配。");
  if (bytes.length > limit || end < 30 || bytes.readUInt32LE(0) !== 0x04034b50 ||
      bytes.readUInt32LE(end) !== 0x06054b50 || bytes.readUInt16LE(end + 20)) invalid();
  const count = bytes.readUInt16LE(end + 10);
  let offset = bytes.readUInt32LE(end + 16);
  if (count > 16 || offset + bytes.readUInt32LE(end + 12) !== end) invalid();
  const files = new Set();
  const allowed = kind === "docx"
    ? /^word\/(?:document\.xml|styles\.xml|_rels\/document\.xml\.rels)$/
    : /^xl\/(?:workbook\.xml|styles\.xml|_rels\/workbook\.xml\.rels|worksheets\/sheet[12]\.xml)$/;
  for (let i = 0; i < count; i++) {
    if (offset + 46 > end || bytes.readUInt32LE(offset) !== 0x02014b50) invalid();
    const length = bytes.readUInt16LE(offset + 28);
    const name = bytes.toString("utf8", offset + 46, offset + 46 + length);
    if (files.has(name) || !allowed.test(name) && !["[Content_Types].xml", "_rels/.rels"].includes(name)) invalid();
    const local = bytes.readUInt32LE(offset + 42);
    if (local + 30 + length > offset || bytes.readUInt32LE(local) !== 0x04034b50 ||
        bytes.readUInt16LE(local + 26) !== length || bytes.toString("utf8", local + 30, local + 30 + length) !== name) invalid();
    files.add(name);
    offset += 46 + length + bytes.readUInt16LE(offset + 30) + bytes.readUInt16LE(offset + 32);
  }
  if (offset !== end || !files.has("[Content_Types].xml") || !files.has("_rels/.rels") ||
      !files.has(kind === "docx" ? "word/document.xml" : "xl/workbook.xml")) invalid();
  return bytes;
}

async function saveOffice(owner, dialog, kind, data) {
  const bytes = officeBytes(kind, data);
  const { canceled, filePath } = await dialog.showSaveDialog(owner, {
    title: "将 Office 文件另存为新文件", defaultPath: "OpenHandrail." + kind,
    filters: [{ name: kind.toUpperCase(), extensions: [kind] }],
  });
  if (canceled) return false;
  if (!filePath || !isAbsolute(filePath) || owner.isDestroyed() || extname(filePath).toLowerCase() !== "." + kind ||
      basename(filePath).includes(":")) reject("保存失败，请选择匹配的文件扩展名。");
  try {
    await writeFile(filePath, bytes, { flag: "wx", mode: 0o600 });
    return true;
  } catch (error) {
    reject(error.code === "EEXIST" ? "文件已存在，请换一个文件名。" : "无法写入所选位置。");
  }
}

function createWindow({ BrowserWindow, session }, origin) {
  // No persist: prefix, no dashboard preload and no shared authentication.
  const local = session.fromPartition("browse-" + randomUUID(), { cache: false });
  const allowed = raw => webURL(raw)?.origin === origin;
  local.setPermissionCheckHandler(() => false);
  local.setPermissionRequestHandler((_, __, done) => done(false));
  local.on("will-download", event => event.preventDefault());
  local.webRequest.onBeforeRequest((details, done) => {
    done({ cancel: !allowed(details.url) || !["GET", "HEAD"].includes(details.method) ||
      details.resourceType === "subFrame" });
  });
  local.webRequest.onHeadersReceived(({ responseHeaders }, done) => {
    const headers = responseHeaders || {};
    const key = Object.keys(headers).find(name => name.toLowerCase() === "content-security-policy")
      || "Content-Security-Policy";
    done({ responseHeaders: { ...headers, [key]: [...(headers[key] || []),
      "form-action 'none'; frame-src 'none'; object-src 'none'; worker-src 'none'; base-uri 'self'"] } });
  });
  const win = new BrowserWindow({
    title: "OpenHandrail · " + origin, width: 1040, height: 780, autoHideMenuBar: true, fullscreenable: false,
    webPreferences: { session: local, nodeIntegration: false, contextIsolation: true, sandbox: true,
      webSecurity: true, webviewTag: false, disableDialogs: true, devTools: false, navigateOnDragDrop: false },
  });
  const contents = win.webContents;
  win.on("page-title-updated", event => event.preventDefault());
  contents.setWindowOpenHandler(() => ({ action: "deny" }));
  for (const name of ["will-frame-navigate", "will-redirect"]) {
    contents.on(name, event => { if (!event.isMainFrame || !allowed(event.url)) event.preventDefault(); });
  }
  contents.on("login", (event, _, __, done) => { event.preventDefault(); done(); });
  contents.on("select-client-certificate", (event, _, __, done) => { event.preventDefault(); done(); });
  win.once("closed", () => {
    local.closeAllConnections().catch(() => {});
    local.clearStorageData().catch(() => {});
  });
  return win;
}

const issues = {
  stale: "网页或控件已经变化，请重新读取。",
  private: "该页含敏感字段或表单过于复杂，已停止读取。",
  hidden: "目标不在可见区域或被遮挡，请滚动后重新读取。",
  edge: "已到页面边缘，未继续滚动。",
  uncertain: "无法确认文字是否填入，请检查网页，勿重复填写。",
};

function mountWorkspace(electron, serviceOrigin, dashboard) {
  const { ipcMain, dialog } = electron;
  let window, origin, snapshot, busy = false, navigation = 0;
  const clear = () => {
    snapshot = null;
    if (window && !window.isDestroyed()) window.destroy();
    window = null;
  };
  async function read(action) {
    if (!action) snapshot = null;
    const contents = window?.webContents;
    if (!contents || window.isDestroyed() || webURL(contents.getURL())?.origin !== origin) {
      reject("请先打开工作区网页。");
    }
    const version = navigation;
    const revision = action ? action.revision : randomUUID();
    const code = "(" + visit.toString() + ")(" + JSON.stringify({ origin, revision, action }) + ")";
    const result = await contents.executeJavaScriptInIsolatedWorld(1001, [{ code }]);
    if (result?.error) reject(issues[result.error] || issues.stale);
    if (!result || contents.isDestroyed() || webURL(contents.getURL())?.origin !== origin) reject(issues.stale);
    if (action) {
      if (!result.ok) reject(issues.uncertain);
    } else {
      if (result.revision !== revision || navigation !== version) reject(issues.stale);
      snapshot = result;
      return snapshot;
    }
  }
  function handle(name, fn) {
    ipcMain.handle(name, async (event, ...args) => {
      const owner = dashboard();
      if (!owner || owner.isDestroyed() || !event.senderFrame || event.sender !== owner.webContents ||
          event.senderFrame !== owner.webContents.mainFrame || event.senderFrame.url !== serviceOrigin + "/") {
        return { error: "该操作仅供桌面控制台使用。" };
      }
      if (busy) return { error: "请先完成当前工作区操作。" };
      busy = true;
      try {
        return { result: await fn(owner, ...args) };
      } catch (error) {
        return { error: error instanceof WorkspaceError || error instanceof OfficeError ? error.message :
          "无法获取网页结果，请检查当前工作区窗口及网络。已发出的动作不会重试。" };
      } finally {
        busy = false;
      }
    });
  }
  handle("workspace:open", async (owner, raw) => {
    const url = webURL(raw);
    if (!url || url.port === new URL(serviceOrigin).port) reject("请使用不含登录凭据的 HTTP 或 HTTPS 网页地址。");
    clear();
    origin = url.origin;
    window = createWindow(electron, origin);
    owner.removeListener("closed", clear);
    owner.once("closed", clear);
    const opened = window;
    window.once("closed", () => {
      if (window === opened) clear();
    });
    window.webContents.on("did-start-navigation", event => {
      if (event.isMainFrame && window === opened) { snapshot = null; navigation++; }
    });
    await window.loadURL(url.href);
    return read();
  });
  handle("workspace:inspect", () => read());
  handle("workspace:act", async (_, action) => {
    const description = actionDescription(action, snapshot);
    const page = snapshot;
    const version = navigation;
    snapshot = null; // one attempt per snapshot, including rejection or navigation
    if (!window || window.isDestroyed()) reject(issues.stale);
    if (window.isMinimized()) window.restore();
    window.show();
    const answer = await dialog.showMessageBox(window, {
      type: "warning", title: "OpenHandrail", message: "允许这一次网页操作？",
      detail: page.url + "\n" + description + "\n\n网页可自行响应操作。请核对目标和内容，不要填写敏感信息。",
      buttons: ["取消", "仅批准这次"], defaultId: 0, cancelId: 0, noLink: true,
    });
    if (answer.response !== 1) reject("已取消网页操作，请重新读取网页。");
    if (navigation !== version) reject(issues.stale);
    await read(action);
    // Give same-origin navigation or a client-side view update a chance
    // to start. Never retry a dispatch if the observation fails.
    await delay(250);
    return read();
  });
  handle("workspace:save", (owner, kind, data) => saveOffice(owner, dialog, kind, data));
  if (process.platform === "win32") {
    const office = createOfficeSession(dialog);
    handle("office:inspect", office.inspect);
    handle("office:apply", office.apply);
  }
}

module.exports = { mountWorkspace, webURL, actionDescription, saveOffice };
