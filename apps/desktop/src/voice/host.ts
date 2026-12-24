import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import type {
  ConversationIntent, ConversationReceipt, ConversationRequest, VoiceCommitResult, VoiceDecideRequest, VoiceDecision,
} from "@crucible/editor-client";
import { USE_THE_CARD, type CardMeaning } from "../screen/control.js";
import { CLICK_GUARD_MS } from "../screen/messages.js";
import { pocketPackFor, VoiceAssets, type VoiceModel } from "./assets.js";
import { isQuestion, OpenQuestion, type Closes } from "./open-question.js";
import type { VoiceRequest } from "./protocol.js";
import { firstSentences, speakable } from "./speakable.js";
import { Detector, helperEnvironment, helperPath, helperUsable, LineWorker, Recognizer, Synthesizer,
  type WorkerChannel } from "./workers.js";
import type { DiagnosticSource, DiagnosticValue } from "./diagnostics.js";

export interface VoiceSnapshot {
  active: boolean;
  turnId: string | null;
  processId: string | null;
}

export interface VoiceThread {
  current(): boolean;
  snapshot(signal: AbortSignal): Promise<VoiceSnapshot>;
  submit(request: ConversationRequest, signal: AbortSignal): Promise<ConversationReceipt>;
  receipt(id: string, signal: AbortSignal): Promise<ConversationReceipt | null>;
  sendIdle(text: string, voiceRequest: string | undefined, hooks: IdleHooks): Promise<void>;
  decide(request: VoiceDecideRequest, signal: AbortSignal): Promise<VoiceDecision>;
  commit(decisionId: string, expectedProcessId: string, signal: AbortSignal): Promise<VoiceCommitResult>;
  narrate(heard: string, answer: string, expectedProcessId: string, signal: AbortSignal,
    voiceModel?: string): Promise<string>;
  /** The project's own names (index snapshot), to prime speech recognition. */
  vocabulary(signal: AbortSignal): Promise<string[]>;
}

/** God mode's approval card, for god mode's own voice session. */
export interface VoiceCard {
  /** Since when the user can see it and answer it; null when they can't. */
  shown(): Showing | null;
  /** The card that waits for an answer, also while none can be given: it isn't on the screen yet,
   *  or the user is typing a change into it. */
  open(): { id: string; isBeingChanged: boolean } | null;
  /** Carries out what the user's words meant, after checking everything again. Returns what to say
   *  about it, "" when the card shows it. */
  hear(cardId: string, meaning: CardMeaning, words: string): string;
  speechBegan(): void;
  /** The microphone is on, and what is said is heard. */
  listeningStarted(): void;
  /** The microphone is off, so "stop" would not be heard. */
  listeningEnded(): void;
}
/** One showing of a card. The same card shown again, with a warning perhaps, is another. */
type Showing = { id: string; since: number };

// Project words are best effort: a session never waits longer than this for them.
const VOCABULARY_TIMEOUT_MS = 1500;

type IdleHooks = { chunk(text: string): void; finish(): void; recover(): void };
type Identity = { sessionId: string; utteranceId: string };
/** What the user's words meant for a card, until the renderer commits them: then the card may have
 *  changed, and the user may have gone on. `showing`: the one they were said to, none while the user
 *  typed a change into it. */
type CardAnswer = { decisionId: string; meaning: CardMeaning; cardId: string; showing: Showing | undefined;
  /** Begun before the user could have read that card. */
  isEarly: boolean; text: string };
type Utterance = { snapshot?: Promise<VoiceSnapshot>; submitted: boolean; decisions: Map<string, VoiceDecision>;
  /** The card that was on the screen long enough before these words began; only that one they may
   *  answer or change. */
  showing: Showing | undefined;
  answer: CardAnswer | undefined;
  /** How often it was decided, so that an answer which arrives late replaces none. */
  asked: number;
  /** Crucible had a question of its own open when these words began. */
  isAfterQuestion: boolean;
  /** How many it had asked by then. */
  timesAsked: number;
  /** A card was showing at some point of it: nothing of what was said goes to the diagnostics. */
  isAboutCard: boolean };
type Reply = { id: string; utteranceId: string; cancel: AbortController; text: string;
  spoken: number; output: Promise<void>; heard: string; processId: string;
  /** Stops what this reply is saying without ending it (a running task outlives its speech). */
  speech: AbortController };
type Refusal = "turn_active" | "turn_not_active" | "voice_agent_unavailable";

/** The backend's structured refusal code on an editor-client error, if any. */
/** The backend's own reason (a provider sign-in or usage message), capped for display. */
function refusalMessage(error: unknown): string | undefined {
  const detail = typeof error === "object" && error !== null ? (error as { detail?: unknown }).detail : undefined;
  const message = typeof detail === "object" && detail !== null ? (detail as { message?: unknown }).message : undefined;
  return typeof message === "string" && message.trim() ? message.trim().slice(0, 300) : undefined;
}

function refusalOf(error: unknown): Refusal | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const { status, detail } = error as { status?: unknown; detail?: unknown };
  if (status === 503) return "voice_agent_unavailable";
  const code = typeof detail === "object" && detail !== null ? (detail as { code?: unknown }).code : undefined;
  return status === 409 && (code === "turn_active" || code === "turn_not_active") ? code : undefined;
}
type Session = {
  id: string;
  thread: VoiceThread;
  signal: AbortController;
  model: VoiceModel;
  tts: VoiceTts;
  /** The voice model the user picked; undefined lets the backend choose per provider. */
  voiceModel: string | undefined;
  recognizer: Recognizer;
  /** Undefined for a text-only session (no speech output engine). */
  synthesizer: Synthesizer | undefined;
  /** Silero VAD; undefined when its model is missing or it failed to start (loudness instead). */
  detector: Detector | undefined;
  utterances: Map<string, Utterance>;
  /** The newest utterance, none once a hold began: an approval before it no longer counts, since the
   *  user went on. */
  latest: string | undefined;
  card: VoiceCard | undefined;
  receipts: number;
  reply: Reply | undefined;
  /** The voice-started task still running: its answer streams in and is narrated at the end,
   *  whatever is said in between (a status question used to cancel its narration). */
  task: Reply | undefined;
  /** Speech being synthesised, and narration calls waiting on the model: while either is above
   *  zero, something is being said or about to be (god mode's announcements wait). Synthesis
   *  ends before the renderer finishes playing; the overlay's own `speaking` covers playback. */
  speaking: number;
  narrating: number;
  question: OpenQuestion;
};

type VoiceTts = "system" | "pocket" | "none";
export type VoiceStatus = { available: boolean; reason?: string; installed: VoiceModel[];
  tts: ("system" | "pocket")[]; pocketAvailable: boolean; pocketDownloadBytes: number;
  pocketEngine: "coreml" | "onnx" | null };

type Options = {
  /** Pocket TTS off Apple Silicon: the sherpa-onnx worker script, opened as a utility process. */
  pocketWorker?: {
    script: string;
    open(args: string[], onLine: (line: string) => void, onFailure: (error: Error) => void): WorkerChannel;
  };
  profile: string;
  helpers: string;
  platform: string;
  architecture: string;
  thread(id: string): Promise<VoiceThread>;
  publish(event: Record<string, unknown>): void;
  /** Asked when a session starts. Only god mode's own is given the card. */
  card?(): VoiceCard | undefined;
  diagnostics?: { write(source: DiagnosticSource, event: string, data: Record<string, DiagnosticValue>): void };
};

const notIncluded = "Local voice is not included in this build.";
const oldCpu = "Local voice needs a processor with AVX2 (most made since 2013).";
const helperFailed = "Local voice could not start its speech helper.";
const changedTurn = "The coding turn changed before this message could be sent. Review the transcript and try again.";
const limitSpeech = 3500;
const CARD_GONE = "That card has closed.";
const FINISH_THE_CHANGE = "Finish typing your change first.";
const isSame = (one: Showing, other: Showing | null) => one.id === other?.id && one.since === other.since;
const SPOKEN_FIELDS = new Set(["text", "say", "request", "before", "after", "reason"]);

export class VoiceHost {
  private readonly assets: VoiceAssets;
  private startup: AbortController | undefined;
  private session: Session | undefined;
  private stopping: Promise<void> | undefined;

  private cpuCheck: Promise<"ok" | "unsupported" | "failed"> | undefined;

  constructor(private readonly options: Options) {
    this.assets = new VoiceAssets(join(options.profile, "voice", "models"), fetch,
      pocketPackFor(options.platform, options.architecture) ?? null);
  }

  /** Runs `crucible-whisper --check-cpu`: x64 builds need AVX2, BMI2, FMA and F16C. arm64 builds
   *  have no x86 baseline, so they are never asked (Apple Silicon status spawns nothing, as before).
   *  Only a definite answer is kept; a check that could not run (a busy machine, a first-run
   *  security scan) is tried again on the next status. */
  private async checkCpu(): Promise<"ok" | "unsupported" | "failed"> {
    if (this.options.architecture === "arm64") return "ok";
    this.cpuCheck ??= new Promise<"ok" | "unsupported" | "failed">(resolve => {
      try {
        execFile(this.helper("crucible-whisper"), ["--check-cpu"], {
          env: helperEnvironment(this.options.platform, process.env, this.options.helpers), timeout: 5_000, shell: false,
        }, (_error, stdout) => {
          // Exit 3 with "cpu unsupported" is the answer, not a failure; anything else could not run.
          const answer = String(stdout).trim();
          resolve(answer === "cpu ok" ? "ok" : answer === "cpu unsupported" ? "unsupported" : "failed");
        });
      } catch {
        // Windows throws from spawn itself (EFTYPE) for a file that is not a program, such as a
        // truncated or quarantined helper: that is a helper that could not run, not a crash.
        resolve("failed");
      }
    });
    const result = await this.cpuCheck;
    if (result === "failed") this.cpuCheck = undefined;
    return result;
  }

  /** Pocket can run here: the CoreML helper on Apple Silicon, the sherpa-onnx worker elsewhere. */
  private async pocketRuns(): Promise<boolean> {
    if (this.assets.pocketEngine === "coreml") return this.helperExists("crucible-pocket-tts");
    if (this.assets.pocketEngine === "onnx" && this.options.pocketWorker) {
      // A script, run by Electron's utility process: it only has to exist (no execute bit).
      return helperUsable(this.options.pocketWorker.script, "win32");
    }
    return false;
  }

  get canUseMicrophone(): boolean {
    return !!this.session?.thread.current() && !this.session.signal.signal.aborted;
  }

  async status(): Promise<VoiceStatus> {
    const [installed, whisper, system, pocket, pocketInstalled] = await Promise.all([
      this.assets.installed(), this.helperExists("crucible-whisper"),
      this.options.platform === "darwin" ? this.helperExists("crucible-tts") : Promise.resolve(false),
      this.pocketRuns(), this.assets.pocketInstalled(),
    ]);
    const tts: ("system" | "pocket")[] = [];
    if (system) tts.push("system");
    if (pocket && pocketInstalled) tts.push("pocket");
    const base = { installed, tts, pocketAvailable: pocket, pocketDownloadBytes: this.assets.pocketDownloadBytes(),
      pocketEngine: this.assets.pocketEngine };
    if (!whisper) return { available: false, reason: notIncluded, ...base };
    const cpu = await this.checkCpu();
    if (cpu !== "ok") return { available: false, reason: cpu === "unsupported" ? oldCpu : helperFailed, ...base };
    return { available: true, ...base };
  }

  async request(request: VoiceRequest): Promise<unknown> {
    switch (request.type) {
      case "status": return this.status();
      case "cancelInstall": this.assets.cancel(); return {};
      case "install": {
        const status = await this.status();
        if (!status.available) throw new Error(status.reason ?? notIncluded);
        if (request.model === "pocket" && !status.pocketAvailable) throw new Error("Spoken replies are not available on this computer.");
        await this.assets.install(request.model);
        return this.status();
      }
      case "remove": {
        if (this.startup || this.session?.model === request.model || (request.model === "pocket" && this.session?.tts === "pocket")) throw new Error("End the voice session before removing its model.");
        await this.assets.remove(request.model);
        return this.status();
      }
      case "start": return this.start(request.threadId, request.stt, request.tts, request.voiceModel ?? undefined);
      case "stop": {
        if (this.session?.id === request.sessionId) await this.end();
        return {};
      }
    }
    // One that has ended is as muted as can be: the user must not be shown an error for it.
    if (request.type === "muted" && this.session?.id !== request.sessionId) return {};
    const session = this.requireSession(request.sessionId);
    switch (request.type) {
      case "interrupt": this.interrupt(session); return {};
      case "listening": session.card?.listeningStarted(); return {};
      case "muted": session.card?.listeningEnded(); return {};
      // Before a word is said: a countdown must not run out while the user takes a breath.
      // Nor may what was said before it still approve something: the user wants to add to it.
      case "holding": session.latest = undefined; session.card?.speechBegan(); return {};
      case "voiceModel": session.voiceModel = request.model ?? undefined; return {};
      case "snapshot": return this.snapshot(session, request.utteranceId);
      case "decode": return this.decode(session, request, request.pcm, request.final);
      case "submit": return this.submit(session, request.utteranceId, request.text, request.intent);
      case "decide": return this.decide(session, request.utteranceId, request.text, request.silenceMs, request.finalCall);
      case "commit": return this.commit(session, request.utteranceId, request.decisionId);
      case "trace": this.traceSpoken(session, "app", request.event, request.data); return {};
      case "vad": return this.detect(session, request.pcm);
    }
  }

  async end(reason?: string): Promise<void> {
    this.startup?.abort();
    const session = this.session;
    if (!session) return this.stopping;
    this.session = undefined;
    session.card?.listeningEnded();
    this.interrupt(session);
    session.signal.abort();
    const stopped = Promise.all([session.recognizer.close(), session.synthesizer?.close(),
      session.detector?.close()]).then(() => {});
    this.stopping = stopped;
    this.options.publish({ type: "ended", sessionId: session.id, ...(reason ? { reason } : {}) });
    try { await stopped; }
    finally { if (this.stopping === stopped) this.stopping = undefined; }
  }

  async dispose(): Promise<void> {
    await Promise.all([this.end(), this.assets.cancelAndWait()]);
  }

  /** Whether the session is saying something or about to: a voice-started or typed task still
   *  owed its narration, a narration call waiting on the model, or speech being synthesised. */
  replying(): boolean {
    const session = this.session;
    return !!session && (!!session.task || session.narrating > 0 || session.speaking > 0);
  }

  /** God mode's announcement (plan 6), said as a reply of its own: shown as Crucible's line,
   *  spoken when the session has a voice, and stopped by the user's next words like any reply.
   *  False when there is no session or something is already being said. */
  announce(text: string, isAboutCard = false): boolean {
    const session = this.session;
    if (!session || this.replying()) return false;
    const reply = this.newReply(session, `announce-${randomUUID()}`, "", "");
    // The renderer plays only the reply it was told to: this tells it.
    this.options.publish({ type: "narrating", sessionId: session.id, utteranceId: reply.utteranceId });
    this.append(session, reply, text, true);
    if (!isAboutCard) session.question.said(text);
    this.speak(session, reply, text, isAboutCard ? "at_end" : undefined);
    return true;
  }

  private helper(name: string): string {
    return helperPath(this.options.helpers, name, this.options.platform);
  }

  private helperExists(name: string): Promise<boolean> {
    return helperUsable(this.helper(name), this.options.platform);
  }

  private async start(threadId: string, model: VoiceModel, tts: VoiceTts, voiceModel: string | undefined) {
    if (this.startup || this.session) throw new Error("A voice session is already open.");
    const abort = new AbortController();
    this.startup = abort;
    let recognizer: Recognizer | undefined;
    let synthesizer: Synthesizer | undefined;
    try {
      await this.stopping;
      const availability = await this.status();
      if (!availability.available) throw new Error(availability.reason ?? notIncluded);
      if (tts !== "none" && !availability.tts.includes(tts)) throw new Error("That voice is not installed.");
      const card = this.options.card?.();
      const [thread, modelPath, pocketPath] = await Promise.all([
        this.options.thread(threadId), this.assets.verifiedPath(model, abort.signal),
        tts === "pocket" ? this.assets.verifiedPocketPath(abort.signal) : undefined,
      ]);
      abort.signal.throwIfAborted();
      if (!thread.current()) throw new Error("The conversation changed. Open voice again in the intended conversation.");
      const failed = (error: Error) => {
        if (this.session?.signal === abort) this.end(error.message);
        else abort.abort(error);
      };
      const words = await thread.vocabulary(AbortSignal.any([abort.signal, AbortSignal.timeout(VOCABULARY_TIMEOUT_MS)]))
        .catch(error => {
          this.trace("host", "vocabulary", { fallback: true, reason: error instanceof Error ? error.message : null });
          return [] as string[];
        });
      abort.signal.throwIfAborted();
      recognizer = new Recognizer(this.helper("crucible-whisper"), modelPath, failed,
        words.length ? words.join(", ") : undefined);
      synthesizer = tts === "none" ? undefined : this.openSynthesizer(tts, pocketPath, failed);
      const synth = synthesizer;
      await Promise.all([
        recognizer.wait(abort.signal),
        synth?.wait(abort.signal).then(async () => {
          if (tts === "pocket") await synth.speak("Voice ready.", () => {}, abort.signal);
        }),
      ]);
      abort.signal.throwIfAborted();
      if (!thread.current()) throw new Error("The conversation changed. Open voice again in the intended conversation.");
      const detector = await this.startDetector(abort.signal);
      const sessionId = randomUUID();
      this.session = { id: sessionId, thread, signal: abort, model, tts, voiceModel, recognizer, synthesizer, detector,
        utterances: new Map(), latest: undefined, card, receipts: 0, reply: undefined, task: undefined, speaking: 0, narrating: 0, question: new OpenQuestion() };
      return { sessionId, vad: detector !== undefined };
    } catch (error) {
      await Promise.all([recognizer?.close(), synthesizer?.close()]);
      throw error;
    } finally { this.startup = undefined; }
  }

  private openSynthesizer(tts: "system" | "pocket", pocketPath: string | undefined, failed: (error: Error) => void): Synthesizer {
    const worker = this.options.pocketWorker;
    if (tts === "pocket" && this.assets.pocketEngine === "onnx" && worker) {
      return new Synthesizer((onLine, onFailure) => worker.open(["--models", pocketPath!], onLine, onFailure), failed);
    }
    const path = this.helper(tts === "system" ? "crucible-tts" : "crucible-pocket-tts");
    const args = tts === "system" ? ["--engine", "system"] : ["--models", pocketPath!];
    return new Synthesizer((onLine, onFailure) => new LineWorker(path, args, onLine, onFailure), failed);
  }

  /** Best-effort: without a verified model or a working worker, speech detection uses loudness. */
  private async startDetector(signal: AbortSignal): Promise<Detector | undefined> {
    let detector: Detector | undefined;
    try {
      const path = await this.assets.verifiedVadPath(signal);
      detector = new Detector(this.helper("crucible-whisper"), path, error =>
        this.trace("host", "vad", { available: false, reason: error.message }));
      await detector.wait(signal);
      this.trace("host", "vad", { available: true });
      return detector;
    } catch (error) {
      await detector?.close();
      signal.throwIfAborted();
      this.trace("host", "vad", { available: false, reason: error instanceof Error ? error.message : null });
      return undefined;
    }
  }

  private async detect(session: Session, pcm: ArrayBuffer): Promise<{ probs: number[] | null }> {
    const detector = session.detector;
    if (!detector?.usable) return { probs: null };
    try {
      return { probs: await detector.detect(pcm, session.signal.signal) };
    } catch {
      return { probs: null };
    }
  }

  private requireSession(id: string): Session {
    const session = this.session;
    if (!session || session.id !== id) throw new Error("This voice session has ended.");
    if (!session.thread.current()) {
      this.end("The conversation changed. Start voice again in the intended conversation.");
      throw new Error("This voice session has ended.");
    }
    return session;
  }

  /** `cardShown` makes the renderer pass on a lone word: "approve" is a whole answer to a card. */
  private snapshot(session: Session, id: string): { cardShown?: true } {
    // Before anything is awaited: a countdown must not run on while the user speaks.
    const shown = session.card?.shown() ?? null, isAboutCard = !!session.card?.open();
    session.card?.speechBegan();
    session.question.heardSpeech();
    const answer: { cardShown?: true } = shown ? { cardShown: true } : {};
    if (session.utterances.has(id)) return answer;
    if (session.utterances.size >= 32) {
      const oldest = session.utterances.keys().next().value;
      if (oldest) session.utterances.delete(oldest);
    }
    const snapshot = session.thread.snapshot(AbortSignal.any([session.signal.signal, AbortSignal.timeout(4000)]));
    void snapshot.catch(() => {});
    session.utterances.set(id, { snapshot, submitted: false, decisions: new Map(), answer: undefined, asked: 0,
      isAfterQuestion: session.question.isOpen, timesAsked: session.question.timesAsked,
      // A card that appeared a moment ago was not read yet: words begun then were not about it.
      showing: shown && Date.now() - shown.since >= CLICK_GUARD_MS ? shown : undefined, isAboutCard });
    session.latest = id;
    return answer;
  }

  private async decode(session: Session, id: Identity, pcm: ArrayBuffer, _final: boolean) {
    const entry = session.utterances.get(id.utteranceId);
    if (!entry || entry.submitted) throw new Error("This spoken message is no longer open.");
    const text = await session.recognizer.decode(pcm, session.signal.signal);
    this.requireSession(id.sessionId);
    return { text };
  }

  private async submit(session: Session, id: string, text: string, intent: ConversationIntent) {
    const entry = session.utterances.get(id);
    if (!entry?.snapshot || entry.submitted) throw new Error("This voice message is no longer open.");
    entry.submitted = true;
    const snapshot = await entry.snapshot;
    const reply = this.newReply(session, id, text, snapshot.processId ?? "");
    this.requireSession(session.id);
    if (!snapshot.active) {
      if (intent === "steer") throw new Error("There was no active coding turn when this message began.");
      const current = await session.thread.snapshot(AbortSignal.any([session.signal.signal, AbortSignal.timeout(4000)]));
      this.requireSession(session.id);
      if (current.active || !snapshot.processId || snapshot.processId !== current.processId) throw new Error(changedTurn);
      // A typed request's answer is owed its narration, like a spoken start_task: as the
      // session's task it is not cancelled by later replies, and replying() sees it.
      if (session.task && session.task !== reply) session.task.cancel.abort();
      session.task = reply;
      session.question.startedTask(entry.timesAsked);
      this.startIdle(session, reply, text, undefined);
      return {};
    }
    if (!snapshot.turnId || !snapshot.processId) throw new Error("The runtime could not identify the active coding turn. Wait for it to reconnect.");
    const request: ConversationRequest = {
      message_id: id, text, intent, expected_turn_id: snapshot.turnId, expected_process_id: snapshot.processId,
    };
    const signal = AbortSignal.any([session.signal.signal, AbortSignal.timeout(25_000)]);
    let receipt: ConversationReceipt;
    try {
      receipt = await session.thread.submit(request, signal);
    } catch (error) {
      if (session.signal.signal.aborted) throw error;
      // A network failure may have happened after admission. Read by id, never retry the POST automatically.
      const observed = await session.thread.receipt(id, AbortSignal.any([session.signal.signal, AbortSignal.timeout(4000)])).catch(() => null);
      if (!observed) {
        if (error instanceof Error && "status" in error && error.status === 409) throw new Error(changedTurn);
        throw new Error("Crucible could not confirm this voice message. Review its transcript before trying again.");
      }
      receipt = observed;
    }
    this.requireSession(session.id);
    this.deliverReceipt(session, receipt, id, snapshot.turnId);
    this.append(session, reply, receipt.text, true);
    session.question.said(receipt.text);
    this.speak(session, reply, receipt.text);
    if (receipt.status === "queued") void this.watchReceipt(session, id, snapshot.turnId);
    return {};
  }

  private async decide(session: Session, id: string, text: string, silenceMs: number, finalCall: boolean) {
    const entry = session.utterances.get(id);
    if (!entry?.snapshot || entry.submitted) throw new Error("This spoken message is no longer open.");
    entry.answer = undefined; // they went on speaking: what they meant until then no longer counts
    const asking = ++entry.asked;
    const snapshot = await entry.snapshot;
    this.requireSession(session.id);
    if (!snapshot.processId) throw new Error("The runtime could not identify this conversation. Wait for it to reconnect.");
    let decision: VoiceDecision;
    const started = performance.now();
    const asked = { utteranceId: id, text, silenceMs, finalCall };
    // Also when that card has closed by now, or a change is being typed into it, or it came up while
    // they spoke: "send it" must not reach the backend as a new request.
    const open = session.card?.open() ?? null, isEarly = !entry.showing && !!open && !open.isBeingChanged;
    let cardId = entry.showing?.id ?? open?.id;
    if (cardId) entry.isAboutCard = true;
    const { processId: expectedProcessId } = snapshot;
    const ask = () => session.thread.decide({ utterance: text, silenceMs, finalCall, expectedProcessId,
      ...(session.voiceModel ? { voiceModel: session.voiceModel } : {}), ...(cardId ? { cardId } : {}) },
      AbortSignal.any([session.signal.signal, AbortSignal.timeout(15_000)]));
    const keep = (decisionId: string, meaning: CardAnswer["meaning"], id: string) =>
      this.keepAnswer(session, entry, asking, { decisionId, meaning, cardId: id, showing: entry.showing, isEarly, text });
    try {
      decision = await ask();
      if (isEarly && decision.meaning === "change" && decision.action !== "listen") {
        // A change to a card they hadn't read is a change to something else.
        cardId = undefined;
        decision = await ask();
      }
    } catch (error) {
      const refused = refusalOf(error);
      const message = refused ? refusalMessage(error) : undefined;
      this.traceSpoken(session, "host", "decide", { ...asked, ms: Math.round(performance.now() - started),
        refused: refused ?? null, reason: message ?? (error instanceof Error ? error.message : null) });
      if (cardId) return keep(`card-${randomUUID()}`, null, cardId);
      if (refused) return message ? { refused, message } : { refused };
      throw error;
    }
    this.traceSpoken(session, "host", "decide", { ...asked, ms: Math.round(performance.now() - started), decisionId: decision.decisionId,
      turn: decision.turn, action: decision.action, say: decision.say, request: decision.request });
    this.requireSession(session.id);
    const { decisionId, turn, action, say, request, meaning = null } = decision;
    const answered = action !== "listen" && meaning !== "other" ? cardId : undefined;
    // Of an answer only a change is ever committed at the backend.
    if (!answered || (meaning === "change" && entry.asked === asking)) entry.decisions.set(decisionId, decision);
    // An unfinished answer, and words that are none, are decided like any others.
    if (answered) return keep(decisionId, meaning === "other" ? null : meaning, answered);
    return { decisionId, turn, action, say, request };
  }

  /** Nothing happens before the commit. What is said then depends on the card as it is by then. */
  private keepAnswer(session: Session, entry: Utterance, asking: number, answer: CardAnswer) {
    this.requireSession(session.id);
    if (entry.asked === asking) entry.answer = answer;
    return { decisionId: answer.decisionId, turn: "complete", action: "reply", say: "", request: "" };
  }

  private commitAnswer(session: Session, id: string, entry: Utterance, answer: CardAnswer): { action: "reply" } {
    // Decided first: carrying it out may close the question.
    const isForQuestion = this.isForQuestion(session, entry, answer);
    const say = this.carryOut(session, id, entry, answer, isForQuestion);
    this.trace("host", "commit", { utteranceId: id, decisionId: answer.decisionId, action: "reply", card: true });
    const reply = this.newReply(session, id, "", "");
    if (say) {
      this.append(session, reply, say, true);
      // "I didn't get that" and the like ask for no answer to the card, so the question stays open.
      // Asked about their yes, the user may answer at once: were that asked about too, it could go
      // on for as long as they interrupt it.
      this.speak(session, reply, say, !isQuestion(say) ? "never" : isForQuestion ? "at_start" : "at_end");
    }
    return { action: "reply" };
  }

  /** Whether that yes may have been meant for something else Crucible asked, before or meanwhile. */
  private isForQuestion(session: Session, entry: Utterance, { meaning, isEarly }: CardAnswer): boolean {
    return meaning === "approve" && !isEarly && (entry.isAfterQuestion || session.question.isOpen);
  }

  /** What to say about it, now that it is certain; empty when the card shows it. */
  private carryOut(session: Session, id: string, entry: Utterance, { meaning, cardId, showing, isEarly, text }: CardAnswer,
    isForQuestion: boolean): string {
    const { card } = session, open = card?.open();
    if (!card) return CARD_GONE;
    // Whatever has become of the card, "stop" ends the task it belongs to.
    if (meaning === "stop") {
      session.question.close();
      return card.hear(cardId, meaning, text);
    }
    if (meaning === null) return open?.id === cardId && !open.isBeingChanged ? card.hear(cardId, null, text) : "";
    if (open?.isBeingChanged) return FINISH_THE_CHANGE;
    if (open?.id !== cardId) return CARD_GONE;
    // The same card, shown again: it may say now that the first answer could have counted.
    if (!isEarly && (meaning === "change" || !showing || !isSame(showing, card.shown()))) return USE_THE_CARD;
    // The user speaks again already, and it may be "stop" or a change: that comes first.
    if (session.latest !== id && (isEarly || meaning !== "reject")) return "";
    if (isEarly || meaning === "change") return card.hear(cardId, meaning === "unsure" ? meaning : "too_early", text);
    if (isForQuestion) return card.hear(cardId, "asked_elsewhere", text);
    if (meaning !== "unsure") session.question.close(); // they answered the card, so they are with it
    return card.hear(cardId, meaning, text);
  }

  private async commit(session: Session, id: string, decisionId: string) {
    const entry = session.utterances.get(id);
    // A change said to a card is carried out by the backend, which knows whether that card is still
    // open. One the user began to type comes first.
    const isForBackend = entry?.answer?.meaning === "change" && !!entry.showing && !session.card?.open()?.isBeingChanged;
    if (entry?.answer?.decisionId === decisionId && !entry.submitted && !isForBackend) {
      entry.submitted = true;
      return this.commitAnswer(session, id, entry, entry.answer);
    }
    const decision = entry?.decisions.get(decisionId);
    if (!entry?.snapshot || !decision || entry.submitted) throw new Error("This voice message is no longer open.");
    entry.submitted = true;
    const { processId } = await entry.snapshot;
    this.requireSession(session.id);
    let result: VoiceCommitResult;
    try {
      if (!processId) throw new Error("The runtime could not identify this conversation. Wait for it to reconnect.");
      result = await session.thread.commit(decisionId, processId, AbortSignal.any([session.signal.signal, AbortSignal.timeout(10_000)]));
    } catch (error) {
      const refused = refusalOf(error);
      this.traceSpoken(session, "host", "commit", { utteranceId: id, decisionId, refused: refused ?? null,
        reason: error instanceof Error ? error.message : null });
      if (refused === "turn_active" || refused === "turn_not_active") {
        // Nothing happened: the renderer may decide again for the turn as it is now.
        entry.submitted = false;
        entry.decisions.delete(decisionId);
        return { refused };
      }
      throw error;
    }
    this.requireSession(session.id);
    entry.decisions.delete(decisionId);
    this.trace("host", "commit", { utteranceId: id, decisionId, action: result.action });
    if (result.action === "listen") {
      entry.submitted = false;
      return { action: result.action };
    }
    if (isForBackend && entry.answer) {
      session.question.close();
      session.card?.hear(entry.answer.cardId, "change", entry.answer.text); // for its hint
    }
    // `heard` feeds narration, which only a started task reaches.
    const reply = this.newReply(session, id, result.action === "start_task" ? result.message : "", processId);
    switch (result.action) {
      case "reply":
      case "clarify": {
        const say = result.say ?? decision.say; // only the commit knows whether a card was still open
        this.append(session, reply, say, true);
        session.question.said(say, result.action === "clarify");
        this.speak(session, reply, say);
        break;
      }
      case "steer": {
        const turn = decision.turnId ?? result.receipt.turn_id;
        this.deliverReceipt(session, result.receipt, decisionId, turn, id);
        this.append(session, reply, decision.say, true);
        session.question.said(decision.say);
        this.speak(session, reply, decision.say);
        if (result.receipt.status === "queued") void this.watchReceipt(session, decisionId, turn, id);
        break;
      }
      case "start_task":
        if (session.task && session.task !== reply) session.task.cancel.abort();
        session.task = reply;
        session.question.startedTask(entry.timesAsked);
        // The acknowledgement is spoken only; the panel shows the agent's own answer.
        session.question.said(decision.say);
        this.speak(session, reply, decision.say);
        this.startIdle(session, reply, result.message, result.voiceRequest);
        break;
    }
    return { action: result.action };
  }

  private startIdle(session: Session, reply: Reply, text: string, voiceRequest: string | undefined): void {
    const failed = () => {
      if (session.task === reply) session.task = undefined;
      this.error(session, "The spoken message could not be sent. Review its transcript and try again.");
    };
    void session.thread.sendIdle(text, voiceRequest, {
      chunk: chunk => this.append(session, reply, chunk, false),
      finish: () => this.finishIdle(session, reply),
      recover: failed,
    }).catch(failed);
  }

  /** The written answer stays on screen; the voice agent says what matters. */
  private finishIdle(session: Session, reply: Reply): void {
    this.append(session, reply, "", true);
    if (!this.currentReply(session, reply)) return;
    // No longer protected: interrupting the narration now cancels it. Also without an answer, which
    // is how god mode's driver ends a turn that only started a screen task: as long as this one
    // counted as replying, that task's result would never be said.
    if (session.task === reply) session.task = undefined;
    const answer = reply.text.trim();
    if (!answer) return;
    // The task's reply takes the speaker back from any status reply.
    if (session.reply !== reply) {
      this.interrupt(session);
      session.reply = reply;
    }
    session.question.said(answer); // it is on the screen now, and the narration may leave it out
    this.options.publish({ type: "narrating", sessionId: session.id, utteranceId: reply.utteranceId });
    session.narrating++;
    void session.thread.narrate(reply.heard, answer, reply.processId,
      AbortSignal.any([reply.cancel.signal, AbortSignal.timeout(20_000)]), session.voiceModel)
      .catch(error => {
        this.trace("host", "narrate", { fallback: true, reason: error instanceof Error ? error.message : null });
        return `${firstSentences(speakable(answer), 2)} The rest is on screen.`;
      })
      .then(say => {
        if (!this.currentReply(session, reply)) return;
        session.question.said(say);
        this.speak(session, reply, say);
      })
      .finally(() => { session.narrating--; });
  }

  /** `shownAs` is the utterance the panel shows it under: a voice correction is keyed by its
   *  decision on the backend but belongs to the spoken utterance on screen. */
  private deliverReceipt(session: Session, receipt: ConversationReceipt, id: string, turn: string,
    shownAs = id): void {
    if (receipt.message_id !== id || receipt.turn_id !== turn) throw new Error("Received a voice receipt for a different coding turn.");
    this.options.publish({ type: "receipt", sessionId: session.id, receipt: { ...receipt, message_id: shownAs } });
  }

  private async watchReceipt(session: Session, id: string, turn: string, shownAs = id): Promise<void> {
    if (session.receipts >= 16) {
      this.error(session, "Some correction receipts are pending. Check the coding conversation for updates.");
      return;
    }
    session.receipts++;
    const signal = AbortSignal.any([session.signal.signal, AbortSignal.timeout(30 * 60_000)]);
    try {
      while (!signal.aborted) {
        await delay(850, undefined, { signal });
        this.requireSession(session.id);
        const receipt = await session.thread.receipt(id, AbortSignal.any([signal, AbortSignal.timeout(4000)]));
        if (!receipt) throw new Error("Receipt not found");
        if (receipt.status !== "queued") {
          this.deliverReceipt(session, receipt, id, turn, shownAs);
          return;
        }
      }
    } catch {
      if (!session.signal.signal.aborted) this.error(session, "Crucible could not confirm whether the correction was incorporated.");
    } finally { session.receipts--; }
  }

  private newReply(session: Session, id: string, heard: string, processId: string): Reply {
    this.interrupt(session);
    const reply = { id: randomUUID(), utteranceId: id, cancel: new AbortController(), text: "",
      spoken: 0, output: Promise.resolve(), heard, processId, speech: new AbortController() };
    session.reply = reply;
    return reply;
  }

  private interrupt(session: Session): void {
    const reply = session.reply;
    session.reply = undefined;
    if (!reply) return;
    if (reply === session.task) {
      // Only stop what it is saying: the task keeps running and will still be narrated.
      reply.speech.abort();
      reply.speech = new AbortController();
      return;
    }
    reply.cancel.abort();
  }

  private append(session: Session, reply: Reply, chunk: string, final: boolean): void {
    if (!this.currentReply(session, reply)) return;
    const next = chunk.slice(0, Math.max(0, 16_000 - reply.text.length));
    reply.text += next;
    this.options.publish({ type: "reply", sessionId: session.id, utteranceId: reply.utteranceId,
      messageId: reply.id, text: reply.text, final });
  }

  /** `closes`: given for a sentence about the open card only. */
  private speak(session: Session, reply: Reply, segment: string, closes?: Closes): void {
    const synthesizer = session.synthesizer;
    if (!synthesizer) { // text-only session: the reply is shown, not spoken
      if (closes && closes !== "never") session.question.close();
      return;
    }
    const text = speakable(segment).slice(0, limitSpeech - reply.spoken);
    if (!text) return;
    reply.spoken += text.length;
    const speech = reply.speech.signal, stopped = AbortSignal.any([reply.cancel.signal, speech]);
    const sentence = session.question.spokenBy(closes ?? "never", stopped);
    session.speaking++;
    reply.output = reply.output.then(async () => {
      if (!this.currentReply(session, reply) || speech.aborted) return;
      // The app compares what the microphone hears against this, so its own voice coming
      // back (narration, "On it.") is recognised as echo instead of stopping the reply.
      // While a question is open a yes to a card is only asked about, so there it may let more pass;
      // not of the card's own sentences, whose echo could then answer the card.
      const isOpenQuestion = !closes && session.question.isOpen;
      this.options.publish({ type: "speaking", sessionId: session.id, utteranceId: reply.utteranceId, text, isOpenQuestion });
      const started = performance.now();
      await synthesizer.speak(text, (pcm, sampleRate) => {
        if (!this.currentReply(session, reply)) return;
        sentence.audio(pcm.byteLength, sampleRate);
        this.options.publish({ type: "audio", sessionId: session.id,
          utteranceId: reply.utteranceId, replyId: reply.id, pcm, sampleRate });
      }, stopped);
      void sentence.made(); // not awaited: it lasts as long as the playing
      this.traceSpoken(session, "host", "speak", { utteranceId: reply.utteranceId, chars: text.length, text,
        ms: Math.round(performance.now() - started) });
    }).catch(error => {
      this.traceSpoken(session, "host", "speak", { utteranceId: reply.utteranceId, chars: text.length, text,
        failed: error instanceof Error ? error.message : true });
      // Speech stopped on purpose is not a failure.
      if (this.currentReply(session, reply) && !speech.aborted) {
        sentence.failed();
        this.error(session, "The reply is available in text. The local voice could not read it.");
      }
    }).finally(() => { session.speaking--; });
  }

  /** A trace that can hold what was said: left out when it was said about a card. */
  private traceSpoken(session: Session, source: DiagnosticSource, event: string, data: Record<string, DiagnosticValue>): void {
    const entry = typeof data.utteranceId === "string" ? session.utterances.get(data.utteranceId) : undefined;
    const isShowing = !!session.card?.shown();
    if (entry && isShowing) entry.isAboutCard = true;
    this.trace(source, event, entry?.isAboutCard || isShowing
      ? Object.fromEntries(Object.entries(data).filter(([field]) => !SPOKEN_FIELDS.has(field))) : data);
  }

  private trace(source: DiagnosticSource, event: string, data: Record<string, DiagnosticValue>): void {
    try {
      this.options.diagnostics?.write(source, event, data);
    } catch {
      // Diagnostics never affect the voice session.
    }
  }

  private currentReply(session: Session, reply: Reply): boolean {
    return this.session === session && (session.reply === reply || session.task === reply)
      && !reply.cancel.signal.aborted && session.thread.current();
  }

  private error(session: Session, message: string): void {
    if (this.session === session && session.thread.current()) this.options.publish({ type: "error", sessionId: session.id, message });
  }
}
