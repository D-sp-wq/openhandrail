"use strict";

const { randomUUID } = require("node:crypto");
const path = require("node:path");
const { spawn } = require("node:child_process");

const labels = { word: "Word", excel: "Excel" };
const stale = "选区已失效，请重新读取并核对。";
const uncertain = "无法核对写入结果，请检查 Office 文档，勿重复写入。";
const badText = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]/u;

class OfficeError extends Error {}

function invokeOffice(payload) {
  if (process.platform !== "win32") throw new OfficeError("直接读写仅支持 Windows 桌面版 Office。");
  const ps = path.join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const script = path.join(process.resourcesPath && __dirname.endsWith(".asar") ? process.resourcesPath : __dirname,
    "live-office.ps1");
  const failure = payload.action === "apply" ? uncertain : "无法读取选区，请确认已打开桌面版 Office 且允许本地脚本运行。";
  return new Promise((resolve, reject) => {
    // No user-controlled command line, profile, script, filename or expression.
    const child = spawn(ps, ["-NoProfile", "-NonInteractive", "-NoLogo", "-STA", "-ExecutionPolicy",
      "RemoteSigned", "-File", script], { windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
    const timer = setTimeout(() => child.kill(), 15000);
    const fail = () => {
      clearTimeout(timer);
      reject(new OfficeError(failure));
    };
    let output = "";
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", chunk => {
      output += chunk;
      if (output.length > 512000) child.kill();
    });
    child.on("error", fail);
    child.stdin.on("error", () => child.kill());
    child.once("close", code => {
      clearTimeout(timer);
      if (code !== 0 || output.length > 512000) return fail();
      try { resolve(JSON.parse(output.trim())); } catch { fail(); }
    });
    child.stdin.end(JSON.stringify(payload), "utf8");
  });
}

function checkedRows(rows) {
  return Array.isArray(rows) && rows.length > 0 && rows.length <= 20 &&
    rows.every(row => Array.isArray(row) && row.length && row.length <= 10 && row.length === rows[0].length &&
      row.every(cell => typeof cell === "string" && cell.length <= 2000 && !badText.test(cell)));
}

function content(app, input, selection) {
  if (app === "word") {
    const text = input?.text;
    if (typeof text !== "string" || !text.trim() || text.length > 12000 || badText.test(text)) {
      throw new OfficeError("请输入 1 至 12000 字的正文。");
    }
    return { text };
  }
  const rows = input?.rows;
  if (!checkedRows(rows) || !rows.flat().some(cell => cell.trim()) ||
      rows.length !== selection.rows.length || rows[0].length !== selection.rows[0].length ||
      rows.flat().some(cell => /^\s*[=+\-@]/u.test(cell))) {
    throw new OfficeError("请核对表格尺寸并移除公式或公式前缀。");
  }
  return { rows };
}

function createOfficeSession(dialog, invoke = invokeOffice, now = Date.now) {
  let snapshot;
  const ask = async (owner, message, detail) => {
    const frame = owner.webContents.mainFrame;
    const answer = await dialog.showMessageBox(owner, {
      type: "warning", title: "OpenHandrail", message, detail,
      buttons: ["取消", "仅批准这次"], defaultId: 0, cancelId: 0, noLink: true,
    });
    if (answer.response !== 1) throw new OfficeError("操作已取消，请重新读取。");
    if (owner.isDestroyed() || frame.detached || owner.webContents.mainFrame !== frame) throw new OfficeError(stale);
  };
  async function call(payload) {
    const result = await invoke(payload);
    if (result?.ok !== true) {
      throw new OfficeError(typeof result?.error === "string" ? result.error :
        payload.action === "apply" ? uncertain : "无法读取选区。");
    }
    return result;
  }
  return {
    async inspect(owner, app) {
      snapshot = null;
      if (app !== "word" && app !== "excel") throw new OfficeError("请选择 Word 或 Excel。");
      await ask(owner, "读取当前 " + labels[app] + " 选区？",
        "请确认前台文档和选区。仅在本机读取当前选择的内容和位置，不会自动发送给模型。");
      const result = await call({ action: "inspect", app });
      if (!result.token || typeof result.target !== "string" || typeof result.text !== "string" ||
          !Array.isArray(result.rows) || (app === "excel" && !checkedRows(result.rows))) {
        throw new OfficeError("无法核对选区，请选择更小的范围。");
      }
      const { target, text, rows, reason } = result;
      const revision = randomUUID();
      const canWrite = result.canWrite === true;
      if (canWrite) snapshot = { revision, target, token: result.token, rows, owner, app, expires: now() + 120000 };
      return { app, target, text, rows, revision, canWrite, reason };
    },
    async apply(owner, revision, input) {
      const current = snapshot;
      snapshot = null; // Consume on any attempt, even if the user declines.
      if (!current || owner !== current.owner || current.revision !== revision || now() >= current.expires) {
        throw new OfficeError(stale);
      }
      const { app, target, token } = current;
      const payload = content(app, input, current);
      const details = app === "word" ? "插入正文 " + payload.text.length + " 字" :
        "填写空白区域 " + payload.rows.length + " 行 × " + payload.rows[0].length + " 列";
      const preview = payload.text ?? payload.rows.map(row => row.join(" | ")).join("\n");
      const excerpt = preview.replace(/\s+/gu, " ").slice(0, 220);
      await ask(owner, "允许修改运行中的 " + labels[app] + "？",
        target + "\n" + details + "\n\n" + excerpt + (excerpt.length < preview.length ? "…" : "") +
        "\n\n将直接修改文档，不主动保存。请留意自动保存和共享同步。");
      if (now() >= current.expires) throw new OfficeError(stale);
      await call({ action: "apply", app, token, ...payload });
      return { target };
    },
  };
}

module.exports = { createOfficeSession, OfficeError, invokeOffice };
