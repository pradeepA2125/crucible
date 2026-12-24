import { randomUUID } from "node:crypto";
import type { BrowserWindow, BrowserWindowConstructorOptions, WebPreferences } from "electron";
import { APP_ORIGIN, CHANNEL, parseEnvelope, type BridgeContext } from "./contract.js";
import { assertSender } from "./security.js";
import type { ScreenSurface, StripView } from "./screen/control.js";
import { CLICK_GUARD_MS, type ScreenMessage, type Size } from "./screen/messages.js";
import { MARGIN, STRIP_MAX_WIDTH, centre, placeStrip, type Point, type Rect, type StripSide } from "./screen/surface.js";

/** The part of Electron's BrowserWindow this uses. */
export interface PanelNative {
  contents: { id: number; mainFrame: unknown; send(channel: string, value: unknown): void; loadURL(url: string): Promise<unknown>; zoomFactor(): number };
  setBounds(rect: Rect): void;
  showInactive(): void;
  isVisible(): boolean;
  destroy(): void;
  /** Its document crashed, or somebody closed it. */
  onGone(listener: () => void): void;
  onHidden(listener: () => void): void;
}
interface Event { sender: { id: number }; senderFrame: { url: string } | null }
interface Control { stop(why?: string): Promise<void>; resume(): Promise<void> }
interface Ports {
  create(): PanelNative;
  control(): Control | undefined;
  theme(): Record<string, unknown>;
  cursor(): Point;
  /** The usable area, without menu bar and Dock, of the display nearest to a point. */
  workAreaAt(point: Point): Rect;
  log(text: string): void;
}
interface Panel {
  native: PanelNative; context: BridgeContext; sequence: number;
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
export function panelOptions(webPreferences: WebPreferences): BrowserWindowConstructorOptions {
  return { type: "panel", show: false, frame: false, transparent: true, backgroundColor: "#00000000", hasShadow: true,
    resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false, closable: false,
    focusable: false, acceptFirstMouse: true, skipTaskbar: true, hiddenInMissionControl: true,
    title: "Crucible is driving",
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
    showInactive: () => { ifAlive(() => { window.showInactive(); window.invalidateShadow(); }); },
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
/** A stopped strip stays this long, or the second click of a double click
 *  would land in the app underneath. */
const LINGER_MS = 300;
/** After a pause the strip stays where it is: the user is on the way to Stop. */
const HOLD_MS = 600;
/** Until the strip has said how big it is. */
const STRIP_SIZE: Size = { width: 420, height: 40 };
const isSameRect = (a: Rect, b: Rect) => a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
const IDLE: StripView = { state: "idle", title: "", detail: "", reason: null };
const COMMANDS: ReadonlySet<string> = new Set(["screen/ready", "screen/painted", "screen/stop", "screen/continue"]);

/** The strip: a small window over every app, made when a task starts and gone when it ends. It never
 *  takes the keyboard from the app in front.
 *
 *  A separate document with separate authority: it can stop or continue the task. If it can't be
 *  shown, the task ends, because nobody could stop it. */
export class StripWindow implements ScreenSurface {
  private panel: Panel | undefined;
  private strip: StripView = IDLE;
  /** The control being acted on. */
  private acting: Rect | null = null;
  private side: StripSide = "top";
  private area: Rect | undefined;
  /** Its right edge. Stop sits there and must not move while the user aims at it, whatever the
   *  strip says meanwhile. */
  private right: number | null = null;
  private pausedAt: number | undefined;

  constructor(private readonly ports: Ports) {}

  owns(id: number): boolean { return this.panel?.native.contents.id === id; }

  status(view: StripView): void {
    const isSame = view.state === this.strip.state && view.title === this.strip.title
      && view.detail === this.strip.detail && view.reason === this.strip.reason;
    if (view.state === "paused" && this.strip.state !== "paused") {
      this.pausedAt = Date.now();
      setTimeout(() => { if (this.panel) this.arrange(); }, HOLD_MS).unref();
    }
    this.strip = view;
    if (view.state === "idle") { this.settle(); return; }
    if (this.panel && isSame) return;
    this.present(this.open());
  }

  /** The window goes with its task, once the last click on it is over. */
  private settle(): void {
    if (this.strip.state !== "idle" || !this.panel || this.panel.lingerTimer) return;
    this.acting = null; this.area = this.pausedAt = undefined; this.right = null; this.side = "top";
    this.discard(this.panel);
  }

  target(rect: Rect): void {
    this.acting = rect;
    this.arrange();
  }

  displaysChanged(): void {
    this.area = undefined; this.right = null;
    this.arrange();
  }

  bootstrap(event: Event): BridgeContext { return { ...this.sender(event).context }; }
  broadcastTheme(): void { if (this.panel) this.post(this.panel, this.ports.theme()); }

  async handle(event: Event, raw: unknown): Promise<{ error?: string }> {
    try {
      const panel = this.sender(event), message = parseEnvelope(raw, panel.context, panel.sequence);
      panel.sequence = message.sequence;
      const { type, ...payload } = message.payload;
      if (type === "themeReady") { this.post(panel, this.ports.theme()); return {}; }
      if (!COMMANDS.has(type)) throw new Error(ONLY);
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
        await this.ports.control()?.stop("Stop on the strip");
        return;
      case "screen/continue":
        if (this.strip.reason === "user_input" && this.canClick(panel, payload.revision)) await this.ports.control()?.resume();
        return;
    }
  }

  /** Only for the content the user could see when they clicked, and not in its first moment. */
  private canClick(panel: Panel, revision: unknown): boolean {
    return revision === panel.revision && revision === panel.paintedRevision && panel.shownAt !== undefined && Date.now() - panel.shownAt >= CLICK_GUARD_MS;
  }

  private linger(panel: Panel): void {
    clearTimeout(panel.lingerTimer);
    panel.lingerTimer = setTimeout(() => { this.endLinger(panel); }, LINGER_MS);
  }

  private endLinger(panel: Panel): void {
    clearTimeout(panel.lingerTimer);
    panel.lingerTimer = undefined;
    if (this.isOpen(panel)) this.settle();
  }

  private open(): Panel {
    if (this.panel) return this.panel;
    const native = this.ports.create();
    const panel: Panel = { native, sequence: 0, isReady: false, revision: 0, paintedRevision: 0, size: undefined, bounds: undefined, shownAt: undefined, paintTimer: undefined, lingerTimer: undefined,
      context: { v: 1, clientId: randomUUID(), viewId: randomUUID(), projectId: null, threadId: null, processId: null } };
    this.panel = panel;
    native.onGone(() => { this.failed(panel); });
    // Hiding the whole app (Cmd-H) takes it along, but the task goes on and must stay stoppable.
    native.onHidden(() => {
      if (panel.shownAt === undefined) return;
      setTimeout(() => { if (this.isOpen(panel) && panel.shownAt !== undefined && !native.isVisible()) this.show(panel); }, RETURN_AFTER_MS).unref();
    });
    native.contents.loadURL(`${APP_ORIGIN}/screen.html`).catch(() => { this.failed(panel); });
    return panel;
  }

  /** Forgotten first: destroying it reports it as gone. */
  private discard(panel: Panel): void {
    if (this.isOpen(panel)) this.panel = undefined;
    clearTimeout(panel.paintTimer);
    clearTimeout(panel.lingerTimer);
    panel.native.destroy();
  }

  private isOpen(panel: Panel): boolean { return this.panel === panel; }

  private failed(panel: Panel): void {
    if (!this.isOpen(panel)) return;
    // Forgotten first, as stopping can show things at once. Then stopped before anything that can
    // fail: without this window, nobody could stop the task.
    this.panel = undefined;
    void this.ports.control()?.stop("the strip window failed");
    this.discard(panel);
    try {
      this.ports.log("[god mode] the strip window could not be shown\n");
    } catch { /* The task has been stopped; only the note about it is lost. */ }
  }

  /** Gives the document what it should show. It answers when that is painted. */
  private present(panel: Panel): void {
    clearTimeout(panel.paintTimer);
    if (this.strip.state !== "idle") panel.paintTimer = setTimeout(() => { this.failed(panel); }, PAINT_LIMIT_MS);
    panel.revision++;
    if (!panel.isReady) return;
    const zoom = panel.native.contents.zoomFactor(), max = this.room();
    this.post(panel, { type: "screen/strip", revision: panel.revision,
      max: { width: Math.floor(max.width / zoom), height: Math.floor(max.height / zoom) }, strip: this.strip });
  }

  private room(): Size {
    const area = this.display(), toTheLeft = this.right === null ? area.width : this.right - area.x - MARGIN;
    return { width: Math.min(STRIP_MAX_WIDTH, area.width * 0.94, toTheLeft), height: area.height };
  }

  private painted(panel: Panel, size: Size): void {
    clearTimeout(panel.paintTimer);
    if (this.strip.state === "idle") return;
    panel.paintedRevision = panel.revision;
    const zoom = panel.native.contents.zoomFactor();
    panel.size = { width: Math.ceil(size.width * zoom), height: Math.ceil(size.height * zoom) };
    this.arrange();
    if (panel.shownAt === undefined) this.show(panel);
    else this.startGuard(panel); // it changed in place, and a button may be new
  }

  private show(panel: Panel): void {
    panel.native.showInactive();
    this.startGuard(panel);
  }

  private startGuard(panel: Panel): void {
    panel.shownAt = Date.now();
    this.post(panel, { type: "screen/visible", revision: panel.revision });
  }

  /** The display with the control being acted on, else the one the task is on, else the user's. While
   *  the strip is held it stays on its own. */
  private display(): Rect {
    const { acting } = this;
    if (acting && acting.width > 0 && acting.height > 0 && !(this.area && this.isHeld)) {
      const area = this.ports.workAreaAt(centre(acting));
      if (!this.area || !isSameRect(this.area, area)) { this.area = area; this.right = null; }
    }
    return this.area ??= this.ports.workAreaAt(this.ports.cursor());
  }

  private arrange(): void {
    const area = this.display(), { panel } = this;
    if (!panel?.size) return;
    const placed = placeStrip(panel.size, area, this.isHeld ? null : this.acting, this.side, this.right);
    this.side = placed.side;
    this.right = placed.rect.x + placed.rect.width;
    this.move(panel, placed.rect);
  }

  private get isHeld(): boolean {
    return this.strip.state === "paused" || (this.pausedAt !== undefined && Date.now() - this.pausedAt < HOLD_MS);
  }

  private move(panel: Panel, rect: Rect): void {
    if (panel.bounds && isSameRect(panel.bounds, rect)) return;
    panel.bounds = rect;
    panel.native.setBounds(rect);
    if (panel.shownAt !== undefined) this.startGuard(panel); // another button may be under the pointer now
  }

  private sender(event: Event): Panel {
    const { panel } = this;
    if (panel?.native.contents.id !== event.sender.id) throw new Error("The screen task is over.");
    assertSender({ id: event.sender.id, frameIsMain: event.senderFrame === panel.native.contents.mainFrame, url: event.senderFrame?.url ?? "" }, panel.native.contents.id);
    if (new URL(event.senderFrame!.url).pathname !== "/screen.html") throw new Error(ONLY);
    return panel;
  }

  private post(panel: Panel, payload: ScreenMessage | Record<string, unknown>): void {
    panel.native.contents.send(CHANNEL.event, { context: { ...panel.context }, payload });
  }
}
