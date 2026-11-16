import { describe, expect, it, vi } from "vitest";
import { WAVE_TARGET, drawWave, stepAmplitude, wavePoints } from "./wave";

const HUES = { blue: "#6aa2f5", violet: "#a898f0", ember: "#f0995a" };

function context() {
  const stops: Array<[number, string]> = [];
  const moves: Array<[number, number]> = [], lines: Array<[number, number]> = [];
  const g = {
    setTransform: vi.fn(), clearRect: vi.fn(), beginPath: vi.fn(), stroke: vi.fn(),
    createLinearGradient: vi.fn(() => ({ addColorStop: (at: number, colour: string) => { stops.push([at, colour]); } })),
    moveTo: (x: number, y: number) => { moves.push([x, y]); }, lineTo: (x: number, y: number) => { lines.push([x, y]); },
    strokeStyle: "" as unknown, lineCap: "", globalAlpha: 1, lineWidth: 0,
  };
  return { g: g as unknown as CanvasRenderingContext2D, raw: g, stops, moves, lines };
}

describe("stepAmplitude", () => {
  it("eases towards the mode's target", () => {
    let amp = 0.1;
    for (let i = 0; i < 60; i++) amp = stepAmplitude(amp, "you", 0);
    expect(Math.abs(amp - WAVE_TARGET.you)).toBeLessThan(0.05);
  });
  it("moves 9% of the way each frame", () => {
    expect(stepAmplitude(0.1, "thinking", 0)).toBeCloseTo(0.1, 10);
    expect(stepAmplitude(0, "crucible", 0)).toBeCloseTo(0.6 * 0.09, 10);
  });
  it("wobbles more while you talk than while Crucible talks", () => {
    const ms = 1234;
    const you = 0.25 * Math.sin(ms / 90) * Math.sin(ms / 370), other = 0.06 * Math.sin(ms / 400);
    expect(stepAmplitude(0.95, "you", ms)).toBeCloseTo(0.95 + (0.95 + you * 0.95 - 0.95) * 0.09, 10);
    expect(stepAmplitude(0.6, "crucible", ms)).toBeCloseTo(0.6 + (0.6 + other * 0.6 - 0.6) * 0.09, 10);
  });
  it("uses the mockup's targets", () => {
    expect(WAVE_TARGET).toEqual({ you: 0.95, crucible: 0.6, thinking: 0.1, idle: 0.06, settle: 0.12 });
  });
});

describe("wavePoints", () => {
  it("pins both ends to the centre line and steps 3px", () => {
    const points = wavePoints(300, 190, 0, 5, 0.95, 1, 2.5);
    expect(points).toHaveLength(101);
    expect(points[0]).toEqual([0, 95]);
    expect(points[100]![0]).toBe(300);
    expect(points[100]![1]).toBeCloseTo(95, 6);
    expect(points[1]![0] - points[0]![0]).toBe(3);
  });
  it("follows the mockup's three-sine formula", () => {
    const w = 300, h = 190, i = 2, amp = 0.6, jitter = 0.45, t = 1.7, x = 150, u = x / w;
    const y = Math.sin(u * (7 + i * 2.3) + t * (1.6 + i * 0.45) + i) * 0.55
      + Math.sin(u * (15 + i * 3.1) - t * (2.3 + i * 0.3)) * 0.3 * jitter
      + Math.sin(u * 31 + t * 3.7 + i * 2) * 0.15 * jitter;
    const expected = h / 2 + y * Math.pow(Math.sin(Math.PI * u), 2.2) * amp * h * 0.42;
    expect(wavePoints(w, h, i, 5, amp, jitter, t)[50]![1]).toBeCloseTo(expected, 10);
  });
});

describe("drawWave", () => {
  it("strokes one path per layer with the three hues left to right", () => {
    const c = context();
    drawWave(c.g, { w: 300, h: 190, dpr: 2 }, HUES, 5, 0.6, "crucible", 1);
    expect(c.raw.setTransform).toHaveBeenCalledWith(2, 0, 0, 2, 0, 0);
    expect(c.raw.createLinearGradient).toHaveBeenCalledWith(45, 0, 255, 0);
    expect(c.stops).toEqual([[0, HUES.blue], [0.5, HUES.violet], [1, HUES.ember]]);
    expect(c.raw.stroke).toHaveBeenCalledTimes(5);
    expect(c.moves).toHaveLength(5);
    expect(c.lines).toHaveLength(5 * Math.floor(300 / 3));
    expect(c.raw.lineCap).toBe("round");
    expect(c.raw.globalAlpha).toBe(1);
  });
  it("jitters fully for you and at 0.45 for everything else", () => {
    const you = context(), other = context();
    drawWave(you.g, { w: 300, h: 190, dpr: 1 }, HUES, 1, 0.5, "you", 3);
    drawWave(other.g, { w: 300, h: 190, dpr: 1 }, HUES, 1, 0.5, "thinking", 3);
    expect(you.lines[49]![1]).toBeCloseTo(wavePoints(300, 190, 0, 1, 0.5, 1, 3)[50]![1], 10);
    expect(other.lines[49]![1]).toBeCloseTo(wavePoints(300, 190, 0, 1, 0.5, 0.45, 3)[50]![1], 10);
  });
  it("draws thinner lines on a small canvas", () => {
    const tall = context(), small = context();
    drawWave(tall.g, { w: 300, h: 190, dpr: 1 }, HUES, 1, 0.5, "idle", 1);
    drawWave(small.g, { w: 92, h: 34, dpr: 1 }, HUES, 1, 0.5, "idle", 1);
    expect(tall.raw.lineWidth).toBeCloseTo(2.4, 10);
    expect(small.raw.lineWidth).toBeCloseTo(1.6, 10);
  });
});
