"""Announcing, pausing and stopping: the strip, taking over, and the action log. The real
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
from agentd.driver.requests import HostRequests
from agentd.driver.routes import build_driver_router
from agentd.screen.action_log import ActionLog
from agentd.screen.driving import DrivingGate
from agentd.screen.gate import ScreenGate
from agentd.screen.operator import ScreenOperator
from agentd.screen.prompts import ScreenMode
from agentd.screen.run import ActionRecord
from agentd.screen.tasks import ScreenTasks

Args = dict[str, object]
DRAFT = "Lunch at noon tomorrow"


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 0)
    monkeypatch.setattr("agentd.screen.judging._JUDGE_WHILE_CHOOSING", {"test-model"})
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
        self.unanswered: list[str] = []  # the lane up to a request that never gets its answer

    def of(self, op: str) -> list[Args]:
        return [args for name, args in self.handled if name == op]

    @property
    def ops(self) -> list[str]:
        """The lane without the strip, whose timing is its own."""
        return [f"drive {args['state']}" if op == "screen.drive" else op.removeprefix("screen.")
                for op, args in self.handled if op != "screen.status"]

    @property
    def ops_but_looks(self) -> list[str]:
        return [op for op in self.ops if op != "observe"]

    @property
    def strip(self) -> list[tuple[object, object]]:
        return [(args["state"], args["detail"]) for args in self.of("screen.status")]

    async def serve(self) -> None:
        while True:
            for request in await self.lane.take(1):
                self.handled.append((request.op, request.args))
                if self.unanswered and self.ops_but_looks == self.unanswered:
                    continue  # `drive off` overtakes it, as in the app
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
        return {"is_there": True} if op == "screen.presence" else {}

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


# ------------------------------------------------------------------ taking over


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


def _record(target: str = "Send", action: str = "press", role: str = "") -> ActionRecord:
    return ActionRecord(3, action, "sends", "Slack", target, "done", role=role)


def _logged(folder: Path, *records: ActionRecord) -> list[Args]:
    log = ActionLog(folder)
    for record in records:
        log.append("chat-1", "scr-1", record)
    path = folder / ".crucible/state/artifacts/chat/chat-1/screen/scr-1.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_log_has_a_line_per_action(tmp_path: Path) -> None:
    first, second = _logged(
        tmp_path, _record(role="AXButton"), _record("cmd+shift+delete", action="key"))
    assert first.pop("at")
    assert first == {"step": 3, "action": "press", "effect": "sends", "app": "Slack",
                     "target": "Send", "role": "AXButton", "result": "done"}
    assert second["target"] == "cmd+shift+delete"


@pytest.mark.parametrize(("target", "action", "role", "logged"), [
    ("Dana: I was fired this morning", "press", "AXRow", ""),
    ("今日会社をクビになりました。誰にも言わないで", "press", "AXCell", ""),
    ("Dana", "press", "AXRow", ""), ("Dana", "press", "", ""),
    ("Dana: I was fired this morning", "press", "AXButton", ""),
    ("Message", "type", "AXTextArea", "Message"),
    ("I was fired this morning", "key", "", "")])
def test_the_log_names_only_what_may_be_repeated(
        tmp_path: Path, target: str, action: str, role: str, logged: str) -> None:
    (line,) = _logged(tmp_path, _record(target, action, role))
    assert line["target"] == logged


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
    {"type": "type", "thought": "t", "element_id": "e1", "text": DRAFT, "effect": "harmless"},
    {"type": "press", "thought": "t", "element_id": "e2", "effect": "sends"},
    {"type": "done", "thought": "t", "summary": "Anna knows.", "went_out": "nothing"})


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

        def operator(gate: DrivingGate | None,
                     on_action: Callable[[ActionRecord], None]) -> ScreenOperator:
            return ScreenOperator(lane, model, "test-model", gate=gate, on_action=on_action)

        self.tasks = ScreenTasks(operator, self.store, lane, ActionLog(tmp_path))
        self._api = FastAPI()
        self._api.include_router(build_driver_router(
            HostRequests(), self.store, str(tmp_path), screen_requests=lane,
            screen_tasks=self.tasks))

    def start(self, utterance: str = "tell Anna lunch is at noon") -> str:
        return self.tasks.start(self.thread_id, "Tell Anna about lunch", utterance, "drive")

    async def post(self, name: str, body: Args) -> int:
        async with AsyncClient(
                transport=ASGITransport(app=self._api), base_url="http://t") as client:
            return (await client.post(f"/v1/driver/screen/{name}", json=body)).status_code

    @property
    def view(self) -> Args:
        view = self.tasks.view(self.thread_id)
        assert view is not None
        return view

    async def announced(self) -> None:
        """Waits until the countdown before the message is running."""
        await _until(lambda: "presence" in self.app.ops)

    async def ended(self) -> Args:
        await _until(lambda: not self.view["running"])
        return self.view


@pytest.fixture(autouse=True)
def _own_artifacts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CRUCIBLE_ARTIFACTS_ROOT", raising=False)


@pytest.mark.asyncio
async def test_a_message_is_typed_announced_and_sent(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    session = _Session(tmp_path)
    app = session.app
    with caplog.at_level(logging.DEBUG):
        async with _polling(app):
            task_id = session.start()
            view = await session.ended()
            await _until(lambda: app.strip[-1] == ("idle", ""))
    assert view["state"] == "done"
    assert view["summary"] == (
        "I pressed “Send” in Slack. Please check whether it went out. Anna knows.")
    assert app.ops_but_looks == ["drive on", "act", "presence", "presence", "act", "drive off"]
    # The strip goes last, so nothing of this run stays on the screen.
    assert app.handled[-1][0] == "screen.status"
    assert app.strip[0] == ("driving", "")
    log = (session.log_folder / f"{task_id}.jsonl").read_text()
    lines = [json.loads(line) for line in log.splitlines()]
    assert [(line["action"], line["result"]) for line in lines] == [
        ("type", "done"), ("press", "done")]
    # Nothing that could be a message or a name stays on /live, also not the goal.
    assert (view["step"], view["goal"]) == ("", None)
    for private in (DRAFT, "Salary"):
        assert private not in log + caplog.text + json.dumps(app.strip)


@pytest.mark.asyncio
@pytest.mark.parametrize("by_app", [True, False])
async def test_a_stop_during_the_countdown_sends_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by_app: bool) -> None:
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 30)
    session = _Session(tmp_path)
    app = session.app
    async with _polling(app):
        session.start()
        await session.announced()
        await _until(lambda: "Sending in Slack in 30…" in str(app.strip))
        if by_app:
            assert await session.post("stop", {}) == 200
        else:
            assert await session.tasks.stop(session.thread_id)
        assert (session.view["state"], session.view["summary"]) == ("stopped", "I stopped.")
        assert [act["action"] for act in app.of("screen.act")] == ["type"]
        assert app.ops[-1] == "drive off"


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "sentence"), [
    ("drive", "I stopped."), ("read", "I stopped looking at the screen.")])
async def test_a_stop_before_the_first_step_says_what_was_stopped(
        tmp_path: Path, mode: ScreenMode, sentence: str) -> None:
    session = _Session(tmp_path)
    session.tasks.start(session.thread_id, "Tell Anna", "tell Anna", mode)
    assert await session.tasks.stop("the app")
    assert (session.view["state"], session.view["summary"]) == ("stopped", sentence)


@pytest.mark.asyncio
async def test_a_pause_is_shown_waited_for_and_continued(tmp_path: Path) -> None:
    session = _Session(tmp_path, *_STEPS[:2], {
        "type": "done", "thought": "t", "summary": "Ready.", "went_out": "nothing"})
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
    done: Args = {"type": "done", "thought": "t", "summary": "Ready.", "went_out": "nothing"}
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
async def test_a_crash_after_a_message_does_not_hide_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> str:
        raise KeyError("a bug")

    monkeypatch.setattr("agentd.screen.operator.finished_summary", broken)
    session = _Session(tmp_path)
    async with _polling(session.app):
        session.start()
        view = await session.ended()
    assert (view["state"], view["summary"]) == (
        "failed", "Something went wrong while I was working in your apps. Before that, I pressed "
                  "“Send” in Slack. Please check whether it went out.")


@pytest.mark.asyncio
async def test_a_pressed_row_is_never_named(tmp_path: Path) -> None:
    message = "Dana: I was fired this morning"
    session = _Session(tmp_path, _STEPS[0], {
        "type": "press", "thought": "t", "element_id": "e3", "effect": "harmless"}, _STEPS[3])
    window = session.app._window()
    elements = window["elements"]
    assert isinstance(elements, list)
    elements.append({**elements[2], "id": "e3", "role": "AXRow", "label": message,
                     "frame": {"x": 10, "y": 200, "width": 300, "height": 40}})
    session.app.answers["screen.observe"] = window
    async with _polling(session.app):
        task_id = session.start()
        steps = [str(session.view["step"])]
        while session.view["running"]:
            steps.append(str(session.view["step"]))
            await asyncio.sleep(0)
    assert "Pressing a list item" in steps
    log = (session.log_folder / f"{task_id}.jsonl").read_text()
    assert message not in json.dumps([steps, session.view["step"], session.app.strip]) + log


@pytest.mark.asyncio
@pytest.mark.parametrize(("second", "sends"), [
    ("tell Anna in the salary talk", 1), ("tell Anna in the salary talk again", 2)])
async def test_the_same_words_send_the_same_message_once(
        tmp_path: Path, second: str, sends: int) -> None:
    done: Args = {"type": "done", "thought": "t", "summary": "It was sent already.",
                  "went_out": "nothing"}
    session = _Session(tmp_path, *_STEPS, *_STEPS[:3], done, done)
    app = session.app
    async with _polling(app):
        for words in ("tell Anna in the salary talk", second):
            session.start(words)
            await session.ended()
    assert [act["action"] for act in app.of("screen.act")].count("press") == sends
