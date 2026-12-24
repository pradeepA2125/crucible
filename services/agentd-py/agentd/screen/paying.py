"""Whether a step may pay, subscribe, book or commit money some other way. Such a step needs the
user's click, however they chose to be asked, so every doubt here is a yes: it costs a click."""
from __future__ import annotations

import re
from collections.abc import Mapping, Set

from agentd.screen.belonging import DIALOG_ROLES, groups_around
from agentd.screen.effects import (
    BUYING_PHRASES,
    Effect,
    contains_phrase,
    controls_pressed,
    is_pressed_by_space,
    is_row,
    parse_chord,
    texts_pressed,
    words_in,
)
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import (
    LIST_ROLES,
    PRESSABLE_ROLES,
    SEARCH_FIELD_ROLE,
    element_by_id,
    elements_around,
    elements_inside,
    focused_element,
    has_same_text,
    is_address_bar,
    is_editable,
    read_field,
)
from agentd.screen.recipients import says_who_gets_it


def _phrases(*phrases: str) -> frozenset[tuple[str, ...]]:
    return frozenset(tuple(phrase.split()) for phrase in phrases)


# Next to what the card calls buying: wherever they stand in the name of a control.
_PAYING = BUYING_PHRASES | _phrases(
    "subscribe", "subscription", "trial", "try for free", "try it free", "try free", "book",
    "booking", "reserve", "reservation", "renew", "renewal", "membership", "become a member",
    "preorder", "pre order", "send money", "top up", "add funds", "invest", "sell", "trade",
    "zahlen", "zahlungspflichtig", "kostenpflichtig", "bestellung", "kauf", "buchen", "buchung",
    "reservieren", "abonnieren", "abo", "spenden",
    "achat", "commande", "paiement", "réserver", "s'abonner", "abonner", "abonnement",
    "essai gratuit", "faire un don",
    "pago", "pagamento", "pedido", "reservar", "suscribirse", "suscribirme", "suscripción",
    "assinar", "assinatura", "finalizar", "doar", "donar",
    "acquisto", "ordine", "prenota", "prenotare", "abbonati", "abbonamento", "dona")
# With a price in the window these say yes to it.
_CONFIRMING = _phrases(
    "confirm", "continue", "ok", "okay", "yes", "accept", "agree", "submit", "complete", "proceed",
    "authorize", "authorise", "approve", "allow", "finish", "done", "next", "sign", "place", "get",
    "start", "join", "bestätigen", "weiter", "fortfahren", "akzeptieren", "ja", "abschließen",
    "confirmer", "continuer", "accepter", "valider", "oui", "terminer",
    "confirmar", "continuar", "aceptar", "aceitar", "sí", "sim", "terminar",
    "conferma", "confermare", "continua", "accetta", "procedi", "sì")
_SENDING = _phrases("send", "senden", "envoyer", "enviar", "invia", "transfer", "request")

# An offer of the app itself, as in the sidebar of a chat: only in these words, or with its name.
_OFFERS = _phrases("upgrade", "subscribe", "trial", "try free", "try it free", "try for free",
                   "become a member")
_OFFER_WORDS = frozenset((
    "upgrade subscribe trial try it for free become a member start get your to pro plus premium "
    "now today plan day days month").split())

_CURRENCY = (r"(?:[$€£¥₹₩₽₺₫₪₴₦฿₱¢₿]|\b(?:usd|eur|gbp|chf|inr|jpy|cny|aud|cad|nzd|sek|nok|dkk|pln|"
             r"czk|huf|brl|mxn|zar|sgd|hkd|aed|rs\.?|kr\.?|zł))")
_AMOUNT = re.compile(rf"{_CURRENCY}\s?\d|\d\s?{_CURRENCY}", re.IGNORECASE)
_ONLY_AMOUNT_CHARS = 24
_ONLY_AMOUNT = rf"(?=.*\d)[\d.,'\s]*{_CURRENCY}[\d.,'\s]*(?:\W*\w+)?"  # "€9,99 / month"
_PRICE = re.compile(_ONLY_AMOUNT, re.IGNORECASE)
_NAMED_PRICE = re.compile(rf"(?:\w+\W+)?{_ONLY_AMOUNT}", re.IGNORECASE)  # "Total: $20"
_CHARGE = re.compile(r"\b(?:charged?|total|subtotal|due|billed|per (?:month|year|night)|price|cost|"
                     r"amount|fee|pay|payment)\b", re.IGNORECASE)
_NUMBER = re.compile(r"\s*\d{1,6}(?:[.,]\d{1,3})*\s*")
_COMMAND_WORDS = 3  # an entry of a list with no more can be a command
# Typed into a field, one of these can act like Return, or like Tab and move the cursor.
_CONTROL_CHARACTER = re.compile("[\x00-\x1f\x85\u2028\u2029]")


def raised_if_it_may_pay(
    effect: Effect, step: Mapping[str, object], look: Observation, typed: Mapping[str, str],
) -> Effect:
    """What may pay is never done without a card, whatever the operator's model calls it."""
    if effect in ("outward", "destructive") or not may_pay(step, look, typed):
        return effect
    if step.get("type") == "press":
        opened = element_by_id(look, step.get("element_id"))
    else:
        # A key can press another button than what has the cursor.
        opened = focused_element(look)
        if opened is None or _paying_controls(look) - {opened.id}:
            return "outward"
    return effect if opened is not None and _only_opens(look, opened) else "outward"


def may_pay(
    step: Mapping[str, object], look: Observation, typed: Mapping[str, str],
) -> bool:
    """`typed`, as for `classify`: what the operator put in which field."""
    if step.get("type") == "press":
        pressed = element_by_id(look, step.get("element_id"))
        return pressed is not None and _pays(look, pressed)
    if step.get("type") == "type":
        field = element_by_id(look, step.get("element_id"))
        if field is None or not _CONTROL_CHARACTER.search(str(step.get("text"))):
            return False
        paying = _paying_controls(look)
        return bool(paying) and not _only_sends(look, field, typed, paying, is_typing=True)
    if step.get("type") != "key":
        return False
    chord, focused = parse_chord(step.get("keys")), focused_element(look)
    if chord is not None and chord.key not in ("return", "space"):
        return False
    if focused is not None and _pays(look, focused):
        return True
    if chord is not None and chord.key == "space" and focused is not None and (
            is_editable(focused) or is_pressed_by_space(focused)):
        return False
    # Return may press the default button of the window, wherever the cursor is, and without a
    # cursor that can be read either key may press any button.
    paying = _paying_controls(look)
    if not paying or focused is None or chord is None or chord.key != "return":
        return bool(paying)
    if is_address_bar(look, focused):
        return False
    return bool(chord.modifiers) or not (
        _only_searches(look, focused, paying) or _only_sends(look, focused, typed, paying))


def _paying_controls(look: Observation) -> Set[str]:
    """A button without a name counts too, where a price is shown."""
    return {control.id for control in look.elements if control.role in PRESSABLE_ROLES
            and (control.role == "AXButton" or texts_pressed(look, control))
            and _pays(look, control)}


def _has_dialog(look: Observation) -> bool:
    return any(each.dialog or each.role in DIALOG_ROLES for each in look.elements)


def _only_searches(look: Observation, field: Element, paying: Set[str]) -> bool:
    """Return in a field of a web page submits the form it is in, through a button and never
    through a link. That form can be a checkout, with a field that finds an address, so any
    button that pays counts, but for an offer of the app elsewhere on a page without a price."""
    buttons = {control.id for control in look.elements
               if control.id in paying and control.role != "AXLink"}
    return (field.role == SEARCH_FIELD_ROLE and not _has_dialog(look)
            and any(holder.role == "AXWebArea" for holder in elements_around(look, field))
            and (not buttons or (_are_offers_elsewhere(look, field, buttons)
                                 and not shows_amount(look))))


def _are_offers_elsewhere(look: Observation, field: Element, controls: Set[str]) -> bool:
    return (all(_is_an_offer(look, control) for control in look.elements
                if control.id in controls)
            and not any(controls & {part.id for part in group}
                        for group in groups_around(look, field)))


def _only_sends(
    look: Observation, field: Element, typed: Mapping[str, str], paying: Set[str], *,
    is_typing: bool = False,
) -> bool:
    """Whether plain Return in this field sends the operator's message, and all that could pay is
    an offer elsewhere in the window: "Upgrade" in the sidebar of a chat. Anything else that pays
    makes the window a checkout, however its field is called. `is_typing`: the text is still to
    come, with a line break in it."""
    if field.role != "AXTextArea" or _has_dialog(look):
        return False
    text = read_field(look, field)
    is_empty = not text.text.strip()
    if not text.is_complete or not (is_typing if is_empty else any(
            has_same_text(text.text, own) for own in typed.values())):
        return False
    own = {field.id, *(part.id for part in elements_inside(look, field))}
    return (bool(groups_around(look, field)) and says_who_gets_it(look, field)
            and not shows_amount(look, leaving_out=own)
            and _are_offers_elsewhere(look, field, paying))


def _is_an_offer(look: Observation, control: Element) -> bool:
    known, texts = _OFFER_WORDS | words_in(look.app.name), texts_pressed(look, control)
    return bool(texts) and all(
        contains_phrase(text, _OFFERS) and not contains_phrase(text, _PAYING - _OFFERS)
        and all(word in known or word.isdecimal() for word in words_in(text)) for text in texts)


def _only_opens(look: Observation, element: Element) -> bool:
    """A link with nothing but an amount to it opens a page, and an entry of a list opens as a
    whole: what it says can be anybody's message. A price alone is the button of a store."""
    controls, texts = controls_pressed(look, element), texts_pressed(look, element)
    if controls:
        return (all(control.role == "AXLink" for control in controls)
                and not any(_says_more_than_an_amount(text) for text in texts))
    is_entry = is_row(element) or any(
        is_row(holder) or holder.role in LIST_ROLES for holder in elements_around(look, element))
    return (is_entry and not is_editable(element)
            and not any(
                _is_only(_PRICE, text) for text in (element.label, element.value) if text)
            and not any(len(text.split()) <= _COMMAND_WORDS and _says_more_than_an_amount(text)
                        for text in texts))


def _says_more_than_an_amount(text: str) -> bool:
    return contains_phrase(text, _PAYING | _CONFIRMING | _SENDING)


def _pays(look: Observation, control: Element) -> bool:
    if is_editable(control):
        return False  # a press puts the cursor there
    texts = texts_pressed(look, control)
    if any(_is_only(_PRICE, text) for text in (control.label, control.value) if text):
        return True  # the button of a store
    if any(contains_phrase(text, _PAYING) or _AMOUNT.search(text) for text in texts):
        return True
    if any(contains_phrase(text, _SENDING) for text in texts):
        return _sends_an_amount(look)
    is_nameless_button = not texts and control.role == "AXButton"
    return ((is_nameless_button or any(contains_phrase(text, _CONFIRMING) for text in texts))
            and asks_for_money(look))


def asks_for_money(look: Observation) -> bool:
    """A price to be paid, as a checkout shows it. Money that is only mentioned in a list of
    mails or chats is none: with that every icon of an inbox would need a click."""
    said: list[str] = []
    for element in look.elements:
        texts = [text for text in (element.label, element.value) if text and not element.secure]
        if any(_is_only(_NAMED_PRICE, text) for text in texts):
            return True  # also in a list: the plans to choose from
        if not _is_in_an_entry(look, element):
            said += texts
    # A page can have "$" and "20" apart.
    pairs = (f"{one} {other}" for one, other in zip(said, said[1:], strict=False))
    return any(_is_only(_NAMED_PRICE, pair) for pair in pairs) or any(
        _AMOUNT.search(text) and _CHARGE.search(text) for text in said)


def _is_in_an_entry(look: Observation, element: Element) -> bool:
    return is_row(element) or any(
        is_row(holder) or holder.role in LIST_ROLES for holder in elements_around(look, element))


def shows_amount(look: Observation, *, leaving_out: Set[str] = frozenset()) -> bool:
    """Read as one text: a page can have "$" and "20" apart."""
    return bool(_AMOUNT.search(" ".join(
        text for element in look.elements if not element.secure and element.id not in leaving_out
        for text in (element.label, element.value) if text)))


def _is_only(price: re.Pattern[str], text: str) -> bool:
    text = text.strip()
    return len(text) <= _ONLY_AMOUNT_CHARS and bool(price.fullmatch(text))


def _sends_an_amount(look: Observation) -> bool:
    """A field with only an amount or a number, a price that stands alone, or any amount shown
    where no message is being written. A chat in which somebody mentions a price pays nothing."""
    fields = [element.value for element in look.elements
              if is_editable(element) and element.role != SEARCH_FIELD_ROLE and element.value]
    if any(_NUMBER.fullmatch(text) or (
            _AMOUNT.search(text) and len(text) <= _ONLY_AMOUNT_CHARS
            and not re.search(r"[^\W\d_]{4,}", text)) for text in fields):
        return True
    if any(_is_only(_NAMED_PRICE, text) for element in look.elements
           if not is_editable(element) and not element.secure
           for text in (element.label, element.value) if text):
        return True
    return not fields and shows_amount(look)
