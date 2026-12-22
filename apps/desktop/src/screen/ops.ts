/** Carries out the driver's screen operations with the native helper, without Electron. */
import { z } from "zod";
import type { Answer } from "../driver/bridge.js";
import { ScreenHelperError, type ScreenHelper, type ScreenRequestType } from "./helper.js";

const MAX_ELEMENTS = 400;
const NOT_INSTALLED = "Screen control isn't installed in this build.";
const UNKNOWN = "Unknown screen operation.";
const BAD_ARGUMENTS = "That screen request has arguments the app can't use.";

const none = z.object({}).strict();
const side = z.number().finite().positive();
/** Each operation's arguments, which come from a model, turned into the helper's request. */
const operations = new Map<string, { type: ScreenRequestType; args: z.ZodType<Record<string, unknown>, z.ZodTypeDef, unknown> }>([
  ["screen.permissions", { type: "permissions", args: none }],
  ["screen.apps", { type: "apps", args: none }],
  ["screen.clear", { type: "clear", args: none }],
  ["screen.observe", { type: "observe", args: z.object({ app: z.string().optional() }).strict()
    .transform(args => ({ ...args, maxElements: MAX_ELEMENTS })) }],
  // `rect` arrives shaped like an observed frame; the helper names the sizes `w` and `h`.
  ["screen.point", { type: "point", args: z.object({
    rect: z.object({ x: z.number().finite(), y: z.number().finite(), width: side, height: side }).strict(),
    note: z.string(),
  }).strict().transform(({ rect: { x, y, width, height }, note }) => ({ rect: { x, y, w: width, h: height }, note })) }],
]);

export function screenOps(helper: () => ScreenHelper | null): (op: string, args: Record<string, unknown>) => Promise<Answer> {
  return async (op, args) => {
    const operation = operations.get(op);
    if (!operation) return { ok: false, error: UNKNOWN };
    const parsed = operation.args.safeParse(args);
    if (!parsed.success) return { ok: false, error: BAD_ARGUMENTS };
    const screen = helper();
    if (!screen) return { ok: false, error: NOT_INSTALLED };
    try {
      return { ok: true, result: await screen.request(operation.type, parsed.data) };
    } catch (error) {
      // Anything else is a bug; the poller logs it and answers.
      if (error instanceof ScreenHelperError) return { ok: false, error: error.message };
      throw error;
    }
  };
}
