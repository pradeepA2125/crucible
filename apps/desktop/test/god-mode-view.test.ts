import { describe, expect, it, vi } from "vitest";
import { randomUUID } from "node:crypto";
import { GodModeView, godModeBounds, type OverlayNative } from "../src/god-mode-view.js";
import { parsePayload } from "../src/contract.js";

const WINDOW = { width: 1280, height: 800 };
const FRAME = { main: { x: 260, y: 0, width: 1020, height: 800 }, composerTop: 690 };
const PROJECT = "a".repeat(64);

function fixture(command = vi.fn(async (_type: string, _payload: Record<string, unknown>) => {})) {
  const views: Array<OverlayNative & { frame: { url: string }; sent: any[]; bounds: unknown[] }> = [];
  const attached: unknown[] = [];
  const create = vi.fn(() => {
    const frame = { url: "app://app/god-mode.html" }, sent: any[] = [], bounds: unknown[] = [];
    const view = { frame, sent, bounds,
      webContents: { id: 20 + views.length, mainFrame: frame, send: (_channel: string, value: unknown) => { sent.push(value); },
        focus: vi.fn(), loadURL: vi.fn(async () => {}), close: vi.fn() },
      setBounds: (rect: unknown) => { bounds.push(rect); }, setBackgroundColor: vi.fn() };
    views.push(view);
    return view;
  });
  const view = new GodModeView({ create, attach: v => { attached.push(v); }, detach: v => { attached.splice(attached.indexOf(v), 1); },
    theme: () => ({ type: "themeChanged", host: "desktop" }), command });
  view.frame(FRAME, WINDOW);
  const event = () => ({ sender: { id: views.at(-1)!.webContents.id }, senderFrame: views.at(-1)!.frame });
  let sequence = 0;
  const send = (payload: unknown, from = event()) => view.handle(from, { ...view.bootstrap(from), requestId: randomUUID(), sequence: ++sequence, payload });
  return { view, views, attached, create, command, event, send };
}

describe("godModeBounds", () => {
  it("the stage covers the main area", () => {
    expect(godModeBounds("stage", FRAME, WINDOW)).toEqual(FRAME.main);
  });
  it("the bar is centred on the main area, 16px above the composer", () => {
    expect(godModeBounds("bar", FRAME, WINDOW)).toEqual({ x: 260 + (1020 - 560) / 2, y: 690 - 16 - 54, width: 560, height: 54 });
  });
  it("the bar is 84% of a narrow main area", () => {
    const frame = { main: { x: 0, y: 0, width: 500, height: 600 }, composerTop: 500 };
    expect(godModeBounds("bar", frame, { width: 500, height: 600 })).toEqual({ x: 40, y: 430, width: 420, height: 54 });
  });
  it("the bar takes no space while a menu or dialog is open in the main window; the stage is unchanged", () => {
    expect(godModeBounds("bar", { ...FRAME, floating: true }, WINDOW)).toEqual({ x: 0, y: 0, width: 0, height: 0 });
    expect(godModeBounds("stage", { ...FRAME, floating: true }, WINDOW)).toEqual(FRAME.main);
  });
  it("without a composer the bar sits 104px above the bottom, as drawn", () => {
    expect(godModeBounds("bar", { ...FRAME, composerTop: null }, WINDOW).y).toBe(800 - 104 - 54);
  });
  it("never leaves the window", () => {
    const stage = godModeBounds("stage", { main: { x: 900, y: 0, width: 1020, height: 900 }, composerTop: null }, WINDOW);
    expect(stage.x + stage.width).toBeLessThanOrEqual(1280);
    expect(stage.y + stage.height).toBeLessThanOrEqual(800);
    const bar = godModeBounds("bar", { main: { x: 0, y: 0, width: 1280, height: 800 }, composerTop: 20 }, WINDOW);
    expect(bar.y).toBeGreaterThanOrEqual(0);
  });
});

describe("GodModeView", () => {
  it("creates the overlay once, transparent, over the main area, and focuses it", async () => {
    const h = fixture();
    expect(h.view.mode()).toBe("off");
    await h.view.show("stage");
    expect(h.create).toHaveBeenCalledOnce();
    const native = h.views[0]!;
    expect(native.webContents.loadURL).toHaveBeenCalledWith("app://app/god-mode.html");
    expect(native.setBackgroundColor).toHaveBeenCalledWith("#00000000");
    expect(h.attached).toEqual([native]);
    expect(native.bounds.at(-1)).toEqual(FRAME.main);
    expect(native.webContents.focus).toHaveBeenCalled();
    expect(h.view.mode()).toBe("stage");
    expect(h.view.owns(native.webContents.id)).toBe(true);
    expect(h.view.contentsId()).toBe(native.webContents.id);
  });

  it("the bar only moves the same view, and follows new frames", async () => {
    const h = fixture();
    await h.view.show("stage");
    await h.view.show("bar");
    expect(h.create).toHaveBeenCalledOnce();
    expect(h.views[0]!.webContents.loadURL).toHaveBeenCalledOnce();
    expect(h.views[0]!.bounds.at(-1)).toEqual(godModeBounds("bar", FRAME, WINDOW));
    const moved = { ...FRAME, composerTop: 600 };
    h.view.frame(moved, WINDOW);
    expect(h.views[0]!.bounds.at(-1)).toEqual(godModeBounds("bar", moved, WINDOW));
  });

  it("hiding detaches and closes it; showing again starts fresh", async () => {
    const h = fixture();
    await h.view.show("stage");
    h.view.hide();
    expect(h.attached).toEqual([]);
    expect(h.views[0]!.webContents.close).toHaveBeenCalledOnce();
    expect(h.view.mode()).toBe("off");
    expect(h.view.owns(20)).toBe(false);
    await h.view.show("stage");
    expect(h.create).toHaveBeenCalledTimes(2);
  });

  it("takes commands only from its own document's main frame", async () => {
    const h = fixture();
    await h.view.show("stage");
    const stranger = { sender: { id: h.views[0]!.webContents.id }, senderFrame: { url: "app://app/god-mode.html" } };
    expect(() => h.view.bootstrap(stranger)).toThrow("Untrusted");
    const context = h.view.bootstrap(h.event());
    h.views[0]!.frame.url = "app://app/desktop-app.html";
    expect(() => h.view.bootstrap(h.event())).toThrow("This document only controls God mode.");
    const refused = await h.view.handle(h.event(), { ...context, requestId: randomUUID(), sequence: 1, payload: { type: "godMode/leave" } });
    expect(refused.error).toBe("This document only controls God mode.");
    expect(h.command).not.toHaveBeenCalled();
  });

  it("forwards the eight god mode commands and nothing else", async () => {
    const h = fixture();
    await h.view.show("stage");
    const commands: Array<Record<string, unknown>> = [
      { type: "godMode/ready" }, { type: "godMode/expand" }, { type: "godMode/leave" }, { type: "godMode/openProjectPicker" },
      { type: "godMode/openTile", projectId: PROJECT }, { type: "godMode/history", before: null },
      { type: "godMode/type", requestId: "r1", text: "status" }, { type: "godMode/quiet", quiet: true },
    ];
    for (const payload of commands) expect(await h.send(payload)).toEqual({});
    expect(h.command.mock.calls.map(call => call[0])).toEqual(commands.map(command => command.type));
    expect(h.command.mock.calls[4]![1]).toMatchObject({ projectId: PROJECT });
    expect((await h.send({ type: "newChat" })).error).toBe("This document only controls God mode.");
    expect((await h.send({ type: "desktop/selectProject", projectId: PROJECT })).error).toBe("This document only controls God mode.");
    expect((await h.send({ type: "godMode/openSettings" })).error).toBe("Unsupported desktop command.");
    expect(h.command).toHaveBeenCalledTimes(8);
  });

  it("answers themeReady with the theme", async () => {
    const h = fixture();
    await h.view.show("stage");
    await h.send({ type: "themeReady" });
    expect(h.views[0]!.sent.at(-1).payload).toEqual({ type: "themeChanged", host: "desktop" });
  });

  it("a command that fails answers with its sentence and leaves the stage up", async () => {
    const h = fixture(vi.fn(async (type: string) => { if (type === "godMode/openTile") throw new Error("Project folder is missing or its identity changed."); }));
    await h.view.show("stage");
    const result = await h.send({ type: "godMode/openTile", projectId: PROJECT });
    expect(result.error).toBe("Project folder is missing or its identity changed.");
    expect(h.view.mode()).toBe("stage");
  });

  it("the main window may send its frame and ask to enter", () => {
    expect(parsePayload({ type: "desktop/godModeEnter" }).type).toBe("desktop/godModeEnter");
    expect(parsePayload({ type: "desktop/godModeFrame", main: FRAME.main, composerTop: null }).type).toBe("desktop/godModeFrame");
    expect(parsePayload({ type: "desktop/godModeFrame", main: FRAME.main, composerTop: null, floating: true }).type).toBe("desktop/godModeFrame");
    expect(() => parsePayload({ type: "desktop/godModeFrame", main: FRAME.main, composerTop: null, floating: "yes" })).toThrow();
    expect(() => parsePayload({ type: "desktop/godModeFrame", main: { ...FRAME.main, x: -1 }, composerTop: null })).toThrow();
    expect(() => parsePayload({ type: "godMode/type", requestId: "r", text: "" })).toThrow();
  });
});
