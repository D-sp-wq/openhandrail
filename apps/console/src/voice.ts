const sampleRate = 16000;
const maxBytes = sampleRate * 2 * 30;

/** Abort also releases devices acquired after a pending permission prompt. */
export async function startRecording(signal: AbortSignal, onFailure: () => void) {
  const context = new AudioContext({ sampleRate });
  let stream: MediaStream | undefined;
  let node: AudioWorkletNode | undefined;
  const frames: ArrayBuffer[] = [];
  let size = 0;
  function release() {
    signal.removeEventListener("abort", release);
    node?.port.close();
    node?.disconnect();
    stream?.getTracks().forEach(track => track.stop());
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
