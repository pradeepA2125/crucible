"""HTTP surface of the driver's request queue and its reserved thread (plan 3, task 3)."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentd.chat.storage import ChatThreadStore
from agentd.driver.requests import HostRequests
from agentd.driver.routes import build_driver_router
from agentd.driver.thread import DRIVER_THREAD_TITLE
from agentd.screen.action_log import ActionLog
from agentd.screen.driving import Decision
from agentd.screen.gate import AnsweredBy, ClickNeeded
from agentd.screen.operator import ScreenOperator, ScreenOutcome
from agentd.screen.prompts import ScreenMode
from agentd.screen.tasks import ScreenClosed, ScreenTasks


def _app(tmp_path: Path, queue: HostRequests | None = None,
         store: ChatThreadStore | None = None) -> tuple[FastAPI, HostRequests, ChatThreadStore]:
    queue = queue or HostRequests()
    store = store or ChatThreadStore(tmp_path / "chat.sqlite3")
    app = FastAPI()
    app.include_router(build_driver_router(queue, store, str(tmp_path)))
    return app, queue, store


async def _post(app: FastAPI, path: str, body: object = None) -> tuple[int, dict]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post(f"/v1/driver{path}", json=body)
    return response.status_code, response.json()


@pytest.mark.asyncio
async def test_poll_then_answer_round_trip(tmp_path: Path) -> None:
    app, queue, _ = _app(tmp_path)
    assert await _post(app, "/requests/take", {}) == (200, {"requests": []})
    call = asyncio.create_task(queue.call("list_chats", {"project": None}))
    status, body = await _post(app, "/requests/take", {"wait": 1})
    assert status == 200
    (request,) = body["requests"]
    assert (request["op"], request["args"]) == ("list_chats", {"project": None})
    answer = {"ok": True, "result": {"chats": [], "remaining": 0}}
    assert await _post(app, f"/requests/{request['id']}/result", answer) == (200, {})
    assert await call == {"chats": [], "remaining": 0}
    status, _ = await _post(app, f"/requests/{request['id']}/result", answer)
    assert status == 409
    status, _ = await _post(app, "/requests/nope/result", answer)
    assert status == 404


@pytest.mark.asyncio
async def test_a_refusal_reaches_the_caller(tmp_path: Path) -> None:
    app, queue, _ = _app(tmp_path)
    await _post(app, "/requests/take", {})
    call = asyncio.create_task(queue.call("stop_chat", {}))
    _, body = await _post(app, "/requests/take", {"wait": 1})
    request_id = body["requests"][0]["id"]
    refusal = {"ok": False, "error": "That chat no longer exists."}
    assert (await _post(app, f"/requests/{request_id}/result", refusal))[0] == 200
    with pytest.raises(Exception, match="That chat no longer exists."):
        await call


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [
    {"ok": "yes"}, {"ok": True}, {"ok": True, "result": "x"}, {}, {"ok": False, "error": 7}])
async def test_malformed_answers_are_422(tmp_path: Path, body: dict) -> None:
    app, queue, _ = _app(tmp_path)
    await _post(app, "/requests/take", {})
    call = asyncio.create_task(queue.call("list_projects", {}))
    _, taken = await _post(app, "/requests/take", {"wait": 1})
    request_id = taken["requests"][0]["id"]
    status, _ = await _post(app, f"/requests/{request_id}/result", body)
    assert status == 422
    queue.answer(request_id, ok=True, result={})  # still waiting: a bad answer changed nothing
    await call


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", [-1, "abc", True])
async def test_bad_wait_is_422(tmp_path: Path, wait: object) -> None:
    app, _, _ = _app(tmp_path)
    status, _ = await _post(app, "/requests/take", {"wait": wait})
    assert status == 422


@pytest.mark.asyncio
async def test_thread_is_stable_until_reset_and_survives_a_restart(tmp_path: Path) -> None:
    app, _, store = _app(tmp_path)
    _, first = await _post(app, "/thread")
    _, again = await _post(app, "/thread")
    assert first == again
    threads = store.list_threads(str(tmp_path))
    assert [(t.thread_id, t.title) for t in threads] == [
        (first["thread_id"], DRIVER_THREAD_TITLE)]
    restarted, _, _ = _app(tmp_path, store=store)
    assert (await _post(restarted, "/thread"))[1] == first
    _, fresh = await _post(app, "/thread/reset")
    assert fresh["thread_id"] != first["thread_id"]
    assert (await _post(app, "/thread"))[1] == fresh
    assert store.get_thread(first["thread_id"]) is not None  # the old conversation is kept


class _Looking(ScreenOperator):
    """Looks until it is cancelled."""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def run(self, goal: str, utterance: str, mode: ScreenMode,
                  on_step: Callable[[str], None], *, marked: bool = False,
                  so_far: object = None,
                  earlier_words: Sequence[str] = ()) -> ScreenOutcome:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            pass
        return ScreenOutcome("stopped", "I stopped looking at the screen.", 1)


def _two_lane_app(tmp_path: Path) -> tuple[FastAPI, HostRequests, HostRequests]:
    projects, screen = HostRequests(), HostRequests()
    store = ChatThreadStore(tmp_path / "chat.sqlite3")
    app = FastAPI()
    app.include_router(build_driver_router(
        projects, store, str(tmp_path), screen_requests=screen,
        screen_tasks=ScreenTasks(lambda *_: _Looking(), store, screen, ActionLog("/nowhere"))))
    return app, projects, screen


@pytest.mark.asyncio
async def test_screen_lane_take_and_answer(tmp_path: Path) -> None:
    app, _, screen = _two_lane_app(tmp_path)
    assert await _post(app, "/screen/requests/take", {}) == (200, {"requests": []})
    call = asyncio.create_task(screen.call("screen.observe", {"app": "Finder"}))
    status, body = await _post(app, "/screen/requests/take", {"wait": 1})
    assert status == 200
    (request,) = body["requests"]
    assert (request["op"], request["args"]) == ("screen.observe", {"app": "Finder"})
    answer = {"ok": True, "result": {"elements": []}}
    path = f"/screen/requests/{request['id']}/result"
    assert await _post(app, path, answer) == (200, {})
    assert await call == {"elements": []}
    assert (await _post(app, path, answer))[0] == 409
    assert (await _post(app, "/screen/requests/nope/result", answer))[0] == 404


@pytest.mark.asyncio
async def test_screen_lane_is_separate(tmp_path: Path) -> None:
    app, projects, screen = _two_lane_app(tmp_path)
    await _post(app, "/requests/take", {})
    assert not screen.host_attached()  # polling one lane does not connect the other
    await _post(app, "/screen/requests/take", {})
    observe = asyncio.create_task(screen.call("screen.observe", {}))
    await asyncio.sleep(0.01)
    assert await _post(app, "/requests/take", {}) == (200, {"requests": []})
    listing = asyncio.create_task(projects.call("list_projects", {}))
    await asyncio.sleep(0.01)
    _, taken = await _post(app, "/screen/requests/take", {})
    (screen_request,) = taken["requests"]
    assert screen_request["op"] == "screen.observe"
    _, taken = await _post(app, "/requests/take", {})
    (project_request,) = taken["requests"]
    assert project_request["op"] == "list_projects"
    answer = {"ok": True, "result": {}}
    # An id is only known to the lane that issued it.
    wrong_lane = f"/requests/{screen_request['id']}/result"
    assert (await _post(app, wrong_lane, answer))[0] == 404
    await _post(app, f"/screen/requests/{screen_request['id']}/result", answer)
    await _post(app, f"/requests/{project_request['id']}/result", answer)
    assert await observe == {}
    assert await listing == {}


@pytest.mark.asyncio
async def test_no_screen_routes_without_a_screen_lane(tmp_path: Path) -> None:
    app, _, _ = _app(tmp_path)
    assert (await _post(app, "/screen/requests/take", {}))[0] == 404
    assert (await _post(app, "/screen/stop"))[0] == 404


@pytest.mark.asyncio
async def test_screen_stop_ends_the_running_task(tmp_path: Path) -> None:
    store = ChatThreadStore(tmp_path / "chat.sqlite3")
    thread_id = store.create_thread(str(tmp_path), title="God mode").thread_id
    operator = _Looking()
    tasks = ScreenTasks(lambda *_: operator, store, HostRequests(), ActionLog("/nowhere"))
    app = FastAPI()
    app.include_router(build_driver_router(
        HostRequests(), store, str(tmp_path), screen_requests=HostRequests(), screen_tasks=tasks))
    assert await _post(app, "/screen/stop") == (200, {"stopped": False})
    tasks.reopen()  # as the user's next message does
    tasks.start(thread_id, "read Safari", "what does Safari say?", "read")
    await operator.started.wait()
    assert await _post(app, "/screen/stop") == (200, {"stopped": True})
    view = tasks.view(thread_id)
    assert view is not None and view["state"] == "stopped"
    # And nothing may start until the user speaks again.
    with pytest.raises(ScreenClosed):
        tasks.start(thread_id, "read Safari", "what does Safari say?", "read")


@pytest.mark.asyncio
async def test_what_the_user_does_when_no_task_runs(tmp_path: Path) -> None:
    app, _, _ = _two_lane_app(tmp_path)
    assert await _post(app, "/screen/pause", {"reason": "user_input"}) == (200, {})
    assert await _post(app, "/screen/pause", {"reason": "secure_input"}) == (200, {})
    assert await _post(app, "/screen/resume", {}) == (200, {})
    approve = {"card_id": "c1", "decision": "approve"}
    assert (await _post(app, "/screen/decision", approve))[0] == 404


@pytest.mark.asyncio
async def test_a_decision_says_how_it_was_given(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, _, _ = _two_lane_app(tmp_path)
    given: list[AnsweredBy] = []

    def decide(_: ScreenTasks, card_id: str, decision: Decision, by: AnsweredBy) -> None:
        given.append(by)
        if by == "voice":
            raise ClickNeeded(card_id)

    monkeypatch.setattr(ScreenTasks, "decide", decide)
    approve = {"card_id": "c1", "decision": "approve"}
    assert await _post(app, "/screen/decision", approve) == (200, {})
    assert await _post(app, "/screen/decision", {**approve, "by": "click"}) == (200, {})
    assert (await _post(app, "/screen/decision", {**approve, "by": "voice"}))[0] == 403
    assert given == ["click", "click", "voice"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "body"), [
    ("pause", {}), ("pause", {"reason": "bored"}),
    ("decision", {"decision": "approve"}), ("decision", {"card_id": 7, "decision": "approve"}),
    ("decision", {"card_id": "c1", "decision": "yes"}),
    ("decision", {"card_id": "c1", "decision": "approve", "by": "gesture"})])
async def test_a_malformed_screen_message_is_422(
        tmp_path: Path, path: str, body: dict[str, object]) -> None:
    app, _, _ = _two_lane_app(tmp_path)
    assert (await _post(app, f"/screen/{path}", body))[0] == 422


def test_every_driver_route_is_a_post(tmp_path: Path) -> None:
    """A GET must never write (cross-site GETs carry no Origin). Taking requests and
    creating the thread both change state, so nothing here is a GET."""
    app, _, _ = _two_lane_app(tmp_path)
    methods = {method for route in app.routes for method in getattr(route, "methods", set())
               if getattr(route, "path", "").startswith("/v1/driver")}
    assert methods == {"POST"}
    assert {getattr(route, "path", "") for route in app.routes
            if getattr(route, "path", "").startswith("/v1/driver")} == {
        "/v1/driver/requests/take", "/v1/driver/requests/{request_id}/result",
        "/v1/driver/screen/requests/take", "/v1/driver/screen/requests/{request_id}/result",
        "/v1/driver/screen/stop", "/v1/driver/screen/decision", "/v1/driver/screen/pause",
        "/v1/driver/screen/resume", "/v1/driver/thread", "/v1/driver/thread/reset"}


@pytest.mark.asyncio
async def test_a_poll_whose_client_went_away_gives_its_requests_back(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.requests import Request

    app, queue, _ = _app(tmp_path)
    await _post(app, "/requests/take", {})
    call = asyncio.create_task(queue.call("list_projects", {}))
    await asyncio.sleep(0.01)

    async def gone(self: Request) -> bool:
        return True

    with monkeypatch.context() as patched:
        patched.setattr(Request, "is_disconnected", gone)
        assert (await _post(app, "/requests/take", {"wait": 1}))[1] == {"requests": []}
    _, body = await _post(app, "/requests/take", {"wait": 1})
    (request,) = body["requests"]
    await _post(app, f"/requests/{request['id']}/result", {"ok": True, "result": {}})
    assert await call == {}
