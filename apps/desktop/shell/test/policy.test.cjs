const assert = require("node:assert/strict");
const test = require("node:test");
const { parseReady, sameService, capsuleBounds, desktopAccess, serviceEnvironment, borderRects,
  outgoingHeadersAllowed, requestAllowed } = require("../policy.cjs");

test("desktop defaults to sandbox and never inherits a previous grant", () => {
  const sandbox = desktopAccess([], "win32", assert.fail);
  assert.deepEqual(sandbox, { apps: [], windows: [], vision: false });
  const env = serviceEnvironment({
    PATH: "test", OPENHANDRAIL_CAPSULE_APPS: "notepad", OpenHandrail_Capsule_WINDOWS: "editor=123",
    OPENHANDRAIL_CAPSULE_VISION: "1",
  }, sandbox);
  assert.deepEqual(env, { PATH: "test", OPENHANDRAIL_CAPSULE_APPS: "",
    OPENHANDRAIL_CAPSULE_WINDOWS: "", OPENHANDRAIL_CAPSULE_VISION: "" });
});

test("real input and vision require independent, default-deny native choices", () => {
  const args = ["--desktop-apps=notepad,charmap", "--desktop-window=editor=123", "--desktop-vision"];
  for (const [answers, real, vision] of [[[0], false, false], [[1, 0], true, false], [[1, 1], true, true]]) {
    let asked = 0;
    const access = desktopAccess(args, "win32", options => {
      assert.equal(options.defaultId, 0);
      assert.equal(options.cancelId, 0);
      assert.match(options.detail, /editor=123/);
      if (asked === 1) assert.match(options.detail, /截图.*控件文字.*云端/);
      return answers[asked++];
    });
    assert.equal(asked, answers.length);
    assert.deepEqual(access, { apps: real ? ["notepad", "charmap"] : [], windows: real ? ["editor=123"] : [], vision });
  }
  const access = desktopAccess(["--desktop-window=editor=123", "--desktop-window=web=456"], "win32", () => 1);
  assert.deepEqual(access, { apps: [], windows: ["editor=123", "web=456"], vision: false });
  assert.equal(serviceEnvironment({}, access).OPENHANDRAIL_CAPSULE_WINDOWS, "editor=123,web=456");
});

test("invalid grants are rejected before prompting", () => {
  const unsupported = [
    ["--desktop-apps=custom.exe"], ["--desktop-apps=notepad,notepad"], ["--desktop-apps=notepad", "--desktop-apps=mspaint"],
    ["--desktop-vision"], ["--desktop-vision", "--desktop-apps=notepad", "--desktop-vision"],
    ["--desktop-window=editor=123", "--desktop-window=editor=456"],
    ["--desktop-window=editor=123", "--desktop-window=other=123"],
    ...["editor=C:/app.exe", "editor=0", "editor=012", "editor=4294967296", "notepad=4", "Bad=1",
      "editor=0x123", "editor=123,a=4"].map(value => ["--desktop-window=" + value]),
  ];
  const confirm = () => { throw new Error("unexpected prompt"); };
  for (const args of unsupported) assert.throws(() => desktopAccess(args, "win32", confirm), /Invalid|No authorized/);
  assert.throws(() => desktopAccess(["--desktop-apps=notepad"], "linux", confirm), /requires Windows/);
  assert.throws(() => desktopAccess(["--desktop-window=editor=456"], "darwin", confirm), /requires Windows/);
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
test("mutating requests with a forged origin are rejected at the shell boundary", () => {
  const origin = "http://127.0.0.1:9123";
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    assert.equal(outgoingHeadersAllowed(method, {
      Origin: "http://evil.example", Host: "127.0.0.1:9123" }, origin), false);
    assert.equal(outgoingHeadersAllowed(method, {
      origin: "https://127.0.0.1:9123", host: "127.0.0.1:9123" }, origin), false);
    assert.equal(outgoingHeadersAllowed(method, {
      origin: "http://127.0.0.1:9999", host: "127.0.0.1:9123" }, origin), false);
    assert.equal(outgoingHeadersAllowed(method, {
      "sec-fetch-site": "cross-site", origin }, origin), false);
    assert.ok(outgoingHeadersAllowed(method, { Origin: origin, Host: "127.0.0.1:9123" }, origin));
  }
});

test("read requests are allowed but a forged Host header is rejected", () => {
  const origin = "http://127.0.0.1:9123";
  assert.ok(outgoingHeadersAllowed("GET", {}, origin));
  assert.equal(outgoingHeadersAllowed("GET", { Host: "evil.example" }, origin), false);
  assert.equal(outgoingHeadersAllowed("GET", { Host: "127.0.0.1:9999" }, origin), false);
});

test("requestAllowed only admits the local service origin and matching Origin", () => {
  const origin = "http://127.0.0.1:9123";
  assert.ok(requestAllowed({ url: origin + "/api/v1/tasks", method: "POST", origin }, origin));
  assert.ok(requestAllowed({ url: origin + "/", method: "GET" }, origin));
  assert.equal(requestAllowed({ url: "http://evil.example/", method: "GET" }, origin), false);
  assert.equal(requestAllowed({ url: origin + "/", method: "POST", origin: "http://evil.example" }, origin), false);
  assert.equal(requestAllowed(null, origin), false);
});
