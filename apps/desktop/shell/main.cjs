"use strict";

const { app, BrowserWindow, dialog, ipcMain, Menu, nativeImage, Notification, screen, session, Tray } = require("electron");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const path = require("node:path");
const { parseReady, sameService, capsuleBounds, desktopApps } = require("./policy.cjs");
const { highlight, clearBorder, makeRoom } = require("./highlight.cjs");

const icon = path.join(__dirname, "assets/icon.png");
let backend, service, capsule, dashboard, tray, startupTimer;
let quitting = false;
let failure = false;
let returnTimer;

function fail(message) {
  if (quitting || failure) return;
  failure = true;
  dialog.showErrorBox("OpenHandrail", message);
  app.quit();
}

function showCapsule() {
  if (!capsule || capsule.isDestroyed() || quitting) return;
  clearTimeout(returnTimer);
  clearBorder();
  const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
  const bounds = capsule.getBounds();
  if (!capsule.isVisible()) capsule.setBounds(capsuleBounds(area, bounds.height, bounds));
  capsule.show();
  capsule.focus();
  capsule.webContents.send("capsule:focus");
}

function showConsole() {
  if (!dashboard || dashboard.isDestroyed()) {
    dashboard = makeWindow(false);
    dashboard.once("ready-to-show", () => dashboard.show());
  } else {
    dashboard.show();
    dashboard.focus();
  }
  capsule.hide();
}

function restrictSession(local) {
  local.webRequest.onBeforeRequest(({ url }, done) => {
    done({ cancel: !sameService(url, service.origin) && !url.startsWith("data:image/") });
  });
  local.on("will-download", event => event.preventDefault());
  let microphoneAllowed = false;
  local.setPermissionCheckHandler((contents, permission, origin, details) =>
    service.voice && microphoneAllowed && permission === "media" && details.mediaType === "audio"
      && sameService(origin, service.origin) && sameService(contents?.getURL(), service.origin));
  local.setPermissionRequestHandler((contents, permission, done, details) => {
    if (!service.voice || permission !== "media" || details.mediaTypes?.join() !== "audio"
      || !sameService(contents.getURL(), service.origin) || !details.isMainFrame) return done(false);
    if (!microphoneAllowed) {
      microphoneAllowed = dialog.showMessageBoxSync(BrowserWindow.fromWebContents(contents), {
        type: "question", buttons: ["拒绝", "允许本次运行"], defaultId: 0, cancelId: 0,
        message: "允许 OpenHandrail 使用麦克风？",
        detail: "仅在按住说话时录音，松开后由本机模型转写。授权后请重新按住。",
      }) === 1;
    }
    done(microphoneAllowed);
  });
}

function makeWindow(compact) {
  const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
  const win = new BrowserWindow({
    show: false, icon, title: "OpenHandrail", autoHideMenuBar: true,
    ...(compact ? {
      ...capsuleBounds(area, 164), frame: false, transparent: true, alwaysOnTop: true,
      skipTaskbar: true, resizable: false, maximizable: false, fullscreenable: false,
    } : { width: Math.min(area.width, 1220), height: Math.min(area.height, 860) }),
    webPreferences: {
      partition: "handrail", sandbox: true, contextIsolation: true, nodeIntegration: false,
      webSecurity: true, webviewTag: false, devTools: !app.isPackaged,
      ...(compact ? { preload: path.join(__dirname, "preload.cjs"),
        additionalArguments: service.ptt ? ["--handrail-talk-enabled"] : [] } : {}),
    },
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", event => event.preventDefault());
  win.webContents.on("will-redirect", event => event.preventDefault());
  win.webContents.on("render-process-gone", () => fail("界面意外退出，正在关闭本地服务。请重新启动。"));
  if (compact) {
    win.on("close", event => {
      if (!quitting) {
        event.preventDefault();
        win.hide();
      }
    });
  }
  win.loadURL(service.origin + (compact ? "/?overlay=1" : "/"))
    .catch(() => fail("无法打开本机控制台，请检查构建产物。"));
  return win;
}

function installUI() {
  restrictSession(session.fromPartition("handrail"));
  const trayIcon = nativeImage.createFromPath(icon).resize({ width: 20, height: 20 });
  tray = new Tray(trayIcon);
  tray.setToolTip("OpenHandrail");
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "唤起悬浮窗", click: showCapsule },
    { label: "打开控制台", click: showConsole },
    { type: "separator" },
    { label: "退出并停止任务", click: () => app.quit() },
  ]));
  tray.on("click", showCapsule);
  capsule = makeWindow(true);
  const capsuleOnly = fn => (event, ...args) => {
    if (!quitting && event.sender === capsule.webContents &&
        event.senderFrame === capsule.webContents.mainFrame &&
        event.senderFrame.url === service.origin + "/?overlay=1") fn(...args);
  };
  ipcMain.on("capsule:hide", capsuleOnly(() => {
    clearTimeout(returnTimer);
    clearBorder();
    capsule.hide();
  }));
  ipcMain.on("capsule:yield", capsuleOnly(() => {
    clearTimeout(returnTimer);
    clearBorder();
    capsule.hide();
    returnTimer = setTimeout(async function returnCapsule() {
      if (quitting || capsule.isDestroyed() || capsule.isVisible()) return;
      const room = await makeRoom(capsule).catch(() => true);
      if (quitting || capsule.isDestroyed() || capsule.isVisible()) return;
      if (room) capsule.showInactive();
      else returnTimer = setTimeout(returnCapsule, 200);
    }, 1800);
  }));
  ipcMain.on("capsule:console", capsuleOnly(showConsole));
  ipcMain.on("capsule:resize", capsuleOnly(height => {
    if (!Number.isFinite(height) || height <= 0) return;
    const bounds = capsule.getBounds();
    const area = screen.getDisplayMatching(bounds).workArea;
    capsule.setBounds(capsuleBounds(area, height, bounds));
  }));
  ipcMain.on("capsule:approval", capsuleOnly(() => {
    if (capsule.isVisible() || (dashboard && !dashboard.isDestroyed() && dashboard.isFocused()) || !Notification.isSupported()) return;
    const note = new Notification({ title: "OpenHandrail", body: "有一项操作等待你审批。", icon });
    note.on("click", showCapsule);
    note.show();
  }));
  capsule.once("ready-to-show", showCapsule);
}

function start() {
  let apps;
  try { apps = desktopApps(process.argv.slice(1), process.platform); }
  catch { return fail("仅 Windows 支持 --desktop-apps=notepad,mspaint,charmap，请检查参数。"); }
  if (apps.length) {
    const choice = dialog.showMessageBoxSync({
      type: "warning", buttons: ["使用沙盒", "本次允许真实桌面"], defaultId: 0, cancelId: 0,
      message: "允许胶囊操作真实 Windows 桌面？",
      detail: `本次允许启动、读取并高亮这些应用的控件：${apps.join("、")}。` +
        (apps.includes("notepad") ? "允许向记事本输入文字。" : "") +
        "每步需审批。仅在可信的单用户电脑上开启，本机其它进程也能访问回环接口。",
    });
    if (choice !== 1) apps = [];
  }
  const root = path.resolve(__dirname, "../../..");
  const binary = process.platform === "win32" ? "handrail-service.exe" : "handrail-service";
  const command = app.isPackaged ? path.join(process.resourcesPath, "backend", binary)
    : process.env.HANDRAIL_PYTHON || (process.platform === "win32" ? "python" : "python3");
  backend = spawn(command, app.isPackaged ? [] : [path.join(__dirname, "backend.py")], {
    windowsHide: true, stdio: ["pipe", "pipe", "ignore"],
    env: { ...process.env, OPENHANDRAIL_CAPSULE_APPS: apps.join(","),
      OPENHANDRAIL_DATA_DIR: path.join(app.getPath("userData"), "control"),
      PYTHONUTF8: "1", PYTHONPATH: app.isPackaged ? "" : path.join(root, "src") },
  });
  startupTimer = setTimeout(() => fail("本地服务启动超时，请检查 Python 和控制台构建。"), 45000);
  backend.once("error", () => fail("本地服务未能启动，请检查安装。"));
  backend.stdin.on("error", () => fail("本地服务连接已断开。"));
  backend.once("close", () => {
    backend = null;
    if (quitting) app.exit(failure ? 1 : 0);
    else {
      for (const win of BrowserWindow.getAllWindows()) win.destroy();
      fail("本地服务已退出。请检查安装和数据目录后再启动。");
    }
  });
  createInterface({ input: backend.stdout }).on("line", line => {
    if (quitting) return;
    if (line === "summon") return showCapsule();
    if (service && apps.length && line.startsWith('{"border":')) {
      try { highlight(JSON.parse(line).border); } catch { clearBorder(); }
      return;
    }
    if (service?.ptt && capsule && (line === "talk-start" || line === "talk-end")) {
      if (line === "talk-start") showCapsule();
      capsule.webContents.send("capsule:talk", line === "talk-start");
      return;
    }
    if (service) return;
    service = parseReady(line);
    if (!service) return;
    clearTimeout(startupTimer);
    try { installUI(); } catch { fail("无法初始化桌面窗口或托盘。"); }
  });
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", showCapsule);
  app.on("activate", showCapsule);
  app.on("before-quit", event => {
    if (quitting) return event.preventDefault();
    quitting = true;
    clearTimeout(startupTimer);
    clearTimeout(returnTimer);
    clearBorder();
    tray?.destroy();
    if (!backend) return;
    event.preventDefault();
    for (const win of BrowserWindow.getAllWindows()) win.destroy();
    backend.stdin.end();
    setTimeout(() => backend?.kill(), 6000).unref();
  });
  app.whenReady().then(start).catch(() => fail("无法启动桌面应用。"));
}
