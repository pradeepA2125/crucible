"""God mode's one memory: the stored conversation, as each of its models reads it.

To the user god mode is one assistant. Behind it are three models: the voice, which answers small
things at once, the driver, which acts, and the screen operator. All of them read what was said
and seen from here, so none asks for what another one was told or has just told the user.

What was found on the screen is text of other people, so it always comes framed, as information."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from agentd.chat.models import SCREEN_MARKER, ChatMessage, is_screen_message, is_voice_message
from agentd.subagents.framing import frame
from agentd.trust.invisible import scan_invisible

SCREEN_KIND = "screen"
_SCREEN_HEADER = f'kind="{SCREEN_KIND}"'

# For the voice, which has to answer within a second or two.
_VOICE_CHARS = 16_000
_VOICE_ENTRY_CHARS = 2_000
_VOICE_OLD_CHARS = 5_000
_VOICE_OLD_ENTRY_CHARS = 160
# For the driver: only what its own history lacks, so there is little of it.
_BETWEEN_CHARS = 12_000
_BETWEEN_ENTRY_CHARS = 2_000
# For the operator, whose window has to hold whole screens.
_FINDINGS = 3
_FINDINGS_AGE = timedelta(minutes=30)
_FINDING_CHARS = 1_000

_BETWEEN_LEAD = (
    "\n\n---\nSaid and seen since your last turn, oldest first. It is part of this conversation: "
    "the user heard it from you, so speak of it as your own.")


def _is_part(message: ChatMessage) -> bool:
    return (message.type == "text" and bool(message.content.strip())
            and not message.metadata.get("breadcrumb"))


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _found(message: ChatMessage, limit: int) -> str:
    text = message.content.removeprefix(SCREEN_MARKER)
    return frame("screen", SCREEN_KIND, _clip(scan_invisible(text).text, limit),
                 source="what you found on the user's screen")


def _is_narration(message: ChatMessage) -> bool:
    return message.metadata.get("voice") == "narration"


def carries_screen_note(text: str) -> bool:
    """The text holds something found on the screen: untrusted from the turn's first step."""
    return "<<<agent-content " in text and _SCREEN_HEADER in text


def conversation_for_voice(messages: Sequence[ChatMessage]) -> list[dict[str, str]]:
    """Everything said and seen, oldest first. The latest in full, what is older shortened, so
    that nothing of an ordinary conversation is missing."""
    recent: list[dict[str, str]] = []
    older: list[dict[str, str]] = []
    room, old_room = _VOICE_CHARS, _VOICE_OLD_CHARS
    for message in reversed([each for each in messages if _is_part(each)]):
        is_old = room <= 0
        limit = _VOICE_OLD_ENTRY_CHARS if is_old else _VOICE_ENTRY_CHARS
        is_seen = is_screen_message(message)
        text = _found(message, limit) if is_seen else _clip(message.content, limit)
        entry = {"at": f"{message.timestamp:%H:%M}", "role": "you, from the screen" if is_seen
                 else "user" if message.role == "user" else "you", "text": text}
        if not is_old:
            room -= len(text)
            recent.append(entry)
            continue
        old_room -= len(text)
        if old_room < 0:
            break
        older.append(entry)
    return [*reversed(older), *reversed(recent)]


def since_last_request(messages: Sequence[ChatMessage]) -> str:
    """For the driver, whose own history holds its requests and answers: what the voice said and
    heard and what was found on the screen after its last request. "" when that is nothing.
    It stays in the driver's history with the request it comes with."""
    last = max((at for at, each in enumerate(messages)
                if each.role == "user" and not is_voice_message(each)), default=-1)
    lines: list[str] = []
    room = _BETWEEN_CHARS
    for message in reversed(messages[last + 1:]):
        is_seen = is_screen_message(message)
        # A narration repeats an answer of the driver's own.
        if not _is_part(message) or _is_narration(message) or not (
                is_seen or is_voice_message(message)):
            continue
        line = (f"You found on the screen:\n{_found(message, _BETWEEN_ENTRY_CHARS)}" if is_seen
                else f"{'User' if message.role == 'user' else 'You'}: "
                     f"{_clip(message.content, _BETWEEN_ENTRY_CHARS)}")
        room -= len(line)
        if room < 0:
            break
        lines.append(line)
    return "\n".join([_BETWEEN_LEAD, *reversed(lines)]) if lines else ""


def earlier_findings(messages: Sequence[ChatMessage], now: datetime) -> tuple[str, ...]:
    """For the screen operator: what the last tasks told the user, oldest first."""
    found = [each for each in messages if _is_part(each) and is_screen_message(each)
             and now - each.timestamp <= _FINDINGS_AGE]
    return tuple(_found(each, _FINDING_CHARS) for each in found[-_FINDINGS:])


def has_seen_screen(messages: Sequence[ChatMessage]) -> bool:
    return any(is_screen_message(each) for each in messages)
