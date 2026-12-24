"""Whether the chat shows that a message was sent. The press alone is no proof, and neither is an
empty field: the text must have come into the history as a new entry."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal

from agentd.screen.conversation import history_around
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import field_key, read_field, without_unread_count
from agentd.screen.summary import says_not_sent

Delivery = Literal["sent", "failed", "unknown"]

_FAILED = re.compile(r"(?:(?:sending|delivery|send) )?(?:failed|error)\W*", re.IGNORECASE)
_PENDING = re.compile(r"(?:sending|pending|queued|waiting)\W*", re.IGNORECASE)


def delivery_of(field: Element, before: Observation, after: Observation) -> Delivery:
    """What the look after a send says. `field` held the message in the look before."""
    message = one_line(read_field(before, field).text)
    found = [each for each in after.elements if field_key(each) == field_key(field)]
    if (not message or len(found) != 1 or read_field(after, found[0]).text.strip()
            or _place(before) != _place(after)):
        return "unknown"
    old, new = history_around(before, field), history_around(after, found[0])
    if new.count(message) <= old.count(message):
        return "unknown"
    texts = list(_texts_after(message, after))
    if any(says_not_sent(text) or _FAILED.fullmatch(text) for text in texts):
        return "failed"
    # An older one that was just loaded is followed by other messages, and in a language not known
    # here so is one that failed. The last one from before says that it is new.
    is_last = new[-1] == message and (not old or old[-1] in new[:-1])
    is_pending = any(_PENDING.fullmatch(text) for text in texts)
    return "sent" if is_last and not is_pending else "unknown"


def _place(look: Observation) -> tuple[str, str]:
    return look.app.bundle_id or look.app.name, one_line(
        without_unread_count(look.window.title or ""))


def _texts_after(message: str, look: Observation) -> Iterator[str]:
    """What stands beside the latest entry with this text and after it, read in order."""
    texts = [one_line(text) for element in look.elements if not element.secure
             for text in (element.label, element.value) if text]
    at = len(texts) - 1 - texts[::-1].index(message) if message in texts else 0
    yield from texts[at + 1:]
