import { randomUUID } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ScreenWindows, type PanelKind, type PanelNative } from "../src/screen-windows.js";
import type { CardView, StripView } from "../src/screen/control.js";
import { overlaps, type Rect } from "../src/screen/surface.js";

const MAIN: Rect = { x: 0, y: 25, width: 1440, height: 875 }, SECOND: Rect = { x: 1440, y: 0, width: 1920, height: 1080 };
const DRIVING: StripView = { state: "driving", title: "Crucible is driving", detail: "Writing in Slack", reason: null };
const IDLE: StripView = { state: "idle", title: "", detail: "", reason: null };
const PAUSED: StripView = { state: "paused", title: "Paused", detail: "You’re using the mouse or keyboard", reason: "user_input" };
const target = { x: 1000, y: 700, width: 60, height: 24 };
const card = (over: Partial<CardView> = {}): CardView => ({ id: "card-1", kind: "send", title: "Send this message?", approve: "Send",
  reject: "Don't send", app: "Slack", facts: [["App", "Slack"]], content: ["See you at five"], rect: target, note: "", ...over });

function fixture() {
  const made: Array<ReturnType<typeof native>> = [];
  function native(kind: PanelKind) {
    const frame = { url: "app://app/screen.html" }, sent: any[] = [], did: string[] = [];
    const listeners: Record<string, () => void> = {};
    const state = { visible: false, bounds: undefined as Rect | undefined, focusable: false, destroyed: false, zoom: 1 };
    const panel: PanelNative = {
      contents: { id: 40 + made.length, mainFrame: frame, send: (_channel, value) => { sent.push(value); }, loadURL: vi.fn(async () => {}),
        zoomFactor: () => state.zoom },
      setBounds: rect => { state.bounds = rect; }, setFocusable: on => { state.focusable = on; did.push(`focusable ${on}`); },
      focus: () => { did.push("focus"); }, showInactive: () => { state.visible = true; did.push("show"); },
      hide: () => { state.visible = false; did.push("hide"); }, destroy: () => { state.destroyed = true; state.visible = false; },
      onGone: listener => { listeners.gone = listener; }, onHidden: listener => { listeners.hidden = listener; },
    };
    return { kind, panel, frame, sent, did, state, listeners };
  }
  const control = { stop: vi.fn(async () => {}), resume: vi.fn(async () => {}), decide: vi.fn(async () => {}) };
  const log = vi.fn();
  const windows = new ScreenWindows({
    create: kind => { const value = native(kind); made.push(value); return value.panel; },
    control: () => control, theme: () => ({ type: "themeChanged", host: "desktop" }), log,
    cursor: () => ({ x: 700, y: 400 }), workAreaAt: point => point.x >= 1440 ? SECOND : MAIN,
  });
  const latest = (kind: PanelKind) => made.filter(value => value.kind === kind).at(-1)!;
  const sequences = new Map<number, number>();
  const send = (kind: PanelKind, payload: Record<string, unknown>, from?: { sender: { id: number }; senderFrame: { url: string } | null }) => {
    const window = latest(kind), event = from ?? { sender: { id: window.panel.contents.id }, senderFrame: window.frame };
    const id = window.panel.contents.id, sequence = (sequences.get(id) ?? 0) + 1; sequences.set(id, sequence);
    const own = { sender: { id }, senderFrame: window.frame };
    return windows.handle(event, { ...windows.bootstrap(own), requestId: randomUUID(), sequence, payload });
  };
  const last = (kind: PanelKind, type: string) => latest(kind).sent.map(value => value.payload).filter(payload => payload.type === type).at(-1);
  const paint = (kind: PanelKind, size = kind === "strip" ? { width: 400, height: 38 } : { width: 400, height: 260 }) =>
    send(kind, { type: "screen/painted", revision: last(kind, `screen/${kind}`).revision, ...size });
  /** A card on screen that has been there long enough to be answered. */
  const showCard = async (view = card()) => {
    windows.status(DRIVING); windows.card(view);
    await send("strip", { type: "screen/ready" }); await send("card", { type: "screen/ready" });
    await paint("strip"); await paint("card"); vi.advanceTimersByTime(600);
    return last("card", "screen/card").revision as number;
  };
  return { windows, made, control, log, latest, send, last, paint, showCard };
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("showing", () => {
  it("nothing is made until a task shows something, and both windows go when it ends", async () => {
    const h = fixture();
    h.windows.status(IDLE); h.windows.card(null);
    expect(h.made).toHaveLength(0);
    h.windows.status(DRIVING); h.windows.card(null);
    expect(h.made.map(value => value.kind).sort()).toEqual(["card", "strip"]);
    h.windows.status(IDLE); h.windows.card(null);
    expect(h.made.every(value => value.state.destroyed)).toBe(true);
    expect(h.windows.owns(h.made[0]!.panel.contents.id)).toBe(false);
  });

  it("a window appears only once its own content is painted, at the size of that content", async () => {
    const h = fixture();
    h.windows.status(DRIVING); h.windows.card(card());
    expect(h.latest("card").state.visible).toBe(false);
    await h.send("card", { type: "screen/ready" });
    expect(h.latest("card").state.visible).toBe(false);
    await h.paint("card");
    expect(h.latest("card").state).toMatchObject({ visible: true, focusable: false, bounds: { width: 400, height: 260 } });
    expect(h.latest("card").did).not.toContain("focus");
  });

  it("a different card hides the old one at once, and paint of the old one doesn't show it", async () => {
    const h = fixture(), old = await h.showCard();
    h.windows.card(card({ id: "card-2", content: ["Other"] }));
    expect(h.latest("card").state.visible).toBe(false);
    await h.send("card", { type: "screen/painted", revision: old, width: 400, height: 260 });
    expect(h.latest("card").state.visible).toBe(false);
    await h.paint("card");
    expect(h.latest("card").state.visible).toBe(true);
  });

  it("the same card again changes nothing", async () => {
    const h = fixture(), view = card(); await h.showCard(view);
    const sent = h.latest("card").sent.length;
    h.windows.status(DRIVING); h.windows.card(view);
    expect(h.latest("card").sent).toHaveLength(sent);
    expect(h.latest("card").state.visible).toBe(true);
  });

  it("the strip stays up and changes in place", async () => {
    const h = fixture(); await h.showCard();
    h.windows.status(PAUSED);
    expect(h.latest("strip").state.visible).toBe(true);
    await h.paint("strip", { width: 460, height: 38 });
    expect(h.latest("strip").state.bounds!.width).toBe(460);
  });

  it("a card shown without a strip stays", async () => {
    const h = fixture();
    h.windows.status(IDLE); h.windows.card(card()); await h.send("card", { type: "screen/ready" }); await h.paint("card");
    h.windows.status(IDLE);
    expect(h.latest("card").state.visible).toBe(true);
  });

  it("the page's zoom counts", async () => {
    const h = fixture();
    h.windows.status(DRIVING); h.latest("strip").state.zoom = 1.5;
    await h.send("strip", { type: "screen/ready" }); await h.paint("strip", { width: 400, height: 40 });
    expect(h.latest("strip").state.bounds).toMatchObject({ width: 600, height: 60 });
  });

  it("a window that is hidden from outside comes back while it is needed", async () => {
    const h = fixture(); await h.showCard();
    const strip = h.latest("strip");
    strip.state.visible = false; strip.listeners.hidden!();
    vi.runOnlyPendingTimers();
    expect(strip.state.visible).toBe(true);
    h.windows.card(null); h.latest("card").listeners.hidden!(); vi.runOnlyPendingTimers();
    expect(h.latest("card").state.visible).toBe(false);
  });
});

describe("where", () => {
  it("the card and the strip keep off the target and off each other", async () => {
    const h = fixture(), low = { x: 700, y: 45, width: 60, height: 24 }; await h.showCard(card({ rect: low }));
    const strip = h.latest("strip").state.bounds!, shown = h.latest("card").state.bounds!;
    expect(overlaps(strip, low)).toBe(false); expect(overlaps(shown, low)).toBe(false); expect(overlaps(shown, strip)).toBe(false);
  });
  it("both go to the display that holds the target's centre", async () => {
    const h = fixture(); await h.showCard(card({ rect: { x: 1430, y: 500, width: 100, height: 24 } }));
    expect(h.latest("strip").state.bounds!.x).toBeGreaterThanOrEqual(1440);
    expect(h.latest("card").state.bounds!.x).toBeGreaterThanOrEqual(1440);
  });
  it("the strip leaves a control before it is acted on", async () => {
    const h = fixture();
    h.windows.status(DRIVING); await h.send("strip", { type: "screen/ready" }); await h.paint("strip");
    const toolbar = { x: 700, y: 45, width: 30, height: 20 };
    expect(overlaps(h.latest("strip").state.bounds!, toolbar)).toBe(true);
    h.windows.target(toolbar);
    expect(overlaps(h.latest("strip").state.bounds!, toolbar)).toBe(false);
  });
});

describe("answering", () => {
  it("approves the card on screen, by its id", async () => {
    const h = fixture(), revision = await h.showCard();
    expect(await h.send("card", { type: "screen/approve", revision })).toEqual({});
    expect(h.control.decide).toHaveBeenCalledExactlyOnceWith("card-1", "approve", undefined);
  });
  it("a click meant for the card before this one counts for neither", async () => {
    const h = fixture(), old = await h.showCard();
    h.windows.card(card({ id: "card-2" }));
    await h.send("card", { type: "screen/approve", revision: old });
    await h.paint("card"); vi.advanceTimersByTime(600);
    await h.send("card", { type: "screen/approve", revision: old });
    expect(h.control.decide).not.toHaveBeenCalled();
  });
  it("nothing counts in a card's first 600 ms, also after its size changed", async () => {
    const h = fixture(), revision = await h.showCard();
    await h.paint("card", { width: 400, height: 200 });
    vi.advanceTimersByTime(599); await h.send("card", { type: "screen/approve", revision });
    expect(h.control.decide).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1); await h.send("card", { type: "screen/reject", revision });
    expect(h.control.decide).toHaveBeenCalledExactlyOnceWith("card-1", "reject", undefined);
  });
  it("Change… takes the keyboard without a click elsewhere doing so, and Back gives it back", async () => {
    const h = fixture(), revision = await h.showCard(), window = h.latest("card");
    window.did.length = 0;
    await h.send("card", { type: "screen/editing", revision, open: true });
    expect(window.did).toEqual(["focusable true", "focus"]);
    window.did.length = 0;
    await h.send("card", { type: "screen/editing", revision, open: false });
    // Only a window that leaves the screen gives the keyboard back to the app in front.
    expect(window.did).toEqual(["focusable false", "hide", "show"]);
    vi.advanceTimersByTime(600);
    await h.send("card", { type: "screen/change", revision, text: "Say 5:30" });
    expect(h.control.decide).toHaveBeenCalledExactlyOnceWith("card-1", "change", "Say 5:30");
  });
  it("closing a card while it is being changed gives the keyboard back", async () => {
    const h = fixture(), revision = await h.showCard();
    await h.send("card", { type: "screen/editing", revision, open: true });
    h.windows.card(null);
    expect(h.latest("card").state).toMatchObject({ visible: false, focusable: false });
  });
  it("Stop and Continue belong to the strip, the decision to the card", async () => {
    const h = fixture(), revision = await h.showCard();
    expect((await h.send("strip", { type: "screen/approve", revision })).error).toBeTruthy();
    expect((await h.send("card", { type: "screen/continue" })).error).toBeTruthy();
    expect((await h.send("strip", { type: "newChat" })).error).toBeTruthy();
    expect(h.control.decide).not.toHaveBeenCalled(); expect(h.control.resume).not.toHaveBeenCalled();
    await h.send("strip", { type: "screen/continue" }); await h.send("strip", { type: "screen/stop" });
    expect(h.control.resume).toHaveBeenCalledOnce(); expect(h.control.stop).toHaveBeenCalledOnce();
  });
  it("listens only to its own document's main frame", async () => {
    const h = fixture(), revision = await h.showCard(), id = h.latest("card").panel.contents.id;
    for (const senderFrame of [{ url: "app://app/screen.html" }, null])
      expect((await h.send("card", { type: "screen/approve", revision }, { sender: { id }, senderFrame })).error).toBeTruthy();
    h.latest("card").frame.url = "app://app/god-mode.html";
    expect(() => h.windows.bootstrap({ sender: { id }, senderFrame: h.latest("card").frame })).toThrow();
    expect(h.control.decide).not.toHaveBeenCalled();
  });
});

describe("when a window fails", () => {
  it("a window that dies ends the task: nobody could stop or answer it", async () => {
    const h = fixture(); await h.showCard();
    h.latest("strip").listeners.gone!();
    expect(h.control.stop).toHaveBeenCalledOnce();
  });
  it("so does a card that never paints", async () => {
    const h = fixture();
    h.windows.status(DRIVING); await h.send("strip", { type: "screen/ready" }); await h.paint("strip");
    h.windows.card(card()); await h.send("card", { type: "screen/ready" });
    vi.advanceTimersByTime(5_000);
    expect(h.control.stop).toHaveBeenCalledOnce();
  });
  it("closing them at the end of a task doesn't", async () => {
    const h = fixture(); await h.showCard();
    h.windows.status(IDLE); h.windows.card(null);
    for (const window of h.made) window.listeners.gone!();
    vi.advanceTimersByTime(10_000);
    expect(h.control.stop).not.toHaveBeenCalled();
  });
});

it("the theme follows the app", async () => {
  const h = fixture(); await h.showCard();
  await h.send("card", { type: "themeReady" });
  expect(h.last("card", "themeChanged")).toEqual({ type: "themeChanged", host: "desktop" });
  h.windows.broadcastTheme();
  expect(h.last("strip", "themeChanged")).toBeTruthy();
});
