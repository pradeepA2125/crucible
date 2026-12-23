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
    SEARCH_FIELD_ROLE,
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
_SEPARATORS = re.compile(r"[,;&+\n、，；]|\s(?:and|und|et|y|e)\s", re.IGNORECASE)
_TITLE_END = re.compile(r"\s[-–—|•·]\s|\s\(")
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


def _recipients(look: Observation, *, is_message: bool) -> list[str]:
    """Empty when they can't be read."""
    fields = [each for each in look.elements if is_editable(each) and not each.secure]
    named = [each for each in fields if _holds_recipients(each)]
    if named:
        contents = [read_field(look, each) for each in named]
        if not all(content.is_complete for content in contents):
            return []
        return _split("\n".join(content.text for content in contents))
    if not is_message or any(set(_words(each.label or "")) & _SUBJECT_LABELS for each in fields):
        return []
    app = _names(look.app.name)
    written = focused_element(look)
    label = written.label if written is not None and _is_message_field(look, written) else None
    if label is None:
        messages = [each for each in fields if _is_message_field(look, each)]
        label = messages[0].label if len(messages) == 1 else None
    title = one_line(without_unread_count(look.window.title or ""))
    if _REPLY_TITLE.match(title):
        title = ""
    for text in (label or "", _TITLE_END.split(title)[0]):
        if _names(text) - app:
            return _split(text)
    return []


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
