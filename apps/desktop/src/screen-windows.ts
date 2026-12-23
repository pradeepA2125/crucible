import { randomUUID } from "node:crypto";
import type { BrowserWindow, BrowserWindowConstructorOptions, WebPreferences } from "electron";
import { APP_ORIGIN, CHANNEL, parseEnvelope, type BridgeContext } from "./contract.js";
import { assertSender } from "./security.js";
import type { CardDecision, CardView, Countdown, ScreenSurface, StripView } from "./screen/control.js";
import { CLICK_GUARD_MS, type ScreenMessage, type Size } from "./screen/messages.js";
import { CARD_MAX, MARGIN, STRIP_MAX_WIDTH, centre, overlaps, placeCard, placeStrip,
  type Point, type Rect, type StripSide } from "./screen/surface.js";

export type PanelKind = "strip" | "card";
/** The part of Electron's BrowserWindow this uses. */
export interface PanelNative {
  contents: { id: number; mainFrame: unknown; send(channel: string, value: unknown): void; loadURL(url: string): Promise<unknown>; zoomFactor(): number };
  setBounds(rect: Rect): void;
  setFocusable(on: boolean): void;
  focus(): void;
  showInactive(): void;
  hide(): void;
  isVisible(): boolean;
  destroy(): void;
  /** Its document crashed, or somebody closed it. */
  onGone(listener: () => void): void;
  onHidden(listener: () => void): void;
}
interface Event { sender: { id: number }; senderFrame: { url: string } | null }
interface Control { stop(): Promise<void>; resume(): Promise<void>; decide(id: string, decision: CardDecision, text?: string): Promise<void>;
  approveNow(id: string): Promise<void>; cancelCountdown(id: string): void; countdownPainted(id: string): void }
interface Ports {
  create(kind: PanelKind): PanelNative;
  control(): Control | undefined;
  theme(): Record<string, unknown>;
  cursor(): Point;
  /** The usable area, without menu bar and Dock, of the display nearest to a point. */
  workAreaAt(point: Point): Rect;
  log(text: string): void;
}
interface Panel {
  kind: PanelKind; native: PanelNative; context: BridgeContext; sequence: number;
  isReady: boolean;
  /** Rises with every content, so a late "painted" or a click on the one before is told apart. */
  revision: number;
  /** The last one the document said it had painted. */
  paintedRevision: number;
  size: Size | undefined; bounds: Rect | undefined;
  /** Since when it has been on screen, in the same place; undefined while hidden. */
  shownAt: number | undefined;
  paintTimer: NodeJS.Timeout | undefined;
  /** Runs while a window that was just clicked stays up for the rest of a double click. */
  lingerTimer: NodeJS.Timeout | undefined;
}

/** A panel: it floats over full-screen apps, and a click on it doesn't bring Crucible forward. */
export function panelOptions(kind: PanelKind, webPreferences: WebPreferences): BrowserWindowConstructorOptions {
  return { type: "panel", show: false, frame: false, transparent: true, backgroundColor: "#00000000", hasShadow: true,
    resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false, closable: false,
    focusable: false, acceptFirstMouse: true, skipTaskbar: true, hiddenInMissionControl: true,
    title: kind === "strip" ? "Crucible is driving" : "Crucible asks",
    // A hidden page must still paint: it is shown only once it has.
    webPreferences: { ...webPreferences, backgroundThrottling: false } };
}

export function panelNative(window: BrowserWindow): PanelNative {
  window.setAlwaysOnTop(true, "screen-saver");
  // Without the skip, macOS takes Crucible's Dock icon away for a moment.
  window.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
  const contents = window.webContents;
  // Electron throws on every call to a window that is gone, and one can go at any time.
  const ifAlive = (call: () => void) => { if (!window.isDestroyed() && !contents.isDestroyed()) call(); };
  return {
    contents: { id: contents.id, get mainFrame() { return contents.mainFrame; },
      zoomFactor: () => window.isDestroyed() || contents.isDestroyed() ? 1 : contents.getZoomFactor(),
      send: (channel, value) => { ifAlive(() => { contents.send(channel, value); }); }, loadURL: url => contents.loadURL(url) },
    // The shadow follows the shape that was painted, which macOS doesn't notice by itself.
    setBounds: rect => { ifAlive(() => { window.setBounds(rect); window.invalidateShadow(); }); },
    setFocusable: on => { ifAlive(() => { window.setFocusable(on); }); },
    focus: () => { ifAlive(() => { window.focus(); contents.focus(); }); },
    showInactive: () => { ifAlive(() => { window.showInactive(); window.invalidateShadow(); }); },
    hide: () => { ifAlive(() => { window.hide(); }); },
    isVisible: () => !window.isDestroyed() && window.isVisible(),
    destroy: () => { if (!window.isDestroyed()) window.destroy(); },
    // Ending the task destroys the window, which must not happen inside its own crash event.
    onGone: listener => { contents.on("render-process-gone", () => { setImmediate(listener); }); window.on("closed", listener); },
    onHidden: listener => { window.on("hide", listener); },
  };
}

const ONLY = "This document only controls the screen task.";
const PAINT_LIMIT_MS = 5_000;
const RETURN_AFTER_MS = 250;
/** After a countdown the approving button is back where Cancel was, and a user on the way to Cancel
 *  must not hit it. */
const APPROVE_HOLD_MS = 2_000;
/** An answered card or a stopped strip stays this long, or the second click of a double click
 *  would land in the app underneath. */
const LINGER_MS = 300;
/** After a pause the strip stays where it is: the user is on the way to Stop. */
const HOLD_MS = 600;
/** Until the strip has said how big it is. */
const STRIP_SIZE: Size = { width: 420, height: 40 };
const isSameRect = (a: Rect, b: Rect) => a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
const IDLE: StripView = { state: "idle", title: "", detail: "", reason: null };
const COMMANDS: Record<PanelKind, ReadonlySet<string>> = {
  strip: new Set(["screen/ready", "screen/painted", "screen/stop", "screen/continue", "screen/cancelCountdown"]),
  card: new Set(["screen/ready", "screen/painted", "screen/approve", "screen/reject", "screen/change", "screen/editing",
    "screen/cancelCountdown", "screen/approveNow"]),
};
/** Whether only the seconds left changed, which must not touch the buttons. */
function countdownChange(before: Countdown | null, now: Countdown | null): "none" | "tick" | "content" {
  if (!before || !now) return before === now ? "none" : "content";
  if (before.phrase !== now.phrase) return "content";
  return before.left === now.left ? "none" : "tick";
}

/** The strip and the approval card: two small windows over every app, made when a task starts
 *  and gone when it ends. Neither takes the keyboard from the app in front, except the card while
 *  the user types what to change.
 *
 *  Separate documents, separate authority: they can answer the card and stop or continue the task.
 *  If one of them can't be shown, the task ends, because nobody could stop or answer it. */
export class ScreenWindows implements ScreenSurface {
  private readonly panels = new Map<PanelKind, Panel>();
  private strip: StripView = IDLE;
  private cardView: CardView | null = null;
  private stripCountdown: Countdown | null = null;
  private cardCountdown: Countdown | null = null;
  /** The card on screen can be approved by voice. */
  private canApproveByVoice = false;
  /** That needs the talk key. */
  private isHoldToTalk = false;
  /** Somebody hears what is said. */
  private isListening = false;
  /** Nobody could tell what the last spoken answer meant. */
  private hasMissed = false;
  /** What its document was last told about these. */
  private toldVoice = "";
  /** The card whose countdown ended, which takes no approving click until `until`; null before its
   *  own buttons are painted again. */
  private hold: { cardId: string; until: number | null } | undefined;
  /** Since when this card has been on screen, wherever it moved and whatever its buttons were. */
  private cardSince: number | undefined;
  /** "Change…" is open on it. */
  private isEditing = false;
  /** The control being acted on. A card's own goes before it. */
  private acting: Rect | null = null;
  private side: StripSide = "top";
  private area: Rect | undefined;
  /** The strip's own display and right edge. Stop sits at that edge and must not move while the
   *  user aims at it, whatever the strip says meanwhile. */
  private stripArea: Rect | undefined;
  private stripRight: number | null = null;
  private pausedAt: number | undefined;
  /** The card on screen whose answer was passed on. */
  private answered: CardView | null = null;

  constructor(private readonly ports: Ports) {}

  owns(id: number): boolean { return this.panelOf(id) !== undefined; }

  status(view: StripView, countdown: Countdown | null = null): void {
    const change = countdownChange(this.stripCountdown, countdown);
    // The seconds are in the title, and the document counts them itself.
    const isSame = change !== "content" && view.state === this.strip.state && (change === "tick" || view.title === this.strip.title)
      && view.detail === this.strip.detail && view.reason === this.strip.reason;
    this.stripCountdown = countdown;
    if (view.state === "paused" && this.strip.state !== "paused") {
      this.pausedAt = Date.now();
      setTimeout(() => { if (this.panels.has("strip")) this.arrange(); }, HOLD_MS).unref();
    }
    this.strip = view;
    if (view.state === "idle") { this.settleStrip(); return; }
    // The card's window is made along with the strip, so that a card doesn't wait for it to load.
    this.open("card");
    if (this.panels.has("strip") && isSame) {
      if (change === "tick") this.tick("strip", countdown);
      return;
    }
    this.present(this.open("strip"));
  }

  /** What the card's hint says about voice, to be compared. */
  private get voiceHint(): string { return `${this.canApproveByVoice} ${this.isHoldToTalk} ${this.isListening} ${this.hasMissed}`; }

  card(view: CardView | null, countdown: Countdown | null = null, voice = false, isHoldToTalk = false, isListening = false, hasMissed = false): void {
    const change = countdownChange(this.cardCountdown, countdown), voiceHint = this.voiceHint;
    const panel = this.panels.get("card");
    if (countdown) this.hold = undefined;
    // Also when the card goes with it: it comes back if the approval didn't reach the backend.
    else if (this.cardCountdown && this.cardView) this.hold = { cardId: this.cardView.id, until: null };
    this.cardCountdown = countdown;
    this.canApproveByVoice = voice;
    this.isHoldToTalk = isHoldToTalk;
    this.isListening = isListening;
    this.hasMissed = hasMissed;
    if (view === this.cardView) {
      if (!view) return;
      if (change === "tick") this.tick("card", countdown);
      // In place: a click on its way to the buttons must not land in the app underneath.
      else if ((change === "content" || voiceHint !== this.voiceHint) && panel && !panel.lingerTimer && !this.isEditing) this.present(panel);
      return;
    }
    // The user may be about to click Cancel on the one before, where this one's Send will be.
    const isInItsPlace = this.hold?.until === null && (this.cardView !== null || panel?.lingerTimer !== undefined);
    this.cardView = view;
    if (view && view.id !== this.hold?.cardId) this.hold = isInItsPlace ? { cardId: view.id, until: null } : undefined;
    this.cardSince = undefined;
    if (view === null) this.answered = null;
    // It went by itself, and the user may just be clicking Cancel.
    if (view === null && change === "content" && panel?.shownAt !== undefined && !panel.lingerTimer) this.linger(panel);
    if (!panel?.lingerTimer) this.settleCard();
  }

  cardShownSince(id: string): number | null {
    return this.cardView?.id === id && !this.isEditing ? this.cardSince ?? null : null;
  }

  isCardBeingChanged(id: string): boolean { return this.cardView?.id === id && this.isEditing; }

  private tick(kind: PanelKind, countdown: Countdown | null): void {
    const panel = this.panels.get(kind);
    if (panel?.isReady && countdown) this.post(panel, { type: "screen/countdown", revision: panel.revision, left: countdown.left });
  }

  /** The strip's window as the strip now is, once the last click on it is over. */
  private settleStrip(): void {
    const panel = this.panels.get("strip");
    if (this.strip.state !== "idle" || panel?.lingerTimer) return;
    if (panel) this.hide(panel);
    this.closeIfDone();
  }

  private settleCard(): void {
    const view = this.cardView;
    if (view && view === this.answered) return;
    if (!view) {
      const panel = this.panels.get("card");
      if (panel) { this.hide(panel); this.present(panel); }
      this.closeIfDone();
      return;
    }
    const panel = this.open("card");
    // Off the screen until the new content is painted: a click on the old one must not reach it.
    this.hide(panel);
    this.arrange();
    this.present(panel);
  }

  target(rect: Rect): void {
    this.acting = rect;
    const card = this.panels.get("card");
    if (card?.lingerTimer && card.bounds && overlaps(card.bounds, rect)) this.endLinger(card);
    this.arrange();
  }

  displaysChanged(): void {
    this.area = this.stripArea = undefined;
    this.arrange();
  }

  bootstrap(event: Event): BridgeContext { return { ...this.sender(event).context }; }
  broadcastTheme(): void { for (const panel of this.panels.values()) this.post(panel, this.ports.theme()); }

  async handle(event: Event, raw: unknown): Promise<{ error?: string }> {
    try {
      const panel = this.sender(event), message = parseEnvelope(raw, panel.context, panel.sequence);
      panel.sequence = message.sequence;
      const { type, ...payload } = message.payload;
      if (type === "themeReady") { this.post(panel, this.ports.theme()); return {}; }
      if (!COMMANDS[panel.kind].has(type)) throw new Error(ONLY);
      await this.command(panel, type, payload);
      return {};
    } catch (error) {
      return { error: error instanceof Error && error.name !== "ZodError" ? error.message : "That could not be done." };
    }
  }

  private async command(panel: Panel, type: string, payload: Record<string, unknown>): Promise<void> {
    switch (type) {
      case "screen/ready": panel.isReady = true; this.present(panel); return;
      case "screen/painted":
        if (payload.revision === panel.revision) this.painted(panel, { width: payload.width as number, height: payload.height as number });
        return;
      case "screen/stop":
        if (this.strip.state === "idle") return; // the second click of a double click
        this.linger(panel);
        await this.ports.control()?.stop();
        return;
      case "screen/continue":
        if (this.strip.reason === "user_input" && this.canClick(panel, payload.revision)) await this.ports.control()?.resume();
        return;
      case "screen/cancelCountdown":
        this.breakOffCountdown();
        return;
      case "screen/approveNow":
        if (this.cardCountdown && this.canClick(panel, payload.revision)) await this.answer(panel, (control, id) => control.approveNow(id));
        return;
      case "screen/editing":
        if (this.breakOffCountdown()) return;
        if (payload.revision === panel.revision && panel.shownAt !== undefined && !panel.lingerTimer) this.edit(panel, payload.open === true);
        return;
      case "screen/approve":
        if (this.approveInMs === 0 && this.canClick(panel, payload.revision)) await this.decide(panel, "approve");
        return;
      case "screen/reject":
        // While it counts, one for the buttons that were there before still refuses.
        if (this.cardCountdown || this.canClick(panel, payload.revision)) await this.decide(panel, "reject");
        return;
      case "screen/change":
        if (this.breakOffCountdown()) return;
        if (this.canClick(panel, payload.revision)) await this.decide(panel, "change", payload.text as string);
        return;
    }
  }

  /** The user clicked something that isn't an approval. Never waits and takes any revision: the
   *  countdown changes the buttons under the pointer, and a lost click would send the message. */
  private breakOffCountdown(): boolean {
    if (!this.cardView || !this.cardCountdown) return false;
    this.ports.control()?.cancelCountdown(this.cardView.id);
    return true;
  }

  /** Only for the content the user could see when they clicked, and not in its first moment. */
  private canClick(panel: Panel, revision: unknown): boolean {
    return revision === panel.revision && revision === panel.paintedRevision && panel.shownAt !== undefined && Date.now() - panel.shownAt >= CLICK_GUARD_MS;
  }

  private decide(panel: Panel, decision: CardDecision, text?: string): Promise<void> {
    return this.answer(panel, (control, id) => control.decide(id, decision, text));
  }

  private async answer(panel: Panel, tell: (control: Control, id: string) => Promise<void>): Promise<void> {
    const card = this.cardView;
    if (!card || card === this.answered || panel.lingerTimer) return;
    this.answered = card;
    this.linger(panel);
    const control = this.ports.control();
    if (control) await tell(control, card.id);
  }

  private linger(panel: Panel): void {
    clearTimeout(panel.lingerTimer);
    panel.lingerTimer = setTimeout(() => { this.endLinger(panel); }, LINGER_MS);
  }

  private endLinger(panel: Panel): void {
    clearTimeout(panel.lingerTimer);
    panel.lingerTimer = undefined;
    if (!this.isOpen(panel)) return;
    if (panel.kind === "strip") this.settleStrip(); else this.settleCard();
  }

  private open(kind: PanelKind): Panel {
    const existing = this.panels.get(kind);
    if (existing) return existing;
    const native = this.ports.create(kind);
    const panel: Panel = { kind, native, sequence: 0, isReady: false, revision: 0, paintedRevision: 0, size: undefined, bounds: undefined, shownAt: undefined, paintTimer: undefined, lingerTimer: undefined,
      context: { v: 1, clientId: randomUUID(), viewId: randomUUID(), projectId: null, threadId: null, processId: null } };
    this.panels.set(kind, panel);
    native.onGone(() => { this.failed(panel); });
    // Hiding the whole app (Cmd-H) takes these along, but the task goes on and must stay stoppable.
    native.onHidden(() => {
      if (panel.shownAt === undefined) return;
      // Also reported, late, for a window this hid itself and has shown again.
      setTimeout(() => { if (this.isOpen(panel) && panel.shownAt !== undefined && !native.isVisible()) this.show(panel); }, RETURN_AFTER_MS).unref();
    });
    native.contents.loadURL(`${APP_ORIGIN}/screen.html`).catch(() => { this.failed(panel); });
    return panel;
  }

  private closeIfDone(): void {
    if (this.strip.state !== "idle" || this.cardView) return;
    const panels = [...this.panels.values()];
    if (panels.some(panel => panel.lingerTimer)) return;
    this.acting = null; this.area = this.stripArea = this.pausedAt = undefined; this.stripRight = null; this.side = "top";
    for (const panel of panels) this.discard(panel);
  }

  /** Out of the map first: destroying it reports it as gone. */
  private discard(panel: Panel): void {
    if (this.isOpen(panel)) this.panels.delete(panel.kind);
    clearTimeout(panel.paintTimer);
    clearTimeout(panel.lingerTimer);
    panel.native.destroy();
  }

  private isOpen(panel: Panel): boolean { return this.panels.get(panel.kind) === panel; }

  private failed(panel: Panel): void {
    if (!this.isOpen(panel)) return;
    // Forgotten first, as stopping can show things at once. Then stopped before anything that can
    // fail: without this window, nobody could stop the task or answer it.
    this.panels.delete(panel.kind);
    void this.ports.control()?.stop();
    this.discard(panel);
    try {
      this.ports.log(`[god mode] the ${panel.kind} window could not be shown\n`);
    } catch { /* The task has been stopped; only the note about it is lost. */ }
  }

  /** Gives the document what it should show. It answers when that is painted. */
  private present(panel: Panel): void {
    const shows = panel.kind === "strip" ? this.strip.state !== "idle" : this.cardView !== null;
    clearTimeout(panel.paintTimer);
    if (panel.kind === "card") {
      this.isEditing = false; // the document starts afresh
      this.toldVoice = this.voiceHint;
    }
    if (shows) panel.paintTimer = setTimeout(() => { this.failed(panel); }, PAINT_LIMIT_MS);
    panel.revision++;
    if (!panel.isReady) return;
    const zoom = panel.native.contents.zoomFactor(), max = this.room(panel.kind);
    const common = { revision: panel.revision, max: { width: Math.floor(max.width / zoom), height: Math.floor(max.height / zoom) } };
    this.post(panel, panel.kind === "strip" ? { type: "screen/strip", ...common, strip: this.strip, countdown: this.stripCountdown }
      : { type: "screen/card", ...common, card: this.cardView, countdown: this.cardCountdown, voice: this.canApproveByVoice, isHoldToTalk: this.isHoldToTalk, isListening: this.isListening, hasMissed: this.hasMissed, approveInMs: this.approveInMs });
  }

  private get approveInMs(): number {
    if (!this.hold) return 0;
    return this.hold.until === null ? APPROVE_HOLD_MS : Math.max(0, this.hold.until - Date.now());
  }

  private room(kind: PanelKind): Size {
    const area = this.display(), strip = this.panels.get("strip")?.size ?? STRIP_SIZE;
    const own = this.stripArea ?? area, toTheLeft = this.stripRight === null ? own.width : this.stripRight - own.x - MARGIN;
    return kind === "strip" ? { width: Math.min(STRIP_MAX_WIDTH, own.width * 0.94, toTheLeft), height: own.height }
      : { width: Math.min(CARD_MAX.width, area.width - 24), height: Math.min(CARD_MAX.height, area.height - strip.height - 48) };
  }

  private painted(panel: Panel, size: Size): void {
    clearTimeout(panel.paintTimer);
    if (panel.kind === "strip" ? this.strip.state === "idle" : !this.cardView) return;
    const isNew = panel.paintedRevision !== panel.revision;
    panel.paintedRevision = panel.revision;
    if (panel.kind === "card" && this.hold) this.hold.until ??= Date.now() + APPROVE_HOLD_MS;
    const zoom = panel.native.contents.zoomFactor();
    panel.size = { width: Math.ceil(size.width * zoom), height: Math.ceil(size.height * zoom) };
    this.arrange();
    if (panel.shownAt === undefined) this.show(panel);
    else if (panel.kind === "strip" || isNew) this.startGuard(panel); // it changed in place, and a button may be new
    const countdown = panel.kind === "strip" ? this.stripCountdown : this.cardCountdown;
    if (countdown && this.cardView && panel.native.isVisible()) this.ports.control()?.countdownPainted(this.cardView.id);
  }

  private show(panel: Panel): void {
    panel.native.showInactive();
    if (panel.kind === "card") this.cardSince ??= Date.now();
    this.startGuard(panel);
  }

  private startGuard(panel: Panel): void {
    panel.shownAt = Date.now();
    this.post(panel, { type: "screen/visible", revision: panel.revision });
  }

  private hide(panel: Panel): void {
    if (panel.shownAt === undefined) return;
    panel.shownAt = undefined;
    panel.native.setFocusable(false);
    panel.native.hide();
  }

  /** The keyboard goes to the card without its app coming forward, and back when the card leaves the screen. */
  private edit(panel: Panel, open: boolean): void {
    this.isEditing = open;
    this.cardSince = undefined;
    if (open) {
      panel.native.setFocusable(true);
      panel.native.focus();
      return;
    }
    this.hide(panel);
    this.show(panel);
    // The setting changed meanwhile, which a card being changed is not disturbed for.
    if (this.toldVoice !== this.voiceHint) this.present(panel);
  }

  private get anchor(): Rect | null {
    const rect = this.cardView ? this.cardView.rect : this.acting;
    return rect && rect.width > 0 && rect.height > 0 ? rect : null;
  }

  /** The display with the control in question, else the one the task is on, else the user's. */
  private display(): Rect {
    if (this.anchor) this.area = this.ports.workAreaAt(centre(this.anchor));
    return this.area ??= this.ports.workAreaAt(this.ports.cursor());
  }

  private arrange(): void {
    const area = this.display(), card = this.panels.get("card"), strip = this.arrangeStrip(area);
    if (card?.size && this.cardView && !card.lingerTimer) this.move(card, placeCard(this.anchor, card.size, [strip], area, strip).rect);
  }

  /** Where the strip is on `area`, or would be if it is held on another display. */
  private arrangeStrip(area: Rect): Rect {
    const strip = this.panels.get("strip"), size = strip?.size ?? STRIP_SIZE;
    const isHeld = this.stripArea !== undefined && this.isStripHeld;
    if (!isHeld && !(this.stripArea && isSameRect(this.stripArea, area))) { this.stripArea = area; this.stripRight = null; }
    const placed = placeStrip(size, this.stripArea ?? area, isHeld ? null : this.anchor, this.side, this.stripRight);
    if (strip?.size) {
      this.side = placed.side;
      this.stripRight = placed.rect.x + placed.rect.width;
      this.move(strip, placed.rect);
    }
    return this.stripArea && isSameRect(this.stripArea, area) ? placed.rect : placeStrip(size, area, null, "top", null).rect;
  }

  private get isStripHeld(): boolean {
    return this.strip.state === "paused" || (this.pausedAt !== undefined && Date.now() - this.pausedAt < HOLD_MS);
  }

  private move(panel: Panel, rect: Rect): void {
    if (panel.bounds && isSameRect(panel.bounds, rect)) return;
    panel.bounds = rect;
    panel.native.setBounds(rect);
    if (panel.shownAt !== undefined) this.startGuard(panel); // another button may be under the pointer now
  }

  private panelOf(id: number): Panel | undefined { return [...this.panels.values()].find(panel => panel.native.contents.id === id); }

  private sender(event: Event): Panel {
    const panel = this.panelOf(event.sender.id);
    if (!panel) throw new Error("The screen task is over.");
    assertSender({ id: event.sender.id, frameIsMain: event.senderFrame === panel.native.contents.mainFrame, url: event.senderFrame?.url ?? "" }, panel.native.contents.id);
    if (new URL(event.senderFrame!.url).pathname !== "/screen.html") throw new Error(ONLY);
    return panel;
  }

  private post(panel: Panel, payload: ScreenMessage | Record<string, unknown>): void {
    panel.native.contents.send(CHANNEL.event, { context: { ...panel.context }, payload });
  }
}
