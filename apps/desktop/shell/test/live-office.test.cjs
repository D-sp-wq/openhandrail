"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { createOfficeSession } = require("../live-office.cjs");

function setup(overrides = {}) {
  let time = 0;
  const calls = [], dialogs = [];
  const owner = { isDestroyed: () => false, webContents: { mainFrame: {} } };
  const dialog = { showMessageBox: async (_, options) => {
    dialogs.push(options);
    assert.equal(options.cancelId, 0);
    assert.equal(options.defaultId, 0);
    return { response: overrides.confirm?.(dialogs.length, owner) ?? 1 };
  } };
  const invoke = async payload => {
    calls.push(payload);
    if (payload.action === "apply") return overrides.result ?? { ok: true };
    return { ok: true, canWrite: true, target: "测试文档", token: "private", text: "",
      rows: payload.app === "excel" ? [["", ""]] : [], ...overrides.selection };
  };
  const session = createOfficeSession(dialog, invoke, () => time);
  return {
    inspect: app => session.inspect(owner, app),
    apply: (revision, body) => session.apply(owner, revision, body),
    expire: () => { time += 120001; }, calls, dialogs,
  };
}

test("Office reads require native approval and do not expose COM tokens", async () => {
  const denied = setup({ confirm: () => 0 });
  await assert.rejects(denied.inspect("word"), /取消/);
  assert.deepEqual(denied.calls, []);
  const { inspect, apply, dialogs, calls } = setup();
  await assert.rejects(inspect("other"), /请选择/);
  const selection = await inspect("word");
  assert.equal(selection.token, undefined);
  await apply(selection.revision, { text: "周报", app: "excel", token: "other", rows: [["x"]] });
  assert.equal(dialogs.length, 2);
  assert.match(dialogs[1].detail, /测试文档.*\n.*插入正文[\s\S]+周报/);
  assert.deepEqual(calls[1], { action: "apply", app: "word", token: "private", text: "周报" });
  await assert.rejects(apply(selection.revision, { text: "周报" }), /失效/);
});

test("Office target is consumed on denial, expiry, changed selection or navigation", async () => {
  for (const mode of ["deny", "expire", "navigate", "replace", "readonly"]) {
    const session = setup({ selection: { canWrite: mode !== "readonly" }, confirm(n, owner) {
      if (n !== 2) return;
      if (mode === "deny") return 0;
      if (mode === "expire") session.expire();
      if (mode === "navigate") owner.webContents.mainFrame = {};
    } });
    const { revision } = await session.inspect("word");
    if (mode === "replace") await session.inspect("excel");
    await assert.rejects(session.apply(revision, { text: "草稿" }), /取消|失效/);
    await assert.rejects(session.apply(revision, { text: "草稿" }), /失效/);
    assert.ok(session.calls.every(c => c.action === "inspect"));
  }
});

test("invalid Office content never reaches the script", async () => {
  const { inspect, apply, calls } = setup();
  for (const rows of [[["=1", ""]], [["", "  +cmd"]], [["", ""]], [["too short"]], [["long".repeat(800), ""]]]) {
    const { revision } = await inspect("excel");
    await assert.rejects(apply(revision, { rows }), /表格/);
  }
  for (const text of ["", "a".repeat(12001), "\0"]) {
    const { revision } = await inspect("word");
    await assert.rejects(apply(revision, { text }), /正文/);
  }
  assert.ok(calls.every(c => c.action === "inspect"));
});

test("Excel write uses the selected shape once and reports failed readback without retry", async () => {
  const { inspect, apply, calls } = setup({ result: { ok: false, error: "请检查 Office" } });
  const { revision } = await inspect("excel");
  const rows = [["姓名", "编号"]];
  await assert.rejects(apply(revision, { rows }), /请检查/);
  assert.deepEqual(calls[1], { action: "apply", app: "excel", token: "private", rows });
  await assert.rejects(apply(revision, { rows }), /失效/);
  assert.equal(calls.length, 2);
});
