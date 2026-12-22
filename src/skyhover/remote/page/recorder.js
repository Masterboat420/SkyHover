// Microphone sound as 16 kHz mono, in small pieces.
class Recorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.at = 0;
    this.sum = 0;
    this.count = 0;
    this.out = [];
  }
  process(inputs) {
    const sound = inputs[0][0];
    if (!sound) return true;
    const step = sampleRate / 16000;
    for (const value of sound) {
      this.sum += value;
      this.count++;
      this.at++;
      if (this.at >= step) {
        this.at -= step;
        const mean = this.sum / this.count;
        this.out.push(Math.max(-32768, Math.min(32767, Math.round(mean * 32767))));
        this.sum = this.count = 0;
      }
    }
    if (this.out.length >= 1600) {
      const piece = new Int16Array(this.out);
      this.out = [];
      this.port.postMessage(piece.buffer, [piece.buffer]);
    }
    return true;
  }
}
registerProcessor("recorder", Recorder);
