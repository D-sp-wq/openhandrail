const assert = require("node:assert/strict");
const test = require("node:test");
const { parseReady, sameService, capsuleBounds, desktopApps, borderRects } = require("../policy.cjs");

test("real input only accepts explicit built-in aliases on Windows", () => {
  assert.deepEqual(desktopApps([], "win32"), []);
  assert.deepEqual(desktopApps(["--desktop-apps=notepad,charmap"], "win32"), ["notepad", "charmap"]);
  assert.throws(() => desktopApps(["--desktop-apps=notepad"], "linux"));
  assert.throws(() => desktopApps(["--desktop-apps=custom.exe"], "win32"));
});

test("highlight is a bounded hollow frame", () => {
  assert.deepEqual(borderRects({ x: -1, y: 0, width: 4, height: 8 }), []);
  const edges = borderRects({ x: 15, y: 20, width: 100, height: 30 });
  assert.equal(edges.length, 4);
  assert.equal(edges[3].x, 112);
  assert.equal(edges[1].y, 47);
});

test("construct only loopback URLs from a validated port", () => {
  for (const line of ["", "null", "{}", "summon", '{"port":"80"}', '{"port":0}', '{"port":65536}']) {
    assert.equal(parseReady(line), null);
  }
  assert.deepEqual(parseReady('{"port":9123,"host":"example.com","voice":"true"}'),
    { origin: "http://127.0.0.1:9123", voice: false, ptt: false });
  assert.equal(parseReady('{"port":1234,"ptt":true}').ptt, false);
  assert.ok(parseReady('{"port":1234,"voice":true,"ptt":true}').ptt);
});

test("the shell only loads its own service", () => {
  const origin = "http://127.0.0.1:9123";
  assert.ok(sameService(origin + "/?overlay=1", origin));
  assert.ok(sameService(origin + "/api/v1/tasks", origin));
  for (const url of ["file:///C:/", "https://example.org", "http://127.0.0.1:9000",
    "http://localhost:9123/", "http://name@127.0.0.1:9123", "invalid"]) {
    assert.equal(sameService(url, origin), false);
  }
});

test("clamp tall approval cards and recover windows on a disconnected monitor", () => {
  const area = { x: -1280, y: 0, width: 1280, height: 900 };
  assert.deepEqual(capsuleBounds(area, 160), { x: -924, y: 144, width: 568, height: 160 });
  assert.deepEqual(capsuleBounds(area, 2000, { x: 2500, y: 500 }),
    { x: -568, y: 126, width: 568, height: 774 });
});
