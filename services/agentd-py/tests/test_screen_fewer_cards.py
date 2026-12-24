"""Steps that only open or show something go without a card, whatever the operator's model calls
them. The cases are from the live test of 24 December 2026, where they made mail unusable."""
from __future__ import annotations

import pytest

from agentd.screen.effects import classify
from agentd.screen.paying import may_pay
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import field_key
from tests.test_screen_effects import _at, _window


def _press(label: str | None, *, role: str = "AXButton", declared: str = "write",
           in_dialog: bool = False, draft: str = "", truncated: bool = False) -> str:
    holder = _at("d", "AXGroup", 0, 0, 500, 500, dialog=in_dialog)
    field = _at("f", "AXTextArea", 0, 600, 300, 40, "Message", draft or None)
    look = _window(holder, field, _at("t", role, 10, 10, 60, 20, label, parent="d"),
                   truncated=truncated)
    typed = {field_key(field): draft} if draft else {}
    return classify({"type": "press", "element_id": "t", "effect": declared}, look, typed)


@pytest.mark.parametrize("label", [
    "Google Account: Ann Lee (ann@example.com), Google membership", "Compose", "New message",
    "Close help bubble", "Settings", "Main menu", "Back", "Search mail", "Cancel"])
def test_opening_and_closing_never_ask_even_when_the_model_says_so(label: str) -> None:
    assert _press(label, declared="outward") == "write"


@pytest.mark.parametrize("label", ["Reply", "Forward", "Comment", "Continue", "OK", "Email",
                                   "Schedule", "Antworten"])
def test_what_mostly_opens_something_asks_when_it_can_do_more(label: str) -> None:
    assert _press(label) == "write"
    assert _press(label, declared="outward") == "outward"
    assert _press(label, draft="hello") == "outward"
    assert _press(label, in_dialog=True) == "outward"


@pytest.mark.parametrize("role", ["AXButton", "AXGroup", "AXImage"])
def test_an_icon_without_a_name_asks_only_when_it_can_do_harm(role: str) -> None:
    assert _press(None, role=role) == "write"
    assert _press(None, role=role, truncated=True) == "write"
    assert _press(None, role=role, declared="outward") == "outward"
    assert _press(None, role=role, draft="hello") == "outward"
    assert _press(None, role=role, in_dialog=True) == "outward"


@pytest.mark.parametrize(("label", "effect"), [
    ("Send", "outward"), ("Post", "outward"), ("Share", "outward"), ("Invite", "outward"),
    ("Accept", "outward"), ("Decline", "outward"), ("Submit", "outward"), ("Call", "outward"),
    ("Join", "outward"), ("Allow", "outward"), ("Sign out", "outward"), ("Confirm", "outward"),
    ("Delete", "destructive"), ("Pay", "destructive"), ("Unsubscribe", "destructive"),
    ("Delete account", "destructive"), ("Send to account", "outward")])
def test_what_has_a_consequence_still_asks(label: str, effect: str) -> None:
    assert _press(label, declared="read") == effect


def _bar(text: str) -> tuple[Observation, Element]:
    bar = _at("b", "AXTextField", 100, 5, 500, 25, "Address and search bar", text, parent="tools")
    look = _window(_at("tools", "AXToolbar", 0, 0, 1000, 40), bar,
                   _at("web", "AXWebArea", 0, 40, 1000, 900, "Inbox"))
    return look.model_copy(update={"focused": "b"}), bar


@pytest.mark.parametrize("text", [
    "mail.google.com", "https://mail.google.com/mail/u/0/#inbox", "calendar.google.com/calendar/r",
    "weather in Pune tomorrow", "https://www.google.com/search?q=flights+to+goa", "github.com/a/b",
    "https://example.com/list?page=2", "localhost:3000"])
def test_opening_a_page_goes_without_a_card(text: str) -> None:
    look, _ = _bar(text)
    assert classify({"type": "key", "keys": "return", "effect": "outward"}, look, {}) == "write"


@pytest.mark.parametrize("text", [
    "https://example.com/?note=the+whole+text+of+a+private+mail", "https://ann:secret@example.com",
    "mailto:ann@example.com", "javascript:alert(1)", "file:///etc/hosts",
    "https://example.com/#" + "a" * 80, "https://example.com/" + "a" * 200,
    "https://example.com/?q=hello&to=ann@example.com&body=something+long+here"])
def test_an_address_that_can_carry_something_out_asks(text: str) -> None:
    look, _ = _bar(text)
    assert classify({"type": "key", "keys": "return", "effect": "write"}, look, {}) == "outward"


@pytest.mark.parametrize("declared", ["write", "destructive"])
def test_an_address_or_a_search_is_no_text_to_lose(declared: str) -> None:
    look, _ = _bar("https://example.com/what-was-open")
    step = {"type": "type", "text": "mail.google.com", "replace": True, "effect": declared}
    assert classify({**step, "element_id": "b"}, look, {}) == "write"
    search = _window(_at("s", "AXSearchField", 0, 0, 200, 20, "Search", "old words"))
    assert classify({**step, "element_id": "s"}, search, {}) == "write"


def test_replacing_what_the_user_wrote_still_asks() -> None:
    look = _window(_at("f", "AXTextArea", 0, 0, 200, 90, "Body", "The user's own text"))
    assert classify({"type": "type", "element_id": "f", "text": "x", "replace": True,
                     "effect": "write"}, look, {}) == "destructive"


@pytest.mark.parametrize(("role", "label", "effect"), [
    ("AXComboBox", "Search or jump to", "write"), ("AXComboBox", "To recipients", "write"),
    ("AXTextField", "Event title", "write"), ("AXTextField", "Type a message", "outward"),
    ("AXComboBox", "Write a comment", "outward"), ("AXTextField", None, "outward"),
    ("AXTextArea", "Body", "outward")])
def test_return_in_a_field_of_one_line(role: str, label: str | None, effect: str) -> None:
    look = _window(_at("f", role, 0, 0, 200, 20, label, "x")).model_copy(update={"focused": "f"})
    assert classify({"type": "key", "keys": "return", "effect": "write"}, look, {}) == effect


def test_return_asks_when_a_message_waits_in_another_field() -> None:
    body = _at("m", "AXTextArea", 0, 50, 200, 90, "Message", "hello")
    look = _window(_at("f", "AXComboBox", 0, 0, 200, 20, "To recipients", "Ann"), body)
    look = look.model_copy(update={"focused": "f"})
    # Only plain Return: it takes a name from the list.
    assert classify({"type": "key", "keys": "return", "effect": "write"}, look,
                    {field_key(body): "hello"}) == "write"
    assert classify({"type": "key", "keys": "cmd+return", "effect": "write"}, look,
                    {field_key(body): "hello"}) == "outward"


def test_a_suggested_person_is_no_risk_whatever_the_model_says() -> None:
    assert _press("Ann Lee ann@example.com", declared="outward") == "write"
    assert _press("Ann Lee ann@example.com", declared="outward", in_dialog=True) == "write"


@pytest.mark.parametrize("role", ["AXRow", "AXCell", "AXGroup", "AXStaticText", "AXRadioButton",
                                  "AXPopUpButton"])
def test_choosing_an_entry_is_no_risk_whatever_the_model_says(role: str) -> None:
    look = _window(_at("t", role, 0, 0, 300, 40),
                   _at("s", "AXStaticText", 100, 5, 100, 30, value="Ann Lee", parent="t"))
    step = {"type": "press", "element_id": "t", "effect": "outward"}
    assert classify(step, look, {}) == "write"
    sends = _window(_at("t", role, 0, 0, 300, 40),
                    _at("s", "AXStaticText", 100, 5, 100, 30, value="Send", parent="t"))
    assert classify({**step, "effect": "read"}, sends, {}) == "outward"


def test_a_window_for_writing_is_no_question_even_when_the_page_calls_it_a_dialog() -> None:
    new = _at("d", "AXGroup", 0, 0, 500, 500, "New Message", dialog=True)
    body = _at("b", "AXTextArea", 0, 100, 400, 200, "Message Body", parent="d")
    look = _window(new, body, _at("t", "AXButton", 10, 10, 60, 20, None, parent="d"))
    assert classify({"type": "press", "element_id": "t", "effect": "write"}, look, {}) == "write"


def test_choosing_from_the_suggestions_for_a_recipient_goes_without_a_card() -> None:
    to = _at("to", "AXComboBox", 0, 0, 300, 20, "To recipients", "ann")
    offer = _at("t", "AXButton", 0, 30, 300, 20, "Ann Lee ann@example.com")
    step = {"type": "press", "element_id": "t", "effect": "write"}
    look, typed = _window(to, offer), {field_key(to): "ann"}
    assert classify(step, look, typed) == "write"
    # With the message typed too, an unknown button can be "Send" in any language.
    body = _at("b", "AXTextArea", 0, 60, 300, 90, "Message Body", "hello")
    written = {**typed, field_key(body): "hello"}
    assert classify(step, _window(to, offer, body), written) == "write"
    for label, effect in (("Skicka", "outward"), ("Send to ann@example.com", "outward")):
        other = offer.model_copy(update={"label": label})
        assert classify(step, _window(to, other, body), written) == effect


@pytest.mark.parametrize(("role", "label", "effect"), [
    ("AXComboBox", "To recipients", "write"), ("AXTextField", "Subject", "write"),
    ("AXTextField", None, "destructive"), ("AXTextField", "Message", "destructive"),
    ("AXTextArea", "Notes", "destructive")])
def test_only_a_longer_text_is_a_loss(role: str, label: str | None, effect: str) -> None:
    look = _window(_at("f", role, 0, 0, 200, 20, label, "what was there"))
    assert classify({"type": "type", "element_id": "f", "text": "x", "replace": True,
                     "effect": "destructive" if effect == "destructive" else "write"},
                    look, {}) == effect


def test_what_lies_below_a_menu_is_not_pressed_with_it() -> None:
    mail = _at("m", "AXLink", 0, 0, 800, 40, "Pay now: your bill of $20 is due")
    entry = _at("t", "AXStaticText", 100, 5, 200, 30, value="Ann Lee ann@example.com")
    step = {"type": "press", "element_id": "t", "effect": "outward"}
    below, above = _window(mail, entry), _window(entry, mail)
    assert classify(step, below, {}) == "write" and not may_pay(step, below, {})
    assert may_pay(step, above, {})  # there it lies on top


@pytest.mark.parametrize(("role", "height", "effect"), [
    ("AXList", 36, "write"), ("AXRow", 36, "write"), ("AXList", 600, "outward"),
    ("AXGroup", 36, "outward")])
@pytest.mark.parametrize("declared", ["write", "outward"])
def test_return_in_a_line_of_a_table_adds_an_entry(
        role: str, height: int, effect: str, declared: str) -> None:
    """A new item in Monday is a list one line high, with a field that has no name."""
    line = _at("line", role, 0, 0, 800, height)
    field = _at("f", "AXTextField", 50, 5, 300, 24, None, "Buy soil").model_copy(
        update={"parent": "line"})
    look = _window(line, field).model_copy(update={"focused": "f"})
    typed = {field_key(field): "Buy soil"}
    assert classify({"type": "key", "keys": "return", "effect": declared}, look, typed) == effect
