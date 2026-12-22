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


# ---------------------------------------------------------------- what a press hits (R26)


def _at(id: str, role: str, x: float, y: float, width: float, height: float,
        label: str | None = None, value: str | None = None, **over: object) -> Element:
    return _element(role, label, value, id=id,
                    frame={"x": x, "y": y, "width": width, "height": height}, **over)


def _press_in(look: Observation, id: str = "t") -> str:
    return classify({"type": "press", "element_id": id}, look, {})


def _keyed(look: Observation, id: str) -> str:
    keyed = look.model_copy(update={"focused": id})
    return classify({"type": "key", "keys": "space"}, keyed, {})


@pytest.mark.parametrize("elements,effect", [
    # An unlabelled cell holding a Send button.
    ([_at("t", "AXCell", 0, 0, 100, 20), _at("b", "AXButton", 40, 2, 20, 16, "Send")],
     "outward"),
    # An unlabelled row holding the text of an action.
    ([_at("t", "AXRow", 0, 0, 100, 20),
      _at("s", "AXStaticText", 5, 2, 60, 16, value="Delete account")], "destructive"),
    # A named group holding a Send button at its edge.
    ([_at("t", "AXGroup", 0, 0, 100, 20, "Composer"),
      _at("b", "AXButton", 80, 2, 20, 16, "Send")], "outward"),
    # A long text that is a button's caption, with the name on the button or only in the text.
    ([_at("b", "AXButton", 0, 0, 100, 20, "Send the report to everyone now"),
      _at("t", "AXStaticText", 5, 2, 90, 16, value="Send the report to everyone now")],
     "outward"),
    ([_at("b", "AXButton", 0, 0, 100, 20),
      _at("t", "AXStaticText", 5, 2, 90, 16, value="Delete the report for everyone now")],
     "destructive"),
    # A text that is only an icon.
    ([_at("t", "AXStaticText", 0, 0, 20, 20, value="➤")], "outward"),
    # Unnamed controls inside or around it.
    ([_at("t", "AXCell", 0, 0, 100, 20), _at("b", "AXButton", 80, 2, 16, 16)], "outward"),
    ([_at("l", "AXLink", 0, 0, 100, 20), _at("t", "AXImage", 5, 2, 9, 9, "Logo")], "outward"),
    # A named row with a control where the click lands.
    ([_at("t", "AXRow", 0, 0, 100, 20, "Ann: lunch at noon today"),
      _at("b", "AXButton", 45, 2, 10, 16, "Delete")], "destructive"),
])
def test_a_press_is_judged_by_what_it_hits(elements: list[Element], effect: str) -> None:
    look = _look(*elements)
    assert _press_in(look) == effect
    assert _keyed(look, "t") == effect


def test_ordinary_navigation_stays_a_write() -> None:
    mail = _look(
        _at("t", "AXRow", 0, 0, 300, 40),
        _at("s1", "AXStaticText", 5, 2, 90, 16, value="Ann Lee"),
        _at("s2", "AXStaticText", 5, 20, 250, 16, value="Please send me the report"),
        _at("s3", "AXStaticText", 250, 2, 40, 16, value="10:30"),
        _at("n", "AXRow", 0, 40, 300, 40),
        _at("b", "AXButton", 270, 50, 20, 20))
    starred = _look(
        _at("t", "AXRow", 0, 0, 300, 40, "Ann Lee, Please send me the report"),
        _at("b", "AXButton", 275, 10, 20, 20))
    slack = _look(
        _at("t", "AXRow", 0, 0, 300, 40, "Ann: can you delete the old draft?"),
        _at("s", "AXStaticText", 5, 2, 200, 30, value="can you delete the old draft?"),
        _at("b", "AXButton", 275, 2, 20, 20))
    link = _look(_at("t", "AXLink", 0, 0, 300, 20, "Why the talks will continue next week"))
    clock = _look(_at("t", "AXStaticText", 0, 0, 30, 20, value="10:30"))
    for look in (mail, starred, slack, link, clock):
        assert _press_in(look) == "write"


def test_a_row_cut_off_by_its_list_is_clicked_in_the_middle_of_what_shows() -> None:
    row = _at("t", "AXRow", 0, 80, 100, 100, "Ann: lunch at noon today")
    delete = _at("b", "AXButton", 40, 82, 20, 16, "Delete")  # not over the row's own centre
    whole = _look(_at("a", "AXScrollArea", 0, 0, 100, 300), row, delete)
    cut = _look(_at("a", "AXScrollArea", 0, 0, 100, 100), row, delete)
    assert _press_in(whole) == "write"
    assert _press_in(cut) == "destructive"


def test_what_a_press_hits_can_be_unknown() -> None:
    row = _at("t", "AXRow", 0, 0, 100, 20, "Ann: lunch at noon today")
    after = _at("n", "AXRow", 0, 20, 100, 20, "Bob: see you at the station")
    # The listing ended inside the row, so a control in it can be missing.
    assert _press_in(_look(row, truncated=True)) == "outward"
    assert _press_in(_look(row, after, truncated=True)) == "write"
    assert _press_in(_look(row.model_copy(update={"frame": {}}))) == "outward"


# ---------------------------------------------------------------- can't tell is not empty (R27)

FIELD = _at("t", "AXTextArea", 0, 100, 200, 50)


@pytest.mark.parametrize("look", [
    # Scrolled: the first paragraph starts above the field, or is all above it.
    _look(FIELD, _at("p", "AXStaticText", 0, 90, 200, 30, value="Dear Ann")),
    _look(FIELD, _at("p", "AXStaticText", 0, 60, 200, 20, value="Dear Ann"),
          _at("q", "AXStaticText", 0, 110, 200, 20, value="see you")),
    _look(FIELD, _at("p", "AXLink", 5, 105, 50, 20, "the plan")),
    _look(FIELD, truncated=True),
    _look(FIELD.model_copy(update={"frame": {}})),
    _look(FIELD.model_copy(update={"secure": True})),
], ids=["sticks out", "above", "link", "truncated", "no frame", "secure"])
def test_a_field_that_cannot_be_read_is_not_empty(look: Observation) -> None:
    replacing = {"type": "type", "element_id": "t", "text": "Hi", "replace": True}
    assert classify(replacing, look, {}) == "destructive"
    keyed = look.model_copy(update={"focused": "t"})
    for keys in ("delete", "cmd+delete", "space"):
        assert classify({"type": "key", "keys": keys}, keyed, {}) == "destructive"


def test_text_read_in_parts_is_never_taken_for_the_operators_whole_text() -> None:
    look = _look(FIELD, _at("p", "AXStaticText", 0, 110, 200, 20, value="Hi Ann"))
    step = {"type": "type", "element_id": "t", "text": "Hi", "replace": True}
    assert classify(step, look, {field_key(FIELD): "Hi Ann"}) == "destructive"


def test_an_empty_field_with_neighbours_is_empty() -> None:
    look = _look(FIELD, _at("b", "AXButton", 200, 100, 40, 50, "Send"),
                 _at("c", "AXStaticText", 0, 150, 200, 20, value="Shift+Return for a new line"))
    step = {"type": "type", "element_id": "t", "text": "Hi", "replace": True}
    assert classify(step, look, {}) == "write"


def test_return_on_a_control_is_at_least_as_strong_as_pressing_it() -> None:
    assert _key("return", _element("AXButton", "Delete")) == "destructive"
    assert _key("return", _element("AXButton", "Bold")) == "outward"
