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


def _look(*elements: Element, focused: str | None = None) -> Observation:
    return Observation.model_validate(
        {"app": {"name": "Mail"}, "elements": list(elements), "focused": focused})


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
