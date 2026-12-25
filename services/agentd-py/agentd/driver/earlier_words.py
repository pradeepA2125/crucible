"""What the user said to god mode shortly before their newest words. The screen operator gets it,
so that "send it again" can be answered from the user's own words even when its goal can't be
trusted: the driver, who writes the goal, may have read text from the screen or other chats."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from agentd.chat.models import ChatMessage, is_voice_message

_MAX_AGE = timedelta(minutes=10)
_MAX_MESSAGES = 8
_MAX_CHARS = 1500  # together


def earlier_user_words(messages: Sequence[ChatMessage], now: datetime) -> tuple[str, ...]:
    """The user's own messages word for word, oldest first, whichever model answered them, without
    the newest request itself. Never what an agent wrote or found."""
    own = [m for m in messages if m.role == "user" and m.content.strip()]
    newest = next((m for m in reversed(own) if not is_voice_message(m)), None)
    said = [m for m in own if m is not newest]
    words: list[str] = []
    room = _MAX_CHARS
    for message in reversed(said[-_MAX_MESSAGES:]):
        room -= len(message.content)
        # Nothing is cut short or skipped: "again" would then seem to mean something else.
        if room < 0 or now - message.timestamp > _MAX_AGE:
            break
        words.append(message.content)
    return tuple(reversed(words))
