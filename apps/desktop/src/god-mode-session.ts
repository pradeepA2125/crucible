/** God mode as the app runs it (god mode plan 5): entering, the Stage and the Bar, the feed
 *  of tiles, typed requests and leaving. Nothing here imports Electron; main.ts provides
 *  the window, the overlay view and the projects through the ports. */
import { randomUUID } from "node:crypto";
import type { VoiceThread } from "./voice/host.js";
import type { BackendReply, RequestOptions } from "./driver/bridge.js";
import { stepText, type DriverStep } from "./driver/steps.js";
import { pickTileThread, type GodModeChoices, type GodModeHistoryMessage, type ProjectFeed } from "./god-mode-protocol.js";
import { ANNOUNCE_BATCH_MS, ANNOUNCE_MAX_AGE_MS, AnnouncementDetector, announcementText, stillTrue,
  type AnnouncementEvent } from "./driver/announcements.js";

export interface DriverHostPort {
  backendRunning(): boolean;
  /** The runtime is installed and god mode has its own provider. */
  setUp(): Promise<boolean>;
  /** Start a paused driver backend. Throws a sentence for the user. */
  wake(): Promise<void>;
  driverThreadId(): Promise<string>;
  driverVoiceThread(): Promise<VoiceThread>;
  request(method: "GET" | "POST", path: string, options?: RequestOptions): Promise<BackendReply>;
  /** End the screen task, if there is one. Never rejects. */
  stopScreen(): Promise<void>;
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
  /** Say an announcement through god mode's voice session. False when there is none or it is
   *  already saying something; the session then shows the line itself. */
  say(text: string, isAboutCard: boolean): boolean;
  /** God mode's voice session is saying something or about to. */
  replying(): boolean;
  /** The project and chat the main window shows (only consulted while the Bar is up). */
  onScreen(): { projectId: string; threadId: string | null } | null;
  now(): number;
  /** The user's setting: always listening, or only while the talk key is held. */
  microphone(): GodModeChoices["microphone"];
  /** Whether the talk key means talking now. Told again and again, so a helper that stopped is asked
   *  once more; off ends a hold. */
  followTalkKey(isWanted: boolean): void;
}

const STARTING = "God mode is starting.";
const STOPPED = "God mode's backend stopped. Leave God mode and enter again to restart it.";
const NOT_SET_UP = "God mode needs its own provider. Choose God mode to set it up.";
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
  private step = "";
  private isOnScreen = false;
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
  // Announcements (plan 6): events wait here by chat until it is quiet.
  private readonly detector = new AnnouncementDetector();
  private readonly queued = new Map<string, AnnouncementEvent>();
  private firstQueuedAt: number | undefined;
  private announcing = true;
  /** The overlay's report: the user is not speaking and no typed request waits. */
  private overlayQuiet = true;
  private announced = 0;
  // Screen tasks (god mode eyes plan 1): the driver works on the Mac while the talk goes on.
  /** `/live` was read once since entering: a task that had ended, or a card that was open, by
   *  that first read is old news. */
  private screenRead = false;
  private readonly screenEnded = new Set<string>();
  /** The newest answer still waiting to be said. Untrusted text read off the screen. */
  private screenSummary = "";
  /** The approval card open at the last read, until it was announced. */
  private screenCard: ScreenCard | null = null;
  private readonly cardsAnnounced = new Set<string>();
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
    this.stuck = ""; this.notice = ""; this.projects = null; this.driverThreadId = null; this.busy = false; this.step = ""; this.isOnScreen = false; this.ran = false;
    this.forgetAnnouncements(); this.forgetScreen();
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

  /** The setting was changed; the running session goes by it at once. */
  microphoneChanged(): void { this.publish(); }

  leave(): void {
    if (this.mode() === "off") return;
    ++this.epoch;
    this.ports.followTalkKey(false);
    this.stopFeed?.(); this.stopFeed = undefined;
    this.ports.endVoice();
    // A screen task outlives the turn that started it: otherwise it goes on in the user's apps after
    // they left. Whatever the last read showed, because a task may have started since.
    void this.ports.driver()?.stopScreen();
    this.ports.keep(false);
    this.ports.view.hide();
    this.ports.feed.reset();
    this.projects = null; this.stuck = ""; this.notice = ""; this.historyWanted = false;
    this.forgetAnnouncements(); this.forgetScreen();
    this.window();
  }

  private forgetScreen(): void {
    this.screenRead = false; this.screenEnded.clear(); this.screenSummary = "";
    this.screenCard = null; this.cardsAnnounced.clear();
  }

  /** One successful read of the driver's screen task. */
  private observeScreen(task: ScreenTask | null): void {
    const first = !this.screenRead;
    this.screenRead = true;
    // A card already open on entering belongs to a task that leaving is still stopping.
    if (first && task?.card) this.cardsAnnounced.add(task.card.id);
    this.screenCard = task?.card && !this.cardsAnnounced.has(task.card.id) ? task.card : null;
    if (!task || isUnderWay(task) || this.screenEnded.has(task.id)) return;
    this.screenEnded.add(task.id);
    // A later task can start and end between two reads, so only the first read is history.
    // The user's own stop was already answered by the driver.
    if (!first && task.state !== "stopped") this.screenSummary = task.summary;
  }

  private forgetAnnouncements(): void {
    this.detector.reset(); this.queued.clear(); this.firstQueuedAt = undefined;
    this.announcing = true; this.overlayQuiet = true;
  }

  /** "Be quiet" and "speak up again" (the driver's set_announcements). False when god mode is off. */
  setAnnouncements(on: boolean): boolean {
    if (this.mode() === "off") return false;
    this.announcing = on;
    if (!on) { this.queued.clear(); this.firstQueuedAt = undefined; }
    this.publish();
    return true;
  }

  private queue(events: AnnouncementEvent[]): void {
    if (!this.announcing) return;
    for (const event of events) {
      // A newer outcome for a chat replaces the older; a card and an outcome are two parts.
      this.queued.set(`${event.threadId}|${event.kind === "card" ? "card" : "outcome"}`, event);
      this.firstQueuedAt ??= event.seenAt;
    }
  }

  /** The user fell silent, or started to speak. A card may have closed since the last read, so
   *  a waiting one is read again before it is announced. */
  private async quietChanged(quiet: boolean): Promise<void> {
    this.overlayQuiet = quiet;
    if (quiet && this.screenCard) await this.refresh();
    else this.flush();
  }

  /** Say what waits once nobody is talking: not the user, not Crucible, and the driver is
   *  not working on the user's request. A screen task's card goes first, since the task stands
   *  still until it is answered, then a screen answer: the user asked for both, so they never
   *  expire and "be quiet" does not drop them. Announcements also wait out their batch window. */
  private flush(): void {
    if (this.mode() === "off" || !this.overlayQuiet || this.busy || this.ports.replying()) return;
    if (this.screenCard) {
      const { id, title } = this.screenCard;
      this.screenCard = null;
      this.cardsAnnounced.add(id);
      // Never the title last: it may end in the name of a button, such as “OK”, and what the
      // microphone picks up of the last word would be heard as the user's answer.
      this.speak(`I need your approval. ${title} It's on the card.`, true);
      return;
    }
    if (this.screenSummary) {
      const summary = this.screenSummary;
      this.screenSummary = "";
      this.speak(summary);
      return;
    }
    if (!this.queued.size || this.firstQueuedAt === undefined) return;
    const now = this.ports.now();
    if (now - this.firstQueuedAt < ANNOUNCE_BATCH_MS) return;
    const feeds = this.projects ?? [], screen = this.mode() === "bar" ? this.ports.onScreen() : null;
    const items = [...this.queued.values()].filter(event => stillTrue(event, feeds) && now - event.seenAt <= ANNOUNCE_MAX_AGE_MS &&
      !(screen && event.projectId === screen.projectId && event.threadId === screen.threadId));
    this.queued.clear(); this.firstQueuedAt = undefined;
    if (items.length) this.speak(announcementText(items));
  }

  private speak(text: string, isAboutCard = false): void {
    if (this.ports.say(text, isAboutCard)) return;
    // No voice session to say it with: it is shown as Crucible's line.
    this.ports.view.post({ type: "godMode/history", page: "live", messages: [{ id: `announce-${++this.announced}`, role: "agent", text }] });
  }

  private async show(mode: "stage" | "bar"): Promise<void> {
    await this.ports.view.show(mode);
    this.window();
    await this.refresh();
  }

  private publish(): void {
    const mode = this.mode();
    if (mode === "off") return;
    const microphone = this.ports.microphone();
    // Before the state, so that a hold ends as a hold and not as something said to an open microphone.
    this.ports.followTalkKey(microphone === "hold");
    this.ports.view.post({ type: "godMode/state", microphone, mode, driverThreadId: this.driverThreadId, unavailable: this.unavailable,
      projects: this.projects, discussed: this.ports.feed.discussed(), notice: this.notice, busy: this.busy, step: this.step, screenTask: this.isOnScreen,
      announcements: this.announcing });
  }

  /** One read of every project and of the driver, pushed to the overlay. Never overlaps itself. */
  refresh(): Promise<void> {
    this.refreshing ??= this.read().finally(() => { this.refreshing = undefined; });
    return this.refreshing;
  }
  private async read(): Promise<void> {
    const epoch = this.epoch, driver = this.ports.driver();
    let projects = this.projects, fresh: ProjectFeed[] | undefined;
    try { projects = fresh = await this.ports.feed.poll(); }
    catch (error) { this.ports.log(`[god mode] the project feed failed: ${sentence(error, "unknown")}\n`); }
    let driverThreadId: string | null = null, unavailable = "", busy = false, step = "", isOnScreen = false;
    /** Undefined while `/live` was not read. */
    let task: ScreenTask | null | undefined;
    if (!driver) unavailable = "God mode is not available in this app.";
    else if (!driver.backendRunning()) unavailable = this.waking ? STARTING : this.stuck || (this.ran ? STOPPED : STARTING);
    else {
      this.ran = true;
      try { driverThreadId = await driver.driverThreadId(); this.stuck = ""; }
      catch (error) { unavailable = sentence(error, "God mode's conversation is unavailable."); }
      if (driverThreadId) {
        try {
          const live = await driver.request("GET", `/v1/chat/threads/${encodeURIComponent(driverThreadId)}/live`);
          const body = live.status === 200
            ? live.body as { turn_active?: unknown; driver_step?: unknown; screen_task?: unknown } | null : null;
          busy = body?.turn_active === true;
          if (body) task = screenTask(body.screen_task);
          // A screen task outlives the turn that started it, so its step shows either way.
          // The driver's own step is news only while the turn runs.
          step = screenStep(task);
          isOnScreen = !!task && isUnderWay(task);
          if (!step && busy) step = stepText(driverStep(body?.driver_step), projects ?? []);
        } catch { /* a missed read only delays the pill by one tick */ }
      }
    }
    if (epoch !== this.epoch || this.mode() === "off") return;
    this.projects = projects; this.driverThreadId = driverThreadId; this.unavailable = unavailable; this.busy = busy; this.step = step; this.isOnScreen = isOnScreen;
    // Only a read that succeeded is news; the detector keeps its baseline even while off.
    if (fresh) this.queue(this.detector.observe(fresh, this.ports.now()));
    if (task !== undefined) this.observeScreen(task);
    else this.screenCard = null; // it may have closed: announced only if the next read shows it
    this.publish();
    this.window();
    this.flush();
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
    if (type !== "godMode/ready" && type !== "godMode/history" && type !== "godMode/quiet" && this.notice) { this.notice = ""; this.publish(); }
    switch (type) {
      case "godMode/ready": await this.refresh(); return;
      case "godMode/quiet": await this.quietChanged(payload.quiet === true); return;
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
      if (failed) { reply(false, "God mode could not take that. Try again."); return; }
      if (!answer) {
        // A turn that only started a screen task says nothing: the overlay goes on showing "On it."
        // for as long as that task runs, so it has to know of it now. A read under way may be older.
        await this.refreshing;
        await this.refresh();
      }
      reply(true);
    } catch (error) {
      reply(false, sentence(error, "God mode could not take that. Try again."));
    }
  }
}

/** The open approval card as `/live` gives it: its title never quotes the screen. */
interface ScreenCard { id: string; title: string }
const SCREEN_STATES = ["running", "waiting", "paused", "done", "failed", "stopped"] as const;
interface ScreenTask { id: string; state: typeof SCREEN_STATES[number]; step: string; summary: string; card: ScreenCard | null }

/** The task has not ended: it works, or it needs the user. */
const isUnderWay = (task: ScreenTask): boolean => task.state === "running" || task.state === "waiting" || task.state === "paused";

/** What the Stage shows of a screen task; "" when it has nothing to show. */
function screenStep(task: ScreenTask | null | undefined): string {
  if (task?.state === "waiting") return "Waiting for you";
  if (task?.state === "paused") return "Paused";
  return task?.state === "running" && task.step ? `${task.step}…` : "";
}

/** The driver's `/live` screen task, if it has the expected shape. */
function screenTask(value: unknown): ScreenTask | null {
  if (!value || typeof value !== "object") return null;
  const { id, state: reported, step, summary, card } = value as Record<string, unknown>;
  const state = SCREEN_STATES.find(known => known === reported);
  if (!state || typeof id !== "string" || typeof step !== "string" || typeof summary !== "string") return null;
  return { id, state, step, summary, card: state === "waiting" ? screenCard(card) : null };
}

function screenCard(value: unknown): ScreenCard | null {
  if (!value || typeof value !== "object") return null;
  const { id, title } = value as Record<string, unknown>;
  return typeof id === "string" && typeof title === "string" && title.trim() ? { id, title } : null;
}

/** The driver's `/live` step, if it has the expected shape. */
function driverStep(value: unknown): DriverStep | null {
  if (!value || typeof value !== "object") return null;
  const { tool, project } = value as { tool?: unknown; project?: unknown };
  return typeof tool === "string" ? { tool, project: typeof project === "string" ? project : null } : null;
}
