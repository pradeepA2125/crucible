import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { VoiceControl } from "../voice/VoiceControl";
import type { VoiceComposerModel } from "../voice/VoiceContext";
import { INITIAL_VOICE_STATE } from "../../desktop/voice/voiceSession";
import { GodModeContext, type GodModeModel } from "./GodModeContext";
import { GodModeControl } from "./GodModeControl";

vi.mock("../../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));
let post: ReturnType<typeof vi.fn>;
beforeEach(async () => { post = (await import("../../vscodeApi")).vscode.postMessage as ReturnType<typeof vi.fn>; post.mockClear(); });

const model = (patch: Partial<GodModeModel> = {}): GodModeModel => ({ mode: "off", available: true, reason: "", discussed: null, enter: vi.fn(), ...patch });
const voice = (): VoiceComposerModel => ({
  status: { available: true, installed: ["whisper-small"], tts: ["system"], pocketAvailable: true, pocketDownloadBytes: 1, pocketEngine: "onnx" },
  active: false, starting: false, state: INITIAL_VOICE_STATE, pushToTalk: false, turns: [], reviews: [], download: undefined, error: "",
  start: vi.fn(), end: vi.fn(), toggleMicrophone: vi.fn(), stopSpeaking: vi.fn(), sendNow: vi.fn(), beginHold: vi.fn(),
  cancelHold: vi.fn(), cancelDownload: vi.fn(), discardReview: vi.fn(), submitText: vi.fn(async () => {}) });

describe("GodModeControl", () => {
  it("is absent where god mode does not exist (VS Code)", () => {
    const { container } = render(<GodModeControl />);
    expect(container).toBeEmptyDOMElement();
  });

  it("enters god mode when it is ready", () => {
    const god = model();
    render(<GodModeContext.Provider value={god}><GodModeControl /></GodModeContext.Provider>);
    const button = screen.getByRole("button", { name: "God mode" });
    expect(button.querySelector("svg")).not.toBeNull();
    expect(button).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(button);
    expect(god.enter).toHaveBeenCalledOnce();
    expect(post).not.toHaveBeenCalled();
  });

  it("says why it cannot start and leads to its settings", () => {
    const god = model({ available: false, reason: "God mode needs its own provider. Choose God mode to set it up." });
    render(<GodModeContext.Provider value={god}><GodModeControl /></GodModeContext.Provider>);
    const button = screen.getByRole("button", { name: "God mode" });
    expect(button).toHaveAccessibleDescription("God mode needs its own provider. Choose God mode to set it up.");
    fireEvent.click(button);
    expect(god.enter).not.toHaveBeenCalled();
    expect(post).toHaveBeenCalledWith({ type: "openSettings", section: "godMode" });
  });

  it("shows that it is on", () => {
    render(<GodModeContext.Provider value={model({ mode: "bar" })}><GodModeControl /></GodModeContext.Provider>);
    expect(screen.getByRole("button", { name: "God mode" })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("VoiceControl while god mode listens", () => {
  it("is disabled and says why", () => {
    const session = voice();
    render(<GodModeContext.Provider value={model({ mode: "bar" })}><VoiceControl voice={session} /></GodModeContext.Provider>);
    const button = screen.getByRole("button", { name: "Voice" });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription("God mode is listening.");
  });
  it("works as before when god mode is off", () => {
    const session = voice();
    render(<GodModeContext.Provider value={model()}><VoiceControl voice={session} /></GodModeContext.Provider>);
    fireEvent.click(screen.getByRole("button", { name: "Voice" }));
    expect(session.start).toHaveBeenCalledOnce();
  });
});
