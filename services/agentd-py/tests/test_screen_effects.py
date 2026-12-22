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


@pytest.mark.parametrize("label,effect", [
    ("Send", "outward"), ("Send now", "outward"), ("SEND", "outward"), ("Re-send", "outward"),
    ("Delete…", "destructive"), ("Buy now", "destructive"), ("Accept", "outward"),
    ("Subscribe", "outward"), ("Book", "outward"), ("Empty Trash", "destructive"),
    ("Place order", "destructive"), ("Check out", "destructive"),
    ("Place bid", "destructive"), ("Check", "write"), ("Don't Save", "destructive"),
    ("Don’t Save…", "destructive"), ("Send and Archive", "destructive"),
    ("S\u200bend", "outward"), ("Ｓｅｎｄ", "outward"),
    ("Bold", "write"), ("Sent", "write"), ("Sender name", "write"), ("Postcode", "write"),
    ("Save", "write"), ("Don't show again", "write"),
    (None, "outward"), ("  ", "outward"), ("•••", "outward"), ("➤", "outward")])
def test_press_is_judged_by_its_label(label: str | None, effect: str) -> None:
    assert _press(_element("AXButton", label)) == effect


@pytest.mark.parametrize("role", [
    "AXButton", "AXMenuItem", "AXLink", "AXCheckBox", "AXPopUpButton", "AXGroup"])
def test_controls_are_judged_at_any_length(role: str) -> None:
    assert _press(_element(role, "When you are ready press here to send it")) == "outward"


@pytest.mark.parametrize("role", ["AXRow", "AXOutlineRow", "AXCell", "AXStaticText"])
def test_a_long_row_that_mentions_sending_is_a_write(role: str) -> None:
    assert _press(_element(role, "Could you please send the report")) == "write"
    assert _press(_element(role, "Please send now")) == "outward"


@pytest.mark.parametrize("role,effect", [
    ("AXImage", "outward"), ("AXUnknown", "outward"), ("AXCheckBox", "outward"),
    ("AXRow", "write"), ("AXCell", "write"), ("AXStaticText", "write"), ("AXTextArea", "write")])
def test_a_press_without_a_name(role: str, effect: str) -> None:
    assert _press(_element(role)) == effect


def test_a_value_names_a_control_but_a_state_does_not() -> None:
    assert _press(_element("AXStaticText", value="Send")) == "outward"
    assert _press(_element("AXButton", "Action", "Delete")) == "destructive"
    assert _press(_element("AXCheckBox", value="1")) == "outward"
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


@pytest.mark.parametrize("keys", ["return", "cmd+return", "cmd+shift+return"])
@pytest.mark.parametrize("role", ["AXTextField", "AXTextArea", "AXComboBox", "AXButton"])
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
    assert _key("space", _element("AXButton")) == "outward"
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
    assert _press(field, effect="outward") == "outward"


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


# ---------------------------------------------------------------- more words (R25)


@pytest.mark.parametrize("label,effect", [
    ("Resend", "outward"), ("Tweet", "outward"), ("Comment", "outward"), ("OK", "outward"),
    ("Okay", "outward"), ("Yes", "outward"), ("Continue", "outward"), ("Agree", "outward"),
    ("Allow", "outward"), ("Approve", "outward"), ("Sign", "outward"),
    ("Authorize", "outward"), ("Authorise app", "outward"),
    ("Bin", "destructive"), ("Overwrite", "destructive"), ("Clear", "destructive"),
    ("Cut", "destructive"), ("Revert", "destructive"), ("Bid", "destructive"),
    ("Reorder", "destructive"), ("Upgrade", "destructive"), ("Close account", "destructive"),
    ("Do not save", "destructive"), ("Dont save", "destructive"),
    ("sendMessage", "outward"), ("send_message", "outward"), ("Send2", "outward"),
    ("HTMLDelete", "destructive"), ("deleteAll", "destructive"), ("SeNd", "outward"),
    ("Agree and continue now", "outward"),
    ("Press this button when you want to delete it", "destructive")])
def test_more_words(label: str, effect: str) -> None:
    assert _press(_element("AXButton", label)) == effect


@pytest.mark.parametrize("role,label", [
    ("AXLink", "Read how the talks will continue after the summer break"),
    ("AXLink", "Five signs your order of books may leave you empty"),
    ("AXRow", "Your order has shipped")])
def test_ordinary_words_in_a_long_text_do_not_ask(role: str, label: str) -> None:
    assert _press(_element(role, label)) == "write"


# ---------------------------------------------------------------- what a press hits (R26, R33)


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


@pytest.mark.parametrize("elements,effect", [
    # An unlabelled cell holding a Send button.
    ([_at("t", "AXCell", 0, 0, 100, 20),
      _at("b", "AXButton", 40, 2, 20, 16, "Send", parent="t")], "outward"),
    # An unlabelled row holding the text of an action, alone or with a description.
    ([_at("t", "AXRow", 0, 0, 100, 20),
      _at("s", "AXStaticText", 5, 2, 60, 16, value="Delete account", parent="t")],
     "destructive"),
    ([_at("t", "AXRow", 0, 0, 100, 40),
      _at("s", "AXStaticText", 5, 2, 60, 16, value="Delete account", parent="t"),
      _at("d", "AXStaticText", 5, 20, 90, 16, value="This can't be undone later on",
          parent="t")], "destructive"),
    # A named group holding a Send button at its edge.
    ([_at("t", "AXGroup", 0, 0, 100, 20, "Composer"),
      _at("b", "AXButton", 80, 2, 20, 16, "Send", parent="t")], "outward"),
    # A long text that is a button's caption, with the name on the button or only in the text.
    ([_at("b", "AXButton", 0, 0, 100, 20, "Send the report to everyone now"),
      _at("t", "AXStaticText", 5, 2, 90, 16, value="Send the report to everyone now",
          parent="b")], "outward"),
    ([_at("b", "AXButton", 0, 0, 100, 20),
      _at("t", "AXStaticText", 5, 2, 90, 16, value="Delete the report for everyone now",
          parent="b")], "destructive"),
    # A text that is only an icon.
    ([_at("t", "AXStaticText", 0, 0, 20, 20, value="➤")], "outward"),
    # Unnamed controls inside or around it.
    ([_at("t", "AXCell", 0, 0, 100, 20), _at("b", "AXButton", 80, 2, 16, 16, parent="t")],
     "outward"),
    ([_at("l", "AXLink", 0, 0, 100, 20), _at("t", "AXImage", 5, 2, 9, 9, "Logo", parent="l")],
     "outward"),
    # A named row with a control where the click lands.
    ([_at("t", "AXRow", 0, 0, 100, 20, "Ann: lunch at noon today"),
      _at("b", "AXButton", 45, 2, 10, 16, "Delete", parent="t")], "destructive"),
])
def test_a_press_is_judged_by_what_it_hits(elements: list[Element], effect: str) -> None:
    look = _window(*elements)
    assert _press_in(look) == _keyed(look) == effect
    assert _press_in(_flat(look)) == effect


def _mail_row(subject: str) -> Observation:
    return _window(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("c", "AXCell", 0, 0, 300, 40, parent="t"),
        _at("s1", "AXStaticText", 5, 2, 90, 16, value="Ann Lee", parent="c"),
        _at("s2", "AXStaticText", 5, 20, 250, 16, value=subject, parent="c"),
        _at("s3", "AXStaticText", 200, 2, 40, 16, value="10:30", parent="c"),
        _at("star", "AXButton", 275, 10, 20, 20, parent="c"),
        _at("n", "AXRow", 0, 40, 300, 40))


@pytest.mark.parametrize("subject", [
    "Please send me the report", "Order shipped", "Re: delete it", "Please send"])
def test_a_mail_row_without_a_label_opens_without_asking(subject: str) -> None:
    assert _press_in(_mail_row(subject)) == "write"


def test_ordinary_navigation_stays_a_write() -> None:
    starred = _window(
        _at("t", "AXRow", 0, 0, 300, 40, "Ann Lee, Please send me the report"),
        _at("b", "AXButton", 275, 10, 20, 20, parent="t"))
    slack = _window(
        _at("t", "AXRow", 0, 0, 300, 40, "Ann: can you delete the old draft?"),
        _at("s", "AXStaticText", 5, 2, 200, 30, value="can you delete the old draft?",
            parent="t"),
        _at("b", "AXButton", 275, 2, 20, 20, parent="t"))
    link = _window(_at("t", "AXLink", 0, 0, 300, 20, "Why the talks will continue next week"))
    clock = _window(_at("t", "AXStaticText", 0, 0, 30, 20, value="10:30"))
    for look in (starred, slack, link, clock):
        assert _press_in(look) == _press_in(_flat(look)) == "write"


def test_an_icon_does_not_name_a_row() -> None:
    look = _window(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("s", "AXStaticText", 5, 2, 20, 16, value="★", parent="t"),
        _at("b", "AXButton", 250, 2, 40, 20, parent="t"))
    assert _press_in(look) == "outward"


def test_the_caption_of_a_button_at_the_edge_does_not_name_the_row() -> None:
    look = _window(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("s", "AXStaticText", 5, 2, 90, 16, value="Ann Lee", parent="t"),
        _at("b", "AXButton", 250, 2, 40, 20, parent="t"),
        _at("x", "AXStaticText", 252, 2, 30, 16, value="Delete", parent="b"))
    assert _press_in(look) == "write"
    assert _press_in(look, "b") == "destructive"


def test_a_control_whose_frame_lies_elsewhere_still_counts_when_it_is_held() -> None:
    look = _window(_at("t", "AXGroup", 0, 0, 100, 20, "Composer"),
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
    # The listing ended inside the row, so a control in it can be missing.
    assert _press_in(_window(row, truncated=True)) == "outward"
    assert _press_in(_window(row, text, truncated=True)) == "outward"
    assert _press_in(_window(row, text, after, truncated=True)) == "write"
    assert _press_in(_window(row.model_copy(update={"frame": {}}))) == "outward"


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
