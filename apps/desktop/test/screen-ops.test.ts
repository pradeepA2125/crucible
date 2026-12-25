import { describe, expect, it, vi } from "vitest";
import { ScreenHelperError, type ScreenHelper } from "../src/screen/helper.js";
import { screenOps } from "../src/screen/ops.js";

function harness(answer: Record<string, unknown> | Error = { type: "done" }) {
  const request = vi.fn(async (_type: string, _args: Record<string, unknown>, _timeoutMs?: number) => {
    if (answer instanceof Error) throw answer;
    return answer;
  });
  const helper = vi.fn(() => ({ request }) as unknown as ScreenHelper);
  return { handle: screenOps(helper), request, helper };
}

describe("screen operations", () => {
  it("maps observe to the helper", async () => {
    // Passed on as it is, with the groups the helper left out of the elements.
    const result = { type: "observation", elements: [{ id: "e2", parent: "e1", group: "g1", dialog: true }],
      groups: [{ id: "g1", parent: "e1", frame: { x: 0, y: 0, width: 5, height: 6 } }] };
    const { handle, request } = harness(result);
    expect(await handle("screen.observe", { app: "Calendar" })).toEqual({ ok: true, result });
    expect(request).toHaveBeenCalledWith("observe", { app: "Calendar", maxElements: 800 });
    await handle("screen.observe", {});
    expect(request).toHaveBeenLastCalledWith("observe", { maxElements: 800 });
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

  it("passes hold on", async () => {
    const { handle, request } = harness();
    await handle("screen.point", { rect: { x: 0, y: 0, width: 5, height: 6 }, note: "", hold: true });
    expect(request).toHaveBeenCalledWith("point", { rect: { x: 0, y: 0, w: 5, h: 6 }, note: "", hold: true });
  });

  it("a guard refusal is a result, not an error", async () => {
    const { handle } = harness({ type: "acted", id: "s1", ok: false, reason: "paused", sentence: "You took over." });
    expect(await handle("screen.act", { observation: 3, action: "press", element: "e3" }))
      .toEqual({ ok: true, result: { ok: false, reason: "paused", sentence: "You took over." } });
  });

  it("maps each action to the helper, with time for a long text", async () => {
    const { handle, request } = harness({ type: "acted", id: "s1", ok: true });
    const actions = [
      { observation: 3, action: "press", element: "e3" },
      { observation: 3, action: "type", element: "e3", text: "Hi", replace: true },
      { observation: 3, action: "type", element: "e3", text: "Hi" },
      { observation: 3, action: "type", text: "10" },
      { observation: 3, action: "key", key: "cmd+return" },
      { observation: 3, action: "scroll", element: "e3", direction: "down" },
      { observation: 3, action: "open", app: "Slack" },
      { observation: 3, action: "window", state: "full_screen" },
    ];
    for (const action of actions) {
      expect(await handle("screen.act", action)).toEqual({ ok: true, result: { ok: true } });
      expect(request).toHaveBeenLastCalledWith("act", action, 60_000);
    }
  });

  it("types at most 4,000 characters, however they are encoded", async () => {
    const { handle, request } = harness({ type: "acted", ok: true });
    const type = { observation: 1, action: "type", element: "e1" };
    for (const text of ["a".repeat(4000), "😀".repeat(4000)])
      expect(await handle("screen.act", { ...type, text })).toMatchObject({ ok: true });
    expect(await handle("screen.act", { ...type, text: "a".repeat(4001) })).toMatchObject({ ok: false });
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("an app can be opened before any look", async () => {
    const { handle, request } = harness({ type: "acted", id: "s1", ok: true });
    await handle("screen.act", { action: "open", app: "Slack" });
    expect(request).toHaveBeenCalledWith("act", { action: "open", app: "Slack", observation: 0 }, 60_000);
  });

  it("unknown keys in screen.act are refused", async () => {
    const { handle, helper } = harness();
    const press = { observation: 3, action: "press", element: "e3" };
    for (const args of [{ ...press, approved: true }, { ...press, action: "drag" }, { action: "press", element: "e3" },
      { observation: 3, action: "press" }, { ...press, observation: 1.5 }, { observation: 3, action: "type", element: "e3" },
      { observation: 3, action: "scroll", element: "e3", direction: "sideways" }])
      expect(await handle("screen.act", args)).toEqual({ ok: false, error: "That screen request has arguments the app can't use." });
    expect(helper).not.toHaveBeenCalled();
  });

  it("drive takes a state, and there is no resume", async () => {
    const { handle, request } = harness();
    for (const state of ["on", "off"]) {
      await handle("screen.drive", { state });
      expect(request).toHaveBeenLastCalledWith("drive", { state });
    }
    expect(await handle("screen.resume", {})).toEqual({ ok: false, error: "Unknown screen operation." });
    expect(await handle("screen.drive", { on: true })).toMatchObject({ ok: false });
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

  it("passes a picture on, and nothing else that came with it", async () => {
    const request = vi.fn(async () => ({ type: "picture", id: "s1", png: "AQI=", width: 4, height: 3 }));
    const handle = screenOps(() => ({ request }) as unknown as ScreenHelper);
    expect(await handle("screen.picture", { observation: 3 })).toEqual({ ok: true, result: { png: "AQI=", width: 4, height: 3 } });
    expect(request).toHaveBeenCalledWith("picture", { observation: 3 });
    expect(await handle("screen.picture", {})).toMatchObject({ ok: false });
  });

  it("drags from one point to another", async () => {
    const request = vi.fn(async () => ({ ok: true }));
    const handle = screenOps(() => ({ request }) as unknown as ScreenHelper), drag = { action: "drag", observation: 3, x: 1, y: 2, toX: 3, toY: 4 };
    expect(await handle("screen.act", drag)).toEqual({ ok: true, result: { ok: true } });
    expect(await handle("screen.act", { ...drag, toX: undefined })).toMatchObject({ ok: false });
  });

  it("clicks at a point", async () => {
    const request = vi.fn(async () => ({ ok: true }));
    const handle = screenOps(() => ({ request }) as unknown as ScreenHelper), click = { action: "click", observation: 3, x: 10.5, y: 20 };
    expect(await handle("screen.act", click)).toEqual({ ok: true, result: { ok: true } });
    expect(await handle("screen.act", { ...click, x: "10" })).toMatchObject({ ok: false });
  });
});
