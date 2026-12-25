"""What god mode's voice is told about the screen task: a few fixed words, nothing that was read
off the screen, no goal and no name."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Final

NO_TASK: Final = "no task"
WORKING: Final = "working"
PAUSED: Final = "paused"

ON_IT_TEXT = "On it."
# A step's text names apps and controls, which come from the screen: only its first word counts.
_STEP_KINDS = {
    "Looking": "looking", "Listing": "looking", "Waiting": "waiting for the app",
    "Opening": "opening an app", "Pressing": "pressing", "Typing": "typing",
    "Scrolling": "scrolling", "Clicking": "pressing", "Dragging": "dragging",
    "Sending": "about to send", "Deleting": "about to delete", "Sharing": "about to share",
    "Replacing": "typing",
    "Changing": "changing the window",
    "Pointing": "pointing", "Clearing": "pointing",
}


def step_kind(step: str) -> str:
    """What kind of step it is, "" for one that isn't known."""
    return _STEP_KINDS.get(step.split(" ", 1)[0], "")


def screen_for_voice(view: Mapping[str, object] | None, *, is_running: bool) -> str:
    """`view` is this conversation's latest task, `is_running` whether any conversation's runs."""
    if not is_running:
        return NO_TASK
    if view is None or not view["running"]:
        return WORKING  # another conversation's: only that it runs
    if view["state"] == PAUSED:
        return PAUSED
    kind = step_kind(str(view["step"]))
    return f"{WORKING}: {kind}" if kind else WORKING
