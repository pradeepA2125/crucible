import { randomUUID } from "node:crypto";
import { APP_ORIGIN, CHANNEL, parseEnvelope, type BridgeContext } from "./contract.js";
import { assertSender } from "./security.js";
import { godModeBounds, godModeCommands, type GodModeFrame, type Rect } from "./god-mode-protocol.js";
export { godModeBounds } from "./god-mode-protocol.js";

/** The part of Electron's WebContentsView this uses. */
export interface OverlayNative {
  webContents: { id: number; mainFrame: unknown; send(channel: string, value: unknown): void; focus(): void;
    loadURL(url: string): Promise<unknown>; close(): void };
  setBounds(rect: Rect): void;
  setBackgroundColor(color: string): void;
}
interface Event { sender: { id: number }; senderFrame: { url: string } | null }
interface Ports {
  create(): OverlayNative;
  attach(view: OverlayNative): void;
  detach(view: OverlayNative): void;
  theme(): Record<string, unknown>;
  /** Carries out one god mode command. A thrown error is shown to the user on the Stage. */
  command(type: string, payload: Record<string, unknown>): Promise<void>;
}
const ONLY = "This document only controls God mode.";

/** God mode's own document, layered over the main window. Switching projects reloads the
 *  main window's document; this one is separate, so the voice session it owns keeps running.
 *  Separate document, separate authority: it can send the god mode commands and nothing else. */
export class GodModeView {
  private current: { view: OverlayNative; context: BridgeContext; sequence: number } | undefined;
  private shown: "off" | "stage" | "bar" = "off";
  private placed: { frame: GodModeFrame; window: { width: number; height: number } } | undefined;
  constructor(private readonly ports: Ports) {}

  mode(): "off" | "stage" | "bar" { return this.shown; }
  owns(id: number): boolean { return this.current?.view.webContents.id === id; }
  contentsId(): number | undefined { return this.current?.view.webContents.id; }

  private place(): void {
    const s = this.current;
    if (!s || this.shown === "off") return;
    s.view.setBounds(this.placed ? godModeBounds(this.shown, this.placed.frame, this.placed.window) : { x: 0, y: 0, width: 0, height: 0 });
  }
  /** The main window's latest layout; the overlay follows it. */
  frame(frame: GodModeFrame, window: { width: number; height: number }): void {
    this.placed = { frame, window };
    this.place();
  }

  async show(mode: "stage" | "bar"): Promise<void> {
    if (this.current) {
      this.shown = mode; this.place();
      if (mode === "stage") this.current.view.webContents.focus();
      return;
    }
    const view = this.ports.create();
    const s = { view, context: { v: 1 as const, clientId: randomUUID(), viewId: randomUUID(), projectId: null, threadId: null, processId: null }, sequence: 0 };
    this.current = s; this.shown = mode;
    view.setBackgroundColor("#00000000");
    this.ports.attach(view);
    this.place();
    try { await view.webContents.loadURL(`${APP_ORIGIN}/god-mode.html`); }
    catch (error) { if (this.current === s) this.hide(); throw error; }
    if (this.current === s && this.shown === "stage") view.webContents.focus();
  }

  hide(): void {
    const s = this.current;
    this.current = undefined; this.shown = "off";
    if (!s) return;
    this.ports.detach(s.view);
    s.view.webContents.close();
  }

  private sender(event: Event) {
    const s = this.current;
    if (!s) throw new Error("God mode is closed.");
    assertSender({ id: event.sender.id, frameIsMain: event.senderFrame === s.view.webContents.mainFrame, url: event.senderFrame?.url ?? "" }, s.view.webContents.id);
    if (new URL(event.senderFrame!.url).pathname !== "/god-mode.html") throw new Error(ONLY);
    return s;
  }
  bootstrap(event: Event): BridgeContext { return { ...this.sender(event).context }; }

  post(payload: Record<string, unknown>): void {
    const s = this.current;
    if (!s) return;
    s.view.webContents.send(CHANNEL.event, { context: { ...s.context }, payload });
  }
  broadcastTheme(): void { this.post(this.ports.theme()); }
  /** A raw channel message for the overlay (voice events travel outside the command bridge). */
  send(channel: string, value: unknown): void { this.current?.view.webContents.send(channel, value); }

  async handle(event: Event, raw: unknown): Promise<{ error?: string }> {
    try {
      const s = this.sender(event), message = parseEnvelope(raw, s.context, s.sequence);
      s.sequence = message.sequence;
      const type = message.payload.type;
      if (type === "themeReady") { this.post(this.ports.theme()); return {}; }
      if (!(type in godModeCommands)) throw new Error(ONLY);
      await this.ports.command(type, message.payload);
      return {};
    } catch (error) {
      // A tile that cannot open is shown on the Stage by the session, which keeps it there.
      return { error: error instanceof Error && error.name !== "ZodError" ? error.message : "God mode could not do that." };
    }
  }
}
