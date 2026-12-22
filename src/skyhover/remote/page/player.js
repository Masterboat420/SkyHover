// Plays what the PC sends: its own sound (0) and SkyHover's voice (1), mixed. The PC's sound stays
// close to live: a little is kept in hand against gaps, and too much of it is skipped.
class Player extends AudioWorkletProcessor {
  constructor() {
    super();
    this.lines = [this.empty(0.12), this.empty(0.05)];
    this.duck = 1;
    this.port.onmessage = ({ data }) => {
      if (data === "hush") { this.lines[1] = this.empty(0.05); return; }
      const { what, rate, channels, samples } = data, line = this.lines[what];
      if (!line) return;
      line.parts.push({ rate, channels, samples, at: 0, frames: samples.length / channels });
      line.held += samples.length / channels / rate;
      if (what === 0 && line.held > 0.5) while (line.held > 0.16 && line.parts.length > 1) this.drop(line);
    };
  }
  empty(start) { return { parts: [], held: 0, playing: false, start }; }
  drop(line) { const p = line.parts.shift(); line.held = Math.max(0, line.held - (p.frames - p.at) / p.rate); }
  process(_, [out]) {
    const left = out[0], right = out[1] || out[0], n = left.length;
    left.fill(0); right.fill(0);
    this.lines.forEach((line, what) => {
      if (!line.playing && line.held >= line.start) line.playing = true;
      if (!line.playing) { line.wait = (line.wait || 0) + n; if (what === 1 && line.held > 0 && line.wait > sampleRate * 0.3) line.playing = true; return; }
      line.wait = 0;
      for (let i = 0; i < n; i++) {
        const p = line.parts[0];
        if (!p) { line.playing = false; line.held = 0; break; }
        const at = Math.floor(p.at), part = p.at - at, s = p.samples, c = p.channels;
        const next = Math.min(p.frames - 1, at + 1);
        const l = s[at * c] * (1 - part) + s[next * c] * part;
        const r = c > 1 ? s[at * c + 1] * (1 - part) + s[next * c + 1] * part : l;
        if (what === 0) this.duck += ((this.lines[1].playing ? 0.25 : 1) - this.duck) * 0.0004;
        const gain = what === 0 ? this.duck : 1;
        left[i] += l * gain;
        if (right !== left) right[i] += r * gain;
        p.at += p.rate / sampleRate;
        line.held -= 1 / sampleRate;
        if (p.at >= p.frames) line.parts.shift();
      }
    });
    return true;
  }
}
registerProcessor("player", Player);
