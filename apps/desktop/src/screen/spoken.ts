/** What the user's words mean for the approval card that is open. Pure, and strict on purpose: the
 *  whole utterance must be the answer, so anything with more in it, or a question, is none. */
import type { CardView } from "./views.js";

export type SpokenAnswer = { kind: "approve"; phrase: string } | { kind: "reject" } | { kind: "bare_yes" } | null;

const MAX_PHRASE_CHARS = 60;
const YES = "ok|okay|yes|yeah|yep|yup|sure|alright";
const FILLERS = new RegExp(`\\b(?:please|just|now|then|thanks|thank you|hey|crucible|${YES})\\b`, "g");
const A_YES = new RegExp(`\\b(?:${YES})\\b`);
const THAT = "(?:it|that|this|them)";
const APPROVES = /^(?:approve(?: (?:it|that|this))?|approved|go for it|go ahead|do it|do that)$/;
/** The card's own verb, so that "send it" never approves a deletion. */
const OWN_VERB: Partial<Record<CardView["kind"], RegExp>> = {
  send: new RegExp(`^(?:go ahead and )?send ${THAT}$`),
  delete: new RegExp(`^(?:go ahead and )?(?:delete|remove) ${THAT}$`),
  share: new RegExp(`^(?:go ahead and )?share ${THAT}$`),
};
const REJECTS = new RegExp(`^(?:(?:don't|do not) (?:send|delete|remove|share|buy|do|approve) ${THAT}|reject it)$`);

const tidy = (text: string) => text.replace(/\s+/g, " ").trim();

/** What the countdown quotes. */
const phraseOf = (text: string) => [...tidy(text)].slice(0, MAX_PHRASE_CHARS).join("");

export function spokenAnswer(text: string, card: CardView): SpokenAnswer {
  const plain = text.normalize("NFKC").toLowerCase().replace(/[‘’]/g, "'");
  if (plain.includes("?")) return null;
  // Letters and digits of every script stay, so words in another language are never taken for nothing.
  const words = tidy(plain.replace(/[^\p{L}\p{M}\p{N}']+/gu, " ").replace(/(?<!\p{L})'|'(?!\p{L})/gu, " "));
  const rest = tidy(words.replace(FILLERS, " "));
  if (!rest) return A_YES.test(words) ? { kind: "bare_yes" } : null;
  // "No" says nothing by itself, and must never be dropped before an approval.
  if (REJECTS.test(tidy(rest.replace(/\bno\b/g, " ")))) return { kind: "reject" };
  return APPROVES.test(rest) || OWN_VERB[card.kind]?.test(rest) ? { kind: "approve", phrase: phraseOf(text) } : null;
}
