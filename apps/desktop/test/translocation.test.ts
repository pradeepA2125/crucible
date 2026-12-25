import { afterEach, describe, expect, it, vi } from "vitest";

const files = vi.hoisted(() => ({ identity: vi.fn(), realpath: vi.fn(async (path: string) => path) }));
vi.mock("node:fs/promises", async original => ({ ...await original<typeof import("node:fs/promises")>(), realpath: files.realpath }));
vi.mock("../src/update-install.js", () => ({ bundleIdentity: files.identity }));
import { installedApp, translocatedFrom } from "../src/translocation.js";

const MOUNT = "/private/var/folders/2d/x/T/AppTranslocation/FA63A13E-EBDC", COPY = `${MOUNT}/d/Crucible.app`;
const line = (source: string, at = MOUNT) => `${source} on ${at} (nullfs, local, nodev, nosuid, read-only, nobrowse, mounted by kim)`;
const DISK = "/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)";
const same = { bundleId: "io.crucible.desktop", version: "0.9.5", architectures: ["arm64"] };

describe("an app that macOS runs from a hidden copy", () => {
  afterEach(() => { files.identity.mockReset(); files.realpath.mockImplementation(async path => path); });

  it("is found where it is installed, also with spaces in the path", async () => {
    files.identity.mockResolvedValue(same);
    for (const source of ["/Applications/Crucible.app", "/Users/kim/My on Apps/Crucible.app"])
      expect(await installedApp(COPY, async () => [DISK, line(source)].join("\n"))).toBe(source);
  });

  it("is left alone when it runs from where it is installed", async () => {
    const mounts = vi.fn(async () => "");
    expect(await installedApp("/Applications/Crucible.app", mounts)).toBe("/Applications/Crucible.app");
    expect(mounts).not.toHaveBeenCalled();
  });

  it("is not guessed", () => {
    expect(translocatedFrom(COPY, DISK)).toBeNull();
    expect(translocatedFrom(COPY, line("/Applications/Crucible.app", `${MOUNT}0`))).toBeNull();
    expect(translocatedFrom(COPY, line("/Applications/Other.app"))).toBeNull();
    expect(translocatedFrom(COPY, line("Crucible.app"))).toBeNull();
    expect(translocatedFrom(COPY, [line("/a/Crucible.app"), line("/b/Crucible.app")].join("\n"))).toBeNull();
  });

  it("is not the one there now when that was replaced meanwhile, moved, or can't be read", async () => {
    const mounts = async () => line("/Applications/Crucible.app");
    files.identity.mockResolvedValueOnce(same).mockResolvedValueOnce({ ...same, version: "0.9.6" });
    expect(await installedApp(COPY, mounts)).toBeUndefined();
    files.identity.mockRejectedValue(new Error("gone"));
    expect(await installedApp(COPY, mounts)).toBeUndefined();
    files.identity.mockResolvedValue(same);
    files.realpath.mockImplementation(async path => path === COPY ? path : "/elsewhere/Crucible.app");
    expect(await installedApp(COPY, mounts)).toBeUndefined();
    expect(await installedApp(COPY, async () => { throw new Error("no mount"); })).toBeUndefined();
  });
});
