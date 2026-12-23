/** What the strip and the card are given to show. */
import { z } from "zod";

const length = z.number().finite().nonnegative();
export const screenRect = z.object({ x: z.number().finite(), y: z.number().finite(), width: length, height: length });
export const statusArgs = z.object({
  state: z.enum(["driving", "waiting", "paused", "idle"]), title: z.string(), detail: z.string(),
}).strict();
export const cardView = z.object({
  id: z.string().min(1),
  kind: z.enum(["send", "delete", "replace", "buy", "share", "other"]),
  title: z.string(), approve: z.string().min(1), reject: z.string().min(1), app: z.string(),
  facts: z.array(z.tuple([z.string(), z.string()])),
  content: z.array(z.string()),
  /** The control it is about, in the helper's screen coordinates (top-left of the primary screen). */
  rect: screenRect.strict().nullable(),
  /** Shown above the content; empty when there is nothing to say. */
  note: z.string(),
  /** It may pay for something: only a click counts, whatever kind it is worded as. So it does when an
   *  older backend doesn't say. */
  needs_click: z.boolean().default(true),
}).strict();

export type ScreenRect = z.infer<typeof screenRect>;
export type Status = z.infer<typeof statusArgs>;
export type CardView = z.infer<typeof cardView>;
/** Why acting is paused. Only `user_input` needs a Continue; a password field ends by itself. */
export type PauseReason = "user_input" | "secure_input";
/** A spoken approval that goes through when it reaches zero. `phrase` is what the user said, `doing` what
 *  is about to happen ("Sending"). */
export interface Countdown { left: 3 | 2 | 1; phrase: string; doing: string }
/** `idle` hides the strip. `reason` is set only while paused. */
export interface StripView extends Status { reason: PauseReason | null }
