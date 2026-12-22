import { randomUUID } from "node:crypto";
import type { BrowserWindow, BrowserWindowConstructorOptions, WebPreferences } from "electron";
import { APP_ORIGIN, CHANNEL, parseEnvelope, type BridgeContext } from "./contract.js";
import { assertSender } from "./security.js";
import type { CardDecision, CardView, ScreenSurface, StripView } from "./screen/control.js";
import { CLICK_GUARD_MS, type ScreenMessage, type Size } from "./screen/messages.js";
import { CARD_MAX, STRIP_MAX_WIDTH, centre, placeCard, placeStrip,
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
  destroy(): void;
  /** Its document crashed, or somebody closed it. */
  onGone(listener: () => void): void;
  onHidden(listener: () => void): void;
}
interface Event { sender: { id: number }; senderFrame: { url: string } | null }
interface Control { stop(): Promise<void>; resume(): Promise<void>; decide(id: string, decision: CardDecision, text?: string): Promise<void> }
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
  size: Size | undefined; bounds: Rect | undefined;
  /** Since when it has been on screen, in the same place; undefined while hidden. */
  shownAt: number | undefined;
  paintTimer: NodeJS.Timeout | undefined;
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
  return {
    contents: { id: contents.id, get mainFrame() { return contents.mainFrame; }, zoomFactor: () => contents.getZoomFactor(),
      send: (channel, value) => { if (!contents.isDestroyed()) contents.send(channel, value); }, loadURL: url => contents.loadURL(url) },
    // The shadow follows the shape that was painted, which macOS doesn't notice by itself.
    setBounds: rect => { window.setBounds(rect); window.invalidateShadow(); },
    setFocusable: on => { window.setFocusable(on); },
    focus: () => { window.focus(); contents.focus(); },
    showInactive: () => { window.showInactive(); window.invalidateShadow(); },
    hide: () => { window.hide(); },
    destroy: () => { if (!window.isDestroyed()) window.destroy(); },
    // Ending the task destroys the window, which must not happen inside its own crash event.
    onGone: listener => { contents.on("render-process-gone", () => { setImmediate(listener); }); window.on("closed", listener); },
    onHidden: listener => { window.on("hide", listener); },
  };
}

const ONLY = "This document only controls the screen task.";
const PAINT_LIMIT_MS = 5_000;
const RETURN_AFTER_MS = 250;
/** Until the strip has said how big it is. */
const STRIP_SIZE: Size = { width: 420, height: 40 };
const IDLE: StripView = { state: "idle", title: "", detail: "", reason: null };
const COMMANDS: Record<PanelKind, ReadonlySet<string>> = {
  strip: new Set(["screen/ready", "screen/painted", "screen/stop", "screen/continue"]),
  card: new Set(["screen/ready", "screen/painted", "screen/approve", "screen/reject", "screen/change", "screen/editing"]),
};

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
  /** The control being acted on. A card's own goes before it. */
  private acting: Rect | null = null;
  private side: StripSide = "top";
  private area: Rect | undefined;

  constructor(private readonly ports: Ports) {}

  owns(id: number): boolean { return this.panelOf(id) !== undefined; }

  status(view: StripView): void {
    const isSame = view.state === this.strip.state && view.title === this.strip.title
      && view.detail === this.strip.detail && view.reason === this.strip.reason;
    this.strip = view;
    if (view.state === "idle") {
      const panel = this.panels.get("strip");
      if (panel) this.hide(panel);
      this.closeIfDone();
      return;
    }
    // The card's window is made along with the strip, so that a card doesn't wait for it to load.
    this.open("card");
    if (this.panels.has("strip") && isSame) return;
    this.present(this.open("strip"));
  }

  card(view: CardView | null): void {
    if (view === this.cardView) return;
    this.cardView = view;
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
    this.arrange();
  }

  displaysChanged(): void {
    this.area = undefined;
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
      case "screen/stop": await this.ports.control()?.stop(); return;
      case "screen/continue": await this.ports.control()?.resume(); return;
      case "screen/editing":
        if (payload.revision === panel.revision && panel.shownAt !== undefined) this.edit(panel, payload.open === true);
        return;
      case "screen/approve": return this.decide(panel, payload.revision, "approve");
      case "screen/reject": return this.decide(panel, payload.revision, "reject");
      case "screen/change": return this.decide(panel, payload.revision, "change", payload.text as string);
    }
  }

  /** Only for the card the user could see when they clicked, and not in its first moment. */
  private async decide(panel: Panel, revision: unknown, decision: CardDecision, text?: string): Promise<void> {
    const card = this.cardView;
    if (!card || revision !== panel.revision || panel.shownAt === undefined || Date.now() - panel.shownAt < CLICK_GUARD_MS) return;
    await this.ports.control()?.decide(card.id, decision, text);
  }

  private open(kind: PanelKind): Panel {
    const existing = this.panels.get(kind);
    if (existing) return existing;
    const native = this.ports.create(kind);
    const panel: Panel = { kind, native, sequence: 0, isReady: false, revision: 0, size: undefined, bounds: undefined, shownAt: undefined, paintTimer: undefined,
      context: { v: 1, clientId: randomUUID(), viewId: randomUUID(), projectId: null, threadId: null, processId: null } };
    this.panels.set(kind, panel);
    native.onGone(() => { this.failed(panel); });
    // Hiding the whole app (Cmd-H) takes these along, but the task goes on and must stay stoppable.
    native.onHidden(() => {
      if (panel.shownAt === undefined) return;
      setTimeout(() => { if (this.isOpen(panel) && panel.shownAt !== undefined) native.showInactive(); }, RETURN_AFTER_MS).unref();
    });
    native.contents.loadURL(`${APP_ORIGIN}/screen.html`).catch(() => { this.failed(panel); });
    return panel;
  }

  private closeIfDone(): void {
    if (this.strip.state !== "idle" || this.cardView) return;
    const panels = [...this.panels.values()];
    this.panels.clear();
    this.acting = null; this.area = undefined; this.side = "top";
    for (const panel of panels) { clearTimeout(panel.paintTimer); panel.native.destroy(); }
  }

  private isOpen(panel: Panel): boolean { return this.panels.get(panel.kind) === panel; }

  private failed(panel: Panel): void {
    if (!this.isOpen(panel)) return;
    this.ports.log(`[god mode] the ${panel.kind} window could not be shown\n`);
    void this.ports.control()?.stop();
  }

  /** Gives the document what it should show. It answers when that is painted. */
  private present(panel: Panel): void {
    const shows = panel.kind === "strip" ? this.strip.state !== "idle" : this.cardView !== null;
    clearTimeout(panel.paintTimer);
    if (shows) panel.paintTimer = setTimeout(() => { this.failed(panel); }, PAINT_LIMIT_MS);
    panel.revision++;
    if (!panel.isReady) return;
    const zoom = panel.native.contents.zoomFactor(), max = this.room(panel.kind);
    const common = { revision: panel.revision, max: { width: Math.floor(max.width / zoom), height: Math.floor(max.height / zoom) } };
    this.post(panel, panel.kind === "strip" ? { type: "screen/strip", ...common, strip: this.strip }
      : { type: "screen/card", ...common, card: this.cardView });
  }

  private room(kind: PanelKind): Size {
    const area = this.display(), strip = this.panels.get("strip")?.size ?? STRIP_SIZE;
    return kind === "strip" ? { width: Math.min(STRIP_MAX_WIDTH, area.width * 0.94), height: area.height }
      : { width: Math.min(CARD_MAX.width, area.width - 24), height: Math.min(CARD_MAX.height, area.height - strip.height - 48) };
  }

  private painted(panel: Panel, size: Size): void {
    clearTimeout(panel.paintTimer);
    if (panel.kind === "strip" ? this.strip.state === "idle" : !this.cardView) return;
    const zoom = panel.native.contents.zoomFactor();
    panel.size = { width: Math.ceil(size.width * zoom), height: Math.ceil(size.height * zoom) };
    this.arrange();
    if (panel.shownAt === undefined) this.show(panel);
  }

  private show(panel: Panel): void {
    panel.native.showInactive();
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
    if (open) {
      panel.native.setFocusable(true);
      panel.native.focus();
      return;
    }
    this.hide(panel);
    this.show(panel);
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
    const area = this.display(), strip = this.panels.get("strip"), card = this.panels.get("card");
    const placed = placeStrip(strip?.size ?? STRIP_SIZE, area, this.anchor, this.side);
    this.side = placed.side;
    if (strip?.size) this.move(strip, placed.rect);
    if (card?.size && this.cardView) this.move(card, placeCard(this.anchor, card.size, [placed.rect], area, placed.rect).rect);
  }

  private move(panel: Panel, rect: Rect): void {
    const was = panel.bounds;
    if (was && was.x === rect.x && was.y === rect.y && was.width === rect.width && was.height === rect.height) return;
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
