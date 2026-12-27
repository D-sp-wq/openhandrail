// The AudioContext resamples to 16 kHz. No output is connected to the speakers.
class VoicePCM extends AudioWorkletProcessor {
  process(inputs) {
    const samples = inputs[0][0];
    if (samples) {
      const buffer = new ArrayBuffer(samples.length * 2);
      const pcm = new DataView(buffer);
      for (let i = 0; i < samples.length; i++) {
        pcm.setInt16(i * 2, Math.max(-32768, Math.min(32767, Math.round(samples[i] * 32768))), true);
      }
      this.port.postMessage(buffer, [buffer]);
    }
    return true;
  }
}

registerProcessor("voice-pcm", VoicePCM);
