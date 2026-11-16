import { useEffect, useRef, type RefObject } from "react";
import { drawWave, stepAmplitude, type WaveHues, type WaveMode } from "./wave";

function readHues(): WaveHues {
  const style = getComputedStyle(document.documentElement);
  const hue = (name: string) => style.getPropertyValue(name).trim();
  return { blue: hue("--hue-blue"), violet: hue("--hue-violet"), ember: hue("--hue-ember") };
}

/** Draws the wave on `canvas` every frame. Under reduced motion it is drawn once, at rest,
 *  and again only when the canvas is resized or the theme changes. */
export function useWave(canvas: RefObject<HTMLCanvasElement | null>, layers: number, mode: WaveMode): void {
  const live = useRef(mode);
  live.current = mode;
  useEffect(() => {
    const element = canvas.current;
    const g = element?.getContext("2d");
    if (!element || !g) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let hues = readHues(), amp = 0.1, frame = 0;
    const paint = (ms: number) => {
      const dpr = window.devicePixelRatio || 1, w = element.clientWidth, h = element.clientHeight;
      if (element.width !== w * dpr || element.height !== h * dpr) { element.width = w * dpr; element.height = h * dpr; }
      amp = stepAmplitude(amp, live.current, ms);
      if (w && h && hues.blue) drawWave(g, { w, h, dpr }, hues, layers, amp, live.current, still ? 1 : ms / 1000);
    };
    const loop = (ms: number) => { paint(ms); frame = requestAnimationFrame(loop); };
    const once = () => { amp = 0.1; paint(0); };
    if (still) once(); else frame = requestAnimationFrame(loop);
    const theme = new MutationObserver(() => { hues = readHues(); if (still) once(); });
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-tone", "data-accent", "style"] });
    const resize = new ResizeObserver(() => { if (still) once(); });
    resize.observe(element);
    return () => { cancelAnimationFrame(frame); theme.disconnect(); resize.disconnect(); };
  }, [canvas, layers]);
}
