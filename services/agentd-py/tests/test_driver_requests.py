"""The queue of requests the god mode driver hands to the desktop app (plan 3, task 2)."""
from __future__ import annotations

import asyncio

import pytest

from agentd.driver import requests as host_requests
from agentd.driver.requests import (
    AlreadyAnswered,
    HostRequestError,
    HostRequests,
    UnknownRequest,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def _attached() -> HostRequests:
    queue = HostRequests()
    assert await queue.take(0) == []  # the first poll is what attaches the app
    return queue


@pytest.mark.asyncio
async def test_call_is_answered_through_take_and_answer() -> None:
    queue = await _attached()
    call = asyncio.create_task(queue.call("list_projects", {}))
    (request,) = await queue.take(1)
    assert (request.op, request.args) == ("list_projects", {})
    queue.answer(request.id, ok=True, result={"projects": []})
    assert await call == {"projects": []}
    assert await queue.take(0) == []  # handed out once


@pytest.mark.asyncio
async def test_refusal_becomes_an_error_with_the_apps_sentence() -> None:
    queue = await _attached()
    call = asyncio.create_task(queue.call("send_to_chat", {"project": "p"}))
    (request,) = await queue.take(1)
    queue.answer(request.id, ok=False, error="docs is read-only for god mode.")
    with pytest.raises(HostRequestError, match="docs is read-only for god mode."):
        await call
    call = asyncio.create_task(queue.call("stop_chat", {}))
    (request,) = await queue.take(1)
    queue.answer(request.id, ok=False)
    with pytest.raises(HostRequestError, match="The desktop app could not do that."):
        await call


@pytest.mark.asyncio
async def test_without_an_app_a_call_fails_at_once() -> None:
    with pytest.raises(HostRequestError, match="The desktop app is not connected."):
        await HostRequests().call("list_projects", {})


@pytest.mark.asyncio
async def test_an_app_that_stopped_polling_counts_as_gone() -> None:
    clock = _Clock()
    queue = HostRequests(clock=clock)
    await queue.take(0)
    assert queue.host_attached()
    clock.now += 31
    assert not queue.host_attached()
    with pytest.raises(HostRequestError, match="not connected"):
        await queue.call("list_projects", {})


@pytest.mark.asyncio
async def test_an_unanswered_call_times_out_and_is_forgotten() -> None:
    queue = HostRequests(timeout_sec=0.05)
    await queue.take(0)
    call = asyncio.create_task(queue.call("list_chats", {}))
    (request,) = await queue.take(1)
    with pytest.raises(HostRequestError, match="The desktop app did not answer in time."):
        await call
    with pytest.raises(UnknownRequest):
        queue.answer(request.id, ok=True, result={})


@pytest.mark.asyncio
async def test_second_answer_and_unknown_id_are_refused() -> None:
    queue = await _attached()
    call = asyncio.create_task(queue.call("list_projects", {}))
    (request,) = await queue.take(1)
    queue.answer(request.id, ok=True, result={"first": True})
    with pytest.raises(AlreadyAnswered):
        queue.answer(request.id, ok=True, result={"second": True})
    with pytest.raises(UnknownRequest):
        queue.answer("nope", ok=True, result={})
    assert await call == {"first": True}


@pytest.mark.asyncio
async def test_take_waits_for_a_request_and_caps_the_wait(
        monkeypatch: pytest.MonkeyPatch) -> None:
    queue = await _attached()
    waiting = asyncio.create_task(queue.take(5))
    await asyncio.sleep(0.01)
    call = asyncio.create_task(queue.call("list_projects", {}))
    (request,) = await asyncio.wait_for(waiting, timeout=1)
    queue.answer(request.id, ok=True, result={})
    await call
    monkeypatch.setattr(host_requests, "MAX_WAIT_SEC", 0.05)
    assert await asyncio.wait_for(queue.take(1000), timeout=1) == []


@pytest.mark.asyncio
async def test_a_cancelled_call_leaves_nothing_pending() -> None:
    queue = await _attached()
    call = asyncio.create_task(queue.call("list_projects", {}))
    await asyncio.sleep(0.01)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert await queue.take(0) == []


def test_timeout_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRUCIBLE_DRIVER_HOST_TIMEOUT_SEC", "12.5")
    assert HostRequests().timeout_sec == 12.5
    for bad in ("", "abc", "0", "-3"):
        monkeypatch.setenv("CRUCIBLE_DRIVER_HOST_TIMEOUT_SEC", bad)
        assert HostRequests().timeout_sec == 90.0


@pytest.mark.asyncio
async def test_requests_given_back_are_offered_again() -> None:
    """A poll whose reply never reached the app must not lose what it took."""
    queue = await _attached()
    first = asyncio.create_task(queue.call("list_projects", {}))
    second = asyncio.create_task(queue.call("list_chats", {}))
    taken = await queue.take(1)
    assert [r.op for r in taken] == ["list_projects", "list_chats"]
    queue.answer(taken[0].id, ok=True, result={})  # answered before the give-back
    queue.give_back(taken)
    again = await queue.take(0)
    assert [r.id for r in again] == [taken[1].id]
    queue.answer(again[0].id, ok=True, result={})
    await asyncio.gather(first, second)


@pytest.mark.asyncio
async def test_an_app_busy_answering_still_counts_as_connected() -> None:
    clock = _Clock()
    queue = HostRequests(clock=clock)
    await queue.take(0)
    call = asyncio.create_task(queue.call("start_chat", {}))
    (request,) = await queue.take(1)
    clock.now += 29
    queue.answer(request.id, ok=True, result={})
    await call
    clock.now += 5  # 34 s since the last poll, 5 s since the answer
    assert queue.host_attached()


@pytest.mark.asyncio
async def test_a_timeout_is_told_apart_from_a_refusal() -> None:
    from agentd.driver.requests import HostTimeout

    queue = HostRequests(timeout_sec=0.05)
    await queue.take(0)
    with pytest.raises(HostTimeout):
        await queue.call("send_to_chat", {})
    assert issubclass(HostTimeout, HostRequestError)
