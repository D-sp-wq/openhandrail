import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { createRequire } from "node:module";
import { setTimeout as sleep } from "node:timers/promises";
import { mobileClient, parseQR } from "../../packages/mobile-api-client/index.ts";
import { chatRequest, readReply } from "../../packages/provider-sdk/chat.ts";

const require = createRequire(new URL("../../apps/mobile/package.json", import.meta.url));
const { ed25519 } = require("@noble/curves/ed25519");
const { bytesToHex, hexToBytes, utf8ToBytes } = require("@noble/hashes/utils");
const admin = async (op, data = {}) => {
  const result = await fetch(process.argv[2] + "/api/v1/companion/" + op, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data)
  });
  assert.equal(result.status, 200);
  return result.json();
};
let last;
const io = {
  random: size => randomBytes(size).toString("hex"),
  publicKey: seed => bytesToHex(ed25519.getPublicKey(hexToBytes(seed))),
  sign: (text, seed) => bytesToHex(ed25519.sign(utf8ToBytes(text), hexToBytes(seed))),
  post: (url, body, headers) => {
    last = { url, body, headers };
    return fetch(url, { method: "POST", body, headers, redirect: "error" });
  },
};
const { qr } = await admin("pair");
const code = parseQR(JSON.stringify(qr));
for (const origin of ["http://example.org", "https://a@b", "https://a/b", "https://a?b=secret"])
  assert.throws(() => parseQR(JSON.stringify({ ...qr, origin })));
assert.throws(() => parseQR(JSON.stringify(qr), qr.expires_at * 1000));
const session = { ...code, deviceId: "", seed: io.random(32) };
const client = mobileClient(session, io);
const { device } = await client.claim(code.ticket, "Android 测试");
session.deviceId = device.id;
assert.equal(client.fingerprint, device.fingerprint);
await assert.rejects(client.list(), { code: "NOT_CONFIRMED" });
await admin("confirm", { id: device.id, scopes: ["control_task", "approve_action"] });
assert.equal((await client.status()).device.scopes.length, 4);
const signed = last;
assert.equal((await io.post(signed.url, signed.body + " ", signed.headers)).status, 401);
assert.equal((await io.post(signed.url, signed.body, signed.headers)).status, 409);
assert.equal((await io.post(code.origin + "/api/v1/providers", signed.body, signed.headers)).status, 403);
const key = io.random(16);
const goal = "在便签写入“跨设备测试”并保存草稿，然后给团队发送消息：跨设备测试";
const { task } = await client.submit(goal, "act", key);
assert.equal((await client.submit(goal, "act", key)).task.id, task.id);
async function until(id, status) {
  for (let i = 0; i < 60; i++) {
    const d = await client.detail(id);
    if (d.task.status === status) return d;
    await sleep(50);
  }
  assert.fail("timeout waiting for " + status);
}
const pending = await until(task.id, "waiting_approval");
assert.ok(pending.task.pending_approval.action_hash);
assert.equal(pending.task.pending_approval.step_seq, 5);
await client.command("approve_once", pending.task);
const done = await until(task.id, "completed");
assert.equal(done.task.verification, "verified");
assert.equal((await client.detail(task.id, done.next_cursor)).events.length, 0);
const other = await client.submit("给团队发送消息：跨设备测试", "act", io.random(16));
const waiting = await until(other.task.id, "waiting_approval");
assert.equal((await client.command("stop", waiting.task)).task.status, "stopped");
await admin("revoke", { id: device.id });
await assert.rejects(client.status(), { code: "DEVICE_REVOKED" });
await assert.rejects(mobileClient(session, { ...io, post: async () => { throw Error(); } })
  .command("stop", task), { code: "OFFLINE" });

assert.throws(() => chatRequest("http://unsafe", "model", "q", []));
assert.throws(() => chatRequest("https://secret@example.org", "m", "q", []));
const req = chatRequest("https://pc.example/v1/", "m", "q", [], { text: "example" });
assert.equal(req.endpoint, "https://pc.example/v1/chat/completions");
assert.ok(JSON.parse(req.body).messages[0].content.includes("example"));
assert.equal(readReply({ choices: [{ message: { content: "ok" } }] }), "ok");
assert.throws(() => readReply({}));
console.log("PASS: mobile client → TLS 1.3 Go gateway → desktop sandbox → approval, stop, revoke and offline checks");
