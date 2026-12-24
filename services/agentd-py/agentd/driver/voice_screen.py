"""What god mode's voice is told about the screen task, and what it may say about it.

It decided from the conversation alone, so it told the user to press Approve on a card that was not
there yet, or no longer. The state is a few fixed words: nothing that was read off the screen, no
goal and no name."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

NO_TASK: Final = "no task"
WORKING: Final = "working"
CARD_OPEN: Final = "card open"
PAUSED: Final = "paused"

ON_IT_TEXT = "On it."
STILL_ON_IT_TEXT = "I'm still on it."
# After a password it goes on by itself.
PAUSED_TEXT = "It's paused. If it doesn't go on by itself, press Continue on the strip."

# A step's text names apps and controls, which come from the screen: only its first word counts.
_STEP_KINDS = {
    "Looking": "looking", "Listing": "looking", "Waiting": "waiting for the app",
    "Opening": "opening an app", "Pressing": "pressing", "Typing": "typing",
    "Scrolling": "scrolling", "Checking": "checking", "Working": "changing the text",
    "Pointing": "pointing", "Clearing": "pointing",
}
_CARD_TALK = re.compile(r"\bcards?\b|\bapprov", re.IGNORECASE)


def step_kind(step: str) -> str:
    """What kind of step it is, "" for one that isn't known."""
    return _STEP_KINDS.get(step.split(" ", 1)[0], "")


def screen_for_voice(view: Mapping[str, object] | None, *, is_running: bool,
                     is_card_open: bool) -> str:
    """`view` is this conversation's latest task, `is_running` whether any conversation's runs."""
    if is_card_open:
        return CARD_OPEN
    if not is_running:
        return NO_TASK
    if view is None or not view["running"]:
        return WORKING  # another conversation's: only that it runs
    if view["state"] == PAUSED:
        return PAUSED
    kind = step_kind(str(view["step"]))
    return f"{WORKING}: {kind}" if kind else WORKING


def speaks_of_a_card(say: str) -> bool:
    return _CARD_TALK.search(say) is not None


def standing(screen: str) -> str:
    """How a task that hasn't ended stands, as a sentence; "" when there is none."""
    if screen == NO_TASK:
        return ""
    return PAUSED_TEXT if screen == PAUSED else STILL_ON_IT_TEXT
