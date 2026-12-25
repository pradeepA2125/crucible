/** Carries out the driver's screen operations with the native helper, without Electron. */
import { z } from "zod";
import type { Answer } from "../driver/bridge.js";
import { ScreenHelperError, ScreenHelperTimeout, type ScreenHelper, type ScreenRequestType } from "./helper.js";

const MAX_ELEMENTS = 800;
const MAX_TYPED = 4_000;
/** Typing a long text takes many seconds. Under the poller's limit, so the backend hears why. */
const ACT_TIMEOUT_MS = 60_000;
/** A picture is at most 1280 pixels wide or high; as PNG that is a few megabytes at most. */
const MAX_PICTURE_CHARS = 12_000_000;
const VIEW_TIMEOUT_MS = 8_000;
const NOT_INSTALLED = "Screen control isn't installed in this build.";
const UNKNOWN = "Unknown screen operation.";
export const BAD_ARGUMENTS = "That screen request has arguments the app can't use.";

export const noArgs = z.object({}).strict();
export const driveArgs = z.object({ state: z.enum(["on", "off"]) }).strict();
const side = z.number().finite().positive();
const observation = z.number().int().nonnegative();
const name = z.string().min(1);
// Counted as the backend counts, so that an emoji is one character.
const typed = z.string().refine(text => [...text].length <= MAX_TYPED);
const actArgs = z.discriminatedUnion("action", [
  z.object({ action: z.literal("press"), observation, element: name }).strict(),
  z.object({ action: z.literal("type"), observation, element: name.optional(), text: typed, replace: z.boolean().optional() }).strict(),
  z.object({ action: z.literal("key"), observation, key: name }).strict(),
  z.object({ action: z.literal("scroll"), observation, element: name, direction: z.enum(["up", "down", "left", "right"]) }).strict(),
  z.object({ action: z.literal("click"), observation, x: z.number().finite(), y: z.number().finite() }).strict(),
  z.object({ action: z.literal("window"), observation, state: z.enum(["full_screen", "normal", "fill", "left", "right"]) }).strict(),
  z.object({ action: z.literal("drag"), observation, x: z.number().finite(), y: z.number().finite(),
    toX: z.number().finite(), toY: z.number().finite() }).strict(),
  // The helper wants a number, also before any look; opening an app doesn't use it.
  z.object({ action: z.literal("open"), observation: observation.default(0), app: name }).strict(),
]);
/** What came of an action. A refusal is a result, so the operator can tell "paused" from "broken". */
const acted = z.object({ ok: z.boolean(), reason: z.string().optional(), sentence: z.string().optional() });

interface Operation {
  type: ScreenRequestType;
  args: z.ZodType<Record<string, unknown>, z.ZodTypeDef, unknown>;
  timeoutMs?: number;
  result?(answer: Record<string, unknown>): Record<string, unknown>;
}
const picture = z.object({ png: z.string().min(1).max(MAX_PICTURE_CHARS), width: z.number().int().positive(), height: z.number().int().positive() });
const view = z.object({
  windows: z.array(z.object({ app: z.string(), title: z.string().optional(), visible: z.number(), refused: z.boolean() })),
  pictures: z.array(picture), problem: z.string().optional() });
/** Each operation's arguments, which come from a model, turned into the helper's request. */
const operations = new Map<string, Operation>([
  ["screen.permissions", { type: "permissions", args: noArgs }],
  ["screen.apps", { type: "apps", args: noArgs }],
  ["screen.view", { type: "view", args: noArgs, timeoutMs: VIEW_TIMEOUT_MS, result: answer => view.parse(answer) }],
  ["screen.clear", { type: "clear", args: noArgs }],
  ["screen.observe", { type: "observe", args: z.object({ app: z.string().optional() }).strict()
    .transform(args => ({ ...args, maxElements: MAX_ELEMENTS })) }],
  // `rect` arrives shaped like an observed frame; the helper names the sizes `w` and `h`.
  ["screen.point", { type: "point", args: z.object({
    rect: z.object({ x: z.number().finite(), y: z.number().finite(), width: side, height: side }).strict(),
    note: z.string(),
    hold: z.boolean().optional(),
  }).strict().transform(({ rect: { x, y, width, height }, ...rest }) => ({ ...rest, rect: { x, y, w: width, h: height } })) }],
  ["screen.act", { type: "act", args: actArgs, timeoutMs: ACT_TIMEOUT_MS, result: answer => acted.parse(answer) }],
  ["screen.picture", { type: "picture", args: z.object({ observation }).strict(), result: answer => picture.parse(answer) }],
  ["screen.drive", { type: "drive", args: driveArgs }],
]);

export type ScreenHandler = (op: string, args: Record<string, unknown>) => Promise<Answer>;

/** `actTimedOut` is told before the answer: the helper may still be carrying the action out. */
export function screenOps(helper: () => ScreenHelper | null, actTimedOut?: () => void): ScreenHandler {
  return async (op, args) => {
    const operation = operations.get(op);
    if (!operation) return { ok: false, error: UNKNOWN };
    const parsed = operation.args.safeParse(args);
    if (!parsed.success) return { ok: false, error: BAD_ARGUMENTS };
    const screen = helper();
    if (!screen) return { ok: false, error: NOT_INSTALLED };
    try {
      const answer = operation.timeoutMs === undefined ? await screen.request(operation.type, parsed.data)
        : await screen.request(operation.type, parsed.data, operation.timeoutMs);
      return { ok: true, result: operation.result?.(answer) ?? answer };
    } catch (error) {
      if (operation.type === "act" && error instanceof ScreenHelperTimeout) actTimedOut?.();
      // Anything else is a bug; the poller logs it and answers.
      if (error instanceof ScreenHelperError) return { ok: false, error: error.message };
      throw error;
    }
  };
}
