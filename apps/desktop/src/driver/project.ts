/** God mode's own project (god mode plan 4). The driver backend belongs to none of the
 * user's projects, so the app gives it a folder of its own inside the profile and opens it
 * through the ordinary project host: that already provides a runtime, Setup for its own
 * provider, and a chat view. */
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";

export const DRIVER_FOLDER_NAME = "God mode";

/** The driver project's folder, created on first use. Never chosen by the user. */
export function driverRoot(profile: string): string {
  const parent = join(profile, "driver");
  mkdirSync(parent, { recursive: true, mode: 0o700 });
  const root = join(parent, DRIVER_FOLDER_NAME);
  mkdirSync(root, { recursive: true, mode: 0o700 });
  return root;
}

export function isDriverRoot(profile: string, root: string): boolean {
  return resolve(root) === resolve(join(profile, "driver", DRIVER_FOLDER_NAME));
}

/** Off unless the app is started with CRUCIBLE_DESKTOP_GOD_MODE set: this is the typed,
 * pre-Stage form of god mode. */
export function godModeEnabled(env: NodeJS.ProcessEnv): boolean {
  return ["1", "true", "yes", "on"].includes((env.CRUCIBLE_DESKTOP_GOD_MODE ?? "").trim().toLowerCase());
}
