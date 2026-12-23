"""Real cards of every kind, in the file that the desktop app's strict schema is tested with
(apps/desktop/test/screen-card-contract.test.ts). When a card changes on purpose, write the file
again with `python -m tests.test_screen_card_contract`."""
from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

from agentd.screen.cards import build_card
from agentd.screen.effects import CardKind, Effect
from agentd.screen.prompts import Observation
from tests.test_screen_driving import DRAFT, Look, Step, _chat, _element, _press, _type

FIXTURE = Path(__file__).parents[3] / "apps/desktop/test/fixtures/approval-cards.json"


def _button(label: str) -> Look:
    return _chat(DRAFT, send=_element("e2", "AXButton", label, y=100))


CARDS: tuple[tuple[Look, Step, Effect], ...] = (
    (_chat(DRAFT), _press(), "outward"),
    (_button("Delete"), _press(), "destructive"),
    (_chat("Their own notes"), _type(replace=True), "destructive"),
    ({**_button("Buy now"), "truncated": True}, _press(), "destructive"),
    (_button("Share"), _press(), "outward"),
    (_button("Continue"), _press(), "outward"))


def _payloads() -> list[dict[str, object]]:
    cards = (build_card(step, Observation.model_validate({**look, "observation": 1}), effect)
             for look, step, effect in CARDS)
    return [{**card.to_payload(), "id": f"card-{at}"} for at, card in enumerate(cards, start=1)]


def test_the_file_holds_the_cards_as_they_are_sent() -> None:
    assert json.loads(FIXTURE.read_text()) == json.loads(json.dumps(_payloads()))


def test_there_is_one_card_of_each_kind() -> None:
    assert sorted(str(card["kind"]) for card in _payloads()) == sorted(get_args(CardKind))


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps(_payloads(), indent=2, ensure_ascii=False) + "\n")
