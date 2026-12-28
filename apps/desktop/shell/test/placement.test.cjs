const assert = require("node:assert/strict");
const test = require("node:test");
const { avoidTarget } = require("../placement.cjs");

const area = { x: 0, y: 0, width: 1024, height: 720 };
const panel = { x: 220, y: 260, width: 560, height: 184 };

test("unobstructed capsule stays in place", async () => {
  assert.deepEqual(await avoidTarget(panel, { ...panel, y: 0 }, area), panel);
});

test("place beside controls and flip when approaching a display edge", async () => {
  assert.equal((await avoidTarget(panel, panel, area)).y, 456);
  assert.equal((await avoidTarget(panel, { ...panel, y: 360, height: 350 }, area)).y, 164);
  const side = await avoidTarget(panel, { x: 224, y: 0, width: 60, height: 720 }, area);
  assert.equal(side.x, 296);
});

test("keep capsule on a left-hand monitor and report no space for a maximized target", async () => {
  const left = { ...area, x: -1024 };
  const target = { x: -1010, y: 300, width: 80, height: 50 };
  const moved = await avoidTarget({ ...panel, x: -1020 }, target, left);
  assert.equal(moved.x, -1024);
  assert.equal(moved.y, 362);
  assert.equal(await avoidTarget(panel, area, area), null);
});
