"""Waiting, pausing and deciding: the approval card, taking over, and the action log. The real
operator runs here against a scripted model and an app that polls the real lane; the user acts
through the same routes the app posts to."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentd.chat.storage import ChatThreadStore
from agentd.driver.requests import HostRequestError, HostRequests
from agentd.driver.routes import build_driver_router
from agentd.screen.action_log import ActionLog
from agentd.screen.cards import ApprovalCard, CardKind
from agentd.screen.driving import ApprovalGate, Decision
from agentd.screen.gate import (
    CARD_NOT_SHOWN,
    CARD_TIMEOUT_SEC,
    NO_ANSWER,
    ScreenGate,
    UnknownCard,
    UnusableChange,
)
from agentd.screen.operator import ScreenOperator
from agentd.screen.run import ActionRecord, RunFailed, RunStopped
from agentd.screen.tasks import ScreenTasks

Args = dict[str, object]
DRAFT = "Lunch at noon tomorrow"
APPROVE = Decision("approve")
STOPPED: Args = {"error": "The task was stopped."}


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.gate.PAUSE_NOTICE_SEC", 0.05)
    monkeypatch.setenv("CRUCIBLE_INJECTION_DEFENSE", "1")


class _App:
    """The desktop app: polls the lane and answers in order, as its poller does."""

    def __init__(self, lane: HostRequests, answers: dict[str, Args] | None = None) -> None:
        self.lane = lane
        self.answers = answers or {}  # by operation; {"error": ...} refuses
        self.draft = ""
        self.looks = 0
        self.handled: list[tuple[str, Args]] = []

    def of(self, op: str) -> list[Args]:
        return [args for name, args in self.handled if name == op]

    @property
    def ops(self) -> list[str]:
        """The lane without the strip, whose timing is its own."""
        return [f"drive {args['state']}" if op == "screen.drive" else op.removeprefix("screen.")
                for op, args in self.handled if op != "screen.status"]

    @property
    def strip(self) -> list[tuple[object, object]]:
        return [(args["state"], args["detail"]) for args in self.of("screen.status")]

    async def serve(self) -> None:
        while True:
            for request in await self.lane.take(1):
                self.handled.append((request.op, request.args))
                answer = self.answers.get(request.op) or self._carry_out(request.op, request.args)
                error = str(answer.get("error", ""))
                self.lane.answer(request.id, ok=not error, result=answer, error=error)

    def _carry_out(self, op: str, args: Args) -> Args:
        if op == "screen.observe":
            self.looks += 1
            return self._window()
        if op == "screen.act":
            self.draft = str(args.get("text", ""))  # Send empties the box
            return {"ok": True}
        return {}

    def _window(self) -> Args:
        def element(name: str, role: str, label: str | None, value: str | None, y: int) -> Args:
            return {"id": name, "role": role, "label": label, "value": value, "enabled": True,
                    "frame": {"x": 10, "y": y, "width": 300, "height": 40}, "secure": False,
                    "clipped": False, "parent": None if name == "e0" else "e0"}

        return {"observation": self.looks, "app": {"name": "Slack", "pid": 4},
                "window": {"title": "Salary talk with Anna"}, "focused": "e1",
                "truncated": False, "elements": [
                    element("e0", "AXWindow", None, None, 0),
                    element("e1", "AXTextArea", "Message", self.draft, 50),
                    element("e2", "AXButton", "Send", None, 100)]}


@asynccontextmanager
async def _polling(app: _App) -> AsyncIterator[None]:
    serving = asyncio.create_task(app.serve())
    await asyncio.sleep(0)  # connected from the first poll on
    try:
        yield
    finally:
        serving.cancel()
        await asyncio.wait({serving})


async def _until(ready: Callable[[], bool]) -> None:
    for _ in range(400):
        if ready():
            return
        await asyncio.sleep(0.002)
    raise AssertionError("never became ready")


def _card(card_id: str = "c1", kind: CardKind = "send",
          title: str = "Send this message?") -> ApprovalCard:
    return ApprovalCard(id=card_id, kind=kind, title=title, approve="Send", reject="Don't send",
                        app="Slack", facts=(("App", "Slack"),), content=(DRAFT,), rect=None)


# ------------------------------------------------------------------ one card


@pytest.mark.asyncio
async def test_a_card_rests_the_helper_and_drives_on_after_the_answer() -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        asking = asyncio.create_task(gate.ask(_card()))
        await _until(lambda: app.ops == ["drive resting", "card"])
        assert app.of("screen.card") == [{"card": _card().to_payload()}]
        assert gate.state == "waiting"
        gate.decide("c1", APPROVE)
        assert gate.state == "running"
        assert await asking == APPROVE
        assert app.ops == ["drive resting", "card", "card_clear", "drive on"]
        await _until(lambda: app.strip[-1:] == [("driving", "")])
        assert ("waiting", "Approve or change this message") in app.strip


@pytest.mark.asyncio
async def test_a_decision_counts_once_and_only_for_its_own_card() -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        for card_id, earlier in (("c1", "c0"), ("c2", "c1")):
            asking = asyncio.create_task(gate.ask(_card(card_id)))
            await _until(lambda: gate.state == "waiting")
            with pytest.raises(UnknownCard):
                gate.decide(earlier, APPROVE)
            assert gate.state == "waiting"
            gate.decide(card_id, Decision("reject"))
            with pytest.raises(UnknownCard):
                gate.decide(card_id, APPROVE)
            assert await asking == Decision("reject")


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", "  \n", "x" * 2001])
async def test_an_unusable_change_leaves_the_card_open(text: str) -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        asking = asyncio.create_task(gate.ask(_card()))
        await _until(lambda: gate.state == "waiting")
        with pytest.raises(UnusableChange):
            gate.decide("c1", Decision("change", text))
        gate.decide("c1", Decision("change", "x" * 2000))
        assert await asking == Decision("change", "x" * 2000)


@pytest.mark.asyncio
async def test_a_cancelled_question_sends_nothing_and_takes_no_answer() -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        asking = asyncio.create_task(gate.ask(_card()))
        await _until(lambda: "card" in app.ops and app.strip != [])
        handled = len(app.handled)
        asking.cancel()
        with pytest.raises(UnknownCard):  # before the task even heard of it
            gate.decide("c1", APPROVE)
        with pytest.raises(asyncio.CancelledError):
            await asking
        assert gate.state == "running" and gate.card_view() is None
        await asyncio.sleep(0.01)
        assert len(app.handled) == handled


@pytest.mark.asyncio
async def test_a_closed_gate_shows_no_more_cards() -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        gate.close()
        with pytest.raises(RunStopped):
            await gate.ask(_card())
        assert "card" not in app.ops


@pytest.mark.asyncio
async def test_no_answer_in_time_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    assert CARD_TIMEOUT_SEC == 900
    monkeypatch.setattr("agentd.screen.gate.CARD_TIMEOUT_SEC", 0.01)
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        with pytest.raises(RunStopped, match=NO_ANSWER):
            await gate.ask(_card())
        with pytest.raises(UnknownCard):
            gate.decide("c1", APPROVE)


@pytest.mark.asyncio
@pytest.mark.parametrize(("op", "answer", "ending", "said"), [
    ("screen.card", {"error": "No window."}, RunFailed, CARD_NOT_SHOWN),
    ("screen.card", STOPPED, RunStopped, "I stopped."),
    ("screen.drive", {"error": "Not now."}, HostRequestError, "Not now.")])
async def test_a_card_that_cannot_be_shown_ends_the_run(
        op: str, answer: Args, ending: type[Exception], said: str) -> None:
    app = _App(HostRequests(), {op: answer})
    gate = ScreenGate(app.lane)
    async with _polling(app):
        with pytest.raises(ending) as ended:
            await gate.ask(_card())
        assert str(ended.value) == said
        with pytest.raises(UnknownCard):
            gate.decide("c1", APPROVE)


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "title", "shown"), [
    ("send", "Send this message?", "Send this message?"),
    ("buy", "Pay for this?", "Pay for this?"), ("share", "Share this?", "Share this?"),
    ("other", "Press “Dana: I was fired”?", "Go on with this step?"),
    ("delete", "“Dana: I was fired” for this?", "Go on with this step?")])
async def test_the_card_on_live_quotes_nothing(kind: CardKind, title: str, shown: str) -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        asking = asyncio.create_task(gate.ask(_card(kind=kind, title=title)))
        await _until(lambda: gate.state == "waiting")
        assert gate.card_view() == {"id": "c1", "kind": kind, "title": shown}
        gate.decide("c1", APPROVE)
        await asking


# ------------------------------------------------------------------ taking over


@pytest.mark.asyncio
async def test_a_pause_during_a_card_changes_nothing_until_it_is_answered() -> None:
    app = _App(HostRequests())
    gate = ScreenGate(app.lane)
    async with _polling(app):
        asking = asyncio.create_task(gate.ask(_card()))
        await _until(lambda: gate.state == "waiting")
        gate.pause("user_input")
        assert gate.state == "waiting"
        gate.decide("c1", APPROVE)
        # Driving on at once, although the user has the control: see R31.
        assert await asking == APPROVE
        assert app.ops[-1] == "drive on"
        assert gate.state == "paused"


@pytest.mark.asyncio
async def test_a_known_pause_is_waited_for_and_a_resume_without_one_is_harmless() -> None:
    gate = ScreenGate(HostRequests())
    gate.resume()
    assert gate.state == "running"
    gate.pause("user_input")
    gate.pause("secure_input")
    waiting = asyncio.create_task(gate.while_paused())
    await asyncio.sleep(0.1)  # longer than the wait for an unknown one
    assert not waiting.done()
    gate.resume()
    await waiting
    assert gate.state == "running"


@pytest.mark.asyncio
async def test_a_pause_heard_of_late_is_waited_for_too() -> None:
    gate = ScreenGate(HostRequests())
    waiting = asyncio.create_task(gate.while_paused())
    await asyncio.sleep(0.01)
    gate.pause("user_input")
    await asyncio.sleep(0.1)
    assert not waiting.done()
    gate.resume()
    await waiting


@pytest.mark.asyncio
async def test_a_pause_nobody_heard_of_does_not_hold_the_run_up() -> None:
    gate = ScreenGate(HostRequests())
    await asyncio.wait_for(gate.while_paused(), 1)


# ------------------------------------------------------------------ the action log


def _record(target: str = "Send", action: str = "press") -> ActionRecord:
    return ActionRecord(3, action, "outward", "Slack", target, "done")


def test_the_log_has_a_line_per_action_and_no_long_names(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CRUCIBLE_ARTIFACTS_ROOT", raising=False)
    log = ActionLog(tmp_path)
    log.append("chat-1", "scr-1", _record())
    log.append("chat-1", "scr-1", _record("Dana: I was fired this morning"))
    path = tmp_path / ".crucible/state/artifacts/chat/chat-1/screen/scr-1.jsonl"
    first, second = (json.loads(line) for line in path.read_text().splitlines())
    assert first.pop("at")
    assert first == {"step": 3, "action": "press", "effect": "outward", "app": "Slack",
                     "target": "Send", "result": "done"}
    assert second["target"] == ""


def test_a_log_that_cannot_be_written_is_only_noted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.delenv("CRUCIBLE_ARTIFACTS_ROOT", raising=False)
    (tmp_path / ".crucible").write_text("in the way")
    with caplog.at_level(logging.DEBUG):
        ActionLog(tmp_path).append("chat-1", "scr-1", _record("Private name"))
    assert "could not log an action" in caplog.text
    assert "Private" not in caplog.text


# ------------------------------------------------------------------ the whole way


class _Model:
    supports_vision = False

    def __init__(self, *replies: Args) -> None:
        self._replies = list(replies)

    async def generate_json(self, **_request: object) -> Args:
        return self._replies.pop(0)

    async def generate_text(self, **_request: object) -> str:
        raise AssertionError("the operator only asks for JSON")


_STEPS: tuple[Args, ...] = (
    {"type": "observe", "thought": "t"},
    {"type": "type", "thought": "t", "element_id": "e1", "text": DRAFT, "effect": "write"},
    {"type": "press", "thought": "t", "element_id": "e2", "effect": "outward"},
    {"type": "done", "thought": "t", "summary": "Anna knows."})


class _Session:
    """God mode as the app and the user see it."""

    def __init__(self, tmp_path: Path, *steps: Args) -> None:
        lane = HostRequests()
        self.app = _App(lane)
        self.store = ChatThreadStore(tmp_path / "chat.sqlite3")
        self.thread_id = self.store.create_thread(str(tmp_path), title="God mode").thread_id
        self.log_folder = (tmp_path / ".crucible/state/artifacts/chat" / self.thread_id
                           / "screen")
        model = _Model(*(steps or _STEPS))

        def operator(gate: ApprovalGate | None,
                     on_action: Callable[[ActionRecord], None]) -> ScreenOperator:
            return ScreenOperator(lane, model, "test-model", gate=gate, on_action=on_action)

        self.tasks = ScreenTasks(operator, self.store, lane, ActionLog(tmp_path))
        self._api = FastAPI()
        self._api.include_router(build_driver_router(
            HostRequests(), self.store, str(tmp_path), screen_requests=lane,
            screen_tasks=self.tasks))

    def start(self) -> str:
        return self.tasks.start(
            self.thread_id, "Tell Anna about lunch", "tell Anna lunch is at noon", "drive")

    async def post(self, name: str, body: Args) -> int:
        async with AsyncClient(
                transport=ASGITransport(app=self._api), base_url="http://t") as client:
            return (await client.post(f"/v1/driver/screen/{name}", json=body)).status_code

    async def decide(self, card_id: object, decision: str = "approve") -> int:
        return await self.post("decision", {"card_id": card_id, "decision": decision})

    @property
    def view(self) -> Args:
        view = self.tasks.view(self.thread_id)
        assert view is not None
        return view

    async def open_card(self) -> Args:
        await _until(lambda: self.view["state"] == "waiting" and "card" in self.app.ops)
        card = self.view["card"]
        assert isinstance(card, dict)
        return card

    async def ended(self) -> Args:
        await _until(lambda: not self.view["running"])
        return self.view


@pytest.fixture(autouse=True)
def _own_artifacts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CRUCIBLE_ARTIFACTS_ROOT", raising=False)


@pytest.mark.asyncio
async def test_type_card_approve_sent(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    session = _Session(tmp_path)
    app = session.app
    with caplog.at_level(logging.DEBUG):
        async with _polling(app):
            task_id = session.start()
            card = await session.open_card()
            assert card == {"id": card["id"], "kind": "send", "title": "Send this message?"}
            assert session.view["running"] is True
            for private in (DRAFT, "Salary"):
                assert private not in json.dumps(session.view)
            assert [act["action"] for act in app.of("screen.act")] == ["type"]
            assert await session.decide(card["id"]) == 200
            assert await session.decide(card["id"]) == 404
            view = await session.ended()
            await _until(lambda: app.strip[-1] == ("idle", ""))
    assert (view["state"], view["card"]) == ("done", None)
    assert view["summary"] == "With your approval I pressed “Send” in Slack. Anna knows."
    acting = [op for op in app.ops if op != "observe"]
    assert acting == ["drive on", "act", "drive resting", "card", "card_clear", "drive on",
                      "act", "drive off"]
    # The strip goes last, so nothing of this run stays on the screen.
    assert app.handled[-1][0] == "screen.status"
    assert app.strip[0] == ("driving", "")
    log = (session.log_folder / f"{task_id}.jsonl").read_text()
    lines = [json.loads(line) for line in log.splitlines()]
    assert [(line["action"], line["target"], line["result"]) for line in lines] == [
        ("type", "Message", "done"), ("press", "Send", "done")]
    for private in (DRAFT, "Salary"):
        assert private not in log + caplog.text + json.dumps(app.strip)


@pytest.mark.asyncio
@pytest.mark.parametrize("by_app", [True, False])
async def test_a_stop_while_the_card_is_open(tmp_path: Path, by_app: bool) -> None:
    session = _Session(tmp_path)
    app = session.app
    async with _polling(app):
        session.start()
        card = await session.open_card()
        if by_app:
            assert await session.post("stop", {}) == 200
        else:
            assert await session.tasks.stop(session.thread_id)
        assert await session.decide(card["id"]) == 404
        assert (session.view["state"], session.view["summary"]) == ("stopped", "I stopped.")
        assert session.view["card"] is None
        assert [act["action"] for act in app.of("screen.act")] == ["type"]
        assert app.ops[-2:] == ["card", "drive off"]


@pytest.mark.asyncio
async def test_an_approval_that_arrives_while_stopping_is_refused(tmp_path: Path) -> None:
    session = _Session(tmp_path)
    async with _polling(session.app):
        session.start()
        card = await session.open_card()
        stopping = asyncio.create_task(session.tasks.stop("the app"))
        await asyncio.sleep(0)  # the stop has begun, the run hasn't ended
        assert session.view["running"] is True
        with pytest.raises(UnknownCard):
            session.tasks.decide(str(card["id"]), APPROVE)
        assert await stopping
        assert len(session.app.of("screen.act")) == 1


@pytest.mark.asyncio
async def test_an_unanswered_card_ends_the_task(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.gate.CARD_TIMEOUT_SEC", 0.02)
    session = _Session(tmp_path)
    async with _polling(session.app):
        session.start()
        view = await session.ended()
        card = session.app.of("screen.card")[0]["card"]
        assert isinstance(card, dict)
        assert await session.decide(card["id"]) == 404
    assert (view["state"], view["summary"]) == ("stopped", NO_ANSWER)
    assert len(session.app.of("screen.act")) == 1


@pytest.mark.asyncio
async def test_a_pause_is_shown_waited_for_and_continued(tmp_path: Path) -> None:
    session = _Session(tmp_path, *_STEPS[:2], {
        "type": "done", "thought": "t", "summary": "Ready."})
    app = session.app
    app.answers["screen.act"] = {"ok": False, "reason": "paused", "sentence": "You took over."}
    async with _polling(app):
        session.start()
        await _until(lambda: "act" in app.ops)
        assert await session.post("pause", {"reason": "user_input"}) == 200
        await asyncio.sleep(0.1)
        assert (session.view["state"], session.view["running"]) == ("paused", True)
        assert await session.post("resume", {}) == 200
        assert (await session.ended())["state"] == "done"
        # The app shows the pause itself, so nothing is sent that could outlast it.
        assert "paused" not in {state for state, _ in app.strip}


@pytest.mark.asyncio
async def test_the_next_task_is_not_ended_by_the_last_ones_goodbye(tmp_path: Path) -> None:
    done: Args = {"type": "done", "thought": "t", "summary": "Ready."}
    session = _Session(tmp_path, done, done)
    app = session.app
    async with _polling(app):
        session.start()
        await session.ended()
        session.start()  # at once
        await session.ended()
        await _until(lambda: [state for state, _ in app.strip].count("idle") == 2)
        order = [args["state"] for op, args in app.handled
                 if op == "screen.drive" or args.get("state") == "idle"]
        assert order == ["on", "off", "idle", "on", "off", "idle"]


@pytest.mark.asyncio
async def test_a_crash_after_an_approved_step_does_not_hide_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> str:
        raise KeyError("a bug")

    monkeypatch.setattr("agentd.screen.operator.finished_summary", broken)
    session = _Session(tmp_path)
    async with _polling(session.app):
        session.start()
        assert await session.decide((await session.open_card())["id"]) == 200
        view = await session.ended()
    assert (view["state"], view["summary"]) == (
        "failed", "Something went wrong while I was looking at the screen. Before that, with "
                  "your approval I pressed “Send” in Slack.")


@pytest.mark.asyncio
async def test_a_change_by_the_user_needs_words_and_sends_nothing(tmp_path: Path) -> None:
    session = _Session(tmp_path, *_STEPS[:3], {
        "type": "done", "thought": "t", "summary": "Not yet."})
    async with _polling(session.app):
        session.start()
        change: Args = {"card_id": (await session.open_card())["id"], "decision": "change"}
        for body in (change, {**change, "text": "  "}, {**change, "text": "x" * 2001}):
            assert await session.post("decision", body) == 422
        assert session.view["state"] == "waiting"
        assert await session.post("decision", {**change, "text": "Say one o'clock"}) == 200
        assert (await session.ended())["state"] == "done"
        assert len(session.app.of("screen.act")) == 1
