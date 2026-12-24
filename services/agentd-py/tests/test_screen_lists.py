"""Several steps in one reply: done one by one, and left off as soon as something isn't as it was
when they were chosen."""
from __future__ import annotations

from typing import Any

import pytest

from agentd.providers.image_capabilities import ImageCapability
from agentd.screen.run import ActionRecord
from tests.test_screen_driving import OBSERVE, Look, Step, _done, _element, _result, _run
from tests.test_screen_pictures import _board, _Eyes, _Seeing


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    async def capability(*_args: Any, **_kwargs: Any) -> ImageCapability:
        return ImageCapability(supported=True, reason="")

    monkeypatch.setattr("agentd.screen.pictures.resolve_image_capability", capability)
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving._QUICK_SEC", (0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 0)
    monkeypatch.setattr("agentd.screen.judging._JUDGE_WHILE_CHOOSING", {"test-model"})


def _calculator(shown: str, *, first: int = 1, title: str = "Calculator", dialog: bool = False,
                keys: str = "12=") -> Look:
    """`first`: the ids start there, since a new listing counts anew."""
    parts = [_element("w", "AXWindow", title), _element("d", "AXStaticText", None, shown)]
    parts += [_element(f"e{first + at}", "AXButton", key, y=100 + 40 * at)
              for at, key in enumerate(keys)]
    if dialog:
        parts.append({**_element("s", "AXGroup", "Sure?", y=400), "dialog": True})
    return {"app": {"name": "Calculator", "bundle_id": "calc", "pid": 5},
            "window": {"title": title}, "elements": parts, "focused": None, "truncated": False}


def _press(element: str, effect: str = "harmless") -> Step:
    return {"type": "press", "element_id": element, "effect": effect}


def _several(*steps: Step) -> Step:
    return {"type": "several", "thought": "t", "steps": list(steps)}


ALL = _several(_press("e1"), _press("e2"), _press("e3"))


@pytest.mark.asyncio
async def test_a_list_takes_one_question_and_finds_each_control_again() -> None:
    model = _Seeing(OBSERVE, ALL, _done())
    mac = _Eyes(_calculator(""), _calculator("1", first=4), _calculator("12", first=7),
                _calculator("3", first=1))
    records: list[ActionRecord] = []
    await _run(model, mac, records=records)
    assert [act["element"] for act in mac.acts] == ["e1", "e5", "e9"]
    assert len(model.payloads) == 3 and [each.target for each in records] == ["1", "2", "="]
    said = _result(model)
    assert "3. The step was carried out." in said and '"3"' in said  # one listing, the last


@pytest.mark.asyncio
@pytest.mark.parametrize("after", [
    _calculator("1", title="Units"), _calculator("1", dialog=True), _calculator("1", keys="1="),
    _calculator("")])
async def test_the_list_ends_when_the_window_is_not_as_expected(after: Look) -> None:
    """Another window, a dialog, a control that is gone, a press that did nothing."""
    model, mac = _Seeing(OBSERVE, ALL, _done()), _Eyes(_calculator(""), after)
    await _run(model, mac)
    assert len(mac.acts) == 1
    assert "The rest of the list was not carried out" in _result(model)


@pytest.mark.asyncio
@pytest.mark.parametrize("effect", ["sends", "loses", "pays"])
async def test_what_has_a_consequence_is_never_done_from_a_list(effect: str) -> None:
    model = _Seeing(OBSERVE, _several(_press("e1"), _press("e3", effect), _press("e2")), _done())
    mac = _Eyes(_calculator(""), _calculator("1"))
    await _run(model, mac)
    assert len(mac.acts) == 1 and "send it as a step of its own" in _result(model)
    assert not any(op == "screen.presence" for op, _ in mac.calls)


@pytest.mark.asyncio
async def test_taking_over_ends_the_list() -> None:
    model, mac = _Seeing(OBSERVE, ALL, _done()), _Eyes(_calculator(""), _calculator("1"))
    mac._acts = [{"ok": True}, {"ok": False, "reason": "paused", "sentence": "Paused."}]
    await _run(model, mac)
    assert len(mac.acts) == 2 and "took over" in _result(model)


@pytest.mark.asyncio
async def test_cells_that_are_only_drawn_are_filled_from_one_picture() -> None:
    cell = {"type": "type_at_cursor", "text": "10", "effect": "harmless"}
    enter = {"type": "key", "keys": "return", "effect": "harmless"}
    click = {"type": "click_at", "x": 200, "y": 200, "effect": "harmless"}
    model, mac = _Seeing(OBSERVE, _several(cell, enter, cell, enter, click, cell), _done()), _Eyes(
        _board())
    assert (await _run(model, mac)).state == "done"
    assert [act["action"] for act in mac.acts] == ["type", "key", "type", "key", "click", "type"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("steps", "said"), [
    ([], "a list of up to"), ([_press("e1")] * 17, "a list of up to"),
    ([_press("e1"), {"type": "open_app", "app": "Mail"}], "Step 2 of the list must have a type"),
    ([{"type": "press", "element_id": "e1"}], 'needs "effect"'),
    ([_press("e99")], "not in the latest observation")])
async def test_a_list_that_cannot_be_meant_is_corrected(steps: list[Step], said: str) -> None:
    model, mac = _Seeing(OBSERVE, _several(*steps), _done()), _Eyes(_calculator(""))
    await _run(model, mac)
    assert mac.acts == [] and said in _result(model)
