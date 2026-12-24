import { describe, expect, it } from "vitest";
import { parsePayload } from "../src/contract.js";
import { placeStrip, type Rect } from "../src/screen/surface.js";

const DISPLAY: Rect = { x: 0, y: 25, width: 1440, height: 875 };
const overlaps = (a: Rect, b: Rect) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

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

describe("the document's commands", () => {
  it("are strict", () => {
    for (const payload of [{ type: "screen/ready" }, { type: "screen/stop" }, { type: "screen/continue", revision: 1 },
      { type: "screen/painted", revision: 1, width: 400, height: 260 }]) expect(parsePayload(payload).type).toBe(payload.type);
    expect(() => parsePayload({ type: "screen/continue" })).toThrow();
    expect(() => parsePayload({ type: "screen/continue", revision: 1, id: "other" })).toThrow();
    expect(() => parsePayload({ type: "screen/approve", revision: 1 })).toThrow();
    expect(() => parsePayload({ type: "screen/painted", revision: 1, width: 0, height: 9e9 })).toThrow();
  });
});
