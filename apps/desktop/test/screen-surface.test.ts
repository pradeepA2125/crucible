import { describe, expect, it } from "vitest";
import { parsePayload } from "../src/contract.js";
import { overlaps, placeCard, placeStrip, type Rect } from "../src/screen/surface.js";

const DISPLAY: Rect = { x: 0, y: 25, width: 1440, height: 875 };
const STRIP: Rect = { x: 520, y: 37, width: 400, height: 38 };
const CARD = { width: 400, height: 260 };
const inside = (inner: Rect, outer: Rect) => inner.x >= outer.x && inner.y >= outer.y
  && inner.x + inner.width <= outer.x + outer.width && inner.y + inner.height <= outer.y + outer.height;
const place = (target: Rect | null, card = CARD, display = DISPLAY, strip = STRIP) => placeCard(target, card, [strip], display, strip);

describe("placeCard", () => {
  it("sits above the button with their right edges in line, as in the mockup", () => {
    const { rect, anchored } = place({ x: 1000, y: 700, width: 60, height: 24 });
    expect(anchored).toBe(true);
    expect(rect.x + rect.width).toBe(1060);
    expect(rect.y + rect.height).toBeLessThan(700);
  });

  const corners: Record<string, Rect> = {
    "top left": { x: 4, y: 30, width: 60, height: 24 }, "top right": { x: 1376, y: 30, width: 60, height: 24 },
    "bottom left": { x: 4, y: 870, width: 60, height: 24 }, "bottom right": { x: 1376, y: 870, width: 60, height: 24 },
    "under the strip": { x: 700, y: 45, width: 60, height: 24 }, "middle": { x: 700, y: 450, width: 60, height: 24 },
  };
  for (const [name, target] of Object.entries(corners)) {
    it(`a target at the ${name}: on the display, beside the target, off it and off the strip`, () => {
      const { rect, anchored } = place(target);
      expect(anchored).toBe(true);
      expect(inside(rect, DISPLAY)).toBe(true);
      expect(overlaps(rect, target)).toBe(false);
      expect(overlaps(rect, STRIP)).toBe(false);
    });
  }

  it("works on a display left of and above the main one", () => {
    const display = { x: -1920, y: -300, width: 1920, height: 1080 }, strip = { x: -1160, y: -288, width: 400, height: 38 };
    const target = { x: -1900, y: 740, width: 60, height: 24 };
    const { rect, anchored } = place(target, CARD, display, strip);
    expect(anchored).toBe(true);
    expect(inside(rect, display)).toBe(true);
  });

  it("goes under the strip without a target", () => {
    expect(place(null)).toEqual({ anchored: false, rect: { x: 520, y: 37 + 38 + 8, ...CARD } });
  });

  it("goes under the strip when nothing beside a huge target is free", () => {
    const target = { x: 10, y: 90, width: 1420, height: 800 };
    expect(place(target)).toEqual({ anchored: false, rect: { x: 520, y: 83, ...CARD } });
  });

  it("without room beside the target it still keeps off it when another place is free", () => {
    // A wide editor across the middle: neither above, beside nor below it is there room in line with it.
    const target = { x: 300, y: 90, width: 700, height: 800 };
    const { rect } = place(target);
    expect(overlaps(rect, target)).toBe(false);
    expect(inside(rect, DISPLAY)).toBe(true);
  });

  it("goes under a strip at the bottom by going above it", () => {
    const strip = { x: 520, y: 850, width: 400, height: 38 };
    const { rect } = place(null, CARD, DISPLAY, strip);
    expect(rect.y + rect.height).toBeLessThan(850);
    expect(inside(rect, DISPLAY)).toBe(true);
  });
});

describe("placeStrip", () => {
  const size = { width: 401, height: 38 };
  it("is centred under the menu bar, in whole points", () => {
    expect(placeStrip(size, DISPLAY, null, "top", null)).toEqual({ side: "top", rect: { x: 520, y: 37, ...size } });
  });
  it("moves to the bottom off a target, stays there while it can, and comes back when it must", () => {
    const toolbar = { x: 700, y: 60, width: 40, height: 24 }, low = { x: 700, y: 860, width: 40, height: 24 };
    const moved = placeStrip(size, DISPLAY, toolbar, "top", null);
    expect(moved.side).toBe("bottom");
    expect(overlaps(moved.rect, toolbar)).toBe(false);
    expect(placeStrip(size, DISPLAY, null, "bottom", null).side).toBe("bottom");
    expect(placeStrip(size, DISPLAY, low, "bottom", null).side).toBe("top");
  });
});

it("a strip with a right edge keeps it, on either side", () => {
  for (const side of ["top", "bottom"] as const) for (const width of [200, 452, 760])
    expect(placeStrip({ width, height: 38 }, DISPLAY, null, side, 921).rect.x + width).toBe(921);
});

describe("the documents' commands", () => {
  it("are strict", () => {
    for (const payload of [{ type: "screen/ready" }, { type: "screen/stop" }, { type: "screen/continue", revision: 1 }, { type: "screen/approve", revision: 1 },
      { type: "screen/reject", revision: 1 }, { type: "screen/change", revision: 1, text: "Shorter" }, { type: "screen/editing", revision: 1, open: true },
      { type: "screen/cancelCountdown", revision: 1 }, { type: "screen/approveNow", revision: 1 },
      { type: "screen/painted", revision: 1, width: 400, height: 260 }]) expect(parsePayload(payload).type).toBe(payload.type);
    expect(() => parsePayload({ type: "screen/approve" })).toThrow();
    expect(() => parsePayload({ type: "screen/approveNow" })).toThrow();
    expect(() => parsePayload({ type: "screen/approve", revision: 1, id: "other" })).toThrow();
    expect(() => parsePayload({ type: "screen/change", revision: 1, text: "   " })).toThrow();
    // The backend takes no longer text either.
    expect(parsePayload({ type: "screen/change", revision: 1, text: "x".repeat(2_000) }).type).toBe("screen/change");
    expect(() => parsePayload({ type: "screen/change", revision: 1, text: "x".repeat(2_001) })).toThrow();
    expect(() => parsePayload({ type: "screen/painted", revision: 1, width: 0, height: 9e9 })).toThrow();
  });
});
