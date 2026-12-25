/** Where the app that is running is installed.
 *
 *  macOS runs an app that still carries the download mark from a read-only copy (App Translocation),
 *  mounted at a random path. An update installed by Crucible itself carries that mark on purpose, so
 *  that Gatekeeper checks it, and from then on the app always runs that way. What has to be replaced
 *  is the app the copy was made from, which the mount names. */
import { execFile } from "node:child_process";
import { realpath } from "node:fs/promises";
import { basename, isAbsolute } from "node:path";
import { promisify } from "node:util";
import { bundleIdentity } from "./update-install.js";

const COPY = /^(.*\/AppTranslocation\/[^/]+)\/d\/([^/]+\.app)$/;

/** From `mount`'s output: the app that `copy` was made from, or null. */
export function translocatedFrom(copy: string, mounts: string): string | null {
  const parts = COPY.exec(copy);
  if (!parts) return null;
  const at = ` on ${parts[1]} (`;
  const sources = mounts.split("\n").filter(line => line.includes(at)).map(line => line.slice(0, line.indexOf(at)));
  const source = sources[0];
  return sources.length === 1 && source && isAbsolute(source) && basename(source) === parts[2] ? source : null;
}

async function listMounts(): Promise<string> {
  return (await promisify(execFile)("/sbin/mount", [], { timeout: 10_000, maxBuffer: 1024 * 1024 })).stdout;
}

/** Undefined when it can't be told; an update can then only be put in place by hand. */
export async function installedApp(running: string, mounts: () => Promise<string> = listMounts): Promise<string | undefined> {
  if (!running.includes("/AppTranslocation/")) return running;
  try {
    const copy = await realpath(running), source = translocatedFrom(copy, await mounts());
    if (!source || await realpath(source) !== source) return undefined;
    // The app may have been replaced since this one started.
    const [here, there] = [await bundleIdentity(copy), await bundleIdentity(source)];
    return here.bundleId === there.bundleId && here.version === there.version ? source : undefined;
  } catch { return undefined; }
}
