/** Where the strip sits, and what its document can ask for. Without Electron. Coordinates are
 *  macOS' global ones (top-left of the main display), as the helper's and Electron's are. */
import { z } from "zod";
import type { Size } from "./messages.js";

export interface Point { x: number; y: number }
export interface Rect extends Point, Size {}
export type StripSide = "top" | "bottom";

export const STRIP_MAX_WIDTH = 760;
/** To the display's edges, and between the strip and what is under it. */
export const MARGIN = 8;
/** From the edge of the usable display, under the menu bar. */
const STRIP_INSET = 12;

const revision = z.number().int().nonnegative();
const length = z.number().int().positive().max(10_000);
/** Document to app. `revision` says which content was on screen. */
export const screenCommands: Record<string, z.ZodRawShape> = {
  "screen/ready": {},
  "screen/painted": { revision, width: length, height: length },
  "screen/stop": {}, "screen/continue": { revision },
};

function overlaps(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}
export function centre(rect: Rect): Point {
  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
}
const whole = (rect: Rect): Rect => ({ x: Math.round(rect.x), y: Math.round(rect.y), width: rect.width, height: rect.height });
const inset = (rect: Rect, by: number): Rect => ({ x: rect.x + by, y: rect.y + by, width: rect.width - 2 * by, height: rect.height - 2 * by });

/** At the top or the bottom of the display. It stays on its side unless that covers the target: a
 *  floating window over a control makes the helper refuse to click it. `right` is the edge to keep,
 *  because Stop sits there; without one the strip is centred. */
export function placeStrip(strip: Size, display: Rect, target: Rect | null, side: StripSide, right: number | null): { rect: Rect; side: StripSide } {
  const x = right === null ? display.x + (display.width - strip.width) / 2 : right - strip.width;
  const at = (where: StripSide): Rect => whole({ x,
    y: where === "top" ? display.y + STRIP_INSET : display.y + display.height - STRIP_INSET - strip.height, ...strip });
  const other = side === "top" ? "bottom" : "top";
  const isCovering = target !== null && overlaps(inset(at(side), -MARGIN), target);
  const chosen = isCovering && !overlaps(at(other), target) ? other : side;
  return { rect: at(chosen), side: chosen };
}
