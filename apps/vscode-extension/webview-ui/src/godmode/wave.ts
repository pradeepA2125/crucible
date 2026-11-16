/** The god mode wave, ported from the approved mockup's draw() and frame(). */
export type WaveMode = "you" | "crucible" | "thinking" | "idle" | "settle";

export const WAVE_TARGET: Record<WaveMode, number> = { you: 0.95, crucible: 0.6, thinking: 0.1, idle: 0.06, settle: 0.12 };
export interface WaveHues { blue: string; violet: string; ember: string }

/** One frame of the amplitude easing towards the mode's target, with the mode's wobble. */
export function stepAmplitude(amp: number, mode: WaveMode, ms: number): number {
  const target = WAVE_TARGET[mode];
  const wobble = mode === "you" ? 0.25 * Math.sin(ms / 90) * Math.sin(ms / 370) : 0.06 * Math.sin(ms / 400);
  return amp + ((target + wobble * target) - amp) * 0.09;
}

export function wavePoints(w: number, h: number, layer: number, _layers: number, amp: number, jitter: number, t: number): Array<[number, number]> {
  const points: Array<[number, number]> = [];
  const i = layer;
  for (let x = 0; x <= w; x += 3) {
    const u = x / w, win = Math.pow(Math.sin(Math.PI * u), 2.2);
    const y = Math.sin(u * (7 + i * 2.3) + t * (1.6 + i * 0.45) + i) * 0.55
      + Math.sin(u * (15 + i * 3.1) - t * (2.3 + i * 0.3)) * 0.3 * jitter
      + Math.sin(u * 31 + t * 3.7 + i * 2) * 0.15 * jitter;
    points.push([x, h / 2 + y * win * amp * h * 0.42]);
  }
  return points;
}

export function drawWave(g: CanvasRenderingContext2D, size: { w: number; h: number; dpr: number }, hues: WaveHues,
  layers: number, amp: number, mode: WaveMode, t: number): void {
  const { w, h, dpr } = size;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const gradient = g.createLinearGradient(w * 0.15, 0, w * 0.85, 0);
  gradient.addColorStop(0, hues.blue); gradient.addColorStop(0.5, hues.violet); gradient.addColorStop(1, hues.ember);
  g.strokeStyle = gradient;
  g.lineCap = "round";
  const jitter = mode === "you" ? 1 : 0.45;
  for (let i = 0; i < layers; i++) {
    const k = i / Math.max(1, layers - 1);
    g.globalAlpha = 0.9 - k * 0.62;
    g.lineWidth = (h > 60 ? 2.4 : 1.6) - k * 1.1;
    g.beginPath();
    for (const [x, y] of wavePoints(w, h, i, layers, amp, jitter, t)) { if (x) g.lineTo(x, y); else g.moveTo(x, y); }
    g.stroke();
  }
  g.globalAlpha = 1;
}
