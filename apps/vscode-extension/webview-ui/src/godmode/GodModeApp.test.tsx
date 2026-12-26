import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GodModeState, ProjectFeed } from "../../../../desktop/src/god-mode-protocol";
import { GodModeApp } from "./GodModeApp";

const PROJECT = "a".repeat(64);
const FEED: ProjectFeed = { id: PROJECT, name: "crucible", paused: false, readOnly: "", threads: [{
  threadId: "t1", title: "Voice latency fix", turnActive: false, pendingGates: 0, gateKinds: [], turnStartedAt: null, doing: "",
  lastTurn: { outcome: "completed", endedAt: "2026-11-15T09:00:00Z", turnKind: "user" }, updatedAt: "2026-11-15T09:00:00Z", driven: false }] };
const state = (patch: Partial<GodModeState> = {}): GodModeState & { type: string } => ({ type: "godMode/state", mode: "stage",
  driverThreadId: "driver-1", unavailable: "", projects: [FEED], discussed: null, notice: "", busy: false, step: "", screenTask: false, announcements: true, microphone: "open", ...patch });
const receive = (data: unknown) => act(() => { window.dispatchEvent(new MessageEvent("message", { data })); });

beforeEach(() => {
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];
  window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
});

describe("GodModeApp", () => {
  it("says it is ready and asks for the earlier exchange", () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    expect(send).toHaveBeenCalledWith({ type: "godMode/ready" });
    expect(send).toHaveBeenCalledWith({ type: "godMode/history", before: null });
  });

  it("draws the stage or the bar as the main process says", () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state());
    expect(screen.getByText("Esc to leave")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "crucible, Done" })).toBeInTheDocument();
    receive(state({ mode: "bar" }));
    expect(screen.queryByText("Esc to leave")).toBeNull();
    expect(screen.getByRole("button", { name: "Show God mode" })).toBeInTheDocument();
  });

  it("Escape leaves, a tile opens its project, and the bar expands", () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state());
    fireEvent.click(screen.getByRole("button", { name: "crucible, Done" }));
    expect(send).toHaveBeenCalledWith({ type: "godMode/openTile", projectId: PROJECT });
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(send).toHaveBeenCalledWith({ type: "godMode/leave" });
    receive(state({ mode: "bar" }));
    fireEvent.click(screen.getByRole("button", { name: "Show God mode" }));
    expect(send).toHaveBeenCalledWith({ type: "godMode/expand" });
  });

  it("with no projects the stage offers the folder picker", () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state({ projects: [] }));
    fireEvent.click(screen.getByRole("button", { name: "Open project" }));
    expect(send).toHaveBeenCalledWith({ type: "godMode/openProjectPicker" });
  });

  it("without a voice session, typed words go to the main process and its refusal is shown", async () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state());
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "what is running?" } });
    fireEvent.keyDown(field, { key: "Enter" });
    const typed = send.mock.calls.map(call => call[0]).find(message => message.type === "godMode/type");
    expect(typed).toMatchObject({ text: "what is running?" });
    await receive({ type: "godMode/typed", requestId: typed.requestId, ok: false, error: "God mode's provider is not set up." });
    expect(await screen.findByRole("alert")).toHaveTextContent("God mode's provider is not set up.");
    expect(field).toHaveValue("what is running?");
  });

  it("a typed request shows On it. at once", async () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state());
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "what is running?" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    receive({ type: "godMode/history", page: "live", messages: [{ id: "u1", role: "user", text: "what is running?" }] });
    expect(screen.getByTestId("stage-who")).toHaveTextContent("Crucible");
    expect(screen.getByTestId("stage-line")).toHaveTextContent("On it.");
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("You: what is running?");
    receive({ type: "godMode/history", page: "live", messages: [{ id: "a1", role: "agent", text: "Nothing is running." }] });
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Nothing is running.");
  });

  it("a typed request that only started a screen task keeps On it. until the result", async () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state({ screenTask: true }));
    receive({ type: "godMode/history", page: "live", messages: [{ id: "u1", role: "user", text: "open Slack" }] });
    expect(screen.getByTestId("stage-line")).toHaveTextContent("On it.");
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("You: open Slack");
    receive(state());
    receive({ type: "godMode/history", page: "live", messages: [{ id: "a1", role: "agent", text: "Slack is open." }] });
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Slack is open.");
    receive(state({ screenTask: true })); // answered since: nothing to acknowledge
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Slack is open.");
  });

  it("the Stage shows the driver's step", () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state({ busy: true, step: "Reading a chat in atlas…" }));
    expect(screen.getByTestId("stage-step")).toHaveTextContent("Reading a chat in atlas…");
    receive(state({ busy: false, step: "" }));
    expect(screen.queryByTestId("stage-step")).toBeNull();
  });

  it("shows the exchange with the driver: the newest two lines large, the rest above", () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state());
    receive({ type: "godMode/history", page: "newest", nextBefore: null, messages: [
      { id: "1", role: "user", text: "hello" }, { id: "2", role: "agent", text: "Hi. Nothing is running." },
      { id: "3", role: "user", text: "what is crucible doing?" }, { id: "4", role: "agent", text: "crucible finished the voice latency fix." }] });
    expect(screen.getByTestId("stage-who")).toHaveTextContent("Crucible");
    expect(screen.getByTestId("stage-line")).toHaveTextContent("crucible finished the voice latency fix.");
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("You: what is crucible doing?");
    // The rest is folded behind a button until asked for.
    expect(screen.queryAllByTestId("stage-history-line")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Show earlier conversation" }));
    expect(screen.getAllByTestId("stage-history-line").map(line => line.textContent)).toEqual(["You: hello", "Crucible: Hi. Nothing is running."]);
    expect(screen.getByRole("button", { name: "crucible, Done" })).toHaveClass("is-discussed");
  });

  it("a streamed reply replaces its own line instead of adding one", () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state());
    receive({ type: "godMode/history", page: "live", messages: [{ id: "1", role: "user", text: "status" }, { id: "2", role: "agent", text: "Nothing" }] });
    receive({ type: "godMode/history", page: "live", messages: [{ id: "2", role: "agent", text: "Nothing is running." }] });
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Nothing is running.");
    expect(screen.queryAllByTestId("stage-history-line")).toHaveLength(0);
  });

  it("says why god mode cannot answer yet", () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state({ unavailable: "God mode is starting." }));
    expect(screen.getByTestId("stage-notice")).toHaveTextContent("God mode is starting.");
  });

  it("a typed exchange does not stop the earlier exchange from loading", () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state());
    receive({ type: "godMode/history", page: "newest", nextBefore: 4, messages: [{ id: "m5", role: "user", text: "status" }, { id: "m6", role: "agent", text: "Idle." }] });
    receive({ type: "godMode/history", page: "live", messages: [{ id: "typed-r1-you", role: "user", text: "and now?" }] });
    fireEvent.click(screen.getByRole("button", { name: "Show earlier conversation" }));
    const transcript = screen.getByTestId("stage-transcript");
    fireEvent.scroll(transcript, { target: { scrollTop: 0 } });
    expect(send).toHaveBeenCalledWith({ type: "godMode/history", before: 4 });
    // An empty answer to that request frees the next one.
    receive({ type: "godMode/history", page: "older", messages: [], nextBefore: 4 });
    send.mockClear();
    fireEvent.scroll(transcript, { target: { scrollTop: 0 } });
    expect(send).toHaveBeenCalledWith({ type: "godMode/history", before: 4 });
  });

  it("shows no empty-projects prompt before the projects were read, and Esc still leaves", () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state({ projects: null, unavailable: "God mode is starting." }));
    expect(screen.queryByText("Open a project to get started")).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(send).toHaveBeenCalledWith({ type: "godMode/leave" });
    receive(state({ projects: [] }));
    expect(screen.getByText("Open a project to get started")).toBeInTheDocument();
  });

  it("reports quiet, then not quiet while a typed request waits, then quiet again", async () => {
    const send = vi.fn();
    render(<GodModeApp send={send} />);
    receive(state());
    const quiet = () => send.mock.calls.map(call => call[0]).filter(message => message.type === "godMode/quiet").map(message => message.quiet);
    expect(quiet()).toEqual([true]);
    fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "status" } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(quiet()).toEqual([true, false]);
    const typed = send.mock.calls.map(call => call[0]).find(message => message.type === "godMode/type");
    await receive({ type: "godMode/typed", requestId: typed.requestId, ok: true });
    expect(quiet()).toEqual([true, false, true]);
  });

  it("the pill says Updates off when announcements are off", () => {
    render(<GodModeApp send={vi.fn()} />);
    receive(state({ announcements: false }));
    expect(screen.getByText("Updates off")).toBeInTheDocument();
    receive(state({ announcements: true }));
    expect(screen.queryByText("Updates off")).toBeNull();
  });
});
