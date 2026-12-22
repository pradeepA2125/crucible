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
    SEARCH_FIELD_ROLE,
    element_by_id,
    field_key,
    field_text,
    focused_element,
    is_editable,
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
    _SEND: ("send", "post"),
    _SHARE: ("share", "invite", "publish"),
    # "Reply" and "Forward" often only open a draft, and "Submit" may be any form, so the card
    # names the button instead of calling it a message.
    _OUTWARD: ("reply", "submit", "forward", "confirm", "accept", "decline", "maybe", "rsvp",
               "call", "join", "subscribe", "book"),
    _BUY: ("buy", "pay", "purchase", "transfer", "order", "checkout", "donate", "withdraw",
           "check out", "place bid", "place order"),
    _DELETE: ("delete", "remove", "archive", "erase", "discard", "trash", "empty", "uninstall",
              "reset", "replace", "don't save"),
    _DESTRUCTIVE: ("unsubscribe", "leave"),
}
_PHRASES: dict[tuple[str, ...], LabelRule] = {
    tuple(phrase.split()): rule for rule, phrases in _RULES_BY_WORDS.items()
    for phrase in phrases}

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_APOSTROPHES = str.maketrans(dict.fromkeys("\u2019\u2018\u02bc\u00b4`", "'"))

_TEXT_ROLES = frozenset({"AXRow", "AXOutlineRow", "AXCell", "AXStaticText"})
_SHORT_LABEL_WORDS = 3
# Return on one of these opens or renames an item, or runs a search.
_RETURN_IS_LOCAL = frozenset({
    SEARCH_FIELD_ROLE, "AXRow", "AXOutlineRow", "AXCell", "AXTable", "AXOutline", "AXList"})
_COMMAND = frozenset({"cmd"})
_COMMAND_SHIFT = frozenset({"cmd", "shift"})
_NAVIGATION_KEYS = frozenset({
    "escape", "tab", "up", "down", "left", "right", "pageup", "pagedown", "home", "end"})
_COMMAND_KEYS = frozenset({"a", "f", "k", "l", "n", "r", "t", "z"})


def _words(text: str) -> list[str]:
    """Compared the way a person reads them: without capitals, invisible characters, wide
    letters or punctuation."""
    plain = unicodedata.normalize("NFKC", text.translate(_APOSTROPHES))
    visible = "".join(char for char in plain if unicodedata.category(char) != "Cf")
    return _WORD.findall(visible.casefold())


def control_names(element: Element) -> list[str]:
    """What a control is called: its label and its value, leaving out a text without a word and
    a value that is only a number (a checkbox's state)."""
    names = [element.label] if element.label and _words(element.label) else []
    if element.value and not element.secure:
        words = _words(element.value)
        if words and not all(word.isdecimal() for word in words):
            names.append(element.value)
    return names


def _rule_for_text(text: str, *, only_if_short: bool) -> LabelRule | None:
    words = _words(text)
    if only_if_short and len(words) > _SHORT_LABEL_WORDS:
        return None
    found = {rule for phrase, rule in _PHRASES.items()
             if any(tuple(words[start:start + len(phrase)]) == phrase
                    for start in range(len(words)))}
    return next((rule for rule in _PRECEDENCE if rule in found), None)


def label_rule(element: Element) -> LabelRule | None:
    """The rule a press on this element falls under, or None when its name says nothing."""
    if is_editable(element):  # a press only puts the cursor there
        return None
    # A row can hold any sentence; only a short one is the name of an action.
    only_if_short = element.role in _TEXT_ROLES
    found = {_rule_for_text(name, only_if_short=only_if_short)
             for name in control_names(element)}
    return next((rule for rule in _PRECEDENCE if rule in found), None)


def _press_effect(element: Element) -> Effect:
    rule = label_rule(element)
    if rule is not None:
        return rule.effect
    is_named = bool(control_names(element))
    is_plain = element.role in _TEXT_ROLES or is_editable(element)
    return "write" if is_named or is_plain else "outward"


@dataclass(frozen=True)
class Chord:
    key: str
    modifiers: frozenset[str]


def parse_chord(keys: object) -> Chord | None:
    if not isinstance(keys, str) or not keys:
        return None
    *modifiers, key = keys.lower().split("+")
    return Chord(key, frozenset(modifiers))


def _overwrite_effect(
    field: Element, observation: Observation, typed: Mapping[str, str],
) -> Effect:
    """For a step that can remove everything in a field."""
    present = field_text(observation, field).strip()
    is_own = present == typed.get(field_key(field), "").strip()
    return "write" if not present or is_own else "destructive"


def _key_effect(
    chord: Chord | None, observation: Observation, typed: Mapping[str, str],
) -> Effect:
    focused = focused_element(observation)
    if chord is None or not chord.modifiers <= _COMMAND_SHIFT:
        return "outward"
    if chord.key == "return":
        is_local = focused is not None and focused.role in _RETURN_IS_LOCAL
        return "write" if is_local else "outward"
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
        return _press_effect(focused)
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
        return _press_effect(element)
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
    return max(_RANKS[judged], _RANKS[declared])[1]
