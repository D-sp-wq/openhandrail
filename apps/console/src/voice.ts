const sampleRate = 16000;
const maxBytes = sampleRate * 2 * 30;

/** Abort also releases devices acquired after a pending permission prompt. */
export async function startRecording(signal: AbortSignal, onFailure: () => void, onFrame?: (data: ArrayBuffer) => void) {
  signal.throwIfAborted();
  const context = new AudioContext({ sampleRate });
  let stream: MediaStream | undefined;
  let node: AudioWorkletNode | undefined;
  const frames: ArrayBuffer[] = [];
  let size = 0;
  let released = false;
  function release() {
    signal.removeEventListener("abort", release);
    // Permission can resolve after cancellation. Always stop a late stream.
    stream?.getTracks().forEach(track => track.stop());
    if (released) return;
    released = true;
    if (node) node.port.onmessage = null;
    node?.port.close();
    node?.disconnect();
    if (context.state !== "closed") void context.close();
  }
  signal.addEventListener("abort", release, { once: true });
  try {
    if (context.sampleRate !== sampleRate) throw new Error("Unsupported sample rate");
    await Promise.all([context.resume(), context.audioWorklet.addModule("/voice-pcm.js")]);
    signal.throwIfAborted();
    stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    signal.throwIfAborted();
    stream.getAudioTracks()[0].addEventListener("ended", onFailure, { once: true });
    node = new AudioWorkletNode(context, "voice-pcm", {
      channelCount: 1, channelCountMode: "explicit", numberOfOutputs: 0,
    });
    node.onprocessorerror = onFailure;
    node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
      if (released) return;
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
      let power = 0;
      for (const sample of pcm) power += sample * sample;
      const loud = power / pcm.length >= 450 ** 2;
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
