/** Who is in control while god mode acts in other apps: taking over, stopping, and what the strip
 *  and the approval card show. Without Electron.
 *
 *  The helper has already stopped acting when it reports the user's input; this tells the backend
 *  and the user. Nothing here approves anything by itself: only the user's click does, or, when they
 *  turned that on, their voice and three seconds in which they didn't cancel it. */
import type { VoiceMeaning } from "@crucible/editor-client";
import { z } from "zod";
import type { Answer, BackendReply } from "../driver/bridge.js";
import type { Approvals } from "../god-mode-protocol.js";
import type { ScreenHelper, ScreenHelperEvent, ScreenRequestType, UserInputKind } from "./helper.js";
import { BAD_ARGUMENTS, driveArgs, noArgs, screenOps, type ScreenHandler } from "./ops.js";
import { cardView, screenRect, statusArgs, type CardView, type Countdown, type PauseReason, type ScreenRect, type Status, type StripView } from "./views.js";

export type ScreenBackendPath = "/v1/driver/screen/pause" | "/v1/driver/screen/resume"
  | "/v1/driver/screen/stop" | "/v1/driver/screen/decision";
export type { CardView, Countdown, PauseReason, StripView };
export type CardDecision = "approve" | "reject" | "change";
/** What words said to a card mean for it. Those that are no answer never get this far, and a change is
 *  carried out at the backend: here it only counts as understood. `too_early`: a yes or a no begun
 *  before the user could have read the card. `asked_elsewhere`: a yes while something else Crucible
 *  had asked was open. null: nobody could tell. */
export type CardMeaning = Exclude<VoiceMeaning, "other"> | "too_early" | "asked_elsewhere" | null;

const cardArgs = z.object({ card: cardView }).strict();

/** Where each element of a look is. Nothing else of it is kept here. */
const look = z.object({ elements: z.array(z.object({ id: z.string(), frame: screenRect.optional().catch(undefined) })) });

export interface ScreenSurface {
  /** Called for every second of a countdown too, with the same `phrase`. */
  status(view: StripView, countdown: Countdown | null): void;
  /** `voice`: spoken words can approve this card now, while the talk key is held if
   *  `isHoldToTalk`. `isListening`: somebody hears a "stop" at all. `hasMissed`: nobody could tell
   *  what the last answer meant. For its hint only. */
  card(view: CardView | null, countdown: Countdown | null, voice: boolean, isHoldToTalk: boolean, isListening: boolean, hasMissed: boolean): void;
  /** Since when the user can see that card and answer it; null while they can't. Without this the
   *  card counts as shown from when it was given. */
  cardShownSince?(id: string): number | null;
  /** The user is typing a change into that card. */
  isCardBeingChanged?(id: string): boolean;
  /** The control about to be acted on: nothing of ours may lie over it, or the click is refused. */
  target?(rect: ScreenRect): void;
}
export interface ScreenControlPorts {
  post(path: ScreenBackendPath, body: Record<string, unknown>): Promise<BackendReply>;
  helper(): ScreenHelper | null;
  surface: ScreenSurface;
  /** The user's setting, "click" while they are away from the Mac. Asked at every use, so a change
   *  counts at once. */
  approvals(): Approvals;
  /** The user's setting: whether god mode may see pictures of the windows. */
  mayTakePictures?(): boolean;
  /** When the user last came back to the Mac. A card open then counts as shown anew, so words begun
   *  before that are not an answer to it. */
  userBackSince?(): number;
  /** God mode hears only while the talk key is held. */
  isHoldToTalk(): boolean;
  /** Never given anything read from the screen. */
  log(text: string): void;
}

const IDLE: Status = { state: "idle", title: "", detail: "" };
const PAUSED: Record<PauseReason, string> = {
  user_input: "You’re using the mouse or keyboard",
  secure_input: "A password field is active. I’ll wait until you’re done",
};
/** What is about to happen while a spoken approval counts down, which it never does for buying. */
const DOING: Record<CardView["kind"], string> = { send: "Sending", delete: "Deleting", replace: "Replacing", share: "Sharing", other: "Going on", buy: "" };
/** Asked when an answer isn't clear. Like everything said around a card, it holds no word that
 *  answers one: the microphone may pick up its last word, and that must not be taken for the user's.
 *  Nor does it hold an answer of several words ("send it", "go on"), which would be dropped as an
 *  echo of it. */
const ASK = "Should I do what the card says?";
/** For a no as well: after "Should I leave it?" a yes would mean no. */
const TOO_EARLY = "The card has only just come up. Should I do what it says?";
/** The same where a yes can't approve. */
const TOO_EARLY_FOR_THE_CARD = "The card has only just come up. Say it again, or use the card.";
export const USE_THE_CARD = "Please use the buttons on the card.";
const PAYING = "This might cost money, so it needs your click.";
const NOT_UNDERSTOOD = "I didn't get that. Say it again, or use the card.";
const MAX_PHRASE_CHARS = 60;
/** The user's words as the countdown shows them. */
const phraseOf = (words: string) => [...words.replace(/\s+/g, " ").trim()].slice(0, MAX_PHRASE_CHARS).join("");
const STOPPED: Answer = { ok: false, error: "The task was stopped." };
const NO_CARD: Answer = { ok: false, error: "The approval card could not be shown." };
const NO_STRIP: Answer = { ok: false, error: "The strip could not be shown." };
/** The backend knows this sentence (pictures.py) and doesn't ask again in the same task. */
export const NO_PICTURES = "Pictures are switched off.";
const COUNTDOWN_TICK_MS = 1_000;
/** A countdown no window has painted by then ends: nobody could cancel it. */
const COUNTDOWN_PAINT_MS = 1_000;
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
interface OpenCard {
  view: CardView; isDecided: boolean; since: number;
  /** What was said about it already: each only once, so that misheard talk can't go on and on. */
  wasAsked: boolean; wasNotUnderstood: boolean; wasSentToButtons: boolean;
  /** Nobody could tell what the last answer meant. */
  hasMissed: boolean;
}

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
  private card: OpenCard | undefined;
  /** A spoken approval of the open card, on its way. */
  private counting: { countdown: Countdown; isPainted: boolean; timer: NodeJS.Timeout } | undefined;
  /** God mode's voice session hears the user: it runs, and its microphone is on. */
  private isListening = false;
  private hasRing = false;
  /** The helper rests for a card. */
  private isResting = false;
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
      case "screen.card": return Promise.resolve(this.showCard(args));
      case "screen.card_clear": return Promise.resolve(this.closeCard(args));
      case "screen.picture": return this.takePicture(args);
      case "screen.approvals": return Promise.resolve(this.tellApprovals(args));
      default: return this.carryOut(op, args);
    }
  }

  onHelperEvent(event: ScreenHelperEvent, input?: UserInputKind): void {
    if (!this.active) return;
    switch (event) {
      case "esc_twice": case "stopped":
        void this.stop();
        return;
      case "user_input":
        // Also while a card waits: the helper has paused, and only a Continue or an answer ends that.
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
      this.isUserPaused = true;
      this.note("the task could not continue");
      await this.stop();
      return;
    }
    this.render();
    await this.tellPause();
  }

  /** The user's click on a card. It ends a countdown too. */
  decide(cardId: string, decision: CardDecision, text?: string): Promise<void> {
    return this.answer(cardId, decision, text === undefined ? {} : { text });
  }

  /** The card the user can answer now, and since when. */
  cardShown(): { id: string; since: number } | null {
    const card = this.card;
    if (!card || card.isDecided) return null;
    const { surface } = this.ports, id = card.view.id;
    const since = surface.cardShownSince ? surface.cardShownSince(id) : card.since;
    return since === null ? null : { id, since: Math.max(since, this.ports.userBackSince?.() ?? 0) };
  }

  /** The card that waits for an answer, also while `cardShown` tells of none. */
  openCard(): { id: string; isBeingChanged: boolean } | null {
    if (!this.card || this.card.isDecided) return null;
    const { id } = this.card.view;
    return { id, isBeingChanged: this.ports.surface.isCardBeingChanged?.(id) ?? false };
  }

  /** The user answered that card aloud, and this is what they meant: an approval starts the
   *  countdown, a rejection counts at once, and whatever it was, it ends the countdown before it.
   *  Returns what to say about it, "" when the card or the strip shows it. */
  hear(cardId: string, meaning: CardMeaning, words: string): string {
    if (this.card?.view.id === cardId) this.breakOff("the user spoke");
    if (meaning === "stop") {
      if (this.active) void this.stop();
      return "";
    }
    const card = this.openCard()?.id === cardId ? this.card : undefined;
    if (!card) return meaning === null ? "" : USE_THE_CARD;
    if (card.hasMissed !== (meaning === null)) {
      card.hasMissed = meaning === null;
      this.render(); // the hint follows
    }
    if (meaning === null) {
      // The model failed, so the next answer may be lost too. Said once, then only the hint shows it.
      const say = card.wasNotUnderstood ? "" : NOT_UNDERSTOOD;
      card.wasNotUnderstood = true;
      return say;
    }
    if (meaning === "change") return "";
    const { kind, needs_click: needsClick } = card.view, canApprove = this.canVoiceApprove() && this.isListening;
    if (meaning === "too_early") return canApprove && !needsClick ? TOO_EARLY : TOO_EARLY_FOR_THE_CARD;
    if (!this.cardShown()) return USE_THE_CARD;
    if (meaning === "reject") {
      void this.answer(cardId, "reject", { by: "voice" });
      return "";
    }
    // Muted by now, nobody would hear a "stop" during the countdown.
    if (!canApprove) return this.sendToButtons(card);
    if (needsClick) return PAYING;
    if (meaning === "approve") return this.startCountdown(kind, phraseOf(words)) ? "" : USE_THE_CARD;
    // A yes to something else is asked about every time: nothing else would tell the user.
    if (card.wasAsked && meaning === "unsure") return this.sendToButtons(card);
    card.wasAsked = true;
    return ASK;
  }

  private sendToButtons(card: OpenCard): string {
    const say = card.wasSentToButtons ? "" : USE_THE_CARD;
    card.wasSentToButtons = true;
    return say;
  }

  /** Somebody speaks, and it may be "stop" or a change, so a countdown doesn't go on. */
  speechBegan(): void { this.breakOff("the user spoke"); }

  /** The user is about to speak, which counts before they do. Muted, the key does nothing. */
  talkKeyDown(): void { if (this.isListening) this.breakOff("the talk key was pressed"); }

  /** The screen is locked, another user came, or the Mac sleeps or shuts down: nobody could cancel. */
  userLeft(): void { this.breakOff("the user left the Mac"); }

  listeningStarted(): void { this.setListening(true); }

  /** The microphone is off: a "stop" would not be heard any more. */
  listeningEnded(): void { this.setListening(false); }

  cancelCountdown(cardId: string): void {
    if (this.card?.view.id === cardId) this.breakOff("cancelled");
  }

  /** A window with a Cancel button shows the countdown: from now on the seconds count. */
  countdownPainted(cardId: string): void {
    const { counting } = this;
    if (!counting || counting.isPainted || this.card?.view.id !== cardId) return;
    counting.isPainted = true;
    this.nextTick(counting);
  }

  /** The user changed the setting, or came back to the Mac. Switched off, it ends a countdown at once; the hint follows. */
  voiceChoicesChanged(): void {
    if (!this.active) return;
    if (!this.canVoiceApprove()) this.endCountdown("the setting was switched off");
    this.render();
  }

  /** The click on "Send now". */
  async approveNow(cardId: string): Promise<void> {
    if (this.counting) await this.answer(cardId, "approve", { by: "click" });
  }

  private setListening(isListening: boolean): void {
    const isChange = isListening !== this.isListening;
    this.isListening = isListening;
    const hasEnded = !isListening && this.endCountdown("nobody was listening any more");
    if (this.active && (isChange || hasEnded)) this.render(); // the card's hint follows
  }

  /** False when it could not be shown: what the user can't see they can't cancel. */
  private startCountdown(kind: CardView["kind"], phrase: string): boolean {
    // Never the words: only that there were some.
    this.note(`an approval by voice was heard: ${kind}`);
    this.counting = { countdown: { left: 3, phrase, doing: DOING[kind] }, isPainted: false,
      timer: setTimeout(() => { this.breakOff("no window showed it"); }, COUNTDOWN_PAINT_MS) };
    return this.showCountdown();
  }

  private nextTick(counting: NonNullable<typeof this.counting>): void {
    clearTimeout(counting.timer);
    counting.timer = setTimeout(() => { this.tick(); }, COUNTDOWN_TICK_MS);
  }

  private tick(): void {
    const { counting, card } = this;
    if (!counting || !card) return;
    if (!this.canVoiceApprove()) { this.breakOff("the setting was switched off"); return; }
    const { left } = counting.countdown;
    if (left === 1) { void this.answer(card.view.id, "approve", { by: "voice" }); return; }
    counting.countdown = { ...counting.countdown, left: left === 3 ? 2 : 1 };
    this.nextTick(counting);
    this.showCountdown();
  }

  private showCountdown(): boolean {
    if (this.render()) return true;
    this.breakOff("it could not be shown");
    return false;
  }

  /** Ends a countdown; the card goes on waiting for a click. */
  private breakOff(how: string): void {
    if (this.endCountdown(how)) this.render();
  }

  private endCountdown(how: string): boolean {
    if (!this.counting) return false;
    clearTimeout(this.counting.timer);
    this.counting = undefined;
    this.note(`the approval by voice ended: ${how}`);
    return true;
  }

  /** What the user wants done with the card open, they want done now: that counts as the Continue for a
   *  pause that is older than their answer, while a password being entered still pauses. The helper and
   *  the backend hear of it before the answer, or the approved step would be refused as paused.
   *  False when the answer must not be sent any more. */
  private async endOlderPause(card: OpenCard): Promise<boolean> {
    if (!this.isUserPaused) return true;
    const isResumed = await this.resumeHelper();
    if (this.card !== card) return false;
    if (!isResumed) {
      this.isUserPaused = true;
      this.note("the task could not continue");
      await this.stop();
      return false;
    }
    // A pause still on its way would arrive after its end.
    await this.telling;
    if (this.card === card && this.told !== null && this.pause === null) {
      const heard = await this.post("/v1/driver/screen/resume", {}, "a Continue did not reach the task");
      // Unheard, it is told again as soon as acting goes on.
      if (this.card === card) this.told = heard === "yes" ? null : "unknown";
    }
    return this.card === card;
  }

  /** The user's answer to the open card, whichever way it was given. It counts once. */
  private async answer(cardId: string, decision: CardDecision, how: { text?: string; by?: "click" | "voice" }): Promise<void> {
    const card = this.card;
    if (!card || card.isDecided || card.view.id !== cardId) return;
    this.endCountdown(decision === "approve" ? "approved" : "answered");
    card.isDecided = true;
    this.render();
    this.clearRing();
    if (decision !== "reject" && !await this.endOlderPause(card)) return;
    const heard = await this.post("/v1/driver/screen/decision",
      { card_id: cardId, decision, ...how }, "a decision did not reach the task", [200, 404]);
    if (this.card !== card) return;
    if (heard === "yes") {
      this.card = undefined;
      // A rejection ends the task: there is nothing to continue.
      if (decision === "reject") this.isUserPaused = false;
      this.pauseChanged();
      return;
    }
    card.isDecided = false; // it still waits, so the user can answer again
    card.since = Date.now();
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

  /** A pause is shown and told only when acting would go on: at a card the user is expected, and a
   *  Continue there would end the helper's rest. So it is until the task has their answer. */
  private get isHeldBack(): boolean { return this.card !== undefined || this.isResting; }

  private get pause(): PauseReason | null {
    if (this.isUserPaused) return "user_input";
    return this.isSecureInput ? "secure_input" : null;
  }

  /** How the user wants to be asked. The backend asks for each step, and again right before one that
   *  nobody was shown. */
  private tellApprovals(args: Record<string, unknown>): Answer {
    if (this.stopped) return STOPPED;
    return noArgs.safeParse(args).success ? { ok: true, result: { mode: this.ports.approvals() } } : REFUSED;
  }

  /** Also in "Don't ask": the card is there because Crucible wasn't sure, and a yes settles that. */
  private canVoiceApprove(): boolean { return this.ports.approvals() !== "click"; }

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

  /** Asked for with every step, so that switching it off counts at once. */
  private async takePicture(args: Record<string, unknown>): Promise<Answer> {
    if (this.stopped) return STOPPED;
    return this.ports.mayTakePictures?.() ? this.carryOut("screen.picture", args) : { ok: false, error: NO_PICTURES };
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
    void this.stop();
    return NO_STRIP;
  }

  private showCard(args: Record<string, unknown>): Answer {
    const parsed = cardArgs.safeParse(args);
    if (!parsed.success) return REFUSED;
    if (this.stopped) return STOPPED;
    this.active = true;
    this.clearRing();
    this.endCountdown("another card came");
    const card: OpenCard = { view: parsed.data.card, isDecided: false, since: Date.now(), wasAsked: false, wasNotUnderstood: false, wasSentToButtons: false, hasMissed: false };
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
    this.endCountdown("the card closed");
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
    this.endCountdown("the task ended");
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
  private tellPause(): Promise<void> {
    if (!this.isTelling) this.telling = this.tellPauseInOrder();
    return this.telling;
  }

  private async tellPauseInOrder(): Promise<void> {
    this.isTelling = true;
    try {
      while (this.active && !this.isHeldBack && !this.isResuming && this.told !== this.pause) {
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
    if (this.counting) {
      const { left, phrase, doing } = this.counting.countdown;
      return { state: "waiting", title: `${doing} in ${left}`, detail: `You said “${phrase}”`, reason: null };
    }
    const reason = this.active && !this.isHeldBack ? this.pause : null;
    return reason ? { state: "paused", title: "Paused", detail: PAUSED[reason], reason } : { ...this.status, reason: null };
  }

  /** False when it could not be shown. A failing window must never keep a task from stopping. */
  private render(): boolean {
    try {
      const view = this.card && !this.card.isDecided ? this.card.view : null, countdown = this.counting?.countdown ?? null;
      this.ports.surface.status(this.strip(), countdown);
      this.ports.surface.card(view, countdown, view !== null && !view.needs_click && this.isListening && this.canVoiceApprove(), this.ports.isHoldToTalk(), this.isListening,
        view !== null && !!this.card?.hasMissed);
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
