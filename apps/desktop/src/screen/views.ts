/** What the strip is given to show. */
import { z } from "zod";

const length = z.number().finite().nonnegative();
export const screenRect = z.object({ x: z.number().finite(), y: z.number().finite(), width: length, height: length });
export const statusArgs = z.object({
  state: z.enum(["driving", "paused", "idle"]), title: z.string(), detail: z.string(),
}).strict();

export type ScreenRect = z.infer<typeof screenRect>;
export type Status = z.infer<typeof statusArgs>;
/** Why acting is paused. Only `user_input` needs a Continue; a password field ends by itself. */
export type PauseReason = "user_input" | "secure_input";
/** `idle` hides the strip. `reason` is set only while paused. */
export interface StripView extends Status { reason: PauseReason | null }
