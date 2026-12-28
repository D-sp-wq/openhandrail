"use strict";

function parseReady(line) {
  let event;
  try { event = JSON.parse(line); } catch { return null; }
  if (!Number.isInteger(event?.port) || event.port < 1 || event.port > 65535) return null;
  return { origin: `http://127.0.0.1:${event.port}`, voice: event.voice === true,
    ptt: event.voice === true && event.ptt === true };
}

function sameService(url, origin) {
  try {
    const target = new URL(url);
    return target.protocol === "http:" && !target.username && !target.password && target.origin === origin;
  } catch { return false; }
}

function capsuleBounds(area, height, previous) {
  const width = Math.min(area.width, 568);
  height = Math.min(Math.max(120, Math.ceil(height)), Math.floor(area.height * 0.86));
  const center = area.x + Math.round((area.width - width) / 2);
  const top = area.y + Math.round(area.height * 0.16);
  return {
    width, height,
    x: Math.max(area.x, Math.min(previous?.x ?? center, area.x + area.width - width)),
    y: Math.max(area.y, Math.min(previous?.y ?? top, area.y + area.height - height)),
  };
}

function desktopAccess(argv, platform, confirm) {
  const sandbox = { apps: [], windows: [], vision: false };
  const requested = argv.filter(arg => arg.startsWith("--desktop-"));
  if (!requested.length) return sandbox;
  if (platform !== "win32") throw new Error("Desktop control requires Windows");
  const builtins = ["notepad", "mspaint", "charmap"];
  const aliases = new Set(builtins);
  const handles = new Set();
  const windows = [];
  let apps = [];
  let vision = false;
  for (const arg of requested) {
    if (arg === "--desktop-vision" && !vision) {
      vision = true;
    } else if (arg.startsWith("--desktop-apps=") && !apps.length) {
      apps = arg.slice("--desktop-apps=".length).split(",");
      if (new Set(apps).size !== apps.length || apps.some(alias => !builtins.includes(alias))) {
        throw new Error("Invalid Windows application list");
      }
    } else {
      const match = /^--desktop-window=([a-z][a-z0-9_-]{0,31})=([1-9][0-9]{0,9})$/.exec(arg);
      if (!match || Number(match[2]) > 0xffffffff || handles.has(match[2]) || aliases.has(match[1])) {
        throw new Error("Invalid desktop window");
      }
      aliases.add(match[1]);
      handles.add(match[2]);
      windows.push(match[1] + "=" + match[2]);
    }
  }
  if (!apps.length && !windows.length) throw new Error("No authorized desktop targets");
  const scope = [
    apps.length && "系统应用（可启动）：" + apps.join("、"),
    windows.length && "已打开窗口（别名=窗口句柄）：" + windows.join("、"),
  ].filter(Boolean).join("\n");
  if (confirm({
    type: "warning", buttons: ["使用沙盒", "本次允许真实桌面"], defaultId: 0, cancelId: 0,
    message: "允许胶囊操作真实 Windows 桌面？",
    detail: scope + "\n允许读取并高亮控件。启动、切换窗口、点击和键入需要逐步审批。" +
      "请核对窗口句柄，仅在可信的单用户电脑上开启。本机其它进程也能访问回环接口。",
  }) !== 1) return sandbox;
  if (vision) {
    vision = confirm({
      type: "warning", buttons: ["仅使用本地指令", "本次允许视觉规划"], defaultId: 0, cancelId: 0,
      message: "允许将授权窗口的内容发送给视觉模型？",
      detail: scope + "\n选择视觉模型后，规划时会将当前授权窗口的截图、控件文字与任务内容发送给所选模型。" +
        "默认按次确认。勾选连续规划并确认后，一个任务最多发送 8 次画面，每个动作仍要批准。" +
        "模型可能由云端服务提供，发送发生在动作审批前。请先关闭含有敏感信息的内容。",
    }) === 1;
  }
  return { apps, windows, vision };
}

function serviceEnvironment(env, access) {
  // On Windows, spawn can pick a case variant of a previously inherited key.
  const clean = Object.fromEntries(Object.entries(env)
    .filter(([name]) => !name.toUpperCase().startsWith("OPENHANDRAIL_CAPSULE_")));
  return {
    ...clean,
    OPENHANDRAIL_CAPSULE_APPS: access.apps.join(","),
    OPENHANDRAIL_CAPSULE_WINDOWS: access.windows.join(","),
    OPENHANDRAIL_CAPSULE_VISION: access.vision ? "1" : "",
  };
}

function borderRects(box) {
  if (!box || ![box.x, box.y, box.width, box.height].every(Number.isInteger) ||
      box.width < 6 || box.height < 6 || box.x < 0 || box.y < 0 ||
      box.x + box.width > 65536 || box.y + box.height > 65536) return [];
  const { x, y, width, height } = box;
  return [
    { x, y, width, height: 3 }, { x, y: y + height - 3, width, height: 3 },
    { x, y, width: 3, height }, { x: x + width - 3, y, width: 3, height },
  ];
}

const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function originHostPort(origin) {
  try {
    const target = new URL(origin);
    if (target.protocol !== "http:" || target.username || target.password) return null;
    return { hostname: target.hostname.toLowerCase(), port: target.port || "80" };
  } catch { return null; }
}

function sameHost(host, origin) {
  const expected = originHostPort(origin);
  if (!expected) return false;
  const value = String(host || "").trim().toLowerCase();
  if (!value) return false;
  const index = value.lastIndexOf(":");
  const name = index === -1 ? value : value.slice(0, index);
  const port = index === -1 ? "80" : value.slice(index + 1);
  return name === expected.hostname && port === expected.port;
}

function headerOf(headers, name) {
  for (const key of Object.keys(headers || {})) {
    if (key.toLowerCase() === name) return headers[key];
  }
  return undefined;
}

// Reject forged origin / cross-site requests at the shell boundary before they
// leave the renderer. This only ever adds a stricter check on top of the server's
// own Host/Origin/CSP enforcement (server.py must stay authoritative).
function outgoingHeadersAllowed(method, headers, origin) {
  const host = headerOf(headers, "host");
  if (host !== undefined && !sameHost(host, origin)) return false;
  const fetchSite = headerOf(headers, "sec-fetch-site");
  if (fetchSite !== undefined && !["same-origin", "none"].includes(String(fetchSite).toLowerCase())) return false;
  if (MUTATING_METHODS.has(String(method || "GET").toUpperCase())) {
    const requestOrigin = headerOf(headers, "origin");
    if (requestOrigin !== undefined && !sameService(String(requestOrigin), origin)) return false;
  }
  return true;
}

// Decide whether a navigation/subresource request may proceed: only the local
// service origin is allowed; a present Origin header must match it as well.
function requestAllowed(details, origin) {
  if (!details || typeof details !== "object") return false;
  if (!sameService(details.url, origin)) return false;
  const requestOrigin = details.origin;
  if (requestOrigin !== undefined && requestOrigin !== null && requestOrigin !== ""
      && !sameService(String(requestOrigin), origin)) return false;
  return true;
}

module.exports = {
  parseReady, sameService, capsuleBounds, desktopAccess, serviceEnvironment, borderRects,
  outgoingHeadersAllowed, requestAllowed,
};
