"""What the user said to god mode shortly before their newest words. The screen operator gets it,
so that "send it again" can be answered from the user's own words even when its goal can't be
trusted: the driver, who writes the goal, may have read text from the screen or other chats."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from agentd.chat.models import ChatMessage, is_voice_message

_MAX_AGE = timedelta(minutes=10)
_MAX_MESSAGES = 5
_MAX_CHARS = 1000  # together


def earlier_user_words(messages: Sequence[ChatMessage], now: datetime) -> tuple[str, ...]:
    """The user's own messages word for word, oldest first, without the newest one, which is the
    request itself. When that one answers a question, the message that led to it is among them.

    Never what an agent wrote, nor a spoken exchange, which can be words said to a card. Nor
    anything before such an exchange: it can have been a correction ("No, to Ben")."""
    own = [m for m in messages if m.role == "user" and m.content.strip()]
    newest = next((m for m in reversed(own) if not is_voice_message(m)), None)
    since = max((at for at, m in enumerate(own) if is_voice_message(m)), default=-1) + 1
    said = [m for m in own[since:] if m is not newest]
    words: list[str] = []
    room = _MAX_CHARS
    for message in reversed(said[-_MAX_MESSAGES:]):
        room -= len(message.content)
        # Nothing is cut short or skipped: "again" would then seem to mean something else.
        if room < 0 or now - message.timestamp > _MAX_AGE:
            break
        words.append(message.content)
    return tuple(reversed(words))
