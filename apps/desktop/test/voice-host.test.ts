import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { VoiceMeaning } from "@crucible/editor-client";
import { ScreenControl, type CardMeaning, type CardView, type Countdown } from "../src/screen/control.js";
import { voiceCardFor } from "../src/driver/wiring.js";
import { UserPresence } from "../src/screen/presence.js";
import { voiceRequest } from "../src/voice/protocol.js";
import { VoiceHost, type VoiceCard, type VoiceSnapshot, type VoiceThread } from "../src/voice/host.js";

const mocks = vi.hoisted(() => ({
  vadPath: vi.fn(async (): Promise<string> => "/verified/vad.bin"),
  detect: vi.fn(async (_pcm: ArrayBuffer, _signal: AbortSignal): Promise<number[]> => [0.91, 0.12]),
  speak: vi.fn<(text: string, audio: (pcm: ArrayBuffer, sampleRate: number) => void, signal: AbortSignal) => Promise<void>>(),
  recognizer: vi.fn<(path: string, model: string, failure: (error: Error) => void, prompt?: string) => void>(),
  synthesizer: vi.fn(),
  pocketInstalled: vi.fn(async (): Promise<boolean> => false),
  // Windows refuses a file that is not a program (truncated, quarantined) by throwing from
  // spawn itself, before any callback: EFTYPE.
  spawnThrows: false,
}));

vi.mock("node:child_process", async importOriginal => {
  const actual = await importOriginal<typeof import("node:child_process")>();
  return {
    ...actual,
    execFile: ((...args: Parameters<typeof actual.execFile>) => {
      if (mocks.spawnThrows) throw Object.assign(new Error("spawn EFTYPE"), { code: "EFTYPE", errno: -4028, syscall: "spawn" });
      return actual.execFile(...args);
    }) as typeof actual.execFile,
  };
});

vi.mock("../src/voice/assets.js", async importOriginal => ({
  ...(await importOriginal<typeof import("../src/voice/assets.js")>()),
  VoiceAssets: class {
    constructor(_directory: string, _fetch: unknown,
      private readonly pack: import("../src/voice/assets.js").PocketPack | null = null) {}
    async installed() { return ["whisper-small"]; }
    pocketInstalled = mocks.pocketInstalled;
    async verifiedPath() { return "/verified/model.bin"; }
    async verifiedPocketPath() { return "/verified/pocket"; }
    verifiedVadPath = mocks.vadPath;
    async cancelAndWait() {}
    get pocketEngine() { return this.pack?.engine ?? null; }
    pocketDownloadBytes() { return this.pack?.files.reduce((total, file) => total + file.bytes, 0) ?? 0; }
  },
}));
vi.mock("../src/voice/workers.js", async importOriginal => ({
  ...(await importOriginal<typeof import("../src/voice/workers.js")>()),
  Recognizer: class {
    constructor(...args: [string, string, (error: Error) => void, string?]) { mocks.recognizer(...args); }
    async wait() {}
    close() {}
  },
  Detector: class {
    get usable() { return true; }
    async wait() {}
    detect = mocks.detect;
    close() {}
  },
  Synthesizer: class {
    constructor() { mocks.synthesizer(); }
    async wait() {}
    speak = mocks.speak;
    close() {}
  },
}));

const directories: string[] = [];
const sessions: VoiceHost[] = [];
const active = (turnId: string): VoiceSnapshot => ({ active: true, turnId, processId: "process-1" });
afterEach(async () => {
  await Promise.all(sessions.splice(0).map(session => session.dispose()));
  mocks.speak.mockReset();
  mocks.recognizer.mockReset();
  mocks.synthesizer.mockReset();
  mocks.pocketInstalled.mockReset();
  mocks.pocketInstalled.mockResolvedValue(false);
  await Promise.all(directories.splice(0).map(path => rm(path, { recursive: true, force: true })));
});

/** A helper folder: `crucible-whisper` answers the CPU check with `cpu`; others are plain files. */
async function helpers(names: string[], cpu = "cpu ok"): Promise<string> {
  const path = await mkdtemp(join(tmpdir(), "crucible-voice-host-"));
  directories.push(path);
  await Promise.all(names.map(file => writeFile(join(path, file),
    file.startsWith("crucible-whisper") ? `#!/bin/sh\necho '${cpu}'\n[ '${cpu}' = 'cpu ok' ] || exit 3\n` : "", { mode: 0o700 })));
  return path;
}

function statusHost(path: string, platform: string, architecture: string, pocketWorker?: string) {
  const host = new VoiceHost({
    profile: path, helpers: path, platform, architecture,
    thread: async () => { throw new Error("no thread"); }, publish: () => {},
    ...(pocketWorker ? { pocketWorker: { script: pocketWorker, open: () => { throw new Error("not opened"); } } } : {}),
  });
  sessions.push(host);
  return host;
}

async function fixture(first: VoiceSnapshot, options: {
  voiceModel?: string | null; vocabulary?: VoiceThread["vocabulary"]; tts?: "system" | "none";
  card?: () => VoiceCard | undefined;
} = {}) {
  const path = await helpers(["crucible-whisper", "crucible-tts"]);
  let snapshot = first;
  const sendIdle = vi.fn<VoiceThread["sendIdle"]>().mockResolvedValue(undefined);
  const submit = vi.fn<VoiceThread["submit"]>().mockImplementation(async request => ({
    message_id: request.message_id, turn_id: request.expected_turn_id, kind: "reply",
    status: "answered", text: "Still working.",
  }));
  const decide = vi.fn<VoiceThread["decide"]>().mockResolvedValue({
    decisionId: "d1", turn: "complete", action: "reply", say: "It's going well.", request: "", turnId: null,
  });
  const commit = vi.fn<VoiceThread["commit"]>().mockResolvedValue({ action: "reply" });
  const narrate = vi.fn<VoiceThread["narrate"]>().mockResolvedValue("Done. The tests pass.");
  const thread: VoiceThread = {
    current: () => true, snapshot: async () => snapshot, submit, sendIdle, receipt: async () => null,
    decide, commit, narrate,
    vocabulary: options.vocabulary ?? (async () => []),
  };
  const events: Record<string, unknown>[] = [];
  const traces: { source: string; event: string; data: Record<string, unknown> }[] = [];
  const host = new VoiceHost({
    profile: path, helpers: path, platform: "darwin", architecture: "arm64",
    thread: async () => thread, publish: event => events.push(event),
    diagnostics: { write: (source, event, data) => traces.push({ source, event, data }) },
    ...(options.card ? { card: options.card } : {}),
  });
  sessions.push(host);
  const started = await host.request({ type: "start", threadId: "thread",
    stt: "whisper-small", tts: options.tts ?? "system", ...(options.voiceModel !== undefined ? { voiceModel: options.voiceModel } : {}) },
  ) as { sessionId: string; vad?: boolean };
  const { sessionId } = started;
  return { host, sessionId, started, thread, submit, sendIdle, decide, commit, narrate, events, traces,
    setSnapshot: (value: VoiceSnapshot) => { snapshot = value; } };
}

describe("voice capabilities on every platform", () => {
  // POSIX shell-script stand-ins for the helper.
  it.skipIf(process.platform === "win32")("a CPU without AVX2 makes voice unavailable with the reason", async () => {
    const path = await helpers(["crucible-whisper"], "cpu unsupported");
    expect(await statusHost(path, "linux", "x64").status()).toMatchObject({
      available: false, reason: "Local voice needs a processor with AVX2 (most made since 2013).",
    });
  });

  // POSIX shell-script stand-ins for the helper.
  it.skipIf(process.platform === "win32")("a CPU check that could not run is tried again", async () => {
    const path = await helpers([]);
    // Fails the first time (a busy machine, a first-run security scan), answers the second.
    await writeFile(join(path, "crucible-whisper"),
      `#!/bin/sh\nif [ -f "${path}/ran" ]; then echo 'cpu ok'; else touch "${path}/ran"; exit 1; fi\n`, { mode: 0o700 });
    const host = statusHost(path, "linux", "x64");
    expect(await host.status()).toMatchObject({ available: false, reason: "Local voice could not start its speech helper." });
    expect(await host.status()).toMatchObject({ available: true });
  });

  it("Apple Silicon status spawns no CPU check", async () => {
    // A helper that would refuse if asked: arm64 builds have no x86 baseline, so it is never asked.
    const path = await helpers(["crucible-whisper", "crucible-tts"], "cpu unsupported");
    expect(await statusHost(path, "darwin", "arm64").status()).toMatchObject({ available: true });
  });

  it("a build without the speech helper says so", async () => {
    const path = await helpers([]);
    expect(await statusHost(path, "linux", "x64").status()).toMatchObject({
      available: false, reason: "Local voice is not included in this build.",
    });
  });

  // POSIX shell-script stand-ins for the helper.
  it.skipIf(process.platform === "win32")("linux status offers Pocket from the worker, not system", async () => {
    const path = await helpers(["crucible-whisper", "crucible-tts"]);
    const worker = join(path, "voice-pocket-worker.cjs");
    await writeFile(worker, "");
    mocks.pocketInstalled.mockResolvedValue(true);
    expect(await statusHost(path, "linux", "x64", worker).status()).toEqual({
      available: true, installed: ["whisper-small"], tts: ["pocket"], pocketAvailable: true,
      pocketDownloadBytes: 199_269_026, pocketEngine: "onnx",
    });
  });

  it("a helper the system refuses to start is reported as could not start, never thrown", async () => {
    const path = await helpers(["crucible-whisper"]);
    mocks.spawnThrows = true;
    try {
      expect(await statusHost(path, "linux", "x64").status())
        .toMatchObject({ available: false, reason: "Local voice could not start its speech helper." });
    } finally { mocks.spawnThrows = false; }
  });

  it("status on win32 finds .exe helpers without an execute bit", async () => {
    const path = await helpers([]);
    await writeFile(join(path, "crucible-whisper.exe"), "", { mode: 0o600 });
    // The CPU check cannot run a Windows program here; a helper that will not start is reported, not thrown.
    const status = await statusHost(path, "win32", "x64").status();
    expect(status.reason).not.toBe("Local voice is not included in this build.");
  });

  it("Apple Silicon still offers the system voice and CoreML Pocket", async () => {
    const path = await helpers(["crucible-whisper", "crucible-tts", "crucible-pocket-tts"]);
    expect(await statusHost(path, "darwin", "arm64").status()).toMatchObject({
      available: true, tts: ["system"], pocketAvailable: true, pocketEngine: "coreml",
    });
  });

  it("a text-only session never starts a synthesizer", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, events } = await fixture(idle, { tts: "none" });
    expect(mocks.synthesizer).not.toHaveBeenCalled();
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "hi there", silenceMs: 700, finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    await vi.waitFor(() => expect(events.some(event => event.type === "reply")).toBe(true));
    expect(events.some(event => event.type === "speaking" || event.type === "audio")).toBe(false);
    expect(mocks.speak).not.toHaveBeenCalled();
  });
});

describe("project words for speech recognition", () => {
  it("start primes the recognizer with the project's names", async () => {
    await fixture(active("turn-a"), { vocabulary: async () => ["crucible", "ControllerLoop"] });
    expect(mocks.recognizer).toHaveBeenCalledWith(expect.stringContaining("crucible-whisper"),
      "/verified/model.bin", expect.any(Function), "crucible, ControllerLoop");
  });

  it("a vocabulary failure starts the recognizer without project words", async () => {
    await fixture(active("turn-a"), { vocabulary: async () => { throw new Error("offline"); } });
    expect(mocks.recognizer.mock.calls[0]?.[3]).toBeUndefined();
  });

  it("a slow vocabulary is not waited for beyond its limit", async () => {
    const started = performance.now();
    await fixture(active("turn-a"), { vocabulary: signal => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason));
    }) });
    expect(mocks.recognizer.mock.calls[0]?.[3]).toBeUndefined();
    expect(performance.now() - started).toBeLessThan(4000);
  });
});

describe("desktop voice admission", () => {
  it("keeps an active utterance tied to its original turn and submits it once", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, submit, sendIdle, setSnapshot, events } = await fixture(active("turn-a"));
    await host.request({ type: "snapshot", sessionId, utteranceId: "utterance-a" });
    setSnapshot(active("turn-b"));
    const message = { type: "submit", sessionId, utteranceId: "utterance-a",
      text: "How is it going?", intent: "question" } as const;
    await host.request(message);
    await expect(host.request(message)).rejects.toThrow("no longer open");
    expect(submit).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      expected_turn_id: "turn-a", expected_process_id: "process-1", intent: "question",
    }), expect.any(AbortSignal));
    expect(sendIdle).not.toHaveBeenCalled();
    expect(events).toContainEqual(expect.objectContaining({ type: "receipt" }));
  });

  it("refuses an idle utterance when a coding turn began before admission", async () => {
    const { host, sessionId, submit, sendIdle, setSnapshot } = await fixture({ active: false, turnId: null, processId: "process-1" });
    await host.request({ type: "snapshot", sessionId, utteranceId: "utterance-a" });
    setSnapshot(active("turn-b"));
    await expect(host.request({ type: "submit", sessionId, utteranceId: "utterance-a",
      text: "Do the next step.", intent: "auto" })).rejects.toThrow("coding turn changed");
    expect(submit).not.toHaveBeenCalled();
    expect(sendIdle).not.toHaveBeenCalled();
  });

  it("discards generated audio after barge-in while preserving the backend receipt", async () => {
    let produceAudio: ((pcm: ArrayBuffer, sampleRate: number) => void) | undefined;
    mocks.speak.mockImplementation(async (_text, audio) => { produceAudio = audio; });
    const { host, sessionId, events } = await fixture(active("turn-a"));
    await host.request({ type: "snapshot", sessionId, utteranceId: "utterance-a" });
    await host.request({ type: "submit", sessionId, utteranceId: "utterance-a", text: "Status?", intent: "auto" });
    expect(produceAudio).toBeDefined();
    produceAudio!(new ArrayBuffer(2), 24000);
    await host.request({ type: "interrupt", sessionId });
    produceAudio!(new ArrayBuffer(2), 24000);
    expect(events.filter(event => event.type === "audio")).toHaveLength(1);
    expect(events).toContainEqual(expect.objectContaining({ type: "receipt" }));
  });

  it("preserves the captured turn while the transcript waits for review", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, submit, sendIdle, setSnapshot } = await fixture(active("turn-a"));
    await host.request({ type: "snapshot", sessionId, utteranceId: "review" });
    expect(mocks.speak).not.toHaveBeenCalled();
    expect(submit).not.toHaveBeenCalled();
    expect(sendIdle).not.toHaveBeenCalled();
    setSnapshot(active("turn-b"));
    await host.request({ type: "submit", sessionId, utteranceId: "review", text: "Use SQLite.", intent: "auto" });
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({ expected_turn_id: "turn-a" }), expect.any(AbortSignal));
  });
});

const idle: VoiceSnapshot = { active: false, turnId: null, processId: "process-1" };
const flush = () => new Promise(resolve => setTimeout(resolve, 0));
const refusal = (status: number, code: string) => Object.assign(new Error(code), { status, detail: { code } });

describe("desktop voice front-man", () => {
  it("decide forwards to the thread and returns the decision", async () => {
    const { host, sessionId, decide } = await fixture(idle);
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    const decision = await host.request({ type: "decide", sessionId, utteranceId: "u1",
      text: "how is it going", silenceMs: 700, finalCall: false });
    expect(decision).toEqual({ decisionId: "d1", turn: "complete", action: "reply", say: "It's going well.", request: "" });
    expect(decide).toHaveBeenCalledExactlyOnceWith({ utterance: "how is it going", silenceMs: 700, finalCall: false,
      expectedProcessId: "process-1" }, expect.any(AbortSignal));
  });

  it("decide reports an unavailable voice agent as a refusal", async () => {
    const { host, sessionId, decide } = await fixture(idle);
    decide.mockRejectedValueOnce(refusal(503, "voice_agent_unavailable"));
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    expect(await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "hello", silenceMs: 700,
      finalCall: false })).toEqual({ refused: "voice_agent_unavailable" });
  });

  it("decide passes the voice agent's own reason with the refusal", async () => {
    const { host, sessionId, decide } = await fixture(idle);
    decide.mockRejectedValueOnce(Object.assign(new Error("x"), {
      status: 503, detail: { code: "voice_agent_unavailable", message: "Connect again in Crucible settings." } }));
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    expect(await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "hello", silenceMs: 700,
      finalCall: false })).toEqual({ refused: "voice_agent_unavailable", message: "Connect again in Crucible settings." });
  });

  it("records what the app traced, and the decide and commit it carried out", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, traces } = await fixture(idle);
    await host.request({ type: "trace", sessionId, event: "resume", data: { quietMs: 620, rms: 0.006 } });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "how is it going", silenceMs: 700,
      finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    expect(traces.find(trace => trace.source === "app"))
      .toEqual({ source: "app", event: "resume", data: { quietMs: 620, rms: 0.006 } });
    expect(traces.find(trace => trace.event === "decide")).toMatchObject({ source: "host", data: {
      utteranceId: "u1", text: "how is it going", silenceMs: 700, finalCall: false, turn: "complete",
      action: "reply", say: "It's going well.", ms: expect.any(Number) } });
    expect(traces.find(trace => trace.event === "commit")).toMatchObject({ source: "host", data: {
      utteranceId: "u1", decisionId: "d1", action: "reply" } });
    await vi.waitFor(() => expect(traces.find(trace => trace.event === "speak")).toMatchObject({
      source: "host", data: { chars: expect.any(Number), ms: expect.any(Number) } }));
  });

  it("records a refused decision with its reason", async () => {
    const { host, sessionId, decide, traces } = await fixture(idle);
    decide.mockRejectedValueOnce(Object.assign(new Error("x"), {
      status: 503, detail: { code: "voice_agent_unavailable", message: "timed out" } }));
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "hello", silenceMs: 700, finalCall: true });
    expect(traces.find(trace => trace.event === "decide")).toMatchObject({ data: {
      refused: "voice_agent_unavailable", reason: "timed out", finalCall: true } });
  });

  it("the voice model chosen at start, then changed, rides each decide", async () => {
    const { host, decide } = await fixture(idle, { voiceModel: "gpt-6-luna" });
    const sessionId = (host as unknown as { session: { id: string } }).session.id;
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "hi", silenceMs: 700, finalCall: false });
    expect(decide.mock.calls[0]?.[0]).toMatchObject({ voiceModel: "gpt-6-luna" });
    await host.request({ type: "voiceModel", sessionId, model: null });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "hi", silenceMs: 700, finalCall: false });
    expect(decide.mock.calls[1]?.[0]).not.toHaveProperty("voiceModel");
  });

  it("narration uses the session's voice model", async () => {
    const { hooks, narrate } = await startedTask(undefined, "gpt-6.1-terra");
    hooks.chunk("Done.");
    hooks.finish();
    await vi.waitFor(() => expect(narrate).toHaveBeenCalledWith("fix it", "Done.", "process-1",
      expect.any(AbortSignal), "gpt-6.1-terra"));
  });

  it("start says whether the speech detector is running", async () => {
    expect((await fixture(idle)).started).toMatchObject({ vad: true });
    mocks.vadPath.mockRejectedValueOnce(new Error("missing"));
    expect((await fixture(idle)).started).toMatchObject({ vad: false });
  });

  it("vad returns the detector's speech probabilities for the session's audio", async () => {
    const { host, sessionId } = await fixture(idle);
    expect(await host.request({ type: "vad", sessionId, pcm: new ArrayBuffer(2560) }))
      .toEqual({ probs: [0.91, 0.12] });
    expect(mocks.detect).toHaveBeenCalledWith(expect.any(ArrayBuffer), expect.any(AbortSignal));
  });

  it("without a verified VAD model the session still starts and vad answers null", async () => {
    mocks.vadPath.mockRejectedValueOnce(new Error("Install the selected voice model first."));
    const { host, sessionId, traces } = await fixture(idle);
    expect(await host.request({ type: "vad", sessionId, pcm: new ArrayBuffer(2560) })).toEqual({ probs: null });
    expect(traces.find(trace => trace.event === "vad")).toMatchObject({ data: { available: false } });
  });

  it("a detector error answers null instead of failing the session", async () => {
    mocks.detect.mockRejectedValueOnce(new Error("behind"));
    const { host, sessionId } = await fixture(idle);
    expect(await host.request({ type: "vad", sessionId, pcm: new ArrayBuffer(2560) })).toEqual({ probs: null });
  });

  it("commit reply speaks say once through speakable", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, decide, commit, sendIdle } = await fixture(idle);
    decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "reply",
      say: "Use `is_memory_enabled`.", request: "", turnId: null });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "which flag", silenceMs: 700, finalCall: false });
    expect(await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" })).toEqual({ action: "reply" });
    await flush();
    expect(commit).toHaveBeenCalledExactlyOnceWith("d1", "process-1", expect.any(AbortSignal));
    expect(mocks.speak).toHaveBeenCalledExactlyOnceWith("Use is memory enabled.", expect.any(Function), expect.any(AbortSignal));
    expect(sendIdle).not.toHaveBeenCalled();
    await expect(host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" })).rejects.toThrow("no longer open");
  });

  it("commit start_task sends the exact words with voiceRequest", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, decide, commit, sendIdle } = await fixture(idle);
    decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "start_task", say: "On it.",
      request: "Add a README", turnId: null });
    commit.mockResolvedValueOnce({ action: "start_task", message: "add a, um, readme", voiceRequest: "Add a README" });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "add a, um, readme", silenceMs: 700, finalCall: false });
    expect(await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" })).toEqual({ action: "start_task" });
    expect(sendIdle).toHaveBeenCalledExactlyOnceWith("add a, um, readme", "Add a README", expect.any(Object));
    await flush();
    expect(mocks.speak).toHaveBeenCalledWith("On it.", expect.any(Function), expect.any(AbortSignal));
  });

  it("commit start_task maps 409 turn_active to a refusal and keeps the utterance open", async () => {
    const { host, sessionId, decide, commit, sendIdle } = await fixture(idle);
    decide.mockResolvedValue({ decisionId: "d1", turn: "complete", action: "start_task", say: "On it.",
      request: "Add a README", turnId: null });
    commit.mockRejectedValueOnce(refusal(409, "turn_active"));
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "add a readme", silenceMs: 700, finalCall: false });
    expect(await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" })).toEqual({ refused: "turn_active" });
    expect(sendIdle).not.toHaveBeenCalled();
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "add a readme", silenceMs: 8000, finalCall: true });
    expect(decide).toHaveBeenCalledTimes(2);
  });

  it("commit steer publishes the receipt for the decided turn and speaks the acknowledgement", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, decide, commit, events } = await fixture(active("turn-a"));
    decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "steer", say: "Got it.",
      request: "Use SQLite", turnId: "turn-a" });
    const receipt = { message_id: "d1", turn_id: "turn-a", kind: "steer", text: "Queued.", status: "incorporated" } as const;
    commit.mockResolvedValueOnce({ action: "steer", receipt });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "use sqlite", silenceMs: 700, finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    await flush();
    // The panel attaches receipts to the spoken utterance, not to the decision.
    expect(events).toContainEqual({ type: "receipt", sessionId, receipt: { ...receipt, message_id: "u1" } });
    expect(mocks.speak).toHaveBeenCalledExactlyOnceWith("Got it.", expect.any(Function), expect.any(AbortSignal));
  });

  it("announces the text of everything it speaks, so the app can recognise its echo", async () => {
    const { hooks, events } = await startedTask();
    hooks.chunk("Done. The tests pass.");
    hooks.finish();
    await vi.waitFor(() => expect(events).toContainEqual(expect.objectContaining({
      type: "speaking", utteranceId: "u1", text: "Done. The tests pass." })));
  });

  it("a queued voice correction reports its later status on the spoken utterance", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, decide, commit, events, thread } = await fixture(active("turn-a"));
    decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "steer", say: "Got it.",
      request: "Use SQLite", turnId: "turn-a" });
    const queued = { message_id: "d1", turn_id: "turn-a", kind: "steer", text: "Queued.", status: "queued" } as const;
    commit.mockResolvedValueOnce({ action: "steer", receipt: queued });
    thread.receipt = async () => ({ ...queued, status: "expired", text: "That correction expired." });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "use sqlite", silenceMs: 700, finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    await vi.waitFor(() => expect(events).toContainEqual({ type: "receipt", sessionId,
      receipt: { ...queued, status: "expired", text: "That correction expired.", message_id: "u1" } }), { timeout: 3_000 });
  });

  async function startedTask(narrate?: (heard: string) => Promise<string>, voiceModel?: string) {
    mocks.speak.mockResolvedValue(undefined);
    const harness = await fixture(idle, voiceModel ? { voiceModel } : {});
    if (narrate) harness.narrate.mockImplementation(heard => narrate(heard));
    harness.decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "start_task", say: "On it.",
      request: "Fix it", turnId: null });
    harness.commit.mockResolvedValueOnce({ action: "start_task", message: "fix it", voiceRequest: "Fix it" });
    await harness.host.request({ type: "snapshot", sessionId: harness.sessionId, utteranceId: "u1" });
    await harness.host.request({ type: "decide", sessionId: harness.sessionId, utteranceId: "u1", text: "fix it",
      silenceMs: 700, finalCall: false });
    await harness.host.request({ type: "commit", sessionId: harness.sessionId, utteranceId: "u1", decisionId: "d1" });
    const hooks = harness.sendIdle.mock.calls[0]?.[2];
    if (!hooks) throw new Error("Expected the task to be sent");
    await flush();
    mocks.speak.mockClear();
    return { ...harness, hooks };
  }

  it("idle answer chunks are shown, not spoken, and the narration is spoken at finish", async () => {
    const { hooks, events, narrate } = await startedTask();
    hooks.chunk("## Fixed\n- Edited `host.ts`.\n");
    hooks.chunk("- Tests pass.");
    await flush();
    expect(mocks.speak).not.toHaveBeenCalled();
    expect(events.filter(event => event.type === "reply").at(-1)).toMatchObject({ text: "## Fixed\n- Edited `host.ts`.\n- Tests pass." });
    hooks.finish();
    await vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledOnce());
    expect(narrate).toHaveBeenCalledExactlyOnceWith("fix it", "## Fixed\n- Edited `host.ts`.\n- Tests pass.",
      "process-1", expect.any(AbortSignal), undefined);
    expect(mocks.speak).toHaveBeenCalledWith("Done. The tests pass.", expect.any(Function), expect.any(AbortSignal));
  });

  it("narrate failure speaks the first two sentences and the on-screen note", async () => {
    const { hooks } = await startedTask(async () => { throw new Error("down"); });
    hooks.chunk("Fixed the timer. Edited `host.ts`. Tests pass. More detail.");
    hooks.finish();
    await vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledOnce());
    expect(mocks.speak).toHaveBeenCalledWith("Fixed the timer. Edited host. The rest is on screen.",
      expect.any(Function), expect.any(AbortSignal));
  });

  it("a status reply while the task runs neither drops its answer nor cancels its narration", async () => {
    const { hooks, host, sessionId, events } = await startedTask();
    await host.request({ type: "snapshot", sessionId, utteranceId: "u2" });
    await host.request({ type: "decide", sessionId, utteranceId: "u2", text: "any update?", silenceMs: 700,
      finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u2", decisionId: "d1" });
    await vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledWith("It's going well.", expect.any(Function),
      expect.any(AbortSignal)));
    await host.request({ type: "interrupt", sessionId }); // the user stops that status reply
    hooks.chunk("Done. The tests pass.");
    hooks.finish();
    await vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledWith("Done. The tests pass.", expect.any(Function),
      expect.any(AbortSignal)));
    expect(events.filter(event => event.type === "reply" && event.utteranceId === "u1").at(-1))
      .toMatchObject({ text: "Done. The tests pass.", final: true });
    expect(events).toContainEqual(expect.objectContaining({ type: "narrating", utteranceId: "u1" }));
  });

  it("a new utterance cancels in-flight narration", async () => {
    let release: (value: string) => void = () => {};
    const { hooks, host, sessionId } = await startedTask(() => new Promise<string>(resolve => { release = resolve; }));
    hooks.chunk("Done.");
    hooks.finish();
    await flush();
    await host.request({ type: "interrupt", sessionId });
    release("Done. All good.");
    await flush();
    expect(mocks.speak).not.toHaveBeenCalled();
  });
});

describe("announcements (god mode plan 6)", () => {
  const announced = (events: Record<string, unknown>[]) => events.filter(event => String(event.utteranceId ?? "").startsWith("announce-"));

  it("announce speaks as its own reply", async () => {
    mocks.speak.mockImplementation(async (_text, audio) => { audio(new ArrayBuffer(4), 24000); });
    const { host, events } = await fixture(idle);
    expect(host.replying()).toBe(false);
    expect(host.announce('crucible finished "Hero scene rewrite".')).toBe(true);
    await vi.waitFor(() => expect(announced(events).some(event => event.type === "audio")).toBe(true));
    const mine = announced(events);
    expect(mine.map(event => event.type)).toEqual(["narrating", "reply", "speaking", "audio"]);
    expect(new Set(mine.map(event => event.utteranceId)).size).toBe(1);
    expect(mine[1]).toMatchObject({ text: 'crucible finished "Hero scene rewrite".', final: true });
    expect(mocks.speak).toHaveBeenCalledWith('crucible finished "Hero scene rewrite".', expect.any(Function), expect.any(AbortSignal));
  });

  it("announce waits for a reply in progress", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, decide, commit, events } = await fixture(idle);
    decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "start_task", say: "On it.", request: "Fix it", turnId: null });
    commit.mockResolvedValueOnce({ action: "start_task", message: "fix it", voiceRequest: "Fix it" });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "fix it", silenceMs: 700, finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    await flush();
    expect(host.replying()).toBe(true);
    expect(host.announce("crucible finished.")).toBe(false);
    expect(announced(events)).toEqual([]);
  });

  it("a new utterance cancels an announcement", async () => {
    const signals: AbortSignal[] = [];
    mocks.speak.mockImplementation((_text, _audio, signal) => {
      signals.push(signal);
      return new Promise<void>(resolve => signal.addEventListener("abort", () => resolve(), { once: true }));
    });
    const { host, sessionId, events } = await fixture(idle);
    expect(host.announce("crucible finished.")).toBe(true);
    await vi.waitFor(() => expect(signals).toHaveLength(1));
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "what was that", silenceMs: 700, finalCall: false });
    await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    expect(signals[0]!.aborted).toBe(true);
    expect(announced(events).filter(event => event.type === "audio")).toEqual([]);
  });

  it("a typed request's answer is in progress until it is narrated, so no announcement cuts it off", async () => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, sendIdle } = await fixture(idle);
    await host.request({ type: "snapshot", sessionId, utteranceId: "t1" });
    await host.request({ type: "submit", sessionId, utteranceId: "t1", text: "what's running?", intent: "auto" });
    const hooks = sendIdle.mock.calls[0]?.[2];
    expect(hooks).toBeDefined();
    expect(host.replying()).toBe(true);
    expect(host.announce("crucible finished.")).toBe(false);
    hooks!.chunk("Nothing is running.");
    hooks!.finish();
    await vi.waitFor(() => expect(host.replying()).toBe(false));
  });

  it.each(["spoken", "typed"])("a %s request answered with nothing says no more, and the screen task's result is still said", async how => {
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId, sendIdle, decide, commit, narrate, events } = await fixture(idle);
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    if (how === "spoken") {
      decide.mockResolvedValueOnce({ decisionId: "d1", turn: "complete", action: "start_task", say: "On it.", request: "Open Slack", turnId: null });
      commit.mockResolvedValueOnce({ action: "start_task", message: "open Slack", voiceRequest: "Open Slack" });
      await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "open Slack", silenceMs: 700, finalCall: false });
      await host.request({ type: "commit", sessionId, utteranceId: "u1", decisionId: "d1" });
    } else await host.request({ type: "submit", sessionId, utteranceId: "u1", text: "open Slack", intent: "auto" });
    await flush();
    expect(host.replying()).toBe(true);
    sendIdle.mock.calls[0]![2].finish();
    await vi.waitFor(() => expect(host.replying()).toBe(false));
    expect(narrate).not.toHaveBeenCalled();
    expect(mocks.speak.mock.calls.map(([text]) => text)).toEqual(how === "spoken" ? ["On it."] : []);
    expect(host.announce("Slack is open.")).toBe(true);
    await vi.waitFor(() => expect(announced(events).some(event => event.type === "speaking")).toBe(true));
  });

  it("a text-only session shows the announcement and speaks nothing", async () => {
    const { host, events } = await fixture(idle, { tts: "none" });
    expect(host.announce("crucible finished.")).toBe(true);
    await flush();
    expect(announced(events).map(event => event.type)).toEqual(["narrating", "reply"]);
    expect(mocks.speak).not.toHaveBeenCalled();
  });

  it("with no session there is nothing to say it with", async () => {
    const path = await helpers(["crucible-whisper"]);
    const host = statusHost(path, "darwin", "arm64");
    expect(host.announce("crucible finished.")).toBe(false);
    expect(host.replying()).toBe(false);
  });
});

describe("answering god mode's approval card by voice", () => {
  /** What the backend's model makes of these words when they were said to a card. */
  const MEANS: Record<string, VoiceMeaning | null> = { "Send it.": "approve", "Don't send it.": "reject", "Hm.": "unsure",
    "Stop.": "stop", "but say 3:15": "change", "make it friendlier": "change", "Mumble.": null };
  /** The open card, as ScreenControl reports it. `says`: what it wants said about an answer. */
  function openCard() {
    const state: { id: string | null; since: number; isBeingChanged: boolean; says: string } =
      { id: "card-1", since: Date.now() - 5_000, isBeingChanged: false, says: "" };
    const calls: string[] = [];
    const card = {
      shown: vi.fn(() => state.id && !state.isBeingChanged ? { id: state.id, since: state.since } : null),
      open: vi.fn(() => state.id ? { id: state.id, isBeingChanged: state.isBeingChanged } : null),
      hear: vi.fn((id: string, _meaning: CardMeaning, _words: string) => { calls.push(`hear ${id}`); return state.says; }),
      speechBegan: vi.fn(() => { calls.push("speechBegan"); }),
      listeningStarted: vi.fn(() => { calls.push("listeningStarted"); }),
      listeningEnded: vi.fn(() => { calls.push("listeningEnded"); }),
    };
    return { state, calls, card };
  }

  async function listening(card: VoiceCard | undefined, tts: "system" | "none" = "none") {
    mocks.speak.mockResolvedValue(undefined);
    const base = await fixture(idle, { card: () => card, tts });
    const { host, sessionId } = base;
    let utterances = 0, decisions = 0;
    base.decide.mockImplementation(async ({ utterance, cardId }) => {
      const meaning = MEANS[utterance] === undefined ? "other" : MEANS[utterance];
      const isAnswer = !!cardId && meaning !== "other";
      return { decisionId: `d${++decisions}`, turn: "complete", action: "reply", request: "", turnId: null,
        say: !isAnswer ? "It's going well." : meaning === "change" ? "I'll change it." : "", ...(cardId ? { meaning } : {}) };
    });
    const begin = async () => {
      const utteranceId = `u${++utterances}`;
      return { utteranceId, answer: await host.request({ type: "snapshot", sessionId, utteranceId }) };
    };
    const decide = (utteranceId: string, text: string) => host.request({ type: "decide", sessionId, utteranceId, text,
      silenceMs: 560, finalCall: false }) as Promise<{ decisionId: string; action: string; say: string }>;
    const commit = (utteranceId: string, decisionId: string) =>
      host.request({ type: "commit", sessionId, utteranceId, decisionId });
    const say = async (text: string) => {
      const { utteranceId } = await begin();
      const decision = await decide(utteranceId, text);
      await commit(utteranceId, decision.decisionId);
      return decision;
    };
    return { ...base, begin, say, decideWords: decide, commitWords: commit,
      said: () => base.events.filter(event => event.type === "reply").map(event => event.text) };
  }

  /** A real ScreenControl with a card that has been on the screen for five seconds. */
  async function realCard() {
    const view: CardView = { id: "card-1", kind: "send", title: "Send this message?", approve: "Send", reject: "Don't send",
      app: "Slack", facts: [["Window", "Dana"]], content: ["See you at three"], rect: { x: 10, y: 20, width: 80, height: 24 }, note: "", needs_click: false };
    const countdowns: Array<Countdown | null> = [], posted: string[] = [], hints: boolean[] = [], state = { isOffline: false }, presence = new UserPresence();
    let since = Date.now() - 5_000;
    const control: ScreenControl = new ScreenControl({
      post: async path => {
        posted.push(path);
        if (state.isOffline) throw new Error("offline");
        return { status: 200, body: {} };
      },
      helper: () => ({ running: true, request: async (type: string) => ({ type, ok: true }) }) as never,
      surface: { status: () => {}, cardShownSince: () => since,
        card: (_view, countdown, isVoice) => {
          countdowns.push(countdown); hints.push(isVoice);
          if (posted.length) since = Date.now(); // it went with the answer, so it can only come back
        } },
      log: () => {}, ...presence.ports(), approvals: () => presence.ports().approvals() === "away" ? "click" : "voice", isHoldToTalk: () => false });
    await control.handle("screen.drive", { state: "on" });
    await control.handle("screen.card", { card: view });
    return { control, countdowns, posted, state, hints, presence };
  }

  it("an approval is carried out at the commit, here and not at the backend", async () => {
    const { card, calls } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin();
    const decision = await voice.decideWords(utteranceId, "Send it.");
    expect(decision).toMatchObject({ turn: "complete", action: "reply", say: "", request: "" });
    expect(voice.decide.mock.lastCall![0]).toMatchObject({ utterance: "Send it.", cardId: "card-1" });
    expect(card.hear).not.toHaveBeenCalled(); // deciding changes nothing: they may go on speaking
    expect(await voice.commitWords(utteranceId, decision.decisionId)).toEqual({ action: "reply" });
    expect(calls).toEqual(["speechBegan", "hear card-1"]);
    expect(card.hear).toHaveBeenCalledExactlyOnceWith("card-1", "approve", "Send it.");
    expect([voice.commit.mock.calls, voice.said()]).toEqual([[], []]);
    await expect(voice.commitWords(utteranceId, decision.decisionId)).rejects.toThrow("no longer open");
    expect(card.hear).toHaveBeenCalledOnce();
  });

  it.each(["Don't send it.", "Hm.", "Stop.", "Mumble."])("%s is carried out here too, and what the card wants said is said", async words => {
    const { state, card } = openCard(), voice = await listening(card); state.says = "Should I?";
    await voice.say(words);
    expect(card.hear).toHaveBeenCalledExactlyOnceWith("card-1", MEANS[words], words);
    expect(voice.commit).not.toHaveBeenCalled();
    expect(voice.said()).toEqual(["Should I?"]);
  });

  it("a backend that says nothing of a meaning, or none that can be reached, counts as not understood", async () => {
    const { card } = openCard(), voice = await listening(card);
    voice.decide.mockResolvedValueOnce({ decisionId: "d0", turn: "complete", action: "start_task", say: "On it.", request: "Send it", turnId: null });
    await voice.say("Send it.");
    for (const error of [new Error("offline"), Object.assign(new Error("no"), { status: 503 })]) {
      voice.decide.mockRejectedValueOnce(error);
      await voice.say("Send it.");
    }
    expect(card.hear.mock.calls).toEqual(Array(3).fill(["card-1", null, "Send it."]));
    expect([voice.commit.mock.calls, voice.sendIdle.mock.calls]).toEqual([[], []]);
  });

  it("an answer that isn't finished is listened to", async () => {
    const { card } = openCard(), voice = await listening(card), { utteranceId } = await voice.begin();
    voice.decide.mockResolvedValueOnce({ decisionId: "d0", turn: "cut_off", action: "listen", say: "", request: "", turnId: null, meaning: "unsure" });
    expect(await voice.decideWords(utteranceId, "Yes and")).toMatchObject({ turn: "cut_off", action: "listen" });
    expect(card.hear).not.toHaveBeenCalled();
  });

  it("words that are no answer go on as any others", async () => {
    const { card } = openCard(), voice = await listening(card);
    await voice.say("open Slack");
    expect(voice.commit).toHaveBeenCalledOnce();
    expect(card.hear).not.toHaveBeenCalled();
    expect(voice.said()).toEqual(["It's going well."]);
  });

  it("nothing said to a card reaches the diagnostics", async () => {
    const { card } = openCard(), voice = await listening(card);
    for (const words of ["Send it.", "Mumble.", "but say 3:15", "open Slack"]) await voice.say(words);
    expect(voice.traces.length).toBeGreaterThan(4);
    expect(JSON.stringify(voice.traces)).not.toMatch(/send it|mumble|3:15|slack|going well/i);
  });

  it("what the backend says at the commit is what is said", async () => {
    const { card } = openCard(), voice = await listening(card);
    voice.commit.mockResolvedValueOnce({ action: "reply", say: "That card has closed." });
    await voice.say("but say 3:15");
    expect(voice.said()).toEqual(["That card has closed."]);
  });

  describe("words begun before the card could be answered", () => {
    /** It is on the screen for a moment, or came while they spoke. */
    const early = async (when: "just shown" | "while they spoke") => {
      const base = openCard(), voice = await listening(base.card);
      if (when === "just shown") base.state.since = Date.now() - 300; else base.state.id = null;
      const { utteranceId } = await voice.begin();
      base.state.id = "card-1";
      return { ...base, voice, say: async (words: string) => {
        const { decisionId } = await voice.decideWords(utteranceId, words); await voice.commitWords(utteranceId, decisionId);
      }, utteranceId };
    };
    const WHEN = ["just shown", "while they spoke"] as const;

    it.each(WHEN)("%s: a yes or a no is only asked about, and a stop counts", async when => {
      for (const [words, meaning] of [["Send it.", "too_early"], ["Don't send it.", "too_early"], ["Hm.", "unsure"], ["Mumble.", null], ["Stop.", "stop"]] as const) {
        const h = await early(when); h.state.says = "Should I?"; await h.say(words);
        expect(h.voice.decide.mock.lastCall![0].cardId).toBe("card-1");
        expect(h.card.hear).toHaveBeenCalledExactlyOnceWith("card-1", meaning, words);
        expect([h.voice.commit.mock.calls, h.voice.said()]).toEqual([[], ["Should I?"]]);
        expect(JSON.stringify(h.voice.traces)).not.toContain(words); await h.voice.host.end();
      }
    });

    it("nothing of them reaches the diagnostics, though the card isn't painted yet", async () => {
      const h = await early("while they spoke"); h.card.shown.mockReturnValue(null); await h.say("open Slack");
      expect(h.voice.traces.length).toBeGreaterThan(1); expect(JSON.stringify(h.voice.traces)).not.toMatch(/slack|going well/i);
    });

    it.each(WHEN)("%s: another request, or a change, is decided as if there were no card", async when => {
      const other = await early(when); await other.say("open Slack");
      expect(other.voice.decide).toHaveBeenCalledOnce(); expect(other.voice.commit).toHaveBeenCalledOnce(); await other.voice.host.end();
      const change = await early(when); await change.say("make it friendlier");
      expect(change.voice.decide.mock.calls.map(([request]) => request.cardId)).toEqual(["card-1", undefined]);
      expect(change.voice.commit).toHaveBeenCalledExactlyOnceWith("d2", "process-1", expect.any(AbortSignal));
      for (const h of [other, change]) expect([h.card.hear.mock.calls, h.voice.said()]).toEqual([[], ["It's going well."]]);
    });

    it("a card that closed or was replaced by then is not asked about", async () => {
      for (const next of ["card-2", null]) {
        const h = await early("just shown"), { decisionId } = await h.voice.decideWords(h.utteranceId, "Send it.");
        h.state.id = next; await h.voice.commitWords(h.utteranceId, decisionId);
        expect([h.card.hear.mock.calls, h.voice.said()]).toEqual([[], ["That card has closed."]]); await h.voice.host.end();
      }
    });
  });

  describe("a yes when Crucible had asked something else", () => {
    const real = async (tts: "system" | "none" = "none") => {
      const h = await realCard(), voice = await listening(voiceCardFor("godMode", h.control), tts); h.control.listeningStarted();
      return { ...h, voice, counted: () => h.countdowns.some(countdown => countdown !== null) };
    };
    const ASK = "Should I do what the card says?";

    it.each([
      ["reply", "Should I ask Atlas to fix the tests?"], ["reply", "¿Se lo pido a Atlas？"], ["reply", "هل أطلب ذلك؟"], ["reply", "Shall I? 🙂"],
      ["reply", "He said “shall I?”"], ["clarify", "Tell me which repo you mean."],
      ["reply", "Should I ask Atlas to fix the tests? Two of them fail."], ["reply", "要我修好吗？有两个失败了。"], ["reply", "Να τα φτιάξω; Δύο απέτυχαν."],
    ] as const)("a %s: %s", async (action, say) => {
      const h = await real();
      h.voice.decide.mockResolvedValueOnce({ decisionId: "q", turn: "complete", action, say, request: "", turnId: null, meaning: "other" });
      h.voice.commit.mockResolvedValueOnce({ action }); await h.voice.say("What about the tests?");
      await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK);
      await h.voice.say("Send it."); expect(h.countdowns.at(-1)).toMatchObject({ left: 3 }); h.control.end();
    });

    it("a semicolon asks nothing", async () => {
      const h = await real(); h.voice.host.announce("Two tests fail; the rest pass.");
      await h.voice.say("Send it."); expect(h.counted()).toBe(true); h.control.end();
    });

    it("news of another chat doesn't answer it", async () => {
      const h = await real(); h.voice.host.announce("Should I ask Atlas to fix the tests?"); h.voice.host.announce('In Beacon, "Docs" finished.');
      await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
    });

    it("an answer to the card that was understood does", async () => {
      for (const [words, meaning] of [["Don't send it.", "reject"], ["Stop.", "stop"], ["make it friendlier", "change"]] as const) {
        const { card } = openCard(), voice = await listening(card); voice.host.announce("Should I fix the tests?");
        await voice.say(words); await voice.say("Send it.");
        expect(card.hear.mock.calls.map(call => call[1])).toEqual([meaning, "approve"]); await voice.host.end();
      }
    });

    it("so does one in an answer that is on the screen, whatever is then said of it", async () => {
      for (const isSummedUp of [false, true]) {
        const h = await real(); if (!isSummedUp) h.voice.narrate.mockReturnValueOnce(new Promise(() => {}));
        else h.voice.narrate.mockResolvedValueOnce("Two tests fail.");
        const { utteranceId } = await h.voice.begin(); await h.voice.host.request({ type: "submit", sessionId: h.voice.sessionId, utteranceId, text: "go", intent: "auto" });
        const hooks = h.voice.sendIdle.mock.calls[0]![2]; hooks.chunk("Two tests fail in Atlas. Should I fix them?"); hooks.finish();
        if (isSummedUp) await vi.waitFor(() => expect(h.voice.host.replying()).toBe(false));
        await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end(); await h.voice.host.end();
      }
    });

    describe("while the card's own sentence is spoken", () => {
      const CARD = "I need your approval. Send this message? It's on the card.";
      type Voice = "silent" | "fails" | { seconds: number; isMadeToTheEnd: boolean };
      /** How the voice says each sentence, in order; the rest it says at once. */
      const speaks = (...voices: Voice[]) => {
        for (const voice of voices) mocks.speak.mockImplementationOnce(async (_text, audio, signal) => {
          if (voice === "fails") throw new Error("no voice");
          if (voice !== "silent") audio(new ArrayBuffer(Math.round(voice.seconds * 8_000) * 2), 8_000);
          if (voice === "silent" || !voice.isMadeToTheEnd) await new Promise((_done, failed) => { signal.addEventListener("abort", () => { failed(new Error("stopped")); }); });
        });
      };
      const spoken = (count: number) => vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledTimes(count));
      const announced = async (voice: Voice) => {
        const h = await real("system"); h.voice.host.announce("Should I fix the tests?");
        await vi.waitFor(() => expect(h.voice.host.replying()).toBe(false));
        speaks(voice); h.voice.host.announce(CARD, true); await spoken(2);
        return h;
      };

      it.each([
        ["not begun", "silent"], ["still being made", { seconds: 0.01, isMadeToTheEnd: false }], ["made, and still playing", { seconds: 60, isMadeToTheEnd: true }],
      ] as const)("%s: a yes is only asked about", async (_when, voice) => {
        const h = await announced(voice); await new Promise(done => setTimeout(done, 40));
        await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
      });

      it("interrupted: a yes is still only asked about later", async () => {
        const h = await announced({ seconds: 0.4, isMadeToTheEnd: true });
        await h.voice.host.request({ type: "interrupt", sessionId: h.voice.sessionId }); await new Promise(done => setTimeout(done, 500));
        await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
      });

      it("paused by a noise, which its clock doesn't see: a yes after its end is only asked about, and the next one counts", async () => {
        const h = await announced({ seconds: 0.1, isMadeToTheEnd: true });
        await h.voice.begin(); await new Promise(done => setTimeout(done, 200)); // a cough: no words follow
        await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); await spoken(3);
        await h.voice.say("Send it."); expect(h.counted()).toBe(true); h.control.end();
      });

      it.each([["played to its end", { seconds: 0.02, isMadeToTheEnd: true }], ["shown only, as the voice failed", "fails"]] as const)("%s: a yes counts", async (_when, voice) => {
        const h = await announced(voice); await new Promise(done => setTimeout(done, 80));
        await h.voice.say("Send it."); expect(h.counted()).toBe(true); h.control.end();
      });

      it.each([
        ["heard to its end", { seconds: 0.01, isMadeToTheEnd: true }], ["interrupted by that yes", { seconds: 60, isMadeToTheEnd: false }], ["shown only, as the voice failed", "fails"],
      ] as const)("the question about the card, %s: the next yes counts", async (_when, voice) => {
        const h = await real("system"); h.voice.host.announce("Should I fix the tests?"); await spoken(1);
        speaks(voice); await h.voice.say("Send it."); expect(h.voice.said().at(-1)).toBe(ASK); await spoken(2); await new Promise(done => setTimeout(done, 40));
        expect(h.counted()).toBe(false); await h.voice.say("Send it."); expect(h.counted()).toBe(true); h.control.end();
      });

      it("a second yes before a word of that question was heard is asked about again, and the one after it counts", async () => {
        const h = await real("system"); h.voice.host.announce("Should I fix the tests?"); await spoken(1);
        speaks("silent", { seconds: 60, isMadeToTheEnd: false }); await h.voice.say("Send it."); await spoken(2);
        await h.voice.say("Send it."); expect(h.counted()).toBe(false); await spoken(3);
        await h.voice.say("Send it."); expect(h.counted()).toBe(true); h.control.end();
      });
    });

    it("a sentence that asks nothing leaves a yes for the card", async () => {
      const h = await real(); await h.voice.say("open Slack"); expect(h.voice.said()).toEqual(["It's going well."]);
      await h.voice.say("Send it."); expect(h.countdowns.at(-1)).toMatchObject({ left: 3 }); h.control.end();
    });

    it("a question said before the card came counts too, and the card's own announcement ends it", async () => {
      for (const isAnnounced of [false, true]) {
        const h = await real(); h.voice.host.announce("The tests fail. Should I fix them?");
        if (isAnnounced) h.voice.host.announce("I need your approval. Send this message? It's on the card.", true);
        await h.voice.say("Send it."); expect(h.counted()).toBe(isAnnounced); h.control.end(); await h.voice.host.end();
      }
    });

    it("so does one asked while they were speaking, or after they were understood", async () => {
      for (const isDecidedFirst of [true, false]) {
        const h = await real(), { utteranceId } = await h.voice.begin();
        const early = isDecidedFirst ? await h.voice.decideWords(utteranceId, "Send it.") : undefined;
        h.voice.host.announce("Should I fix the tests?");
        const { decisionId } = early ?? await h.voice.decideWords(utteranceId, "Send it."); await h.voice.commitWords(utteranceId, decisionId);
        expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end(); await h.voice.host.end();
      }
    });

    it("so does a yes begun before the card was announced", async () => {
      const h = await real(); h.voice.host.announce("Should I fix the tests?"); const { utteranceId } = await h.voice.begin();
      h.voice.host.announce("I need your approval. Send this message? It's on the card.", true);
      const { decisionId } = await h.voice.decideWords(utteranceId, "Send it."); await h.voice.commitWords(utteranceId, decisionId);
      expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
    });

    it("so does the question in a written answer that is read out because nobody could sum it up", async () => {
      const h = await real(); h.voice.narrate.mockRejectedValueOnce(new Error("down"));
      const { utteranceId } = await h.voice.begin(); await h.voice.host.request({ type: "submit", sessionId: h.voice.sessionId, utteranceId, text: "go", intent: "auto" });
      const hooks = h.voice.sendIdle.mock.calls[0]![2]; hooks.chunk("The tests fail. Should I fix them? Here is more."); hooks.finish();
      await vi.waitFor(() => expect(h.voice.host.replying()).toBe(false));
      await h.voice.say("Send it."); expect(h.counted()).toBe(false); h.control.end();
    });

    describe("the user's next words start a task: they answered it", () => {
      const start = async (h: Awaited<ReturnType<typeof real>>, how: "spoken" | "typed", say = "On it.") => {
        if (how === "typed") {
          const { utteranceId } = await h.voice.begin();
          return h.voice.host.request({ type: "submit", sessionId: h.voice.sessionId, utteranceId, text: "hello", intent: "auto" });
        }
        h.voice.decide.mockResolvedValueOnce({ decisionId: "s", turn: "complete", action: "start_task", say, request: "Send hello", turnId: null, meaning: "other" });
        h.voice.commit.mockResolvedValueOnce({ action: "start_task", message: "hello", voiceRequest: "Send hello" });
        return h.voice.say("hello");
      };

      it.each(["spoken", "typed"] as const)("%s: the next yes is for the card", async how => {
        const h = await real(); h.voice.host.announce("Which message should I send again?");
        await start(h, how);
        await h.voice.say("Send it."); expect(h.counted()).toBe(true); h.control.end();
      });

      it("but not a question asked after they began, nor one in what is said to them", async () => {
        const late = await real(), { utteranceId } = await late.voice.begin(); late.voice.host.announce("Should I fix the tests?");
        await late.voice.host.request({ type: "submit", sessionId: late.voice.sessionId, utteranceId, text: "open Slack", intent: "auto" });
        await late.voice.say("Send it."); expect(late.counted()).toBe(false); expect(late.voice.said().at(-1)).toBe(ASK); late.control.end();
        const h = await real(); h.voice.host.announce("Which message?"); await start(h, "spoken", "Shall I tell Atlas too?");
        await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
      });
    });

    it("so does a question of the driver's, said as it was asked while a card is open", async () => {
      const asked = "Should I send hello again: in Slack or by mail?";
      const h = await real("system"); h.voice.narrate.mockImplementationOnce(async (_heard, answer) => answer);
      const { utteranceId } = await h.voice.begin(); await h.voice.host.request({ type: "submit", sessionId: h.voice.sessionId, utteranceId, text: "again", intent: "auto" });
      const hooks = h.voice.sendIdle.mock.calls[0]![2]; hooks.chunk(asked); hooks.finish();
      await vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledWith(asked, expect.any(Function), expect.any(AbortSignal)));
      await vi.waitFor(() => expect(h.voice.host.replying()).toBe(false));
      await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
    });

    it("it stays so when that yes was not understood the first time", async () => {
      const h = await real(); h.voice.host.announce("Should I fix the tests?");
      await h.voice.say("Mumble."); await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said().at(-1)).toBe(ASK); h.control.end();
    });

    it("a no and a stop count all the same", async () => {
      for (const [words, path] of [["Don't send it.", "decision"], ["Stop.", "stop"]] as const) {
        const h = await real(); h.voice.host.announce("Should I fix the tests?"); await h.voice.say(words);
        expect(h.posted).toEqual([`/v1/driver/screen/${path}`]); await h.voice.host.end();
      }
    });

    it("a narration's question counts, and the renderer is told which sentence is one", async () => {
      const h = await real("system"), speaking = () => h.voice.events.filter(event => event.type === "speaking").map(({ text, isOpenQuestion }) => [text, isOpenQuestion]);
      h.voice.narrate.mockResolvedValueOnce("It's done. Shall I run it?");
      const { utteranceId } = await h.voice.begin(); await h.voice.host.request({ type: "submit", sessionId: h.voice.sessionId, utteranceId, text: "go", intent: "auto" });
      const hooks = h.voice.sendIdle.mock.calls[0]![2]; hooks.chunk("Done."); hooks.finish();
      await vi.waitFor(() => expect(speaking()).toEqual([["It's done. Shall I run it?", true]]));
      await h.voice.say("Send it."); expect(h.counted()).toBe(false);
      await vi.waitFor(() => expect(speaking().at(-1)).toEqual([ASK, false])); h.control.end();
    });
  });

  it("an answer for a card that was replaced or closed meanwhile does nothing", async () => {
    for (const next of ["card-2", null]) {
      const { state, card } = openCard(), voice = await listening(card);
      const { utteranceId } = await voice.begin();
      const decision = await voice.decideWords(utteranceId, "Send it.");
      state.id = next;
      await voice.commitWords(utteranceId, decision.decisionId);
      expect(card.hear).not.toHaveBeenCalled();
      expect(voice.said()).toEqual(["That card has closed."]);
      await voice.host.end();
    }
  });

  it.each(["Send it.", "Don't send it.", "Hm."])("a card that closed while they said %s: it starts nothing else", async words => {
    for (const next of ["card-2", null]) {
      const { state, card } = openCard(), voice = await listening(card);
      const { utteranceId } = await voice.begin();
      state.id = next;
      const decision = await voice.decideWords(utteranceId, words);
      expect(voice.decide.mock.lastCall![0].cardId).toBe("card-1");
      await voice.commitWords(utteranceId, decision.decisionId);
      expect([voice.commit.mock.calls, card.hear.mock.calls]).toEqual([[], []]);
      expect(voice.said()).toEqual(["That card has closed."]);
      await voice.host.end();
    }
  });

  it("a no counts, also when the user speaks on", async () => {
    const { card } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin(), { decisionId } = await voice.decideWords(utteranceId, "Don't send it.");
    await voice.begin(); await voice.commitWords(utteranceId, decisionId);
    expect(card.hear).toHaveBeenCalledExactlyOnceWith("card-1", "reject", "Don't send it.");
  });

  it("what nobody could understand gets no sentence about a card that closed or is being changed", async () => {
    for (const next of [{ id: null }, { id: "card-2" }, { isBeingChanged: true }]) {
      const { state, card } = openCard(), voice = await listening(card);
      const { utteranceId } = await voice.begin(), { decisionId } = await voice.decideWords(utteranceId, "Mumble.");
      Object.assign(state, next); await voice.commitWords(utteranceId, decisionId);
      expect([card.hear.mock.calls, voice.said()]).toEqual([[], []]); await voice.host.end();
    }
  });

  it("a stop counts whatever has become of the card, also when the user speaks on", async () => {
    for (const next of [{ id: null }, { id: "card-2" }, { isBeingChanged: true }, { since: Date.now() }]) {
      const { state, card } = openCard(), voice = await listening(card);
      const { utteranceId } = await voice.begin(), { decisionId } = await voice.decideWords(utteranceId, "Stop.");
      Object.assign(state, next); await voice.begin(); await voice.commitWords(utteranceId, decisionId);
      expect(card.hear).toHaveBeenCalledExactlyOnceWith("card-1", "stop", "Stop."); await voice.host.end();
    }
  });

  it("an approval committed after the user began to speak again starts nothing", async () => {
    const { card } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin();
    const decision = await voice.decideWords(utteranceId, "Send it.");
    await voice.begin();
    await voice.commitWords(utteranceId, decision.decisionId);
    expect(card.hear).not.toHaveBeenCalled();
  });

  it("more words in the same breath replace the answer", async () => {
    const { card } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin();
    const early = await voice.decideWords(utteranceId, "Send it.");
    await voice.decideWords(utteranceId, "Send it. But say 3:15");
    await expect(voice.commitWords(utteranceId, early.decisionId)).rejects.toThrow("no longer open");
    expect(card.hear).not.toHaveBeenCalled();
  });

  it("an earlier answer that arrives after a later one doesn't replace it", async () => {
    const { card } = openCard(), voice = await listening(card), { utteranceId } = await voice.begin();
    let arrive!: () => void;
    voice.decide.mockImplementationOnce(() => new Promise(resolve => { arrive = () => resolve({ decisionId: "early", turn: "complete",
      action: "reply", say: "", request: "", turnId: null, meaning: "approve" }); }));
    const early = voice.decideWords(utteranceId, "Send it."); await flush();
    const late = await voice.decideWords(utteranceId, "Don't send it."); arrive(); await early;
    await expect(voice.commitWords(utteranceId, "early")).rejects.toThrow("no longer open");
    await voice.commitWords(utteranceId, late.decisionId);
    expect(card.hear).toHaveBeenCalledExactlyOnceWith("card-1", "reject", "Don't send it.");
  });

  it("typed text never answers a card", async () => {
    const { card } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin();
    await voice.host.request({ type: "submit", sessionId: voice.sessionId, utteranceId, text: "Send it.", intent: "auto" });
    expect(voice.sendIdle).toHaveBeenCalledOnce();
    expect(card.hear).not.toHaveBeenCalled();
  });

  it("a conversation's own voice session never answers a card", async () => {
    const voice = await listening(undefined);
    expect((await voice.begin()).answer).toEqual({});
    await voice.say("Send it.");
    expect(voice.decide.mock.lastCall![0]).not.toHaveProperty("cardId");
    expect(voice.commit).toHaveBeenCalledOnce();
  });

  it("speech that begins during the countdown ends it before a word is recognised", async () => {
    const { card, calls } = openCard(), voice = await listening(card);
    calls.length = 0;
    // Not awaited: it counts at once, before the backend is asked for anything.
    void voice.begin();
    expect(calls).toEqual(["speechBegan"]);
    await flush();
  });

  it("a hold that begins ends the countdown before anything is said, and send it in it counts anew", async () => {
    const { control, countdowns } = await realCard(), voice = await listening(voiceCardFor("godMode", control)); control.listeningStarted();
    const hold = () => voice.host.request(voiceRequest.parse({ type: "holding", sessionId: voice.sessionId }));
    await voice.say("Send it."); expect(countdowns.at(-1)).toMatchObject({ left: 3 });
    expect(await hold()).toEqual({}); expect(countdowns.at(-1)).toBeNull();
    await voice.say("Send it."); expect(countdowns.at(-1)).toMatchObject({ left: 3 });
    control.end();
  });

  it("a hold that begins after an answer, and before its countdown, ends that answer", async () => {
    const { control, countdowns, posted } = await realCard(), voice = await listening(voiceCardFor("godMode", control)); control.listeningStarted();
    const { utteranceId } = await voice.begin(), decision = await voice.decideWords(utteranceId, "Send it.");
    await voice.host.request(voiceRequest.parse({ type: "holding", sessionId: voice.sessionId }));
    await voice.commitWords(utteranceId, decision.decisionId);
    expect(countdowns.every(countdown => countdown === null)).toBe(true); expect(posted).toEqual([]); expect(voice.said()).toEqual([]);
    await voice.say("Send it."); expect(countdowns.at(-1)).toMatchObject({ left: 3 });
    control.end();
  });

  describe("while the Mac is locked", () => {
    const locked = async () => {
      const real = await realCard(), voice = await listening(voiceCardFor("godMode", real.control)); real.control.listeningStarted();
      return { ...real, voice, counted: () => real.countdowns.some(countdown => countdown !== null),
        lock: () => { real.presence.left("lock-screen"); real.control.userLeft(); },
        unlock: () => { real.presence.back("lock-screen"); real.control.voiceChoicesChanged(); } };
    };
    // As if the unlock was a while ago, so the card has been read again.
    const later = () => { const now = Date.now(); vi.spyOn(Date, "now").mockImplementation(() => now + 700); };
    afterEach(() => { vi.restoreAllMocks(); });

    it("send it starts nothing and the hint offers no voice; after the unlock both work again", async () => {
      const h = await locked(); expect(h.hints.at(-1)).toBe(true); h.lock();
      await h.voice.say("Send it."); expect(h.counted()).toBe(false); expect(h.voice.said()).toEqual(["Please use the buttons on the card."]);
      await h.control.handle("screen.card", { card: { id: "card-1", kind: "send", title: "Send?", approve: "Send", reject: "Don't send", app: "Slack", facts: [], content: [], rect: { x: 1, y: 1, width: 1, height: 1 }, note: "", needs_click: false } });
      expect(h.hints.at(-1)).toBe(false);
      h.unlock(); expect(h.hints.at(-1)).toBe(true); later();
      await h.voice.say("Send it."); expect(h.countdowns.at(-1)).toMatchObject({ left: 3 }); h.control.end();
    });

    it("don't send it still rejects", async () => {
      const h = await locked(); h.lock(); await h.voice.say("Don't send it."); expect(h.posted).toEqual(["/v1/driver/screen/decision"]);
    });

    it.each(["before the lock", "while locked"])("words begun %s and committed after the unlock don't count", async when => {
      const h = await locked(); if (when === "while locked") h.lock();
      const { utteranceId } = await h.voice.begin(); if (when === "before the lock") h.lock();
      h.unlock(); later();
      const decision = await h.voice.decideWords(utteranceId, "Send it."); await h.voice.commitWords(utteranceId, decision.decisionId);
      expect(h.counted()).toBe(false); expect(h.posted).toEqual([]);
    });

    it("words understood before the lock don't count after it either", async () => {
      const h = await locked(), { utteranceId } = await h.voice.begin(), decision = await h.voice.decideWords(utteranceId, "Send it.");
      h.lock(); h.unlock(); later(); await h.voice.commitWords(utteranceId, decision.decisionId);
      expect(h.counted()).toBe(false);
    });
  });

  it("a hold in a conversation's own session is no error and reaches no card", async () => {
    const { control, countdowns } = await realCard(); control.listeningStarted(); control.hear("card-1", "approve", "Send it.");
    const voice = await listening(voiceCardFor("view", control));
    expect(await voice.host.request(voiceRequest.parse({ type: "holding", sessionId: voice.sessionId }))).toEqual({});
    expect(countdowns.at(-1)).toMatchObject({ left: 3 }); control.end();
  });

  it("the snapshot tells the renderer that a card is showing", async () => {
    const { state, card } = openCard(), voice = await listening(card);
    expect((await voice.begin()).answer).toEqual({ cardShown: true });
    state.id = null;
    expect((await voice.begin()).answer).toEqual({});
  });

  it("send it, a pause, then but say 3:15: the countdown ends and the rest becomes a change", async () => {
    const { control, countdowns, posted } = await realCard();
    const voice = await listening(voiceCardFor("godMode", control)); control.listeningStarted();
    await voice.say("Send it.");
    expect(countdowns.at(-1)).toEqual({ left: 3, phrase: "Send it.", doing: "Sending" });
    const { utteranceId } = await voice.begin();
    expect(countdowns.at(-1)).toBeNull();
    voice.commit.mockResolvedValueOnce({ action: "reply", say: "I'll change it." });
    const decision = await voice.decideWords(utteranceId, "but say 3:15");
    await voice.commitWords(utteranceId, decision.decisionId);
    expect(voice.commit).toHaveBeenCalledExactlyOnceWith(decision.decisionId, "process-1", expect.any(AbortSignal));
    expect(voice.said()).toEqual(["I'll change it."]);
    expect(posted).toEqual([]); // nothing was approved
  });

  it("the card is told that a change was understood", async () => {
    const { card } = openCard(), voice = await listening(card);
    await voice.say("Mumble."); await voice.say("make it friendlier");
    expect(card.hear.mock.calls).toEqual([["card-1", null, "Mumble."], ["card-1", "change", "make it friendlier"]]);
    expect(voice.commit).toHaveBeenCalledOnce();
  });

  it("the backend is told which card the words were said to", async () => {
    const { state, card } = openCard(), voice = await listening(card);
    const sent = () => voice.decide.mock.lastCall![0].cardId;
    await voice.say("make it friendlier");
    expect(sent()).toBe("card-1");
    // The card came in the middle of the sentence.
    state.id = null;
    const before = await voice.begin();
    Object.assign(state, { id: "card-2", since: Date.now() - 5_000 });
    await voice.decideWords(before.utteranceId, "and tell Bob it moved to three");
    expect(sent()).toBe("card-2");
    state.id = null;
    await voice.say("open Slack");
    expect(sent()).toBeUndefined();
  });

  it("a change the user began to type comes before one they said, also when they typed first", async () => {
    const { state, card } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin(), { decisionId } = await voice.decideWords(utteranceId, "make it friendlier");
    state.isBeingChanged = true; await voice.commitWords(utteranceId, decisionId);
    const typing = await voice.begin(), said = await voice.decideWords(typing.utteranceId, "make it friendlier");
    state.isBeingChanged = false; await voice.commitWords(typing.utteranceId, said.decisionId); // said while no answer counted
    expect(voice.said()).toEqual(["Finish typing your change first.", "Please use the buttons on the card."]);
    expect([voice.commit.mock.calls, card.hear.mock.calls]).toEqual([[], []]);
  });

  it.each([true, false])("an approval doesn't count for the same card shown again (decided first: %s)", async isDecidedFirst => {
    const { state, card } = openCard(), voice = await listening(card);
    const { utteranceId } = await voice.begin();
    const early = isDecidedFirst ? await voice.decideWords(utteranceId, "Send it.") : undefined;
    state.since = Date.now();
    const { decisionId } = early ?? await voice.decideWords(utteranceId, "Send it.");
    await voice.commitWords(utteranceId, decisionId);
    expect([card.hear.mock.calls, voice.commit.mock.calls]).toEqual([[], []]);
    expect(voice.said()).toEqual(["Please use the buttons on the card."]);
  });

  it("while a change is being typed, words for the card ask to finish it", async () => {
    const { state, card } = openCard(), voice = await listening(card);
    const early = await voice.begin();
    const decision = await voice.decideWords(early.utteranceId, "Send it.");
    state.isBeingChanged = true;
    await voice.commitWords(early.utteranceId, decision.decisionId); // opened after the decision
    const { utteranceId } = await voice.begin(); // and before the words
    await voice.commitWords(utteranceId, (await voice.decideWords(utteranceId, "Don't send it.")).decisionId);
    expect(voice.said()).toEqual(Array(2).fill("Finish typing your change first."));
    expect([card.hear.mock.calls, voice.commit.mock.calls]).toEqual([[], []]);
    await voice.say("open Slack");
    expect(voice.commit).toHaveBeenCalledOnce();
  });

  it.each(["the session ends", "the microphone is muted"])("a countdown ends when %s", async how => {
    const { card, calls } = openCard(), voice = await listening(card);
    await voice.say("Send it.");
    calls.length = 0;
    if (how === "the session ends") await voice.host.end();
    else expect(await voice.host.request(voiceRequest.parse({ type: "muted", sessionId: voice.sessionId }))).toEqual({});
    expect(calls).toEqual(["listeningEnded"]);
  });

  it("muting a session that has already ended is no error", async () => {
    const voice = await listening(undefined); await voice.host.end();
    expect(await voice.host.request(voiceRequest.parse({ type: "muted", sessionId: voice.sessionId }))).toEqual({});
    await expect(voice.host.request(voiceRequest.parse({ type: "listening", sessionId: voice.sessionId }))).rejects.toThrow("This voice session has ended.");
  });

  it("the card hears when the microphone opens, and not before", async () => {
    const { card, calls } = openCard(), voice = await listening(card);
    expect(calls).toEqual([]);
    expect(await voice.host.request(voiceRequest.parse({ type: "listening", sessionId: voice.sessionId }))).toEqual({});
    expect(calls).toEqual(["listeningStarted"]);
  });

  it("send it, and a click on Send that fails: the words said before the warning approve nothing", async () => {
    const { control, countdowns, posted, state } = await realCard();
    const voice = await listening(voiceCardFor("godMode", control));
    const { utteranceId } = await voice.begin();
    const decision = await voice.decideWords(utteranceId, "Send it.");
    state.isOffline = true;
    await control.decide("card-1", "approve");
    await voice.commitWords(utteranceId, decision.decisionId);
    expect(countdowns.filter(countdown => countdown !== null)).toEqual([]);
    expect(posted).toEqual(["/v1/driver/screen/decision"]); // the click's own
    expect(voice.said()).toEqual(["Please use the buttons on the card."]);
  });

  it("the diagnostics keep nothing that was said about a card", async () => {
    const { state, card } = openCard(), voice = await listening(card, "system");
    voice.decide.mockResolvedValue({ decisionId: "d1", turn: "complete", action: "reply", say: "zebra reply",
      request: "zebra request", turnId: null, meaning: "other" });
    const app = (event: string, utteranceId: string, data: Record<string, string>) =>
      voice.host.request({ type: "trace", sessionId: voice.sessionId, event, data: { utteranceId, ...data } });
    const { utteranceId } = await voice.begin();
    await app("transcript", utteranceId, { text: "zebra words" });
    const decision = await voice.decideWords(utteranceId, "zebra words");
    await voice.commitWords(utteranceId, decision.decisionId);
    state.id = null; // the card is gone, and the last lines about it come late
    await app("decision", utteranceId, { say: "zebra reply", reason: "zebra", action: "reply" });
    await app("words_resumed", utteranceId, { before: "zebra", after: "zebra" });
    await vi.waitFor(() => expect(voice.traces.some(trace => trace.event === "speak")).toBe(true));
    expect(JSON.stringify(voice.traces)).not.toContain("zebra");
    expect(voice.traces.find(trace => trace.event === "decision")?.data).toEqual({ utteranceId, action: "reply" });
    // Without a card the log is as it was.
    const next = await voice.begin();
    await app("transcript", next.utteranceId, { text: "zebra words" });
    expect(JSON.stringify(voice.traces)).toContain("zebra words");
  });
});
