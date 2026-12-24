import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScreenControl } from "../src/screen/control.js";
import { voiceRequest } from "../src/voice/protocol.js";
import { VoiceHost, type VoiceScreenTask, type VoiceSnapshot, type VoiceThread } from "../src/voice/host.js";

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
    async decode() { return "hm"; }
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
  screenTask?: VoiceScreenTask;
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
    ...(options.screenTask ? { screenTask: () => options.screenTask } : {}),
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

describe("while a task works in the user's apps", () => {
  const idle: VoiceSnapshot = { active: false, turnId: null, processId: "process-1" };
  function screenTask(isRunning = true) {
    const state = { isRunning }, calls: string[] = [];
    const note = (name: string) => vi.fn(() => { calls.push(name); });
    return { state, calls, task: { isRunning: () => state.isRunning, stop: vi.fn(async () => { calls.push("stop"); state.isRunning = false; }),
      speechBegan: note("began"), speechHeard: note("heard"), listeningStarted: note("on"), listeningEnded: note("off") } };
  }
  async function talking(isRunning = true) {
    mocks.speak.mockResolvedValue(undefined);
    const screen = screenTask(isRunning), base = await fixture(idle, { screenTask: screen.task }), { host, sessionId } = base;
    let count = 0;
    const begin = async () => { const utteranceId = `u${++count}`; return { utteranceId, answer: await host.request({ type: "snapshot", sessionId, utteranceId }) }; };
    const decide = (utteranceId: string, text: string) => host.request({ type: "decide", sessionId, utteranceId, text, silenceMs: 560, finalCall: false }) as Promise<{ decisionId: string }>;
    const commit = (utteranceId: string, decisionId: string) => host.request({ type: "commit", sessionId, utteranceId, decisionId });
    const said = () => base.events.filter(event => event.type === "reply").map(event => event.text);
    return { ...base, ...screen, begin, decide, commit, said };
  }

  it("stop ends it as soon as the words are known, without asking a model", async () => {
    const h = await talking(), { utteranceId } = await h.begin();
    const decision = await h.decide(utteranceId, "No, don't send it!");
    expect(h.task.stop).toHaveBeenCalledOnce(); expect(h.decide).toBeDefined(); expect(h.thread.decide).not.toHaveBeenCalled();
    expect(decision).toMatchObject({ turn: "complete", action: "reply", say: "Stopped.", request: "" });
    expect(await h.commit(utteranceId, decision.decisionId)).toEqual({ action: "reply" });
    expect(h.thread.commit).not.toHaveBeenCalled(); expect(h.said()).toEqual(["Stopped."]);
    await vi.waitFor(() => expect(mocks.speak).toHaveBeenCalledWith("Stopped.", expect.any(Function), expect.any(AbortSignal)));
  });

  it("no, to Dana stops it first, and is a request as well", async () => {
    const h = await talking(), { utteranceId } = await h.begin();
    h.task.stop.mockImplementation(async () => { h.calls.push("stop"); });
    vi.mocked(h.thread.decide).mockImplementation(async () => { h.calls.push("decide"); return { decisionId: "d1", turn: "complete", action: "reply", say: "Okay.", request: "", turnId: null }; });
    expect(await h.decide(utteranceId, "No, to Dana.")).toMatchObject({ decisionId: "d1" });
    expect(h.calls.filter(call => call !== "began")).toEqual(["stop", "decide"]);
    expect(h.thread.decide).toHaveBeenCalledWith(expect.objectContaining({ utterance: "No, to Dana." }), expect.any(AbortSignal));
  });

  it("any other words, and a no when nothing runs, are decided as ever", async () => {
    for (const [isRunning, words] of [[true, "What are you doing?"], [false, "No."]] as const) {
      const h = await talking(isRunning), { utteranceId } = await h.begin(); await h.decide(utteranceId, words);
      expect(h.task.stop).not.toHaveBeenCalled(); expect(h.thread.decide).toHaveBeenCalledOnce();
    }
  });

  it("a typed stop ends it too", async () => {
    const h = await talking(), { utteranceId } = await h.begin();
    await h.host.request({ type: "submit", sessionId: h.sessionId, utteranceId, text: "stop", intent: "auto" });
    expect(h.task.stop).toHaveBeenCalledOnce(); expect(h.sendIdle).not.toHaveBeenCalled(); expect(h.said()).toEqual(["Stopped."]);
  });

  it("hears when somebody speaks, when a hold begins, what is known, and whether the microphone is on", async () => {
    const h = await talking(), of = (type: string) => h.host.request(voiceRequest.parse({ type, sessionId: h.sessionId }));
    expect(await of("listening")).toEqual({}); const { utteranceId } = await h.begin();
    for (const final of [false, true]) await h.host.request({ type: "decode", sessionId: h.sessionId, utteranceId, pcm: new ArrayBuffer(4), final });
    await of("holding"); await of("muted"); await h.host.end();
    expect(h.calls).toEqual(["on", "began", "heard", "began", "off", "off"]);
  });

  it("tells the renderer that one word can be enough, only while it runs", async () => {
    const h = await talking(); expect((await h.begin()).answer).toEqual({ isStoppable: true });
    h.state.isRunning = false; expect((await h.begin()).answer).toEqual({});
  });

  it("a stop begun in the last second still counts: the message isn't sent", async () => {
    const posted: string[] = [];
    const control = new ScreenControl({ post: async path => { posted.push(path); return { status: 200, body: {} }; },
      helper: () => ({ running: true, request: async (type: string) => ({ type, ok: true }) }) as never,
      surface: { status: () => {} }, log: () => {}, isUserThere: () => true });
    await control.handle("screen.drive", { state: "on" }); control.listeningStarted();
    mocks.speak.mockResolvedValue(undefined);
    const { host, sessionId } = await fixture(idle, { screenTask: control });
    await host.request({ type: "snapshot", sessionId, utteranceId: "u1" });
    const answer = control.handle("screen.presence", {}); // the three seconds are over
    await host.request({ type: "decide", sessionId, utteranceId: "u1", text: "Stop!", silenceMs: 560, finalCall: false });
    expect((await answer).ok).toBe(false); expect(posted).toEqual(["/v1/driver/screen/stop"]);
  });

  it("a session of a conversation has none, and one that has ended can be muted without an error", async () => {
    const h = await fixture(idle), of = (type: string) => h.host.request(voiceRequest.parse({ type, sessionId: h.sessionId }));
    expect(await of("holding")).toEqual({}); expect(await h.host.request({ type: "snapshot", sessionId: h.sessionId, utteranceId: "u1" })).toEqual({});
    await h.host.end(); expect(await of("muted")).toEqual({}); await expect(of("listening")).rejects.toThrow("This voice session has ended.");
  });
});
