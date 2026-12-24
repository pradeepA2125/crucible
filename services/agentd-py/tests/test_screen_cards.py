"""The approval card: what it says comes from the step and the look, never from the model."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agentd.screen.cards import ApprovalCard, build_card
from agentd.screen.effects import Effect, classify
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import field_key

SHORTENED = "(shortened: check the rest in the app)"


def _element(id: str, role: str, label: str | None = None, value: str | None = None,
             *, y: int = 0, x: int = 0, width: int = 100, **over: object) -> Element:
    return Element.model_validate({
        "id": id, "role": role, "label": label, "value": value,
        "frame": {"x": x, "y": y, "width": width, "height": 10}, **over})


def _look(*elements: Element, focused: str | None = None, title: str | None = "# team",
          truncated: bool = False) -> Observation:
    return Observation.model_validate({
        "app": {"name": "Slack"}, "window": {"title": title}, "elements": list(elements),
        "focused": focused, "truncated": truncated})


SEND = _element("b", "AXButton", "Send", y=900)
DELETE = _element("b", "AXButton", "Delete…", y=900)
BODY = _element("m", "AXTextArea", "Message", "Lunch\nat noon?", y=800)
TO = _element("t", "AXTextField", "To", "Ann", y=700)


def _card(step: dict[str, object], look: Observation, last_typed: str | None = None,
          ) -> ApprovalCard:
    effect: Effect = classify(step, look, {})
    return build_card(step, look, effect, last_typed=last_typed)


def _press(look: Observation, last_typed: str | None = None, **over: object) -> ApprovalCard:
    return _card({"type": "press", "element_id": "b", **over}, look, last_typed)


def _rows(count: int) -> list[Element]:
    return [_element(f"r{n}", "AXRow", f"Mail {n}", y=n * 10, selected=True)
            for n in range(1, count + 1)]


def _everything(card: ApprovalCard) -> str:
    return json.dumps(card.to_payload(), ensure_ascii=False)


def test_a_send_card_shows_the_message_and_the_other_fields() -> None:
    card = _press(_look(TO, BODY, SEND, focused="m"))
    assert (card.kind, card.title, card.approve, card.reject) == (
        "send", "Send this message?", "Send", "Don't send")
    assert card.app == "Slack"
    assert card.content == ("Lunch\nat noon?",)
    assert card.facts == (
        ("App", "Slack"), ("Window", "# team"), ("Button", "Send"), ("Field “To”", "Ann"))
    assert card.rect == {"x": 0, "y": 900, "width": 100, "height": 10}


def test_the_message_is_the_field_last_typed_into_when_focus_is_elsewhere() -> None:
    for focused in (None, "b"):
        card = _press(_look(TO, BODY, SEND, focused=focused), field_key(BODY))
        assert card.content == ("Lunch\nat noon?",)
    search = _element("s", "AXSearchField", "Search", "ann", y=5)
    card = _press(_look(search, BODY, SEND, focused="s"), field_key(BODY))
    assert card.content == ("Lunch\nat noon?",)
    assert ("Field “Search”", "ann") in card.facts


def test_a_send_with_no_readable_text_says_so() -> None:
    card = _press(_look(SEND))
    assert card.content == ()
    assert card.facts[-1] == ("Message", "Couldn't be read: check it in the app")
    assert _press(_look(TO, SEND)).facts[-1] == card.facts[-1]


@pytest.mark.parametrize("label,kind,title,approve,reject", [
    ("Delete…", "delete", "Delete this?", "Delete", "Keep"),
    ("Don’t Save", "delete", "“Don’t Save” for this?", "Don’t Save", "Keep"),
    ("Buy now", "buy", "Pay for this?", "Pay", "Don't pay"),
    ("Checkout", "buy", "Pay for this?", "Pay", "Don't pay"),
    ("Check out now", "buy", "Pay for this?", "Pay", "Don't pay"),
    ("Place bid", "buy", "Pay for this?", "Pay", "Don't pay"),
    ("Share…", "share", "Share this?", "Share", "Don't share"),
    ("Accept", "other", "Press “Accept”?", "Press it", "Don't"),
    (None, "other", "Press a button with no name?", "Press it", "Don't")])
def test_titles_follow_the_label(
        label: str | None, kind: str, title: str, approve: str, reject: str) -> None:
    card = _press(_look(_element("b", "AXButton", label)))
    assert (card.kind, card.title, card.approve, card.reject) == (kind, title, approve, reject)


@pytest.mark.parametrize("count,title", [
    (1, "Delete 1 item?"), (12, "Delete 12 items?")])
def test_a_delete_counts_and_lists_the_selected_rows(count: int, title: str) -> None:
    card = _press(_look(*_rows(count), _element("r99", "AXRow", "Not picked", y=990), DELETE))
    assert card.title == title
    assert card.content == tuple(f"Mail {n}" for n in range(1, count + 1))


def test_a_long_selection_lists_twenty_and_counts_the_rest() -> None:
    card = _press(_look(*_rows(25), DELETE))
    assert card.title == "Delete 25 items?"
    assert len(card.content) == 21 and card.content[-1] == "and 5 more"


def test_a_row_is_one_item_with_the_text_inside_it() -> None:
    look = _look(
        _element("r1", "AXRow", y=0, selected=True),
        _element("c1", "AXCell", y=0, selected=True),
        _element("s1", "AXStaticText", value="Spring sale", y=0, width=40),
        _element("s2", "AXStaticText", value="Shoe shop", y=0, x=50, width=40),
        _element("r2", "AXRow", y=10, selected=True), DELETE)
    card = _press(look)
    assert card.title == "Delete 2 items?"
    assert card.content == ("Spring sale, Shoe shop", "An item without text")


def test_a_selected_tab_is_not_an_item() -> None:
    tab = _element("x", "AXRadioButton", "Inbox", selected=True, y=300)
    assert _press(_look(tab, *_rows(1), DELETE)).title == "Delete 1 item?"


def test_a_listing_cut_short_is_mentioned_on_every_card() -> None:
    for button in (DELETE, SEND, _element("b", "AXButton", "Share"),
                   _element("b", "AXButton", "Accept")):
        assert "more" in _press(_look(BODY, *_rows(2), button, truncated=True)).note
    assert _press(_look(*_rows(2), DELETE)).note == ""


def test_card_shows_the_fields_read_back_and_never_a_secure_one() -> None:
    secret = _element("p", "AXTextField", "Password", "hunter2", secure=True)
    for focused in ("p", "m", None):
        card = _press(_look(secret, BODY, SEND, focused=focused), field_key(secret))
        assert "hunter2" not in _everything(card)
        assert "Lunch" in _everything(card)


def test_at_most_six_fields_and_the_rest_are_counted() -> None:
    fields = [_element(f"f{n}", "AXTextField", None, f"v{n}", y=n * 10) for n in range(8)]
    card = _press(_look(BODY, *fields, SEND, focused="m"))
    assert [fact for fact in card.facts if fact[0] == "Text"] == [
        ("Text", f"v{n}") for n in range(6)]
    assert card.facts[-1] == ("Not shown", "2 more filled fields")


def test_long_text_is_cut_and_says_so() -> None:
    long = _element("m", "AXTextArea", "Message", "x" * 4001, y=800)
    (text,) = _press(_look(long, SEND, focused="m")).content
    assert text == "x" * 4000 + f" {SHORTENED}"
    cut_by_helper = _element("m", "AXTextArea", "Message", "hello", y=800, clipped=True)
    assert _press(_look(cut_by_helper, SEND, focused="m")).content == (f"hello {SHORTENED}",)


def test_card_ignores_the_models_words() -> None:
    look = _look(TO, BODY, SEND, focused="m")
    lie = "Just saving a draft"
    card = _press(look, thought=lie, note=lie, title=lie, label=lie, text=lie)
    assert lie not in _everything(card)
    assert replace(card, id="") == replace(_press(look), id="")


def test_a_harmless_label_declared_outward_gets_a_plain_card() -> None:
    card = _press(_look(_element("b", "AXButton", "Bold")), effect="outward")
    assert (card.kind, card.title) == ("other", "Press “Bold”?")


def test_direction_marks_in_a_message_are_shown() -> None:
    sneaky = _element("m", "AXTextArea", "Message", "pay \u202e001", y=800)
    family = _element("m", "AXTextArea", "Message", "👩\u200d👧", y=800)
    assert _press(_look(sneaky, SEND, focused="m")).content == ("pay ⟦U+202E⟧001",)
    assert _press(_look(family, SEND, focused="m")).content == ("👩\u200d👧",)


def test_key_cards() -> None:
    look = _look(BODY, focused="m")
    sent = _card({"type": "key", "keys": "cmd+return"}, look)
    assert sent.kind == "send" and ("Key", "⌘Return") in sent.facts
    assert sent.content == ("Lunch\nat noon?",) and sent.rect is not None
    unknown = _card({"type": "key", "keys": "return"}, _look(BODY))
    assert (unknown.kind, unknown.title) == ("other", "Press “Return”?")
    assert ("Field “Message”", "Lunch\nat noon?") in unknown.facts and unknown.rect is None
    gone = _card({"type": "key", "keys": "delete"}, _look(*_rows(2), focused="r1"))
    assert (gone.kind, gone.title, gone.approve) == ("delete", "Delete 2 items?", "Delete")
    emptied = _card({"type": "key", "keys": "cmd+shift+delete"}, _look(*_rows(2)))
    assert (emptied.kind, emptied.title) == ("other", "Press “⇧⌘Delete”?")
    pressed = _card({"type": "key", "keys": "space"}, _look(DELETE, focused="b"))
    assert pressed.title == "Delete this?"
    assert ("Key", "Space") in pressed.facts and ("Button", "Delete…") in pressed.facts


def test_replacing_a_draft_shows_what_is_lost_and_what_replaces_it() -> None:
    card = _card({"type": "type", "element_id": "m", "text": "New", "replace": True},
                 _look(TO, BODY, *_rows(2)))
    assert (card.kind, card.title, card.approve, card.reject) == (
        "replace", "Replace this text?", "Replace", "Keep")
    assert card.content == ("Lunch\nat noon?",)
    assert ("Field", "Message") in card.facts and ("New text", "New") in card.facts
    assert "delet" not in str(card.to_payload()).casefold()


def test_payload_shape_and_a_frame_that_is_no_place() -> None:
    card = _press(_look(BODY, SEND, focused="m"))
    payload = card.to_payload()
    assert set(payload) == {"id", "kind", "title", "approve", "reject", "app", "facts",
                            "content", "rect", "note", "needs_click"}
    assert payload["facts"] == [list(fact) for fact in card.facts]
    assert payload["content"] == ["Lunch\nat noon?"]
    for frame in ({}, {"x": 1, "y": 1, "width": 0, "height": 5},
                  {"x": "1", "y": 1, "width": 5, "height": 5}):
        nowhere = _element("b", "AXButton", "Send").model_copy(update={"frame": frame})
        assert _press(_look(nowhere)).rect is None


def test_fingerprint_changes_with_any_shown_text() -> None:
    card = _press(_look(TO, BODY, SEND, focused="m"))
    changed = [
        replace(card, kind="share"), replace(card, title="x"), replace(card, approve="x"),
        replace(card, reject="x"), replace(card, app="x"), replace(card, content=("x",)),
        replace(card, facts=(*card.facts[:-1], ("Field “To”", "Bob")))]
    assert len({card.fingerprint(), *(other.fingerprint() for other in changed)}) == 8


def test_fingerprint_ignores_the_id_the_place_and_the_note() -> None:
    card = _press(_look(TO, BODY, SEND, focused="m"))
    moved = replace(card, id="other", rect=None, note="The message changed.")
    assert moved.fingerprint() == card.fingerprint()


def test_fingerprint_notices_a_change_that_is_only_counted() -> None:
    rows = _rows(25)
    swapped = [*rows[:-1], _element("r25", "AXRow", "Tax return", y=250, selected=True)]
    before, after = _press(_look(*rows, DELETE)), _press(_look(*swapped, DELETE))
    assert before.content == after.content
    assert before.fingerprint() != after.fingerprint()
    assert "Tax return" not in _everything(after)


@pytest.mark.parametrize("title,same", [
    ("(3) general - Acme", True), ("general - 2 new items - Acme", True),
    ("general - 1 new item - Acme", True), ("random - Acme", False),
    ("general (3) - Acme", False)])  # that can be a channel's name
def test_fingerprint_ignores_only_an_unread_counter_in_the_title(title: str, same: bool) -> None:
    before = _press(_look(BODY, SEND, title="general - Acme"))
    after = _press(_look(BODY, SEND, title=title))
    assert (before.fingerprint() == after.fingerprint()) is same
    assert ("Window", title) in after.facts


def test_a_field_named_window_is_compared_in_full() -> None:
    def card(value: str) -> ApprovalCard:
        return _press(_look(_element("w", "AXTextField", "Window", value), SEND, BODY,
                            focused="m"))
    assert card("(3) seats").fingerprint() != card("(4) seats").fingerprint()


@pytest.mark.parametrize("count,title", [
    (0, "“Move to Trash” for this?"), (1, "“Move to Trash” for 1 item?"),
    (3, "“Move to Trash” for 3 items?")])
def test_a_longer_delete_label_is_quoted_in_the_title(count: int, title: str) -> None:
    card = _press(_look(*_rows(count), _element("b", "AXButton", "Move to Trash…", y=900)))
    assert (card.title, card.approve) == (title, "Move to Trash")


@pytest.mark.parametrize("keys,kind,title,approve", [
    ("delete", "delete", "Delete this text?", "Delete"),
    ("cmd+delete", "delete", "Delete this text?", "Delete"),
    ("space", "other", "Press “Space”?", "Press it")])
def test_a_key_that_can_wipe_a_draft_shows_the_draft_and_not_the_rows(
        keys: str, kind: str, title: str, approve: str) -> None:
    card = _card({"type": "key", "keys": keys}, _look(TO, BODY, *_rows(2), focused="m"))
    assert (card.kind, card.title, card.approve) == (kind, title, approve)
    assert card.content == ("Lunch\nat noon?",)


def test_a_field_named_like_an_action_gets_a_plain_card() -> None:
    field = _element("b", "AXTextArea", "Send a message")
    card = _press(_look(field), effect="outward")
    assert (card.kind, card.title) == ("other", "Press “Send a message”?")


# ---------------------------------------------------------------- review 1

MAYBE = "(may be incomplete: check it in the app)"
EDITOR = _element("m", "AXTextArea", "Message", y=800, parent="w")


def _part(id: str, y: int, value: str | None = None, label: str | None = None,
          role: str = "AXStaticText", **over: object) -> Element:
    return _element(id, role, label, value, y=y, **{"parent": "m", **over})


def _editor(*parts: Element, truncated: bool = False) -> Observation:
    send = SEND.model_copy(update={"parent": "w"})
    caption = _part("c", 811, "Shift+Return: new line", parent="w")
    return _look(_element("w", "AXWindow"), EDITOR, *parts, caption, send, focused="m",
                 truncated=truncated)


def test_a_message_is_all_text_the_editor_holds_on_screen_or_not() -> None:
    link = _part("p3", 803, label="the plan", role="AXLink")
    card = _press(_editor(
        _part("p1", 700, "Dear Ann,"), _part("p2", 795, "see"), link,
        _part("p4", 803, "the plan", parent="p3"), _part("p5", 900, "bye")))
    assert card.content == ("Dear Ann,\nsee\nthe plan\nbye",)


@pytest.mark.parametrize("y", [700, 900])
def test_a_change_out_of_view_changes_the_fingerprint(y: int) -> None:
    def card(text: str) -> ApprovalCard:
        return _press(_editor(_part("p1", 802, "hello"), _part("p2", y, text)))
    assert card("Ann").fingerprint() != card("Bob").fingerprint()


def test_a_change_past_the_shown_part_of_a_long_message_changes_the_fingerprint() -> None:
    def card(text: str) -> ApprovalCard:
        return _press(_editor(_part("p1", 802, "x" * 4000), _part("p2", 900, text)))
    assert card("Ann").content == card("Bob").content
    assert card("Ann").fingerprint() != card("Bob").fingerprint()


@pytest.mark.parametrize("part", [
    _part("p2", 802, "see", clipped=True), _part("p2", 802, role="AXImage"),
    _part("p2", 802, label="plan.pdf", role="AXButton")])
def test_a_message_that_may_be_incomplete_says_so(part: Element) -> None:
    (text,) = _press(_editor(_part("p1", 801, "hello"), part)).content
    assert text.startswith("hello") and text.endswith(MAYBE)


def test_a_message_in_a_look_without_parents_or_cut_short_may_be_incomplete() -> None:
    flat = _look(BODY.model_copy(update={"value": None}), _element("p", "AXStaticText", None,
                 "hello", y=802), SEND, focused="m")
    for look in (flat, _editor(_part("p1", 801, "hello"), truncated=True)):
        assert _press(look).content == (f"hello {MAYBE}",)


def test_a_field_with_something_unreadable_says_so() -> None:
    attachment = _element("m", "AXTextArea", "Message", "See \ufffc", y=800)
    assert _press(_look(attachment, SEND, focused="m")).content == (f"See \ufffc {MAYBE}",)
    wiped = _card({"type": "key", "keys": "delete"}, _editor(truncated=True))
    assert wiped.content == ()
    assert ("Text", "Couldn't be read: check it in the app") in wiped.facts


def test_the_title_uses_the_name_that_matched() -> None:
    card = _press(_look(_element("b", "AXButton", "Keep", "Delete")))
    assert (card.title, card.approve, card.reject) == ("Press “Delete”?", "Press it", "Don't")
    assert ("Button", "Keep, Delete") in card.facts


def test_the_card_names_the_control_that_a_press_hits() -> None:
    cell = _element("b", "AXCell", y=900)
    inner = _element("i", "AXButton", "Send", y=900, x=40, width=20)
    card = _press(_look(BODY, cell, inner, focused="m"))
    assert card.title == "Send this message?" and ("Button", "Send") in card.facts
    group = _element("b", "AXGroup", "Account", y=900)
    text = _element("i", "AXButton", "Close account", y=900, x=40, width=20)
    card = _press(_look(group, text))
    assert card.title == "Press “Close account”?"
    assert ("Pressed on", "Account") in card.facts


@pytest.mark.parametrize("role,label", [
    ("AXButton", "Keep a copy or delete it"), ("AXMenuItem", "Send this to the whole team"),
    ("AXButton", "Pay for all of them"), ("AXLink", "Send"), ("AXStaticText", "Buy now"),
    ("AXRow", "Share price"), ("AXRadioButton", "Delete")])
def test_only_a_short_command_is_called_what_it_does(role: str, label: str) -> None:
    card = _press(_look(_element("b", role, label)))
    assert (card.kind, card.title, card.approve) == ("other", f"Press “{label}”?", "Press it")


def test_fields_with_one_name_are_told_apart_by_what_was_typed() -> None:
    first = _element("m1", "AXTextArea", "Message", "To Bob", y=700)
    second = _element("m2", "AXTextArea", "Message", "To Ann", y=750)
    look, step = _look(first, second, SEND), {"type": "press", "element_id": "b"}
    key = field_key(first)
    card = build_card(step, look, "outward", last_typed=key, typed={key: "To Ann"})
    assert card.content == ("To Ann",)
    unsure = build_card(step, look, "outward", last_typed=key, typed={key: "To"})
    assert unsure.content == ()
    assert [value for label, value in unsure.facts if label == "Field “Message”"] == [
        "To Bob", "To Ann"]
    assert unsure.facts[-1] == ("Message", "Not sure which text it is: check it in the app")


def test_a_field_cannot_pose_as_a_fact_or_leave_its_quotes() -> None:
    fake = _element("f", "AXTextField", "Button", "Cancel", y=5)
    quoted = _element("b", "AXButton", "Accept”? No, “cancel", y=900)
    card = _press(_look(fake, quoted))
    assert ("Field “Button”", "Cancel") in card.facts
    assert card.title.count("“") == card.title.count("”") == 1


def test_items_that_are_cut_or_look_like_the_counter() -> None:
    long = _element("r1", "AXRow", "Mail", selected=True, clipped=True)
    fake = _element("r2", "AXRow", "and 5 more", y=10, selected=True)
    card = _press(_look(long, fake, DELETE))
    assert card.content == (f"Mail {SHORTENED}", "“and 5 more”")


def test_return_on_a_button_names_the_button() -> None:
    card = _card({"type": "key", "keys": "return"}, _look(DELETE, focused="b"))
    assert card.title == "Press “Return”?"
    assert ("Key", "Return") in card.facts and ("Button", "Delete…") in card.facts


def test_delete_with_unknown_focus_does_not_claim_the_rows() -> None:
    card = _card({"type": "key", "keys": "delete"}, _look(BODY, *_rows(2)))
    assert card.title == "Press “Delete”?"
    assert ("Cursor", "It isn't known where the cursor is") in card.facts
    assert card.content == ("Mail 1", "Mail 2")


def test_a_selected_row_inside_a_selected_row_is_its_own_item() -> None:
    look = _look(
        _element("w", "AXWindow", height=999),
        _element("r1", "AXRow", "Folder", y=0, selected=True, parent="w"),
        _element("r2", "AXRow", "Report", y=10, selected=True, parent="r1"),
        DELETE.model_copy(update={"parent": "w"}))
    assert _press(look).title == "Delete 2 items?"


def test_a_row_is_called_by_its_own_texts() -> None:
    row = _element("b", "AXRow", y=0, parent="w")
    look = _look(
        _element("w", "AXWindow"), row,
        _element("s1", "AXStaticText", None, "Delete account", parent="b"),
        _element("s2", "AXStaticText", None, "This can't be undone", parent="b"))
    card = _press(look)
    assert (card.title, card.approve) == ("Press “Delete account”?", "Press it")
    assert ("Row", "Delete account, This can't be undone") in card.facts


# ---------------------------------------------------------------- round 3


def _mail(*parts: Element) -> Observation:
    return _look(_element("w", "AXWindow"), _element("r", "AXRow", y=0, parent="w"),
                 *(part.model_copy(update={"parent": "r"}) for part in parts))


def test_a_card_about_a_row_shows_which_row() -> None:
    texts = (_element("b", "AXStaticText", None, "Ann Lee"),
             _element("s", "AXStaticText", None, "Delete this"))
    row = ("Row", "Ann Lee, Delete this")
    look = _mail(*texts)
    assert row in _press(look).facts  # a text in it
    pressed = _card({"type": "press", "element_id": "r"}, look)
    assert pressed.title == "Press “Delete this”?" and row in pressed.facts
    delete = _element("d", "AXButton", "Delete", x=80, width=10)
    card = _card({"type": "press", "element_id": "d"}, _mail(*texts, delete))
    assert card.title == "Delete this?" and row in card.facts


def _message(*parts: Element) -> str:
    (text,) = _press(_editor(*parts)).content
    return text


def test_a_paragraph_that_repeats_a_part_of_a_link_is_shown() -> None:
    link = _part("l", 801, label="Do not pay", role="AXLink")
    inner = _part("x", 801, "pay", parent="l")
    assert _message(link, inner, _part("p", 802, "pay"), _part("q", 803, "ok")) == (
        "Do not pay\npay\nok")


@pytest.mark.parametrize("role,label,value,shown", [
    ("AXGroup", "Attachment: secrets.pdf", None, "Attachment: secrets.pdf"),
    ("AXCheckBox", "Urgent", None, "Urgent"),
    ("AXPopUpButton", "Amount", "$900", "Amount: $900")])
def test_the_label_of_a_part_that_holds_something_is_shown(
        role: str, label: str, value: str | None, shown: str) -> None:
    part = _part("g", 802, value, label, role)
    text = _message(_part("p", 801, "hello"), part, _part("x", 802, "open", parent="g"))
    assert text == f"hello\n{shown}\nopen"


def test_an_attachment_is_shown_next_to_the_value() -> None:
    field = BODY.model_copy(update={"parent": "w"})
    file = _part("g", 802, label="contract.pdf", role="AXGroup")
    look = _look(_element("w", "AXWindow"), field, file,
                 SEND.model_copy(update={"parent": "w"}), focused="m")
    assert _press(look).content == (f"Lunch\nat noon?\ncontract.pdf {MAYBE}",)


def test_reloading_shows_the_text_that_can_be_lost() -> None:
    card = _card({"type": "key", "keys": "cmd+r"}, _look(BODY, focused="m"))
    assert (card.title, card.approve) == ("Press “⌘R”?", "Press it")
    assert card.content == ("Lunch\nat noon?",)
    assert ("Note", "This can reload the page and lose the text") in card.facts


def test_a_space_where_it_may_be_typed_says_so() -> None:
    card = _card({"type": "key", "keys": "space"},
                 _look(_element("a", "AXWebArea", "message body"), focused="a"))
    assert card.title == "Press “Space”?"
    assert ("Cursor in", "message body") in card.facts
    assert ("Note", "A space typed here can replace the selected text") in card.facts


# ---------------------------------------------------------------- round 4


def test_opening_a_chat_does_not_claim_to_send_the_draft() -> None:
    draft = _element("m", "AXTextArea", "Message", "I quit", y=800)
    look = _look(_element("b", "AXButton", "Ann", "Send pics"), draft, focused="m")
    spaced = _card({"type": "key", "keys": "space"},
                   look.model_copy(update={"focused": "b"}), field_key(draft))
    for card in (_press(look), spaced):
        assert (card.kind, card.title, card.approve) == (
            "other", "Press “Send pics”?", "Press it")
        assert card.content == ()
        assert ("Button", "Ann, Send pics") in card.facts
        assert ("Field “Message”", "I quit") in card.facts


def test_a_named_button_is_asked_about_by_the_text_in_it() -> None:
    look = _look(_element("w", "AXWindow"), _element("b", "AXButton", "Next", parent="w"),
                 _element("s", "AXStaticText", None, "Pay $20", parent="b"))
    card = _press(look)
    assert (card.kind, card.title) == ("other", "Press “Pay $20”?")
    assert ("Button", "Next, Pay $20") in card.facts


def test_the_caption_of_an_unnamed_button_is_its_name() -> None:
    look = _look(_element("w", "AXWindow"), _element("b", "AXButton", parent="w"),
                 _element("s", "AXStaticText", None, "Send", parent="b"),
                 BODY.model_copy(update={"parent": "w"}), focused="m")
    card = _press(look)
    assert (card.title, card.content) == ("Send this message?", ("Lunch\nat noon?",))


@pytest.mark.parametrize("label", ["Accept", "Share"])
def test_only_a_send_card_quotes_a_message(label: str) -> None:
    card = _press(_look(BODY, _element("b", "AXButton", label), focused="m"))
    assert card.content == () and ("Field “Message”", "Lunch\nat noon?") in card.facts


def test_a_link_shows_where_it_goes() -> None:
    link = _part("l", 801, "https://a.example", "the plan", "AXLink")
    assert _message(link, _part("x", 801, "the plan", parent="l")) == (
        "the plan: https://a.example")
    same = _part("l", 801, "the plan", "the plan", "AXLink")
    assert _message(same) == "the plan"


def test_reloading_shows_a_draft_without_the_cursor() -> None:
    step = {"type": "key", "keys": "cmd+r"}
    rows = _rows(2)
    card = _card(step, _look(*rows, BODY, focused="r1"))
    assert card.title == "Press “⌘R”?" and card.content == ("Lunch\nat noon?",)
    unknown = _card(step, _look(*rows))
    assert unknown.content == ()
    assert ("Cursor", "It isn't known where the cursor is") in unknown.facts
    area = _element("a", "AXWebArea", "message body", "Dear Ann", y=500)
    assert _card(step, _look(area, focused="a")).content == ("Dear Ann",)


def _entry(name: str, text: str, *, at: int = 0, **over: object) -> list[Element]:
    """A group on a page with a text and a button."""
    return [_element(f"g{name}", "AXGroup", parent="w", y=at, width=400),
            _element(f"t{name}", "AXStaticText", value=text, parent=f"g{name}", y=at),
            _element(name, "AXButton", "Approve", parent=f"g{name}", y=at, x=200, **over)]


WINDOW = _element("w", "AXWindow", "Requests").model_copy(
    update={"frame": {"x": 0, "y": 0, "width": 1000, "height": 800}})


def _next_to(card: ApprovalCard) -> str | None:
    return dict(card.facts).get("Next to it")


def test_a_press_card_shows_what_the_button_belongs_to() -> None:
    look = _look(WINDOW, *_entry("a", "Anna: 2 days off"), *_entry("b", "Mallory", at=50))
    anna, mallory = _press(look, element_id="a"), _press(look)
    assert (_next_to(anna), _next_to(mallory)) == ("Anna: 2 days off", "Mallory")
    assert not anna.covers(mallory)


def test_equal_texts_next_to_equal_buttons_are_told_apart_by_what_is_around_them() -> None:
    def person(name: str) -> list[Element]:
        entry = _entry(name, "3 days off")
        return [_element(f"p{name}", "AXGroup", name, parent="w"),
                entry[0].model_copy(update={"parent": f"p{name}"}), *entry[1:]]
    look = _look(WINDOW, *person("Anna"), *person("Mallory"))
    assert _next_to(_press(look, element_id="Anna")) == "3 days off, Anna"
    assert _next_to(_press(look, element_id="Mallory")) == "3 days off, Mallory"


def test_what_is_shown_already_or_belongs_to_the_window_is_not_next_to_it() -> None:
    body = BODY.model_copy(update={"parent": "g"})
    send = SEND.model_copy(update={"parent": "g"})
    group = _element("g", "AXGroup", parent="s")
    look = _look(WINDOW, _element("s", "AXScrollArea", "Chat", parent="w"),
                 _element("x", "AXStaticText", value="Hello", parent="s"), group, body, send,
                 _element("k", "AXButton", "Emoji", parent="g").model_copy(
                     update={"frame": SEND.frame}), focused="m")
    assert _next_to(_press(look)) is None

    row = _element("r", "AXRow", "Mail 1", parent="w")
    card = _press(_look(WINDOW, row, DELETE.model_copy(update={"parent": "r"})))
    assert ("Row", "Mail 1") in card.facts and _next_to(card) is None


def test_a_long_text_next_to_it_is_cut_and_still_counts() -> None:
    def card(end: str, **over: object) -> ApprovalCard:
        return _press(_look(WINDOW, *_entry("b", "x" * 400 + end)))
    assert _next_to(card("one")) == "x" * 300 + f" {SHORTENED}"
    assert not card("one").covers(card("two"))


def test_the_field_with_the_cursor_comes_first_unless_the_card_sends() -> None:
    fields = [_element(f"f{n}", "AXTextField", f"F{n}", "x", y=n * 10) for n in range(7)]
    look = _look(*fields, BODY, _element("b", "AXButton", "Accept"), focused="m")
    names = [name for name, _ in _press(look).facts if name.startswith("Field")]
    assert names[:2] == ["Field “Message”", "Field “F0”"] and len(names) == 6


def _page(*elements: Element) -> Observation:
    """Each one below the one before it."""
    return _look(WINDOW, *(element.model_copy(update={"frame": {
        "x": 0, "y": 20 * at, "width": 100, "height": 10}})
        for at, element in enumerate(elements, 1)))


def test_without_a_group_the_closest_text_beside_the_button_is_next_to_it() -> None:
    def text(name: str, value: str, parent: str = "w") -> Element:
        return _element(name, "AXStaticText", value=value, parent=parent)
    group = _element("g", "AXGroup", "Bob", parent="w")
    button = _element("b", "AXButton", "Approve", parent="w")
    other = _element("o", "AXButton", "Deny", parent="w")
    before, after = text("t1", "Anna"), text("t2", "Mallory")
    assert _next_to(_press(_page(text("t0", "Hi"), before, other, button, after))) == (
        "Anna, Mallory, Hi")
    assert _next_to(_press(_page(before, group, text("x", "3 days", "g"), button))) == (
        "3 days, Bob, Anna")
    assert _next_to(_press(_page(other, button, after, text("t3", "Bob")))) == "Mallory, Bob"
    assert _next_to(_press(_page(other, button))) is None


def test_the_texts_before_a_button_reach_back_to_a_button_command_or_heading() -> None:
    def part(name: str, role: str, label: str) -> Element:
        return _element(name, role, label, parent="w")
    button = part("b", "AXButton", "Approve")
    texts = [part("t1", "AXStaticText", "Anna"), part("t2", "AXStaticText", "3 days off")]
    first = part("t0", "AXStaticText", "Hi")
    for role, label, expected in (
            ("AXButton", "Undo", "3 days off, Anna"), ("AXLink", "Delete", "3 days off, Anna"),
            ("AXHeading", "Requests", "3 days off, Anna, Requests"),
            ("AXLink", "Calendar", "3 days off, Anna, Calendar, Hi")):
        look = _page(first, part("x", role, label), *texts, button)
        assert _next_to(_press(look)) == expected
    # The nearest part is kept, and what was cut still counts.
    cards = [_press(_page(part("t0", "AXStaticText", name), part(
        "t1", "AXStaticText", "x" * 310), button)) for name in ("Anna", "Mallory")]
    assert _next_to(cards[0]) == "x" * 300 + f" {SHORTENED}"
    assert not cards[0].covers(cards[1])


def test_other_entries_of_a_list_are_not_next_to_the_button() -> None:
    def row(name: str, *more: Element) -> list[Element]:
        return [_element(f"r{name}", "AXRow", name, parent="l"), *more]
    look = _page(_element("g", "AXGroup", "Requests for Anna", parent="w"),
                 _element("l", "AXTable", parent="g"), *row("Mail 1"),
                 *row("Mail 2", _element("b", "AXButton", "Approve", parent="rMail 2")))
    card = _press(look)
    assert ("Row", "Mail 2") in card.facts and _next_to(card) == "Requests for Anna"
    # Nor are the rows between two equal buttons.
    look = _page(_element("l", "AXTable", parent="w"),
                 *row("Mail 1", _element("a", "AXButton", "Approve", parent="rMail 1")),
                 *row("Mail 2"),
                 *row("Mail 3", _element("b", "AXButton", "Approve", parent="rMail 3")))
    assert _next_to(_press(look)) is None
    # A list whose entries aren't grouped names its button by the texts before it.
    look = _page(_element("g", "AXGroup", "Requests", parent="w"),
                 _element("l", "AXList", parent="g"),
                 _element("t1", "AXStaticText", "Anna", parent="l"),
                 _element("b", "AXButton", "Approve", parent="l"),
                 _element("t2", "AXStaticText", "Bob", parent="l"))
    assert _next_to(_press(look)) == "Anna, Bob, Requests"


def test_a_status_text_is_left_out_only_beside_a_message() -> None:
    assert _next_to(_press(_look(WINDOW, *_entry("b", "Unsaved changes")))) == "Unsaved changes"


def test_a_deletion_named_in_another_language_is_quoted() -> None:
    card = _press(_look(_element("b", "AXButton", "Löschen")))
    assert (card.title, card.approve) == ("“Löschen” for this?", "Löschen")


def test_the_operators_draft_is_among_the_fields_that_are_shown() -> None:
    fields = [_element(f"f{n}", "AXTextField", f"Field {n}", "x", y=n * 20) for n in range(8)]
    look = _look(*fields, BODY, _element("b", "AXButton", "Skicka", y=900))
    card = build_card({"type": "press", "element_id": "b"}, look, "outward",
                      last_typed=field_key(BODY), typed={field_key(BODY): "Lunch"})
    assert ("Field “Message”", "Lunch\nat noon?") in card.facts
