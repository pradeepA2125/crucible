import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CardMessage } from "../../../../desktop/src/screen/messages";
import { ScreenApp } from "./ScreenApp";

type Card = NonNullable<CardMessage["card"]>;
const SEND: Card = { id: "c1", kind: "send", title: "Send this message?", approve: "Send", reject: "Don't send", app: "Slack",
  facts: [["App", "Slack"], ["To", "# team"]], content: ["Running late."], rect: null, note: "", needs_click: false };
const REPLACE: Card = { ...SEND, kind: "replace", title: "Replace this text?", approve: "Replace", reject: "Keep", content: ["Lunch at one?"] };
const DELETE: Card = { ...SEND, kind: "delete", title: "Delete 3 items?", approve: "Delete", reject: "Keep", content: ["One", "Two", "Three"] };

const post = (message: Record<string, unknown>) => act(() => { window.dispatchEvent(new MessageEvent("message", { data: message })); });
const show = (card: Card | null, revision = 1, more: Partial<CardMessage> = {}) =>
  post({ type: "screen/card", revision, card, max: { width: 400, height: 480 }, countdown: null, voice: false, isHoldToTalk: false, isListening: true, hasMissed: false, approveInMs: 0, ...more });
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

  it("quotes the text that is replaced, in red, and never says delete", () => {
    ready(REPLACE);
    expect(screen.getByRole("dialog", { name: "Replace this text?" })).toBeInTheDocument();
    expect(screen.queryAllByRole("listitem")).toHaveLength(0); expect(screen.getByText("Lunch at one?")).toBeInTheDocument();
    expect(button("Replace").className).toContain("C-delete"); expect(button("Keep")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change…" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/delet/i);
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

describe("ScreenCard, approved by voice", () => {
  const SHARE: Card = { ...SEND, kind: "share", title: "Share this?", approve: "Share", reject: "Don't share" };
  const OTHER: Card = { ...SEND, kind: "other", title: "Press “Next”?", approve: "Press it", reject: "Don't" };
  const count = (card = SEND, revision = 2, phrase = "go for it") => show(card, revision, { voice: true, countdown: { left: 3, phrase, doing: { send: "Sending", delete: "Deleting", replace: "Replacing", share: "Sharing", other: "Going on", buy: "" }[card.kind] } });
  const tick = (left: number, revision = 2) => post({ type: "screen/countdown", revision, left });
  const names = () => screen.getAllByRole("button").map(item => item.getAttribute("aria-label") ?? item.textContent);

  it("Cancel takes the place of the approving button, Don't send keeps its own, and Send now comes last", () => {
    ready(); const actions = document.querySelector(".C-actions")!.children;
    expect(actions[0]).toBe(button("Send"));
    count();
    const now = document.querySelector(".C-actions")!.children;
    expect([...now]).toEqual([button("Cancel"), button("Don't send"), button("Send now")]);
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull(); expect(screen.queryByRole("button", { name: "Change…" })).toBeNull();
    // As wide as the button it replaces, so that it is under the pointer wherever that is.
    expect(now[0]!.querySelector("[data-was]")).toHaveTextContent("Send");
    expect(screen.getByText("Running late.")).toBeInTheDocument(); expect(screen.getByText("# team")).toBeInTheDocument();
    expect(screen.getByText("Heard “go for it”. Say “stop” or click Cancel if that wasn’t you.")).toBeInTheDocument();
  });

  it.each([[SEND, "Sending in 3", "Send now"], [DELETE, "Deleting in 3", "Delete now"], [REPLACE, "Replacing in 3", "Replace now"], [SHARE, "Sharing in 3", "Share now"], [OTHER, "Going on in 3", "Go on now"]])(
    "%#: says what is about to happen", (card, title, now) => {
      count(card);
      expect(screen.getByRole("dialog", { name: `${title}…` })).toBeInTheDocument(); expect(button(now)).toBeInTheDocument();
      expect(names()).toHaveLength(3);
    });

  it("still says what it is about where the facts and the quote don't", () => {
    count({ ...OTHER, content: [] }); expect(screen.getByText("Press “Next”?")).toBeVisible();
    expect(screen.getByText("Press “Next”?").closest("[aria-hidden]")).toBeNull();
    count({ ...SHARE, content: [] }, 3); expect(screen.getByText("Share this?")).toBeVisible();
    count(OTHER, 4); expect(screen.getByText("Press “Next”?")).toBeVisible();
  });

  it.each([700, 1_500, 1_999])("after a countdown Send is disabled: a click after %i ms was meant for Cancel", ms => {
    count(); visible(2); pass(1_500);
    show(SEND, 3, { voice: true, approveInMs: 2_000 }); expect(button("Send")).toBeDisabled(); pass(100); visible(3); pass(ms);
    expect(button("Send")).toBeDisabled(); fireEvent.click(button("Send")); expect(sent("screen/approve")).toHaveLength(0);
    expect(button("Don't send")).toBeEnabled(); expect(button("Change…")).toBeEnabled();
    fireEvent.click(button("Don't send")); expect(sent("screen/reject")).toHaveLength(1);
  });
  it("and sends again from 2 s on, also when Change… was opened and closed meanwhile", () => {
    show(SEND, 3, { approveInMs: 2_000 }); visible(3); pass(700);
    fireEvent.click(button("Change…")); pass(600); fireEvent.click(button("Back")); visible(3);
    pass(600); expect(button("Send")).toBeDisabled(); pass(101); expect(button("Send")).toBeEnabled();
    fireEvent.click(button("Send")); expect(sent("screen/approve")).toHaveLength(1);
  });

  it("a tick changes the number and nothing else: no new paint, no new buttons", () => {
    count(); pass(100); const paints = sent("screen/painted").length, cancel = button("Cancel");
    expect(document.querySelector(".C-left")).toHaveTextContent("3");
    tick(2); pass(100); expect(document.querySelector(".C-left")).toHaveTextContent("2");
    tick(1, 1); expect(document.querySelector(".C-left")).toHaveTextContent("2"); // for a card that is gone
    expect(sent("screen/painted")).toHaveLength(paints); expect(button("Cancel")).toBe(cancel);
  });

  it("Cancel and Don't send never wait", () => {
    count();
    fireEvent.click(button("Cancel")); expect(sent("screen/cancelCountdown")).toEqual([{ type: "screen/cancelCountdown", revision: 2 }]);
    fireEvent.click(button("Don't send")); expect(sent("screen/reject")).toEqual([{ type: "screen/reject", revision: 2 }]);
  });

  it("Send now waits 600 ms, a tick doesn't start the wait again, and it counts once", () => {
    count(); visible(2); pass(400); tick(2); pass(199);
    fireEvent.click(button("Send now")); expect(sent("screen/approveNow")).toHaveLength(0);
    pass(1); fireEvent.click(button("Send now")); fireEvent.click(button("Send now"));
    expect(sent("screen/approveNow")).toEqual([{ type: "screen/approveNow", revision: 2 }]); expect(sent("screen/approve")).toHaveLength(0);
  });

  it("after Cancel, a second click there does not send", () => {
    count(); visible(2); pass(1_000); fireEvent.click(button("Cancel"));
    show(SEND, 3, { voice: true }); visible(3); pass(599); fireEvent.click(button("Send"));
    expect(sent("screen/approve")).toHaveLength(0);
  });

  it("the hint names the key while it has to be held, a countdown's stop too", () => {
    const hold = { isHoldToTalk: true };
    show(SEND, 1, { voice: true, ...hold }); expect(screen.getByText("Click, or hold ⌥ and say yes or no.")).toBeInTheDocument();
    show(DELETE, 2, { voice: true, ...hold }); expect(screen.getByText("Click, or hold ⌥ and say yes or no.")).toBeInTheDocument();
    show(SEND, 3, hold); expect(screen.getByText("Only a click sends it. You can still hold ⌥ and say “stop”, or use Change…")).toBeInTheDocument();
    show(DELETE, 4, hold); expect(screen.getByText("Only a click approves this. You can still hold ⌥ and say “stop”.")).toBeInTheDocument();
    show(SEND, 5, { voice: true, ...hold, countdown: { left: 3, phrase: "send it", doing: "Sending" } });
    expect(screen.getByText("Heard “send it”. Hold ⌥ and say “stop”, or click Cancel, if that wasn’t you.")).toBeInTheDocument();
  });

  it("the hint offers no word while nobody listens", () => {
    for (const [index, isHoldToTalk] of [false, true].entries()) {
      show(SEND, 1 + index * 3, { isListening: false, isHoldToTalk }); expect(screen.getByText("Only a click sends it, or use Change…")).toBeInTheDocument();
      show(DELETE, 2 + index * 3, { isListening: false, isHoldToTalk }); expect(screen.getByText("Only a click approves this.")).toBeInTheDocument();
      show({ ...SEND, kind: "buy", needs_click: true, title: "Pay for this?", approve: "Pay" }, 3 + index * 3, { isListening: false, isHoldToTalk }); expect(screen.getByText("Only a click approves this.")).toBeInTheDocument();
    }
  });

  it("the hint names voice only when it is on, and never on a card that buys", () => {
    show(SEND, 1, { voice: true });
    expect(screen.getByText("Click, or say yes or no.")).toBeInTheDocument();
    show(SEND, 11, { voice: true, hasMissed: true }); expect(screen.getByText("I didn’t catch that. Click, or say it again.")).toBeInTheDocument();
    show(SEND, 12, { hasMissed: true, isHoldToTalk: true }); expect(screen.getByText("I didn’t catch that. Click, or hold ⌥ and say it again.")).toBeInTheDocument();
    show(SEND, 13, { hasMissed: true, isListening: false }); expect(screen.getByText("Only a click sends it, or use Change…")).toBeInTheDocument();
    show(DELETE, 2, { voice: true }); expect(screen.getByText("Click, or say yes or no.")).toBeInTheDocument();
    show({ ...SEND, kind: "buy", needs_click: true, title: "Pay for this?", approve: "Pay" }, 3, { voice: true });
    expect(screen.getByText("Only a click approves this. You can still say “stop”.")).toBeInTheDocument();
    show({ ...DELETE, kind: "other", needs_click: true }, 31, { voice: true });
    expect(screen.getByText("Only a click approves this. You can still say “stop”.")).toBeInTheDocument();
    show({ ...SEND, needs_click: true }, 32, { voice: true });
    expect(screen.getByText("Only a click sends it. You can still say “stop”, or use Change…")).toBeInTheDocument();
    show(SEND, 4); expect(document.querySelector(".C-hint")).toHaveTextContent(/^Only a click sends it/);
  });
});
