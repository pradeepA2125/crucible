"""The history of a conversation: the messages above the field in which one is written."""
from __future__ import annotations

import re
import unicodedata

from agentd.screen.groups import DIALOG_ROLES, STATE_ROLES, with_groups
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    LIST_ROLES,
    PRESSABLE_ROLES,
    Rect,
    element_by_id,
    elements_around,
    elements_inside,
    is_editable,
    part_text,
    place_of,
    without_unread_count,
)

_SCROLLING_ROLES = LIST_ROLES | {"AXScrollArea"}
# A lower list, such as the recipients of a mail, doesn't scroll.
_MIN_HISTORY_HEIGHT = 0.25
# In a history: when a message was sent, and whether it was read.
_STATES = frozenset((
    "active away busy idle ago sent sending delivered read seen edited typing new unread "
    "today yesterday monday tuesday wednesday thursday friday saturday sunday "
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec").split())
_STATE_FILLERS = frozenset((
    "last just now at a an few is are second seconds sec s min mins minute minutes m "
    "hour hours h day days week weeks am pm on message messages").split())
_TIME = re.compile(r"\d{1,2}:\d{2}")


def history_parts(look: Observation, field: Element) -> list[tuple[Element, str]]:
    """All that is in the history of the conversation with this field, in order. The text is
    empty where it isn't part of what someone wrote: a control, a time or a state."""
    look = with_groups(look)
    own = element_by_id(look, field.id)
    assert own is not None
    window, around = look.elements[0], elements_around(look, own)
    outermost = next((each for each in reversed(around)
                      if each.role in DIALOG_ROLES or each.dialog), window)
    in_field = {own.id, *(part.id for part in elements_inside(look, own))}
    holding = in_field | {each.id for each in around}
    high = [part for part in elements_inside(look, outermost)
            if part.id not in holding and _is_high(part, window) and _shares_column(part, own)]
    histories = ([part for part in high if part.role in _SCROLLING_ROLES]
                 or [part for part in high if part.role == "AXGroup"])
    taken = set(in_field)
    found: list[Element] = []
    for part in histories:
        if part.id not in taken:  # one inside another comes later
            held = elements_inside(look, part)
            taken |= {part.id, *(each.id for each in held)}
            found += held
    return [(part, _written(look, part)) for part in found]


def _written(look: Observation, part: Element) -> str:
    """The names of the senders can be links; buttons are the same in every chat."""
    if part.secure or part.role in (PRESSABLE_ROLES | STATE_ROLES) - {"AXLink"}:
        return ""
    text = (" ".join(filter(None, (part.label, part.value)))
            if is_editable(part) or part.role in PRESSABLE_ROLES else part_text(part))
    line = one_line(without_unread_count(text) if part.role == "AXWebArea" else text)
    return "" if is_state(line) else line


def _is_high(part: Element, window: Element) -> bool:
    place, whole = place_of(part), place_of(window)
    return (place is not None and whole is not None
            and place.height >= _MIN_HISTORY_HEIGHT * whole.height)


def _shares_column(part: Element, field: Element) -> bool:
    place, own = place_of(part), place_of(field)
    if place is None or own is None:
        return False
    shared = min(_right(place), _right(own)) - max(place.x, own.x)
    return 2 * shared >= own.width


def _right(place: Rect) -> float:
    return place.x + place.width


def is_state(text: str) -> bool:
    has_time = bool(_TIME.search(text))
    words = [word for word in _words_of(_TIME.sub(" ", text)) if not word.isdecimal()]
    return (all(word in _STATES | _STATE_FILLERS for word in words)
            and (has_time or any(word in _STATES for word in words)))


def _words_of(text: str) -> list[str]:
    """Words and numbers. Vowel signs belong to their word, as in Hindi."""
    marked = "".join(char if unicodedata.category(char)[0] in "LMN" else " " for char in text)
    return marked.casefold().split()
