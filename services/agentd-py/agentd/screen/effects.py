"""What an acting step does to the world, decided by code. `outward` and `destructive` steps
are announced before they happen, so whatever can't be judged counts as `outward`. The model's own
declaration can raise the result and never lower it."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    PRESSABLE_ROLES,
    SEARCH_FIELD_ROLE,
    Point,
    click_point,
    element_by_id,
    elements_around,
    elements_inside,
    field_key,
    focused_element,
    has_same_text,
    is_address_bar,
    is_editable,
    may_miss_children,
    place_of,
    read_field,
    texts_inside,
)

Effect = Literal["read", "write", "outward", "destructive"]
Kind = Literal["send", "delete", "replace", "buy", "share", "other"]

_RANKS: dict[str, tuple[int, Effect]] = {
    "read": (0, "read"), "write": (1, "write"),
    "outward": (2, "outward"), "destructive": (3, "destructive")}


@dataclass(frozen=True)
class LabelRule:
    effect: Effect
    kind: Kind


_SEND = LabelRule("outward", "send")
_SHARE = LabelRule("outward", "share")
_OUTWARD = LabelRule("outward", "other")
_BUY = LabelRule("destructive", "buy")
_DELETE = LabelRule("destructive", "delete")
_DESTRUCTIVE = LabelRule("destructive", "other")
# Mostly it only opens a page, a form or a draft: see `_as_it_is_here`.
_OPENING = LabelRule("write", "other")
# Which rule wins when a label matches several, strongest first.
_PRECEDENCE = (_BUY, _DELETE, _DESTRUCTIVE, _SEND, _SHARE, _OUTWARD, _OPENING)

# The one place that says what a word on a control means: its effect and its kind.
_RULES_BY_WORDS: dict[LabelRule, tuple[str, ...]] = {
    _SEND: ("send", "post", "resend", "tweet"),
    _SHARE: ("share", "invite", "publish", "repost", "retweet", "airdrop", "make public"),
    _OPENING: ("reply", "forward", "comment", "ok", "okay", "yes", "continue", "email",
               "schedule"),
    # "Submit" may be any form, so it isn't called a message.
    _OUTWARD: ("submit", "confirm", "accept", "decline", "maybe", "rsvp",
               "call", "join", "subscribe", "book",
               "agree", "allow", "approve", "sign", "authorize", "authorise", "reserve",
               "dial", "facetime", "merge", "deploy", "release", "follow", "unfollow",
               "connect", "answer", "hang up", "create event", "add to cart",
               "log out", "sign out", "place your order", "trial", "try for free", "try it free",
               "renew", "send money", "become a member"),
    _BUY: ("buy", "pay", "payment", "purchase", "transfer", "order", "checkout", "donate",
           "withdraw", "bid", "reorder", "upgrade", "rent", "check out", "place bid",
           "place order"),
    _DELETE: ("delete", "remove", "archive", "erase", "discard", "trash", "empty", "uninstall",
              "reset", "replace", "bin", "overwrite", "clear", "cut", "revert", "wipe",
              "destroy", "purge", "unsend", "junk", "don't save", "dont save", "do not save"),
    _DESTRUCTIVE: ("unsubscribe", "leave", "deactivate", "sell", "trade", "close account",
                   "cancel subscription", "start free trial", "without saving"),
}
# The clear words of German, French, Spanish, Portuguese and Italian. In any other language an
# unknown button asks only while a draft is open.
_FOREIGN_RULES: dict[LabelRule, tuple[str, ...]] = {
    _SEND: ("senden", "absenden", "versenden", "abschicken", "posten",
            "envoyer", "renvoyer", "poster",
            "enviar", "reenviar", "postar",
            "invia", "inviare"),
    _SHARE: ("teilen", "veröffentlichen",
             "partager", "publier",
             "compartir", "publicar", "compartilhar", "partilhar",
             "condividi", "condividere", "pubblica", "pubblicare"),
    _OPENING: ("antworten", "allen antworten", "répondre", "responder", "rispondi",
               "rispondere"),
    _OUTWARD: ("zahlungspflichtig", "kostenpflichtig", "buchen", "reservieren", "abonnieren",
               "réserver", "s'abonner", "reservar", "suscribirse", "assinar", "prenota",
               "abbonati"),
    _BUY: ("kaufen", "bezahlen", "jetzt zahlen", "bestellen",
           "acheter", "payer", "commander",
           "comprar", "pagar", "pedir", "hacer pedido", "realizar pedido",
           "fazer pedido", "encomendar",
           "acquista", "acquistare", "compra", "comprare", "paga", "pagare", "ordina",
           "ordinare"),
    _DELETE: ("löschen", "entfernen",
              "supprimer", "effacer", "enlever", "retirer",
              "eliminar", "borrar", "suprimir", "quitar", "excluir", "apagar", "remover",
              "elimina", "eliminare", "cancella", "cancellare", "rimuovi", "rimuovere"),
}
_PHRASES: dict[tuple[str, ...], LabelRule] = {
    tuple(phrase.split()): rule for rules in (_RULES_BY_WORDS, _FOREIGN_RULES)
    for rule, phrases in rules.items() for phrase in phrases}
BUYING_PHRASES = frozenset(phrase for phrase, rule in _PHRASES.items() if rule == _BUY)
_FOREIGN_WORDS = frozenset(phrase for phrases in _FOREIGN_RULES.values() for phrase in phrases)

# What sends, submits, posts, buys or deletes by its name. "Share", "Reply" or "Checkout" often only
# open the next page or a draft, so they are not among these.
_SENDING_PHRASES = frozenset(tuple(phrase.split()) for phrase in (
    *_RULES_BY_WORDS[_SEND], *_FOREIGN_RULES[_SEND], *_FOREIGN_RULES[_BUY],
    "submit", "publish", "repost", "retweet", "make public", "buy", "pay", "purchase", "donate",
    "place order", "place bid", "delete", "erase", "discard",
    "veröffentlichen", "publier", "publicar", "pubblica", "pubblicare",
    "löschen", "supprimer", "effacer", "eliminar", "borrar", "suprimir", "excluir", "apagar",
    "elimina", "eliminare", "cancella", "cancellare"))
# With one of these a label may mean the next page, or the opposite.
_HOLDING_WORDS = frozenset((
    "next continue confirm accept agree ok okay yes allow approve later options undo cancel not "
    "don't dont no weiter nicht suivant continuer ne pas siguiente continuar próximo não avanti "
    "continua non").split())

# Clear wherever they stand, also in the middle of a sentence.
_CLEAR_PHRASES = frozenset(tuple(phrase.split()) for phrase in (
    "without saving", "make public", "cancel subscription", "start free trial",
    "close account"))
# Where one of the words above means something else.
_HARMLESS_PHRASES = frozenset(tuple(phrase.split()) for phrase in (
    "release notes", "merge cells", "follow up", "show answer", "show answers",
    "view schedule", "show schedule", "antworten anzeigen", "zellen teilen", "ordina per"))
# They count in a command only as its first word: "Sort by order", "Movie poster".
_ONLY_FIRST_WORDS = frozenset({
    "order", "poster", "commander", "payer", "responder", "antworten", "ordina"})
# Ordinary in a sentence, so they name an action only in a label of a few words.
_WEAK_WORDS = frozenset({
    "ok", "okay", "yes", "continue", "agree", "allow", "approve", "sign", "upgrade", "comment",
    "order", "book", "call", "join", "maybe", "reserve", "rent", "sell", "trade", "dial",
    "facetime", "email", "merge", "deploy", "release", "follow", "connect", "answer",
    "schedule"}) | _ONLY_FIRST_WORDS
# Weak too, but what they lose is gone, so they also count in content.
_WEAK_LOSING_WORDS = frozenset({"leave", "clear", "reset", "empty", "cut", "revert", "replace"})

# How far into a command each kind of word counts, by the length of its label.
_COMMAND_WORDS = 8
_COMMAND_START = 3
_WEAK_COMMAND_WORDS = 4
_CONTENT_WORDS = 3
# The strip says "Sending" and the like only for a command this short.
_CLEAR_COMMAND_WORDS = 3

_WORD = re.compile(r"\d+|[^\W\d_]+(?:'[^\W\d_]+)*")
_CAMEL_CASE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_APOSTROPHES = str.maketrans(dict.fromkeys("\u2019\u2018\u02bc\u00b4`", "'"))

# What a button that only edits, or only shows something, is called: at least one word of the
# first kind and none that is in neither.
_EDITING_WORDS = frozenset((
    "bold italic underline strikethrough list lists checklist link links hyperlink quote "
    "blockquote code font fonts color colour highlight format formatting emoji emojis gif gifs "
    "attach attachment attachments mention mentions undo redo copy paste suggestion suggestions "
    "expand collapse").split())
_EDITING_FILLERS = frozenset((
    "a an the and to as add insert show hide open close toggle text block size style bulleted "
    "bullet numbered ordered unordered file files photo photos image images someone "
    "menu picker b i u k z c v x").split())

# Buttons beside Send that change neither the message nor who gets it by being there.
_TOOL_WORDS = frozenset((
    "send schedule for later more options formatting record video audio voice clip message "
    "microphone camera sticker stickers shortcuts run using drive signature discard draft delete "
    "cancel dictate dictation shift enter ctrl cmd now run shortcut set up time meet meeting "
    "confidential mode copilot help me write app apps loop component components workflow "
    "workflows create compose actions delivery insert").split())
# Alone these are no tool: the chat of a meeting, a channel for help, a file that is attached.
_MAY_NAME_WHAT_IS_SENT = frozenset((
    "send a the me meeting help app apps photo photos image images file files video audio voice "
    "clip message").split())
# A tick on one of these changes how the message looks, not what it says or who gets it.
_FORMATTING_WORDS = frozenset((
    "bold italic underline strikethrough list lists checklist quote blockquote code font fonts "
    "color colour highlight format formatting").split())
_SHORTCUT = re.compile(
    r"\((?=[^()]*(?:[⌘⇧⌥⌃↩⏎]|\b(?:ctrl|cmd|alt|shift|option|enter)\b))"
    r"(?:[⌘⇧⌥⌃↩⏎+\s]|\b(?:ctrl|cmd|alt|shift|option|enter|return|\w)\b)*\)\s*$", re.IGNORECASE)

# With one of these in its name, and no word that asks, a button only opens or closes something.
_OPENING_WORDS = frozenset((
    "compose close cancel back menu account profile settings preferences search more options "
    "inbox home help expand collapse tab filter sort view show new").split())
# A field of one line called by one of these can send what is typed with Return.
_SENDING_FIELD_WORDS = frozenset((
    "message comment reply post chat say tweet nachricht kommentar antwort message commentaire "
    "mensaje comentario mensagem comentário messaggio commento").split())
_MAIL_ADDRESS = re.compile(r"\S@\S+\.\w")
_SEARCH_PARAMETERS = frozenset(("q", "query", "search", "search_query", "k", "p"))
_MAX_ADDRESS_CHARS = 180
_MAX_PARAMETER_CHARS = 20  # of all the values together
_MAX_FRAGMENT_CHARS = 40
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:(?!\d)", re.IGNORECASE)  # "localhost:3000" has a port

_FILE_NAME = re.compile(r".{0,60}\S\.[a-z][a-z0-9]{1,4}", re.IGNORECASE)

_COMMAND_ROLES = PRESSABLE_ROLES - {"AXLink"}
# The other commands only open a menu or tick a box.
_MAY_SEND_ROLES = frozenset({"AXButton", "AXMenuItem"})
_CONTROL_ROLES = PRESSABLE_ROLES | {
    "AXRadioButton", "AXTab", "AXMenuBarItem", "AXDisclosureTriangle", "AXSwitch", "AXSlider"}
_ROW_ROLES = frozenset({"AXRow", "AXOutlineRow", "AXCell"})
_TEXT_ROLES = _ROW_ROLES | {"AXStaticText"}
# A press on a text in one of these presses what holds it.
_HOLDER_ROLES = _ROW_ROLES | (_CONTROL_ROLES - PRESSABLE_ROLES) | {"AXGroup"}
_HARMLESS_WITHOUT_NAME = _TEXT_ROLES | {"AXDisclosureTriangle"}
# Some editors have the cursor in one of these instead of in a text field.
_MAY_BE_EDITORS = frozenset({"AXWebArea", "AXGroup", "AXScrollArea"})
# Return on one of these opens or renames an item, or runs a search.
_MAX_LINE_HEIGHT = 60
_RETURN_IS_LOCAL = frozenset({
    SEARCH_FIELD_ROLE, "AXRow", "AXOutlineRow", "AXCell", "AXTable", "AXOutline", "AXList"})
_COMMAND = frozenset({"cmd"})
_COMMAND_SHIFT = frozenset({"cmd", "shift"})
_NAVIGATION_KEYS = frozenset({
    "escape", "tab", "up", "down", "left", "right", "pageup", "pagedown", "home", "end"})
_COMMAND_KEYS = frozenset({"a", "f", "k", "l", "n", "r", "t", "z"})


def _plain(text: str) -> str:
    """Without invisible characters and wide letters, which a person can't tell apart."""
    text = unicodedata.normalize("NFKC", text.translate(_APOSTROPHES))
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def _words(text: str) -> list[str]:
    return _WORD.findall(_plain(text).casefold())


def words_in(text: str) -> frozenset[str]:
    return frozenset(_words(text))


def _named_value(element: Element) -> str | None:
    """Its value, unless that is only a number (a checkbox's state)."""
    words = _words(element.value) if element.value and not element.secure else []
    return element.value if any(not word.isdecimal() for word in words) else None


def _named_label(element: Element) -> str | None:
    return element.label if element.label and _words(element.label) else None


def control_names(element: Element) -> list[str]:
    """What a control is called, leaving out a text without a word."""
    return [name for name in (_named_label(element), _named_value(element)) if name]


# ---------------------------------------------------------------- what a text means


@dataclass(frozen=True)
class _Match:
    phrase: tuple[str, ...]
    start: int
    length: int  # words in the whole text

    @property
    def span(self) -> range:
        return range(self.start, self.start + len(self.phrase))

    @property
    def is_first(self) -> bool:
        return self.start == 0

    @property
    def is_last(self) -> bool:
        return self.start + len(self.phrase) == self.length


def _places(phrases: Iterable[tuple[str, ...]], words: list[str]) -> list[_Match]:
    return [_Match(phrase, start, len(words))
            for phrase in phrases for start in range(len(words))
            if tuple(words[start:start + len(phrase)]) == phrase]


def _matches(words: list[str]) -> list[_Match]:
    harmless = {at for match in _places(_HARMLESS_PHRASES, words) for at in match.span}
    return [match for match in _places(_PHRASES, words) if not harmless.issuperset(match.span)]


def _readings(text: str) -> tuple[list[str], list[str]]:
    """"sendMessage" is two words in the second one."""
    return _words(text), _words(_CAMEL_CASE.sub(" ", _plain(text)))


def contains_phrase(text: str, phrases: frozenset[tuple[str, ...]]) -> bool:
    """Wherever it stands, and however long the text is."""
    return any(_places(phrases, words) for words in _readings(text))


def _is_weak(match: _Match) -> bool:
    return (_WEAK_WORDS | _WEAK_LOSING_WORDS).issuperset(match.phrase)


def _counts_in_command(match: _Match) -> bool:
    if match.phrase in _CLEAR_PHRASES:
        return True
    if _ONLY_FIRST_WORDS.issuperset(match.phrase):
        return match.is_first
    if _is_weak(match):
        return match.length <= _WEAK_COMMAND_WORDS or match.is_first
    return match.length <= _COMMAND_WORDS or match.start < _COMMAND_START


def _counts_in_content(match: _Match) -> bool:
    if match.phrase in _CLEAR_PHRASES:
        return True
    is_short = match.length <= _CONTENT_WORDS
    if _WEAK_WORDS.issuperset(match.phrase):
        return False
    if _WEAK_LOSING_WORDS.issuperset(match.phrase):
        return is_short and match.is_first
    return match.is_first or (is_short and match.is_last)


def _strongest(matches: list[_Match]) -> LabelRule | None:
    found = {_PHRASES[match.phrase] for match in matches}
    return next((rule for rule in _PRECEDENCE if rule in found), None)


def _command_rule(text: str) -> LabelRule | None:
    """For the label of a button or menu item, which says what it does."""
    return _strongest([match for reading in _readings(text) for match in _matches(reading)
                       if _counts_in_command(match)])


def _is_sending_name(text: str) -> bool:
    words = _words(text)
    return _HOLDING_WORDS.isdisjoint(words) and any(
        match.phrase in _SENDING_PHRASES and _counts_in_command(match)
        for match in _matches(words))


def _content_rule(text: str) -> LabelRule | None:
    """For anything else, which can be any sentence: a subject, a title, a last message."""
    return _strongest([match for match in _matches(_words(text)) if _counts_in_content(match)])


def _link_rule(text: str) -> LabelRule | None:
    """A link that says no more than "OK" or "Order" is a button."""
    return _PHRASES.get(tuple(_words(text))) or _content_rule(text)


def is_foreign_command(text: str) -> bool:
    """Whether it is one of the words of another language, alone."""
    return " ".join(_words(text)) in _FOREIGN_WORDS


def _only_edits(text: str) -> bool:
    words = set(_words(text))
    return bool(words & _EDITING_WORDS) and words <= _EDITING_WORDS | _EDITING_FILLERS


def is_formatting(name: str) -> bool:
    words = set(_words(_SHORTCUT.sub("", _plain(name))))
    return bool(words & _FORMATTING_WORDS) and words <= _FORMATTING_WORDS | _EDITING_FILLERS


def is_plain_tool(name: str) -> bool:
    """Whether a button beside Send is known to be a tool. It does nothing until it is pressed, so
    it only matters when its name can say who gets the message or what goes with it: a person, a
    file. Whatever isn't a known tool may be that. What pressing it does is judged elsewhere."""
    if is_drafts_button(name):
        return True
    words = _words(_SHORTCUT.sub("", _plain(name)))
    if words[:1] == ["to"] or words[:2] == ["send", "to"]:
        return False
    return (set(words) <= _EDITING_WORDS | _EDITING_FILLERS | _TOOL_WORDS
            and (not words or not set(words) <= _MAY_NAME_WHAT_IS_SENT or words == ["send"]))


def is_drafts_button(name: str) -> bool:
    """Slack shows this button beside Send as soon as there is a draft."""
    return name.strip().casefold() == "manage drafts"


def is_send_button(name: str) -> bool:
    """By its whole name, and only in English: elsewhere the user is asked once more."""
    return _words(_SHORTCUT.sub("", _plain(name))) in (
        ["send"], ["send", "now"], ["send", "message"])


def _is_file_name(text: str) -> bool:
    """"delete_me.txt" is one, but "Delete account.now" may be an action."""
    text = text.strip()
    starts_with_action = any(
        match.is_first and not _is_weak(match) for match in _matches(_words(text)))
    return bool(_FILE_NAME.fullmatch(text)) and not (starts_with_action and len(text.split()) > 1)


def _listed_text_rule(text: str) -> LabelRule | None:
    return None if _is_file_name(text) else _content_rule(text)


# ---------------------------------------------------------------- what a press hits


@dataclass(frozen=True)
class PressTarget:
    """What a press comes down to: the strongest of everything it may hit."""
    element: Element
    effect: Effect
    name: str | None  # the text it was judged by
    rule: LabelRule | None = None
    is_command: bool = False  # `name` says what a button does, not what it shows

    @property
    def strength(self) -> tuple[int, int]:
        precedence = -_PRECEDENCE.index(self.rule) if self.rule else -len(_PRECEDENCE)
        return _RANKS[self.effect][0], precedence

    @property
    def kind(self) -> Kind:
        is_clear = (self.is_command and self.name is not None
                    and len(_words(self.name)) <= _CLEAR_COMMAND_WORDS)
        return self.rule.kind if self.rule and is_clear else "other"


def _judged(
    element: Element, texts: list[str], rule_of: Callable[[str], LabelRule | None],
) -> list[PressTarget]:
    return [PressTarget(element, rule.effect, text, rule, rule_of is _command_rule)
            for text in texts if (rule := rule_of(text))]


def _judged_names(element: Element) -> list[PressTarget]:
    """What its own label and value ask for."""
    label, value = _named_label(element), _named_value(element)
    if element.role in _COMMAND_ROLES:
        label_rule, value_rule = _command_rule, _content_rule
    elif element.role == "AXLink":
        label_rule, value_rule = _link_rule, _content_rule if label else _link_rule
    elif element.role in _TEXT_ROLES:
        label_rule = value_rule = _listed_text_rule
    else:
        label_rule = value_rule = _content_rule
    return [*_judged(element, [label] if label else [], label_rule),
            *_judged(element, [value] if value else [], value_rule)]


def _captions(observation: Observation, element: Element) -> list[str]:
    return [text for text in texts_inside(observation, element) if _words(text)]


def _judged_captions(observation: Observation, element: Element) -> list[PressTarget]:
    """What the texts in it ask for, where they say what it is."""
    texts = _captions(observation, element)
    if element.role in _ROW_ROLES:
        return [] if control_names(element) else _judged(element, texts, _listed_text_rule)
    if element.role in _COMMAND_ROLES and not _named_label(element):
        # Together too: "Don't" and "Save" can be two texts.
        return _judged(element, [*texts, " ".join(texts)], _command_rule)
    if element.role == "AXLink" and not control_names(element):
        return _judged(element, texts, _link_rule)
    if element.role in _CONTROL_ROLES or not control_names(element):
        return _judged(element, texts, _content_rule)
    return []


def _own_targets(observation: Observation, element: Element) -> list[PressTarget]:
    return [*_judged_names(element), *_judged_captions(observation, element)]


def _is_wordless_text(element: Element) -> bool:
    """An icon: it shows something, but nothing that can be read."""
    text = f"{element.label or ''}{element.value or ''}".strip()
    return bool(text) and not _words(text)


def _own_target(observation: Observation, element: Element) -> PressTarget:
    """The element judged by its own names and the texts that caption it."""
    names = control_names(element)
    if is_editable(element):  # a press only puts the cursor there
        return PressTarget(element, "write", names[0] if names else None)
    ruled = _own_targets(observation, element)
    if ruled:
        return _as_it_is_here(observation, max(ruled, key=lambda target: target.strength))
    caption = names[0] if names else " ".join(_captions(observation, element)) or None
    is_harmless = (not _is_unnamed(observation, element)
                   or not _is_in_dialog(observation, element))
    return PressTarget(element, "write" if is_harmless else "outward", caption)


def _is_unnamed(observation: Observation, element: Element) -> bool:
    """Nothing says what a press on it does."""
    return not control_names(element) and not (
        element.role in _HARMLESS_WITHOUT_NAME and not _is_wordless_text(element))


def _is_in_dialog(observation: Observation, element: Element) -> bool:
    """There a button answers a question, such as whether to delete something. One in which a
    text is written, such as a new mail on a web page, asks nothing."""
    return any((holder.dialog or holder.role in ("AXSheet", "AXDialog"))
               and not any(part.role == "AXTextArea"
                           for part in elements_inside(observation, holder))
               for holder in elements_around(observation, element))


# By the convention of the Mac "Delete…" in a menu opens a dialog with a button of its own.
_OPENS_A_DIALOG = re.compile(r"^\s*\S+(?:\s+\S+){0,2}\s?(?:…|\.\.\.)")


def _as_it_is_here(observation: Observation, target: PressTarget) -> PressTarget:
    if (target.element.role == "AXMenuItem" and target.rule in (_DELETE, _SEND, _SHARE)
            and _OPENS_A_DIALOG.match(target.name or "")):
        return replace(target, effect="write", rule=_OPENING)
    if (target.rule == _OPENING and target.element.role != "AXMenuItem"
            and _is_in_dialog(observation, target.element)):
        return replace(target, effect="outward", rule=_OUTWARD)
    return target


def _opens_as_a_whole(observation: Observation, element: Element) -> bool:
    """A row or group with a name. A star at its edge doesn't make opening it a risk."""
    if element.role in _ROW_ROLES:
        return bool(control_names(element) or _captions(observation, element))
    return element.role == "AXGroup" and bool(control_names(element))


def _controls_hit(observation: Observation, element: Element) -> list[Element]:
    """The controls a press on something else can end up on: one that holds it, one that lies
    where the click lands, and any in it unless it opens as a whole."""
    point = click_point(observation, element)
    held = {other.id for other in elements_around(observation, element)}
    if not _opens_as_a_whole(observation, element):
        held.update(other.id for other in elements_inside(observation, element))
    at = next(at for at, each in enumerate(observation.elements) if each.id == element.id)
    # What comes earlier in the listing and doesn't hold it lies below: a mail under a menu.
    return [other for place, other in enumerate(observation.elements)
            if other.role in PRESSABLE_ROLES and other.id != element.id
            and (other.id in held or place > at and _covers(other, point))]


def _parts_hit(observation: Observation, element: Element) -> list[Element]:
    """The texts and other parts of it that lie where the click lands."""
    point = click_point(observation, element)
    return [part for part in elements_inside(observation, element)
            if part.role not in PRESSABLE_ROLES and not is_editable(part)
            and _covers(part, point)]


def _holders(observation: Observation, element: Element) -> list[Element]:
    """The rows, cells and named groups that a press on a part of them presses."""
    if element.role in _CONTROL_ROLES or element.role in ("AXRow", "AXOutlineRow"):
        return []
    return [holder for holder in elements_around(observation, element)
            if holder.role in _HOLDER_ROLES
            and (holder.role != "AXGroup" or control_names(holder))]


def texts_pressed(observation: Observation, element: Element) -> list[str]:
    """Everything that says what a press on it does: its own names and texts, and those of all
    that the press may hit instead."""
    if is_editable(element):
        return []
    hit = [element]
    if element.role not in _CONTROL_ROLES or not control_names(element):
        hit += [*_controls_hit(observation, element), *_parts_hit(observation, element),
                *_holders(observation, element)]
    else:
        hit = controls_pressed(observation, element)
    return [text for each in hit
            for text in (*control_names(each), *_captions(observation, each))]


def controls_pressed(observation: Observation, element: Element) -> list[Element]:
    """The control itself and what in it lies where a click lands, or for anything else those
    that a press on it can end up on."""
    if element.role not in _CONTROL_ROLES:
        return _controls_hit(observation, element)
    point = click_point(observation, element)
    return [element, *(other for other in elements_inside(observation, element)
                       if other.role in PRESSABLE_ROLES
                       and (place_of(other) is None or _covers(other, point)))]


def is_row(element: Element) -> bool:
    return element.role in _ROW_ROLES


def _covers(element: Element, point: Point | None) -> bool:
    place = place_of(element)
    return place is not None and point is not None and place.covers(point)


def _with_draft_open(observation: Observation, target: PressTarget) -> PressTarget:
    """A button that no rule knows can be "Send" in any language."""
    element = target.element
    if target.effect != "write":
        return target
    if _is_unnamed(observation, element):
        return replace(target, effect="outward")
    if element.role not in _MAY_SEND_ROLES and target.rule != _OPENING:
        return target
    names = control_names(element) or _captions(observation, element)
    is_known = all(_only_edits(name) or _names_an_address(name) for name in names)
    return target if is_known else replace(target, effect="outward")


def _names_an_address(name: str) -> bool:
    """A person among the suggestions for a recipient."""
    return bool(_MAIL_ADDRESS.search(name)) and _command_rule(name) is None


def _is_all_over(control: Element, element: Element) -> bool:
    """A button as large as the row it is in opens the row."""
    place, inner = place_of(control), place_of(element)
    return (element.role in _ROW_ROLES and place is not None and inner is not None
            and place.holds(inner))


def press_target(
    observation: Observation, element: Element, *, has_draft: bool = False,
) -> PressTarget:
    """`has_draft`: a text of the operator's is still in its field (`has_open_draft`)."""
    own = _own_target(observation, element)
    if has_draft:
        own = _with_draft_open(observation, own)
    if is_editable(element) or (element.role in _CONTROL_ROLES and control_names(element)):
        return own
    targets = [own]
    for control in _controls_hit(observation, element):
        target = _own_target(observation, control)
        if has_draft and not _is_all_over(control, element):
            target = _with_draft_open(observation, target)
        targets.append(target)
    others = [target for part in _parts_hit(observation, element)
              for target in _judged_names(part)]
    others += [target for holder in _holders(observation, element)
               for target in _own_targets(observation, holder)]
    targets += [_as_it_is_here(observation, target) for target in others]
    # Without a place, or in a listing that ended inside it, a control in it can't be ruled out.
    if has_draft and (place_of(element) is None or may_miss_children(observation, element)):
        targets.append(PressTarget(element, "outward", own.name))
    return max(targets, key=lambda target: target.strength)


# ---------------------------------------------------------------- an open draft


def can_hold_a_draft(observation: Observation, field: Element) -> bool:
    return (is_editable(field) and not field.secure and not _is_single_line(observation, field)
            and not _is_for_finding(observation, field))


def has_open_draft(
    observation: Observation, typed: Mapping[str, str], draft_app: str | None = None,
) -> bool:
    """Whether a text the operator typed is still in its field, whatever became of it there.
    What was typed into a search field, an address bar or a field such as "To" or "Subject" is no
    draft: only the message is.

    `draft_app` is the app in which a draft was typed that no step has sent or let go of. A
    look at that app without the field, such as a dialog, doesn't show that it is gone."""
    fields = [(field_key(element), read_field(observation, element))
              for element in observation.elements
              if can_hold_a_draft(observation, element)]
    own = [content for key, content in fields if key in typed]
    if any(content.text.strip() or not content.is_complete for content in own):
        return True
    # Some fields lose their name with the first letter.
    if any(text.strip() and has_same_text(content.text, text)
           for _, content in fields for text in typed.values()):
        return True
    return not own and draft_app == one_line(observation.app.name)


# ---------------------------------------------------------------- keys


@dataclass(frozen=True)
class Chord:
    key: str
    modifiers: frozenset[str]


def parse_chord(keys: object) -> Chord | None:
    if not isinstance(keys, str) or not keys:
        return None
    *modifiers, key = keys.lower().split("+")
    return Chord(key, frozenset(modifiers))


def _stronger(one: Effect, other: Effect) -> Effect:
    return max(_RANKS[one], _RANKS[other])[1]


def _overwrite_effect(
    field: Element, observation: Observation, typed: Mapping[str, str],
) -> Effect:
    """For a step that can remove everything in a field."""
    present = read_field(observation, field)
    is_own = has_same_text(present.text, typed.get(field_key(field), ""))
    is_empty = not present.text.strip()
    return "write" if present.is_complete and (is_empty or is_own) else "destructive"


def is_pressed_by_space(element: Element) -> bool:
    """Anywhere else a space may be typed, over whatever is selected there."""
    return element.role in _CONTROL_ROLES or element.role in _ROW_ROLES


def is_reload(chord: Chord | None) -> bool:
    return chord is not None and chord.key == "r" and "cmd" in chord.modifiers


def drafts_lost_by_reload(
    observation: Observation, typed: Mapping[str, str],
) -> list[Element]:
    """The larger text fields, and whatever has the cursor, with text that isn't the
    operator's. An address bar without the cursor keeps its text."""
    return [element for element in observation.elements
            if (element.role == "AXTextArea" or (
                element.id == observation.focused
                and (is_editable(element) or element.role in _MAY_BE_EDITORS)))
            and _overwrite_effect(element, observation, typed) == "destructive"]


def can_carry_something_out(address: str) -> bool:
    """Whether opening it could hand over more than which page is wanted. What isn't an address
    is a search. A path or a host name can hide something too: that isn't noticed."""
    address = address.strip()
    if " " in address and not _SCHEME.match(address):
        return False
    scheme = _SCHEME.match(address)
    if scheme and scheme[0].casefold() not in ("http:", "https:"):
        return True
    try:
        parts = urlsplit(address if scheme else f"https://{address}")
        parameters = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return True
    is_search = len(parameters) == 1 and parameters[0][0].casefold() in _SEARCH_PARAMETERS
    carried = 0 if is_search else sum(len(value) for _, value in parameters)
    return ("@" in parts.netloc or len(address) > _MAX_ADDRESS_CHARS
            or len(parts.fragment) > _MAX_FRAGMENT_CHARS or carried > _MAX_PARAMETER_CHARS)


def _is_table_cell(observation: Observation, field: Element) -> bool:
    """A field without a name that fills one line of a list or table, such as the name of a new
    item. A message is written below its list, not in one of its lines."""
    if field.role not in ("AXTextField", "AXComboBox") or _words(field.label or ""):
        return False
    lines = [each for each in elements_around(observation, field)
             if each.role in _ROW_ROLES | {"AXList", "AXTable", "AXOutline"}]
    place = place_of(lines[-1]) if lines else None
    return place is not None and place.height <= _MAX_LINE_HEIGHT


def _is_single_line(observation: Observation, field: Element) -> bool:
    """Whether plain Return in it takes an entry or ends the line, and sends no message."""
    if _is_table_cell(observation, field):
        return True
    words = set(_words(field.label or ""))
    return (field.role in ("AXTextField", "AXComboBox") and bool(words)
            and not words & _SENDING_FIELD_WORDS)


def _is_for_finding(observation: Observation, field: Element) -> bool:
    """What is in it is no text of the user's: a search or an address."""
    return field.role == SEARCH_FIELD_ROLE or is_address_bar(observation, field)


def _key_effect(
    chord: Chord | None, observation: Observation, typed: Mapping[str, str], *,
    has_draft: bool,
) -> Effect:
    focused = focused_element(observation)
    if chord is None or not chord.modifiers <= _COMMAND_SHIFT:
        return "outward"
    if chord.key == "return":
        if focused is not None and is_address_bar(observation, focused):
            text = read_field(observation, focused)
            is_known = text.is_complete and bool(text.text.strip())
            return ("write" if is_known and not can_carry_something_out(text.text)
                    else "outward")
        if focused is not None and not chord.modifiers and _is_single_line(observation, focused):
            return "write"
        if focused is None or is_editable(focused) or focused.role in _RETURN_IS_LOCAL:
            is_local = focused is not None and focused.role in _RETURN_IS_LOCAL
            return "write" if is_local else "outward"
        # It presses the focused control or the default button.
        return _stronger("outward", press_target(observation, focused).effect)
    if chord.key == "delete":
        if chord.modifiers == _COMMAND_SHIFT:  # empties the Trash or the browsing data
            return "destructive"
        if focused is None or not is_editable(focused):
            return "destructive"
        # With the whole text selected before it (⌘A), one key wipes the field.
        return _overwrite_effect(focused, observation, typed)
    if chord == Chord("space", frozenset()) and focused is not None:
        if is_editable(focused):
            return _overwrite_effect(focused, observation, typed)
        if not is_pressed_by_space(focused):
            return "destructive"
        return press_target(observation, focused, has_draft=has_draft).effect
    if is_reload(chord):
        return "destructive" if drafts_lost_by_reload(observation, typed) else "write"
    is_harmless = (chord.key in _NAVIGATION_KEYS if not chord.modifiers
                   else "cmd" in chord.modifiers and chord.key in _COMMAND_KEYS)
    # ⇧⌘D sends in Mail; every other chord left here is one the helper doesn't know.
    return "write" if is_harmless else "outward"


def may_end_a_draft(step: Mapping[str, object], observation: Observation) -> bool:
    """Whether a press or key clearly sends, submits, posts, buys or deletes: by the name of the
    button, or as Return in a text field. In doubt it doesn't, which only costs a countdown more."""
    if step.get("type") == "press":
        control = element_by_id(observation, step.get("element_id"))
    else:
        control, chord = focused_element(observation), parse_chord(step.get("keys"))
        if control is None or chord is None or control.secure:
            return False
        if is_editable(control):
            return (chord.key == "return" and chord.modifiers <= {"cmd"}
                    and control.role != SEARCH_FIELD_ROLE
                    and not is_address_bar(observation, control))
        if chord.modifiers or chord.key not in ("return", "space"):
            return False
    if control is None or control.role not in _COMMAND_ROLES:
        return False
    names = control_names(control) or _captions(observation, control)
    return any(map(_is_sending_name, names))


def _type_effect(
    step: Mapping[str, object], field: Element, observation: Observation,
    typed: Mapping[str, str],
) -> Effect:
    if not step.get("replace") or _is_for_finding(observation, field) or (
            # A few words, such as a subject.
            _is_single_line(observation, field) and not field.secure):
        return "write"
    return _overwrite_effect(field, observation, typed)


def _is_known_to_be_harmless(
    step: Mapping[str, object], observation: Observation, typed: Mapping[str, str],
    draft_app: str | None,
) -> bool:
    """Where the code is sure, so that the model's own word doesn't raise it: a model calls
    opening the account menu "outward"."""
    kind = step.get("type")
    if kind == "key":
        focused, chord = focused_element(observation), parse_chord(step.get("keys"))
        return chord is not None and (
            not chord.modifiers and chord.key in _NAVIGATION_KEYS
            or focused is not None and _is_for_finding(observation, focused)
            or chord == Chord("return", frozenset()) and focused is not None
            and _is_table_cell(observation, focused))
    element = element_by_id(observation, step.get("element_id"))
    if element is None:
        return False
    if kind == "type" or is_editable(element):  # typing alone sends nothing
        return True
    target = press_target(observation, element)
    if kind != "press" or target.name is None or target.rule is not None:
        return False
    # An entry of a list, a tab or a menu to choose from: choosing it sends nothing.
    if target.element.role not in _MAY_SEND_ROLES | {"AXLink"} or _names_an_address(target.name):
        return True
    return (not has_open_draft(observation, typed, draft_app)
            and not _is_in_dialog(observation, element)
            and not _OPENING_WORDS.isdisjoint(_words(target.name)))


def _judge(
    step: Mapping[str, object], observation: Observation, typed: Mapping[str, str],
    draft_app: str | None,
) -> Effect:
    kind = step.get("type")
    if kind == "open_app":
        return "read"
    has_draft = has_open_draft(observation, typed, draft_app)
    if kind == "key":
        return _key_effect(
            parse_chord(step.get("keys")), observation, typed, has_draft=has_draft)
    element = element_by_id(observation, step.get("element_id"))
    if element is None:
        return "outward"
    if kind == "press":
        return press_target(observation, element, has_draft=has_draft).effect
    if kind == "type":
        return _type_effect(step, element, observation, typed)
    return "read" if kind == "scroll" else "outward"


def classify(
    step: Mapping[str, object], observation: Observation, typed: Mapping[str, str],
    draft_app: str | None = None,
) -> Effect:
    """`typed` maps a field's `field_key` to the text the operator put there. `draft_app` is as
    for `has_open_draft`."""
    judged = _judge(step, observation, typed, draft_app)
    declared = step.get("effect")
    if not isinstance(declared, str) or declared not in _RANKS or (
            judged in ("read", "write")
            and _is_known_to_be_harmless(step, observation, typed, draft_app)):
        return judged
    return _stronger(judged, _RANKS[declared][1])
