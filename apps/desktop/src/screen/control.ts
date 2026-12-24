/** Who is in control while god mode acts in other apps: taking over, stopping, and what the strip
 *  shows. Without Electron.
 *
 *  The helper has already stopped acting when it reports the user's input; this tells the backend
 *  and the user. Before something is sent or deleted the backend counts down on the strip, and that
 *  is the user's time to stop it: by click, by Esc or by voice. */
import { z } from "zod";
import type { Answer, BackendReply } from "../driver/bridge.js";
import type { ScreenHelper, ScreenHelperEvent, ScreenRequestType, UserInputKind } from "./helper.js";
import { BAD_ARGUMENTS, driveArgs, noArgs, screenOps, type ScreenHandler } from "./ops.js";
import { screenRect, statusArgs, type PauseReason, type ScreenRect, type Status, type StripView } from "./views.js";

export type ScreenBackendPath = "/v1/driver/screen/pause" | "/v1/driver/screen/resume"
  | "/v1/driver/screen/stop";
export type { PauseReason, StripView };

/** Where each element of a look is. Nothing else of it is kept here. */
const look = z.object({ elements: z.array(z.object({ id: z.string(), frame: screenRect.optional().catch(undefined) })) });

export interface ScreenSurface {
  status(view: StripView): void;
  /** The control about to be acted on: nothing of ours may lie over it, or the click is refused. */
  target?(rect: ScreenRect): void;
}
export interface ScreenControlPorts {
  post(path: ScreenBackendPath, body: Record<string, unknown>): Promise<BackendReply>;
  helper(): ScreenHelper | null;
  surface: ScreenSurface;
  /** The user can see the strip and stop what it announces. */
  isUserThere(): boolean;
  /** Never given anything read from the screen. */
  log(text: string): void;
}

const IDLE: Status = { state: "idle", title: "", detail: "" };
const PAUSED: Record<PauseReason, string> = {
  user_input: "You’re using the mouse or keyboard",
  secure_input: "A password field is active. I’ll wait until you’re done",
};
const STOPPED: Answer = { ok: false, error: "The task was stopped." };
const NO_STRIP: Answer = { ok: false, error: "The strip could not be shown." };
/** How long what is announced waits for words that began before it: until they are understood, but
 *  never longer. A held talk key can take a whole sentence. */
const SPEECH_POLL_MS = 50, SPEECH_MS = 4_000, HOLD_MS = 15_000, HEARD_MS = 500;
const REFUSED: Answer = { ok: false, error: BAD_ARGUMENTS };
/** How long to wait before a stop the backend didn't hear is sent again; then each poll does. */
const STOP_RETRY_MS = [1_000, 2_000, 5_000];
const DONE: Answer = { ok: true, result: {} };

/** Whether a request must not wait for the one under way: the backend's stop interrupts it. */
export function overtakes(op: string, args: Record<string, unknown>): boolean {
  return op === "screen.drive" && args.state === "off";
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
  /** God mode's voice session hears the user: it runs, and its microphone is on. */
  private isListening = false;
  /** Until then somebody may be saying "stop". */
  private speakingUntil = 0;
  private hasRing = false;
  private hasAskedForPictures = false;
  private isUserPaused = false;
  private isSecureInput = false;
  private isResuming = false;
  private isTelling = false;
  /** Settled once the backend has been told of the latest pause or its end. */
  private telling: Promise<void> = Promise.resolve();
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
      case "screen.picture": return this.takePicture(args);
      case "screen.presence": return this.tellPresence(args);
      default: return this.carryOut(op, args);
    }
  }

  onHelperEvent(event: ScreenHelperEvent, input?: UserInputKind): void {
    if (!this.active) return;
    switch (event) {
      case "esc_twice": case "stopped":
        void this.stop(event === "stopped" ? "the screen helper ended" : "Esc twice");
        return;
      case "user_input":
        // Never which key, or where: only what kind of input it was.
        if (!this.isUserPaused) this.note(`paused: ${input ?? "unknown input"}`);
        this.isUserPaused = true;
        break;
      case "secure_input": this.isSecureInput = true; break;
      case "secure_input_ended": this.isSecureInput = false; break;
      // Talking to god mode is not taking over from it.
      case "talk_down": case "talk_up": case "talk_cancelled": return;
    }
    this.pauseChanged();
  }

  /** Ends the task, whichever way the user asked for it. */
  async stop(why = "asked to"): Promise<void> {
    this.stopped = true;
    // Written before anything else, so an action the helper hasn't begun never happens.
    this.tellHelper("halt");
    this.reset();
    this.note(`stopped: ${why}`);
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
    if (!this.isUserPaused || this.isResuming) return;
    const task = this.epoch;
    this.isResuming = true;
    // The helper first: the other way round, the backend's next action would be refused.
    const isResumed = await this.resumeHelper();
    this.isResuming = false;
    if (this.epoch !== task) return;
    if (!isResumed) {
      this.isUserPaused = true;
      this.note("the task could not continue");
      await this.stop("it could not continue");
      return;
    }
    this.render();
    await this.tellPause();
  }

  /** A task works in the user's apps, so "stop" is for it. */
  isRunning(): boolean { return this.active; }

  /** Somebody speaks, and it may be "stop": what is announced waits for their words. */
  speechBegan(): void { if (this.isListening) this.speakingUntil = Math.max(this.speakingUntil, Date.now() + SPEECH_MS); }

  /** Their words are known. A moment is left, in which they may turn out to be a stop. */
  speechHeard(): void { this.speakingUntil = Math.min(this.speakingUntil, Date.now() + HEARD_MS); }

  /** The user is about to speak, which counts before they do. Muted, the key does nothing. */
  talkKeyDown(): void { if (this.isListening) this.speakingUntil = Date.now() + HOLD_MS; }

  talkKeyUp(): void { this.speakingUntil = Math.min(this.speakingUntil, Date.now() + SPEECH_MS); }

  listeningStarted(): void { this.isListening = true; }

  /** The microphone is off: a "stop" would not be heard any more, so nothing waits for one. */
  listeningEnded(): void { this.isListening = false; this.speakingUntil = 0; }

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
    if (this.active) void this.stop("the backend was lost");
  }

  /** A backend started. One still acting here is not its task, and it knows of no stop. */
  backendReady(): void {
    if (this.active) void this.stop("a backend started");
    else this.stopped = false;
  }

  private get pause(): PauseReason | null {
    if (this.isUserPaused) return "user_input";
    return this.isSecureInput ? "secure_input" : null;
  }

  /** The backend asks before it announces something and again when the seconds are over. */
  private async tellPresence(args: Record<string, unknown>): Promise<Answer> {
    if (!noArgs.safeParse(args).success) return REFUSED;
    const task = this.epoch, isOver = () => this.stopped || this.epoch !== task;
    while (!isOver() && this.speakingUntil > Date.now()) await new Promise(resolve => { setTimeout(resolve, SPEECH_POLL_MS); });
    return isOver() ? STOPPED : { ok: true, result: { is_there: this.ports.isUserThere() } };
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
    const task = this.epoch;
    const answer = await this.carryOut("screen.drive", args);
    if (answer.ok && this.epoch === task) this.pauseChanged();
    return answer;
  }

  private async act(args: Record<string, unknown>): Promise<Answer> {
    if (this.stopped) return STOPPED;
    const task = this.epoch;
    this.clearTheWay(args.element);
    // An act that gets no answer ends its own task, never the one after it.
    const carryOut = screenOps(this.ports.helper, () => { if (this.epoch === task) void this.stop("an action got no answer"); });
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

  /** Pictures need a macOS permission. It is asked for once, when the first picture is wanted. */
  private async takePicture(args: Record<string, unknown>): Promise<Answer> {
    if (this.stopped) return STOPPED;
    const answer = await this.carryOut("screen.picture", args);
    if (!answer.ok && !this.hasAskedForPictures && answer.error.includes("Screen Recording")) {
      this.hasAskedForPictures = true;
      this.tellHelper("ask_for_pictures");
    }
    return answer;
  }

  private clearTheWay(element: unknown): void {
    const rect = typeof element === "string" ? this.frames.get(element) : undefined;
    if (!rect) return;
    // The helper checks for itself what lies over the control, so failing here only means a refusal there.
    try { this.ports.surface.target?.(rect); } catch { this.note("the strip could not be moved"); }
  }

  /** Ends the user's pause in the helper. The flag goes down before it is asked: new input can arrive
   *  together with the answer, and that pauses again. The caller puts it back when this fails. */
  private async resumeHelper(): Promise<boolean> {
    this.isUserPaused = false;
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
    void this.stop("the strip could not be shown");
    return NO_STRIP;
  }

  /** The task is over: nothing is shown and nothing it left behind counts for the next one. */
  private reset(): void {
    if (this.active) this.hasRing = true; // the task may have drawn one itself
    this.epoch++;
    this.active = false;
    this.status = IDLE;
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
  private tellPause(): Promise<void> {
    if (!this.isTelling) this.telling = this.tellPauseInOrder();
    return this.telling;
  }

  private async tellPauseInOrder(): Promise<void> {
    this.isTelling = true;
    try {
      while (this.active && !this.isResuming && this.told !== this.pause) {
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
    const reason = this.active ? this.pause : null;
    return reason ? { state: "paused", title: "Paused", detail: PAUSED[reason], reason } : { ...this.status, reason: null };
  }

  /** False when it could not be shown. A failing window must never keep a task from stopping. */
  private render(): boolean {
    try {
      this.ports.surface.status(this.strip());
      return true;
    } catch {
      this.note("the strip could not be shown");
      return false;
    }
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
  private async post(path: ScreenBackendPath, body: Record<string, unknown>, failure: string | null): Promise<Heard> {
    try {
      const { status } = await this.ports.post(path, body);
      if (status === 200) return "yes";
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
