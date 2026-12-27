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

function desktopApps(argv, platform) {
  const values = argv.filter(arg => arg.startsWith("--desktop-apps="));
  if (!values.length) return [];
  const apps = values[0].slice("--desktop-apps=".length).split(",");
  if (platform !== "win32" || values.length !== 1 ||
      apps.some(alias => !["notepad", "mspaint", "charmap"].includes(alias))) {
    throw new Error("Invalid Windows application list");
  }
  return [...new Set(apps)];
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

module.exports = { parseReady, sameService, capsuleBounds, desktopApps, borderRects };
