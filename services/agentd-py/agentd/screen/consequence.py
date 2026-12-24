"""What one step would do, for the countdown before it: whether it sends, deletes, shares or pays,
and which text it is about."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from agentd.screen.effects import (
    Chord,
    Kind,
    can_hold_a_draft,
    has_open_draft,
    parse_chord,
    press_target,
)
from agentd.screen.paying import may_pay
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    FieldText,
    element_by_id,
    field_key,
    focused_element,
    has_same_text,
    is_editable,
    list_with_cursor,
    read_field,
    selected_items,
    without_unread_count,
)


@dataclass(frozen=True)
class Consequence:
    kind: Kind
    pays: bool  # or may: such a step is left to the user
    window: tuple[str, str]  # app and title
    text: str = ""  # the message it sends, the text it replaces, or the items it deletes

    def is_repeat_of(self, earlier: Consequence) -> bool:
        """The very same message to the same place."""
        return bool(self.text) and self == earlier


def consequence_of(
    step: Mapping[str, object], look: Observation, typed: Mapping[str, str],
    last_typed: str | None = None,
) -> Consequence:
    """`typed` and `last_typed`: what the operator put into which field, and into which last."""
    kind, field = _kind_and_field(step, look, typed, last_typed)
    text = read_field(look, field).text.strip() if field is not None and not field.secure else ""
    if kind == "delete" and not text:
        within = list_with_cursor(look) if step["type"] == "key" else None
        text = "\n".join(item.text for item in selected_items(look, within))
    return Consequence(kind, kind == "buy" or may_pay(step, look, typed), window_of(look), text)


def window_of(look: Observation) -> tuple[str, str]:
    return look.app.bundle_id or look.app.name, one_line(
        without_unread_count(look.window.title or ""))


def _kind_and_field(
    step: Mapping[str, object], look: Observation, typed: Mapping[str, str],
    last_typed: str | None,
) -> tuple[Kind, Element | None]:
    if step["type"] == "key":
        focused = focused_element(look)
        kind = _key_kind(parse_chord(step["keys"]), focused, last_typed is not None)
        return kind, focused if focused is not None and is_editable(focused) else None
    element = element_by_id(look, step["element_id"])
    if element is None:
        return "other", None
    if step["type"] == "type":
        return "replace" if step.get("replace") else "other", element
    kind = press_target(look, element, has_draft=has_open_draft(look, typed)).kind
    return kind, message_to_send(look, element, last_typed, typed) if kind == "send" else None


def _key_kind(chord: Chord | None, focused: Element | None, has_typed: bool) -> Kind:
    if chord is None:
        return "other"
    if chord.key == "delete" and chord.modifiers <= {"cmd"}:
        return "delete"
    if chord == Chord("d", frozenset({"cmd", "shift"})):
        return "send"
    is_in_field = focused is not None and is_editable(focused)
    # With the cursor somewhere else Return presses whatever button is the default one.
    is_message = is_in_field or (focused is None and has_typed)
    return "send" if chord.key == "return" and is_message else "other"


_Fields = list[tuple[Element, FieldText]]


def message_to_send(
    observation: Observation, element: Element, last_typed: str | None, typed: Mapping[str, str],
) -> Element | None:
    """The field that a press on this element sends. None for a press that sends nothing, or
    when it can't be told which field it is."""
    if press_target(observation, element).kind != "send":
        return None
    candidates = _message_candidates(observation, _filled_fields(observation), last_typed, typed)
    return candidates[0] if len(candidates) == 1 else None


def _filled_fields(observation: Observation) -> _Fields:
    """The fields with text. One that couldn't be read is among them, except in a look that was
    cut short: there every empty field is one."""
    fields = [(element, read_field(observation, element))
              for element in observation.elements if is_editable(element) and not element.secure]
    return [(element, content) for element, content in fields
            if content.text.strip() or not (content.is_complete or observation.truncated)]


def _message_candidates(
    observation: Observation, fields: _Fields, last_typed: str | None, typed: Mapping[str, str],
) -> list[Element]:
    """The field with the cursor, else the one last typed into: several when they can't be told
    apart. A search, an address or a subject is never a message."""
    messages = [(element, content) for element, content in fields
                if can_hold_a_draft(observation, element)]
    focused = [element for element, _ in messages if element.id == observation.focused]
    if focused:
        return focused
    same_name = [(element, content) for element, content in messages
                 if field_key(element) == last_typed]
    if len(same_name) > 1 and last_typed is not None:
        text = typed.get(last_typed, "")
        same_text = [element for element, content in same_name
                     if has_same_text(content.text, text)]
        if len(same_text) == 1:
            return same_text
    return [element for element, _ in same_name]
