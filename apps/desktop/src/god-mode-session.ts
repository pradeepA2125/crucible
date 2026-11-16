/** God mode as the app runs it (god mode plan 5): entering, the Stage and the Bar, the feed
 *  of tiles, typed requests and leaving. Nothing here imports Electron; main.ts provides
 *  the window, the overlay view and the projects through the ports. */
import { randomUUID } from "node:crypto";
import type { VoiceThread } from "./voice/host.js";
import type { BackendReply, RequestOptions } from "./driver/bridge.js";
import { pickTileThread, type GodModeHistoryMessage, type ProjectFeed } from "./god-mode-protocol.js";

export interface DriverHostPort {
  backendRunning(): boolean;
  /** The runtime is installed and god mode has its own provider. */
  setUp(): Promise<boolean>;
  /** Start a paused driver backend. Throws a sentence for the user. */
  wake(): Promise<void>;
  driverThreadId(): Promise<string>;
  driverVoiceThread(): Promise<VoiceThread>;
  request(method: "GET" | "POST", path: string, options?: RequestOptions): Promise<BackendReply>;
}
export interface GodModeSessionPorts {
  view: { mode(): "off" | "stage" | "bar"; show(mode: "stage" | "bar"): Promise<void>; hide(): void; post(payload: Record<string, unknown>): void };
  feed: { poll(): Promise<ProjectFeed[]>; discussed(): string | null; reset(): void };
  driver(): DriverHostPort | undefined;
  /** Keep god mode's backend from being paused for idleness while god mode is on. */
  keep(on: boolean): void;
  /** End god mode's own voice session, if it has one. */
  endVoice(): void;
  /** End a conversation's voice session: god mode takes the microphone. */
  endViewVoice(reason: string): void;
  /** Show a project's chat in the main window. Throws a sentence when it cannot. */
  openChat(projectId: string, threadId: string | undefined): Promise<void>;
  openProjectPicker(): Promise<void>;
  /** Settings › God mode. */
  openSettings(): void;
  postWindow(payload: Record<string, unknown>): void;
  every(ms: number, run: () => void): () => void;
  log(text: string): void;
}

const STARTING = "God mode is starting.";
const STOPPED = "God mode's backend stopped. Leave God mode and enter again to restart it.";
const NOT_SET_UP = "God mode needs its own provider. Set it up in Settings.";
const FEED_MS = 2000;
const sentence = (error: unknown, fallback: string): string => (error instanceof Error && error.message ? error.message : fallback);

/** The chat a tile opens: the same rule the tile's words come from. */
export function tileThread(feed: ProjectFeed): string | undefined {
  return pickTileThread(feed.threads ?? [])?.thread.threadId;
}

export class GodModeSession {
  private projects: ProjectFeed[] | null = null;
  private driverThreadId: string | null = null;
  private unavailable = "";
  private busy = false;
  private notice = "";
  private stopFeed: (() => void) | undefined;
  private refreshing: Promise<void> | undefined;
  private waking = false;
  /** The driver was seen running this session, so its absence now means it stopped. */
  private ran = false;
  /** The overlay asked for the saved exchange before the driver could answer. */
  private historyWanted = false;
  private stuck = "";
  private epoch = 0;
  constructor(private readonly ports: GodModeSessionPorts) {}

  mode(): "off" | "stage" | "bar" { return this.ports.view.mode(); }

  /** Whether the composer's God mode control can enter, and why not. */
  async availability(): Promise<{ available: boolean; reason: string }> {
    const driver = this.ports.driver();
    if (!driver) return { available: false, reason: "God mode is not available in this app." };
    try { return await driver.setUp() ? { available: true, reason: "" } : { available: false, reason: NOT_SET_UP }; }
    catch (error) { return { available: false, reason: sentence(error, NOT_SET_UP) }; }
  }
  private window(): void {
    this.ports.postWindow({ type: "desktop/godMode", mode: this.mode(), discussed: this.mode() === "off" ? null : this.ports.feed.discussed() });
  }
  /** Tell a freshly loaded main window where god mode stands. */
  announce(): void { this.window(); }

  async enter(): Promise<void> {
    if (this.mode() !== "off") { await this.show("stage"); return; }
    const driver = this.ports.driver();
    let setUp = false;
    if (driver) {
      try { setUp = await driver.setUp(); }
      // Settings › God mode says what is missing; the log keeps why it could not be read.
      catch (error) { this.ports.log(`[god mode] could not read whether god mode is set up: ${sentence(error, "unknown")}\n`); }
    }
    if (!driver || !setUp) { this.ports.openSettings(); return; }
    const epoch = ++this.epoch;
    this.ports.endViewVoice("God mode started.");
    this.ports.keep(true);
    this.stuck = ""; this.notice = ""; this.projects = null; this.driverThreadId = null; this.busy = false; this.ran = false;
    try { await this.ports.view.show("stage"); }
    catch (error) {
      // The overlay never loaded: god mode is not on, so nothing may stay kept for it.
      if (epoch === this.epoch) this.ports.keep(false);
      throw error;
    }
    if (epoch !== this.epoch) return;
    this.stopFeed = this.ports.every(FEED_MS, () => { void this.refresh(); });
    // The Stage shows at once (and Esc works) while the first read of every project runs.
    this.unavailable = driver.backendRunning() ? "" : STARTING;
    this.publish();
    this.window();
    if (!driver.backendRunning()) {
      this.waking = true;
      await this.refresh();
      try { await driver.wake(); }
      catch (error) { this.stuck = sentence(error, "God mode could not be started."); this.ports.log(`[god mode] ${this.stuck}\n`); }
      finally { this.waking = false; }
      if (epoch !== this.epoch) return;
    }
    await this.refresh();
  }

  leave(): void {
    if (this.mode() === "off") return;
    ++this.epoch;
    this.stopFeed?.(); this.stopFeed = undefined;
    this.ports.endVoice();
    this.ports.keep(false);
    this.ports.view.hide();
    this.ports.feed.reset();
    this.projects = null; this.stuck = ""; this.notice = ""; this.historyWanted = false;
    this.window();
  }

  private async show(mode: "stage" | "bar"): Promise<void> {
    await this.ports.view.show(mode);
    this.window();
    await this.refresh();
  }

  private publish(): void {
    const mode = this.mode();
    if (mode === "off") return;
    this.ports.view.post({ type: "godMode/state", mode, driverThreadId: this.driverThreadId, unavailable: this.unavailable,
      projects: this.projects, discussed: this.ports.feed.discussed(), notice: this.notice, busy: this.busy });
  }

  /** One read of every project and of the driver, pushed to the overlay. Never overlaps itself. */
  refresh(): Promise<void> {
    this.refreshing ??= this.read().finally(() => { this.refreshing = undefined; });
    return this.refreshing;
  }
  private async read(): Promise<void> {
    const epoch = this.epoch, driver = this.ports.driver();
    let projects = this.projects;
    try { projects = await this.ports.feed.poll(); }
    catch (error) { this.ports.log(`[god mode] the project feed failed: ${sentence(error, "unknown")}\n`); }
    let driverThreadId: string | null = null, unavailable = "", busy = false;
    if (!driver) unavailable = "God mode is not available in this app.";
    else if (!driver.backendRunning()) unavailable = this.waking ? STARTING : this.stuck || (this.ran ? STOPPED : STARTING);
    else {
      this.ran = true;
      try { driverThreadId = await driver.driverThreadId(); this.stuck = ""; }
      catch (error) { unavailable = sentence(error, "God mode's conversation is unavailable."); }
      if (driverThreadId) {
        try {
          const live = await driver.request("GET", `/v1/chat/threads/${encodeURIComponent(driverThreadId)}/live`);
          busy = live.status === 200 && (live.body as { turn_active?: unknown } | null)?.turn_active === true;
        } catch { /* a missed read only delays the pill by one tick */ }
      }
    }
    if (epoch !== this.epoch || this.mode() === "off") return;
    this.projects = projects; this.driverThreadId = driverThreadId; this.unavailable = unavailable; this.busy = busy;
    this.publish();
    this.window();
    if (driverThreadId && this.historyWanted) {
      this.historyWanted = false;
      await this.history(null);
    }
  }

  /** The driver did something for the user. Asked to open a chat, god mode steps aside. */
  observed(op: string, ok: boolean): void {
    if (this.mode() === "off") return;
    if (op === "open_chat" && ok && this.mode() === "stage") void this.show("bar").catch(error => this.ports.log(`[god mode] ${sentence(error, "bar")}\n`));
    else this.window();
  }

  async command(type: string, payload: Record<string, unknown>): Promise<void> {
    // A notice answers the user's last action; their next one replaces it.
    if (type !== "godMode/ready" && type !== "godMode/history" && this.notice) { this.notice = ""; this.publish(); }
    switch (type) {
      case "godMode/ready": await this.refresh(); return;
      case "godMode/expand": await this.show("stage"); return;
      case "godMode/leave": this.leave(); return;
      case "godMode/openProjectPicker": await this.ports.openProjectPicker(); await this.refresh(); return;
      case "godMode/openTile": {
        try {
          const feed = this.projects?.find(project => project.id === payload.projectId);
          if (!feed) throw new Error("That project is no longer open.");
          await this.ports.openChat(feed.id, tileThread(feed));
        } catch (error) {
          // The Stage stays and says why until the user does something else.
          this.notice = sentence(error, "That project could not be opened.");
          this.publish();
          throw error;
        }
        if (this.mode() !== "off") await this.show("bar");
        return;
      }
      case "godMode/history": await this.history(typeof payload.before === "number" ? payload.before : null); return;
      case "godMode/type": await this.typed(String(payload.requestId), String(payload.text)); return;
      default: throw new Error("God mode does not know that command.");
    }
  }

  /** A page of the saved exchange. Every request for an earlier page is answered, even with
   *  nothing, so the overlay can ask again; the newest page waits for the driver if it must. */
  private async history(before: number | null): Promise<void> {
    const page = before === null ? "newest" as const : "older" as const;
    const unchanged = () => { if (page === "older") this.ports.view.post({ type: "godMode/history", page, messages: [], nextBefore: before }); };
    const driver = this.ports.driver();
    if (!driver?.backendRunning()) { if (page === "newest") this.historyWanted = true; else unchanged(); return; }
    try {
      const threadId = await driver.driverThreadId();
      const reply = await driver.request("GET", `/v1/chat/threads/${encodeURIComponent(threadId)}/page`,
        { query: { limit: 20, ...(before !== null ? { before } : {}) } });
      if (reply.status !== 200) throw new Error(`the backend answered ${reply.status}`);
      const body = (typeof reply.body === "object" && reply.body !== null ? reply.body : {}) as
        { messages?: Array<{ index?: unknown; role?: unknown; text?: unknown }>; next_before?: unknown };
      const messages: GodModeHistoryMessage[] = (Array.isArray(body.messages) ? body.messages : [])
        .filter(message => typeof message.index === "number" && typeof message.text === "string" && message.text.trim())
        .map(message => ({ id: `m${message.index as number}`, role: message.role === "user" ? "user" as const : "agent" as const, text: message.text as string }))
        .reverse();
      this.ports.view.post({ type: "godMode/history", page, messages, nextBefore: typeof body.next_before === "number" ? body.next_before : null });
    } catch (error) {
      // The exchange is context, not the task: the Stage works without it, so log and move on.
      this.ports.log(`[god mode] the earlier exchange could not be read: ${sentence(error, "unknown")}\n`);
      unchanged();
    }
  }

  /** Typed words when no voice session runs: the user's words, exactly as speech would be. */
  private async typed(requestId: string, text: string): Promise<void> {
    const reply = (ok: boolean, error?: string) => this.ports.view.post({ type: "godMode/typed", requestId, ok, ...(error ? { error } : {}) });
    const driver = this.ports.driver();
    try {
      if (!driver?.backendRunning()) throw new Error(STARTING);
      const thread = await driver.driverVoiceThread(), signal = AbortSignal.timeout(15000);
      const snapshot = await thread.snapshot(signal);
      if (snapshot.active && snapshot.turnId && snapshot.processId) {
        await thread.submit({ message_id: randomUUID(), text, intent: "steer", expected_turn_id: snapshot.turnId,
          expected_process_id: snapshot.processId }, signal);
        reply(true);
        return;
      }
      const lines: GodModeHistoryMessage[] = [{ id: `typed-${requestId}-you`, role: "user", text }];
      const show = () => this.ports.view.post({ type: "godMode/history", page: "live", messages: [...lines] });
      let answer = "", failed = false;
      show();
      await thread.sendIdle(text, undefined, {
        chunk: chunk => { answer += chunk; lines[1] = { id: `typed-${requestId}-crucible`, role: "agent", text: answer }; show(); },
        finish: () => {}, recover: () => { failed = true; },
      });
      if (failed) reply(false, "God mode could not take that. Try again."); else reply(true);
    } catch (error) {
      reply(false, sentence(error, "God mode could not take that. Try again."));
    }
  }
}
