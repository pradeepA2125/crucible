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

NOTHING_WAITING_TEXT = "Nothing on the screen is waiting for you."

# A step's text names apps and controls, which come from the screen: only its first word counts.
_STEP_KINDS = {
    "Looking": "looking", "Listing": "looking", "Waiting": "waiting for the app",
    "Opening": "opening an app", "Pressing": "pressing", "Typing": "typing",
    "Scrolling": "scrolling", "Checking": "checking", "Working": "changing the text",
    "Pointing": "pointing", "Clearing": "pointing",
}
_CLAUSE = re.compile(r"[.!?;,\n]+")
_CARD = re.compile(r"\bcards?\b|\bapprov", re.IGNORECASE)
_ON_SCREEN = re.compile(r"\bon (?:your|the) screen\b", re.IGNORECASE)
_GO_TO_IT = re.compile(
    r"\b(?:press|click|tap|hit|approve|accept|answer|confirm|check|see|look|waiting|waits)\b"
    r"|\bthere(?:['’]s| is)\b|\bcard is on\b", re.IGNORECASE)
# Without "on your screen" only where nothing else can be meant.
_PRESS_IT = re.compile(r"\b(?:press|click|tap|hit) approve on (?:the|that|this) card\b(?! in\b)",
                       re.IGNORECASE)
# "It wasn't sent", "no approval needed". Not "I can't send it until you approve it".
_DENIES = re.compile(r"\b(?:no|not|nothing|never|without)\b|\b(?!can|won)\w+n['’]t\b",
                     re.IGNORECASE)
# Chats have cards of their own, and those may well be waiting.
_ABOUT_A_CHAT = re.compile(r"\b(?:chats?|projects?)\b", re.IGNORECASE)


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


def sends_to_a_card(say: str) -> bool:
    """Whether it tells the user to act on a card on the screen, or that one is waiting there."""
    if _ABOUT_A_CHAT.search(say):
        return False
    return any(_CARD.search(clause) and not _DENIES.search(clause)
               and (_PRESS_IT.search(clause)
                    or (_ON_SCREEN.search(clause) and _GO_TO_IT.search(clause)))
               for clause in _CLAUSE.split(say))


def how_it_stands(screen: str) -> str:
    """What is true instead, while no card is open."""
    if screen == NO_TASK:
        return NOTHING_WAITING_TEXT
    return PAUSED_TEXT if screen == PAUSED else STILL_ON_IT_TEXT
