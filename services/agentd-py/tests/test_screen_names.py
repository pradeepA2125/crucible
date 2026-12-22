"""Which control names may be repeated outside the approval card (R50)."""
from __future__ import annotations

import pytest

from agentd.screen.names import name_or_kind, repeatable_name


@pytest.mark.parametrize("role", [
    "AXButton", "AXMenuItem", "AXMenuButton", "AXTab", "AXCheckBox", "AXRadioButton",
    "AXPopUpButton", "AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"])
def test_a_command_or_field_with_a_short_name_is_named(role: str) -> None:
    assert repeatable_name("Save as draft", role) == "Save as draft"
    assert repeatable_name("  Send \t now ", role) == "Send now"


@pytest.mark.parametrize("role", [
    "AXRow", "AXOutlineRow", "AXCell", "AXStaticText", "AXLink", "AXGroup", "AXImage",
    "AXHeading", "AXWindow", "", "AXSomethingNew"])
def test_content_is_never_named(role: str) -> None:
    assert repeatable_name("Send", role) is None


@pytest.mark.parametrize(("name", "is_named"), [
    ("Move to the Trash", True), ("Move it to the Trash", False),
    ("x" * 24, True), ("x" * 25, False),
    ("送信する", True), ("今日会社をクビになりました。誰にも言わないで", False),
    ("Send\nI was fired", False), ("Send\u2028now", False), ("Send\rnow", False),
    ("Se\u202end", False), ("Se\u200bnd", False), ("", False), ("  ", False)])
def test_only_a_short_name_on_one_line_is_repeated(name: str, is_named: bool) -> None:
    assert repeatable_name(name, "AXButton") == (name if is_named else None)


@pytest.mark.parametrize(("name", "role", "said"), [
    ("Send", "AXButton", "Send"), ("", "AXButton", "a button"),
    ("Dana: I was fired this morning", "AXButton", "a button"),
    ("Dana", "AXRow", "a list item"), ("Dana", "AXCell", "a list item"),
    ("Dana", "AXLink", "a link"), ("", "AXTextArea", "a text field"),
    ("", "AXSearchField", "a search field"), ("Dana", "AXStaticText", "a text"),
    ("Dana", "AXGroup", "something"), ("Dana", "", "something")])
def test_what_a_step_says_instead(name: str, role: str, said: str) -> None:
    assert name_or_kind(name, role) == said
