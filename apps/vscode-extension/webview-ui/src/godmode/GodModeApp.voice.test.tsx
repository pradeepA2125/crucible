import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GodModeState, ProjectFeed } from "../../../../desktop/src/god-mode-protocol";
import type { VoiceBridge, VoiceCommand, VoiceEvent } from "../desktop/voice/voiceBridge";
import { CAPTURE_FRAME_BYTES } from "../desktop/voice/speechSegments";
import { GodModeApp } from "./GodModeApp";

vi.mock("../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));
const microphone = vi.hoisted(() => ({ open: vi.fn(async (_options: { onFrame(frame: { pcm: ArrayBuffer; rms: number }): void }) => true), close: vi.fn(), enable: vi.fn() }));
vi.mock("../desktop/voice/voiceAudio", () => ({
  VoiceAudio: class {
    playing = false; paused = false;
    play = vi.fn(); stopPlayback = vi.fn(); close = vi.fn(); closeMicrophone = microphone.close; setMicrophoneEnabled = microphone.enable;
    cue = vi.fn(() => 400); pausePlayback = vi.fn(); resumePlayback = vi.fn(); outputLevel = vi.fn(() => 0);
    openMicrophone = microphone.open; resume = vi.fn(async () => {});
  },
}));

const feed = (id: string, name: string): ProjectFeed => ({ id, name, paused: false, readOnly: "", threads: [] });
const A = "a".repeat(64), B = "b".repeat(64);
const state = (patch: Partial<GodModeState> = {}) => ({ type: "godMode/state", mode: "stage", driverThreadId: "chat-00000000aaaa",
  unavailable: "", projects: [feed(A, "pradeep-site"), feed(B, "crucible")], discussed: null, notice: "", busy: false, step: "", screenTask: false, announcements: true, microphone: "open", ...patch });
const receive = (data: unknown) => act(() => { window.dispatchEvent(new MessageEvent("message", { data })); });
const READY = { available: true, installed: ["whisper-small"], tts: ["system"], pocketAvailable: false, pocketDownloadBytes: 0, pocketEngine: null };

function bridgeOf(status: Record<string, unknown> = READY, decision: Record<string, unknown> = {}) {
  let listener: ((event: VoiceEvent) => void) | undefined;
  const bridge: VoiceBridge = {
    request: vi.fn(async (command: VoiceCommand) => command.type === "status" ? status : command.type === "start" ? { sessionId: "s1" }
      : command.type === "decode" ? { text: "open Slack" } : command.type === "commit" ? { action: "reply" }
      : command.type === "decide" ? { turn: "complete", action: "reply", say: "Sure.", request: "", decisionId: "d1", ...decision } : {}),
    subscribe: next => { listener = next; return () => { listener = undefined; }; },
  };
  return { bridge, emit: (event: VoiceEvent) => act(() => { listener?.(event); }),
    sent: (type: VoiceCommand["type"]) => (bridge.request as ReturnType<typeof vi.fn>).mock.calls.map(([command]) => command as VoiceCommand).filter(command => command.type === type) };
}
async function listening(h: ReturnType<typeof bridgeOf>, send = vi.fn(), patch: Partial<GodModeState> = {}) {
  render(<GodModeApp send={send} bridge={h.bridge} />);
  receive(state(patch));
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

  it("typed words that only started a screen task keep On it. until the result", async () => {
    const h = bridgeOf();
    await listening(h);
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "open Slack" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    receive(state({ busy: true, screenTask: true }));
    expect(screen.getByTestId("stage-line")).toHaveTextContent("open Slack"); // it may still answer
    receive(state({ screenTask: true }));
    expect(screen.getByTestId("stage-who")).toHaveTextContent("Crucible");
    expect(screen.getByTestId("stage-line")).toHaveTextContent("On it.");
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("You: open Slack");
    await h.emit({ type: "speaking", sessionId: "s1", utteranceId: "u2", text: "Slack is open." });
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Slack is open.");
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

describe("holding a key or a button to talk to god mode", () => {
  /** jsdom has no pointer events. */
  class TestPointer extends MouseEvent {
    readonly pointerId: number; readonly isPrimary: boolean;
    constructor(type: string, init: PointerEventInit = {}) { super(type, init); this.pointerId = init.pointerId ?? 0; this.isPrimary = init.isPrimary ?? false; }
  }
  beforeEach(() => { vi.clearAllMocks(); vi.stubGlobal("PointerEvent", TestPointer); });
  afterEach(() => { vi.useRealTimers(); });
  const talk = (phase: string) => receive({ type: "godMode/talk", phase });
  const speak = (count = 20) => act(() => {
    const { onFrame } = microphone.open.mock.lastCall![0];
    for (let index = 0; index < count; index++) onFrame({ pcm: new ArrayBuffer(CAPTURE_FRAME_BYTES), rms: 0.03 });
  });
  const isOpen = () => microphone.enable.mock.lastCall?.[0];
  const phase = () => document.querySelector(".G-phase")?.textContent;
  const button = () => screen.getByRole("button", { name: "Hold to talk" });
  const holding = async (patch: Partial<GodModeState> = {}) => {
    const h = bridgeOf(), send = await listening(h, vi.fn(), { microphone: "hold", ...patch });
    await waitFor(() => expect(button()).toBeEnabled());
    return { ...h, isQuiet: () => send.mock.calls.map(([message]) => message).filter(message => message.type === "godMode/quiet").at(-1).quiet };
  };
  const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });

  it("nothing is heard until the key is held; letting go sends", async () => {
    const h = await holding();
    expect(microphone.enable.mock.calls.every(([isEnabled]) => isEnabled === false)).toBe(true); expect(phase()).toBe("Hold ⌥ to talk");
    speak(); expect(h.sent("snapshot")).toEqual([]);
    talk("down"); expect(isOpen()).toBe(true); expect(phase()).toBe("Listening"); expect(h.isQuiet()).toBe(false);
    speak(); expect(h.sent("decide")).toEqual([]);
    talk("up"); expect(isOpen()).toBe(false);
    await waitFor(() => expect(h.sent("commit")).toHaveLength(1));
    // Letting go ends what was said: nothing waits for a pause.
    expect(h.sent("decide")).toEqual([expect.objectContaining({ text: "open Slack", finalCall: true })]);
    speak(); expect(h.sent("snapshot")).toHaveLength(1);
    await waitFor(() => expect(phase()).toBe("Hold ⌥ to talk"));
  });

  it.each([
    // What the host makes of a "no" or "stop" said to a card: a reply with nothing to say.
    ["words that answered a card", { action: "reply", say: "" }, "You", "open Slack"],
    ["a request", { action: "start_task", say: "On it.", request: "Open Slack" }, "Crucible", "On it."],
  ])("while a screen task runs, %s: the Stage says it is on it only for a request", async (_what, decision, who, line) => {
    const h = bridgeOf(READY, decision);
    await listening(h, vi.fn(), { microphone: "hold" });
    await waitFor(() => expect(button()).toBeEnabled());
    talk("down"); speak(); talk("up");
    await waitFor(() => expect(h.sent("commit")).toHaveLength(1)); await settle();
    receive(state({ microphone: "hold", screenTask: true }));
    expect(screen.getByTestId("stage-who")).toHaveTextContent(who);
    expect(screen.getByTestId("stage-line")).toHaveTextContent(line);
  });

  it("a hold in which nothing is said, and a cancelled one, send nothing", async () => {
    const h = await holding();
    talk("down"); talk("up"); await settle(); expect(h.sent("decode")).toEqual([]);
    talk("down"); speak(); talk("cancelled"); expect(isOpen()).toBe(false); talk("up"); await settle();
    expect(h.sent("decode")).toEqual([]); expect(h.sent("commit")).toEqual([]);
  });

  it("a lost talk_up ends the hold after 60 s without sending", async () => {
    const h = await holding(); vi.useFakeTimers();
    talk("down"); speak(); act(() => { vi.advanceTimersByTime(59_999); }); expect(isOpen()).toBe(true);
    act(() => { vi.advanceTimersByTime(1); }); expect(isOpen()).toBe(false);
    talk("up"); vi.useRealTimers(); await settle(); expect(h.sent("decode")).toEqual([]);
    // The next hold has its whole time again.
    vi.useFakeTimers(); talk("down"); act(() => { vi.advanceTimersByTime(59_000); }); expect(isOpen()).toBe(true);
    talk("up"); talk("down"); act(() => { vi.advanceTimersByTime(59_000); }); expect(isOpen()).toBe(true);
  });

  it.each(["stage", "bar"] as const)("the button on the Stage and the Bar does the same as the key (%s)", async mode => {
    const h = await holding({ mode });
    const press = { button: 0, isPrimary: true, pointerId: 1 };
    fireEvent.pointerDown(button(), press); expect(isOpen()).toBe(true); speak();
    fireEvent.pointerUp(button(), press); expect(isOpen()).toBe(false);
    await waitFor(() => expect(h.sent("commit")).toHaveLength(1));
    fireEvent.pointerDown(button(), press); speak(); fireEvent.pointerCancel(button(), press); expect(isOpen()).toBe(false);
    for (const [index, key] of [" ", "Enter"].entries()) {
      fireEvent.keyDown(button(), { key }); expect(isOpen()).toBe(true); fireEvent.keyDown(button(), { key, repeat: true }); speak();
      fireEvent.keyUp(button(), { key }); expect(isOpen()).toBe(false);
      await waitFor(() => expect(h.sent("commit")).toHaveLength(index + 2));
    }
    fireEvent.keyDown(button(), { key: " " }); speak(); fireEvent.blur(button()); expect(isOpen()).toBe(false);
    fireEvent.pointerDown(button(), { ...press, button: 2 }); expect(isOpen()).toBe(false);
    await settle(); expect(h.sent("commit")).toHaveLength(3);
  });

  it("the button going away under the finger cancels its hold, never the key's", async () => {
    const h = await holding();
    fireEvent.pointerDown(button(), { button: 0, isPrimary: true, pointerId: 1 }); expect(isOpen()).toBe(true); speak();
    receive(state({ microphone: "hold", mode: "bar" })); expect(isOpen()).toBe(false);
    talk("down"); speak(); receive(state({ microphone: "hold", mode: "stage" })); fireEvent.blur(button()); expect(isOpen()).toBe(true);
    talk("up"); await waitFor(() => expect(h.sent("commit")).toHaveLength(1));
  });

  it("muted wins: holding the key does nothing until unmuted", async () => {
    const h = await holding();
    talk("down"); speak(); fireEvent.click(screen.getByRole("button", { name: "Mute microphone" }));
    expect(phase()).toBe("Muted"); expect(button()).toBeDisabled(); microphone.enable.mockClear();
    talk("up"); talk("down"); expect(microphone.enable).not.toHaveBeenCalledWith(true); expect(phase()).toBe("Muted"); talk("up");
    await settle(); expect(h.sent("commit")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Turn microphone on" })); await waitFor(() => expect(button()).toBeEnabled());
    expect(phase()).toBe("Hold ⌥ to talk"); talk("down"); expect(isOpen()).toBe(true);
  });

  it("changing the setting applies to the running session", async () => {
    const h = bridgeOf(); await listening(h);
    await waitFor(() => expect(phase()).toBe("Listening")); expect(screen.queryByRole("button", { name: "Hold to talk" })).toBeNull();
    talk("down"); expect(microphone.enable).not.toHaveBeenCalledWith(false); talk("up"); // means nothing while it always listens
    receive(state({ microphone: "hold" })); expect(isOpen()).toBe(false); expect(phase()).toBe("Hold ⌥ to talk");
    talk("down"); expect(isOpen()).toBe(true); talk("cancelled");
    receive(state({ microphone: "open" })); expect(isOpen()).toBe(true); expect(phase()).toBe("Listening");
    expect(h.sent("start")).toHaveLength(1); expect(h.sent("stop")).toEqual([]);
  });

  it("key and button together: only the one that began the hold ends it", async () => {
    const h = await holding(), press = { button: 0, isPrimary: true, pointerId: 1 };
    talk("down"); speak(); fireEvent.pointerDown(button(), press); fireEvent.pointerUp(button(), press); expect(isOpen()).toBe(true);
    talk("up"); expect(isOpen()).toBe(false); await waitFor(() => expect(h.sent("commit")).toHaveLength(1));
    fireEvent.pointerDown(button(), press); speak(); talk("down"); talk("up"); expect(isOpen()).toBe(true);
    fireEvent.pointerUp(button(), press); expect(isOpen()).toBe(false); await waitFor(() => expect(h.sent("commit")).toHaveLength(2));
    // A press that began nothing doesn't give the hold more time either.
    vi.useFakeTimers(); talk("down"); act(() => { vi.advanceTimersByTime(59_000); }); fireEvent.pointerDown(button(), press);
    act(() => { vi.advanceTimersByTime(1_000); }); expect(isOpen()).toBe(false);
  });

  it("a cancelled from the app ends the button's hold too: the screen was locked", async () => {
    await holding(); fireEvent.pointerDown(button(), { button: 0, isPrimary: true, pointerId: 1 }); expect(isOpen()).toBe(true);
    talk("cancelled"); expect(isOpen()).toBe(false);
  });

  it("a hold that ran into the limit says so until the next one", async () => {
    await holding(); vi.useFakeTimers(); const text = "That was too long. Hold again.";
    talk("down"); act(() => { vi.advanceTimersByTime(59_999); }); expect(screen.queryByText(text)).toBeNull();
    act(() => { vi.advanceTimersByTime(1); }); expect(screen.getByTestId("stage-notice")).toHaveTextContent(text);
    talk("up"); expect(screen.getByTestId("stage-notice")).toHaveTextContent(text);
    talk("down"); expect(screen.queryByText(text)).toBeNull();
    // Muted meanwhile, it wasn't the limit that ended it.
    fireEvent.click(screen.getByRole("button", { name: "Mute microphone" })); act(() => { vi.advanceTimersByTime(60_000); }); expect(screen.queryByText(text)).toBeNull();
  });

  it("a voice error is shown before a hold that was too long", async () => {
    const h = await holding(); vi.useFakeTimers(); talk("down"); act(() => { vi.advanceTimersByTime(60_000); });
    expect(screen.getByTestId("stage-notice")).toHaveTextContent("That was too long.");
    h.emit({ type: "error", sessionId: "s1", message: "The voice could not be played." });
    expect(screen.getByTestId("stage-notice")).toHaveTextContent("The voice could not be played.");
  });

  it("pressed only as a click it starts the hold, and the next one sends; a mouse click starts no second hold", async () => {
    const h = await holding(); expect(button()).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(button(), { detail: 0 }); expect(isOpen()).toBe(true); expect(button()).toHaveAttribute("aria-pressed", "true"); speak();
    fireEvent.click(button(), { detail: 0 }); expect(isOpen()).toBe(false); expect(button()).toHaveAttribute("aria-pressed", "false");
    await waitFor(() => expect(h.sent("commit")).toHaveLength(1));
    const press = { button: 0, isPrimary: true, pointerId: 1 };
    fireEvent.pointerDown(button(), press); fireEvent.pointerUp(button(), press); fireEvent.click(button(), { detail: 1 }); expect(isOpen()).toBe(false);
  });

  it("a letter typed with the talk button focused opens the field; Space talks", async () => {
    await holding(); button().focus();
    fireEvent.keyDown(button(), { key: " " }); expect(screen.queryByLabelText("Type instead")).toBeNull(); fireEvent.keyUp(button(), { key: " " });
    fireEvent.keyDown(button(), { key: "w" }); expect(screen.getByLabelText("Type instead")).toHaveValue("w");
  });
});
