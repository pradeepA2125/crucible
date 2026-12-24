"""A question of god mode's driver as one sentence. God mode has no card for a question: it is said,
shown and stored like any other answer, and what the user says next answers it."""
from __future__ import annotations

import re
from collections.abc import Sequence

_ASKS = re.compile(r"[?？؟⸮፧]|[;\u037e]\s*$")  # a semicolon asks in Greek
_YES_OR_NO = r"(?:yes|yeah|yep|no|nope|ok|okay|sure)"
# A yes or no on offer adds nothing, and the microphone could take it for the user's answer. In
# "No, something else" only what follows it is a choice.
_ONLY_YES_OR_NO = re.compile(_YES_OR_NO, re.IGNORECASE)
_LEADING_YES_OR_NO = re.compile(rf"{_YES_OR_NO}\s*[,;:–—-]+\s*", re.IGNORECASE)


def _choices(options: Sequence[str]) -> list[str]:
    choices = (_LEADING_YES_OR_NO.sub("", option.strip(), count=1).rstrip("?.! ")
               for option in options)
    return [c for c in choices if c and not _ONLY_YES_OR_NO.fullmatch(c)]


def as_one_sentence(question: str, options: Sequence[str]) -> str:
    """The choices that the question doesn't name are added to it. It always has a question mark:
    the app goes by that to keep a yes to it from approving a card."""
    question = question.strip()
    choices = _choices(options)
    missing = [c for c in choices
               if not re.search(rf"(?<!\w){re.escape(c)}(?!\w)", question, re.IGNORECASE)]
    if missing:
        *others, last = missing
        named = f"{', '.join(others)} or {last}" if others else last
        joint = ":" if len(missing) == len(choices) else ", or"
        return f"{question.rstrip('?.!: ')}{joint} {named}?"
    return question if _ASKS.search(question) else f"{question.rstrip('.!:… ')}?"
