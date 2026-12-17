// Runs on the audio thread: turns microphone samples into the 16-bit PCM Transcribe expects.
const CHUNK = 4096; // about 85 ms at 48 kHz

class Pcm extends AudioWorkletProcessor {
  constructor({ processorOptions }) {
    super();
    this.step = processorOptions.step; // keep every step-th sample, for devices above 48 kHz
    this.skip = 0;
    this.chunk = new Int16Array(CHUNK);
    this.filled = 0;
    this.port.onmessage = () => { // "flush", when the candidate stops talking
      this.send();
      this.port.postMessage(null);
    };
  }

  send() {
    if (this.filled) this.port.postMessage(this.chunk.slice(0, this.filled));
    this.filled = 0;
  }

  process([input]) {
    for (const sample of input[0] ?? []) {
      if (this.skip++ % this.step) continue;
      this.chunk[this.filled++] = Math.max(-1, Math.min(1, sample)) * 0x7fff;
      if (this.filled === CHUNK) this.send();
    }
    return true;
  }
}

registerProcessor("pcm", Pcm);
