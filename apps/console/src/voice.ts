const sampleRate = 16000;
const maxBytes = sampleRate * 2 * 30;
const voiceThreshold = 450;

/** One incremental transcription update from `POST /api/v1/voice/stream`.
 * `partial` frames are for live captions only; only `final` may fill a draft. */
export interface StreamFrame {
  text: string;
  final: boolean;
}

/** Parse a single NDJSON line into a frame; malformed lines are ignored. */
export function parseFrameLine(line: string): StreamFrame | null {
  const trimmed = line.trim();
  if (!trimmed) return null;
  try {
    const value = JSON.parse(trimmed) as { text?: unknown; final?: unknown };
    if (typeof value?.text === "string" && typeof value?.final === "boolean") {
      return { text: value.text, final: value.final };
    }
  } catch {
    /* ignore malformed lines */
  }
  return null;
}

/** Parse a whole NDJSON payload (used when a streaming response has no body reader). */
export function parseFrames(payload: string): StreamFrame[] {
  const frames: StreamFrame[] = [];
  for (const line of payload.split("\n")) {
    const frame = parseFrameLine(line);
    if (frame) frames.push(frame);
  }
  return frames;
}

interface MicrophoneOptions {
  deviceId?: string;
  /** Peak RMS over each 100 ms interval, scaled from -60 to 0 dBFS as 0 to 100. */
  onLevel?: (level: number) => void;
}

export function microphoneError(error: unknown) {
  const name = error instanceof Error || error instanceof DOMException ? error.name : "";
  switch (name) {
    case "NotAllowedError":
    case "SecurityError": return "麦克风权限未开启，请检查系统隐私设置并允许本次访问。";
    case "NotFoundError":
    case "OverconstrainedError": return "找不到所选麦克风，请重新连接或选择其他输入设备。";
    case "NotReadableError": return "麦克风可能已断开或被占用，请检查设备后重试。";
    case "NotSupportedError": return "当前环境不支持麦克风录音，请检查音频设备或更新应用。";
    default: return "无法启动麦克风，请检查输入设备和录音权限。";
  }
}

function rms(pcm: Int16Array) {
  let power = 0;
  for (const sample of pcm) power += sample * sample;
  return pcm.length ? Math.sqrt(power / pcm.length) : 0;
}

function scaleLevel(value: number) {
  return Math.max(0, Math.min(100, Math.round(100 + 100 / 3 * Math.log10(value / 32768))));
}

export const speechLevel = scaleLevel(voiceThreshold);

/** Abort also releases devices acquired after a pending permission prompt. */
export async function startRecording(signal: AbortSignal, onFailure: () => void, onFrame?: (data: ArrayBuffer) => void,
  { deviceId, onLevel }: MicrophoneOptions = {}) {
  signal.throwIfAborted();
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
    throw new DOMException("Audio input unavailable", "NotSupportedError");
  }
  const context = new AudioContext({ sampleRate });
  let stream: MediaStream | undefined;
  let track: MediaStreamTrack | undefined;
  let node: AudioWorkletNode | undefined;
  const frames: ArrayBuffer[] = [];
  let size = 0;
  let samples = 0, peak = 0;
  let released = false;
  function fail() {
    if (released) return;
    release();
    onFailure();
  }
  function release() {
    signal.removeEventListener("abort", release);
    track?.removeEventListener("ended", fail);
    // Permission can resolve after cancellation. Always stop a late stream.
    stream?.getTracks().forEach(track => track.stop());
    stream = undefined;
    if (released) return;
    released = true;
    if (node) {
      node.port.onmessage = null;
      node.onprocessorerror = null;
    }
    node?.port.close();
    node?.disconnect();
    if (context.state !== "closed") void context.close();
  }
  signal.addEventListener("abort", release, { once: true });
  try {
    if (context.sampleRate !== sampleRate || !context.audioWorklet) {
      throw new DOMException("Audio processing unavailable", "NotSupportedError");
    }
    await Promise.all([context.resume(), context.audioWorklet.addModule("/voice-pcm.js")]);
    signal.throwIfAborted();
    stream = await navigator.mediaDevices.getUserMedia({ audio: {
      channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true,
      ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
    } });
    signal.throwIfAborted();
    track = stream.getAudioTracks()[0];
    if (!track || track.readyState === "ended") throw new DOMException("Microphone disconnected", "NotReadableError");
    if (deviceId && track.getSettings().deviceId !== deviceId) {
      throw new DOMException("Input device changed", "OverconstrainedError");
    }
    track.addEventListener("ended", fail, { once: true });
    node = new AudioWorkletNode(context, "voice-pcm", {
      channelCount: 1, channelCountMode: "explicit", numberOfOutputs: 0,
    });
    node.onprocessorerror = fail;
    node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
      if (released) return;
      if (onLevel) {
        const pcm = new Int16Array(data);
        samples += pcm.length;
        peak = Math.max(peak, rms(pcm));
        if (samples >= sampleRate / 10) {
          onLevel(scaleLevel(peak));
          samples = peak = 0;
        }
      }
      if (onFrame) return onFrame(data);
      if (size + data.byteLength <= maxBytes) {
        frames.push(data);
        size += data.byteLength;
      }
    };
    context.createMediaStreamSource(stream).connect(node);
    return () => {
      release();
      return new Blob(frames, { type: "application/octet-stream" });
    };
  } catch (error) {
    release();
    throw error;
  }
}

/** Segment 16 kHz mono PCM locally. A short lead-in retains initial consonants.
 * While idle we keep only 200 ms. A single turn never exceeds the server's 30 s limit. */
export function createPhraseDetector(onStart: () => void, onPhrase: (audio: Blob) => void) {
  let frames: ArrayBuffer[] = [];
  let size = 0, voiced = 0, silence = 0;
  let speaking = false;
  function reset() {
    frames = [];
    size = voiced = silence = 0;
    speaking = false;
  }
  return {
    reset,
    push(data: ArrayBuffer) {
      const pcm = new Int16Array(data);
      if (!pcm.length) return;
      const loud = rms(pcm) >= voiceThreshold;
      if (loud) {
        voiced += pcm.length;
        silence = 0;
      } else {
        silence += pcm.length;
        if (!speaking && silence > sampleRate * 0.04) voiced = 0;
      }
      frames.push(data);
      size += data.byteLength;
      if (!speaking && voiced >= sampleRate * 0.12) {
        speaking = true;
        onStart();
      }
      if (!speaking) {
        while (size > sampleRate * 2 * 0.2) size -= frames.shift()!.byteLength;
      } else if (silence >= sampleRate * 0.64 || size >= maxBytes) {
        const audio = new Blob(frames, { type: "application/octet-stream" });
        reset();
        onPhrase(audio.slice(0, maxBytes, audio.type));
      }
    },
  };
}
