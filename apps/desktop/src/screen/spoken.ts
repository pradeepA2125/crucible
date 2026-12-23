/** What the user's words mean for the approval card that is open. Pure, and strict on purpose: the
 *  whole utterance must be the answer, so anything with more in it, or a question, is none. */
import type { CardView } from "./views.js";

export type SpokenAnswer = { kind: "approve"; phrase: string } | { kind: "reject" } | { kind: "bare_yes" } | null;

/** Said to a bare yes. No approving phrase may be in it: the voice session drops words that repeat
 *  what it has just said, and the user answers this right away. */
export const BARE_YES_TEXT = "I need more than a yes. Use the card, or say it in full.";

const MAX_PHRASE_CHARS = 60;
const YES = "ok|okay|yes|yeah|yep|yup|sure|alright";
const FILLERS = new RegExp(`\\b(?:please|just|now|then|thanks|thank you|hey|crucible|${YES})\\b`, "g");
const A_YES = new RegExp(`\\b(?:${YES})\\b`);
const THAT = "(?:it|that|this|them)";
const APPROVES = /^(?:approve(?: (?:it|that|this))?|approved|go for it|go ahead|do it|do that)$/;
/** The card's own verb, so that "send it" never approves a deletion. */
const OWN_VERB: Partial<Record<CardView["kind"], RegExp>> = {
  send: new RegExp(`^send ${THAT}$`),
  delete: new RegExp(`^(?:delete|remove) ${THAT}$`),
  replace: new RegExp(`^replace ${THAT}$`),
  share: new RegExp(`^share ${THAT}$`),
};
const REJECTS = new RegExp(`^(?:(?:don't|do not) (?:send|delete|remove|replace|share|buy|do|approve) ${THAT}|reject it)$`);

/** May stand before an approval, and is one alone. "Go ahead and" by itself is an unfinished one. */
const GO_AHEAD = /^go ahead (?:and )?(?=.)/;

const tidy = (text: string) => text.replace(/\s+/g, " ").trim();

/** What the countdown quotes. */
const phraseOf = (text: string) => [...tidy(text)].slice(0, MAX_PHRASE_CHARS).join("");

export function spokenAnswer(text: string, card: Pick<CardView, "kind">): SpokenAnswer {
  const plain = text.normalize("NFKC").toLowerCase().replace(/[‘’]/g, "'");
  if (/[?؟]/.test(plain)) return null; // the full-width one is a plain one by now
  // Letters and digits of every script stay, so words in another language are never taken for nothing.
  const words = tidy(plain.replace(/[^\p{L}\p{M}\p{N}']+/gu, " ").replace(/(?<!\p{L})'|'(?!\p{L})/gu, " "));
  const rest = tidy(words.replace(FILLERS, " "));
  if (!rest) return A_YES.test(words) ? { kind: "bare_yes" } : null;
  // "No" says nothing by itself, and must never be dropped before an approval.
  if (REJECTS.test(tidy(rest.replace(/\bno\b/g, " ")))) return { kind: "reject" };
  const approval = rest.replace(GO_AHEAD, "");
  return APPROVES.test(approval) || OWN_VERB[card.kind]?.test(approval) ? { kind: "approve", phrase: phraseOf(text) } : null;
}
