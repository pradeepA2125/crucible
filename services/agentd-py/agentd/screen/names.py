"""Which control names may be repeated outside the approval card: in the step on /live and on the
strip, and in the action log. Many apps name a list row by the message in it, so only the short
name of a command or a text field is."""
from __future__ import annotations

import unicodedata

_KINDS = {
    "AXButton": "a button", "AXMenuItem": "a menu item", "AXMenuButton": "a menu",
    "AXPopUpButton": "a menu", "AXTab": "a tab", "AXRadioButton": "an option",
    "AXCheckBox": "a checkbox", "AXTextField": "a text field", "AXTextArea": "a text field",
    "AXComboBox": "a text field", "AXSearchField": "a search field"}
_CONTENT_KINDS = {
    "AXRow": "a list item", "AXOutlineRow": "a list item", "AXCell": "a list item",
    "AXGroup": "an item",
    "AXLink": "a link", "AXStaticText": "a text", "AXImage": "an image"}
# Stands for the role of what is only drawn: a click there hits no known control.
DRAWN = "drawn"
_MAX_WORDS = 4
_MAX_WIDTH = 24


def _width(text: str) -> int:
    """In characters, a wide one counting twice: a sentence in Chinese or Japanese is short and
    has no spaces."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _has_hidden_or_line_break(text: str) -> bool:
    return any(char != "\t" and unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp")
               for char in text)


def repeatable_name(name: str, role: str) -> str | None:
    """The name when it may be repeated, else None. An unknown role counts as content."""
    words = name.split()
    if role not in _KINDS or not words or len(words) > _MAX_WORDS:
        return None
    shown = " ".join(words)
    if _width(shown) > _MAX_WIDTH or _has_hidden_or_line_break(name):
        return None
    return shown


def name_or_kind(name: str, role: str) -> str:
    """For a sentence such as "Pressing …": the name, or what kind of control it is."""
    if role == DRAWN:
        return "a spot in the window"
    return repeatable_name(name, role) or _KINDS.get(role) or _CONTENT_KINDS.get(
        role, "something")
