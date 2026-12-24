import type { VoiceSessionState } from "../desktop/voice/voiceSession";

export type StagePhase = "Starting" | "Listening" | "Hold ⌥ to talk" | "Muted" | "Not listening" | "Thinking" | "Speaking";
/** Whether the voice session can hear: it says Listening only once it can. "hold": it will, while the talk
 *  key or the button is held. "muted": it runs, with the microphone closed. */
export type StageVoice = "starting" | "on" | "hold" | "muted" | "off";

/** What the pill says. `replying`: a typed request is waiting for its answer. */
export function stagePhase(state: VoiceSessionState, replying: boolean, voice: StageVoice): StagePhase {
  if (state.holding) return "Listening";
  if (state.speaking) return "Speaking";
  if (state.deciding || state.pending > 0 || replying) return "Thinking";
  return voice === "on" ? "Listening" : voice === "hold" ? "Hold ⌥ to talk" : voice === "muted" ? "Muted" : voice === "starting" ? "Starting" : "Not listening";
}

/** A typed request waits for its answer, or for the result of the screen task it started, and the
 *  newest line is still the user's: the Stage says "On it." meanwhile, as the voice layer does for
 *  a spoken one (not spoken here). */
export function typedAcknowledgement(waiting: boolean, latest: { speaker: "you" | "crucible" } | undefined): boolean {
  return waiting && latest?.speaker === "you";
}

/** Quiet enough for god mode to speak up (plan 6): the user is not speaking, their words are
 *  not being decided or answered, no typed request is waiting, and nothing is still playing
 *  (the host finishes synthesising before the renderer finishes playing). */
export function overlayQuiet(state: VoiceSessionState, typing: boolean): boolean {
  return !state.capturing && !state.holding && !state.partial.trim() && !state.deciding && state.pending === 0 && !state.speaking && !typing;
}

/** Sentences in order; text after the last stop is kept as its own piece. */
export function splitSentences(text: string): string[] {
  return (text.match(/[^.!?]+(?:[.!?]+(?=\s|$)|$)/g) ?? []).map(piece => piece.trim()).filter(Boolean);
}

export interface Said { speaker: "you" | "crucible"; text: string;
  /** The user's words were sent on as work. Not so an answer to a card, which nothing is said to. */
  isRequest?: boolean }

/** The Stage's large line and the small one above it: what is being heard right now, else
 *  the newest thing said. */
export function stageLines(said: Said[], partial: string): { speaker: "you" | "crucible" | null; line: string; previous: Said | null } {
  if (partial.trim()) return { speaker: "you", line: partial, previous: said.at(-1) ?? null };
  const current = said.at(-1);
  return { speaker: current?.speaker ?? null, line: current?.text ?? "", previous: said.at(-2) ?? null };
}
