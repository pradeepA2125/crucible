"""Whether a step may pay, subscribe, book or commit money some other way. Such a step needs the
user's click, however they chose to be asked, so every doubt here is a yes: it costs a click."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from agentd.screen.effects import (
    BUYING_PHRASES,
    contains_phrase,
    parse_chord,
    texts_pressed,
)
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import (
    PRESSABLE_ROLES,
    SEARCH_FIELD_ROLE,
    element_by_id,
    focused_element,
    is_address_bar,
    is_editable,
)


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


def may_pay(step: Mapping[str, object], look: Observation) -> bool:
    if step.get("type") == "press":
        pressed = element_by_id(look, step.get("element_id"))
        return pressed is not None and _pays(look, pressed)
    if step.get("type") != "key":
        return False
    chord, focused = parse_chord(step.get("keys")), focused_element(look)
    key = chord.key if chord is not None else ""
    if focused is not None and not is_editable(focused) and key in ("return", "space"):
        if _pays(look, focused):
            return True
    if chord is not None and key != "return":
        return False
    if focused is not None and (
            focused.role == SEARCH_FIELD_ROLE or is_address_bar(look, focused)):
        return False
    # Return may press the default button of the window, wherever the cursor is.
    return any(_pays(look, control) for control in look.elements
               if control.role in PRESSABLE_ROLES and texts_pressed(look, control))


def _pays(look: Observation, control: Element) -> bool:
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
