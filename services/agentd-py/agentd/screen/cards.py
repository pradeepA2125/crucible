"""The approval card for one step. Everything on it is read from the app or fixed by code; the
model's own words never reach it. The one thing taken from the step is what it would put into the
app, such as a text that replaces the user's."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from uuid import uuid4

from agentd.screen.effects import (
    CardKind as CardKind,
)
from agentd.screen.effects import (
    Chord,
    Effect,
    control_names,
    label_rule,
    parse_chord,
)
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    SEARCH_FIELD_ROLE,
    element_by_id,
    field_key,
    field_text,
    focused_element,
    is_editable,
    place_of,
    selected_items,
)
from agentd.trust.invisible import render_visible

MAX_FACT_FIELDS = 6
MAX_LISTED_ITEMS = 20
MAX_TEXT_CHARS = 4_000
_MAX_NAME_CHARS = 60
_SHORTENED = " (shortened: check the rest in the app)"
_NO_TEXT = "An item without text"
_MAY_BE_MORE = "The window couldn't be read completely, so there may be more than this."
_NO_MESSAGE = ("Message", "Couldn't be read: check it in the app")

Fact = tuple[str, str]
_JOINERS = re.compile("([\u200c\u200d])")
_LEADING_UNREAD = re.compile(r"^\(\d+\) ")
_NEW_ITEMS = re.compile(r" - \d+ new items?(?= - |$)")
_KEY_NAMES = {"pageup": "Page Up", "pagedown": "Page Down"}


@dataclass(frozen=True)
class ApprovalCard:
    id: str
    kind: CardKind
    title: str
    approve: str
    reject: str
    app: str
    facts: tuple[Fact, ...]
    content: tuple[str, ...]
    rect: dict[str, object] | None
    note: str = ""
    # Affected but only counted on the card. Never sent; a change in it still asks again.
    unlisted: tuple[str, ...] = ()

    def fingerprint(self) -> str:
        """The same for two cards that ask the user the same thing."""
        # By its place too: an app can name one of its fields "Window".
        facts = [(label, _without_unread_count(value) if (at, label) == (1, "Window") else value)
                 for at, (label, value) in enumerate(self.facts)]
        asked = [self.kind, self.title, self.approve, self.reject, self.app, facts,
                 self.content, self.unlisted]
        return hashlib.sha256(json.dumps(asked).encode()).hexdigest()

    def to_payload(self) -> dict[str, object]:
        return {"id": self.id, "kind": self.kind, "title": self.title, "approve": self.approve,
                "reject": self.reject, "app": self.app,
                "facts": [list(fact) for fact in self.facts], "content": list(self.content),
                "rect": self.rect, "note": self.note}


def _without_unread_count(title: str) -> str:
    return _NEW_ITEMS.sub("", _LEADING_UNREAD.sub("", title))


# ---------------------------------------------------------------- text


def _visible(text: str) -> str:
    """Text direction marks and other invisible characters could make the card read differently
    from what is sent. The two joiners stay: emoji and several scripts need them."""
    return "".join(part if _JOINERS.fullmatch(part) else render_visible(part)
                   for part in _JOINERS.split(text))


def _shown(text: str, *, was_cut: bool = False) -> str:
    is_cut = was_cut or len(text) > MAX_TEXT_CHARS
    return _visible(text[:MAX_TEXT_CHARS]) + (_SHORTENED if is_cut else "")


def _name(text: str) -> str:
    """A label as it stands in a title or on a button: one line, without a closing ellipsis."""
    return one_line(_visible(text), _MAX_NAME_CHARS).rstrip(" .…:") or one_line(_visible(text))


# ---------------------------------------------------------------- what the step acts on


@dataclass(frozen=True)
class _Subject:
    """What the user is asked about: the control or key, and the facts that name it."""
    kind: CardKind
    title: str  # for the kind "other"
    label: str  # for the kind "delete"
    facts: tuple[Fact, ...]
    element: Element | None
    lost_field: Element | None = None  # the field whose text can be lost


def _press_subject(element: Element) -> _Subject:
    rule = label_rule(element)
    names = control_names(element)
    label = _name(names[0]) if names else ""
    return _Subject(
        kind=rule.kind if rule else "other",
        title=f"Press “{label}”?" if names else "Press a button with no name?",
        label=label,
        facts=(("Button", _shown(", ".join(names)) if names else "No name"),),
        element=element)


def _chord_name(chord: Chord | None) -> str:
    if chord is None:
        return "Unknown key"
    signs = "".join(sign for name, sign in (("shift", "⇧"), ("cmd", "⌘"))
                    if name in chord.modifiers)
    return signs + _KEY_NAMES.get(chord.key, one_line(chord.key.capitalize(), _MAX_NAME_CHARS))


def _key_kind(chord: Chord | None, focused: Element | None, has_typed: bool) -> CardKind:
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


def _key_subject(
    keys: object, focused: Element | None, last_typed: str | None,
) -> _Subject:
    chord = parse_chord(keys)
    name = _visible(_chord_name(chord))
    fact = ("Key", name)
    if chord == Chord("space", frozenset()) and focused is not None and not is_editable(focused):
        pressed = _press_subject(focused)
        return replace(pressed, facts=(fact, *pressed.facts))
    can_wipe = chord is not None and (
        (chord.key == "delete" and chord.modifiers <= {"cmd"})
        or chord == Chord("space", frozenset()))
    is_in_field = focused is not None and is_editable(focused)
    return _Subject(
        kind=_key_kind(chord, focused, last_typed is not None), title=f"Press “{name}”?",
        label="Delete", facts=(fact,), element=focused,
        lost_field=focused if can_wipe and is_in_field else None)


def _type_subject(step: Mapping[str, object], field: Element) -> _Subject:
    text = step.get("text")
    name = _name(field.label) if field.label else "Text"
    is_replacing = bool(step.get("replace"))
    return _Subject(
        kind="delete" if is_replacing else "other", title=f"Type into “{name}”?",
        label="Replace",
        facts=(("Field", name), ("New text", _shown(text) if isinstance(text, str) else "")),
        element=field, lost_field=field if is_replacing else None)


def _subject(
    step: Mapping[str, object], observation: Observation, last_typed: str | None,
) -> _Subject:
    kind = step.get("type")
    if kind == "key":
        return _key_subject(step.get("keys"), focused_element(observation), last_typed)
    element = element_by_id(observation, step.get("element_id"))
    if kind == "press" and element is not None:
        return _press_subject(element)
    if kind == "type" and element is not None:
        return _type_subject(step, element)
    app = step.get("app")
    if kind == "open_app" and isinstance(app, str):
        return _Subject("other", f"Open “{_name(app)}”?", "", (), None)
    return _Subject("other", "Go on with this step?", "", (), element)


# ---------------------------------------------------------------- content and facts


def _filled_fields(observation: Observation) -> list[tuple[Element, str]]:
    fields = [(element, field_text(observation, element))
              for element in observation.elements if is_editable(element)]
    return [(element, text) for element, text in fields if text.strip()]


def _message_field(
    observation: Observation, fields: list[tuple[Element, str]], last_typed: str | None,
) -> Element | None:
    """The field with the cursor, else the one last typed into. A search is never a message."""
    candidates = [element for element, _ in fields if element.role != SEARCH_FIELD_ROLE]
    focused = next((element for element in candidates if element.id == observation.focused), None)
    return focused or next(
        (element for element in candidates if field_key(element) == last_typed), None)


def _field_facts(fields: list[tuple[Element, str]]) -> tuple[Fact, ...]:
    facts = [(_name(element.label) if element.label else "Text",
              _shown(text, was_cut=element.clipped))
             for element, text in fields[:MAX_FACT_FIELDS]]
    more = len(fields) - MAX_FACT_FIELDS
    if more > 0:
        facts.append(("Not shown", f"{more} more filled field{'s' if more > 1 else ''}"))
    return tuple(facts)


def _listed(items: list[str]) -> tuple[str, ...]:
    listed = [_shown(item) if item else _NO_TEXT for item in items[:MAX_LISTED_ITEMS]]
    more = len(items) - MAX_LISTED_ITEMS
    return (*listed, f"and {more} more") if more > 0 else tuple(listed)


# ---------------------------------------------------------------- the card


def _wording(subject: _Subject, item_count: int) -> tuple[str, str, str]:
    """Title, approve and reject."""
    if subject.kind == "send":
        return "Send this message?", "Send", "Don't send"
    if subject.kind == "buy":
        return "Pay for this?", "Pay", "Don't pay"
    if subject.kind == "share":
        return "Share this?", "Share", "Don't share"
    if subject.kind == "delete":
        if subject.lost_field is not None:
            what = "this text"
        elif item_count:
            what = f"{item_count} item{'s' if item_count > 1 else ''}"
        else:
            what = "this"
        is_one_word = len(subject.label.split()) == 1
        title = f"{subject.label} {what}?" if is_one_word else f"“{subject.label}” for {what}?"
        return title, subject.label, "Keep"
    approve = {"Press": "Press it", "Type": "Type it", "Open": "Open it"}.get(
        subject.title.split()[0], "Go on")
    return subject.title, approve, "Don't"


def build_card(
    step: Mapping[str, object], observation: Observation, effect: Effect, *,
    last_typed: str | None = None,
) -> ApprovalCard:
    """`last_typed` is the `field_key` of the field the operator typed into last."""
    subject = _subject(step, observation, last_typed)
    fields = _filled_fields(observation)
    is_about_items = (effect == "destructive" and subject.kind != "send"
                      and subject.lost_field is None)
    items = selected_items(observation) if is_about_items else []
    quoted = subject.lost_field
    if quoted is None and not is_about_items:
        quoted = _message_field(observation, fields, last_typed)
    content = _listed(items)
    quoted_text = field_text(observation, quoted) if quoted else ""
    if quoted is not None and quoted_text:
        content = (_shown(quoted_text, was_cut=quoted.clipped),)

    others = [(element, text) for element, text in fields if element is not quoted]
    facts: list[Fact] = [("App", _name(observation.app.name))]
    if observation.window.title:
        facts.append(("Window", _shown(one_line(observation.window.title))))
    facts += [*subject.facts, *_field_facts(others)]
    if subject.kind == "send" and not content:
        facts.append(_NO_MESSAGE)

    title, approve, reject = _wording(subject, len(items))
    place = place_of(subject.element) if subject.element else None
    return ApprovalCard(
        id=uuid4().hex, kind=subject.kind, title=title, approve=approve, reject=reject,
        app=_name(observation.app.name), facts=tuple(facts), content=content,
        rect=place.to_payload() if place else None,
        note=_MAY_BE_MORE if is_about_items and observation.truncated else "",
        unlisted=(*items[MAX_LISTED_ITEMS:],
                  *(text for _, text in others[MAX_FACT_FIELDS:])))
