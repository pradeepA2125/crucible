/** What the strip and the approval card show, and where they sit. Without Electron. Coordinates are
 *  macOS' global ones (top-left of the main display), as the helper's and Electron's are. */
import { z } from "zod";
import { MAX_CHANGE_CHARS, type Size } from "./messages.js";

export interface Point { x: number; y: number }
export interface Rect extends Point, Size {}
export type StripSide = "top" | "bottom";

export const STRIP_MAX_WIDTH = 760;
export const CARD_MAX: Size = { width: 400, height: 480 };
/** To the display's edges, and between the strip and what is under it. */
export const MARGIN = 8;
/** From the edge of the usable display, under the menu bar. */
const STRIP_INSET = 12;
/** From the card to the control, past the ring drawn around it. */
const CARD_GAP = 14;

const revision = z.number().int().nonnegative();
const length = z.number().int().positive().max(10_000);
/** Document to app. `revision` says which content was on screen. */
export const screenCommands: Record<string, z.ZodRawShape> = {
  "screen/ready": {},
  "screen/painted": { revision, width: length, height: length },
  "screen/stop": {}, "screen/continue": { revision },
  "screen/approve": { revision }, "screen/reject": { revision },
  "screen/change": { revision, text: z.string().max(MAX_CHANGE_CHARS).refine(text => !!text.trim()) },
  /** A spoken approval counts down: end it, or don't wait for it. */
  "screen/cancelCountdown": { revision }, "screen/approveNow": { revision },
  /** "Change…" is open and needs the keyboard, or no longer does. */
  "screen/editing": { revision, open: z.boolean() },
};

export function overlaps(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}
export function centre(rect: Rect): Point {
  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
}
function contains(outer: Rect, inner: Rect): boolean {
  return inner.x >= outer.x && inner.y >= outer.y
    && inner.x + inner.width <= outer.x + outer.width && inner.y + inner.height <= outer.y + outer.height;
}
const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(value, high));
const whole = (rect: Rect): Rect => ({ x: Math.round(rect.x), y: Math.round(rect.y), width: rect.width, height: rect.height });
const inset = (rect: Rect, by: number): Rect => ({ x: rect.x + by, y: rect.y + by, width: rect.width - 2 * by, height: rect.height - 2 * by });

/** Beside the control it asks about: above (right edges in line, then left edges), right, left,
 *  below. Without room there it goes next to the strip, and off the control if anything is free. */
export function placeCard(target: Rect | null, card: Size, avoid: Rect[], display: Rect, strip: Rect): { rect: Rect; anchored: boolean } {
  const room = inset(display, MARGIN);
  const right = room.x + room.width - card.width, bottom = room.y + room.height - card.height;
  const at = (x: number, y: number) => whole({ x, y, ...card });
  const isFree = (rect: Rect) => contains(room, rect) && !(target && overlaps(rect, target)) && !avoid.some(other => overlaps(rect, other));
  if (target) {
    const above = target.y - CARD_GAP - card.height, middle = clamp(centre(target).y - card.height / 2, room.y, bottom);
    const inLine = target.x + target.width - card.width;
    const beside = [at(inLine, above), at(target.x, above), at(target.x + target.width + CARD_GAP, middle),
      at(target.x - CARD_GAP - card.width, middle), at(clamp(inLine, room.x, right), target.y + target.height + CARD_GAP)].find(isFree);
    if (beside) return { rect: beside, anchored: true };
  }
  // A strip that had to go to the bottom has its room above it.
  const below = strip.y + strip.height + MARGIN;
  const next = below <= bottom ? below : strip.y - MARGIN - card.height;
  const underStrip = at(centre(strip).x - card.width / 2, next);
  const elsewhere = [underStrip, at(room.x, next), at(right, next), at(room.x, bottom), at(right, bottom)].find(isFree);
  return { rect: elsewhere ?? underStrip, anchored: false };
}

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
