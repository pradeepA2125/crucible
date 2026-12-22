"""What an acting step does to the world, decided by code. `outward` and `destructive` steps
wait for the user's approval, so whatever can't be judged counts as `outward`. The model's own
declaration can raise the result and never lower it."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import (
    PRESSABLE_ROLES,
    SEARCH_FIELD_ROLE,
    Point,
    click_point,
    element_by_id,
    elements_around,
    elements_inside,
    field_key,
    focused_element,
    is_editable,
    may_miss_children,
    place_of,
    read_field,
    texts_inside,
)

Effect = Literal["read", "write", "outward", "destructive"]
CardKind = Literal["send", "delete", "buy", "share", "other"]

_RANKS: dict[str, tuple[int, Effect]] = {
    "read": (0, "read"), "write": (1, "write"),
    "outward": (2, "outward"), "destructive": (3, "destructive")}


@dataclass(frozen=True)
class LabelRule:
    effect: Effect
    kind: CardKind


_SEND = LabelRule("outward", "send")
_SHARE = LabelRule("outward", "share")
_OUTWARD = LabelRule("outward", "other")
_BUY = LabelRule("destructive", "buy")
_DELETE = LabelRule("destructive", "delete")
_DESTRUCTIVE = LabelRule("destructive", "other")
# Which rule wins when a label matches several, strongest first.
_PRECEDENCE = (_BUY, _DELETE, _DESTRUCTIVE, _SEND, _SHARE, _OUTWARD)

# The one place that says what a word on a control means: its effect and its card.
_RULES_BY_WORDS: dict[LabelRule, tuple[str, ...]] = {
    _SEND: ("send", "post", "resend", "tweet"),
    _SHARE: ("share", "invite", "publish"),
    # "Reply" and "Forward" often only open a draft, and "Submit" may be any form, so the card
    # names the button instead of calling it a message.
    _OUTWARD: ("reply", "submit", "forward", "confirm", "accept", "decline", "maybe", "rsvp",
               "call", "join", "subscribe", "book", "comment", "ok", "okay", "yes", "continue",
               "agree", "allow", "approve", "sign", "authorize", "authorise"),
    _BUY: ("buy", "pay", "purchase", "transfer", "order", "checkout", "donate", "withdraw",
           "bid", "reorder", "upgrade", "check out", "place bid", "place order"),
    _DELETE: ("delete", "remove", "archive", "erase", "discard", "trash", "empty", "uninstall",
              "reset", "replace", "bin", "overwrite", "clear", "cut", "revert",
              "don't save", "dont save", "do not save"),
    _DESTRUCTIVE: ("unsubscribe", "leave", "close account"),
}
_PHRASES: dict[tuple[str, ...], LabelRule] = {
    tuple(phrase.split()): rule for rule, phrases in _RULES_BY_WORDS.items()
    for phrase in phrases}

# Ordinary in a sentence, so they name an action only in a label of a few words.
_WEAK_WORDS = frozenset({
    "ok", "okay", "yes", "continue", "agree", "allow", "approve", "sign", "upgrade", "comment",
    "clear", "cut", "revert", "order", "book", "call", "join", "maybe", "reset", "replace",
    "leave", "empty"})
_WEAK_LABEL_WORDS = 4

_WORD = re.compile(r"\d+|[^\W\d_]+(?:'[^\W\d_]+)*")
_CAMEL_CASE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_APOSTROPHES = str.maketrans(dict.fromkeys("\u2019\u2018\u02bc\u00b4`", "'"))

_ROW_ROLES = frozenset({"AXRow", "AXOutlineRow", "AXCell"})
_TEXT_ROLES = _ROW_ROLES | {"AXStaticText"}
_CONTROL_ROLES = PRESSABLE_ROLES | {
    "AXRadioButton", "AXTab", "AXMenuBarItem", "AXDisclosureTriangle", "AXSwitch", "AXSlider"}
_SHORT_LABEL_WORDS = 3
# Return on one of these opens or renames an item, or runs a search.
_RETURN_IS_LOCAL = frozenset({
    SEARCH_FIELD_ROLE, "AXRow", "AXOutlineRow", "AXCell", "AXTable", "AXOutline", "AXList"})
_COMMAND = frozenset({"cmd"})
_COMMAND_SHIFT = frozenset({"cmd", "shift"})
_NAVIGATION_KEYS = frozenset({
    "escape", "tab", "up", "down", "left", "right", "pageup", "pagedown", "home", "end"})
_COMMAND_KEYS = frozenset({"a", "f", "k", "l", "n", "r", "t", "z"})


def _plain(text: str) -> str:
    """Without invisible characters and wide letters, which a person can't tell apart."""
    text = unicodedata.normalize("NFKC", text.translate(_APOSTROPHES))
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def _words(text: str) -> list[str]:
    return _WORD.findall(_plain(text).casefold())


def control_names(element: Element) -> list[str]:
    """What a control is called: its label and its value, leaving out a text without a word and
    a value that is only a number (a checkbox's state)."""
    names = [element.label] if element.label and _words(element.label) else []
    if element.value and not element.secure:
        words = _words(element.value)
        if words and not all(word.isdecimal() for word in words):
            names.append(element.value)
    return names


@dataclass(frozen=True)
class _Match:
    rule: LabelRule
    is_weak: bool
    is_first: bool  # the text starts with it


def _matches(text: str) -> list[_Match]:
    # "sendMessage" is two words in the second reading.
    readings = (_words(text), _words(_CAMEL_CASE.sub(" ", _plain(text))))
    return [_Match(rule, _WEAK_WORDS.issuperset(phrase), start == 0)
            for phrase, rule in _PHRASES.items()
            for reading in readings for start in range(len(reading))
            if tuple(reading[start:start + len(phrase)]) == phrase]


def _strongest(matches: list[_Match]) -> LabelRule | None:
    found = {match.rule for match in matches}
    return next((rule for rule in _PRECEDENCE if rule in found), None)


def _label_rule(label: str, element: Element) -> LabelRule | None:
    length = len(_words(label))
    # A row can hold any sentence; only a short one is the name of an action.
    if element.role in _TEXT_ROLES and length > _SHORT_LABEL_WORDS:
        return None
    return _strongest([match for match in _matches(label)
                       if not match.is_weak or length <= _WEAK_LABEL_WORDS])


def _row_text_rule(text: str) -> LabelRule | None:
    """For one of the texts in an unlabelled row: "Delete account" is an action, "Order
    shipped" or "Please send" the subject of a mail."""
    if len(_words(text)) > _SHORT_LABEL_WORDS:
        return None
    return _strongest([match for match in _matches(text)
                       if match.is_first and not match.is_weak])


@dataclass(frozen=True)
class PressTarget:
    """What a press comes down to: the strongest of everything it may hit."""
    element: Element
    effect: Effect
    name: str | None  # the text it was judged by
    rule: LabelRule | None = None

    @property
    def strength(self) -> tuple[int, int]:
        precedence = -_PRECEDENCE.index(self.rule) if self.rule else -len(_PRECEDENCE)
        return _RANKS[self.effect][0], precedence


def _is_wordless_text(element: Element) -> bool:
    """An icon: it shows something, but nothing that can be read."""
    text = f"{element.label or ''}{element.value or ''}".strip()
    return bool(text) and not _words(text)


def _own_target(observation: Observation, element: Element) -> PressTarget:
    """The element judged by its own names, or by the text in it when it has none."""
    names = control_names(element)
    if is_editable(element):  # a press only puts the cursor there
        return PressTarget(element, "write", names[0] if names else None)
    texts = [] if names else [text for text in texts_inside(observation, element) if _words(text)]
    caption = names[0] if names else " ".join(texts) or None
    if element.role in _ROW_ROLES and not names:
        rules = [(text, _row_text_rule(text)) for text in texts]
    else:
        rules = [(name, _label_rule(name, element)) for name in names or [caption or ""]]
    ruled = [PressTarget(element, rule.effect, name, rule) for name, rule in rules if rule]
    if ruled:
        return max(ruled, key=lambda target: target.strength)
    is_plain = element.role in _TEXT_ROLES and not _is_wordless_text(element)
    return PressTarget(element, "write" if names or is_plain else "outward", caption)


def _controls_hit(observation: Observation, element: Element) -> list[Element]:
    """The controls a press on something else can end up on: one that holds it, one that lies
    where the click lands, and any in it. Those in a row with a name don't count: a star at its
    edge doesn't make opening it a risk."""
    point = click_point(observation, element)
    held = {other.id for other in elements_around(observation, element)}
    is_named_row = element.role in _ROW_ROLES and bool(
        control_names(element) or any(map(_words, texts_inside(observation, element))))
    if not is_named_row:
        held.update(other.id for other in elements_inside(observation, element))
    return [other for other in observation.elements
            if other.role in PRESSABLE_ROLES and other.id != element.id
            and (other.id in held or _covers(other, point))]


def _covers(element: Element, point: Point | None) -> bool:
    place = place_of(element)
    return place is not None and point is not None and place.covers(point)


def press_target(observation: Observation, element: Element) -> PressTarget:
    own = _own_target(observation, element)
    if is_editable(element) or (element.role in _CONTROL_ROLES and control_names(element)):
        return own
    targets = [own, *(_own_target(observation, control)
                      for control in _controls_hit(observation, element))]
    # Without a place, or in a listing that ended inside it, a control in it can't be ruled out.
    if place_of(element) is None or may_miss_children(observation, element):
        targets.append(PressTarget(element, "outward", own.name))
    return max(targets, key=lambda target: target.strength)


@dataclass(frozen=True)
class Chord:
    key: str
    modifiers: frozenset[str]


def parse_chord(keys: object) -> Chord | None:
    if not isinstance(keys, str) or not keys:
        return None
    *modifiers, key = keys.lower().split("+")
    return Chord(key, frozenset(modifiers))


def _stronger(one: Effect, other: Effect) -> Effect:
    return max(_RANKS[one], _RANKS[other])[1]


def _overwrite_effect(
    field: Element, observation: Observation, typed: Mapping[str, str],
) -> Effect:
    """For a step that can remove everything in a field."""
    present = read_field(observation, field)
    text = present.text.strip()
    is_own = text == typed.get(field_key(field), "").strip()
    return "write" if present.is_complete and (not text or is_own) else "destructive"


def _key_effect(
    chord: Chord | None, observation: Observation, typed: Mapping[str, str],
) -> Effect:
    focused = focused_element(observation)
    if chord is None or not chord.modifiers <= _COMMAND_SHIFT:
        return "outward"
    if chord.key == "return":
        if focused is None or is_editable(focused) or focused.role in _RETURN_IS_LOCAL:
            is_local = focused is not None and focused.role in _RETURN_IS_LOCAL
            return "write" if is_local else "outward"
        # It presses the focused control or the default button.
        return _stronger("outward", press_target(observation, focused).effect)
    if chord.key == "delete":
        if chord.modifiers == _COMMAND_SHIFT:  # empties the Trash or the browsing data
            return "destructive"
        if focused is None or not is_editable(focused):
            return "destructive"
        # With the whole text selected before it (⌘A), one key wipes the field.
        return _overwrite_effect(focused, observation, typed)
    if chord == Chord("space", frozenset()) and focused is not None:
        if is_editable(focused):
            return _overwrite_effect(focused, observation, typed)
        return press_target(observation, focused).effect
    is_harmless = (chord.key in _NAVIGATION_KEYS if not chord.modifiers
                   else "cmd" in chord.modifiers and chord.key in _COMMAND_KEYS)
    # ⇧⌘D sends in Mail; every other chord left here is one the helper doesn't know.
    return "write" if is_harmless else "outward"


def _type_effect(
    step: Mapping[str, object], field: Element, observation: Observation,
    typed: Mapping[str, str],
) -> Effect:
    return _overwrite_effect(field, observation, typed) if step.get("replace") else "write"


def _judge(
    step: Mapping[str, object], observation: Observation, typed: Mapping[str, str],
) -> Effect:
    kind = step.get("type")
    if kind == "open_app":
        return "read"
    if kind == "key":
        return _key_effect(parse_chord(step.get("keys")), observation, typed)
    element = element_by_id(observation, step.get("element_id"))
    if element is None:
        return "outward"
    if kind == "press":
        return press_target(observation, element).effect
    if kind == "type":
        return _type_effect(step, element, observation, typed)
    return "read" if kind == "scroll" else "outward"


def classify(
    step: Mapping[str, object], observation: Observation, typed: Mapping[str, str],
) -> Effect:
    """`typed` maps a field's `field_key` to the text the operator put there."""
    judged = _judge(step, observation, typed)
    declared = step.get("effect")
    if not isinstance(declared, str) or declared not in _RANKS:
        return judged
    return _stronger(judged, _RANKS[declared][1])
