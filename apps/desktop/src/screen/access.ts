/** Whether the screen helper may look at other apps, and take pictures of their windows, for Settings › God mode. */
import { z } from "zod";
import type { ScreenAccess } from "../god-mode-protocol.js";
import type { ScreenHelper } from "./helper.js";

// Settings waits for this with the rest of its answer, so it is shorter than the helper's own limit.
const TIMEOUT_MS = 2_000;
const permissions = z.object({ accessibility: z.boolean(), pictures: z.boolean().default(false) });

export async function readScreenAccess(helper: Pick<ScreenHelper, "request"> | null, what: "accessibility" | "pictures" = "accessibility"): Promise<ScreenAccess> {
  if (!helper) return "unavailable";
  let timer: NodeJS.Timeout | undefined;
  const late = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error("The screen helper did not answer in time.")), TIMEOUT_MS);
  });
  try {
    const answer = permissions.parse(await Promise.race([helper.request("permissions", {}), late]));
    return answer[what] ? "granted" : "missing";
  } catch (error) {
    console.error("[god mode] could not read a screen permission:", error);
    return "unavailable";
  } finally {
    clearTimeout(timer);
  }
}
