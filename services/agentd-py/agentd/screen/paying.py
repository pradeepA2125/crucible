"""Whether a step may pay, subscribe, book or commit money some other way. Such a step needs the
user's click, however they chose to be asked, so every doubt here is a yes: it costs a click."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Set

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
)
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import (
    LIST_ROLES,
    PRESSABLE_ROLES,
    SEARCH_FIELD_ROLE,
    element_by_id,
    elements_around,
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

_CURRENCY = (r"(?:[$€£¥₹₩₽₺₫₪₴₦฿₱¢₿]|\b(?:usd|eur|gbp|chf|inr|jpy|cny|aud|cad|nzd|sek|nok|dkk|pln|"
             r"czk|huf|brl|mxn|zar|sgd|hkd|aed|rs\.?|kr\.?|zł))")
_AMOUNT = re.compile(rf"{_CURRENCY}\s?\d|\d\s?{_CURRENCY}", re.IGNORECASE)
_ONLY_AMOUNT_CHARS = 24
_COMMAND_WORDS = 3  # an entry of a list with no more can be a command


def raised_if_it_may_pay(
    effect: Effect, step: Mapping[str, object], look: Observation, typed: Mapping[str, str],
) -> Effect:
    """What may pay is never done without a card, whatever the operator's model calls it."""
    if effect in ("outward", "destructive") or not may_pay(step, look, typed):
        return effect
    return effect if _only_opens(step, look) else "outward"


def may_pay(
    step: Mapping[str, object], look: Observation, typed: Mapping[str, str],
) -> bool:
    """`typed`, as for `classify`: what the operator put in which field."""
    if step.get("type") == "press":
        pressed = element_by_id(look, step.get("element_id"))
        return pressed is not None and _pays(look, pressed)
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
    if focused is not None and (
            focused.role == SEARCH_FIELD_ROLE or is_address_bar(look, focused)):
        return False
    # Return may press the default button of the window, wherever the cursor is, and without a
    # cursor that can be read either key may press any button.
    paying = {control.id for control in look.elements
              if control.role in PRESSABLE_ROLES and texts_pressed(look, control)
              and _pays(look, control)}
    return bool(paying) and not (
        chord is not None and chord.key == "return" and chord.modifiers <= {"cmd"}
        and focused is not None and _only_sends(look, focused, typed, paying))


def _only_sends(
    look: Observation, field: Element, typed: Mapping[str, str], paying: Set[str],
) -> bool:
    """Whether Return in this field sends the operator's message, and a button that pays stands
    elsewhere in the window: "Upgrade" in the sidebar of a chat. The looks don't say which button
    is the default one, but Return in a field of several lines doesn't press it."""
    if field.role != "AXTextArea" or any(
            each.dialog or each.role in DIALOG_ROLES for each in look.elements):
        return False
    text = read_field(look, field)
    if not text.is_complete or not text.text.strip() or not any(
            has_same_text(text.text, own) for own in typed.values()):
        return False
    groups = groups_around(look, field)
    return bool(groups) and says_who_gets_it(look, field) and not any(
        paying & {part.id for part in group} for group in groups)


def _only_opens(step: Mapping[str, object], look: Observation) -> bool:
    """A link with nothing but an amount to it opens a page, and an entry of a list opens as a
    whole: what it says can be anybody's message."""
    element = (element_by_id(look, step.get("element_id")) if step.get("type") == "press"
               else focused_element(look))
    if element is None:
        return False
    controls, texts = controls_pressed(look, element), texts_pressed(look, element)
    if controls:
        return (all(control.role == "AXLink" for control in controls)
                and not any(_says_more_than_an_amount(text) for text in texts))
    is_entry = is_row(element) or any(
        is_row(holder) or holder.role in LIST_ROLES for holder in elements_around(look, element))
    return is_entry and not any(
        len(text.split()) <= _COMMAND_WORDS and _says_more_than_an_amount(text) for text in texts)


def _says_more_than_an_amount(text: str) -> bool:
    return contains_phrase(text, _PAYING | _CONFIRMING | _SENDING)


def _pays(look: Observation, control: Element) -> bool:
    if is_editable(control):
        return False  # a press puts the cursor there
    texts = texts_pressed(look, control)
    if any(contains_phrase(text, _PAYING) or _AMOUNT.search(text) for text in texts):
        return True
    if any(contains_phrase(text, _SENDING) for text in texts):
        return _sends_an_amount(look)
    return ((not texts or any(contains_phrase(text, _CONFIRMING) for text in texts))
            and _shows_amount(look.elements))


def _shows_amount(elements: Iterable[Element]) -> bool:
    return any(_AMOUNT.search(text) for element in elements if not element.secure
               for text in (element.label, element.value) if text)


def _sends_an_amount(look: Observation) -> bool:
    """A field with only an amount, or an amount shown where no message is being written. A chat
    in which somebody mentions a price pays nothing."""
    fields = [element.value for element in look.elements
              if is_editable(element) and element.role != SEARCH_FIELD_ROLE and element.value]
    if any(_AMOUNT.search(text) and len(text) <= _ONLY_AMOUNT_CHARS
           and not re.search(r"[^\W\d_]{4,}", text) for text in fields):
        return True
    return not fields and _shows_amount(look.elements)
