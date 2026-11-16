import type { VoiceSessionState } from "../desktop/voice/voiceSession";

export type StagePhase = "Listening" | "Thinking" | "Speaking";

/** What the pill says. `replying`: a typed request is waiting for its answer. */
export function stagePhase(state: VoiceSessionState, replying: boolean): StagePhase {
  if (state.speaking) return "Speaking";
  return state.deciding || state.pending > 0 || replying ? "Thinking" : "Listening";
}

/** Sentences in order; text after the last stop is kept as its own piece. */
export function splitSentences(text: string): string[] {
  return (text.match(/[^.!?]+(?:[.!?]+(?=\s|$)|$)/g) ?? []).map(piece => piece.trim()).filter(Boolean);
}

export interface Said { speaker: "you" | "crucible"; text: string }
const label = (speaker: Said["speaker"]): string => (speaker === "crucible" ? "Crucible" : "You");

/** The Stage's large line and the small one above it: what is being heard right now, else
 *  the newest thing said. */
export function stageLines(said: Said[], partial: string): { speaker: "you" | "crucible" | null; line: string; previous: string } {
  const small = (entry: Said | undefined) => (entry ? `${label(entry.speaker)}: ${entry.text}` : "");
  if (partial.trim()) return { speaker: "you", line: partial, previous: small(said.at(-1)) };
  const current = said.at(-1);
  return { speaker: current?.speaker ?? null, line: current?.text ?? "", previous: small(said.at(-2)) };
}
