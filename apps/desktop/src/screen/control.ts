/** Who is in control while god mode acts in other apps: taking over, stopping, and what the strip
 *  and the approval card show. Without Electron.
 *
 *  The helper has already stopped acting when it reports the user's input; this tells the backend
 *  and the user. Nothing here approves anything: only `decide`, called for the user's click, does. */
import { z } from "zod";
import type { Answer, BackendReply } from "../driver/bridge.js";
import type { ScreenHelper, ScreenHelperEvent, ScreenRequestType } from "./helper.js";
import { BAD_ARGUMENTS, driveArgs, noArgs, screenOps, type ScreenHandler } from "./ops.js";

export type ScreenBackendPath = "/v1/driver/screen/pause" | "/v1/driver/screen/resume"
  | "/v1/driver/screen/stop" | "/v1/driver/screen/decision";
/** Why acting is paused. Only `user_input` needs a Continue; a password field ends by itself. */
export type PauseReason = "user_input" | "secure_input";
export type CardDecision = "approve" | "reject" | "change";

const statusArgs = z.object({
  state: z.enum(["driving", "waiting", "paused", "idle"]), title: z.string(), detail: z.string(),
}).strict();
const length = z.number().finite().nonnegative();
const cardView = z.object({
  id: z.string().min(1),
  kind: z.enum(["send", "delete", "buy", "share", "other"]),
  title: z.string(), approve: z.string().min(1), reject: z.string().min(1), app: z.string(),
  facts: z.array(z.tuple([z.string(), z.string()])),
  content: z.array(z.string()),
  /** The control it is about, in the helper's screen coordinates (top-left of the primary screen). */
  rect: z.object({ x: z.number().finite(), y: z.number().finite(), width: length, height: length }).strict().nullable(),
  /** Shown above the content; empty when there is nothing to say. */
  note: z.string(),
}).strict();
const cardArgs = z.object({ card: cardView }).strict();

type Status = z.infer<typeof statusArgs>;
export type CardView = z.infer<typeof cardView>;
/** `idle` hides the strip. `reason` is set only while paused. */
export interface StripView extends Status { reason: PauseReason | null }

export interface ScreenSurface {
  status(view: StripView): void;
  card(view: CardView | null): void;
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
const CARD_WAITS: Answer = { ok: false, error: "An approval card is waiting." };
const NO_CARD: Answer = { ok: false, error: "The approval card could not be shown." };
const REFUSED: Answer = { ok: false, error: BAD_ARGUMENTS };
const DONE: Answer = { ok: true, result: {} };

export class ScreenControl {
  private readonly carryOut: ScreenHandler;
  /** Rises when a task ends, so that an answer which comes later changes nothing. */
  private epoch = 0;
  /** A task drives, or shows something. */
  private active = false;
  /** Stopped here, and the backend may not know: what it still asks for is refused. */
  private stopped = false;
  private status: Status = IDLE;
  private card: { view: CardView; isDecided: boolean } | undefined;
  private hasRing = false;
  private isUserPaused = false;
  private isSecureInput = false;
  private isResuming = false;
  private isTelling = false;
  /** The pause the backend knows of. */
  private told: PauseReason | null | "unknown" = null;

  constructor(private readonly ports: ScreenControlPorts) {
    this.carryOut = screenOps(ports.helper);
  }

  /** One request of the backend's screen lane. */
  handle(op: string, args: Record<string, unknown>): Promise<Answer> {
    switch (op) {
      case "screen.drive": return this.drive(args);
      case "screen.act": return this.stopped ? Promise.resolve(STOPPED) : this.carryOut(op, args);
      case "screen.resume": return this.resumeForBackend(args);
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
        // The user is at the card then, and the helper doesn't watch for it.
        if (this.cardWaits) return;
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
    const task = this.epoch;
    const isTold = await this.post("/v1/driver/screen/stop", {}, "the screen task could not be stopped");
    // The backend's own goodbye came first; a new task may be driving by now.
    if (this.epoch !== task || !this.stopped) return;
    // Only now: the helper's stop holds until the task is over.
    this.tellHelper("drive", { state: "off" });
    this.stopped = !isTold;
  }

  /** The user's Continue. */
  async resume(): Promise<void> {
    if (!this.isUserPaused || this.cardWaits || this.isResuming) return;
    const task = this.epoch;
    this.isResuming = true;
    // The helper first: the other way round, the backend's next action would be refused.
    const answer = await this.carryOut("screen.resume", {}).catch((): Answer => STOPPED).finally(() => { this.isResuming = false; });
    if (this.epoch !== task) return;
    if (!answer.ok) {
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
    const isHeard = await this.post("/v1/driver/screen/decision",
      { card_id: cardId, decision, ...(text === undefined ? {} : { text }) }, "a decision did not reach the task", [200, 404]);
    if (this.card !== card) return;
    if (isHeard) {
      this.card = undefined;
      this.pauseChanged();
      return;
    }
    card.isDecided = false; // it still waits, so the user can answer again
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

  private get pause(): PauseReason | null {
    if (this.isUserPaused) return "user_input";
    return this.isSecureInput ? "secure_input" : null;
  }

  private async drive(args: Record<string, unknown>): Promise<Answer> {
    const parsed = driveArgs.safeParse(args);
    if (!parsed.success) return REFUSED;
    if (parsed.data.state === "off") {
      this.reset();
      this.stopped = false;
      return this.ports.helper()?.running ? this.carryOut("screen.drive", args) : DONE;
    }
    if (this.stopped) return STOPPED;
    this.active = true; // before asking: Esc can come before the answer
    return this.carryOut("screen.drive", args);
  }

  private async resumeForBackend(args: Record<string, unknown>): Promise<Answer> {
    if (!noArgs.safeParse(args).success) return REFUSED;
    if (this.stopped) return STOPPED;
    // It would turn the helper's rest into acting.
    if (this.cardWaits) return CARD_WAITS;
    const task = this.epoch;
    const answer = await this.carryOut("screen.resume", args);
    if (answer.ok && this.epoch === task) {
      this.isUserPaused = false;
      this.told = null; // it asked for this itself
      this.pauseChanged();
    }
    return answer;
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
    this.render();
    return DONE;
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
    this.epoch++;
    this.active = false;
    this.status = IDLE;
    this.card = undefined;
    this.isUserPaused = this.isSecureInput = false;
    this.told = null;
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
      while (this.active && !this.cardWaits && this.told !== this.pause) {
        const task = this.epoch, reason = this.pause;
        const isTold = reason ? await this.post("/v1/driver/screen/pause", { reason }, "a pause did not reach the task")
          : await this.post("/v1/driver/screen/resume", {}, "a Continue did not reach the task");
        if (this.epoch !== task) continue;
        this.told = isTold ? reason : "unknown";
        if (isTold) continue;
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
    const reason = this.active && !this.cardWaits ? this.pause : null;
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

  private async post(path: ScreenBackendPath, body: Record<string, unknown>, failure: string, accepted = [200]): Promise<boolean> {
    try {
      const { status } = await this.ports.post(path, body);
      if (accepted.includes(status)) return true;
      this.note(`${failure}: the backend answered ${status}`);
    } catch (error) {
      this.note(`${failure}: ${error instanceof Error ? error.message : "unknown"}`);
    }
    return false;
  }

  private note(text: string): void {
    try { this.ports.log(`[god mode] ${text}\n`); } catch { /* the log is a file and can fail */ }
  }
}
