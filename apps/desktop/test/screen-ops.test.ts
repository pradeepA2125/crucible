import { describe, expect, it, vi } from "vitest";
import { ScreenHelperError, type ScreenHelper } from "../src/screen/helper.js";
import { screenOps } from "../src/screen/ops.js";

function harness(answer: Record<string, unknown> | Error = { type: "done" }) {
  const request = vi.fn(async (_type: string, _args: Record<string, unknown>) => {
    if (answer instanceof Error) throw answer;
    return answer;
  });
  const helper = vi.fn(() => ({ request }) as unknown as ScreenHelper);
  return { handle: screenOps(helper), request, helper };
}

describe("screen operations", () => {
  it("maps observe to the helper", async () => {
    const result = { type: "observation", elements: [] };
    const { handle, request } = harness(result);
    expect(await handle("screen.observe", { app: "Calendar" })).toEqual({ ok: true, result });
    expect(request).toHaveBeenCalledWith("observe", { app: "Calendar", maxElements: 400 });
    await handle("screen.observe", {});
    expect(request).toHaveBeenLastCalledWith("observe", { maxElements: 400 });
  });

  it("passes the operations without arguments straight through", async () => {
    const { handle, request } = harness();
    for (const type of ["permissions", "apps", "clear"]) {
      expect(await handle(`screen.${type}`, {})).toEqual({ ok: true, result: { type: "done" } });
      expect(request).toHaveBeenLastCalledWith(type, {});
    }
  });

  it("converts point's frame to the helper's rect", async () => {
    const { handle, request } = harness();
    await handle("screen.point", { rect: { x: -10, y: 20, width: 120, height: 24 }, note: "Here" });
    expect(request).toHaveBeenCalledWith("point", { rect: { x: -10, y: 20, w: 120, h: 24 }, note: "Here" });
  });

  it("refuses bad arguments without asking the helper", async () => {
    const { handle, helper } = harness();
    const rect = { x: 0, y: 0, width: 10, height: 10 };
    const bad: Array<[string, Record<string, unknown>]> = [
      ["screen.point", { rect: { x: 0, y: 0, w: 10, h: 10 }, note: "Here" }],
      ["screen.point", { rect: { ...rect, width: 0 }, note: "Here" }],
      ["screen.point", { rect: { ...rect, x: "0" }, note: "Here" }],
      ["screen.point", { rect }],
      ["screen.observe", { app: 7 }],
      ["screen.observe", { maxElements: 5000 }],
      ["screen.apps", { app: "Calendar" }],
    ];
    for (const [op, args] of bad)
      expect(await handle(op, args)).toEqual({ ok: false, error: "That screen request has arguments the app can't use." });
    expect(helper).not.toHaveBeenCalled();
  });

  it("permission missing refuses with the guide sentence", async () => {
    const sentence = "Crucible needs Accessibility permission: System Settings, Privacy & Security, Accessibility.";
    const { handle } = harness(new ScreenHelperError(sentence));
    expect(await handle("screen.observe", {})).toEqual({ ok: false, error: sentence });
  });

  it("lets any other error through for the poller to log", async () => {
    const { handle } = harness(new TypeError("bug"));
    await expect(handle("screen.apps", {})).rejects.toThrow("bug");
  });

  it("no helper", async () => {
    expect(await screenOps(() => null)("screen.apps", {}))
      .toEqual({ ok: false, error: "Screen control isn't installed in this build." });
  });

  it("refuses an operation it does not know", async () => {
    const { handle, helper } = harness();
    for (const op of ["screen.click", "list_chats", "screen.toString"])
      expect(await handle(op, {})).toEqual({ ok: false, error: "Unknown screen operation." });
    expect(helper).not.toHaveBeenCalled();
  });
});
