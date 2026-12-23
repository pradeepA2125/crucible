import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { VoiceBridge, VoiceCommand, VoiceEvent } from "../desktop/voice/voiceBridge";
import { writeMicrophoneMode } from "../desktop/voice/voicePreferences";
import { useGodModeVoice } from "./useGodModeVoice";

const post = vi.hoisted(() => vi.fn());
vi.mock("../vscodeApi", () => ({ vscode: { postMessage: post } }));
const audio = vi.hoisted(() => ({ microphone: [] as boolean[] }));
vi.mock("../desktop/voice/voiceAudio", () => ({
  VoiceAudio: class {
    playing = false; paused = false;
    play = vi.fn(); stopPlayback = vi.fn(); close = vi.fn(); closeMicrophone = vi.fn();
    setMicrophoneEnabled = vi.fn((enabled: boolean) => { audio.microphone.push(enabled); });
    cue = vi.fn(() => 400); pausePlayback = vi.fn(); resumePlayback = vi.fn(); outputLevel = vi.fn(() => 0);
    openMicrophone = vi.fn(async () => true); resume = vi.fn(async () => {});
  },
}));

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
function Host({ bridge, threadId, project, microphone = "open" }: { bridge: VoiceBridge; threadId: string | null; project: string; microphone?: "open" | "hold" }) {
  const voice = useGodModeVoice({ bridge, threadId, microphone });
  return <div data-project={project}>
    <span data-testid="active">{String(voice?.active ?? false)}</span>
    <span data-testid="spoken">{voice?.spoken?.text ?? ""}</span>
    <span data-testid="said">{voice?.said.map(entry => `${entry.speaker}:${entry.text}`).join("|") ?? ""}</span>
    <span data-testid="error">{voice?.error ?? ""}</span>
  </div>;
}

describe("useGodModeVoice", () => {
  afterEach(() => { localStorage.clear(); post.mockClear(); audio.microphone.length = 0; });

  it("starts listening on god mode's conversation by itself", async () => {
    const h = bridgeOf();
    render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" />);
    await waitFor(() => expect(h.sent("start")).toHaveLength(1));
    expect(h.sent("start")[0]).toMatchObject({ threadId: "chat-00000000aaaa" });
    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("true"));
  });

  it("waits for the conversation before starting", async () => {
    const h = bridgeOf();
    render(<Host bridge={h.bridge} threadId={null} project="a" />);
    await waitFor(() => expect(h.sent("status")).toHaveLength(1));
    expect(h.sent("start")).toHaveLength(0);
  });

  it("keeps the session when the window shows another project", async () => {
    const h = bridgeOf();
    const view = render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" />);
    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("true"));
    view.rerender(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="b" />);
    view.rerender(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="c" />);
    expect(screen.getByTestId("active")).toHaveTextContent("true");
    expect(h.sent("start")).toHaveLength(1);
    expect(h.sent("stop")).toHaveLength(0);
  });

  it("is hands-free even when push-to-talk is the saved preference", async () => {
    writeMicrophoneMode("push-to-talk");
    const h = bridgeOf();
    render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" />);
    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("true"));
    // Push-to-talk closes the microphone until a key is held; hands-free never does.
    expect(audio.microphone).not.toContain(false);
  });

  it("set to hold, it is closed from the start, whatever a conversation's microphone does", async () => {
    writeMicrophoneMode("hands-free");
    const h = bridgeOf(); render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" microphone="hold" />);
    await waitFor(() => expect(h.sent("listening")).toHaveLength(1)); // the card's hint: ready to be talked to
    act(() => { writeMicrophoneMode("push-to-talk"); writeMicrophoneMode("hands-free"); });
    expect(audio.microphone).toContain(false); expect(audio.microphone).not.toContain(true);
  });

  it("follows what Crucible is saying, sentence by sentence", async () => {
    const h = bridgeOf();
    render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" />);
    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("true"));
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "In crucible, the fix is done." });
    expect(screen.getByTestId("spoken")).toHaveTextContent("In crucible, the fix is done.");
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u1", text: "The indexer needs you." });
    expect(screen.getByTestId("spoken")).toHaveTextContent("The indexer needs you.");
    expect(screen.getByTestId("said")).toHaveTextContent("crucible:In crucible, the fix is done.|crucible:The indexer needs you.");
  });

  it("does not ask the overlay's host for a model list it cannot answer", async () => {
    const h = bridgeOf();
    render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" />);
    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("true"));
    expect(post).not.toHaveBeenCalled();
  });

  it("says why when voice is unavailable, and starts nothing", async () => {
    const h = bridgeOf({ ...READY, available: false, reason: "no microphone" });
    render(<Host bridge={h.bridge} threadId="chat-00000000aaaa" project="a" />);
    await waitFor(() => expect(h.sent("status").length).toBeGreaterThan(0));
    expect(h.sent("start")).toHaveLength(0);
    expect(screen.getByTestId("active")).toHaveTextContent("false");
  });
});
