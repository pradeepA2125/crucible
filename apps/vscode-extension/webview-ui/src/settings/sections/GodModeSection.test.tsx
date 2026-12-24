import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { GodModeSection } from "./GodModeSection";
import { sectionsForHost } from "./meta";

vi.mock("../../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));
let post: ReturnType<typeof vi.fn>;
beforeEach(async () => { post = (await import("../../vscodeApi")).vscode.postMessage as ReturnType<typeof vi.fn>; post.mockClear(); });
const PROJECT = "a".repeat(64);
const settings = (patch: Record<string, unknown> = {}) => act(() => { window.dispatchEvent(new MessageEvent("message", { data: {
  type: "desktop/godModeSettings", enabled: true, runtime: true, provider: null, copyFrom: null, error: "", screenAccess: "unavailable", approvals: "click", microphone: "open", approvalsError: "", ...patch } })); });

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

describe("Settings › God mode › how Crucible asks", () => {
  const choices = (patch: Record<string, unknown>) => act(() => { window.dispatchEvent(new MessageEvent("message", {
    data: { type: "desktop/godModeChoices", approvals: "click", microphone: "open", approvalsError: "", microphoneError: "", ...patch } })); });
  const changes = () => post.mock.calls.map(([message]) => message).filter(message => message.type === "desktop/godModeSettingsChange");
  const group = () => screen.getByRole("group", { name: "Before Crucible sends, deletes, replaces or shares something" });
  const row = (name: string) => within(group()).getByRole("radio", { name: new RegExp(`^${name}`) });
  const CLICK = "Ask me, I click(?! or)", VOICE = "Ask me, I click or say it", NEVER = "Don’t ask";
  const checked = () => within(group()).getAllByRole("radio").filter(radio => (radio as HTMLInputElement).checked);
  const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

  it("is shown as the app has it, once it has said so", () => {
    render(<GodModeSection />); expect(screen.queryByRole("radio")).toBeNull();
    settings(); expect(within(group()).getAllByRole("radio")).toHaveLength(3); expect(checked()).toEqual([row(CLICK)]);
    settings({ approvals: "voice" }); expect(checked()).toEqual([row(VOICE)]);
    settings({ approvals: "never" }); expect(checked()).toEqual([row(NEVER)]);
    expect(group()).toHaveTextContent("Paying needs your click, but Crucible may not recognise every payment.");
  });

  it.each([
    [VOICE, "voice", "Approve by voice?", "I understand, turn it on",
      ["Crucible can’t tell who is speaking, and it can mishear.", "Any way of saying yes counts", "You get three seconds to cancel each time. Paying needs a click, but Crucible may not recognise every payment."]],
    [NEVER, "never", "Stop asking before it acts?", "I understand, don’t ask",
      ["Crucible sends, deletes, replaces and shares without asking when you told it to. It can get this wrong, and you can’t undo it.", "It still asks before paying, though it may not recognise every payment. It also asks when it isn’t sure that you asked for the step. To find out, it sends your name and the step to your AI provider. Except for paying, a spoken yes counts on those cards too, and Crucible can’t tell who is speaking."]],
  ])("%s warns first, every time, and changes nothing until the user accepts", (name, approvals, title, accept, texts) => {
    render(<GodModeSection />);
    // Also from the other one: neither acceptance stands for both.
    for (const [count, before] of [[1, "click"], [2, approvals === "voice" ? "never" : "voice"], [3, "click"]] as const) {
      settings({ approvals: before }); fireEvent.click(row(name));
      const dialog = screen.getByRole("dialog", { name: title });
      for (const text of texts) expect(dialog).toHaveTextContent(text);
      expect(screen.getByRole("button", { name: "Leave it as it is" })).toHaveFocus();
      expect(changes()).toHaveLength(count - 1);
      click(accept);
      expect(changes()).toHaveLength(count); expect(changes().at(-1)).toEqual({ type: "desktop/godModeSettingsChange", approvals });
      expect(screen.queryByRole("dialog")).toBeNull(); expect(row(name)).not.toBeChecked(); // until the app says so
    }
  });

  it("the arrow keys only move to a choice, and Space takes it", () => {
    render(<GodModeSection />); settings();
    const arrow = (key: string) => { expect(fireEvent.keyDown(document.activeElement!, { key })).toBe(false); };
    row(CLICK).focus();
    for (const [key, name] of [["ArrowDown", VOICE], ["ArrowRight", NEVER], ["ArrowDown", CLICK], ["ArrowUp", NEVER], ["ArrowLeft", VOICE]] as const) {
      arrow(key); expect(row(name)).toHaveFocus();
    }
    expect(screen.queryByRole("dialog")).toBeNull(); expect(changes()).toEqual([]);
    fireEvent.click(row(VOICE)); // what Space does
    expect(screen.getByRole("dialog", { name: "Approve by voice?" })).toBeInTheDocument();
  });

  it("teaches no phrase to say", () => {
    render(<GodModeSection />); settings();
    for (const name of [VOICE, NEVER]) {
      fireEvent.click(row(name)); expect(document.body.textContent).not.toMatch(/“|send it|approve it|go for it/i); click("Leave it as it is");
    }
  });

  it("leaving it, Esc and a click beside the dialog change nothing", () => {
    render(<GodModeSection />); settings();
    for (const name of [VOICE, NEVER]) {
      fireEvent.click(row(name)); click("Leave it as it is"); expect(screen.queryByRole("dialog")).toBeNull();
      fireEvent.click(row(name)); fireEvent.keyDown(document.activeElement!, { key: "Escape" }); expect(screen.queryByRole("dialog")).toBeNull();
      fireEvent.click(row(name)); fireEvent.click(screen.getByRole("dialog").parentElement!); expect(screen.queryByRole("dialog")).toBeNull();
    }
    expect(changes()).toEqual([]); expect(checked()).toEqual([row(CLICK)]);
  });

  it("going back to a click asks nothing", () => {
    render(<GodModeSection />); settings({ approvals: "never" });
    fireEvent.click(row(CLICK));
    expect(screen.queryByRole("dialog")).toBeNull(); expect(changes()).toEqual([{ type: "desktop/godModeSettingsChange", approvals: "click" }]);
  });

  it("follows the quick answer to a change, which carries nothing else", () => {
    render(<GodModeSection />); settings({ screenAccess: "granted" });
    choices({ approvals: "never" });
    expect(row(NEVER)).toBeChecked(); expect(screen.getByText("Screen control: on")).toBeInTheDocument();
  });

  it("says in its own card that a change could not be saved, until one is", () => {
    render(<GodModeSection />); settings({ approvals: "voice" });
    const text = "Counts until Crucible restarts. The change could not be saved.";
    choices({ approvalsError: text });
    const card = group().closest(".mt-3") as HTMLElement;
    expect(within(card).getByRole("alert")).toHaveTextContent(text); expect(screen.getAllByRole("alert")).toHaveLength(1);
    settings({ approvalsError: text }); expect(within(card).getByRole("alert")).toHaveTextContent(text);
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

  it("offers pictures switched off, says where they go, and asks for the permission only when on", () => {
    render(<GodModeSection />);
    settings({ provider: { backend: "claude_subscription", model: "claude-sonnet-5-6" }, pictures: "off", picturesAccess: "missing", picturesError: "" });
    const toggle = screen.getByRole("switch", { name: "Let God mode see the window" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText(/Pictures go to claude_subscription · claude-sonnet-5-6\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open Screen Recording settings" })).toBeNull();
    fireEvent.click(toggle);
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeSettingsChange", pictures: "on" });
    expect(toggle).toHaveAttribute("aria-checked", "false"); // it shows what the app says is stored
    settings({ pictures: "on", picturesAccess: "missing" });
    fireEvent.click(screen.getByRole("button", { name: "Open Screen Recording settings" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeOpenPicturesAccess" });
    settings({ pictures: "on", picturesAccess: "granted" });
    expect(screen.queryByRole("button", { name: "Open Screen Recording settings" })).toBeNull();
  });
});
