import { afterEach, describe, expect, it } from "vitest";
import { mkdtempSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DRIVER_FOLDER_NAME, driverRoot, godModeEnabled, isDriverRoot } from "../src/driver/project.js";

const dirs: string[] = [];
afterEach(() => dirs.splice(0).forEach(dir => rmSync(dir, { recursive: true, force: true })));

describe("god mode's own project", () => {
  it("its folder is inside the profile, private, and recognised", () => {
    const profile = mkdtempSync(join(tmpdir(), "gm-profile-")); dirs.push(profile);
    const root = driverRoot(profile);
    expect(root).toBe(join(profile, "driver", DRIVER_FOLDER_NAME));
    expect(DRIVER_FOLDER_NAME).toBe("God mode");
    expect(statSync(root).isDirectory()).toBe(true);
    if (process.platform !== "win32") expect(statSync(join(profile, "driver")).mode & 0o077).toBe(0);
    expect(driverRoot(profile)).toBe(root);   // idempotent
    expect(isDriverRoot(profile, root)).toBe(true);
    expect(isDriverRoot(profile, join(profile, "driver"))).toBe(false);
    expect(isDriverRoot(profile, "/work/God mode")).toBe(false);
  });

  it("god mode is on unless the flag turns it off", () => {
    expect(godModeEnabled({})).toBe(true);
    for (const on of ["1", "true", "YES", " on ", "", "maybe"]) expect(godModeEnabled({ CRUCIBLE_DESKTOP_GOD_MODE: on })).toBe(true);
    for (const off of ["0", "false", " NO ", "off"]) expect(godModeEnabled({ CRUCIBLE_DESKTOP_GOD_MODE: off })).toBe(false);
  });
});
