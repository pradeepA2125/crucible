import { randomUUID } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BrowserWindow } from "electron";
import { StripWindow, panelNative, type PanelNative } from "../src/strip-window.js";
import type { StripView } from "../src/screen/control.js";
import type { Rect } from "../src/screen/surface.js";

const MAIN: Rect = { x: 0, y: 25, width: 1440, height: 875 }, SECOND: Rect = { x: 1440, y: 0, width: 1920, height: 1080 };
const DRIVING: StripView = { state: "driving", title: "Crucible is driving", detail: "Writing in Slack", reason: null };
const IDLE: StripView = { state: "idle", title: "", detail: "", reason: null };
const PAUSED: StripView = { state: "paused", title: "Paused", detail: "You’re using the mouse or keyboard", reason: "user_input" };
const overlaps = (a: Rect, b: Rect) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

function fixture() {
  const made: Array<ReturnType<typeof native>> = [];
  function native() {
    const frame = { url: "app://app/screen.html" }, sent: any[] = [];
    const listeners: Record<string, () => void> = {};
    const state = { visible: false, bounds: undefined as Rect | undefined, destroyed: false, zoom: 1 };
    // As Electron does: a destroyed window throws on everything.
    const alive = () => { if (state.destroyed) throw new Error("Object has been destroyed"); };
    const panel: PanelNative = {
      contents: { id: 40 + made.length, mainFrame: frame, send: (_channel, value) => { alive(); sent.push(value); }, loadURL: vi.fn(async () => {}),
        zoomFactor: () => { alive(); return state.zoom; } },
      setBounds: rect => { alive(); state.bounds = rect; }, showInactive: () => { alive(); state.visible = true; },
      isVisible: () => state.visible, destroy: () => { state.destroyed = true; state.visible = false; },
      onGone: listener => { listeners.gone = listener; }, onHidden: listener => { listeners.hidden = listener; },
    };
    return { panel, frame, sent, state, listeners };
  }
  const control = { stop: vi.fn(async () => {}), resume: vi.fn(async () => {}) };
  const log = vi.fn();
  const window = new StripWindow({
    create: () => { const value = native(); made.push(value); return value.panel; },
    control: () => control, theme: () => ({ type: "themeChanged", host: "desktop" }), log,
    cursor: () => ({ x: 700, y: 400 }), workAreaAt: point => point.x >= 1440 ? SECOND : MAIN,
  });
  const latest = () => made.at(-1)!;
  const sequences = new Map<number, number>();
  const send = (payload: Record<string, unknown>, from?: { sender: { id: number }; senderFrame: { url: string } | null }) => {
    const id = latest().panel.contents.id, own = { sender: { id }, senderFrame: latest().frame };
    const sequence = (sequences.get(id) ?? 0) + 1; sequences.set(id, sequence);
    return window.handle(from ?? own, { ...window.bootstrap(own), requestId: randomUUID(), sequence, payload });
  };
  const last = (type: string) => latest().sent.map(value => value.payload).filter(payload => payload.type === type).at(-1);
  const paint = (width = 400, height = 38) => send({ type: "screen/painted", revision: last("screen/strip").revision, width, height });
  /** A strip that is on the screen. */
  const started = async (view = DRIVING, width = 400) => { window.status(view); await send({ type: "screen/ready" }); await paint(width); };
  return { window, made, control, log, latest, send, last, paint, started, bounds: () => latest().state.bounds! };
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("showing", () => {
  it("nothing is made until a task shows something, and the window goes when it ends", () => {
    const h = fixture();
    h.window.status(IDLE); expect(h.made).toHaveLength(0);
    h.window.status(DRIVING); expect(h.made).toHaveLength(1);
    h.window.status(IDLE); expect(h.latest().state.destroyed).toBe(true);
    expect(h.window.owns(h.latest().panel.contents.id)).toBe(false);
  });

  it("the window appears only once its content is painted, at the size of that content", async () => {
    const h = fixture();
    h.window.status(DRIVING); expect(h.latest().state.visible).toBe(false);
    await h.send({ type: "screen/ready" }); expect(h.latest().state.visible).toBe(false);
    await h.paint(420, 40);
    expect(h.latest().state).toMatchObject({ visible: true, bounds: { width: 420, height: 40 } });
  });

  it("it stays up and changes in place, and the same again changes nothing", async () => {
    const h = fixture(); await h.started();
    h.window.status({ ...DRIVING, detail: "Sending in Slack in 3…" });
    expect(h.last("screen/strip").strip.detail).toBe("Sending in Slack in 3…"); expect(h.latest().state.visible).toBe(true);
    await h.paint(460); expect(h.bounds().width).toBe(460);
    const sent = h.latest().sent.length;
    h.window.status({ ...DRIVING, detail: "Sending in Slack in 3…" }); expect(h.latest().sent).toHaveLength(sent);
  });

  it("the page's zoom counts", async () => {
    const h = fixture();
    h.window.status(DRIVING); h.latest().state.zoom = 1.5;
    await h.send({ type: "screen/ready" }); await h.paint(400, 40);
    expect(h.bounds()).toMatchObject({ width: 600, height: 60 });
  });

  it("hidden from outside it comes back while it is needed", async () => {
    const h = fixture(); await h.started();
    h.latest().state.visible = false; h.latest().listeners.hidden!(); vi.runOnlyPendingTimers();
    expect(h.latest().state.visible).toBe(true);
  });

  it("the theme follows the app", async () => {
    const h = fixture(); await h.started();
    await h.send({ type: "themeReady" }); expect(h.last("themeChanged")).toEqual({ type: "themeChanged", host: "desktop" });
    const sent = h.latest().sent.length; h.window.broadcastTheme(); expect(h.latest().sent).toHaveLength(sent + 1);
  });
});

describe("its buttons", () => {
  const SHORT = 380, LONG = 760;
  const views: Array<[string, StripView, number]> = [
    ["driving", DRIVING, SHORT], ["driving, long step", { ...DRIVING, detail: "long" }, LONG],
    ["paused", PAUSED, 452], ["password", { ...PAUSED, reason: "secure_input", detail: "password" }, 454],
  ];
  const stopAt = (rect: Rect) => ({ right: rect.x + rect.width, top: rect.y, height: rect.height });
  for (const [from, first, firstWidth] of views) for (const [to, second, secondWidth] of views) if (from !== to)
    it(`Stop stays where it is from ${from} to ${to}`, async () => {
      const h = fixture(); await h.started(first, firstWidth);
      const before = stopAt(h.bounds());
      h.window.status(second); await h.paint(secondWidth);
      expect(h.bounds().width).toBe(secondWidth); expect(stopAt(h.bounds())).toEqual(before);
      expect(h.bounds().x).toBeGreaterThanOrEqual(MAIN.x);
    });

  it("a strip that started short gets no more room than there is to its left", async () => {
    const h = fixture(); await h.started({ ...PAUSED, detail: "" }, 200);
    h.window.status(DRIVING);
    expect(h.last("screen/strip").max.width).toBeLessThanOrEqual(h.bounds().x + 200 - MAIN.x);
  });

  it("Continue counts only from 600 ms after the pause is on screen; Stop always", async () => {
    const h = fixture(); await h.started(DRIVING, SHORT); vi.advanceTimersByTime(5_000);
    const old = h.last("screen/strip").revision as number;
    h.window.status(PAUSED);
    const revision = h.last("screen/strip").revision as number;
    const resume = (of = revision) => h.send({ type: "screen/continue", revision: of });
    vi.advanceTimersByTime(1_000); await resume(); // not painted yet
    await h.paint(452); expect(h.last("screen/visible").revision).toBe(revision);
    await resume(); vi.advanceTimersByTime(599); await resume(); await resume(old);
    vi.advanceTimersByTime(1); await resume(old);
    expect(h.control.resume).not.toHaveBeenCalled();
    await resume(); expect(h.control.resume).toHaveBeenCalledOnce();
    h.window.status(DRIVING); await h.send({ type: "screen/stop" }); expect(h.control.stop).toHaveBeenCalledOnce();
  });

  it("a pause of the same width starts the wait as well", async () => {
    const h = fixture(); await h.started(DRIVING, 452); vi.advanceTimersByTime(5_000);
    h.window.status(PAUSED); await h.paint(452);
    await h.send({ type: "screen/continue", revision: h.last("screen/strip").revision });
    expect(h.control.resume).not.toHaveBeenCalled();
  });

  it("the second click of a double click on Stop lands on the strip, which stays 300 ms", async () => {
    const h = fixture(); await h.started();
    h.control.stop.mockImplementation(async () => { h.window.status(IDLE); });
    await h.send({ type: "screen/stop" }); expect(h.latest().state.visible).toBe(true);
    await h.send({ type: "screen/stop" }); expect(h.control.stop).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(300); expect(h.latest().state.destroyed).toBe(true);
  });

  it("nothing else can be asked for, and only by its own document's main frame", async () => {
    const h = fixture(); await h.started();
    for (const type of ["newChat", "screen/approve", "desktop/godModeSettingsChange"]) expect((await h.send({ type })).error).toBeTruthy();
    const id = h.latest().panel.contents.id;
    for (const senderFrame of [{ url: "app://app/screen.html" }, null])
      expect((await h.send({ type: "screen/stop" }, { sender: { id }, senderFrame })).error).toBeTruthy();
    h.latest().frame.url = "app://app/god-mode.html";
    expect(() => h.window.bootstrap({ sender: { id }, senderFrame: h.latest().frame })).toThrow();
    expect(h.control.stop).not.toHaveBeenCalled();
  });
});

describe("where", () => {
  const toolbar = { x: 700, y: 45, width: 30, height: 20 };

  it("it leaves a control before that is acted on", async () => {
    const h = fixture(); await h.started();
    expect(overlaps(h.bounds(), toolbar)).toBe(true);
    h.window.target(toolbar); expect(overlaps(h.bounds(), toolbar)).toBe(false);
  });

  it("it goes to the display that holds the control's centre", async () => {
    const h = fixture(); await h.started(); h.window.target({ x: 1430, y: 500, width: 100, height: 24 });
    expect(h.bounds().x).toBeGreaterThanOrEqual(1440);
  });

  it("it stays put while paused or within 600 ms of a pause, on its display too, and moves after", async () => {
    const h = fixture(); await h.started(DRIVING, 452); const top = h.bounds();
    h.window.status(PAUSED); await h.paint(452);
    h.window.target({ x: 1500, y: 500, width: 60, height: 24 }); expect(h.bounds()).toEqual(top);
    h.window.target(toolbar); expect(h.bounds()).toEqual(top);
    vi.advanceTimersByTime(300); h.window.status(DRIVING); await h.paint(452); expect(h.bounds()).toEqual(top);
    vi.advanceTimersByTime(299); expect(h.bounds()).toEqual(top);
    vi.advanceTimersByTime(1); expect(overlaps(h.bounds(), toolbar)).toBe(false); expect(h.bounds().x).toBe(top.x);
  });
});

describe("when the window fails", () => {
  it("one that dies ends the task before anything else, also when the log can't be written", async () => {
    const h = fixture(); await h.started();
    h.control.stop.mockImplementation(async () => { h.window.status(IDLE); });
    h.log.mockImplementation(() => { throw new Error("disk full"); });
    h.latest().state.destroyed = true;
    expect(() => h.latest().listeners.gone!()).not.toThrow();
    expect(h.control.stop).toHaveBeenCalledOnce();
    expect(h.control.stop.mock.invocationCallOrder[0]).toBeLessThan(h.log.mock.invocationCallOrder[0]!);
  });

  it("so does one that never paints", async () => {
    const h = fixture(); h.window.status(DRIVING); await h.send({ type: "screen/ready" });
    vi.advanceTimersByTime(5_000); expect(h.control.stop).toHaveBeenCalledOnce();
  });

  it("closing it at the end of a task doesn't", async () => {
    const h = fixture(); await h.started(); h.window.status(IDLE); h.latest().listeners.gone!();
    vi.advanceTimersByTime(10_000); expect(h.control.stop).not.toHaveBeenCalled();
  });

  it("Electron's own calls do nothing on a destroyed window", () => {
    const boom = () => { throw new Error("Object has been destroyed"); };
    let isDestroyed = false;
    const live = <T>(value: T) => () => isDestroyed ? boom() : value;
    const window = { webContents: { id: 1, mainFrame: {}, isDestroyed: () => isDestroyed, send: live(undefined), getZoomFactor: live(1), on: () => {} },
      isDestroyed: () => isDestroyed, setAlwaysOnTop: live(undefined), setVisibleOnAllWorkspaces: live(undefined), setBounds: live(undefined), invalidateShadow: live(undefined),
      showInactive: live(undefined), isVisible: live(true), destroy: live(undefined), on: () => {} };
    const native = panelNative(window as unknown as BrowserWindow);
    expect(native.isVisible()).toBe(true);
    isDestroyed = true;
    expect(() => { native.setBounds(MAIN); native.showInactive(); native.destroy(); native.contents.send("x", 1); }).not.toThrow();
    expect(native.isVisible()).toBe(false); expect(native.contents.zoomFactor()).toBe(1);
  });
});
