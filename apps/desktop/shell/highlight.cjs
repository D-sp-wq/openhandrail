"use strict";

const { BrowserWindow, screen } = require("electron");
const { borderRects } = require("./policy.cjs");

let border, borderTimer;

function clearBorder() {
  clearTimeout(borderTimer);
  if (border && !border.isDestroyed()) border.destroy();
  border = undefined;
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
  borderTimer = setTimeout(clearBorder, 5000);
}

module.exports = { highlight, clearBorder };
