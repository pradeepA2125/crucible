import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { GodModeSection } from "./GodModeSection";
import { sectionsForHost } from "./meta";

vi.mock("../../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));
let post: ReturnType<typeof vi.fn>;
beforeEach(async () => { post = (await import("../../vscodeApi")).vscode.postMessage as ReturnType<typeof vi.fn>; post.mockClear(); });
const PROJECT = "a".repeat(64);
const settings = (patch: Record<string, unknown> = {}) => act(() => { window.dispatchEvent(new MessageEvent("message", { data: {
  type: "desktop/godModeSettings", enabled: true, runtime: true, provider: null, copyFrom: null, error: "", screenAccess: "unavailable", voiceApproval: false, microphone: "open", voiceApprovalError: "", ...patch } })); });

describe("Settings › God mode", () => {
  it("is a desktop section only, and only when god mode is on", () => {
    expect(sectionsForHost(false).some(section => section.id === "godMode")).toBe(false);
    expect(sectionsForHost(true).some(section => section.id === "godMode")).toBe(false);
    const ids = sectionsForHost(true, true).map(section => section.id);
    expect(ids.indexOf("godMode")).toBe(ids.indexOf("voice") + 1);
  });

  it("asks for its state when opened", () => {
    render(<GodModeSection />);
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeSettingsRead" });
    expect(screen.getByRole("heading", { name: "God mode" })).toBeInTheDocument();
  });

  it("without the runtime, sends the user to Setup", () => {
    render(<GodModeSection />); settings({ runtime: false });
    expect(screen.getByText("Install the runtime first.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run Setup" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeOpenSetup" });
  });

  it("offers to use the open project's provider, only on the user's click", () => {
    render(<GodModeSection />);
    settings({ copyFrom: { projectId: PROJECT, name: "crucible", backend: "chatgpt", model: "gpt-5.6-luna" } });
    expect(screen.getByText("God mode uses its own provider. Use crucible's (chatgpt · gpt-5.6-luna)?")).toBeInTheDocument();
    expect(post.mock.calls.some(call => call[0].type === "desktop/godModeCopySetup")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Use crucible's setup" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeCopySetup", projectId: PROJECT });
    expect(screen.getByRole("button", { name: "Use crucible's setup" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Choose another…" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeOpenSetup" });
  });

  it("with nothing to copy, asks for a provider", () => {
    render(<GodModeSection />); settings();
    fireEvent.click(screen.getByRole("button", { name: "Choose a provider…" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeOpenSetup" });
    expect(screen.queryByRole("button", { name: /setup$/ })).toBeNull();
  });

  it("once set up, shows the provider and lets it be changed", () => {
    render(<GodModeSection />); settings({ provider: { backend: "ollama", model: "glm-4.7-flash:latest" } });
    expect(screen.getByText("ollama · glm-4.7-flash:latest")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Change…" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeOpenSetup" });
  });

  it("says what went wrong", () => {
    render(<GodModeSection />); settings({ error: "crucible's provider could not be read." });
    expect(screen.getByRole("alert")).toHaveTextContent("crucible's provider could not be read.");
  });

  it("shows the Accessibility row and its fix", () => {
    render(<GodModeSection />);
    expect(screen.queryByText(/Screen control/)).toBeNull();
    settings({ screenAccess: "missing" });
    expect(screen.getByText("Screen control needs Accessibility")).toBeInTheDocument();
    expect(screen.getByText("If Crucible is already listed and switched on, select it, remove it with −, add it again, then reopen Crucible.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open Accessibility settings" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeOpenScreenAccess" });
    settings({ screenAccess: "granted" });
    expect(screen.getByText("Screen control: on")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open Accessibility settings" })).toBeNull();
    settings({ screenAccess: "unavailable" });
    expect(screen.queryByText(/Screen control/)).toBeNull();
  });

  it("reads again when the window regains focus, until it is closed", () => {
    const view = render(<GodModeSection />);
    const reads = () => post.mock.calls.filter(call => call[0].type === "desktop/godModeSettingsRead").length;
    expect(reads()).toBe(1);
    fireEvent.focus(window);
    expect(reads()).toBe(2);
    view.unmount();
    fireEvent.focus(window);
    expect(reads()).toBe(2);
  });
});

describe("Settings › God mode › Approve by voice", () => {
  const choices = (patch: Record<string, unknown>) => act(() => { window.dispatchEvent(new MessageEvent("message", {
    data: { type: "desktop/godModeChoices", voiceApproval: false, microphone: "open", voiceApprovalError: "", microphoneError: "", ...patch } })); });
  const changes = () => post.mock.calls.map(([message]) => message).filter(message => message.type === "desktop/godModeSettingsChange");
  const toggle = () => screen.getByRole("switch", { name: "Approve by voice" });
  const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

  it("is shown as the app has it, once it has said so", () => {
    render(<GodModeSection />); expect(screen.queryByRole("switch")).toBeNull();
    settings(); expect(toggle()).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText("Say “send it”, “approve it” or “go for it” instead of clicking. Three seconds to cancel.")).toBeInTheDocument();
    settings({ voiceApproval: true }); expect(toggle()).toHaveAttribute("aria-checked", "true");
  });

  it("turning it on asks first, every time, and changes nothing until the user accepts", () => {
    render(<GodModeSection />); settings();
    for (const count of [1, 2]) {
      settings(); fireEvent.click(toggle());
      const dialog = screen.getByRole("dialog", { name: "Approve by voice?" });
      expect(dialog).toHaveTextContent("Crucible can’t tell who is speaking. Anyone near your Mac, or a voice in a call or video, could say “go for it” while a card is showing. Messages would go out as you, and things could be deleted.");
      expect(dialog).toHaveTextContent("You get three seconds to cancel each time. Paying for something still needs a click.");
      expect(screen.getByRole("button", { name: "Keep it off" })).toHaveFocus();
      expect(changes()).toHaveLength(count - 1);
      click("I understand, turn it on");
      expect(changes()).toHaveLength(count); expect(changes().at(-1)).toEqual({ type: "desktop/godModeSettingsChange", voiceApproval: true });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(toggle()).toHaveAttribute("aria-checked", "false"); // until the app says it is on
    }
  });

  it("Keep it off, Esc and a click beside it leave it off", () => {
    render(<GodModeSection />); settings();
    fireEvent.click(toggle()); click("Keep it off"); expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(toggle()); fireEvent.keyDown(document.activeElement!, { key: "Escape" }); expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(toggle()); fireEvent.click(screen.getByRole("dialog").parentElement!); expect(screen.queryByRole("dialog")).toBeNull();
    expect(changes()).toEqual([]);
  });

  it("turning it off asks nothing", () => {
    render(<GodModeSection />); settings({ voiceApproval: true });
    fireEvent.click(toggle());
    expect(screen.queryByRole("dialog")).toBeNull(); expect(changes()).toEqual([{ type: "desktop/godModeSettingsChange", voiceApproval: false }]);
  });

  it("follows the quick answer to a change, which carries nothing else", () => {
    render(<GodModeSection />); settings({ screenAccess: "granted" });
    choices({ voiceApproval: true });
    expect(toggle()).toHaveAttribute("aria-checked", "true"); expect(screen.getByText("Screen control: on")).toBeInTheDocument();
  });

  it("says in its own card that a change could not be saved, until one is", () => {
    render(<GodModeSection />); settings({ voiceApproval: true });
    const text = "Off until Crucible restarts. The change could not be saved.";
    choices({ voiceApprovalError: text });
    const card = toggle().closest(".mt-3") as HTMLElement;
    expect(within(card).getByRole("alert")).toHaveTextContent(text); expect(screen.getAllByRole("alert")).toHaveLength(1);
    settings({ voiceApprovalError: text }); expect(within(card).getByRole("alert")).toHaveTextContent(text);
    choices({}); expect(screen.queryByRole("alert")).toBeNull();
  });

  const microphone = () => screen.getByRole("combobox", { name: "Microphone" });

  it("the microphone: always listening, or only while ⌥ is held; shown as the app has it", () => {
    render(<GodModeSection />); settings();
    expect(microphone()).toHaveDisplayValue("Always listening");
    expect(within(microphone()).getAllByRole("option").map(option => option.textContent)).toEqual(["Always listening", "Only while I hold ⌥ (right Option)"]);
    fireEvent.change(microphone(), { target: { value: "hold" } });
    expect(changes()).toEqual([{ type: "desktop/godModeSettingsChange", microphone: "hold" }]);
    expect(microphone()).toHaveDisplayValue("Always listening"); // until the app says so
    choices({ microphone: "hold" }); expect(microphone()).toHaveDisplayValue("Only while I hold ⌥ (right Option)");
  });

  it("says where the key works while Accessibility is off", () => {
    const line = "The key works only while Crucible is in front until Accessibility is on.";
    render(<GodModeSection />); settings({ screenAccess: "missing", microphone: "hold" }); expect(screen.getByText(line)).toBeInTheDocument();
    settings({ screenAccess: "granted", microphone: "hold" }); expect(screen.queryByText(line)).toBeNull();
    settings({ screenAccess: "missing", microphone: "open" }); expect(screen.queryByText(line)).toBeNull(); // no key means anything
  });

  it("a microphone choice that could not be saved says so in its own card", () => {
    render(<GodModeSection />); settings(); choices({ microphoneError: "The change could not be saved." });
    expect(within(microphone().closest(".mt-3") as HTMLElement).getByRole("alert")).toHaveTextContent("The change could not be saved.");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });
});
