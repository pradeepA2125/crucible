"""Pictures of the window for the operator's model, and clicks on what only the picture shows."""
from __future__ import annotations

from typing import Any

import pytest

from agentd.driver.requests import HostRequestError
from agentd.providers.image_capabilities import ImageCapability
from agentd.screen.pictures import control_at
from agentd.screen.prompts import Observation
from tests.test_screen_conversation import DM, DRAFT, _part, chat
from tests.test_screen_driving import (
    APPROVE,
    OBSERVE,
    REJECT,
    Look,
    Step,
    _done,
    _Mac,
    _Model,
    _press,
    _result,
    _run,
    _User,
)

PNG = {"png": "AQI=", "width": 500, "height": 400}  # half the size of the window


@pytest.fixture(autouse=True)
def can_see(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    state = {"yes": True}

    async def capability(_transport: object, _model: str) -> ImageCapability:
        return ImageCapability(state["yes"], "")

    monkeypatch.setattr("agentd.screen.pictures.resolve_image_capability", capability)
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", ())
    return state


class _Eyes(_Mac):
    """A Mac that takes pictures, or answers as it is told."""

    def __init__(self, *looks: Look, picture: dict[str, object] | Exception = PNG) -> None:
        super().__init__(*looks)
        self.picture = picture

    async def call(self, op: str, args: dict[str, object]) -> dict[str, object]:
        if op != "screen.picture":
            return await super().call(op, args)
        self.calls.append((op, args))
        if isinstance(self.picture, Exception):
            raise self.picture
        return self.picture

    @property
    def asked(self) -> list[object]:
        return [args["observation"] for op, args in self.calls if op == "screen.picture"]


class _Seeing(_Model):
    def __init__(self, *replies: Step | Exception, **over: Any) -> None:
        super().__init__(*replies, **over)
        self.images: list[object] = []

    async def generate_json(self, **request: Any) -> dict[str, object]:
        self.images.append(request.get("image_attachments"))
        return await super().generate_json(**request)


def _click(x: float, y: float, effect: str = "write") -> Step:
    return {"type": "click_at", "thought": "t", "x": x, "y": y, "effect": effect}


def _board(title: str = "Plan - Mural", *more: dict[str, object]) -> Look:
    """A drawing board: the app says nothing about what is on it."""
    look = chat(app="Safari")
    return {**look, "window": {"title": title}, "focused": None, "elements": [
        _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
        _part("board", "AXWebArea", 0, 50, 1000, 750, parent="w", label="Plan"), *more]}


SHAPE, TOP = (200, 200), (400, 400)  # in the picture, and where that is on the screen


@pytest.mark.asyncio
async def test_every_step_sees_the_window_as_it_is_then() -> None:
    model, mac = _Seeing(OBSERVE, _press("search", "read"), _done()), _Eyes(chat(**DM))
    await _run(model, mac)
    assert model.images[0] is None  # nothing was looked at yet
    assert model.images[1:] == [["data:image/png;base64,AQI="]] * 2
    assert mac.asked == sorted(set(mac.asked), key=str) and len(mac.asked) == 2
    assert "500 by 400 pixels" in str(model.payloads[1]["picture"])
    assert list(model.payloads[1])[-1] == "step"  # what changes comes last
    assert "AQI=" not in str(model.payloads)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["off", "no permission", "blind"])
async def test_without_pictures_it_works_as_before(why: str, can_see: dict[str, bool]) -> None:
    can_see["yes"] = why != "blind"
    said = "Pictures are switched off." if why == "off" else "Crucible needs the permission."
    model = _Seeing(OBSERVE, _press("search", "read"), OBSERVE, OBSERVE, _done("Ready."))
    mac = _Eyes(chat(**DM), picture=HostRequestError(said))
    assert (await _run(model, mac)).summary == "Ready."
    assert set(map(str, model.images)) == {"None"} and "picture" not in model.payloads[-1]
    assert len(mac.asked) == {"off": 1, "no permission": 2, "blind": 0}[why]


@pytest.mark.asyncio
async def test_an_endpoint_that_takes_no_pictures_is_asked_without_one() -> None:
    model = _Seeing(OBSERVE, RuntimeError("bad request"), _done("Ready."))
    model._replies[1].status_code = 400  # type: ignore[union-attr]
    outcome = await _run(model, _Eyes(chat(**DM)))
    assert outcome.summary == "Ready."
    assert model.images == [None, ["data:image/png;base64,AQI="], None]


@pytest.mark.asyncio
async def test_a_click_on_a_known_control_is_a_press_with_all_its_rules() -> None:
    # Send is at 900..980, 750..780 on the screen.
    model, user = _Seeing(OBSERVE, _click(470, 382, "read"), _done()), _User(APPROVE)
    mac = _Eyes(chat(**DM))
    await _run(model, mac, user)
    assert [card.kind for card in user.cards] == ["send"]
    assert user.cards[0].content == (DRAFT,)
    assert mac.acts[0]["action"] == "press" and mac.acts[0]["element"] == "send"


@pytest.mark.asyncio
async def test_a_drawing_board_is_asked_about_once() -> None:
    model = _Seeing(OBSERVE, _click(*SHAPE), _click(210, 200), _done())
    mac, user = _Eyes(_board()), _User(APPROVE)
    await _run(model, mac, user)
    (card,) = user.cards
    assert card.title == "Let Crucible click in this window by what it sees?"
    assert not card.needs_click and card.rect is not None
    assert [(act["action"], act["x"], act["y"]) for act in mac.acts] == [
        ("click", *TOP), ("click", 420, 400)]
    # Another window is another question.
    mac, user = _Eyes(_board(), _board(), _board("Other - Mural")), _User(APPROVE, REJECT)
    await _run(_Seeing(OBSERVE, _click(*SHAPE), _click(*SHAPE), _click(*SHAPE)), mac, user)
    assert len(user.cards) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("effect", "more", "needs_click"), [
    ("outward", (), False), ("destructive", (), False),
    ("write", (_part("p", "AXStaticText", 10, 60, 80, 20, parent="board", value="Total $20"),),
     True)])
async def test_a_click_that_may_do_harm_is_asked_about_each_time(
        effect: str, more: tuple[dict[str, object], ...], needs_click: bool) -> None:
    look = _board("Plan - Mural", *more)
    model = _Seeing(OBSERVE, _click(*SHAPE, effect), _click(*SHAPE, effect))
    mac, user = _Eyes(look), _User(APPROVE, REJECT)
    await _run(model, mac, user)
    assert len(user.cards) == 2 and len(mac.acts) == 1
    assert {card.needs_click for card in user.cards} == {needs_click}
    assert user.cards[0].title == "Click on the highlighted spot?"


@pytest.mark.asyncio
async def test_no_click_when_the_window_changed_while_the_card_was_open() -> None:
    mac = _Eyes(_board(), _board("Another - Mural"))
    await _run(_Seeing(OBSERVE, _click(*SHAPE), _done("No.")), mac, _User(APPROVE))
    assert mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [_click(500, 10), _click(-1, 5), {**_click(1, 1), "x": "1"}])
async def test_a_spot_outside_the_picture_is_corrected(step: Step) -> None:
    model, mac = _Seeing(OBSERVE, step, _done()), _Eyes(_board())
    await _run(model, mac)
    assert mac.acts == [] and ("picture" in _result(model) or "pixels" in _result(model))


@pytest.mark.asyncio
async def test_without_a_picture_there_is_no_clicking_at_a_spot() -> None:
    model = _Seeing(OBSERVE, _click(*SHAPE), _done())
    mac = _Eyes(_board(), picture=HostRequestError("Pictures are switched off."))
    await _run(model, mac)
    assert mac.acts == [] and "click_at" not in str(model.schemas)
    assert "Reply with one step whose type is one of" in _result(model)


def test_what_lies_on_top_is_clicked_and_not_what_is_below() -> None:
    row = _part("row", "AXRow", 0, 50, 1000, 400, parent="w", label="A mail")
    window = _part("new", "AXGroup", 300, 100, 400, 300, parent="w", label="New Message")
    body = _part("body", "AXTextArea", 310, 200, 380, 100, parent="new", label="Body")
    look = Observation.model_validate(
        {**_board(), "elements": [_part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
                                  row, window, body]})

    def at(x: float, y: float) -> str | None:
        found = control_at(look, (x, y))
        return found.id if found else None

    assert at(400, 250) == "body"
    assert at(320, 120) is None  # the new message covers the mail there
    assert at(50, 100) == "row"
