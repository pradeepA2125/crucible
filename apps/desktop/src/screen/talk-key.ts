/** Talking to god mode by holding right ⌥. Two watch the key: the screen helper, for keys that go to
 *  any app, and Crucible's own windows, which also work without the Accessibility permission. */
import type { ScreenHelperEvent } from "./helper.js";

export type TalkPhase = "down" | "up" | "cancelled";
export type KeyChange =
  /** `isAlone`: no other modifier is down with it. */
  | { kind: "talk_key"; isDown: boolean; isAlone: boolean }
  /** Any other key or modifier. */
  | { kind: "other_key" }
  /** Nothing happened; `TALK_HOLD_MS` after the talk key went down. */
  | { kind: "time_passed" }
  /** The key can't be watched any more, and its key-up never came. */
  | { kind: "lost" };

/** Shorter is a tap, or the start of a shortcut. */
export const TALK_HOLD_MS = 200;

/** The rules of `TalkKeyDetector` in the helper (`TalkKey.swift`): change both, and the cases both are
 *  tested with. */
export class TalkKeyDetector {
  private state: "idle" | "talking" | { since: number } = "idle";

  note(change: KeyChange, at: number): TalkPhase | null {
    const wasTalking = this.state === "talking";
    if (change.kind === "time_passed") {
      if (typeof this.state === "string" || at - this.state.since < TALK_HOLD_MS) return null;
      this.state = "talking";
      return "down";
    }
    // While talking a second press means that the first one's key-up was lost.
    this.state = change.kind === "talk_key" && change.isDown && change.isAlone ? { since: at } : "idle";
    if (!wasTalking) return null;
    return change.kind === "talk_key" && !change.isDown ? "up" : "cancelled";
  }
}

/** What is used of Electron's `before-input-event`. */
export interface WindowKeyInput { type: string; code: string; isAutoRepeat: boolean; shift: boolean; control: boolean; meta: boolean }

/** Reads the key events of Crucible's own windows. */
export class WindowKeys {
  private isLeftOptionDown = false;

  /** Null for what the helper doesn't see as a key change either. */
  change({ type, code, isAutoRepeat, shift, control, meta }: WindowKeyInput): KeyChange | null {
    const isDown = type === "keyDown";
    if (!isDown && type !== "keyUp") return null;
    if (code === "AltRight") return isAutoRepeat ? null : { kind: "talk_key", isDown, isAlone: !shift && !control && !meta && !this.isLeftOptionDown };
    if (code === "AltLeft") this.isLeftOptionDown = isDown;
    return isDown || /^(Alt|Shift|Control|Meta)(Left|Right)$/.test(code) ? { kind: "other_key" } : null;
  }

  /** The window lost the keyboard, so key-ups may have gone elsewhere. */
  forget(): void { this.isLeftOptionDown = false; }
}

interface Ports {
  /** Turns the key on or off in the helper. Rejects when it can't be watched. */
  watch(on: boolean): Promise<void>;
  post(phase: TalkPhase): void;
  log(text: string): void;
}
type Source = "helper" | "window";
/** A real press is held this long before it counts, so one that starts sooner after the last hold is
 *  the other source's late copy of that. A little less, for the time the helper's lines take. */
const COPY_MS = TALK_HOLD_MS - 50;
const OFF_AGAIN_MS = 2_000;

/** One key out of two sources: it is down once either says so, and up once either does. Whatever is
 *  unclear ends the hold without sending, because then the microphone is closed. */
export class TalkKey {
  private isWanted = false;
  private helper: "off" | "asking" | "on" = "off";
  private readonly holding = new Set<Source>();
  private endedAt = -Infinity;
  private readonly keys = new WindowKeys();
  private readonly detector = new TalkKeyDetector();
  private holdTimer: NodeJS.Timeout | undefined;
  private lastFailure = "";
  /** An "on" was sent and no "off" has been confirmed since. A request that timed out may have counted. */
  private isMaybeWatching = false;
  /** The answer to an earlier request says nothing about a later one. */
  private request = 0;
  private offTimer: NodeJS.Timeout | undefined;

  constructor(private readonly ports: Ports) {}

  /** Whether the key means talking now. Called again and again, so that the helper is asked once more
   *  after it stopped, or after the user gave the permission. */
  follow(isWanted: boolean): void {
    const isChange = isWanted !== this.isWanted;
    this.isWanted = isWanted;
    if (isWanted) {
      if (this.helper === "off") this.ask();
      return;
    }
    if (!isChange) return;
    this.dropKey();
    this.helper = "off";
    this.turnOff();
  }

  helperEvent(event: ScreenHelperEvent): void {
    if (event === "stopped") {
      this.helper = "off";
      this.isMaybeWatching = false;
      this.request += 1;
      clearTimeout(this.offTimer);
      this.dropKey();
    } else if (event === "talk_down") this.note("helper", "down");
    else if (event === "talk_up") this.note("helper", "up");
    else if (event === "talk_cancelled") this.note("helper", "cancelled");
  }

  /** A key event of any of Crucible's own windows. */
  windowInput(input: WindowKeyInput): void {
    const change = this.keys.change(input);
    if (change && this.isWanted) this.windowChange(change);
  }

  /** The window lost the keyboard. The helper may still see the key; if it doesn't, nobody does. */
  windowBlurred(): void {
    this.keys.forget();
    clearTimeout(this.holdTimer);
    this.detector.note({ kind: "lost" }, Date.now());
    this.holding.delete("window");
    if (this.isHeld && !this.holding.has("helper")) this.end("cancelled");
  }

  /** The Mac sleeps or its screen is locked. Always passed on: a hold made with the button is known
   *  only to the page. */
  letGo(): void {
    const wasHeld = this.isHeld;
    this.dropKey();
    if (this.isWanted && !wasHeld) this.ports.post("cancelled");
  }

  /** Whoever holds the key, it counts no longer. */
  private dropKey(): void {
    this.windowBlurred();
    if (this.isHeld) this.end("cancelled");
  }

  private isHeld = false;

  private windowChange(change: KeyChange): void {
    clearTimeout(this.holdTimer);
    const phase = this.detector.note(change, Date.now());
    if (phase) this.note("window", phase);
    if (change.kind !== "talk_key" || !change.isDown || !change.isAlone) return;
    // A little late rather than a little early, or the mark would be missed.
    this.holdTimer = setTimeout(() => { this.windowChange({ kind: "time_passed" }); }, TALK_HOLD_MS + 10);
  }

  private note(source: Source, phase: TalkPhase): void {
    if (phase !== "down") {
      if (this.isHeld) this.end(phase);
      return;
    }
    if (!this.isWanted || (!this.isHeld && Date.now() - this.endedAt < COPY_MS)) return;
    this.holding.add(source);
    if (this.isHeld) return;
    this.isHeld = true;
    this.ports.post("down");
  }

  private end(phase: "up" | "cancelled"): void {
    this.isHeld = false;
    this.holding.clear();
    this.endedAt = Date.now();
    this.ports.post(phase);
  }

  private ask(): void {
    this.helper = "asking";
    this.isMaybeWatching = true;
    clearTimeout(this.offTimer);
    const request = ++this.request;
    this.ports.watch(true).then(
      () => { if (request === this.request) { this.helper = "on"; this.lastFailure = ""; } },
      (error: unknown) => {
        if (request === this.request) this.helper = "off";
        this.failed("the talk key works only in Crucible's windows", error);
      });
  }

  /** Until the helper confirms it: after god mode is left nobody else would ask again, and it must
   *  not go on watching the keyboard. */
  private turnOff(): void {
    if (!this.isMaybeWatching) return;
    const request = ++this.request;
    this.ports.watch(false).then(
      () => { if (request === this.request) this.isMaybeWatching = false; },
      (error: unknown) => {
        this.failed("the helper may still watch the talk key", error);
        if (request === this.request) this.offTimer = setTimeout(() => { this.turnOff(); }, OFF_AGAIN_MS);
      });
  }

  /** Once for each reason: it is tried again every two seconds. */
  private failed(what: string, error: unknown): void {
    const reason = error instanceof Error ? error.message : "unknown";
    if (reason !== this.lastFailure) this.ports.log(`[god mode] ${what}: ${reason}\n`);
    this.lastFailure = reason;
  }
}
