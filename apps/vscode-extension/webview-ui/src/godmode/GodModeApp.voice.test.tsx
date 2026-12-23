import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GodModeState, ProjectFeed } from "../../../../desktop/src/god-mode-protocol";
import type { VoiceBridge, VoiceCommand, VoiceEvent } from "../desktop/voice/voiceBridge";
import { GodModeApp } from "./GodModeApp";

vi.mock("../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));
const microphone = vi.hoisted(() => ({ open: vi.fn(async () => true), close: vi.fn() }));
vi.mock("../desktop/voice/voiceAudio", () => ({
  VoiceAudio: class {
    playing = false; paused = false;
    play = vi.fn(); stopPlayback = vi.fn(); close = vi.fn(); closeMicrophone = microphone.close; setMicrophoneEnabled = vi.fn();
    cue = vi.fn(() => 400); pausePlayback = vi.fn(); resumePlayback = vi.fn(); outputLevel = vi.fn(() => 0);
    openMicrophone = microphone.open; resume = vi.fn(async () => {});
  },
}));

const feed = (id: string, name: string): ProjectFeed => ({ id, name, paused: false, readOnly: "", threads: [] });
const A = "a".repeat(64), B = "b".repeat(64);
const state = (patch: Partial<GodModeState> = {}) => ({ type: "godMode/state", mode: "stage", driverThreadId: "chat-00000000aaaa",
  unavailable: "", projects: [feed(A, "pradeep-site"), feed(B, "crucible")], discussed: null, notice: "", busy: false, step: "", announcements: true, ...patch });
const receive = (data: unknown) => act(() => { window.dispatchEvent(new MessageEvent("message", { data })); });
const READY = { available: true, installed: ["whisper-small"], tts: ["system"], pocketAvailable: false, pocketDownloadBytes: 0, pocketEngine: null };

function bridgeOf(status: Record<string, unknown> = READY) {
  let listener: ((event: VoiceEvent) => void) | undefined;
  const bridge: VoiceBridge = {
    request: vi.fn(async (command: VoiceCommand) => command.type === "status" ? status : command.type === "start" ? { sessionId: "s1" } : {}),
    subscribe: next => { listener = next; return () => { listener = undefined; }; },
  };
  return { bridge, emit: (event: VoiceEvent) => act(() => { listener?.(event); }),
    sent: (type: VoiceCommand["type"]) => (bridge.request as ReturnType<typeof vi.fn>).mock.calls.map(([command]) => command as VoiceCommand).filter(command => command.type === type) };
}
async function listening(h: ReturnType<typeof bridgeOf>, send = vi.fn()) {
  render(<GodModeApp send={send} bridge={h.bridge} />);
  receive(state());
  await waitFor(() => expect(h.sent("start")).toHaveLength(1));
  await act(async () => {});
  return send;
}

beforeEach(() => {
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];
  window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
});
afterEach(() => { localStorage.clear(); });

describe("GodModeApp with voice", () => {
  it("shows what Crucible is saying and lifts the project it names", async () => {
    const h = bridgeOf();
    await listening(h);
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "In pradeep-site, the hero scene rewrite is finished." });
    expect(screen.getByTestId("stage-who")).toHaveTextContent("Crucible");
    expect(screen.getByTestId("stage-line")).toHaveTextContent("In pradeep-site, the hero scene rewrite is finished.");
    expect(screen.getByRole("button", { name: "pradeep-site" })).toHaveClass("is-discussed");
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "Crucible is still working." });
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("Crucible: In pradeep-site, the hero scene rewrite is finished.");
    expect(screen.getByRole("button", { name: "crucible" })).toHaveClass("is-discussed");
    expect(screen.getByRole("button", { name: "pradeep-site" })).not.toHaveClass("is-discussed");
  });

  it("keeps listening when the stage becomes the bar and back", async () => {
    const h = bridgeOf();
    await listening(h);
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "Sent." });
    receive(state({ mode: "bar" }));
    expect(screen.getByTestId("bar-line")).toHaveTextContent("Sent.");
    receive(state({ mode: "stage" }));
    expect(h.sent("start")).toHaveLength(1);
    expect(h.sent("stop")).toHaveLength(0);
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Sent.");
  });

  it("mutes by closing the microphone, stays muted as the bar, and listens again when asked", async () => {
    const h = bridgeOf();
    const send = await listening(h);
    const phase = () => document.querySelector(".G-phase");
    await waitFor(() => expect(phase()).toHaveTextContent("Listening"));
    microphone.open.mockClear(); microphone.close.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Mute microphone" }));
    expect(microphone.close).toHaveBeenCalled();
    expect(phase()).toHaveTextContent("Muted");
    receive(state({ mode: "bar" }));
    expect(screen.getByRole("button", { name: "Turn microphone on" })).toBeInTheDocument();
    receive(state({ mode: "stage" }));
    expect(phase()).toHaveTextContent("Muted");
    // Muted is not off: Crucible still speaks and typed words still go through the session.
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "Sent." });
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Sent.");
    expect(h.sent("stop")).toHaveLength(0);
    expect(send).toHaveBeenCalledWith({ type: "godMode/quiet", quiet: true });
    expect(microphone.open).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Turn microphone on" }));
    await waitFor(() => expect(microphone.open).toHaveBeenCalledOnce());
  });

  it("typed words go to the listening session, not around it", async () => {
    const h = bridgeOf();
    const send = await listening(h);
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "what is running?" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    await waitFor(() => expect(h.sent("submit")).toHaveLength(1));
    expect(h.sent("submit")[0]).toMatchObject({ text: "what is running?" });
    expect(send.mock.calls.some(call => call[0].type === "godMode/type")).toBe(false);
  });

  it("without voice here, says so and still takes typed words", async () => {
    const h = bridgeOf({ ...READY, available: false, reason: "No microphone was found." });
    const send = vi.fn();
    render(<GodModeApp send={send} bridge={h.bridge} />);
    receive(state());
    expect(await screen.findByTestId("stage-notice")).toHaveTextContent("Voice is unavailable here: No microphone was found. Type instead.");
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "status" } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(send.mock.calls.some(call => call[0].type === "godMode/type")).toBe(true);
  });

  it("does not start voice while god mode's backend is not ready", async () => {
    const h = bridgeOf();
    render(<GodModeApp send={vi.fn()} bridge={h.bridge} />);
    receive(state({ driverThreadId: null, unavailable: "God mode is starting." }));
    await act(async () => {});
    expect(h.sent("start")).toHaveLength(0);
    expect(screen.getByTestId("stage-notice")).toHaveTextContent("God mode is starting.");
  });

  it("says how to listen again when the session ended, not the conversation view's sentence", async () => {
    const h = bridgeOf();
    await listening(h);
    // What the host says when the driver's conversation stops being current (a backend restart).
    await h.emit({ type: "ended", sessionId: "s1", reason: "The conversation changed. Start voice again in the intended conversation." });
    expect(screen.getByTestId("stage-notice")).toHaveTextContent("Voice stopped. Leave God mode and enter again to listen; typing still works.");
    expect(screen.getByTestId("stage-notice")).not.toHaveTextContent("intended conversation");
  });

  it("a session that never started keeps its own reason", async () => {
    const h = bridgeOf();
    (h.bridge.request as ReturnType<typeof vi.fn>).mockImplementation(async (command: VoiceCommand) => {
      if (command.type === "status") return READY;
      if (command.type === "start") throw new Error("Crucible may not use the microphone. Allow it in System Settings.");
      return {};
    });
    render(<GodModeApp send={vi.fn()} bridge={h.bridge} />);
    receive(state());
    await waitFor(() => expect(screen.getByTestId("stage-notice")).toHaveTextContent("Crucible may not use the microphone."));
    expect(screen.getByTestId("stage-notice")).not.toHaveTextContent("Voice stopped.");
  });

  it("downloads the voice model first, says so, and listens once it is here", async () => {
    let installed: string[] = [], finish!: () => void;
    let listener: ((event: VoiceEvent) => void) | undefined;
    const bridge: VoiceBridge = {
      request: vi.fn(async (command: VoiceCommand) => {
        if (command.type === "status") return { ...READY, installed };
        if (command.type === "install") { await new Promise<void>(resolve => { finish = resolve; }); installed = ["whisper-small"]; return {}; }
        return command.type === "start" ? { sessionId: "s1" } : {};
      }),
      subscribe: next => { listener = next; return () => { listener = undefined; }; },
    };
    const calls = (type: string) => (bridge.request as ReturnType<typeof vi.fn>).mock.calls.filter(([command]) => command.type === type);
    render(<GodModeApp send={vi.fn()} bridge={bridge} />);
    receive(state());
    expect(await screen.findByTestId("stage-notice")).toHaveTextContent("Downloading Whisper Small…");
    expect(calls("start")).toHaveLength(0);
    await act(async () => { finish(); });
    await waitFor(() => expect(calls("start")).toHaveLength(1));
    void listener;
  });

  it("projects with no chats say so on their tiles", () => {
    render(<GodModeApp send={vi.fn()} bridge={bridgeOf({ ...READY, available: false, reason: "off" }).bridge} />);
    receive(state());
    expect(screen.getByRole("button", { name: "pradeep-site" })).toHaveTextContent("No chats yet");
  });

  it("says Starting until the voice session can hear, then Listening", async () => {
    const h = bridgeOf();
    let started!: (value: unknown) => void;
    (h.bridge.request as ReturnType<typeof vi.fn>).mockImplementation(async (command: VoiceCommand) =>
      command.type === "status" ? READY : command.type === "start" ? new Promise(resolve => { started = resolve; }) : {});
    render(<GodModeApp send={vi.fn()} bridge={h.bridge} />);
    receive(state());
    await waitFor(() => expect(h.sent("start")).toHaveLength(1));
    expect(document.querySelector(".G-phase")).toHaveTextContent("Starting");
    await act(async () => { started({ sessionId: "s1" }); });
    await waitFor(() => expect(document.querySelector(".G-phase")).toHaveTextContent("Listening"));
  });

  it("says Not listening when voice is unavailable here", async () => {
    const h = bridgeOf({ ...READY, available: false, reason: "No voice helpers in this build." });
    render(<GodModeApp send={vi.fn()} bridge={h.bridge} />);
    receive(state());
    await waitFor(() => expect(screen.getByTestId("stage-notice")).toHaveTextContent("Voice is unavailable here"));
    expect(document.querySelector(".G-phase")).toHaveTextContent("Not listening");
  });

  it("says Thinking from the user's words until Crucible answers", async () => {
    const h = bridgeOf();
    await listening(h);
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "what is running?" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    await waitFor(() => expect(screen.getByTestId("stage-line")).toHaveTextContent("what is running?"));
    receive(state({ busy: true }));
    expect(document.querySelector(".G-phase")).toHaveTextContent("Thinking");
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "Nothing is running." });
    receive(state({ busy: false }));
    expect(document.querySelector(".G-phase")).toHaveTextContent("Listening");
  });
});
