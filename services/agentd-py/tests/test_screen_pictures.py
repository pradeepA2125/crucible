"""Pictures of the window for the operator's model, and clicks on what only the picture shows."""
from __future__ import annotations

from typing import Any

import pytest

from agentd.driver.requests import HostRequestError
from agentd.providers.image_capabilities import ImageCapability
from agentd.screen.pictures import control_at
from agentd.screen.prompts import Observation
from agentd.screen.run import ActionRecord
from tests.screen_looks import DM, _part, chat
from tests.test_screen_driving import (
    OBSERVE,
    Look,
    Step,
    _done,
    _Mac,
    _Model,
    _press,
    _result,
    _run,
)

PNG = {"png": "AQI=", "width": 500, "height": 400}  # half the size of the window


@pytest.fixture(autouse=True)
def can_see(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    state = {"yes": True}

    async def capability(_transport: object, _model: str) -> ImageCapability:
        return ImageCapability(state["yes"], "")

    monkeypatch.setattr("agentd.screen.pictures.resolve_image_capability", capability)
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 0)
    monkeypatch.setattr("agentd.screen.judging._JUDGE_WHILE_CHOOSING", {"test-model"})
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


def _click(x: float, y: float, effect: str = "harmless") -> Step:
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
    model, mac = _Seeing(OBSERVE, _press("search", "harmless"), _done()), _Eyes(chat(**DM))
    await _run(model, mac)
    assert model.images[0] is None  # nothing was looked at yet
    assert model.images[1:] == [["data:image/png;base64,AQI="]] * 2
    assert mac.asked == sorted(set(mac.asked), key=str) and len(mac.asked) == 2
    assert "500 by 400 pixels" in str(model.payloads[1]["picture"])
    assert list(model.payloads[1])[-1] == "step"  # what changes comes last
    assert "AQI=" not in str(model.payloads)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["no permission", "blind"])
async def test_without_pictures_it_works_as_before(why: str, can_see: dict[str, bool]) -> None:
    can_see["yes"] = why != "blind"
    model = _Seeing(OBSERVE, _press("search", "harmless"), OBSERVE, OBSERVE, _done("Ready."))
    mac = _Eyes(chat(**DM), picture=HostRequestError("Crucible needs the permission."))
    assert (await _run(model, mac)).summary == "Ready."
    assert set(map(str, model.images)) == {"None"} and "picture" not in model.payloads[-1]
    assert len(mac.asked) == {"no permission": 2, "blind": 0}[why]


@pytest.mark.asyncio
async def test_a_window_in_another_space_is_asked_for_again() -> None:
    mac = _Eyes(chat(**DM), picture=HostRequestError(
        "That window is in another space, so there is no picture of it."))
    await _run(_Seeing(OBSERVE, OBSERVE, OBSERVE, OBSERVE, _done("Ready.")), mac)
    assert len(mac.asked) == 4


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
    model, mac = _Seeing(OBSERVE, _click(470, 382, "sends"), _done()), _Eyes(chat(**DM))
    await _run(model, mac)
    assert _is_announced(mac)
    assert mac.acts[0]["action"] == "press" and mac.acts[0]["element"] == "send"


def _is_announced(mac: _Mac) -> bool:
    return any(op == "screen.presence" for op, _ in mac.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(("effect", "is_announced"), [
    ("harmless", False), ("sends", True), ("loses", True)])
async def test_a_spot_on_a_drawing_board_is_clicked(effect: str, is_announced: bool) -> None:
    mac = _Eyes(_board())
    await _run(_Seeing(OBSERVE, _click(*SHAPE, effect), _done()), mac)
    assert [(act["action"], act["x"], act["y"]) for act in mac.acts] == [("click", *TOP)]
    assert _is_announced(mac) is is_announced


def _drag(x: float, y: float, to_x: float, to_y: float, effect: str = "harmless") -> Step:
    return {"type": "drag", "thought": "t", "x": x, "y": y, "to_x": to_x, "to_y": to_y,
            "effect": effect}


@pytest.mark.asyncio
@pytest.mark.parametrize(("effect", "is_announced"), [("harmless", False), ("loses", True)])
async def test_something_drawn_is_dragged(effect: str, is_announced: bool) -> None:
    mac = _Eyes(_board())
    model = _Seeing(OBSERVE, _drag(*SHAPE, *SHAPE, effect), _done())
    await _run(model, mac)
    (act,) = mac.acts
    assert (act["action"], act["x"], act["y"], act["toX"], act["toY"]) == ("drag", *TOP, *TOP)
    assert _is_announced(mac) is is_announced
    assert "look at the picture" in _result(model)


@pytest.mark.asyncio
async def test_a_drag_has_to_end_in_the_picture_too() -> None:
    model, mac = _Seeing(OBSERVE, _drag(*SHAPE, 9_999, 10), _done()), _Eyes(_board())
    await _run(model, mac)
    assert mac.acts == [] and "picture" in _result(model)


@pytest.mark.asyncio
async def test_what_only_the_picture_can_show_never_counts_as_nothing_happening() -> None:
    mac = _Eyes(_board())
    outcome = await _run(_Seeing(OBSERVE, *[_drag(*SHAPE, *SHAPE)] * 6, _done("Moved.")), mac)
    assert outcome.summary == "Moved." and len(mac.acts) == 6


@pytest.mark.asyncio
async def test_no_click_when_the_window_changed_during_the_countdown() -> None:
    mac = _Eyes(_board(), _board("Another - Mural"))
    await _run(_Seeing(OBSERVE, _click(*SHAPE, "sends"), _done("No.")), mac)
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
    mac = _Eyes(_board(), picture=HostRequestError("Crucible needs the permission."))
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


# ------------------------------------------------------------------ the whole screen


VIEW: dict[str, object] = {
    "windows": [{"app": "Slack", "title": "Priya (DM)", "visible": 1, "refused": False},
                {"app": "Safari", "title": "News", "visible": 0.4, "refused": False},
                {"app": "1Password", "visible": 0.5, "refused": True},
                {"app": "Notes", "title": "Plan", "visible": 0, "refused": False}],
    "pictures": [{"png": "BAU=", "width": 1280, "height": 800}]}
SEE: Step = {"type": "see_screen", "thought": "t"}


class _Desk(_Eyes):
    def __init__(self, view: dict[str, object]) -> None:
        super().__init__(chat(**DM))
        self.view = view

    async def call(self, op: str, args: dict[str, object]) -> dict[str, object]:
        if op != "screen.view":
            return await super().call(op, args)
        self.calls.append((op, args))
        return self.view


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["read", "drive"])
async def test_the_whole_screen_is_seen_once_it_is_asked_for(mode: Any) -> None:
    model = _Seeing(SEE, OBSERVE, _done("You see Slack."))
    outcome = await _run(model, _Desk(VIEW), mode=mode)
    assert outcome.summary == "You see Slack."
    # For the one call after it, and never kept.
    assert model.images == [None, ["data:image/png;base64,BAU="], ["data:image/png;base64,AQI="]]
    assert "shows the whole screen" in str(model.payloads[1]["picture"])
    assert "click_at" not in str(model.schemas[1])
    said = str(model.payloads[1]["conversation_history"])
    for text in ("Priya (DM)", "fully visible", "about 40% visible", "hidden behind other windows",
                 "(cannot be looked at)", "picture of the screen comes with the next message"):
        assert text in said
    assert "BAU=" not in str(model.payloads)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["no permission", "blind"])
async def test_without_a_picture_the_list_of_windows_still_answers(
        why: str, can_see: dict[str, bool]) -> None:
    can_see["yes"] = why != "blind"
    view = VIEW if why == "blind" else {**VIEW, "pictures": [], "problem": "It needs a permission."}
    model = _Seeing(SEE, _done("Slack is in front."))
    await _run(model, _Desk(view), mode="read")
    assert model.images == [None, None]
    said = str(model.payloads[1]["conversation_history"])
    assert "no picture of the screen" in said and "Priya (DM)" in said


@pytest.mark.asyncio
async def test_a_control_that_cannot_be_pressed_is_offered_as_a_click_in_the_picture() -> None:
    model = _Seeing(OBSERVE, _press("send", "harmless"), _done())
    mac = _Eyes(chat(**DM))
    mac._acts = [{"ok": False, "reason": "failed", "sentence": "It is covered."}]
    await _run(model, mac)
    assert "click it there with click_at" in _result(model)


def _cell(text: str = "10") -> Step:
    return {"type": "type_at_cursor", "thought": "t", "text": text, "effect": "harmless"}


@pytest.mark.asyncio
async def test_a_cell_that_is_only_drawn_is_typed_into() -> None:
    model, mac = _Seeing(OBSERVE, _click(200, 200), _cell(), _done()), _Eyes(_board())
    records: list[ActionRecord] = []
    await _run(model, mac, records=records)
    assert mac.acts[1] == {"action": "type", "observation": mac.acts[1]["observation"],
                           "text": "10"}
    assert "look at the picture" in _result(model)  # the listing can't tell
    assert [(each.action, each.target) for each in records] == [
        ("click_at", ""), ("type_at_cursor", "")]


@pytest.mark.asyncio
async def test_with_the_cursor_in_a_listed_field_that_is_the_field() -> None:
    model, mac = _Seeing(OBSERVE, _cell("Hi"), _done()), _Eyes(
        {**chat(**DM), "focused": "field"})
    await _run(model, mac)
    assert mac.acts[0]["element"] == "field" and mac.acts[0]["text"] == "Hi"


@pytest.mark.asyncio
async def test_a_line_break_at_the_cursor_is_a_step_of_its_own() -> None:
    model, mac = _Seeing(OBSERVE, _cell("10\n20"), _done()), _Eyes(_board())
    await _run(model, mac)
    assert mac.acts == [] and "Return is a step" in _result(model)


@pytest.mark.asyncio
async def test_what_fails_three_times_ends_the_run_whatever_is_done_in_between() -> None:
    """Freeform's welcome, 24 December 2026: opened again and pressed again, for 40 steps."""
    opening: Step = {"type": "open_app", "thought": "t", "app": "Chatter"}
    press: Step = {"type": "press", "thought": "t", "element_id": "send", "effect": "harmless"}
    changed = {"ok": False, "reason": "window_changed", "sentence": "The window changed."}
    mac = _Eyes(*[chat(**DM), chat(draft="x", **DM)] * 20)
    mac._acts = [{"ok": True}, changed] * 9
    outcome = await _run(_Seeing(*[opening, press] * 9), mac)
    assert outcome.state == "failed" and len(mac.acts) == 6


@pytest.mark.asyncio
async def test_after_a_press_that_did_nothing_the_click_is_a_real_one() -> None:
    """Slack's green button, 25 December 2026: pressed six times, and every click in the picture
    became the same press again."""
    press: Step = {"type": "press", "thought": "t", "element_id": "send", "effect": "harmless"}
    model = _Seeing(OBSERVE, press, _click(470, 382), _done())
    mac, records = _Eyes(chat(**DM)), []
    await _run(model, mac, records=records)
    assert [act["action"] for act in mac.acts] == ["press", "click"]
    assert "a real click" in _result(model, 2)
    assert [(each.action, each.target) for each in records] == [
        ("press", "Send"), ("click_at", "Send")]


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["full_screen", "normal", "fill", "left", "right"])
async def test_the_window_is_changed_without_its_buttons(state: str) -> None:
    step: Step = {"type": "window", "thought": "t", "state": state}
    small = chat(**DM)
    large = {**small, "elements": [
        {**each, "frame": {"x": 0, "y": 0, "width": 2000, "height": 1200}}
        if each["id"] == "w" else each for each in small["elements"]]}
    model, mac = _Seeing(OBSERVE, step, _done()), _Eyes(small, large)
    await _run(model, mac)
    assert mac.acts[0]["action"] == "window" and mac.acts[0]["state"] == state
    assert "was carried out" in _result(model) and "nothing in the window" not in _result(model)
