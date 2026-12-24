"""A question of god mode's driver as one sentence. God mode has no card for a question: it is said,
shown and stored like any other answer, and what the user says next answers it."""
from __future__ import annotations

import re
from collections.abc import Sequence

_ASKS = re.compile(r"[?？؟⸮፧]|[;\u037e]\s*$")  # a semicolon asks in Greek
# A yes or no on offer adds nothing, and the microphone could take it for the user's answer.
_YES_OR_NO = re.compile(r"(yes|yeah|yep|no|nope|ok|okay|sure)\b", re.IGNORECASE)


def as_one_sentence(question: str, options: Sequence[str]) -> str:
    """The choices are added unless the question names them all already. It always has a question
    mark: the app goes by that to keep a yes to it from approving a card."""
    question = question.strip()
    choices = [choice for option in options if (choice := option.strip().rstrip("?.!"))]
    is_named = all(choice.casefold() in question.casefold() for choice in choices)
    if not is_named and not any(_YES_OR_NO.match(choice) for choice in choices):
        *others, last = choices
        named = f"{', '.join(others)} or {last}" if others else last
        return f"{question.rstrip('?.!: ')}: {named}?"
    return question if _ASKS.search(question) else f"{question.rstrip('.!:… ')}?"
