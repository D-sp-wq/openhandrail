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

module.exports = { parseReady, sameService, capsuleBounds };
