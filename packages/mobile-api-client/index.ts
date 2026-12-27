import type { DesktopFrame, Device, PairingQR, Target, WindowFrame } from "../shared-contracts/mobile";
import type { Task, TaskEvent, TaskSummary, ExecutionMode } from "../shared-contracts/task";

export type Session = Pick<PairingQR, "origin" | "instance" | "desktop" | "platform"> & {
  deviceId: string;
  seed: string;
};

export type Action = "pause" | "resume" | "stop" | "approve_once" | "reject";
export type Entry = Pick<TaskEvent, "seq" | "timestamp" | "type">;
export type Detail = { task: Task; events: Entry[]; next_cursor: number };

export function parseQR(raw: string, now = Date.now()): PairingQR {
  const invalid = new Error("无效的配对码，请在电脑上重新生成。");
  if (raw.length > 1600) throw invalid;
  let q: PairingQR;
  try { q = JSON.parse(raw); } catch { throw invalid; }
  if (!q || q.version !== 1 || typeof q.origin !== "string" ||
      !/^https:\/\/[a-z0-9.-]+(:[0-9]{1,5})?$/.test(q.origin) ||
      typeof q.desktop !== "string" || q.desktop.length > 64 ||
      typeof q.platform !== "string" || q.platform.length > 24 ||
      ![q.ticket, q.fingerprint].every(s => typeof s === "string" && /^[a-f0-9]{64}$/.test(s)) ||
      typeof q.instance !== "string" || !/^[a-f0-9]{32}$/.test(q.instance) ||
      !Number.isSafeInteger(q.expires_at) || q.expires_at * 1000 <= now ||
      q.expires_at * 1000 > now + 150000) throw invalid;
  return q;
}

export class MobileError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

export interface Transport {
  random: (size: number) => string;
  publicKey: (seed: string) => string;
  sign: (text: string, seed: string) => string;
  post: (url: string, body: string, headers: Record<string, string>) =>
    Promise<{ok: boolean; json(): Promise<any>}>;
}

export function mobileClient(session: Session, io: Transport) {
  const pub = io.publicKey(session.seed);
  async function call<T>(op: string, params: object = {}): Promise<T> {
    const body = JSON.stringify({ ...params, op, instance: session.instance,
      device_id: session.deviceId, issued_at: Math.floor(Date.now() / 1000), nonce: io.random(16) });
    const headers = {
      "Content-Type": "application/json",
      "X-Device-Key": pub,
      "X-Signature": io.sign("OpenHandrail/mobile/v1\n" + body, session.seed),
    };
    let response, data;
    try {
      response = await io.post(session.origin + "/api/v1/mobile", body, headers);
      data = await response.json();
    } catch {
      throw new MobileError("OFFLINE", "未收到桌面确认。请检查网络与证书，恢复后核对任务状态。");
    }
    if (!response.ok) throw new MobileError(data?.error?.code ?? "FAILED", data?.error?.message ?? "桌面拒绝请求。");
    return data as T;
  }
  return {
    fingerprint: pub.slice(0, 16),
    claim: (ticket: string, name: string) => call<{ device: Device }>("claim", { ticket, name }),
    status: () => call<{ device: Device; desktop_apps?: string[]; preview_apps?: string[] }>("status"),
    preview: () => call<WindowFrame>("preview", { confirm: true }),
    openStream: () => call<{ stream: string; interval_ms: number }>("stream_start", { confirm: true }),
    frame: (stream: string, after: number) => call<DesktopFrame>("stream_frame", { stream, after }),
    closeStream: (stream: string) => call("stream_stop", { stream }),
    disconnect: () => call<{ revoked: boolean }>("disconnect"),
    list: () => call<{ tasks: TaskSummary[] }>("list"),
    detail: (task_id: string, after = 0) => call<Detail>("detail", { task_id, after }),
    submit: (goal: string, mode: ExecutionMode, idempotency_key: string, target: Target = "sandbox") =>
      call<{ task: Task }>("submit", { goal, mode, idempotency_key, target }),
    command: (op: Action, task: Task) => call<{ task: Task }>(op, {
      task_id: task.id, expected_version: task.version,
      step_seq: task.pending_approval?.step_seq, action_hash: task.pending_approval?.action_hash,
    }),
  };
}
