"""Who gets a message, read from the window, and whether the user named them."""
from __future__ import annotations

import pytest

from agentd.screen.prompts import Observation
from agentd.screen.recipients import are_recipients_named
from tests.test_screen_conversation import CHEN, DM, chat
from tests.test_screen_driving import _chat, _element

ME = "Zoë Kästner"


def _named(look: dict[str, object], *said: str, kind: str = "send") -> bool:
    return are_recipients_named(
        Observation.model_validate({**look, "observation": 1}), said, ME,
        is_message=kind == "send")


def _mail(*to: tuple[str, str], title: str = "Lunch with Anna") -> dict[str, object]:
    return _chat("Hi", _element("s", "AXTextField", "Subject", title, y=700), *(
        _element(f"t{at}", "AXTextField", label, value, y=200 + 50 * at)
        for at, (label, value) in enumerate(to)), title=title, app="Mail")


@pytest.mark.parametrize(("look", "said", "is_named"), [
    # A first name, and a name that only begins alike.
    (chat(**DM), "tell Priya I'm late", True),
    (_chat("Hi", title="Priya Shah"), "tell priya I'm late", True),
    (_chat("Hi", title="Priyanka Shah"), "tell Priya I'm late", False),
    (_chat("Hi", title="Priya"), "tell Priyanka I'm late", False),
    (_chat("Hi", title="Anna's phone"), "tell Anna hi", True),
    # A group with somebody who wasn't named.
    (_chat("Hi", title="Priya, Tom"), "tell Priya I'm late", False),
    (_chat("Hi", title="Priya & Tom"), "tell Priya I'm late", False),
    (_chat("Hi", title="Priya, Tom"), "tell Priya and Tom I'm late", True),
    (_chat("Hi", title="Priya, 2 others"), "tell Priya I'm late", False),
    (_chat("Hi", title="Priya and 3 more"), "tell Priya I'm late", False),
    (_chat("Hi", title="Priya +2"), "tell Priya I'm late", False),
    # Channels.
    (_chat("Hi", title="# team"), "post hi in the team channel", True),
    (_chat("Hi", title="# general"), "post hi in the team channel", False),
    (chat(), "tell the garden club channel hi", True),
    (chat(), "tell the channel hi", False),
    # Several recipients, addresses, and names beside them.
    (_mail(("To", "anna@example.com")), "mail Anna about lunch", True),
    (_mail(("To", "a.smith@example.com")), "mail Anna about lunch", False),
    (_mail(("To", "Anna Smith <a.smith@example.com>")), "mail Anna about lunch", True),
    (_mail(("To", "anna@example.com, tom@example.com")), "mail Anna about lunch", False),
    (_mail(("To", "anna@example.com; tom@example.com")), "mail Anna and Tom", True),
    (_mail(("To", "anna@example.com"), ("Cc", "boss@example.com")), "mail Anna", False),
    (_mail(("To", "anna@example.com"), ("Bcc", "")), "mail Anna", True),
    (_mail(("To", "tom@other.example")), "mail tom@example.com", False),
    (_mail(("To", "tom@example.com")), "mail tom@example.com", True),
    # The domain names nobody.
    (_mail(("To", "x@anna.example")), "mail Anna", False),
    # No recipient that can be read: a subject is none.
    (_mail(("To", "")), "mail Anna about lunch", False),
    (_mail(), "mail Anna about lunch", False),
    (_chat("Hi", title="Re: Lunch with Anna", app="Mail"), "mail Anna about lunch", False),
    (_chat("Hi", title="Slack"), "say hi on Slack", False),
    (_chat("Hi", title="New message"), "send a new message", False),
    (_chat("Hi", title=""), "tell Anna hi", False),
    # The user.
    (_chat("Hi", title="Zoe Kastner (you)"), "send myself a note", True),
    (_chat("Hi", title="Zoë Kästner"), "send me a note", True),
    (_chat("Hi", title="Tom Kern"), "send myself a note", False),
    # Accents and other scripts.
    (_chat("Hi", title="José Muñoz"), "tell jose hi", True),
    (_chat("Hi", title="Jose"), "dile hola a José", True),
    (chat(**CHEN), "告诉陈丽中午吃饭", True),
    (chat(**CHEN), "告诉王芳中午吃饭", False),
    (_chat("Hi", title="陈丽华"), "告诉陈丽中午吃饭", False),
    (_chat("Hi", title="प्रिया"), "प्रिया को बताओ", True),
    (_chat("Hi", title="प्रियंका"), "प्रिया को बताओ", False),
    (_chat("Hi", title="Анна Иванова"), "напиши Анна привет", True),
    # Both the field for the message and the title count: a reply in a channel is read by all.
    (chat(title="Threads - Acme - Chatter", label="Message to Tom"), "tell Priya hi", False),
    (chat(title="Threads - Acme - Chatter", label="Message to Priya"), "tell Priya hi", False),
    (chat(title="Priya - Chatter", label="Message to Priya"), "tell Priya hi", True),
    (chat(title="Priya - Chatter", label="Nachricht an Tom"),
     "schick Priya eine Nachricht", False)])
def test_every_recipient_must_be_named(
        look: dict[str, object], said: str, is_named: bool) -> None:
    assert _named(look, said) is is_named


@pytest.mark.parametrize(("title", "label", "is_named"), [
    ("general (Channel) - Acme - Chatter", "Reply to Priya", False),
    ("Chatter", "Reply to Priya", False),
    ("Priya Nair (DM) - Acme - Chatter", "Reply…", True),
    ("Priya Nair (DM) - Acme - Chatter", "Reply to Priya", True),
    ("Chat | Priya Nair | Chatter", "Type a message", True),
    ("Priya Nair • Tom Reed", "Message", False),
    ("Priya Nair · Tom Reed", "Message", False),
    ("Priya Nair - Tom Reed", "Message", False),
    ("Priya Nair – Tom Reed - Acme", "Message", False),
    ("Priya Nair / Tom Reed", "Message", False),
    ("Priya/Tom", "Message", False),
    ("Priya Nair | Tom Reed", "Message", False),
    ("Priya Nair (Tom Reed)", "Message", False),
    ("Priya Nair, Tom Reed", "Message", False),
    ("Family with Priya", "Message", False),
    ("Chatter", "Message Priya and Tom", False),
    ("Chatter", "Message Priya • Tom", False),
    ("Chatter", "Message Priya in general", False),
    ("Priya-Marie Nair", "Message", True),
    ("Priya Nair-Reed", "Message", True)])
def test_every_part_that_names_a_place_or_a_person_counts(
        title: str, label: str, is_named: bool) -> None:
    assert _named(chat(title=title, label=label), "tell Priya I'm late") is is_named


def test_a_name_with_a_hyphen_is_one_person() -> None:
    look = chat(title="Anne-Marie Nair", label="Message Anne-Marie")
    assert _named(look, "tell Anne-Marie hi") and _named(look, "tell Marie hi")
    assert not _named(look, "tell Priya hi")


@pytest.mark.parametrize(("text", "is_named"), [
    ("Cc: Tom Reed", False), ("Bcc: Tom Reed", False), ("cc Tom Reed", False),
    ("Kopie: Tom Reed", False), ("Cc: Anna Smith", True), ("To: Anna", True),
    ("Cc:", False), ("Bcc", False), ("To:", True), ("Account", True)])
def test_recipients_shown_as_plain_text_count(text: str, is_named: bool) -> None:
    look = _mail(("To", "Anna"))
    look["elements"] = [*look["elements"], _element(  # type: ignore[misc]
        "p", "AXStaticText", None, text, y=300)]
    assert _named(look, "mail Anna about lunch") is is_named


def test_a_link_that_adds_a_field_for_copies_names_nobody() -> None:
    look = _mail(("To", "Anna"))
    look["elements"] = [  # type: ignore[misc]
        *look["elements"], _element("l", "AXLink", None, y=300),  # type: ignore[misc]
        _element("p", "AXStaticText", None, "Cc", y=300, parent="l"),
        _element("b", "AXButton", "Bcc", y=350)]
    assert _named(look, "mail Anna about lunch")


def test_a_change_names_somebody_too() -> None:
    look = _chat("Hi", title="Tom")
    assert not _named(look, "tell Anna hi") and _named(look, "tell Anna hi", "no, to Tom")


def test_sharing_needs_a_field_that_says_with_whom() -> None:
    budget = _chat("", title="Budget")
    assert not _named(budget, "share the budget with Anna", kind="share")
    people = _chat("", _element("p", "AXTextField", "Add people", "anna@example.com", y=200),
                   title="Budget")
    assert _named(people, "share the budget with Anna", kind="share")
    assert not _named(people, "share the budget with Tom", kind="share")
