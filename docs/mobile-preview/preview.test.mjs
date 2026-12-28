import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("./index.html", import.meta.url), "utf8")
  .split("<script>")[1]
  .split("</script>")[0];
function preview() {
  const ui = {};
  const get = (id) => (ui[id] ??= { style: {} });
  let pending;
  const env = {
    document: { getElementById: get, querySelector: get },
    setTimeout(fn) {
      pending = fn;
      return 1;
    },
    clearTimeout() {
      pending = undefined;
    },
  };
  runInNewContext(source, env);
  env.send();
  const tick = () => {
    const fn = pending;
    pending = undefined;
    fn?.();
  };
  tick();
  return { env, tick, ui };
}
test("offline history stays frozen until reconnect, without replay", () => {
  const { env, tick, ui } = preview();
  env.approve();
  env.offline();
  tick();
  env.tab(1);
  assert.match(ui.paper.textContent, /九点开会/);
  assert.doesNotMatch(ui.content.innerHTML, /已完成/);
  env.offline();
  env.offline();
  env.offline();
  assert.equal(ui.content.innerHTML.match(/已完成/g).length, 1);
});
test("duplicate approvals produce only one receipt", () => {
  const { env, tick, ui } = preview();
  env.approve();
  env.approve();
  tick();
  env.tab(1);
  assert.equal(ui.content.innerHTML.match(/已完成/g).length, 1);
  assert.equal(ui.log.innerHTML.match(/已批准一次/g).length, 1);
});
test("window change after approval blocks typing", () => {
  const { env, tick, ui } = preview();
  env.approve();
  env.drift();
  tick();
  assert.equal(ui.paper.textContent, "");
  assert.match(ui.content.innerHTML, /目标已变化/);
});
test("pause cancels timer and resume requires fresh approval", () => {
  const { env, tick, ui } = preview();
  env.approve();
  env.pause();
  tick();
  env.ask();
  assert.equal(ui.paper.textContent, "");
  assert.match(ui.content.innerHTML, /批准一次/);
  env.approve();
  tick();
  assert.match(ui.content.innerHTML, /已完成/);
});

test("device controls stay frozen offline; pairing starts a clean session", () => {
  const { env, tick, ui } = preview();
  env.approve();
  env.offline();
  env.tab(2);
  const frozen = ui.content.innerHTML;
  tick();
  assert.equal(ui.content.innerHTML, frozen);
  env.offline();
  env.togglePairing();
  env.togglePairing();
  assert.doesNotMatch(ui.content.innerHTML, /已完成|九点开会/);
  env.tab(1);
  assert.match(ui.content.innerHTML, /暂无任务/);
  assert.match(ui.paper.textContent, /九点开会/);
});

test("history is bounded and repeated pairing cannot replay old receipts", () => {
  const { env, ui } = preview();
  for (let i = 0; i < 105; i++) {
    env.end("reject", "已拒绝");
    env.resetTask();
  }
  env.tab(1);
  assert.equal(ui.content.innerHTML.match(/class="card"/g).length, 100);
  for (let i = 0; i < 3; i++) {
    env.togglePairing();
    env.togglePairing();
    env.offline();
    env.offline();
    env.tab(1);
    assert.match(ui.content.innerHTML, /暂无任务/);
  }
});
