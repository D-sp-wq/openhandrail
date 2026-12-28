"use strict";

const { BrowserWindow, screen } = require("electron");
const { borderRects } = require("./policy.cjs");
const { avoidTarget } = require("./placement.cjs");

let border, borderTimer, target;

function clearBorder() {
  clearTimeout(borderTimer);
  if (border && !border.isDestroyed()) border.destroy();
  border = undefined;
  target = undefined;
}

// Called before the capsule comes back from yielding the foreground.
// Keep it hidden for the rest of the guide if the target fills the display.
async function makeRoom(win) {
  const current = target;
  if (!current || win.isDestroyed()) return true;
  const bounds = win.getBounds();
  const area = screen.getDisplayMatching(bounds).workArea;
  const next = await avoidTarget(bounds, current, area);
  if (win.isDestroyed() || current !== target || win.isFocused()) return true;
  if (!next) return false;
  if (next.x !== bounds.x || next.y !== bounds.y) win.setPosition(next.x, next.y);
  return true;
}

function highlight(box) {
  clearBorder();
  if (!borderRects(box).length) return;
  const rect = screen.screenToDipRect(null, box);
  // Windows clamps thin top-level windows to the system minimum size.
  // Clip one window to the four strokes, leaving the center entirely open.
  const strokes = borderRects({ ...rect, x: 0, y: 0 });
  if (!strokes.length) return;
  border = new BrowserWindow({
    ...rect, show: false, focusable: false, alwaysOnTop: true, skipTaskbar: true,
    frame: false, resizable: false, hasShadow: false, backgroundColor: "#1575ff",
    webPreferences: { sandbox: true, nodeIntegration: false, contextIsolation: true },
  });
  border.setIgnoreMouseEvents(true);
  border.setShape(strokes);
  border.showInactive();
  target = rect;
  borderTimer = setTimeout(clearBorder, 5000);
}

module.exports = { highlight, clearBorder, makeRoom };
