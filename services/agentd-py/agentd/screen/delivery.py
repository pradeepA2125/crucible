"""Whether the chat shows that a message was sent. The press alone is no proof, and neither is an
empty field: the text must be the only thing that has come into the history, at its end, with
nothing beside it that isn't known. Whatever isn't clear counts as unknown."""
from __future__ import annotations

import logging
import os
import pwd
import re
from collections import Counter
from typing import Literal

from agentd.screen.groups import STATE_ROLES
from agentd.screen.history import history_parts, is_state
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    PRESSABLE_ROLES,
    field_key,
    read_field,
    without_unread_count,
)
from agentd.screen.summary import says_not_sent

logger = logging.getLogger(__name__)

Delivery = Literal["sent", "unknown"]

_FAILED = re.compile(
    r"\b(?:retry|try again|resend|undelivered|unsent|failed|failure|error)\b", re.IGNORECASE)
_PENDING = re.compile(r"(?:sending|pending|queued|waiting)\b.{0,30}", re.IGNORECASE)
# Anywhere in the window. A folder called "Outbox" says nothing.
_OFFLINE = re.compile(
    r"\b(?:offline|no (?:internet|network|connection)|not connected|(?:connection|network) lost|"
    r"lost (?:the )?connection|in (?:the |your )?outbox)\b", re.IGNORECASE)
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
        logger.info("[screen] the message doesn't show as the newest: %d of %d parts match",
                    at, len(new))
        return "unknown"
    # From the last message that was there on: a word before the text can be about it too.
    beside = [text for part, _ in new[at - 1:] for text in _texts(part)
              if part.id != own.id or text != message]
    # What stands in the history before that is what people wrote. All else in the window counts,
    # without our own text inside it, which can be about a failure.
    # What it said before too is no news: Slack keeps "trying to connect" while it is connected.
    # That it is offline always counts.
    was_said = _outside(before, field, old)
    if any(map(_OFFLINE.search, was_said)):
        return "unknown"
    known = set(was_said)
    others = [_without(message, text) for text in (
        *beside, *(text for text in _outside(after, found[0], new) if text not in known))]
    if any(map(_tells_of_trouble, others)):
        logger.info("[screen] the message shows, beside a word of trouble")
        return "unknown"
    # What already stood after the last message, such as a reaction to it, isn't about this one.
    came = _marks(new[at:], own, user) - _marks(old[_last_text(old) + 1:], None, user)
    if came:
        logger.info("[screen] the message shows, with something new beside it: %s",
                    ", ".join(sorted({role for role, _ in came})))
    return "unknown" if came else "sent"


def _without(message: str, text: str) -> str:
    """Only for a message that speaks of trouble itself: "No" is also in "No connection"."""
    if text == message or not _tells_of_trouble(message):
        return text
    return re.sub(rf"(?<!\w){re.escape(message)}(?!\w)", " ", text).strip()


def shows_trouble_later(before: Observation, later: Observation) -> bool:
    """Whether the chat says since the send that something didn't go out. It may be about another
    message, or be one itself: then the user only checks once too often."""
    known = {text for part in before.elements for text in _texts(part)}
    return _place(before) == _place(later) and any(
        _tells_of_trouble(text) for part in later.elements if not part.secure
        for text in _texts(part) if text not in known)


def _place(look: Observation) -> tuple[str, str]:
    return look.app.bundle_id or look.app.name, one_line(
        without_unread_count(look.window.title or ""))


def _is_loading(text: str) -> bool:
    return bool(_LOADING.fullmatch(text) or _OFFLINE.search(text))


def _tells_of_trouble(text: str) -> bool:
    return says_not_sent(text) or _is_loading(text) or bool(
        _FAILED.search(text) or _PENDING.fullmatch(text))


def _outside(look: Observation, field: Element, history: list[_Part]) -> list[str]:
    """All that the window says apart from the history and the field."""
    skipped = {field.id, *(part.id for part, _ in history)}
    return [text for part in look.elements if part.id not in skipped and not part.secure
            for text in _texts(part)]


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


def user_name() -> str:
    """The name of this Mac's account, the only one Crucible knows. Empty when it has none."""
    try:
        return pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
    except KeyError:
        return ""
