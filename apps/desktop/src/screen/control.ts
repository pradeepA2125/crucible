/** Who is in control while god mode acts in other apps: taking over, stopping, and what the strip
 *  and the approval card show. Without Electron.
 *
 *  The helper has already stopped acting when it reports the user's input; this tells the backend
 *  and the user. Nothing here approves anything: only `decide`, called for the user's click, does. */
import { z } from "zod";
import type { Answer, BackendReply } from "../driver/bridge.js";
import type { ScreenHelper, ScreenHelperEvent, ScreenRequestType } from "./helper.js";
import { BAD_ARGUMENTS, driveArgs, noArgs, screenOps, type ScreenHandler } from "./ops.js";
import { cardView, screenRect, statusArgs, type CardView, type PauseReason, type ScreenRect, type Status, type StripView } from "./views.js";

export type ScreenBackendPath = "/v1/driver/screen/pause" | "/v1/driver/screen/resume"
  | "/v1/driver/screen/stop" | "/v1/driver/screen/decision";
export type { CardView, PauseReason, StripView };
export type CardDecision = "approve" | "reject" | "change";

const cardArgs = z.object({ card: cardView }).strict();

/** Where each element of a look is. Nothing else of it is kept here. */
const look = z.object({ elements: z.array(z.object({ id: z.string(), frame: screenRect.optional().catch(undefined) })) });

export interface ScreenSurface {
  status(view: StripView): void;
  card(view: CardView | null): void;
  /** The control about to be acted on: nothing of ours may lie over it, or the click is refused. */
  target?(rect: ScreenRect): void;
}
export interface ScreenControlPorts {
  post(path: ScreenBackendPath, body: Record<string, unknown>): Promise<BackendReply>;
  helper(): ScreenHelper | null;
  surface: ScreenSurface;
  /** Never given anything read from the screen. */
  log(text: string): void;
}

const IDLE: Status = { state: "idle", title: "", detail: "" };
const PAUSED: Record<PauseReason, string> = {
  user_input: "You’re using the mouse or keyboard",
  secure_input: "A password field is active. I’ll wait until you’re done",
};
const STOPPED: Answer = { ok: false, error: "The task was stopped." };
const NO_CARD: Answer = { ok: false, error: "The approval card could not be shown." };
const NO_STRIP: Answer = { ok: false, error: "The strip could not be shown." };
const REFUSED: Answer = { ok: false, error: BAD_ARGUMENTS };
/** How long to wait before a stop the backend didn't hear is sent again; then each poll does. */
const STOP_RETRY_MS = [1_000, 2_000, 5_000];
const DONE: Answer = { ok: true, result: {} };

/** Whether a request must not wait for the one under way: the backend's stop interrupts it. */
export function overtakes(op: string, args: Record<string, unknown>): boolean {
  return op === "screen.drive" && args.state === "off";
}

/** The card again, after an answer that may have arrived all the same. */
function withDoubt(view: CardView): CardView {
  const doubt = `Your first answer may already have counted. Check ${view.app} before you answer again.`;
  return view.note.includes(doubt) ? view : { ...view, note: view.note ? `${view.note} ${doubt}` : doubt };
}

type Heard = "yes" | "refused" | "unknown";

export class ScreenControl {
  private readonly carryOut: ScreenHandler;
  /** Rises when a task ends, so that an answer which comes later changes nothing. */
  private epoch = 0;
  /** A task drives, or shows something. */
  private active = false;
  /** Stopped here, and the backend may not know: what it still asks for is refused. */
  private stopped = false;
  /** Which stop is being told, so that an older one's retries end. */
  private stopCount = 0;
  private isTellingStop = false;
  private status: Status = IDLE;
  private card: { view: CardView; isDecided: boolean } | undefined;
  private hasRing = false;
  /** The helper rests for a card. */
  private isResting = false;
  private isUserPaused = false;
  private isSecureInput = false;
  private isResuming = false;
  private isTelling = false;
  /** The pause the backend knows of. */
  private told: PauseReason | null | "unknown" = null;
  private frames = new Map<string, ScreenRect>();

  constructor(private readonly ports: ScreenControlPorts) {
    this.carryOut = screenOps(ports.helper);
  }

  /** One request of the backend's screen lane. */
  handle(op: string, args: Record<string, unknown>): Promise<Answer> {
    switch (op) {
      case "screen.drive": return this.drive(args);
      case "screen.act": return this.act(args);
      case "screen.observe": return this.observe(args);
      case "screen.status": return Promise.resolve(this.showStatus(args));
      case "screen.card": return Promise.resolve(this.showCard(args));
      case "screen.card_clear": return Promise.resolve(this.closeCard(args));
      default: return this.carryOut(op, args);
    }
  }

  onHelperEvent(event: ScreenHelperEvent): void {
    if (!this.active) return;
    switch (event) {
      case "esc_twice": case "stopped":
        void this.stop();
        return;
      case "user_input":
        // Also while a card waits: the helper has paused, and only a Continue ends that.
        this.isUserPaused = true;
        break;
      case "secure_input": this.isSecureInput = true; break;
      case "secure_input_ended": this.isSecureInput = false; break;
    }
    this.pauseChanged();
  }

  /** Ends the task, whichever way the user asked for it. */
  async stop(): Promise<void> {
    this.stopped = true;
    // Written before anything else, so an action the helper hasn't begun never happens.
    this.tellHelper("halt");
    this.reset();
    const stop = ++this.stopCount;
    const task = this.epoch;
    await this.tellStop(stop, 0);
    // Not after the backend's own goodbye: a new task may be driving by now.
    if (this.stopCount !== stop || this.epoch !== task) return;
    // Only now: the helper's stop holds until the task is over.
    this.tellHelper("drive", { state: "off" });
  }

  /** A poll reached the backend, so a stop it didn't hear can. */
  polled(): void {
    if (this.stopped && !this.isTellingStop) void this.tellStop(this.stopCount, STOP_RETRY_MS.length);
  }

  /** The user's Continue. */
  async resume(): Promise<void> {
    if (!this.isUserPaused || this.isHeldBack || this.isResuming) return;
    const task = this.epoch;
    this.isResuming = true;
    // The helper first: the other way round, the backend's next action would be refused.
    const isResumed = await this.resumeHelper();
    this.isResuming = false;
    if (this.epoch !== task) return;
    if (!isResumed) {
      this.note("the task could not continue");
      await this.stop();
      return;
    }
    this.isUserPaused = false;
    this.render();
    await this.tellPause();
  }

  /** The user's click on a card. */
  async decide(cardId: string, decision: CardDecision, text?: string): Promise<void> {
    const card = this.card;
    if (!card || card.isDecided || card.view.id !== cardId) return;
    card.isDecided = true;
    this.render();
    this.clearRing();
    const heard = await this.post("/v1/driver/screen/decision",
      { card_id: cardId, decision, ...(text === undefined ? {} : { text }) }, "a decision did not reach the task", [200, 404]);
    if (this.card !== card) return;
    if (heard === "yes") {
      this.card = undefined;
      this.pauseChanged();
      return;
    }
    card.isDecided = false; // it still waits, so the user can answer again
    if (heard === "unknown") card.view = withDoubt(card.view);
    this.render();
    this.drawRing(card.view);
  }

  /** God mode's project closes, and its backend with it: no use telling that. */
  end(): void {
    if (!this.active && !this.stopped) return;
    this.tellHelper("halt");
    this.reset();
    this.stopped = false;
    this.tellHelper("drive", { state: "off" });
  }

  /** The backend can't be reached, so nobody is driving. */
  backendLost(): void {
    if (this.active) void this.stop();
  }

  /** A backend started. One still acting here is not its task, and it knows of no stop. */
  backendReady(): void {
    if (this.active) void this.stop();
    else this.stopped = false;
  }

  private get cardWaits(): boolean { return this.card !== undefined && !this.card.isDecided; }

  /** A pause is shown and told only when acting would go on: at a card the user is expected, and a
   *  Continue there would end the helper's rest. */
  private get isHeldBack(): boolean { return this.cardWaits || this.isResting; }

  private get pause(): PauseReason | null {
    if (this.isUserPaused) return "user_input";
    return this.isSecureInput ? "secure_input" : null;
  }

  private async drive(args: Record<string, unknown>): Promise<Answer> {
    const parsed = driveArgs.safeParse(args);
    if (!parsed.success) return REFUSED;
    if (parsed.data.state === "off") {
      this.tellHelper("halt"); // an action may be under way
      this.reset();
      this.stopped = false;
      return this.ports.helper()?.running ? this.carryOut("screen.drive", args) : DONE;
    }
    if (this.stopped) return STOPPED;
    this.active = true; // before asking: Esc can come before the answer
    if (parsed.data.state === "resting") {
      this.isResting = true;
      return this.carryOut("screen.drive", args);
    }
    const task = this.epoch;
    const answer = await this.carryOut("screen.drive", args);
    if (answer.ok && this.epoch === task) {
      this.isResting = false;
      this.pauseChanged();
    }
    return answer;
  }

  private async act(args: Record<string, unknown>): Promise<Answer> {
    if (this.stopped) return STOPPED;
    const task = this.epoch;
    this.clearTheWay(args.element);
    // An act that gets no answer ends its own task, never the one after it.
    const carryOut = screenOps(this.ports.helper, () => { if (this.epoch === task) void this.stop(); });
    const answer = await carryOut("screen.act", args);
    return this.epoch === task ? answer : STOPPED;
  }

  private async observe(args: Record<string, unknown>): Promise<Answer> {
    const task = this.epoch;
    const answer = await this.carryOut("screen.observe", args);
    if (answer.ok && this.epoch === task) {
      const seen = look.safeParse(answer.result);
      this.frames = new Map(seen.success ? seen.data.elements.flatMap(({ id, frame }) => frame ? [[id, frame]] : []) : []);
    }
    return answer;
  }

  private clearTheWay(element: unknown): void {
    const rect = typeof element === "string" ? this.frames.get(element) : undefined;
    if (!rect) return;
    // The helper checks for itself what lies over the control, so failing here only means a refusal there.
    try { this.ports.surface.target?.(rect); } catch { this.note("the strip could not be moved"); }
  }

  private async resumeHelper(): Promise<boolean> {
    const helper = this.ports.helper();
    if (!helper?.running) return false;
    try {
      await helper.request("resume", {});
      return true;
    } catch { return false; }
  }

  /** Tells the backend of a stop until it hears it or the task is over. */
  private async tellStop(stop: number, tries: number): Promise<void> {
    this.isTellingStop = true;
    const heard = await this.post("/v1/driver/screen/stop", {}, tries === 0 ? "the screen task could not be stopped" : null);
    this.isTellingStop = false;
    if (this.stopCount !== stop || !this.stopped) return;
    if (heard === "yes") {
      this.stopped = false;
      return;
    }
    const wait = STOP_RETRY_MS[tries];
    if (wait === undefined) return;
    setTimeout(() => { if (this.stopCount === stop && this.stopped) void this.tellStop(stop, tries + 1); }, wait).unref();
  }

  private showStatus(args: Record<string, unknown>): Answer {
    const parsed = statusArgs.safeParse(args);
    if (!parsed.success) return REFUSED;
    if (parsed.data.state === "idle") {
      this.reset();
      this.tellHelper("drive", { state: "off" });
      return DONE;
    }
    if (this.stopped) return STOPPED;
    this.active = true;
    this.status = parsed.data;
    if (this.render()) return DONE;
    // Nobody could see that something drives, or stop it with a click.
    void this.stop();
    return NO_STRIP;
  }

  private showCard(args: Record<string, unknown>): Answer {
    const parsed = cardArgs.safeParse(args);
    if (!parsed.success) return REFUSED;
    if (this.stopped) return STOPPED;
    this.active = true;
    this.clearRing();
    const card = { view: parsed.data.card, isDecided: false };
    this.card = card;
    if (!this.render()) {
      // Nobody could answer it.
      this.card = undefined;
      return NO_CARD;
    }
    this.drawRing(card.view);
    return DONE;
  }

  private closeCard(args: Record<string, unknown>): Answer {
    if (!noArgs.safeParse(args).success) return REFUSED;
    this.card = undefined;
    this.clearRing();
    this.pauseChanged();
    return DONE;
  }

  /** The task is over: nothing is shown and nothing it left behind counts for the next one. */
  private reset(): void {
    if (this.active) this.hasRing = true; // the task may have drawn one itself
    this.epoch++;
    this.active = false;
    this.isResting = false;
    this.status = IDLE;
    this.card = undefined;
    this.isUserPaused = this.isSecureInput = false;
    this.told = null;
    this.frames.clear();
    this.clearRing();
    this.render();
  }

  private pauseChanged(): void {
    this.render();
    void this.tellPause();
  }

  /** Brings the backend's pause in line with ours, one message at a time and in order. */
  private async tellPause(): Promise<void> {
    if (this.isTelling) return;
    this.isTelling = true;
    try {
      while (this.active && !this.isHeldBack && this.told !== this.pause) {
        const task = this.epoch, reason = this.pause;
        const heard = reason ? await this.post("/v1/driver/screen/pause", { reason }, "a pause did not reach the task")
          : await this.post("/v1/driver/screen/resume", {}, "a Continue did not reach the task");
        if (this.epoch !== task) continue;
        this.told = heard === "yes" ? reason : "unknown";
        if (heard === "yes" || this.pause !== reason) continue;
        if (!reason) {
          // The backend still waits; a Continue to click is the way out.
          this.isUserPaused = true;
          this.render();
        }
        return;
      }
    } finally { this.isTelling = false; }
  }

  private strip(): StripView {
    const reason = this.active && !this.isHeldBack ? this.pause : null;
    return reason ? { state: "paused", title: "Paused", detail: PAUSED[reason], reason } : { ...this.status, reason: null };
  }

  /** False when it could not be shown. A failing window must never keep a task from stopping. */
  private render(): boolean {
    try {
      this.ports.surface.status(this.strip());
      this.ports.surface.card(this.card && !this.card.isDecided ? this.card.view : null);
      return true;
    } catch {
      this.note("the strip or the card could not be shown");
      return false;
    }
  }

  private drawRing({ rect }: CardView): void {
    if (!rect || rect.width === 0 || rect.height === 0) return;
    this.hasRing = true;
    this.tellHelper("point", { rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height }, note: "", hold: true });
  }

  private clearRing(): void {
    if (!this.hasRing) return;
    this.hasRing = false;
    this.tellHelper("clear");
  }

  /** Written at once, answered whenever. Never starts a helper that isn't there. */
  private tellHelper(type: ScreenRequestType, args: Record<string, unknown> = {}): void {
    const helper = this.ports.helper();
    if (!helper?.running) return;
    // Its sentence can name what is on the screen, so only the request is logged.
    helper.request(type, args).catch(() => { this.note(`the screen helper did not carry out "${type}"`); });
  }

  /** `failure` is what to log, if anything. */
  private async post(path: ScreenBackendPath, body: Record<string, unknown>, failure: string | null, accepted = [200]): Promise<Heard> {
    try {
      const { status } = await this.ports.post(path, body);
      if (accepted.includes(status)) return "yes";
      if (failure) this.note(`${failure}: the backend answered ${status}`);
      return status < 500 ? "refused" : "unknown";
    } catch (error) {
      if (failure) this.note(`${failure}: ${error instanceof Error ? error.message : "unknown"}`);
      return "unknown";
    }
  }

  private note(text: string): void {
    try { this.ports.log(`[god mode] ${text}\n`); } catch { /* the log is a file and can fail */ }
  }
}
