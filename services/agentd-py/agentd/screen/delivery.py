"""Whether the chat shows that a message was sent. The press alone is no proof, and neither is an
empty field: the text must be the only thing that has come into the history, at its end, with
nothing beside it that isn't known. Whatever isn't clear counts as unknown."""
from __future__ import annotations

import re
from collections import Counter
from typing import Literal

from agentd.screen.belonging import STATE_ROLES
from agentd.screen.conversation import history_parts, is_state
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    PRESSABLE_ROLES,
    field_key,
    read_field,
    without_unread_count,
)
from agentd.screen.summary import says_not_sent

Delivery = Literal["sent", "failed", "unknown"]

_FAILED = re.compile(r"(?:(?:sending|delivery|send) )?(?:failed|error)\W*", re.IGNORECASE)
# Right beside the message one of these words is enough.
_FAILED_BESIDE = re.compile(
    r"\b(?:retry|try again|resend|undelivered|unsent|failed|failure|error)\b", re.IGNORECASE)
_PENDING = re.compile(r"(?:sending|pending|queued|waiting)\b.{0,30}", re.IGNORECASE)
# While the app says this, its history can lack the latest messages.
_LOADING = re.compile(r"(?:(?:re)?connecting|loading|syncing)\b.{0,30}", re.IGNORECASE)

_Part = tuple[Element, str]  # of the history, with what someone wrote


def delivery_of(field: Element, before: Observation, after: Observation, user: str) -> Delivery:
    """What the look after a send says. `field` held the message in the look before; `user` is
    the name that may stand beside it."""
    message = one_line(read_field(before, field).text)
    found = [each for each in after.elements if field_key(each) == field_key(field)]
    if (not message or len(found) != 1 or read_field(after, found[0]).text.strip()
            or _place(before) != _place(after)):
        return "unknown"
    old, new = history_parts(before, field), history_parts(after, found[0])
    at = _start_of_new(old, new)
    own = next((part for part, text in new[at:] if text == message), None) if at else None
    if own is None:
        return "unknown"
    # From the last message that was there on: a word before the text can be about it too.
    beside = [text for part, _ in new[at - 1:] if part.id != own.id for text in _texts(part)]
    below = [text for part in after.elements[after.elements.index(own) + 1:]
             if not part.secure for text in _texts(part)]
    if (any(says_not_sent(text) or _FAILED_BESIDE.search(text) for text in beside)
            or any(says_not_sent(text) or _FAILED.fullmatch(text) for text in below)):
        return "failed"
    is_loading = any(_LOADING.fullmatch(text) for look in (before, after)
                     for part in look.elements for text in _texts(part))
    is_pending = any(_PENDING.fullmatch(text) for text in (*beside, *below))
    if before.truncated or after.truncated or is_loading or is_pending:
        return "unknown"
    # What already stood after the last message, such as a reaction to it, isn't about this one.
    came = _marks(new[at:], own, user) - _marks(old[_last_text(old) + 1:], None, user)
    return "unknown" if came else "sent"


def _place(look: Observation) -> tuple[str, str]:
    return look.app.bundle_id or look.app.name, one_line(
        without_unread_count(look.window.title or ""))


def _texts(part: Element) -> list[str]:
    return [one_line(text) for text in (part.label, part.value) if text]


def _last_text(parts: list[_Part]) -> int:
    return max((at for at, (_, text) in enumerate(parts) if text), default=-1)


def _start_of_new(old: list[_Part], new: list[_Part]) -> int:
    """Where in the new history the part begins that wasn't there before. All before that must
    be the end of the old one. 0 when that isn't so, or when nothing of the old one is left."""
    were = [text for _, text in old if text]
    are = [(at, text) for at, (_, text) in enumerate(new) if text]
    for count in range(min(len(were), len(are)), 0, -1):
        if [text for _, text in are[:count]] == were[-count:]:
            return are[count - 1][0] + 1
    return 0


def _marks(parts: list[_Part], own: Element | None, user: str) -> Counter[tuple[str, str]]:
    """All that says something, apart from the message itself, times, states and the user's own
    name. So another message, someone else's name, and an icon without a name."""
    marks: Counter[tuple[str, str]] = Counter()
    for part, _ in parts:
        if own is not None and part.id == own.id:
            continue
        texts = _texts(part)
        if not texts and part.role in PRESSABLE_ROLES | STATE_ROLES | {"AXImage"}:
            texts = [""]
        marks.update((part.role, text) for text in texts if not text or not (
            is_state(text) or text.casefold() in {"you", user.casefold()}))
    return marks
