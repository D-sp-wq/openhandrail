"use strict";

const { computePosition, flip, offset, shift } = require("@floating-ui/core");

function overlaps(a, b) {
  return a.x < b.x + b.width && b.x < a.x + a.width &&
    a.y < b.y + b.height && b.y < a.y + a.height;
}

// Use Electron's screen coordinates (DIP) throughout, including negative origins.
async function avoidTarget(capsule, target, area) {
  if (!overlaps(capsule, target)) return capsule;
  const { width, height } = capsule;
  const { x, y } = await computePosition(target, capsule, {
    placement: "bottom",
    platform: {
      getElementRects: () => ({ reference: target, floating: { x: 0, y: 0, width, height } }),
      getClippingRect: () => area,
      getDimensions: () => ({ width, height }),
    },
    middleware: [offset(12), flip({ fallbackPlacements: ["top", "right", "left"], crossAxis: false }), shift()],
  });
  const result = { x: Math.round(x), y: Math.round(y), width, height };
  if (result.x < area.x || result.y < area.y || result.x + width > area.x + area.width ||
      result.y + height > area.y + area.height || overlaps(result, target)) return null;
  return result;
}

module.exports = { avoidTarget };
