import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import { afterEach, describe, expect, it, vi } from "vitest";
import { readScreenAccess } from "../src/screen/access.js";
import { ScreenHelperError } from "../src/screen/helper.js";

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
const answering = (answer: Record<string, unknown>) => ({ request: vi.fn(async () => answer) });

describe("reading the screen permission", () => {
  it("asks the helper for its permissions", async () => {
    const helper = answering({ type: "permissions", id: "s1", accessibility: true });
    expect(await readScreenAccess(helper)).toBe("granted");
    expect(helper.request).toHaveBeenCalledWith("permissions", {});
    expect(await readScreenAccess(answering({ accessibility: false }))).toBe("missing");
  });

  it("is unavailable without a helper", async () => {
    expect(await readScreenAccess(null)).toBe("unavailable");
  });

  it("logs a failed or unreadable read and answers unavailable", async () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const failing = { request: async () => { throw new ScreenHelperError("The screen helper stopped."); } };
    expect(await readScreenAccess(failing)).toBe("unavailable");
    expect(await readScreenAccess(answering({ type: "apps" }))).toBe("unavailable");
    expect(log).toHaveBeenCalledTimes(2);
  });

  it("gives a stuck helper two seconds", async () => {
    vi.useFakeTimers();
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const settled = vi.fn();
    void readScreenAccess({ request: () => new Promise<Record<string, unknown>>(() => {}) }).then(settled);
    await vi.advanceTimersByTimeAsync(1999);
    expect(settled).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(settled).toHaveBeenCalledWith("unavailable");
    expect(log).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });
});

/** main.ts's Settings › God mode branch, evaluated with stand-ins for Electron. */
function settingsBranch(options: { driver?: { screenAccess(): Promise<string>; providerSetup?(): Promise<undefined>; screenControl?: { voiceChoicesChanged(): void } }; platform?: string; document?: string; isDiskFull?: boolean }) {
  const source = readFileSync(new URL("../src/main.ts", import.meta.url), "utf8");
  const constant = /^const ACCESSIBILITY_SETTINGS = .*;$/m.exec(source)?.[0] ?? "";
  const branch = source.slice(source.indexOf('    if(payload.type==="desktop/godModeSettingsRead"'), source.indexOf('    if(payload.type==="desktop/godModeEnter")'));
  const code = transformSync(`${constant}\nasync function run(payload){${branch}}`, { loader: "ts", target: "es2022" }).code;
  const calls: unknown[] = [];
  const driver = options.driver && { runtimeReady: () => true, providerSetup: async () => undefined, ...options.driver };
  const choices = { voiceApproval: false, microphone: "open", voiceApprovalError: "" };
  const godModePreferences = { read: () => ({ ...choices }), change: async (patch: Partial<typeof choices>) => { if (options.isDiskFull) { choices.voiceApprovalError = "The change could not be saved."; throw new Error("The disk is full."); } Object.assign(choices, JSON.parse(JSON.stringify(patch))); } };
  const heard: string[] = [];
  const deps = {
    godModePreferences,
    event: { senderFrame: { url: `app://app/${options.document ?? "settings.html"}` } },
    driverId: driver ? "driver" : undefined, pool: { get: () => driver }, context: {}, requestHost: undefined, godMode: { microphoneChanged: () => { heard.push(choices.microphone); } },
    registry: {}, openDriverSetup: async () => {}, refreshGodAvailability() {}, requestCurrent: () => true,
    post: (message: unknown) => { calls.push(message); }, process: { platform: options.platform ?? "darwin" },
    systemPreferences: { isTrustedAccessibilityClient: (prompt: boolean) => { calls.push(["asked", prompt]); return false; } },
    shell: { openExternal: async (url: string) => { calls.push(["opened", url]); } },
  };
  const run = new Function("d", `const {${Object.keys(deps).join(",")}}=d;${code};return run;`)(deps) as (payload: Record<string, unknown>) => Promise<unknown>;
  return { run: (type: string, more: Record<string, unknown> = {}) => run({ type, ...more }), calls, choices, heard };
}

describe("Settings › God mode screen access in the main process", () => {
  it("reports missing when the helper says Accessibility is off", async () => {
    const helper = answering({ accessibility: false });
    const h = settingsBranch({ driver: { screenAccess: () => readScreenAccess(helper) } });
    await h.run("desktop/godModeSettingsRead");
    expect(h.calls).toEqual([expect.objectContaining({ type: "desktop/godModeSettings", screenAccess: "missing" })]);
  });

  it("answers unavailable when god mode's project is not loaded", async () => {
    const h = settingsBranch({});
    await h.run("desktop/godModeSettingsRead");
    expect(h.calls).toEqual([expect.objectContaining({ screenAccess: "unavailable" })]);
  });

  it("asks macOS to list the app, then opens its Accessibility pane", async () => {
    const h = settingsBranch({});
    await h.run("desktop/godModeOpenScreenAccess");
    expect(h.calls).toEqual([["asked", true], ["opened", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"]]);
  });

  it("opens nothing off macOS or for another document", async () => {
    const other = settingsBranch({ platform: "linux" });
    await other.run("desktop/godModeOpenScreenAccess");
    expect(other.calls).toEqual([]);
    const chat = settingsBranch({ document: "desktop-app.html" });
    await expect(chat.run("desktop/godModeOpenScreenAccess")).rejects.toThrow("Change God mode in Settings.");
    expect(chat.calls).toEqual([]);
  });
});

describe("Settings › God mode approve by voice in the main process", () => {
  const CHANGE = "desktop/godModeSettingsChange";
  const driving = () => { const seen: boolean[] = [];
    const driver = { screenAccess: async () => "granted", screenControl: { voiceChoicesChanged: () => { seen.push(h.choices.voiceApproval); } } };
    const h = settingsBranch({ driver }); return { ...h, seen }; };

  it("reports the choices with the rest", async () => {
    const h = driving(); await h.run("desktop/godModeSettingsRead");
    expect(h.calls).toEqual([expect.objectContaining({ voiceApproval: false, microphone: "open" })]); expect(h.seen).toEqual([]);
  });

  it("stores a change, tells the open card after that, and answers with what it is now", async () => {
    const h = driving(); await h.run(CHANGE, { voiceApproval: true }); await h.run(CHANGE, { voiceApproval: false });
    expect(h.seen).toEqual([true, false]);
    expect(h.calls).toEqual([true, false].map(voiceApproval => ({ type: "desktop/godModeChoices", voiceApproval, microphone: "open", voiceApprovalError: "" })));
  });

  it("a change of the microphone reaches the running session", async () => {
    const h = driving(); await h.run(CHANGE, { microphone: "hold" });
    expect(h.heard).toEqual(["hold"]); expect(h.calls).toEqual([expect.objectContaining({ type: "desktop/godModeChoices", microphone: "hold" })]);
  });

  it("says when it could not be saved, and tells the open card in that case too", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const changed = vi.fn(), h = settingsBranch({ isDiskFull: true, driver: { screenAccess: async () => "granted", screenControl: { voiceChoicesChanged: changed } } });
    await h.run(CHANGE, { voiceApproval: true });
    expect(changed).toHaveBeenCalledOnce(); expect(h.calls).toEqual([{ type: "desktop/godModeChoices", voiceApproval: false, microphone: "open", voiceApprovalError: "The change could not be saved." }]);
  });

  it("a change is answered without waiting for the Accessibility or the provider read", async () => {
    const never = () => new Promise<never>(() => {});
    const h = settingsBranch({ driver: { screenAccess: never, providerSetup: never, screenControl: { voiceChoicesChanged() {} } } });
    await h.run(CHANGE, { voiceApproval: true });
    expect(h.calls).toEqual([expect.objectContaining({ voiceApproval: true })]);
  });

  it("only the settings page may change it", async () => {
    for (const document of ["desktop-app.html", "god-mode.html", "screen.html"]) {
      const h = settingsBranch({ document }); await expect(h.run(CHANGE, { voiceApproval: true })).rejects.toThrow("Change God mode in Settings.");
      expect(h.choices.voiceApproval).toBe(false);
    }
  });
});
