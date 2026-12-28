import type { DeviceList, PairingQR, WindowFrame } from "../../../packages/shared-contracts/mobile";
import type {
  ApprovalPreview,
  ErrorEnvelope,
  ExecutionMode,
  PrivacyMaskInfo,
  PrivacyMaskRule,
  WatchInfo,
  ProviderInfo,
  SystemInfo,
  Task,
  TaskEventsResponse,
  TaskSummary,
} from "./types";
import { parseFrameLine, parseFrames, type StreamFrame } from "./voice";

export class ApiError extends Error {
  code: string;
  status: number;
  details: Record<string, unknown>;

  constructor(code: string, message: string, status: number, details: Record<string, unknown> = {}) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, { ...init, headers });
  } catch {
    throw new ApiError(
      "NETWORK_ERROR",
      "无法连接本地 OpenHandrail 服务，请确认服务仍在运行。",
      0,
    );
  }
  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      throw new ApiError("INVALID_RESPONSE", "服务返回了无法解析的响应。", response.status);
    }
  }
  if (!response.ok) {
    const envelope = (data ?? {}) as ErrorEnvelope;
    throw new ApiError(
      envelope.error?.code ?? `HTTP_${response.status}`,
      envelope.error?.message ?? "请求失败，请稍后重试。",
      response.status,
      envelope.error?.details ?? {},
    );
  }
  return data as T;
}

function jsonBody(value: unknown): string {
  return JSON.stringify(value);
}

export interface ProviderConfigInput {
  model?: string;
  base_url?: string;
  api_key?: string;
  remember_key?: boolean;
  clear_api_key?: boolean;
}

export const api = {
  transcribe: (audio: Blob, signal: AbortSignal) => request<{ text: string }>("/voice/transcribe", {
    method: "POST", body: audio, signal, redirect: "error",
    headers: { "Content-Type": "application/octet-stream" },
  }),
  streamTranscribe: async (
    audio: Blob,
    signal: AbortSignal,
    onFrame?: (frame: StreamFrame) => void,
  ): Promise<StreamFrame> => {
    let response: Response;
    try {
      response = await fetch("/api/v1/voice/stream", {
        method: "POST", body: audio, signal, redirect: "error",
        headers: { "Content-Type": "application/octet-stream" },
      });
    } catch {
      throw new ApiError("NETWORK_ERROR", "无法连接本地 OpenHandrail 服务，请确认服务仍在运行。", 0);
    }
    if (!response.ok) {
      const text = await response.text();
      let envelope: ErrorEnvelope | null = null;
      try { envelope = JSON.parse(text) as ErrorEnvelope; } catch { envelope = null; }
      throw new ApiError(
        envelope?.error?.code ?? `HTTP_${response.status}`,
        envelope?.error?.message ?? "流式识别失败，请重试。",
        response.status,
        envelope?.error?.details ?? {},
      );
    }
    let last: StreamFrame = { text: "", final: false };
    const accept = (line: string) => {
      const frame = parseFrameLine(line);
      if (!frame) return;
      last = frame;
      onFrame?.(frame);
    };
    const reader = response.body?.getReader?.();
    if (!reader) {
      for (const frame of parseFrames(await response.text())) {
        last = frame;
        onFrame?.(frame);
      }
      return last;
    }
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index = buffer.indexOf("\n");
      while (index >= 0) {
        accept(buffer.slice(0, index));
        buffer = buffer.slice(index + 1);
        index = buffer.indexOf("\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) accept(buffer);
    return last;
  },
  capture: (ocr: boolean) => request<WindowFrame>("/capture", {
    method: "POST", body: jsonBody({ confirm: true, ocr }),
  }),
  devices: () => request<DeviceList>("/companion/list"),
  pair: () => request<{ qr: PairingQR }>("/companion/pair", { method: "POST", body: "{}" }),
  manageDevice: (op: "confirm" | "revoke" | "cancel", input: { id?: string; scopes?: string[] }) =>
    request<DeviceList>(`/companion/${op}`, { method: "POST", body: jsonBody(input) }),

  getSystem: () => request<SystemInfo>("/system"),

  getPrivacyMask: async (): Promise<PrivacyMaskInfo> => {
    const data = await request<{ privacy_mask: PrivacyMaskInfo }>("/privacy-mask");
    return data.privacy_mask;
  },

  updatePrivacyMask: async (input: {
    rules?: PrivacyMaskRule[]; apply_suggestions?: boolean;
  }): Promise<PrivacyMaskInfo> => {
    const data = await request<{ privacy_mask: PrivacyMaskInfo }>("/privacy-mask", {
      method: "PUT", body: jsonBody(input),
    });
    return data.privacy_mask;
  },

  startWatch: async (input: {
    success_terms: string[]; failure_terms: string[];
  }): Promise<WatchInfo> => {
    const data = await request<{ watch: WatchInfo }>("/watch", {
      method: "POST",
      body: jsonBody({
        confirm: true, ...input,
        min_interval_seconds: 0.1, max_interval_seconds: 0.8,
      }),
    });
    return data.watch;
  },

  stopWatch: async (): Promise<WatchInfo> => {
    const data = await request<{ watch: WatchInfo }>("/watch/stop", {
      method: "POST", body: "{}",
    });
    return data.watch;
  },

  listProviders: async (): Promise<ProviderInfo[]> => {
    const data = await request<{ providers: ProviderInfo[] }>("/providers");
    return data.providers;
  },

  configureProvider: async (providerId: string, input: ProviderConfigInput): Promise<ProviderInfo> => {
    const data = await request<{ provider: ProviderInfo }>(
      `/providers/${encodeURIComponent(providerId)}/config`,
      { method: "PUT", body: jsonBody(input) },
    );
    return data.provider;
  },

  testProvider: (
    providerId: string,
    input: { model?: string; base_url?: string; api_key?: string },
  ): Promise<{ ok: boolean; provider_id: string; message: string }> =>
    request(`/providers/${encodeURIComponent(providerId)}/test`, {
      method: "POST",
      body: jsonBody(input),
    }),

  listTasks: async (): Promise<TaskSummary[]> => {
    const data = await request<{ tasks: TaskSummary[] }>("/tasks?limit=60");
    return data.tasks;
  },

  getTask: async (taskId: string): Promise<Task> => {
    const data = await request<{ task: Task }>(`/tasks/${encodeURIComponent(taskId)}`);
    return data.task;
  },

  getEvents: (taskId: string, after = 0): Promise<TaskEventsResponse> =>
    request(`/tasks/${encodeURIComponent(taskId)}/events?after=${encodeURIComponent(after)}`),

  createTask: async (input: {
    goal: string;
    mode: ExecutionMode;
    provider_id: string;
    vision_revision?: number;
    vision_apps?: string[];
  }): Promise<Task> => {
    const data = await request<{ task: Task }>("/tasks", {
      method: "POST",
      body: jsonBody(input),
    });
    return data.task;
  },

  reviseTask: async (task: Task, goal: string, reviewed?: boolean, visionRevision?: number, visionApps?: string[]): Promise<Task> => {
    const data = await request<{ task: Task }>(`/tasks/${encodeURIComponent(task.id)}/revise`, {
      method: "POST", body: jsonBody({ goal, expected_version: task.version, reviewed_input: reviewed,
        vision_revision: visionRevision, vision_apps: visionApps }),
    });
    return data.task;
  },

  controlTask: async (
    taskId: string,
    command: "pause" | "resume" | "stop" | "recover",
    expectedVersion?: number,
  ): Promise<Task> => {
    const data = await request<{ task: Task }>(`/tasks/${encodeURIComponent(taskId)}/control`, {
      method: "POST",
      body: jsonBody({ command, expected_version: expectedVersion }),
    });
    return data.task;
  },

  approvalPreview: (taskId: string): Promise<ApprovalPreview> =>
    request(`/tasks/${encodeURIComponent(taskId)}/approval-preview`),

  resolveApproval: async (
    taskId: string,
    input: {
      decision: "approve_once" | "reject";
      step_seq: number;
      action_hash: string;
      expected_version?: number;
    },
  ): Promise<Task> => {
    const data = await request<{ task: Task }>(`/tasks/${encodeURIComponent(taskId)}/approvals`, {
      method: "POST",
      body: jsonBody(input),
    });
    return data.task;
  },

  clearTasks: (): Promise<{ cleared: number }> =>
    request("/tasks", {
      method: "DELETE",
      body: jsonBody({ confirm: true }),
    }),

  exportUrl: (taskId: string): string => `/api/v1/tasks/${encodeURIComponent(taskId)}/export`,
};
