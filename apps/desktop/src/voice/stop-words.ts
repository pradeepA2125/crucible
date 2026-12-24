/** "Stop" said while Crucible works in the user's apps. A model takes seconds to understand words, and
 *  a message goes out three seconds after it is announced, so these are matched as they are. English
 *  only; in other languages the user has the Stop button and Esc twice. */
const OPENING = "(?:(?:please|oh|okay|ok|hey|crucible|actually|sorry)\\s+)*";
const STOP = "(?:stop|cancel|abort|halt|wait|hold on|hang on|no|nope|not yet|never ?mind|don ?t|do not|quit)";
/** What may follow without asking for anything else: "don't send it", "wait a second, please". */
const REST = "(?:\\s+(?:stop|cancel|wait|no|don ?t|do|not|it|that|this|the|a|an|now|yet|please|send|sending|delete|deleting|share|sharing|do|doing|message|mail|email|task|everything|second|sec|minute|moment|there|crucible))*";
const BEGINS = new RegExp(`^${OPENING}${STOP}(?:\\s|$)`, "u");
const ONLY = new RegExp(`^${OPENING}${STOP}${REST}$`, "u");

/** `only`: nothing else was asked for. `and_more`: "no, to Dana" stops too, and is a request as well. */
export function stopIn(text: string): "none" | "only" | "and_more" {
  const words = text.toLowerCase().normalize("NFKC").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
  if (!BEGINS.test(words)) return "none";
  return ONLY.test(words) ? "only" : "and_more";
}
