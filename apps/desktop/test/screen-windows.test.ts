import { randomUUID } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BrowserWindow } from "electron";
import { ScreenWindows, panelNative, type PanelKind, type PanelNative } from "../src/screen-windows.js";
import { ScreenControl, type CardView, type StripView } from "../src/screen/control.js";
import { overlaps, type Rect } from "../src/screen/surface.js";

const MAIN: Rect = { x: 0, y: 25, width: 1440, height: 875 }, SECOND: Rect = { x: 1440, y: 0, width: 1920, height: 1080 };
const DRIVING: StripView = { state: "driving", title: "Crucible is driving", detail: "Writing in Slack", reason: null };
const IDLE: StripView = { state: "idle", title: "", detail: "", reason: null };
const PAUSED: StripView = { state: "paused", title: "Paused", detail: "You’re using the mouse or keyboard", reason: "user_input" };
const target = { x: 1000, y: 700, width: 60, height: 24 };
const card = (over: Partial<CardView> = {}): CardView => ({ id: "card-1", kind: "send", title: "Send this message?", approve: "Send",
  reject: "Don't send", app: "Slack", facts: [["App", "Slack"]], content: ["See you at five"], rect: target, note: "", needs_click: false, ...over });

function fixture() {
  const made: Array<ReturnType<typeof native>> = [];
  function native(kind: PanelKind) {
    const frame = { url: "app://app/screen.html" }, sent: any[] = [], did: string[] = [];
    const listeners: Record<string, () => void> = {};
    const state = { visible: false, bounds: undefined as Rect | undefined, focusable: false, destroyed: false, zoom: 1 };
    // As Electron does: a destroyed window throws on everything.
    const alive = () => { if (state.destroyed) throw new Error("Object has been destroyed"); };
    const panel: PanelNative = {
      contents: { id: 40 + made.length, mainFrame: frame, send: (_channel, value) => { alive(); sent.push(value); }, loadURL: vi.fn(async () => {}),
        zoomFactor: () => { alive(); return state.zoom; } },
      setBounds: rect => { alive(); state.bounds = rect; }, setFocusable: on => { alive(); state.focusable = on; did.push(`focusable ${on}`); },
      focus: () => { alive(); did.push("focus"); }, showInactive: () => { alive(); state.visible = true; did.push("show"); },
      isVisible: () => state.visible, hide: () => { alive(); state.visible = false; did.push("hide"); }, destroy: () => { state.destroyed = true; state.visible = false; },
      onGone: listener => { listeners.gone = listener; }, onHidden: listener => { listeners.hidden = listener; },
    };
    return { kind, panel, frame, sent, did, state, listeners };
  }
  const control = { stop: vi.fn(async () => {}), resume: vi.fn(async () => {}), decide: vi.fn(async () => {}),
    approveNow: vi.fn(async () => {}), cancelCountdown: vi.fn(), countdownPainted: vi.fn() };
  const wiring: { control: typeof control | ScreenControl } = { control };
  const log = vi.fn();
  const windows = new ScreenWindows({
    create: kind => { const value = native(kind); made.push(value); return value.panel; },
    control: () => wiring.control, theme: () => ({ type: "themeChanged", host: "desktop" }), log,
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
  return { windows, made, control, wiring, log, latest, send, last, paint, showCard };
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

it("a card hidden from outside comes back with its buttons waiting again", async () => {
  const h = fixture(), revision = await h.showCard(), window = h.latest("card");
  vi.advanceTimersByTime(5_000);
  window.state.visible = false; window.listeners.hidden!();
  vi.advanceTimersByTime(250);
  expect(window.state.visible).toBe(true);
  expect(h.last("card", "screen/visible").revision).toBe(revision);
  vi.advanceTimersByTime(599); await h.send("card", { type: "screen/approve", revision });
  expect(h.control.decide).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1); await h.send("card", { type: "screen/approve", revision });
  expect(h.control.decide).toHaveBeenCalledOnce();
});

describe("the strip's buttons", () => {
  const SHORT = 380, LONG = 760;
  const views: Array<[string, StripView, number]> = [
    ["driving", DRIVING, SHORT], ["driving, long step", { ...DRIVING, detail: "long" }, LONG],
    ["waiting", { ...DRIVING, state: "waiting" }, 383], ["waiting, long step", { ...DRIVING, state: "waiting", detail: "long" }, LONG],
    ["paused", PAUSED, 452], ["password", { ...PAUSED, reason: "secure_input", detail: "password" }, 454],
  ];
  const started = async (view: StripView, width: number) => {
    const h = fixture();
    h.windows.status(view); await h.send("strip", { type: "screen/ready" }); await h.paint("strip", { width, height: 38 });
    return h;
  };
  const stopAt = (rect: Rect) => ({ right: rect.x + rect.width, top: rect.y, height: rect.height });
  for (const [from, first, firstWidth] of views) for (const [to, second, secondWidth] of views) if (from !== to)
    it(`Stop stays where it is from ${from} to ${to}`, async () => {
      const h = await started(first, firstWidth), strip = h.latest("strip"), before = stopAt(strip.state.bounds!);
      h.windows.status(second); await h.paint("strip", { width: secondWidth, height: 38 });
      expect(strip.state.bounds!.width).toBe(secondWidth);
      expect(stopAt(strip.state.bounds!)).toEqual(before);
      expect(strip.state.bounds!.x).toBeGreaterThanOrEqual(MAIN.x);
    });

  it("a strip that started short gets no more room than there is to its left", async () => {
    const h = fixture();
    h.windows.status({ ...PAUSED, detail: "" }); await h.send("strip", { type: "screen/ready" }); await h.paint("strip", { width: 200, height: 38 });
    h.windows.status(DRIVING);
    expect(h.last("strip", "screen/strip").max.width).toBeLessThanOrEqual(h.latest("strip").state.bounds!.x + 200 - MAIN.x);
  });

  it("Continue counts only from 600 ms after the pause is on screen; Stop always", async () => {
    const h = await started(DRIVING, SHORT); vi.advanceTimersByTime(5_000);
    const old = h.last("strip", "screen/strip").revision as number;
    h.windows.status(PAUSED);
    const revision = h.last("strip", "screen/strip").revision as number;
    vi.advanceTimersByTime(1_000);
    await h.send("strip", { type: "screen/continue", revision }); // not painted yet
    await h.paint("strip", { width: 452, height: 38 });
    expect(h.last("strip", "screen/visible").revision).toBe(revision);
    await h.send("strip", { type: "screen/continue", revision }); vi.advanceTimersByTime(599);
    await h.send("strip", { type: "screen/continue", revision });
    await h.send("strip", { type: "screen/continue", revision: old });
    expect(h.control.resume).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    await h.send("strip", { type: "screen/continue", revision: old });
    expect(h.control.resume).not.toHaveBeenCalled();
    await h.send("strip", { type: "screen/continue", revision });
    expect(h.control.resume).toHaveBeenCalledOnce();
    h.windows.status(DRIVING); await h.send("strip", { type: "screen/stop" });
    expect(h.control.stop).toHaveBeenCalledOnce();
  });

  it("a pause of the same width starts the wait as well", async () => {
    const h = await started(DRIVING, 452); vi.advanceTimersByTime(5_000);
    h.windows.status(PAUSED); await h.paint("strip", { width: 452, height: 38 });
    await h.send("strip", { type: "screen/continue", revision: h.last("strip", "screen/strip").revision });
    expect(h.control.resume).not.toHaveBeenCalled();
  });

  it("the strip doesn't leave a control while paused or within 600 ms of a pause, and does after", async () => {
    const h = await started(DRIVING, 452), strip = h.latest("strip"), top = strip.state.bounds!, below = { x: 700, y: 45, width: 30, height: 20 };
    h.windows.status(PAUSED); await h.paint("strip", { width: 452, height: 38 });
    h.windows.target(below);
    expect(strip.state.bounds).toEqual(top);
    vi.advanceTimersByTime(300); h.windows.status(DRIVING); await h.paint("strip", { width: 452, height: 38 });
    expect(strip.state.bounds).toEqual(top);
    vi.advanceTimersByTime(299); expect(strip.state.bounds).toEqual(top);
    vi.advanceTimersByTime(1);
    expect(overlaps(strip.state.bounds!, below)).toBe(false);
    expect(strip.state.bounds!.x).toBe(top.x);
  });

  it("nor does it change displays then", async () => {
    const h = await started(PAUSED, 452), before = h.latest("strip").state.bounds;
    h.windows.card(card({ rect: { x: 1500, y: 500, width: 60, height: 24 } }));
    await h.send("card", { type: "screen/ready" }); await h.paint("card");
    expect(h.latest("strip").state.bounds).toEqual(before);
    expect(h.latest("card").state.bounds!.x).toBeGreaterThanOrEqual(1440);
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
    expect((await h.send("card", { type: "screen/continue", revision })).error).toBeTruthy();
    expect((await h.send("strip", { type: "newChat" })).error).toBeTruthy();
    expect(h.control.decide).not.toHaveBeenCalled(); expect(h.control.resume).not.toHaveBeenCalled();
    h.windows.status(PAUSED); await h.paint("strip"); vi.advanceTimersByTime(600);
    await h.send("strip", { type: "screen/continue", revision: h.last("strip", "screen/strip").revision }); await h.send("strip", { type: "screen/stop" });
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

describe("a countdown", () => {
  const counting = (left: 3 | 2 | 1) => ({ left, phrase: "go for it", doing: "Sending" });
  const strip = (left: number): StripView => ({ state: "waiting", title: `Sending in ${left}`, detail: "You said “go for it”", reason: null });
  /** On screen in both windows, past the guard. */
  const started = async () => {
    const h = fixture(), view = card(), before = await h.showCard(view);
    h.windows.status(strip(3), counting(3)); h.windows.card(view, counting(3), true);
    return { ...h, view, before, paintBoth: async () => { await h.paint("strip"); await h.paint("card"); vi.advanceTimersByTime(600); },
      revision: (kind: PanelKind) => h.last(kind, `screen/${kind}`).revision as number };
  };

  it("goes to both windows and changes the card in place, so no click falls through it", async () => {
    const h = await started();
    expect(h.last("card", "screen/card")).toMatchObject({ countdown: counting(3), voice: true, card: { id: "card-1" } });
    expect(h.last("strip", "screen/strip")).toMatchObject({ countdown: counting(3), strip: { title: "Sending in 3" } });
    expect(h.latest("card").state.visible).toBe(true);
    // A click on the buttons that were there before counts for nothing.
    await h.send("card", { type: "screen/approve", revision: h.before }); await h.paint("card");
    vi.advanceTimersByTime(599); await h.send("card", { type: "screen/approveNow", revision: h.revision("card") });
    expect(h.control.decide).not.toHaveBeenCalled(); expect(h.control.approveNow).not.toHaveBeenCalled();
  });

  it("a tick is its own message: no new revision, no move, no new wait", async () => {
    const h = await started(); await h.paintBoth();
    const revisions = [h.revision("strip"), h.revision("card")], bounds = [h.latest("strip").state.bounds, h.latest("card").state.bounds];
    h.windows.status(strip(2), counting(2)); h.windows.card(h.view, counting(2), true);
    expect([h.revision("strip"), h.revision("card")]).toEqual(revisions);
    for (const [index, kind] of (["strip", "card"] as const).entries()) {
      expect(h.last(kind, "screen/countdown")).toEqual({ type: "screen/countdown", revision: revisions[index], left: 2 });
      expect(h.latest(kind).state.bounds).toBe(bounds[index]);
    }
    await h.send("card", { type: "screen/cancelCountdown", revision: revisions[1] });
    expect(h.control.cancelCountdown).toHaveBeenCalledExactlyOnceWith("card-1");
  });

  it("a document that loads late gets the count as it is", async () => {
    const h = fixture(), view = card();
    h.windows.status(strip(3), counting(3)); h.windows.card(view, counting(3), true);
    h.windows.status(strip(2), counting(2)); h.windows.card(view, counting(2), true);
    await h.send("strip", { type: "screen/ready" }); await h.send("card", { type: "screen/ready" });
    expect(h.last("strip", "screen/strip")).toMatchObject({ strip: { title: "Sending in 2" }, countdown: counting(2) });
    expect(h.last("card", "screen/card")).toMatchObject({ countdown: counting(2) });
  });

  it("Cancel never waits, on either window and with either revision", async () => {
    const h = await started();
    for (const [kind, revision] of [["card", h.revision("card")], ["card", h.before], ["strip", h.revision("strip")]] as const)
      await h.send(kind, { type: "screen/cancelCountdown", revision });
    expect(h.control.cancelCountdown.mock.calls).toEqual([["card-1"], ["card-1"], ["card-1"]]);
  });

  it("Send now is a click on the card, once, and only while it counts", async () => {
    const h = await started(); await h.paintBoth(); const revision = h.revision("card");
    expect((await h.send("strip", { type: "screen/approveNow", revision })).error).toBeTruthy();
    await h.send("card", { type: "screen/approveNow", revision }); await h.send("card", { type: "screen/approveNow", revision });
    expect(h.control.approveNow).toHaveBeenCalledExactlyOnceWith("card-1");
    const other = fixture(), waiting = await other.showCard();
    await other.send("card", { type: "screen/approveNow", revision: waiting }); await other.send("card", { type: "screen/cancelCountdown", revision: waiting });
    expect(other.control.approveNow).not.toHaveBeenCalled(); expect(other.control.cancelCountdown).not.toHaveBeenCalled();
  });

  it("when it ends the card's own buttons come back in place, and wait", async () => {
    const h = await started(); await h.paintBoth(); const old = h.revision("card");
    h.windows.status(DRIVING); h.windows.card(h.view, null, true);
    expect(h.latest("card").state.visible).toBe(true); expect(h.last("card", "screen/card")).toMatchObject({ countdown: null });
    await h.send("card", { type: "screen/approve", revision: old }); await h.paint("card");
    await h.send("card", { type: "screen/approve", revision: h.revision("card") }); expect(h.control.decide).not.toHaveBeenCalled();
    vi.advanceTimersByTime(600); await h.send("card", { type: "screen/reject", revision: h.revision("card") });
    expect(h.control.decide).toHaveBeenCalledExactlyOnceWith("card-1", "reject", undefined);
  });

  it("a card that goes while it counts stays 300 ms, for a click on Cancel that comes too late", async () => {
    const h = await started(); await h.paintBoth();
    h.windows.status(DRIVING); h.windows.card(null);
    await h.send("card", { type: "screen/cancelCountdown", revision: h.revision("card") });
    expect(h.control.cancelCountdown).not.toHaveBeenCalled(); expect(h.latest("card").state.visible).toBe(true);
    vi.advanceTimersByTime(300); expect(h.latest("card").state.visible).toBe(false);
  });
});

describe("a countdown, with the real control", () => {
  /** A card on screen for a while, approvable by voice; `sent` are the decisions the backend got. */
  const wired = async () => {
    const hold = { isOn: false };
    const h = fixture(), post = vi.fn(async (_path: string, _body: Record<string, unknown>) => ({ status: 200, body: {} }));
    const control = new ScreenControl({ post, helper: () => null, surface: h.windows, log: vi.fn(), approvals: () => "voice", isHoldToTalk: () => hold.isOn });
    h.wiring.control = control; control.listeningStarted();
    await control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "" });
    await control.handle("screen.card", { card: card() });
    await h.send("strip", { type: "screen/ready" }); await h.send("card", { type: "screen/ready" });
    await h.paint("strip"); await h.paint("card"); vi.advanceTimersByTime(600);
    return { ...h, post, hold, click: (type: string) => h.send("card", { type, revision: h.last("card", "screen/card").revision }), control, before: h.last("card", "screen/card").revision as number, pass: (ms: number) => vi.advanceTimersByTimeAsync(ms),
      sent: () => post.mock.calls.filter(([path]) => path.endsWith("/decision")).map(([, body]) => body.decision) };
  };

  it("one that no window painted approves nothing", async () => {
    const h = await wired(); expect(h.control.hear("card-1", "approve", "send it")).toBe("");
    await h.pass(1_000); expect(h.last("card", "screen/card").countdown).toBeNull();
    await h.paint("strip"); await h.paint("card"); await h.pass(4_000);
    expect(h.sent()).toEqual([]); expect(h.latest("card").state.visible).toBe(true);
  });
  it.each(["strip", "card"] as const)("the three seconds count from when the %s painted it", async kind => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it");
    await h.pass(900); await h.paint(kind);
    await h.pass(2_999); expect(h.sent()).toEqual([]);
    await h.pass(1); expect(h.sent()).toEqual(["approve"]);
  });
  it("the paint of what was there before doesn't start it, nor does a hidden window", async () => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it");
    await h.send("card", { type: "screen/painted", revision: h.before, width: 400, height: 260 });
    h.latest("strip").state.visible = false; await h.paint("strip");
    await h.pass(10_000); expect(h.sent()).toEqual([]);
  });
  it("said again it is painted and counted again", async () => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it"); await h.paint("card"); await h.pass(2_500);
    h.control.hear("card-1", "approve", "send it"); await h.pass(500); expect(h.sent()).toEqual([]);
    await h.paint("card"); await h.pass(3_000); expect(h.sent()).toEqual(["approve"]);
  });

  it("a click on Don't send as it starts still refuses, before and after the repaint", async () => {
    const early = await wired(); early.control.hear("card-1", "approve", "send it");
    await early.send("card", { type: "screen/reject", revision: early.before });
    const late = await wired(); late.control.hear("card-1", "approve", "send it"); await late.paint("card");
    await late.send("card", { type: "screen/reject", revision: late.last("card", "screen/card").revision });
    for (const h of [early, late]) { await h.pass(5_000); expect(h.sent()).toEqual(["reject"]); }
  });
  it.each([{ type: "screen/editing", open: true }, { type: "screen/change", text: "Say six" }, { type: "screen/cancelCountdown" }])("$type as it starts ends it", async payload => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it");
    await h.send("card", { ...payload, revision: h.before });
    expect(h.last("card", "screen/card").countdown).toBeNull();
    await h.paint("card"); await h.pass(5_000); expect(h.sent()).toEqual([]);
  });
  /** Speech ends the countdown, and the card is painted with its own buttons again. */
  const brokenOff = async () => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it"); await h.paint("card"); await h.pass(1_500);
    h.control.speechBegan(); await h.pass(400); await h.paint("card");
    return h;
  };
  it.each([700, 1_500, 1_999])("a click on Send %i ms after the countdown broke off was meant for Cancel", async ms => {
    const h = await brokenOff(); expect(h.last("card", "screen/card")).toMatchObject({ countdown: null, approveInMs: 2_000 });
    await h.pass(ms); await h.click("screen/approve"); expect(h.sent()).toEqual([]);
  });
  it("from 2 s on Send sends", async () => {
    const h = await brokenOff(); await h.pass(2_001); await h.click("screen/approve"); expect(h.sent()).toEqual(["approve"]);
  });
  it("Don't send and Change… keep their ordinary wait then", async () => {
    const h = await brokenOff(); await h.pass(599); await h.click("screen/reject"); expect(h.sent()).toEqual([]);
    await h.pass(1); await h.click("screen/reject"); expect(h.sent()).toEqual(["reject"]);
    const other = await brokenOff(); await other.pass(600);
    await other.send("card", { type: "screen/editing", revision: other.last("card", "screen/card").revision, open: true });
    expect(other.windows.isCardBeingChanged("card-1")).toBe(true);
  });
  it("shown again meanwhile, Send waits for what is left of the 2 s", async () => {
    const h = await brokenOff(); await h.pass(1_200); h.control.listeningEnded();
    expect(h.last("card", "screen/card")).toMatchObject({ voice: false, approveInMs: 800 });
    await h.paint("card"); await h.pass(799); await h.click("screen/approve"); expect(h.sent()).toEqual([]);
    await h.pass(1); await h.click("screen/approve"); expect(h.sent()).toEqual(["approve"]);
  });
  it("a new spoken approval in that time counts down as ever", async () => {
    const h = await brokenOff(); await h.pass(500); expect(h.control.hear("card-1", "approve", "send it")).toBe("");
    await h.paint("card"); await h.pass(3_000); expect(h.sent()).toEqual(["approve"]);
  });
  it("another card doesn't inherit the wait", async () => {
    const h = await brokenOff(); await h.control.handle("screen.card", { card: card({ id: "card-2" }) });
    expect(h.last("card", "screen/card").approveInMs).toBe(0);
    await h.paint("card"); await h.pass(600); await h.click("screen/approve"); expect(h.sent()).toEqual(["approve"]);
  });
  it("a card that takes the place of one counting waits 2 s: its Send is where Cancel was", async () => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it"); await h.paint("card"); await h.pass(1_500);
    await h.control.handle("screen.card", { card: card({ id: "card-2" }) });
    expect(h.last("card", "screen/card")).toMatchObject({ card: { id: "card-2" }, countdown: null, approveInMs: 2_000 });
    await h.paint("card"); await h.pass(1_999); await h.click("screen/approve"); expect(h.sent()).toEqual([]);
    await h.pass(2); await h.click("screen/approve"); expect(h.sent()).toEqual(["approve"]);
  });
  it("says whether the key has to be held, also when that changes while it is open", async () => {
    const h = await wired(); expect(h.last("card", "screen/card")).toMatchObject({ voice: true, isHoldToTalk: false });
    h.hold.isOn = true; h.control.voiceChoicesChanged(); expect(h.last("card", "screen/card")).toMatchObject({ voice: true, isHoldToTalk: true });
  });
  it("says that an answer was missed, on the card that is already there", async () => {
    const h = await wired(); expect(h.last("card", "screen/card")).toMatchObject({ hasMissed: false });
    h.control.hear("card-1", null, "hm"); expect(h.last("card", "screen/card")).toMatchObject({ hasMissed: true, card: { id: "card-1" } });
    await h.paint("card"); vi.advanceTimersByTime(600);
    h.control.hear("card-1", "unsure", "hm"); expect(h.last("card", "screen/card")).toMatchObject({ hasMissed: false });
  });
  it("says whether anybody listens, also when that changes while it is open", async () => {
    const h = await wired(); expect(h.last("card", "screen/card")).toMatchObject({ isListening: true });
    h.control.listeningEnded(); expect(h.last("card", "screen/card")).toMatchObject({ voice: false, isListening: false });
    const f = fixture(), view = card(); await f.showCard(view); // approving by voice is off
    f.windows.card(view, null, false, false, true); expect(f.last("card", "screen/card")).toMatchObject({ voice: false, isListening: true });
  });
  it("a card back because its spoken approval didn't get through waits too: Cancel was just there", async () => {
    const h = await wired(); h.post.mockResolvedValueOnce({ status: 500, body: {} });
    h.control.hear("card-1", "approve", "send it"); await h.paint("card"); await h.pass(3_300);
    expect(h.sent()).toEqual(["approve"]); expect(h.last("card", "screen/card")).toMatchObject({ card: { id: "card-1" }, approveInMs: 2_000 });
    await h.paint("card"); await h.pass(1_999); await h.click("screen/approve"); expect(h.sent()).toEqual(["approve"]);
    await h.pass(2); await h.click("screen/approve"); expect(h.sent()).toEqual(["approve", "approve"]);
  });
  it("approving clicks still wait", async () => {
    const h = await wired(); h.control.hear("card-1", "approve", "send it");
    await h.send("card", { type: "screen/approve", revision: h.before }); await h.paint("card");
    const revision = h.last("card", "screen/card").revision as number;
    for (const type of ["screen/approve", "screen/approveNow"]) await h.send("card", { type, revision });
    expect(h.sent()).toEqual([]);
    await h.pass(600); await h.send("card", { type: "screen/approveNow", revision }); expect(h.sent()).toEqual(["approve"]);
  });
});

describe("since when the card has been shown", () => {
  it("counts from when it is on screen, and through a countdown", async () => {
    const h = fixture(), view = card();
    h.windows.status(DRIVING); h.windows.card(view); await h.send("card", { type: "screen/ready" });
    expect(h.windows.cardShownSince("card-1")).toBeNull();
    await h.paint("card"); const since = Date.now();
    vi.advanceTimersByTime(1_000); h.windows.card(view, { left: 3, phrase: "send it", doing: "Sending" }, true); await h.paint("card");
    expect(h.windows.cardShownSince("card-1")).toBe(since); expect(h.windows.cardShownSince("card-2")).toBeNull();
    h.windows.card(null); expect(h.windows.cardShownSince("card-1")).toBeNull();
  });
  it("a card being changed is not one to answer aloud, until Back", async () => {
    const h = fixture(), revision = await h.showCard();
    await h.send("card", { type: "screen/editing", revision, open: true }); expect(h.windows.cardShownSince("card-1")).toBeNull();
    expect(h.windows.isCardBeingChanged("card-1")).toBe(true); expect(h.windows.isCardBeingChanged("card-2")).toBe(false);
    await h.send("card", { type: "screen/editing", revision, open: false }); expect(h.windows.cardShownSince("card-1")).toBe(Date.now());
    expect(h.windows.isCardBeingChanged("card-1")).toBe(false);
  });
  it("a setting changed while Change… is open shows after Back, and never closes it", async () => {
    const h = fixture(), view = card(), revision = await h.showCard(view), before = h.latest("card").sent.length;
    await h.send("card", { type: "screen/editing", revision, open: true }); h.windows.card(view, null, true);
    expect(h.last("card", "screen/card").revision).toBe(revision); expect(h.latest("card").sent).toHaveLength(before);
    await h.send("card", { type: "screen/editing", revision, open: false });
    expect(h.last("card", "screen/card")).toMatchObject({ voice: true, revision: revision + 1 }); expect(h.latest("card").state.visible).toBe(true);
    await h.paint("card"); vi.advanceTimersByTime(600);
    await h.send("card", { type: "screen/approve", revision: revision + 1 }); expect(h.control.decide).toHaveBeenCalledOnce();
  });
  it.each(["strip", "card"] as const)("the %s can't change the settings", async kind => {
    const h = fixture(); await h.showCard();
    expect((await h.send(kind, { type: "desktop/godModeSettingsChange", approvals: "never" })).error).toBe("This document only controls the screen task.");
  });
  it("Change… opened at the last moment ends a countdown", async () => {
    const h = fixture(), view = card(); await h.showCard(view);
    h.windows.card(view, { left: 3, phrase: "send it", doing: "Sending" }, true); await h.paint("card");
    await h.send("card", { type: "screen/editing", revision: h.last("card", "screen/card").revision, open: true });
    expect(h.control.cancelCountdown).toHaveBeenCalledExactlyOnceWith("card-1");
  });
});

describe("the second click of a double click", () => {
  const answered = async (view = card()) => {
    const h = fixture(), revision = await h.showCard(view);
    h.control.decide.mockImplementation(async () => { h.windows.card(null); }); // as ScreenControl does, at once
    await h.send("card", { type: "screen/approve", revision });
    return { ...h, revision, window: h.latest("card") };
  };
  it("lands on the answered card, which stays 300 ms and takes no other answer", async () => {
    const h = await answered();
    expect(h.window.state.visible).toBe(true);
    await h.send("card", { type: "screen/approve", revision: h.revision }); await h.send("card", { type: "screen/reject", revision: h.revision });
    expect(h.control.decide).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(299); expect(h.window.state.visible).toBe(true);
    vi.advanceTimersByTime(1); expect(h.window.state.visible).toBe(false);
  });
  it("the answered card leaves before a press on something under it, and stays for one beside it", async () => {
    const h = await answered(), at = h.window.state.bounds!;
    h.windows.target(target); expect(h.window.state.visible).toBe(true);
    h.windows.target({ x: at.x + 20, y: at.y + 20, width: 40, height: 20 });
    expect(h.window.state.visible).toBe(false);
  });
  it("a new card waits until then, and is shown once painted", async () => {
    const h = await answered();
    h.windows.card(card({ id: "card-2" })); expect(h.window.state.visible).toBe(true);
    vi.advanceTimersByTime(300); expect(h.window.state.visible).toBe(false);
    await h.paint("card"); expect(h.window.state.visible).toBe(true);
    vi.advanceTimersByTime(600);
    await h.send("card", { type: "screen/reject", revision: h.last("card", "screen/card").revision });
    expect(h.control.decide).toHaveBeenLastCalledWith("card-2", "reject", undefined);
  });
  it("the same card, back because the answer was refused, can be answered again", async () => {
    const view = card(), h = await answered(view);
    vi.advanceTimersByTime(300); h.windows.card(view); await h.paint("card"); vi.advanceTimersByTime(600);
    await h.send("card", { type: "screen/approve", revision: h.last("card", "screen/card").revision });
    expect(h.control.decide).toHaveBeenCalledTimes(2);
  });
  it("after Stop lands on the strip, which stays 300 ms; the task ends at once", async () => {
    const h = fixture(); await h.showCard();
    h.control.stop.mockImplementation(async () => { h.windows.status(IDLE); h.windows.card(null); });
    await h.send("strip", { type: "screen/stop" });
    expect(h.control.stop).toHaveBeenCalledOnce();
    expect(h.latest("card").state.visible).toBe(false); expect(h.latest("strip").state.visible).toBe(true);
    await h.send("strip", { type: "screen/stop" });
    expect(h.control.stop).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(300);
    expect(h.made.every(value => value.state.destroyed)).toBe(true);
  });
});

describe("when a window fails", () => {
  it("a closed window is never touched again, and the other one goes with the task", async () => {
    for (const kind of ["strip", "card"] as const) {
      const h = fixture(); await h.showCard();
      h.control.stop.mockImplementation(async () => { h.windows.status(IDLE); h.windows.card(null); });
      h.latest(kind).state.destroyed = true; h.latest(kind).state.visible = false;
      expect(() => h.latest(kind).listeners.gone!()).not.toThrow();
      expect(h.control.stop).toHaveBeenCalledOnce();
      expect(h.made.every(value => value.state.destroyed)).toBe(true);
    }
  });
  it("Electron's own calls do nothing on a destroyed window", () => {
    const boom = () => { throw new Error("Object has been destroyed"); };
    let isDestroyed = false;
    const live = <T>(value: T) => () => isDestroyed ? boom() : value;
    const window = { webContents: { id: 1, mainFrame: {}, isDestroyed: () => isDestroyed, send: live(undefined), getZoomFactor: live(1), focus: live(undefined), on: () => {} },
      isDestroyed: () => isDestroyed, setAlwaysOnTop: live(undefined), setVisibleOnAllWorkspaces: live(undefined), setBounds: live(undefined), invalidateShadow: live(undefined),
      setFocusable: live(undefined), focus: live(undefined), showInactive: live(undefined), hide: live(undefined), isVisible: live(true), destroy: live(undefined), on: () => {} };
    const native = panelNative(window as unknown as BrowserWindow);
    expect(native.isVisible()).toBe(true);
    isDestroyed = true;
    expect(() => { native.setBounds(MAIN); native.setFocusable(true); native.focus(); native.showInactive(); native.hide(); native.destroy(); native.contents.send("x", 1); }).not.toThrow();
    expect(native.isVisible()).toBe(false); expect(native.contents.zoomFactor()).toBe(1);
  });
  it("a window that dies ends the task: nobody could stop or answer it", async () => {
    const h = fixture(); await h.showCard();
    h.latest("strip").listeners.gone!();
    expect(h.control.stop).toHaveBeenCalledOnce();
  });
  it("also when the log can't be written", async () => {
    const h = fixture(); await h.showCard();
    h.log.mockImplementation(() => { throw new Error("disk full"); });
    expect(() => h.latest("strip").listeners.gone!()).not.toThrow();
    expect(h.control.stop).toHaveBeenCalledOnce();
  });
  it("the task is stopped before anything else is done about it", async () => {
    const h = fixture(); await h.showCard();
    h.latest("strip").listeners.gone!();
    expect(h.control.stop.mock.invocationCallOrder[0]).toBeLessThan(h.log.mock.invocationCallOrder[0]!);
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
