"""What counts as a text that changes by itself, and what must never be taken for one."""
from __future__ import annotations

import pytest

from agentd.screen.passing import is_passing, without_unread_count, words_of


@pytest.mark.parametrize("text", [
    "Active", "Away", "Online", "Last seen today at 9:07 PM", "Priya is typing…",
    "Ana and Ben are typing", "9:07", "9:07 PM", "Today", "Yesterday at 21:15", "2 min ago",
    "Monday, December 21", "Delivered", "Read 9:12 PM", "Seen", "3 new messages", "Draft saved"])
def test_it_changes_by_itself(text: str) -> None:
    assert is_passing(text)


@pytest.mark.parametrize("text", [
    "Priya", "May", "April", "$50 sent today", "Replying to Ben", "Sent to Ana", "Seen by Ana",
    "Message", "Messages", "555 0100", "12", "3 days off", "Typing lessons", "garden-club"])
def test_it_can_name_something(text: str) -> None:
    assert not is_passing(text)


@pytest.mark.parametrize(("text", "name"), [
    ("(3) Priya", "Priya"), ("* Priya - Acme", "Priya - Acme"), ("Priya, 2 unread", "Priya"),
    ("Priya - 1 new item - Chatter", "Priya - Chatter"), ("Chat, 1 new", "Chat"),
    ("Room 12", "Room 12"), ("Priya (2)", "Priya (2)"), ("12 new ideas", "12 new ideas")])
def test_a_name_without_its_count(text: str, name: str) -> None:
    assert without_unread_count(text) == name


def test_vowel_signs_belong_to_their_word() -> None:
    assert words_of("संदेश लिखें, What's 2") == ["संदेश", "लिखें", "what", "s", "2"]
