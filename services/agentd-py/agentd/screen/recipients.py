"""Whether the user named everyone who gets a message, decided by code. It comes on top of what the
model says (asked_for.py), which can take one name for another that begins alike.

In doubt they didn't: that costs a card. Which of two people with the same first name is meant, or
what a group is, this can't tell."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Sequence

from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    PRESSABLE_ROLES,
    SEARCH_FIELD_ROLE,
    elements_around,
    elements_inside,
    focused_element,
    is_address_bar,
    is_editable,
    read_field,
    without_unread_count,
)

# Fields that hold the recipients are called by one of these, and by nothing but the words below.
_RECIPIENT_LABELS = frozenset((
    "to cc bcc recipient recipients guests attendees people invitees with an à para "
    "destinataire destinataires destinatario destinatarios destinatari empfänger kopie "
    "blindkopie").split())
_LABEL_FILLERS = frozenset((
    "add invite share send enter email emails address addresses name names or and groups the "
    "by a of kopie copy").split())
_SUBJECT_LABELS = frozenset("subject betreff objet asunto assunto oggetto".split())
_REPLY_TITLE = re.compile(r"\s*(?:re|fwd?|aw|wg|tr|rv|enc)\s*:", re.IGNORECASE)
# They name nobody, in the user's words or in the app's.
_GENERIC_WORDS = frozenset((
    "a an the to for in on of at with and or your you my me no here type write enter compose send "
    "reply start add say tell message messages text imessage sms rcs chat chats conversation "
    "comment comments direct dm group channel thread body cc bcc mail email inbox draft post new "
    "untitled window main note "
    "nachricht nachrichten an senden schreiben schreibe eine kanal gruppe "
    "envoyer écrire écrivez un une à au message canal groupe "
    "mensaje mensagem enviar escribe escribir escrever escreva a para un um canal grupo "
    "messaggio invia scrivi scrivere un canale gruppo "
    "发送给 发送 消息 发消息给 メッセージ").split())
_MYSELF = frozenset("me myself mir mich moi mí mim io".split())
# A hyphen within a name ("Anne-Marie") is none of them.
_SEPARATORS = re.compile(
    r"[,;&+/|•·\n、，；]|\s(?:[-–—]|and|und|et|y|e|or|with|mit|avec|con|com|in)\s", re.IGNORECASE)
_WORKSPACE = re.compile(r"\(([^()]*)\)(?:\s[-–—]\s.*)?$")
_KIND_OF_CHAT = re.compile(r"\s\((?:dm|group dm|channel|private channel)\)", re.IGNORECASE)
_REPLY_WORDS = frozenset((
    "reply comment thread antwort antworten kommentar kommentieren répondre commenter responder "
    "comentar rispondi rispondere commenta").split())
_MESSAGE_WORDS = _REPLY_WORDS | frozenset(
    "message nachricht mensaje mensagem messaggio 发送给 发消息给".split())
_RECIPIENT_TEXT = re.compile(
    r"\s*(?:(?P<label>to|cc|bcc|an|kopie|blindkopie|à|para)\s*[:：]|(?P<bare>cc|bcc)\b(?!\s*/)"
    r")(?P<who>[^\n]*)", re.IGNORECASE)
_ADDRESS = re.compile(r"[^\s<>,;\"']+@[^\s<>,;\"']+")
_ACCENTS = re.compile("[\u0300-\u036f]")


def are_recipients_named(
    look: Observation, said: Sequence[str], account_name: str, *, is_message: bool,
) -> bool:
    """`said`: the user's own words. `account_name` is theirs too, for "myself". Only a message
    (`is_message`) can go to whom the window or its text field is named after."""
    recipients = _recipients(look, is_message=is_message)
    return bool(recipients) and all(
        _is_named(recipient, _Said(said, account_name)) for recipient in recipients)


class _Said:
    def __init__(self, said: Sequence[str], account_name: str) -> None:
        self.text = _plain(" ".join(said))
        self.words = _names(self.text)
        if _MYSELF & set(_words(self.text)):
            self.words |= _names(account_name)
        self.addresses = {each.rstrip(".?!:)") for each in _ADDRESS.findall(self.text)}


def _is_named(recipient: str, said: _Said) -> bool:
    text = _plain(recipient)
    addresses = {each.rstrip(".") for each in _ADDRESS.findall(text)}
    for address in addresses:
        local = address.split("@")[0]
        # They gave this name with another domain.
        if address not in said.addresses and any(
                each.split("@")[0] == local for each in said.addresses):
            return False
        text = text.replace(address, f" {local} ")
    return any(word in said.words or _is_unspaced(word) and word in said.text
               for word in _names(text))


def says_who_gets_it(look: Observation, field: Element) -> bool:
    """Whether a field for recipients or the label of the message field ("Message Priya") names
    somebody. The title alone can be that of a form."""
    if any(_holds_recipients(each) for each in look.elements if is_editable(each)):
        return bool(_recipients(look, is_message=True))
    return bool(set(_words(field.label or "")) & _MESSAGE_WORDS
                and _names(field.label or "") - _names(look.app.name))


def who_gets_it(look: Observation, field: Element) -> frozenset[str]:
    """The words that name who gets what is written in this field: from the fields for recipients,
    the field's own label ("Message Priya") or a title that says what kind of chat it is ("Priya
    (DM)"). Empty when none of them tells: a page's title alone can stay while its chat changes."""
    named = [each for each in look.elements if is_editable(each) and _holds_recipients(each)]
    if named:
        contents = [read_field(look, each) for each in named]
        is_known = all(content.is_complete for content in contents)
        return frozenset(_words(_plain(" ".join(content.text for content in contents)))
                         if is_known else ())
    words = set(_words(field.label or ""))
    if words & _REPLY_WORDS:
        return frozenset()  # which of several threads, this doesn't say
    app = _names(look.app.name)
    if words & _MESSAGE_WORDS and (in_label := _names(field.label or "") - app):
        return frozenset(in_label)
    title = one_line(without_unread_count(look.window.title or ""))
    kind = _KIND_OF_CHAT.search(title)
    return frozenset(_names(title[:kind.start()]) - app) if kind else frozenset()


def _recipients(look: Observation, *, is_message: bool) -> list[str]:
    """Everybody and every place that the window names as getting it. Empty when they can't be
    read."""
    fields = [each for each in look.elements if is_editable(each) and not each.secure]
    named = [each for each in fields if _holds_recipients(each)]
    in_texts = _recipients_in_texts(look, named)
    if in_texts is None:
        return []
    if named:
        contents = [read_field(look, each) for each in named]
        if not all(content.is_complete for content in contents):
            return []
        in_fields = _split("\n".join(content.text for content in contents))
        return [*in_fields, *in_texts] if in_fields else []
    if not is_message or any(set(_words(each.label or "")) & _SUBJECT_LABELS for each in fields):
        return []
    written = focused_element(look)
    label = written.label if written is not None and _is_message_field(look, written) else None
    if label is None:
        messages = [each for each in fields if _is_message_field(look, each)]
        label = messages[0].label if len(messages) == 1 else None
    title = one_line(without_unread_count(look.window.title or ""))
    if _REPLY_TITLE.match(title):
        title = ""
    in_label, in_title = (_places_in(text, look.app.name) for text in (
        label or "", _WORKSPACE.sub(_without_workspace, title)))
    if set(_words(label or "")) & _REPLY_WORDS and not in_title:
        return []  # others may read a reply too, and nothing says where it is
    return [*in_label, *in_title, *in_texts] if in_label or in_title else []


def _places_in(text: str, app: str) -> list[str]:
    """The parts of a label or a title that name something, but not the app."""
    return [part for part in _split(text.replace("(", "\n").replace(")", "\n"))
            if any(word.isdecimal() for word in _words(part)) or _names(part) - _names(app)]


def _without_workspace(found: re.Match[str]) -> str:
    """"Priya (DM) - Acme - Chatter": after what kind of place it is comes where that is."""
    return found[0] if _names(found[1]) else ""


def _recipients_in_texts(look: Observation, fields: Sequence[Element]) -> list[str] | None:
    """"Cc: Tom Reed" as a plain text. None when such a caption stands alone and no field of that
    name is there: then who it is stands somewhere else."""
    written = {part.id for field in look.elements if is_editable(field)
               for part in (field, *elements_inside(look, field))}
    found: list[str] = []
    for element in look.elements:
        if element.id in written or element.secure:
            continue
        for text in (element.label, element.value):
            match = _RECIPIENT_TEXT.match(text or "")
            if match is None:
                continue
            if match["who"].strip():
                found += _split(match["who"])
            elif not any((match["label"] or match["bare"]).casefold() in _words(each.label or "")
                         for each in fields) and not _is_in_a_control(look, element):
                return None
    return found


def _is_in_a_control(look: Observation, element: Element) -> bool:
    """A button "Cc" adds a field for copies."""
    return any(each.role in PRESSABLE_ROLES for each in (element, *elements_around(look, element)))


def _holds_recipients(field: Element) -> bool:
    words = set(_words(field.label or ""))
    return bool(words & _RECIPIENT_LABELS) and words <= _RECIPIENT_LABELS | _LABEL_FILLERS


def _is_message_field(look: Observation, field: Element) -> bool:
    return (is_editable(field) and field.role != SEARCH_FIELD_ROLE
            and not is_address_bar(look, field))


def _split(text: str) -> list[str]:
    return [part for part in _SEPARATORS.split(text) if _words(part)]


def _plain(text: str) -> str:
    """Without case and accents. The vowel signs of other scripts stay: they tell names apart."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    return unicodedata.normalize("NFC", _ACCENTS.sub("", folded))


def _words(text: str) -> list[str]:
    kept = "".join(char if unicodedata.category(char)[0] in "LMN" else " "
                   for char in unicodedata.normalize("NFC", text.casefold()))
    return kept.split()


_PLAIN_GENERIC_WORDS: Collection[str] = frozenset(map(_plain, _GENERIC_WORDS))


def _names(text: str) -> set[str]:
    """The words that can name somebody."""
    return {word for word in _words(_plain(text))
            if (len(word) > 1 or _is_unspaced(word)) and not word.isdecimal()
            and word not in _PLAIN_GENERIC_WORDS}


def _is_unspaced(word: str) -> bool:
    """Chinese, Japanese and Thai write their words together."""
    return len(word) > 1 and all(any(first <= char <= last for first, last in (
        ("\u0e00", "\u0eff"), ("\u3040", "\u30ff"), ("\u3400", "\u9fff"))) for char in word)
