"""Texts in a window that change by themselves: when something was sent, whether it was read, who is
there or typing, how much is unread. A change in them says nothing about what a step acts on."""
from __future__ import annotations

import re
import unicodedata

_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_TYPING = re.compile(r"\b(?:is|are) typing\W*$", re.IGNORECASE)
# One of these has to be there; fillers and numbers may stand beside it.
_STATUS_WORDS = frozenset((
    "saving saved draft unsaved typing edited syncing synced uploading uploaded loading offline "
    "online connecting connected characters character "
    "active away busy idle ago sent sending delivered read seen unread new "
    "today yesterday monday tuesday wednesday thursday friday saturday sunday").split())
_FILLERS = frozenset((
    "changes all not is last just now at a an few seconds second sec s ago min mins minute "
    "minutes m hour hours h am pm left remaining on day days week weeks "
    "message messages item items notification notifications").split())
# Names of people too, so only with a number beside them.
_MONTHS = frozenset((
    "january february march april may june july august september october november "
    "december jan feb mar apr jun jul aug sep sept oct nov dec").split())
# "(3) Anna", or the "* Anna" and "! Anna" of a chat app with news.
_LEADING_COUNT = re.compile(r"^(?:[*!•●] )?(?:\(\d+\+?\) )?")
_COUNT = re.compile(
    r"[\s,(–-]+\d+\+? (?:new|unread)(?: (?:message|item)s?)?\)?(?= - |$)", re.IGNORECASE)


def words_of(text: str) -> list[str]:
    """Words and numbers. Vowel signs belong to their word, as in Hindi."""
    marked = "".join(char if unicodedata.category(char)[0] in "LMN" else " " for char in text)
    return marked.casefold().split()


def is_passing(text: str) -> bool:
    if any(unicodedata.category(char) == "Sc" for char in text):
        return False
    if _TYPING.search(text):
        return True
    rest, times = _TIME.subn(" ", text)
    words = [word for word in words_of(rest) if not word.isdecimal()]
    is_dated = bool(times) or any(char.isdecimal() for char in rest)
    dates = _MONTHS if is_dated else frozenset()
    return (all(word in _STATUS_WORDS | _FILLERS | dates for word in words)
            and (bool(times) or any(word in _STATUS_WORDS | dates for word in words)))


def without_unread_count(text: str) -> str:
    """A title or a name without how much is unread."""
    return _COUNT.sub("", _LEADING_COUNT.sub("", text))
