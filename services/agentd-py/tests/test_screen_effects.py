"""What an acting step does to the world, judged from the step and the last look."""
from __future__ import annotations

import pytest

from agentd.screen.effects import classify
from agentd.screen.prompts import Element, Observation, render_observation
from agentd.screen.reading import field_key

FRAME: dict[str, object] = {"x": 1, "y": 2, "width": 30, "height": 10}


def _element(role: str, label: str | None = None, value: str | None = None,
             **over: object) -> Element:
    return Element.model_validate(
        {"id": "e1", "role": role, "label": label, "value": value, "frame": FRAME, **over})


def _look(
    *elements: Element, focused: str | None = None, truncated: bool = False,
) -> Observation:
    return Observation.model_validate({
        "app": {"name": "Mail"}, "elements": list(elements), "focused": focused,
        "truncated": truncated})


def _press(element: Element, **over: object) -> str:
    return classify({"type": "press", "element_id": element.id, **over}, _look(element), {})


def _key(keys: object, *elements: Element, focused: str | None = "e1") -> str:
    return classify({"type": "key", "keys": keys}, _look(*elements, focused=focused), {})


def _at(id: str, role: str, x: float, y: float, width: float, height: float,
        label: str | None = None, value: str | None = None, **over: object) -> Element:
    return _element(role, label, value, id=id,
                    frame={"x": x, "y": y, "width": width, "height": height}, **over)


def _window(*elements: Element, truncated: bool = False) -> Observation:
    """A look as the helper sends it: what names no parent is held by the window."""
    held = [element if element.parent else element.model_copy(update={"parent": "w"})
            for element in elements]
    return _look(_at("w", "AXWindow", 0, 0, 1000, 1000), *held, truncated=truncated)


def _flat(look: Observation) -> Observation:
    """The same look without parents, where nesting has to be told from the frames."""
    return look.model_copy(update={
        "elements": [element.model_copy(update={"parent": None}) for element in look.elements]})


def _press_in(look: Observation, id: str = "t") -> str:
    return classify({"type": "press", "element_id": id}, look, {})


def _keyed(look: Observation, keys: str = "space", id: str = "t") -> str:
    keyed = look.model_copy(update={"focused": id})
    return classify({"type": "key", "keys": keys}, keyed, {})


def _mail_row(subject: str) -> Observation:
    return _window(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("c", "AXCell", 0, 0, 300, 40, parent="t"),
        _at("s1", "AXStaticText", 5, 2, 90, 16, value="Ann Lee", parent="c"),
        _at("s2", "AXStaticText", 5, 20, 250, 16, value=subject, parent="c"),
        _at("s3", "AXStaticText", 200, 2, 40, 16, value="10:30", parent="c"),
        _at("star", "AXButton", 275, 10, 20, 20, parent="c"),
        _at("n", "AXRow", 0, 40, 300, 40))


def _one(role: str, label: str | None = None, value: str | None = None) -> Observation:
    return _window(_at("t", role, 0, 0, 100, 20, label, value))


def _holding(role: str, label: str | None, *parts: Element) -> Observation:
    """`parts` in a container that takes the press itself."""
    return _window(_at("t", role, 0, 0, 100, 40, label), *(
        part.model_copy(update={"parent": "t"}) for part in parts))


def _part_of(role: str, label: str | None, pressed: Element, *parts: Element) -> Observation:
    """A press on one part of a container."""
    held = [part.model_copy(update={"parent": "o"}) for part in (pressed, *parts)]
    return _window(_at("o", role, 0, 0, 100, 40, label), *held)


def _text(value: str, *, id: str = "s", y: float = 2) -> Element:
    """At the left, where a press on what holds it doesn't land."""
    return _at(id, "AXStaticText", 2, y, 20, 10, value=value)


def _edge_button(label: str | None = None) -> Element:
    return _at("b", "AXButton", 80, 2, 16, 16, label)


UNDONE = _text("This can't be undone", id="t", y=20)
SENDING = "Send the report to everyone now"
BUTTON, MENU, LINK, TAB = "AXButton", "AXMenuItem", "AXLink", "AXRadioButton"
ROW, CELL, TEXT, GROUP = "AXRow", "AXCell", "AXStaticText", "AXGroup"

# Every label that asks: what is pressed, its effect, its labels.
ASKING_LABELS: list[tuple[str, str, tuple[str, ...]]] = [
    (BUTTON, "outward", (
        "Send", "Send now", "SEND", "Re-send", "Resend", "Post", "Tweet", "Share", "Invite",
        "Publish", "Repost", "Retweet", "AirDrop", "Make public", "Submit",
        "Confirm", "Accept", "Decline", "Maybe", "RSVP", "Call", "Join", "Subscribe", "Book",
        "Agree", "Allow", "Approve", "Sign",
        "Sign in", "Authorize", "Authorise app", "Reserve", "Dial", "FaceTime",
        "sendMessage", "send_message", "Send2", "SeNd", "S\u200bend", "Ｓｅｎｄ",
        "Agree and continue now",
        "When you are ready press to send it",
        "You can send this to everyone in the team today")),
    (BUTTON, "destructive", (
        "Buy now", "Pay", "Payment", "Purchase", "Transfer", "Order", "Checkout", "Check out",
        "Donate", "Withdraw", "Bid", "Place bid", "Place order", "Reorder", "Upgrade", "Rent",
        "Delete…", "Remove", "Archive", "Erase", "Discard", "Trash", "Empty Trash",
        "Uninstall", "Reset", "Replace", "Bin", "Overwrite", "Clear", "Cut", "Revert", "Wipe",
        "Destroy", "Purge", "Unsend", "Junk", "Don't Save", "Don’t Save…", "Dont save",
        "Do not save", "Unsubscribe", "Leave", "Deactivate", "Sell", "Trade", "Close account",
        "Close without saving", "Cancel subscription", "Start free trial", "HTMLDelete",
        "deleteAll", "Send and Archive", "PayPal",
        "Go back to the list of all documents without saving the changes")),
    (BUTTON, "destructive", ("Order now", "Order 3 more of these today")),
    (MENU, "outward", ("Send Again",)), ("AXCheckBox", "outward", ("Send a copy to me",)),
    ("AXPopUpButton", "outward", ("Share with",)),
    ("AXMenuButton", "destructive", ("Move to Trash",)),
    (LINK, "outward", (
        "Send", "Share", "Send the report", "Post a reply to this thread", "Make public",
        "Read how to make public what you wrote", "Agree",
        "Allow", "Approve", "Join", "Reserve")),
    (LINK, "destructive", ("Order", "Upgrade", "Sell", "Trade", "Rent")),
    (LINK, "destructive", (
        "Unsubscribe", "Delete account", "Leave", "Clear all", "Buy now",
        "Yes, please cancel subscription and tell me why")),
    (TAB, "outward", ("Send",)), ("AXHeading", "destructive", ("Delete account",)),
    ("AXImage", "outward", ("Send",)), (GROUP, "outward", ("Send message",)),
    # Rows of a list can be buttons, so these ask. "Share price", "Pay stubs", "Post office"
    # and the sidebar's "Archive" and "Trash" are accepted.
    (ROW, "outward", ("Please send", "Share price", "Post office")),
    (ROW, "destructive", (
        "Pay stubs", "Archive", "Trash", "Delete the old draft", "Payment received",
        "Leave team", "Delete this", "Delete account.now")),
    (ROW, "outward", ("Share deck v2.pptx",)),
    (CELL, "destructive", ("Delete account",)), (TEXT, "outward", ("Send",)),
]
# Every label that doesn't.
QUIET_LABELS: list[tuple[str, tuple[str, ...]]] = [
    # They mostly open something. In a dialog, or with a draft open, they ask
    # (test_screen_fewer_cards.py).
    (BUTTON, ("Reply", "Forward", "Comment", "OK", "Okay", "Yes", "Continue", "Email",
              "Continue to the next step of this form")),
    (LINK, ("OK", "Okay", "Yes", "Continue")),
    (BUTTON, (
        "Bold", "Sent", "Sender name", "Postcode", "Save", "Check", "Don't show again", "Next",
        "Read how the talks will continue after the summer break",
        "Press this button when you want to delete it")),
    (LINK, (
        "Please send the report by Friday if you can", "Order history", "Order #1234",
        "Sign in", "Call history", "Read how the talks will continue after the summer break",
        "Five signs your order of books may leave you empty", "PayPal", "SharePoint",
        "Why the talks will continue next week", "Continue reading", "Yes, really")),
    (MENU, ("Sort by order", "Show in reverse order")),
    (TAB, ("How to pay your taxes online - Google Search", "How to share a Google Doc")),
    (GROUP, ("When you are ready press here to send it", "Leave the building at once")),
    (ROW, (
        "PayPal", "SharePoint", "order.pdf", "post.md", "delete_me.txt", "Old post.md",
        "Notes on what to send.txt",
        "Your order has shipped", "Order shipped", "Re: delete it", "Please send now",
        "Could you please send the report", "Ann: can you delete the old draft?",
        "PayPal: receipt for your payment to Acme", "Sign in")),
    (CELL, ("post.md", "Ann: lunch at noon")), (TEXT, ("delete_me.txt", "10:30", "Order 5")),
    ("AXDisclosureTriangle", ("Details",)),
]

ASKS: list[tuple[str, Observation, str]] = [
    *((f"{role} {label}", _one(role, label), effect)
      for role, effect, labels in ASKING_LABELS for label in labels),
    ("a value", _one(BUTTON, "Action", "Delete"), "destructive"),
    # What a press hits.
    ("cell with Send", _holding(CELL, None, _edge_button("Send")), "outward"),
    ("row that deletes", _holding(ROW, None, _text("Delete account")), "destructive"),
    ("row that deletes, described", _holding(
        ROW, None, _text("Delete account"), _text("This can't be undone", id="u", y=20)),
     "destructive"),
    ("group with Send in its middle", _holding(
        GROUP, "Composer", _at("b", BUTTON, 40, 10, 20, 20, "Send")), "outward"),
    ("group with the text Delete in its middle", _holding(
        GROUP, "Toolbar", _at("s", TEXT, 40, 10, 20, 20, value="Delete")), "destructive"),
    ("row with Delete in its middle", _holding(
        ROW, "Ann: lunch at noon today", _at("b", BUTTON, 45, 10, 10, 20, "Delete")),
     "destructive"),
    ("unnamed button, by its text", _holding(
        BUTTON, None, _text("Delete the report for everyone now")), "destructive"),
    ("unnamed button, two texts", _holding(
        BUTTON, None, _text("Don't"), _text("Save", id="u", y=20)), "destructive"),
    ("unnamed button, a price below a long text", _holding(
        BUTTON, None, _text("The total with all taxes and all of the fees"),
        _text("Pay $20", id="u", y=20)), "destructive"),
    ("a named button that says Pay", _holding(BUTTON, "Next", _text("Pay $20")),
     "destructive"),
    ("a named link that says Delete", _holding(LINK, "Next", _text("Delete")), "destructive"),
    # A part of something that asks.
    ("caption of a button", _part_of(BUTTON, SENDING, _text(SENDING, id="t")), "outward"),
    ("caption of an unnamed button", _part_of(
        BUTTON, None, _text("Delete the report for everyone now", id="t")), "destructive"),
    ("second text of a row that deletes", _part_of(
        ROW, None, UNDONE, _text("Delete account")), "destructive"),
    ("second cell of a row that deletes", _part_of(
        ROW, None, _at("t", CELL, 50, 2, 40, 20), _text("Delete account")), "destructive"),
    ("image in a row that deletes", _part_of(
        ROW, None, _at("t", "AXImage", 50, 2, 9, 9, "Bin icon"), _text("Delete account")),
     "destructive"),
    ("text in a row that sends", _part_of(ROW, "Send message", _text("quick", id="t")),
     "outward"),
    ("text in a radio button that sends", _part_of(TAB, "Send", _text("quick", id="t")),
     "outward"),
    ("text in a group that sends", _part_of(GROUP, "Send", _text("quick", id="t")), "outward"),
]

DOES_NOT_ASK: list[tuple[str, Observation]] = [
    *((f"{role} {label}", _one(role, label)) for role, labels in QUIET_LABELS
      for label in labels),
    *((f"mail: {subject}", _mail_row(subject)) for subject in (
        "Please send me the report", "Order shipped", "Re: delete it", "delete_me.txt",
        "Your receipt from PayPal", "New file in SharePoint")),
    ("no label", _one(BUTTON)), ("blank label", _one(BUTTON, "  ")),
    ("dots", _one(BUTTON, "•••")), ("arrow", _one(BUTTON, "➤")),
    ("a text that is an icon", _one(TEXT, value="➤")), ("an unnamed group", _one(GROUP)),
    ("cell with an unnamed button", _holding(CELL, None, _edge_button())),
    ("unnamed link that says OK", _holding(LINK, None, _text("OK"))),
    ("image in an unnamed link", _part_of(LINK, None, _at("t", "AXImage", 5, 2, 9, 9, "Logo"))),
    ("unnamed triangle", _one("AXDisclosureTriangle")),
    ("unnamed triangle in the Trash row", _part_of(
        ROW, "Trash", _at("t", "AXDisclosureTriangle", 2, 2, 9, 9))),
    ("a chat and its last message", _one(
        BUTTON, "Ann Lee", "can you send me the file when you have it")),
    ("a chat and the text of its last message", _holding(
        BUTTON, "Ann Lee", _text("can you send me the file when you have it"))),
    ("a named link that says ok", _holding(LINK, "Ann Lee", _text("ok"))),
    ("a ticked box", _one("AXCheckBox", "Bold", "1")),
    ("starred mail row", _holding(ROW, "Ann Lee, Please send me the report", _edge_button())),
    ("starred mail group", _holding(
        GROUP, "Ann Lee, Please send me the report", _edge_button())),
    ("chat row with its text", _holding(
        ROW, "Ann: can you delete the old draft?",
        _at("s", TEXT, 5, 2, 90, 36, value="can you delete the old draft?"), _edge_button())),
    ("text in an unnamed group with an action elsewhere", _part_of(
        GROUP, None, _text("quick", id="t"), _text("Delete account", id="u", y=20))),
]


@pytest.mark.parametrize(
    "look,effect", [case[1:] for case in ASKS], ids=[case[0] for case in ASKS])
def test_asks(look: Observation, effect: str) -> None:
    assert _press_in(look) == effect
    assert _press_in(_flat(look)) == effect


@pytest.mark.parametrize(
    "look", [case[1] for case in DOES_NOT_ASK], ids=[case[0] for case in DOES_NOT_ASK])
def test_does_not_ask(look: Observation) -> None:
    assert _press_in(look) == "write"


def test_space_presses_like_a_click_on_controls_rows_and_cells() -> None:
    pressable = (BUTTON, LINK, TAB, ROW, CELL, "AXCheckBox", "AXDisclosureTriangle")
    for name, look, effect in ASKS:
        if look.elements[1].id == "t" and look.elements[1].role in pressable:
            assert _keyed(look) == effect, name


@pytest.mark.parametrize("role", [
    "AXImage", "AXUnknown", "AXCheckBox", "AXRow", "AXCell", "AXStaticText", "AXTextArea"])
def test_a_press_without_a_name_goes_by_what_the_model_says(role: str) -> None:
    assert _press(_element(role)) == "write"
    if role != "AXTextArea":
        assert _press(_element(role), effect="outward") == "outward"


def test_a_value_names_a_control_but_a_state_does_not() -> None:
    assert _press(_element("AXStaticText", value="Send")) == "outward"
    assert _press(_element("AXButton", "Action", "Delete")) == "destructive"
    assert _press(_element("AXCheckBox", value="1"), effect="outward") == "outward"
    assert _press(_element("AXCheckBox", "Bold", "1")) == "write"


def test_the_declared_effect_is_never_lowered() -> None:
    assert _press(_element("AXButton", "Bold"), effect="destructive") == "destructive"
    assert _press(_element("AXButton", "Send"), effect="read") == "outward"


@pytest.mark.parametrize("declared", ["harmless", None, 3, ["read"]])
def test_an_unknown_declared_effect_changes_nothing(declared: object) -> None:
    assert _press(_element("AXButton", "Bold"), effect=declared) == "write"


@pytest.mark.parametrize("kind", ["press", "type", "scroll"])
def test_an_unknown_element_is_outward(kind: str) -> None:
    look = _look(_element("AXButton", "Bold"))
    assert classify({"type": kind, "element_id": "e9"}, look, {}) == "outward"
    assert classify({"type": kind}, look, {}) == "outward"


@pytest.mark.parametrize("keys,role", [
    *((keys, role) for keys in ("cmd+return", "cmd+shift+return")
      for role in ("AXTextField", "AXTextArea", "AXComboBox", "AXButton")),
    ("return", "AXTextArea"), ("return", "AXButton")])
def test_return_in_a_text_field_is_outward(keys: str, role: str) -> None:
    assert _key(keys, _element(role, "Bold")) == "outward"


@pytest.mark.parametrize("role", [
    "AXSearchField", "AXRow", "AXOutlineRow", "AXCell", "AXTable", "AXOutline", "AXList"])
def test_return_in_a_search_field_or_a_list_is_a_write(role: str) -> None:
    assert _key("return", _element(role)) == "write"


@pytest.mark.parametrize("focused", [None, "e9"])
def test_return_and_space_with_unknown_focus_are_outward(focused: str | None) -> None:
    for keys in ("return", "cmd+return", "space"):
        assert _key(keys, _element("AXSearchField"), focused=focused) == "outward"


def test_space_presses_the_focused_control_but_types_in_a_field() -> None:
    assert _key("space", _element("AXButton", "Delete")) == "destructive"
    assert _key("space", _element("AXButton", "Bold")) == "write"
    assert _key("space", _element("AXTextArea", "Send a message")) == "write"


def test_delete_outside_a_field_is_destructive() -> None:
    for keys in ("delete", "cmd+delete"):
        assert _key(keys, _element("AXRow")) == "destructive"
        assert _key(keys, _element("AXRow"), focused=None) == "destructive"
        assert _key(keys, _element("AXTextArea")) == "write"
    assert _key("cmd+shift+delete", _element("AXTextArea")) == "destructive"


@pytest.mark.parametrize("keys,effect", [
    ("cmd+shift+d", "outward"), ("shift+cmd+d", "outward"), ("tab", "write"),
    ("cmd+f", "write"), ("escape", "write"),
    # Not keys the helper sends; judged as unknown should that ever change.
    ("cmd+d", "outward"), ("cmd+w", "outward"), ("", "outward"), (None, "outward")])
def test_other_keys(keys: object, effect: str) -> None:
    assert _key(keys, _element("AXTextArea")) == effect


@pytest.mark.parametrize("keys", ["delete", "cmd+delete", "space"])
@pytest.mark.parametrize("role", ["AXTextArea", "AXTextField", "AXSearchField"])
def test_a_key_that_can_wipe_the_users_draft_is_destructive(keys: str, role: str) -> None:
    draft = _element(role, "Message", "Dear Ann")
    look, step = _look(draft, focused="e1"), {"type": "key", "keys": keys}
    assert classify(step, look, {}) == "destructive"
    assert classify(step, look, {field_key(draft): "Dear"}) == "destructive"
    assert classify(step, look, {field_key(draft): "Dear Ann"}) == "write"
    assert _key(keys, _element(role, "Message")) == "write"


@pytest.mark.parametrize("role", ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"])
def test_pressing_a_field_only_puts_the_cursor_there(role: str) -> None:
    field = _element(role, "Send a message", "Delete")
    assert _press(field) == "write"
    assert _press(field, effect="outward") == "write"


def _type(element: Element, typed: dict[str, str], *more: Element, **over: object) -> str:
    step = {"type": "type", "element_id": element.id, "text": "Hi", "replace": True, **over}
    return classify(step, _look(element, *more), typed)


def test_replacing_the_users_draft_is_destructive() -> None:
    draft = _element("AXTextArea", "Message", "Dear Ann")
    assert _type(draft, {}) == "destructive"
    assert _type(draft, {field_key(draft): "Dear"}) == "destructive"
    assert _type(draft, {}, replace=False) == "write"


def test_replacing_a_draft_the_app_shows_only_inside_the_field_is_destructive() -> None:
    inner = _element("AXStaticText", value="Dear Ann", id="e2")
    assert _type(_element("AXTextArea", "Message"), {}, inner) == "destructive"


def test_replacing_its_own_text_is_a_write() -> None:
    own = _element("AXTextArea", "Message", "Dear Ann\n")
    assert _type(own, {field_key(own): "Dear Ann"}) == "write"
    assert _type(_element("AXTextArea", "Message"), {}) == "write"


def test_scrolling_and_opening_are_reads_and_an_unknown_step_is_outward() -> None:
    look = _look(_element("AXTable"))
    scroll = {"type": "scroll", "element_id": "e1", "direction": "down"}
    assert classify(scroll, look, {}) == "read"
    assert classify({"type": "open_app", "app": "Slack"}, look, {}) == "read"
    assert classify({"type": "drag"}, look, {}) == "outward"


def test_a_look_without_the_new_fields_reads_as_unknown() -> None:
    look = Observation.model_validate(
        {"app": {"name": "Mail"},
         "elements": [{"id": "e1", "role": "AXButton", "frame": FRAME}]})
    assert look.focused is None and look.observation is None
    assert look.elements[0].selected is False


def test_the_models_listing_keeps_the_shorter_limit_for_a_value() -> None:
    line = render_observation(_look(_element("AXTextArea", value="x" * 1501))).splitlines()[-1]
    assert line == f'e1 AXTextArea value "{"x" * 1500}" (text cut short)'


# ---------------------------------------------------------------- what a press hits (R26, R33)


def test_an_icon_does_not_name_a_row() -> None:
    look = _window(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("s", "AXStaticText", 5, 2, 20, 16, value="★", parent="t"),
        _at("b", "AXButton", 250, 2, 40, 20, parent="t"))
    assert _press_in(look) == "write"


def test_the_caption_of_a_button_at_the_edge_does_not_name_the_row() -> None:
    look = _window(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("s", "AXStaticText", 5, 2, 90, 16, value="Ann Lee", parent="t"),
        _at("b", "AXButton", 250, 2, 40, 20, parent="t"),
        _at("x", "AXStaticText", 252, 2, 30, 16, value="Delete", parent="b"))
    assert _press_in(look) == "write"
    assert _press_in(look, "b") == "destructive"


def test_a_control_whose_frame_lies_elsewhere_still_counts_when_it_is_held() -> None:
    look = _window(_at("t", "AXList", 0, 0, 100, 20, "Composer"),
                   _at("b", "AXButton", 300, 2, 20, 16, "Send", parent="t"))
    assert _press_in(look) == "outward"
    beside = _window(_at("t", "AXGroup", 0, 0, 100, 20, "Composer"),
                     _at("b", "AXButton", 80, 2, 20, 16, "Send"))
    assert _press_in(beside) == "write"


def test_a_row_cut_off_by_its_list_is_clicked_in_the_middle_of_what_shows() -> None:
    row = _at("t", "AXRow", 0, 80, 100, 100, "Ann: lunch at noon today", parent="a")
    delete = _at("b", "AXButton", 40, 82, 20, 16, "Delete", parent="t")
    whole = _window(_at("a", "AXScrollArea", 0, 0, 100, 300), row, delete)
    cut = _window(_at("a", "AXScrollArea", 0, 0, 100, 100), row, delete)
    other = _window(_at("a", "AXScrollArea", 0, 0, 100, 300),
                    _at("o", "AXScrollArea", 0, 0, 100, 100), row, delete)
    assert _press_in(whole) == _press_in(_flat(whole)) == "write"
    assert _press_in(cut) == _press_in(_flat(cut)) == "destructive"
    assert _press_in(other) == "write"


def test_what_a_press_hits_can_be_unknown() -> None:
    row = _at("t", "AXRow", 0, 0, 100, 20, "Ann: lunch at noon today")
    text = _at("s", "AXStaticText", 0, 0, 50, 20, value="Ann", parent="t")
    after = _at("n", "AXRow", 0, 20, 100, 20, "Bob: see you at the station")

    def press(look: Observation) -> str:  # with a text that isn't sent yet
        return classify({"type": "press", "element_id": "t"}, look, {}, "Mail")

    # The listing ended inside the row, so a control in it can be missing.
    assert press(_window(row, truncated=True)) == "outward"
    assert press(_window(row, text, truncated=True)) == "outward"
    assert press(_window(row, text, after, truncated=True)) == "write"
    assert press(_window(row.model_copy(update={"frame": {}}))) == "outward"
    assert _press_in(_window(row, text, truncated=True)) == "write"


# ---------------------------------------------------------------- can't tell is not empty (R27)

FIELD = _at("t", "AXTextArea", 0, 100, 200, 50)
REPLACING: dict[str, object] = {
    "type": "type", "element_id": "t", "text": "Hi", "replace": True}


def _paragraph(value: str, y: float = 110, **over: object) -> Element:
    return _at(f"p{y}", "AXStaticText", 0, y, 200, 20, value=value, **{"parent": "t", **over})


UNREADABLE = {
    "sticks out": _window(FIELD, _paragraph("Dear Ann", 90)),
    "above": _window(FIELD, _paragraph("Dear Ann", 60), _paragraph("see you")),
    "all out of view": _window(FIELD, _paragraph("Dear Ann", 60)),
    "link": _window(FIELD, _at("p", "AXLink", 5, 105, 50, 20, "the plan", parent="t")),
    "button": _window(FIELD, _at("p", "AXButton", 5, 105, 50, 20, "plan.pdf", parent="t")),
    "truncated": _window(FIELD, _at("n", "AXButton", 0, 0, 9, 9, "Bold"), truncated=True),
    "no frame": _window(FIELD.model_copy(update={"frame": {}})),
    "secure": _window(FIELD.model_copy(update={"secure": True})),
}


@pytest.mark.parametrize("look", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_a_field_that_cannot_be_read_is_not_empty(look: Observation) -> None:
    assert classify(REPLACING, look, {}) == "destructive"
    for keys in ("delete", "cmd+delete", "space"):
        assert _keyed(look, keys) == "destructive"


@pytest.mark.parametrize("case", ["sticks out", "above", "link", "button", "truncated"])
def test_a_field_in_a_look_without_parents_is_not_empty_either(case: str) -> None:
    assert classify(REPLACING, _flat(UNREADABLE[case]), {}) == "destructive"


def test_the_operators_own_paragraphs_can_be_replaced() -> None:
    own = {field_key(FIELD): "Hi Ann\nbye"}
    look = _window(FIELD, _paragraph("Hi Ann", 60), _paragraph("bye"))
    assert classify(REPLACING, look, own) == "write"
    # Without parents there may always be more than what was found.
    assert classify(REPLACING, _flat(look), own) == "destructive"
    for unread in (_paragraph("bye", clipped=True),
                   _at("i", "AXImage", 0, 110, 20, 20, parent="t")):
        more = _window(FIELD, _paragraph("Hi Ann\nbye", 60), unread)
        assert classify(REPLACING, more, own) == "destructive"


def test_an_empty_field_with_neighbours_is_empty() -> None:
    look = _window(FIELD, _at("b", "AXButton", 200, 100, 40, 50, "Send"),
                   _at("c", "AXStaticText", 0, 150, 200, 20, value="Shift+Return: new line"))
    assert classify(REPLACING, look, {}) == "write"
    assert classify(REPLACING, _flat(look), {}) == "write"


def test_return_on_a_control_is_at_least_as_strong_as_pressing_it() -> None:
    assert _key("return", _element("AXButton", "Delete")) == "destructive"
    assert _key("return", _element("AXButton", "Bold")) == "outward"


# ---------------------------------------------------------------- round 3


@pytest.mark.parametrize("role,label", [
    ("AXWebArea", "message body"), ("AXGroup", None), ("AXScrollArea", None),
    ("AXTable", "Mails")])
def test_a_space_that_may_be_typed_over_a_draft_is_destructive(
        role: str, label: str | None) -> None:
    assert _keyed(_one(role, label)) == "destructive"


@pytest.mark.parametrize("keys", ["cmd+r", "cmd+shift+r"])
def test_reloading_can_lose_the_users_draft(keys: str) -> None:
    draft = _element("AXTextArea", "Message", "Dear Ann")
    look, step = _look(draft, focused="e1"), {"type": "key", "keys": keys}
    assert classify(step, look, {}) == "destructive"
    assert classify(step, look, {field_key(draft): "Dear Ann"}) == "write"
    assert _key(keys, _element("AXTextArea")) == "write"
    assert _key(keys, _element("AXRow")) == "write"


def _draft(value: str | None, *parts: Element) -> Observation:
    return _window(FIELD.model_copy(update={"value": value}), *parts)


IMAGE = _at("i", "AXImage", 5, 105, 20, 20, parent="t")
FILE = _at("g", "AXGroup", 5, 105, 50, 20, "contract.pdf", parent="t")
BLANK = _at("n", "AXStaticText", 5, 105, 9, 9, value=" ", parent="g")


@pytest.mark.parametrize("look", [
    _draft("\n", IMAGE), _draft("\n", FILE), _draft("Hi Ann", IMAGE), _draft("Hi Ann", FILE),
    _draft("Hi Ann", IMAGE.model_copy(update={"label": "Ann"})),
    _draft(None, FILE, BLANK), _draft("\n", FILE, BLANK), _draft("Hi Ann", FILE, BLANK),
    _draft("Hi Ann", _paragraph("and the user's own words"))])
def test_an_image_or_attachment_is_part_of_the_draft(look: Observation) -> None:
    own = {field_key(FIELD): "Hi Ann"}
    assert classify(REPLACING, look, own) == "destructive"
    assert _keyed(look, "delete") == _keyed(look) == "destructive"


def test_the_operators_own_text_is_known_despite_its_spacing() -> None:
    own = {field_key(FIELD): "Hi Ann,\n\nsee the plan\n"}
    plan = _at("l", "AXLink", 0, 130, 50, 20, "the plan", parent="t")
    parts = (_paragraph("Hi Ann,"), _paragraph("see", 120), plan,
             _at("x", "AXStaticText", 0, 130, 50, 20, value="the plan", parent="l"))
    for value in (None, "Hi Ann,\nsee the plan"):
        assert classify(REPLACING, _draft(value, *parts), own) == "write"
        changed = _draft(value, *parts, _paragraph("the", 140))
        assert classify(REPLACING, changed, own) == "destructive"


def test_the_buttons_of_a_search_field_are_not_its_text() -> None:
    field = _at("t", "AXSearchField", 0, 0, 200, 20, "Search", "plan")
    look = _window(field, _at("m", "AXButton", 2, 2, 9, 9, "search", parent="t"),
                   _at("c", "AXButton", 180, 2, 9, 9, parent="t"))
    assert classify(REPLACING, look, {field_key(field): "plan"}) == "write"
    assert classify(REPLACING, look, {}) == "write"


# ---------------------------------------------------------------- round 4


@pytest.mark.parametrize("keys", ["cmd+r", "cmd+shift+r"])
def test_reloading_looks_at_every_draft(keys: str) -> None:
    row = _at("r", "AXRow", 0, 0, 100, 20, "Ann")
    draft = _at("d", "AXTextArea", 0, 30, 100, 20, "Message", "Dear Ann")
    address = _at("a", "AXTextField", 0, 60, 100, 20, "Address", "example.com")
    step = {"type": "key", "keys": keys}
    look = _window(row, draft, address)
    assert _keyed(look, keys, "r") == "destructive"
    own = look.model_copy(update={"focused": "r"})
    assert classify(step, own, {field_key(draft): "Dear Ann"}) == "write"
    assert _keyed(_window(row, address), keys, "r") == "write"
    assert _keyed(_window(row, address), keys, "a") == "destructive"
    assert classify(step, _window(row), {}) == "write"


@pytest.mark.parametrize("role", ["AXWebArea", "AXGroup", "AXScrollArea"])
def test_reloading_can_lose_what_an_unusual_editor_holds(role: str) -> None:
    area = _at("t", role, 0, 0, 100, 40, "message body")
    text = _at("s", "AXStaticText", 0, 0, 50, 10, value="Dear Ann", parent="t")
    row = _at("r", "AXRow", 0, 50, 100, 20, "Ann")
    assert _keyed(_window(area, text), "cmd+r") == "destructive"
    assert _keyed(_window(area), "cmd+r") == "write"
    assert _keyed(_window(area, text, row), "cmd+r", "r") == "write"


@pytest.mark.parametrize("paragraphs", [(), ("see contract.pdf",)])
def test_an_attachment_named_in_the_text_still_counts(paragraphs: tuple[str, ...]) -> None:
    group = FILE.model_copy(update={"label": None})
    name = BLANK.model_copy(update={"value": "contract.pdf"})
    look = _draft("see contract.pdf", *map(_paragraph, paragraphs), group, name)
    own = {field_key(FIELD): "see contract.pdf"}
    assert classify(REPLACING, look, own) == "destructive"
    assert classify(REPLACING, _draft("see contract.pdf", _paragraph("see contract.pdf")),
                    own) == "write"


# ------------------------------------------------------------------ while a draft is open

MESSAGE = _at("m", "AXTextArea", 0, 500, 400, 100, "Message", "Lunch at noon")
TYPED = {field_key(MESSAGE): "Lunch at noon"}


def _press_with(
    look: Observation, typed: dict[str, str] | None = None, id: str = "t", **over: object,
) -> str:
    step = {"type": "press", "element_id": id, "effect": "write"}
    return classify(step, look, TYPED if typed is None else typed, **over)


def _beside(role: str, label: str | None, field: Element = MESSAGE) -> Observation:
    return _window(_at("t", role, 0, 0, 100, 20, label), field)


@pytest.mark.parametrize("label", [
    "Skicka", "送信", "Отправить", "Weiter", "Done", "Save", "Go", "Anna Berg", "Skicka länk",
    "Link account", "Copy and skicka", "Add"])
@pytest.mark.parametrize("role", [BUTTON, MENU])
def test_an_unknown_button_asks_only_while_a_draft_is_open(role: str, label: str) -> None:
    look = _beside(role, label)
    assert _press_with(look) == "outward"
    assert _press_with(look, {}) == "write"


@pytest.mark.parametrize("label", [
    "Bold", "Bold (⌘B)", "Italic", "Underline", "Strikethrough", "Bulleted list",
    "Numbered list", "Insert link", "Quote", "Code block", "Font", "Font size", "Text color",
    "Emoji", "Add emoji", "GIF", "Attach files", "Attach a file", "Mention someone", "Undo",
    "Redo", "Copy", "Paste", "Close suggestions", "Expand", "Collapse", "Show formatting"])
def test_a_button_that_only_edits_never_asks(label: str) -> None:
    assert _press_with(_beside(BUTTON, label)) == "write"


@pytest.mark.parametrize("role", [
    ROW, CELL, TEXT, TAB, LINK, "AXTab", "AXMenuBarItem", "AXMenuButton", "AXPopUpButton",
    "AXCheckBox", "AXDisclosureTriangle", "AXTextField", "AXHeading"])
def test_opening_and_choosing_never_ask(role: str) -> None:
    assert _press_with(_beside(role, "Anna Berg")) == "write"


@pytest.mark.parametrize(("field", "effect"), [
    ({"value": "Something the user wrote instead"}, "outward"), ({"value": "Lunch"}, "outward"),
    ({"frame": {}, "value": None}, "outward"),
    ({"label": "Message Anna"}, "outward"),  # the name went with the first letter
    ({"value": ""}, "write"), ({"value": None}, "write"), ({"value": " \n"}, "write"),
    ({"label": "Notes", "value": "The user's own"}, "write")])
def test_the_field_says_whether_a_draft_is_open(field: dict[str, object], effect: str) -> None:
    look = _beside(BUTTON, "Skicka", MESSAGE.model_copy(update=field))
    assert _press_with(look) == effect


def test_a_search_or_an_address_is_no_draft() -> None:
    search = _at("s", "AXSearchField", 0, 0, 90, 20, "Search", "lunch")
    assert _press_with(_beside(BUTTON, "Skicka", search), {field_key(search): "lunch"}) == "write"
    address = _at("a", "AXTextField", 0, 0, 90, 20, "Address", "example.org", parent="bar")
    look = _window(
        _at("bar", "AXToolbar", 0, 0, 500, 30), address, _at("p", "AXWebArea", 0, 40, 900, 900),
        _at("t", BUTTON, 0, 50, 100, 20, "Skicka", parent="p"))
    assert _press_with(look, {field_key(address): "example.org"}) == "write"


def test_a_press_that_ends_on_an_unknown_button_asks_too() -> None:
    caption = _window(_at("o", BUTTON, 0, 0, 100, 40, "Skicka"),
                      _at("t", TEXT, 5, 5, 20, 10, value="Skicka", parent="o"), MESSAGE)
    middle = _window(_at("t", ROW, 0, 0, 300, 40, "Anna Berg"),
                     _at("b", BUTTON, 140, 10, 20, 20, "Skicka", parent="t"), MESSAGE)
    assert _press_with(caption) == _press_with(middle) == "outward"
    focused = _beside(BUTTON, "Skicka").model_copy(update={"focused": "t"})
    assert classify({"type": "key", "keys": "space"}, focused, TYPED) == "outward"


def test_a_list_row_opens_also_when_a_button_lies_all_over_it() -> None:
    chat = _window(_at("t", ROW, 0, 0, 300, 40, "Anna Berg"),
                   _at("b", BUTTON, 0, 0, 300, 40, "Anna Berg", parent="t"),
                   _at("e", BUTTON, 270, 10, 20, 20, "Mute", parent="t"), MESSAGE)
    assert _press_with(chat) == "write"


def test_a_draft_that_is_out_of_sight_counts_in_its_own_app() -> None:
    look = _window(_at("t", BUTTON, 0, 0, 100, 20, "Skicka"))
    assert _press_with(look, draft_app="Mail") == "outward"
    assert _press_with(look, draft_app="Notes") == "write"
    emptied = _beside(BUTTON, "Skicka", MESSAGE.model_copy(update={"value": ""}))
    assert _press_with(emptied, draft_app="Mail") == "write"


# ------------------------------------------------------------------ words of other languages


@pytest.mark.parametrize(("effect", "labels"), [
    ("outward", (
        "Senden", "Jetzt senden", "Absenden", "Abschicken", "Teilen", "Veröffentlichen",
        "Posten", "Envoyer", "Partager", "Publier", "Poster", "Enviar", "Enviar mensaje",
        "Compartir", "Publicar", "Postar", "Compartilhar", "Partilhar",
        "Invia", "Inviare", "Condividi", "Pubblica")),
    ("destructive", (
        "Löschen", "Entfernen", "Kaufen", "Jetzt kaufen", "Bezahlen", "Jetzt zahlen",
        "Bestellen", "Zahlungspflichtig bestellen", "Supprimer", "Effacer", "Retirer",
        "Acheter", "Payer", "Payer maintenant", "Commander", "Eliminar", "Borrar", "Quitar",
        "Comprar", "Pagar", "Realizar pedido", "Excluir", "Apagar", "Remover", "Encomendar",
        "Elimina", "Cancella", "Rimuovi", "Acquista", "Compra", "Paga", "Ordina ora")),
    ("outward", (
        "Merge", "Merge pull request", "Squash and merge", "Deploy", "Deploy to production",
        "Release", "Follow", "Unfollow", "Connect", "Answer", "Hang up", "Create event",
        "Add to cart", "Log out", "Sign out")),
])
def test_clear_words_ask_without_a_draft_too(effect: str, labels: tuple[str, ...]) -> None:
    found = {label: _press_in(_one(BUTTON, label)) for label in labels}
    assert found == dict.fromkeys(labels, effect)


@pytest.mark.parametrize(("role", "labels"), [
    (BUTTON, (
        "Release notes", "Merge cells", "Follow up", "Following", "Connected", "Show answer",
        "View schedule", "Movie poster", "Wing Commander", "First responder", "3 Antworten",
        "Antworten anzeigen", "Zellen teilen", "Ordina per nome", "Zahlen", "Posta",
        "Commandes", "Done", "Go", "Save", "Reposted", "Schedule",
        "Antworten", "Allen antworten", "Répondre", "RÉPONDRE", "Responder a todos",
        "Rispondi")),
    (ROW, (
        "Merge pull request #12 from anna", "Deploy failed on main", "Release 2.1 is out",
        "Poster for the party", "Schedule for Monday", "Follow the link in the mail",
        "Commander Keen", "Answer from Ben", "Connect with Anna")),
    (LINK, ("Release notes", "Follow us on the web", "Schedule for Monday"))])
def test_the_same_words_with_another_meaning_do_not_ask(
        role: str, labels: tuple[str, ...]) -> None:
    found = {label: _press_in(_one(role, label)) for label in labels}
    assert found == dict.fromkeys(labels, "write")
