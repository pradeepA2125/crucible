"""What may pay, subscribe or book is left to the user: Crucible never presses it, whatever the
operator's model calls the step."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from agentd.screen.consequence import Consequence, consequence_of
from agentd.screen.paying import may_pay
from agentd.screen.prompts import Observation
from agentd.screen.reading import field_key, focused_element
from tests.screen_looks import DM, _part, chat
from tests.screen_looks import _with as _with_parts
from tests.test_screen_driving import (
    DRAFT,
    OBSERVE,
    Look,
    Step,
    _chat,
    _done,
    _element,
    _key,
    _Mac,
    _Model,
    _press,
    _result,
    _run,
    _type,
)

LEFT = "only the user presses such a button"


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 0)


def _built(look: Look, step: Step) -> Consequence:
    return consequence_of(step, Observation.model_validate({**look, "observation": 1}), {})


def _return_in(look: Look, *, typed: str = DRAFT) -> Consequence:
    seen = Observation.model_validate({**look, "observation": 1})
    field = focused_element(seen)
    assert field is not None
    return consequence_of(
        _key("return"), seen, {field_key(field): typed}, field_key(field))


BUYING = [
    "Buy now", "Pay $49.99 now", "Place your order", "Place your order and pay",
    "Buy now with 1-Click", "Confirm and pay", "Complete purchase", "Complete your purchase now",
    "Pay with Apple Pay today", "Subscribe", "Subscribe for $9.99", "Start free trial",
    "Start your 7-day trial", "Book now", "Reserve a table", "Confirm", "Continue",
    "Renew membership", "Upgrade to Pro for $20", "Send $20", "Zahlungspflichtig bestellen",
    "Jetzt kostenpflichtig bestellen", "Jetzt buchen", "S\u2019abonner", "Finalizar compra"]


def _checkout(role: str, label: str, *more: dict[str, object], focused: str | None) -> Look:
    return {**_chat(app="Google Chrome", title="Checkout", focused=focused), "elements": [
        _element("e0", "AXWindow", parent=None),
        _element("e3", "AXStaticText", None, "Total $49.99", y=50),
        _element("e2", role, label, y=100), *more]}


# Names that no other rule asks about, among them those of an app store.
QUIET = ["$4.99", "€9,99 / month", "Get", "Next", "Done", "Finish", "Start", "Complete", "Invest",
         "Top up", "Add funds", "Kauf abschließen", "Try free", "Become a member"]


@pytest.mark.asyncio
@pytest.mark.parametrize("effect", ["read", "write", "outward", "destructive"])
@pytest.mark.parametrize("how", ["press", "press the text", "link", "space", "space, no cursor",
                                 "space in the page", "return", "return, no cursor"])
async def test_nothing_pays_without_a_click(how: str, effect: str) -> None:
    for label in (*BUYING, *QUIET):
        if how == "link" and label[0] in "$€":
            continue  # it only opens a page, see below
        page = _element("page", "AXGroup", None, y=600)  # what in it has the cursor is unknown
        text = _element("text", "AXStaticText", None, label, y=100, parent="e2")
        look = _checkout("AXLink" if how == "link" else "AXButton", label, page, text, focused={
            "space": "e2", "return": "e2", "space in the page": "page"}.get(how))
        step = _key(how.split(",")[0].split()[0], effect) if how[0] in "sr" else _press(
            "text" if "text" in how else "e2", effect=effect)
        model = _Model(OBSERVE, step, _done())
        mac = _Mac(look)
        await _run(model, mac, utterance="Order the headphones in my cart")
        assert mac.acts == [], label
        assert LEFT in _result(model), label


def _plans(label: str) -> Look:
    """A native list of plans, where Return goes to the default button."""
    return {"app": {"name": "Notewell", "pid": 4}, "window": {"title": "Plans"},
            "truncated": False, "focused": "r1", "elements": [
                _part("w", "AXWindow", 0, 0, 600, 400, parent=""),
                _part("t", "AXTable", 0, 40, 600, 200, parent="w"),
                *(_part(f"r{at}", "AXRow", 0, 40 + 40 * at, 600, 40, parent="t", label=name)
                  for at, name in enumerate(("Monthly $5", "Yearly $49"))),
                _part("cancel", "AXButton", 400, 350, 80, 30, parent="w", label="Cancel"),
                _part("pay", "AXButton", 500, 350, 80, 30, parent="w", label=label)]}


def _form(label: str, draft: str = DRAFT) -> Look:
    """A checkout with a field that is called like that of a chat."""
    return {"app": {"name": "Google Chrome", "pid": 4}, "window": {"title": "Checkout"},
            "truncated": False, "focused": "field", "elements": [
                _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
                _part("page", "AXWebArea", 0, 0, 1000, 800, parent="w"),
                _part("sum", "AXStaticText", 10, 20, 300, 20, parent="page", value="Total $49.99"),
                _part("box", "AXGroup", 10, 300, 600, 120, parent="page"),
                _part("cap", "AXStaticText", 10, 300, 200, 20, parent="box",
                      value="Message to seller"),
                _part("field", "AXTextArea", 10, 330, 600, 80, parent="box",
                      label="Message to seller", value=draft),
                _part("pay", "AXButton", 10, 600, 200, 40, parent="page", label=label)]}


def _chat_with(label: str, draft: str = DRAFT) -> Look:
    return _with_parts(chat(**{**DM, "draft": draft}),
                       _part("pay", "AXButton", 0, 760, 200, 30, parent="side", label=label))


OFFERS = {"Upgrade", "Subscribe", "Start free trial", "Start your 7-day trial", "Try free",
          "Become a member"}
# These pay only where a price is shown.
CONFIRMING = {"Confirm", "Continue", "Get", "Next", "Done", "Finish", "Start", "Complete"}


@pytest.mark.asyncio
@pytest.mark.parametrize("effect", ["write", "outward"])
@pytest.mark.parametrize("keys", ["return", "cmd+return", "space", "press"])
@pytest.mark.parametrize("shape", ["plans", "checkout", "chat"])
async def test_no_window_excuses_a_payment(
        shape: str, keys: str, effect: str) -> None:
    step = _press("pay", effect) if keys == "press" else _key(keys, effect)
    for label in ("Upgrade", *BUYING, *QUIET):
        if shape == "chat" and label in CONFIRMING:
            continue
        if shape == "plans":
            looks, steps = [_plans(label)] * 2, [step]
        else:
            make = _form if shape == "checkout" else _chat_with
            looks = [make(label, ""), *[make(label)] * 2]
            steps = [_type(element_id="field"), step]
        mac = _Mac(*looks)
        model = _Model(OBSERVE, *steps, _done())
        await _run(model, mac, utterance="tell Priya and the seller lunch is at noon")
        acts = [act["action"] for act in mac.acts if act["action"] != "type"]
        if keys == "space" and shape != "plans":  # it types a space
            assert LEFT not in _result(model), label
        elif shape == "chat" and keys == "return" and label in OFFERS:
            assert acts == ["key"], label
        else:
            assert acts == [], label
            assert LEFT in _result(model), label


@pytest.mark.parametrize(("label", "is_offer"), [
    ("Upgrade", True), ("Upgrade to Pro", True), ("Upgrade Chatter", True),
("Start your free 30-day trial", True),
    ("Subscribe and pay", False), ("Upgrade and check out", False), ("Confirm upgrade", False),
    ("Upgrade for $5", False), ("Upgrade my order", False), ("Upgrade seats for Tom", False),
    ("Book now", False), ("Renew", False), ("Buy", False), ("S’abonner", False)])
def test_only_a_plain_offer_is_excused(label: str, is_offer: bool) -> None:
    assert _return_in(_chat_with(label)).pays is not is_offer


def test_an_app_called_like_a_payment_excuses_none() -> None:
    look = {**_chat_with("Upgrade order"), "app": {"name": "Order", "pid": 4}}
    assert _return_in(look).pays


def test_return_in_an_empty_message_field_sends_nothing_so_it_is_not_excused() -> None:
    assert _return_in(_chat_with("Upgrade", "")).pays


def test_an_offer_beside_a_price_is_not_excused() -> None:
    look = _with_parts(_chat_with("Upgrade"), _part(
        "price", "AXStaticText", 0, 700, 200, 30, parent="side", value="Pro: $8 a month"))
    assert _return_in(look).pays


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [_form, _chat_with])
async def test_a_line_break_typed_beside_a_button_that_pays_counts_as_return(
        make: Callable[..., Look]) -> None:
    for text, acts in (("Hi\nthere", 0), ("Hi", 1)):
        mac = _Mac(make("Buy now", ""))
        await _run(_Model(OBSERVE, _type(text, "field"), _done()), mac)
        assert len(mac.acts) == acts
    mac = _Mac(_chat_with("Upgrade", ""))
    await _run(_Model(OBSERVE, _type("Hi\nthere", "field"), _done()), mac)
    assert len(mac.acts) == 1


def test_a_price_in_two_texts_is_a_price() -> None:
    look = _checkout("AXButton", "Continue", focused=None)
    look["elements"] = [*look["elements"][::2],  # type: ignore[index]
                        _element("a", "AXStaticText", None, "$", y=300),
                        _element("b", "AXStaticText", None, "20", y=300)]
    assert _built(look, _press()).pays


def _search(*, is_page: bool, box: str = "page", key: str = "return", label: str = "Buy",
            role: str = "AXButton", **over: object) -> Consequence:
    look: Look = {
        "app": {"name": "Shop", "pid": 4}, "window": {"title": "Shop"}, "truncated": False,
        "focused": "s", "elements": [
            _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
            {**_part("page", "AXWebArea" if is_page else "AXGroup", 0, 0, 1000, 800, parent="w"),
             **over},
            _part("bar", "AXGroup", 0, 0, 500, 50, parent="page"),
            _part("s", "AXSearchField", 0, 0, 300, 40, parent="bar", label="Search", value="tea"),
            _part("go", "AXButton", 300, 0, 50, 40, parent="bar", label="Go"),
            _part("b", role, 350, 0, 50, 40, parent=box, label=label)]}
    return _built(look, _key(key))


def test_a_search_is_excused_only_on_a_page_without_a_button_that_pays() -> None:
    assert not _search(is_page=True, label="Upgrade").pays
    assert not _search(is_page=True, box="bar", label="Checkout", role="AXLink").pays
    assert _search(is_page=True).pays
    assert _search(is_page=False, label="Upgrade").pays
    assert _search(is_page=True, box="bar", label="Upgrade").pays
    assert _search(is_page=True, key="cmd+return", label="Upgrade").pays
    assert _search(is_page=True, label="Upgrade", dialog=True).pays


@pytest.mark.asyncio
@pytest.mark.parametrize("effect", ["read", "write", "outward"])
@pytest.mark.parametrize("is_grouped", [False, True])
@pytest.mark.parametrize(("role", "label", "price", "acts"), [
    # An address finder or a promo code: Return submits the form it is in through its button.
    ("AXButton", "Place order", "Total $49.99", False),
    ("AXButton", "Place order", "Your cart", False),
    ("AXButton", "Continue", "Total $49.99", False),
    ("AXButton", "Subscribe", "Pro: $9 a month", False),
    ("AXButton", None, "Total $49.99", False),
    ("AXButton", "Upgrade", "Welcome", True),
    # A web shop with "Checkout" in its header: a form isn't submitted through a link.
    ("AXLink", "Checkout", "Lamp $20", True)])
async def test_return_in_a_search_field_pays_only_through_a_button(
        role: str, label: str | None, price: str, acts: bool, is_grouped: bool,
        effect: str) -> None:
    look: Look = {
        "app": {"name": "Google Chrome", "pid": 4}, "window": {"title": "Shop"},
        "truncated": False, "focused": "s", "elements": [
            _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
            _part("page", "AXWebArea", 0, 0, 1000, 800, parent="w"),
            _part("sum", "AXStaticText", 10, 20, 300, 20, parent="page", value=price),
            _part("box", "AXGroup", 10, 280, 500, 80, parent="page"),
            _part("cap", "AXStaticText", 10, 280, 200, 20, parent="box", value="Find"),
            _part("s", "AXSearchField", 10, 310, 300, 30, parent="box" if is_grouped else "page",
                  label="Find your address", value="Elm Street 5"),
            _part("pay", role, 10, 600, 200, 40, parent="page", label=label)]}
    model = _Model(OBSERVE, _key("return", effect), _done())
    mac = _Mac(look, look, _chat())
    await _run(model, mac, utterance="Order the lamp")
    if not acts:
        assert mac.acts == [] and LEFT in _result(model)
    else:
        assert len(mac.acts) == 1


@pytest.mark.parametrize("extra", [
    [_element("a", "AXTextField", "Amount", "20", y=300)],
    [_element("a", "AXTextField", "Betrag", "20", y=300)],
    [_element("a", "AXStaticText", None, "$20.00", y=300)],
    [_element("a", "AXStaticText", None, "Total: $20.00", y=300)]])
@pytest.mark.parametrize("step", [_press(), _key("return")])
def test_sending_money_with_a_note_needs_a_click(extra: list[Any], step: Step) -> None:
    assert _built(_chat("Thanks for lunch", *extra), step).pays


def test_a_button_without_a_name_beside_a_price_counts_for_return() -> None:
    look = _checkout("AXButton", "Cancel", _element("n", "AXButton", None, y=300),
                     _element("e1", "AXTextField", "Name", "Kim", y=400), focused="e1")
    assert _built(look, _key("return")).pays


@pytest.mark.asyncio
@pytest.mark.parametrize("element", [
    # Nothing but a price in a list is the button of a store.
    [_element("e2", "AXStaticText", None, "$4.99", y=100, parent="list")],
    [_element("e2", "AXStaticText", None, "€9,99 / month", y=100, parent="list")],
    # A press on the link lands on the button in it.
    [_element("e2", "AXLink", "Lamp", y=100),
     _element("e5", "AXButton", "$4.99", y=100, parent="e2")]])
async def test_what_a_press_may_buy_gets_a_card(element: list[Any]) -> None:
    look = _checkout("AXStaticText", "x", focused=None)
    look["elements"] = [*look["elements"][:2],  # type: ignore[index]
                        _element("list", "AXList", y=100), *element]
    mac = _Mac(look)
    await _run(_Model(OBSERVE, _press(effect="write"), _done()), mac)
    assert mac.acts == []


@pytest.mark.parametrize("focused", [None, "page", "note"])
def test_space_where_the_cursor_is_unknown_may_press_a_button(focused: str | None) -> None:
    look = _chat(DRAFT, _element("page", "AXGroup", y=600),
                 _element("note", "AXTextField", "Note", "x", y=700),
                 send=_element("e2", "AXButton", "Place your order", y=100), focused=focused)
    assert _built(look, _key("space")).pays is (focused != "note")


@pytest.mark.asyncio
@pytest.mark.parametrize(("element", "acts"), [
    # A link with nothing but an amount opens a page, and so does a chat that mentions one.
    (_element("e2", "AXLink", "Lamp, $20", y=100), 1),
    (_element("e2", "AXLink", "Get the lamp for $20", y=100), 0),
    (_element("e2", "AXRow", "Tom: you can pay me the $20 for the book", y=100), 1),
    (_element("e2", "AXRow", "Top up", y=100), 0),
    (_element("e2", "AXTextField", "Order number", "12", y=100), 1),
    (_element("e2", "AXButton", "Reviews", y=100), 1)])
async def test_what_only_opens_something_needs_no_card(
        element: dict[str, object], acts: int) -> None:
    look = _checkout("AXStaticText", "x", focused=None)
    look["elements"] = [*look["elements"][:2], element]  # type: ignore[index]
    mac = _Mac(look, look, _chat())
    await _run(_Model(OBSERVE, _press(effect="write"), _done()), mac)
    assert len(mac.acts) == acts


UPGRADE = _part("up", "AXButton", 0, 760, 100, 30, parent="side", label="Upgrade")
CHAT = {**DM, "draft": DRAFT}


def test_return_in_a_chat_is_not_paying_because_of_a_button_elsewhere() -> None:
    card = _return_in(_with_parts(chat(**CHAT), UPGRADE))
    assert card.kind == "send" and not card.pays


@pytest.mark.asyncio
async def test_a_message_typed_and_sent_with_return_goes_ahead_beside_upgrade() -> None:
    def look(draft: str) -> Look:
        return _with_parts(chat(**{**DM, "draft": draft}), UPGRADE)
    mac = _Mac(look(""), look(DRAFT), look(DRAFT), look(""))
    await _run(_Model(OBSERVE, _type(element_id="field"), _key("return"), _done()),
               mac, utterance="tell Priya lunch is at noon")
    assert [act["action"] for act in mac.acts] == ["type", "key"]


@pytest.mark.parametrize("look", [
    # The button is in the box of the field, or in a group around that.
    _with_parts(chat(**CHAT), {**UPGRADE, "parent": "box"}, after="field"),
    # Nobody is named who gets it, or only by the title, which can be that of a form.
    _with_parts(chat(**{**CHAT, "title": "Chatter", "label": "Message"}), UPGRADE),
    _with_parts(chat(**{**CHAT, "title": "Checkout", "label": "Gift note"}), UPGRADE),
    # Return in a field of one line can press the default button.
    _with_parts(chat(**CHAT), UPGRADE, field={"role": "AXTextField"}),
    # A dialog is open.
    _with_parts(chat(**CHAT), UPGRADE,
                _part("sheet", "AXSheet", 300, 200, 300, 200, parent="w", label="Plans")),
    _with_parts(chat(**CHAT), UPGRADE, side={"dialog": True}),
    # Nothing holds the field but the page.
    _with_parts(chat(**CHAT), UPGRADE, field={"parent": "main"}, send={"parent": "main"})])
def test_any_other_return_beside_a_button_that_pays_needs_a_click(look: Look) -> None:
    assert _return_in(look).pays


def test_return_needs_a_click_when_the_text_is_not_ours() -> None:
    assert _return_in(_with_parts(chat(**CHAT), UPGRADE), typed="Something else").pays


@pytest.mark.parametrize(("value", "pays"), [
    ("Flat ₹500 off on your next order, today only", False), ("Your payment of ₹900 is due", False),
    ("$49.99", True), ("Yearly $49", True)])
def test_money_in_a_list_of_mails_is_no_price_to_pay(value: str, pays: bool) -> None:
    look = Observation.model_validate({"app": {"name": "Google Chrome"}, "elements": [
        _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
        _part("r", "AXRow", 0, 0, 900, 30, parent="w"),
        _part("t", "AXStaticText", 0, 0, 500, 30, parent="r", value=value),
        _part("b", "AXButton", 0, 500, 40, 40, parent="w")]})
    step: Step = {"type": "press", "element_id": "b", "effect": "write"}
    assert may_pay(step, look, {}) is pays


@pytest.mark.parametrize("step", [_press(), _key("return")])
@pytest.mark.parametrize("look", [
    _chat(DRAFT), _chat("I can pay for lunch, it was $20"),
    _chat(DRAFT, _element("e4", "AXStaticText", None, "You can buy it for $20", y=300))])
def test_a_message_about_money_pays_nothing(look: Look, step: Step) -> None:
    assert not _built(look, step).pays


def test_sending_an_amount_needs_a_click() -> None:
    look = _checkout("AXButton", "Send", _element("e4", "AXTextField", "For", "20,00 €", y=200),
                     focused="e4")
    assert _built(look, _press()).pays


def test_an_amount_in_the_name_is_enough() -> None:
    look = _chat(DRAFT, send=_element("e2", "AXButton", "Go Pro, €5"))
    assert _built(look, _press("e2")).pays
