import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import { parseFrameLine, parseFrames } from "./voice";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("stream frame parsing", () => {
  it("accepts a well-formed partial frame", () => {
    expect(parseFrameLine('{"text":"打开","final":false}')).toEqual({ text: "打开", final: false });
  });

  it("rejects malformed JSON, missing fields, wrong types and blank lines", () => {
    expect(parseFrameLine("not json")).toBeNull();
    expect(parseFrameLine('{"text":"打开"}')).toBeNull();
    expect(parseFrameLine('{"text":1,"final":true}')).toBeNull();
    expect(parseFrameLine("   ")).toBeNull();
  });

  it("parses a whole payload, keeping order and dropping malformed lines", () => {
    const payload = '{"text":"打","final":false}\nbroken\n{"text":"打开记事本","final":true}\n';
    expect(parseFrames(payload)).toEqual([
      { text: "打", final: false },
      { text: "打开记事本", final: true },
    ]);
  });
});

function streamingResponse(chunks: Uint8Array[]) {

  let index = 0;
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () => (index < chunks.length
          ? { value: chunks[index++], done: false }
          : { value: undefined, done: true }),
      }),
    },
    text: async () => "",
  };
}

describe("api.streamTranscribe", () => {
  it("renders incremental frames and returns the final one", async () => {
    const encoder = new TextEncoder();
    const response = streamingResponse([
      encoder.encode('{"text":"打","final":false}\n'),
      encoder.encode('{"text":"打开记事本","final":true}\n'),
    ]);
    vi.stubGlobal("fetch", vi.fn(async () => response));
    const frames: Array<{ text: string; final: boolean }> = [];
    const last = await api.streamTranscribe(new Blob(["x"]), new AbortController().signal, frame => frames.push(frame));
    expect(frames).toEqual([
      { text: "打", final: false },
      { text: "打开记事本", final: true },
    ]);
    expect(last).toEqual({ text: "打开记事本", final: true });
  });

  it("falls back to whole-body parsing when no reader is available", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true,
      status: 200,
      body: null,
      text: async () => '{"text":"完成","final":true}\n',
    })));
    const last = await api.streamTranscribe(new Blob(["x"]), new AbortController().signal);
    expect(last).toEqual({ text: "完成", final: true });
  });

  it("surfaces a stable error code when the engine is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: false,
      status: 503,
      body: null,
      text: async () => JSON.stringify({
        error: { code: "VOICE_ENGINE_UNAVAILABLE", message: "未安装引擎", details: {} },
      }),
    })));
    await expect(api.streamTranscribe(new Blob(["x"]), new AbortController().signal))
      .rejects.toMatchObject({ code: "VOICE_ENGINE_UNAVAILABLE" });
    await expect(api.streamTranscribe(new Blob(["x"]), new AbortController().signal))
      .rejects.toBeInstanceOf(ApiError);
  });
});