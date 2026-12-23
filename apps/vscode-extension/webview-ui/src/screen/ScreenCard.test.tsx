import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CardMessage } from "../../../../desktop/src/screen/messages";
import { ScreenApp } from "./ScreenApp";

type Card = NonNullable<CardMessage["card"]>;
const SEND: Card = { id: "c1", kind: "send", title: "Send this message?", approve: "Send", reject: "Don't send", app: "Slack",
  facts: [["App", "Slack"], ["To", "# team"]], content: ["Running late."], rect: null, note: "" };
const DELETE: Card = { ...SEND, kind: "delete", title: "Delete 3 items?", approve: "Delete", reject: "Keep", content: ["One", "Two", "Three"] };

const post = (message: Record<string, unknown>) => act(() => { window.dispatchEvent(new MessageEvent("message", { data: message })); });
const show = (card: Card | null, revision = 1) => post({ type: "screen/card", revision, card, max: { width: 400, height: 480 } });
const visible = (revision = 1) => post({ type: "screen/visible", revision });
const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const button = (name: string) => screen.getByRole("button", { name });
let send: ReturnType<typeof vi.fn>;
const sent = (type: string) => send.mock.calls.map(([message]) => message).filter(message => message.type === type);
/** On screen, and past the moment in which clicks don't count. */
const ready = (card = SEND, revision = 1) => { show(card, revision); visible(revision); pass(600); };

beforeEach(() => { vi.useFakeTimers(); send = vi.fn(); render(<ScreenApp send={send} />); });
afterEach(() => { vi.useRealTimers(); });

describe("ScreenCard", () => {
  it("asks for its content, and says when it is painted and how big it is", () => {
    expect(sent("screen/ready")).toHaveLength(1);
    show(SEND);
    expect(sent("screen/painted")).toHaveLength(0);
    pass(100);
    expect(sent("screen/painted")).toEqual([{ type: "screen/painted", revision: 1, width: expect.any(Number), height: expect.any(Number) }]);
  });

  it("shows what will be sent, as text", () => {
    ready({ ...SEND, content: ["<b>Hi</b> https://x.example\nsecond line"], facts: [["App", "Slack"], ["To", "<img src=x>"]] });
    expect(screen.getByRole("dialog", { name: "Send this message?" })).toBeInTheDocument();
    expect(screen.getByText(/<b>Hi<\/b> https:\/\/x\.example/)).toBeInTheDocument();
    expect(screen.getByText("<img src=x>")).toBeInTheDocument();
    expect(document.querySelector("img, a, b")).toBeNull();
    expect(screen.getByText("Only a click sends it. You can still say “stop”, or use Change…")).toBeInTheDocument();
  });

  it("lists what is deleted, in red, with nothing to change", () => {
    ready(DELETE);
    expect(screen.getAllByRole("listitem").map(item => item.textContent)).toEqual(["One", "Two", "Three"]);
    expect(screen.queryByRole("button", { name: "Change…" })).toBeNull();
    expect(screen.getByText("Only a click approves this. You can still say “stop”.")).toBeInTheDocument();
  });

  it("puts the note above the content", () => {
    ready({ ...SEND, note: "The message changed after you approved, so nothing was sent." });
    const note = screen.getByText(/changed after you approved/), content = screen.getByText("Running late.");
    expect(note.compareDocumentPosition(content) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("a click at 599 ms does nothing and at 600 ms approves", () => {
    show(SEND); visible(); pass(599);
    fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toHaveLength(0);
    pass(1);
    fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toEqual([{ type: "screen/approve", revision: 1 }]);
  });

  it("nothing counts before the window is on screen, however long that takes", () => {
    show(SEND); pass(5_000);
    fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toHaveLength(0);
  });

  it("new content starts the wait again", () => {
    ready();
    show({ ...SEND, content: ["Other"] }, 2); visible(2); pass(599);
    fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toHaveLength(0);
    pass(1); fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toEqual([{ type: "screen/approve", revision: 2 }]);
  });

  it("a double click answers once, and the other button no longer counts", () => {
    ready();
    fireEvent.click(button("Send")); fireEvent.click(button("Send")); fireEvent.click(button("Don't send"));
    expect(sent("screen/approve")).toHaveLength(1); expect(sent("screen/reject")).toHaveLength(0);
    for (const name of ["Send", "Don't send", "Change…"]) expect(button(name)).toBeDisabled();
    // The same card again, after an answer that didn't arrive.
    ready(SEND, 2); fireEvent.click(button("Don't send"));
    expect(sent("screen/reject")).toEqual([{ type: "screen/reject", revision: 2 }]);
  });

  it("no button has the focus, and Return and Space approve nothing", async () => {
    ready();
    expect(document.activeElement).toBe(document.body);
    vi.useRealTimers();
    const user = userEvent.setup();
    await user.keyboard("{Enter} ");
    button("Send").focus();
    await user.keyboard("{Enter} ");
    expect(sent("screen/approve")).toHaveLength(0);
  });

  it("Change… asks what, and sends only that", () => {
    ready(); fireEvent.click(button("Change…"));
    expect(sent("screen/editing")).toEqual([{ type: "screen/editing", revision: 1, open: true }]);
    expect(screen.getByRole("dialog", { name: "What should change?" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    const input = screen.getByRole("textbox", { name: "What to change" });
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute("maxlength", "2000");
    pass(600);
    expect(button("Update")).toBeDisabled();
    fireEvent.change(input, { target: { value: "  say 5:30 " } });
    fireEvent.click(button("Update")); fireEvent.click(button("Update"));
    expect(sent("screen/change")).toEqual([{ type: "screen/change", revision: 1, text: "say 5:30" }]);
    expect(sent("screen/approve")).toHaveLength(0);
  });

  it("Return in the change box sends the change, but not while a word is being composed", () => {
    ready(); fireEvent.click(button("Change…")); pass(600);
    const input = screen.getByRole("textbox", { name: "What to change" });
    fireEvent.change(input, { target: { value: "shorter" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    expect(sent("screen/change")).toHaveLength(0);
    fireEvent.keyDown(input, { key: "Enter" });
    expect(sent("screen/change")).toEqual([{ type: "screen/change", revision: 1, text: "shorter" }]);
  });

  it("Back and Esc return to the card, whose buttons wait again", () => {
    ready(); fireEvent.click(button("Change…")); pass(600);
    fireEvent.click(button("Back"));
    expect(sent("screen/editing").at(-1)).toEqual({ type: "screen/editing", revision: 1, open: false });
    fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toHaveLength(0);
    visible(); pass(600);
    fireEvent.click(button("Change…")); fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" });
    expect(button("Send")).toBeInTheDocument();
  });

  it("2,000 characters scroll in the card, and the buttons stay outside what scrolls", () => {
    ready({ ...SEND, content: ["x".repeat(2_000)] });
    const dialog = screen.getByRole("dialog"), body = dialog.querySelector(".C-body")!;
    expect(dialog.style.maxHeight).toBe("480px");
    expect(body).toContainElement(screen.getByText("x".repeat(2_000)));
    expect(body).not.toContainElement(button("Send"));
  });

  it("the facts scroll by themselves, never the message with them", () => {
    ready({ ...SEND, facts: [["App", "Slack"], ["Field “Subject”", "y".repeat(4_000)]] });
    const facts = document.querySelector(".C-facts")!;
    expect(facts).toContainElement(screen.getByText("y".repeat(4_000)));
    expect(facts).not.toContainElement(screen.getByText("Running late."));
  });

  it("a closed card leaves nothing behind", () => {
    ready(); show(null, 2);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body).not.toHaveTextContent("Running late.");
  });
});
