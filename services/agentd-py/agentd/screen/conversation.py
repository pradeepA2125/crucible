"""Whether a text field is still the one the user saw on the card: the same field, in the same
conversation or document, with the same text in it.

What stands around the message field of a chat is mostly its history, and that moves all the time:
somebody scrolls, or a message comes in. So the history doesn't count like the rest. Everything
outside it (the title of the window, the header, the names beside the field) must be as it was. And
unless the field's own name says whose conversation it is, the history has to go on from where it
was: another chat has another one."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from agentd.screen.belonging import (
    DIALOG_ROLES,
    STATE_ROLES,
    covers_half,
    is_status,
    with_groups,
)
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    LIST_ROLES,
    PRESSABLE_ROLES,
    Rect,
    element_by_id,
    elements_around,
    elements_inside,
    equal_controls,
    field_key,
    has_same_text,
    is_editable,
    part_text,
    place_of,
    read_field,
    without_unread_count,
)

_SCROLLING_ROLES = LIST_ROLES | {"AXScrollArea"}
# A list at least this part of the window high is one that scrolls. A lower one, such as the
# recipients of a mail, says whom a text is for, so it counts like the rest.
_MIN_HISTORY_HEIGHT = 0.25
# At least this part of a history must still be there, and this many texts of it.
_MIN_OVERLAP = 0.5
_MIN_OVERLAP_TEXTS = 3
# In the name of a field or a window these don't say whose conversation it is.
_GENERIC_WORDS = frozenset((
    "a an the to for in on of at with and your you new my no here "
    "type write enter compose send reply start add say something someone anything "
    "message messages text chat chats conversation comment comments direct dm group channel "
    "thread body subject note notes mail email inbox draft post edit untitled window main "
    "nachricht nachrichten neue neuer an schreiben antworten kommentar "
    "nouveau nouvelle votre un une à écrire répondre commentaire discussion "
    "mensaje mensajes nuevo nueva un una escribe escribir responder comentario "
    "messaggio messaggi nuovo nuova scrivi rispondi commento "
    "mensagem mensagens novo nova escreva comentário "
    "bericht berichten nieuw nieuwe een aan typ schrijf reactie").split())
_Said = tuple[str, str]  # the role, and what it says


@dataclass(frozen=True)
class Found:
    """The field in the later look, or the names of the checks that failed. They are for the log,
    so they never say what was read."""
    field: Element | None
    failed: tuple[str, ...] = ()


def is_only_one(field: Element, look: Observation) -> bool:
    return len(equal_controls(look, field, look)) == 1


def find_field_again(field: Element, before: Observation, after: Observation) -> Found:
    """For a field that nothing else in the first look equals."""
    equals = equal_controls(before, field, after)
    if not equals:
        is_named_alike = any(field_key(each) == field_key(field) for each in after.elements)
        return Found(None, ("text" if is_named_alike else "field",))
    if len(equals) > 1:
        return Found(None, ("several alike",))
    failed = conversation_changes(field, before, equals[0], after)
    return Found(None if failed else equals[0], failed)


def conversation_changes(
    field: Element, before: Observation, later: Element, after: Observation,
) -> tuple[str, ...]:
    """The checks that say it may be another conversation; none when it is the same."""
    old, new = _Around(before, field), _Around(after, later)
    checks = {
        "app": (before.app.bundle_id or before.app.name) == (after.app.bundle_id or after.app.name),
        "window title": old.title == new.title,
        "text": has_same_text(read_field(before, field).text, read_field(after, later).text),
        "surroundings": old.fixed == new.fixed,
        "history": old.is_named or _go_on(old.histories, new.histories),
    }
    return tuple(name for name, is_same in checks.items() if not is_same)


def send_changes(
    message: Element, before: Observation, later: Element, after: Observation,
) -> tuple[str, ...]:
    """The checks that say a press on Send would now send into another conversation. The card
    shows the title and the message, and what the button belongs to is compared already, so this
    asks for less than `conversation_changes`: outside a list a history can grow too."""
    old, new = _Around(before, message), _Around(after, later)
    rest = iter(new.fixed)
    checks = {
        "surroundings": all(text in rest for text in old.fixed),
        "history": old.is_named or _go_on(old.histories, new.histories),
    }
    return tuple(name for name, is_same in checks.items() if not is_same)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


class _Around:
    """What stands around a field, up to the part of the window that covers more than half of it,
    or the dialog it is in."""

    def __init__(self, look: Observation, field: Element) -> None:
        look = with_groups(look)
        own = element_by_id(look, field.id)
        assert own is not None
        self.title = one_line(without_unread_count(look.window.title or ""))
        # A name in the label alone could still be a generic word of another language.
        named = _words(field.label or "") & _words(self.title)
        self.is_named = bool(named - _GENERIC_WORDS - _words(look.app.name))

        holders = elements_around(look, own)[::-1]
        outermost = next((each for each in holders if each.role in DIALOG_ROLES or each.dialog
                          or covers_half(look, each)), look.elements[0])
        inside = elements_inside(look, outermost)
        skipped = {own.id, *(part.id for part in elements_inside(look, own))}
        holding = {holder.id for holder in holders}
        window, column = place_of(look.elements[0]), place_of(own)
        histories: list[tuple[Rect | None, list[_Said]]] = []
        for part in inside:  # the outermost list comes first
            if (part.id in skipped or part.id in holding or part.role not in _SCROLLING_ROLES
                    or not _is_high(place_of(part), window)):
                continue
            held = elements_inside(look, part)
            histories.append((place_of(part), _said(look, held)))
            skipped |= {part.id, *(each.id for each in held)}
        # Not the name of the outermost part: it can have a count of unread messages in it.
        self.fixed = _said(look, [part for part in inside if part.id not in skipped])
        # The list of chats beside the conversation changes with every message to any of them.
        same_column = [texts for place, texts in histories if _shares_column(place, column)]
        self.histories = same_column or [texts for _, texts in histories]


def _is_high(place: Rect | None, window: Rect | None) -> bool:
    return (place is not None and window is not None
            and place.height >= _MIN_HISTORY_HEIGHT * window.height)


def _shares_column(place: Rect | None, field: Rect | None) -> bool:
    if place is None or field is None:
        return True
    shared = min(place.x + place.width, field.x + field.width) - max(place.x, field.x)
    return 2 * shared >= field.width


def _said(look: Observation, parts: Iterable[Element]) -> list[_Said]:
    """What they say, in order. The text in other fields is on the card already."""
    said: list[_Said] = []
    in_fields: set[str] = set()
    for part in parts:
        if part.id in in_fields or part.secure or part.role in STATE_ROLES | {"AXWindow"}:
            continue
        if is_editable(part):
            in_fields |= {each.id for each in elements_inside(look, part)}
            text = part.label or ""
        elif part.role in PRESSABLE_ROLES:  # the value of one can be its state
            text = part.label or ""
        else:
            text = part_text(part)
        line = one_line(text)
        if line and not is_status(line):
            said.append((part.role, line))
    return said


def _go_on(old: list[list[_Said]], new: list[list[_Said]]) -> bool:
    return len(old) == len(new) and all(
        _overlaps(one, other) for one, other in zip(old, new, strict=True))


def _overlaps(old: list[_Said], new: list[_Said]) -> bool:
    """Whether the one is the other moved up or down: what both show is the same without a gap,
    and is enough of them. A short "Today, 9:07, OK" can end one chat and begin another."""
    if old == new:
        return True
    enough = max(_MIN_OVERLAP_TEXTS, _MIN_OVERLAP * min(len(old), len(new)))
    for shift in range(1 - len(new), len(old)):
        shared_old = old[max(shift, 0):shift + len(new)]
        shared_new = new[max(-shift, 0):max(-shift, 0) + len(shared_old)]
        if len(shared_old) >= enough and shared_old == shared_new:
            return True
    return False
