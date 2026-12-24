"""Screen tasks: one run of the screen operator at a time, on its own asyncio task, so the
driver's turn that asked for it ends while it is still looking.

There is one screen, so there is one running task in the whole backend, whichever
conversation started it. Its summary is text derived from the screen: untrusted. The message
appended to the transcript is for the user to read (see `is_screen_message`); a model gets
the summary only through the driver's `screen_result` tool, framed."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Literal

from agentd.chat.models import SCREEN_MARKER, ChatMessage
from agentd.chat.storage import ChatThreadStore
from agentd.driver.requests import HostRequests
from agentd.providers.usage import METER, USAGE_OWNER
from agentd.screen.action_log import ActionLog
from agentd.screen.driving import ApprovalGate, Decision
from agentd.screen.gate import AnsweredBy, PauseReason, ScreenGate, UnknownCard
from agentd.screen.operator import STOPPED, ScreenOperator, ScreenOutcome
from agentd.screen.prompts import ScreenMode
from agentd.screen.run import STOPPED_WHILE_ACTING, ActionRecord, StepsSoFar
from agentd.screen.summary import ended_summary, sent_steps

logger = logging.getLogger(__name__)

_FAILED_LOOKING = "Something went wrong while I was looking at the screen."
_FAILED_DRIVING = "Something went wrong while I was working in your apps."

# Builds the operator for one task. The gate is there only when the task drives.
OperatorFactory = Callable[
    [ApprovalGate | None, Callable[[ActionRecord], None]], ScreenOperator]


class ScreenBusy(Exception):
    """A screen task is already running. str() is its goal."""


class ScreenClosed(Exception):
    """God mode was closed, so nothing may look at the screen until the user speaks."""


@dataclass
class _ScreenTask:
    id: str
    thread_id: str
    goal: str
    mode: ScreenMode
    gate: ScreenGate | None  # only while driving; kept after the task ends
    marked: bool = False  # the goal can carry text from other chats or the screen
    state: Literal["running", "done", "failed", "stopped"] = "running"
    step: str = ""
    summary: str = ""
    actions: list[ActionRecord] = field(default_factory=list)
    started: float = field(default_factory=lambda: time.monotonic())

    def note_step(self, text: str) -> None:
        self.step = text
        if self.gate is not None:
            self.gate.note_step(text)

    def view(self) -> dict[str, object]:
        """For /live. `running` is true in every state in which the task has not ended. The goal
        of a driving task can hold the message to write, so it is left out."""
        running, state, card = self.state == "running", str(self.state), None
        if running and self.gate is not None:
            state, card = self.gate.state, self.gate.card_view()
        return {"id": self.id, "goal": self.goal if self.gate is None else None,
                "mode": self.mode, "state": state, "running": running,
                "step": self.step, "summary": self.summary, "card": card}


def _usage_owner(thread_id: str) -> str:
    return f"screen:{thread_id}"


async def _look(operator: ScreenOperator, task: _ScreenTask, utterance: str,
                so_far: StepsSoFar, earlier_words: Sequence[str]) -> ScreenOutcome:
    # Local to this asyncio task: the driver's turn keeps its own owner, and with it its own
    # counts and prompt-cache stream.
    USAGE_OWNER.set(_usage_owner(task.thread_id))
    if task.gate is not None:
        task.gate.note_step("")  # the strip is there while the model thinks about its first step
    return await operator.run(
        task.goal, utterance, task.mode, task.note_step, marked=task.marked,
        so_far=so_far, earlier_words=earlier_words)


def _outcome(task: _ScreenTask, ended: asyncio.Task[ScreenOutcome]) -> ScreenOutcome:
    drives = task.gate is not None
    if ended.cancelled():  # before its first step: the operator never got to say so
        return ScreenOutcome("stopped", STOPPED_WHILE_ACTING if drives else STOPPED, 0)
    error = ended.exception()
    if error is not None:
        # The type only: a message can quote text from the user's screen.
        logger.error("[screen] task %s failed: %s", task.id, type(error).__name__)
        return ScreenOutcome("failed", ended_summary(
            _FAILED_DRIVING if drives else _FAILED_LOOKING, task.actions), 0)
    return ended.result()


class ScreenTasks:
    def __init__(self, operator: OperatorFactory, store: ChatThreadStore,
                 requests: HostRequests, log: ActionLog) -> None:
        self._operator = operator
        self._store = store
        self._requests = requests
        self._log = log
        # The running task; holding the asyncio task keeps it from being collected.
        self._running: tuple[_ScreenTask, asyncio.Task[ScreenOutcome]] | None = None
        self._closed = False
        self._latest: dict[str, _ScreenTask] = {}  # by thread, kept after the task ends
        self._results: dict[str, str] = {}
        # The latest thread and words, with what was decided about the steps for them. In memory
        # only: the cards hold text from the screen.
        self._so_far: tuple[tuple[str, str], StepsSoFar] = (("", ""), StepsSoFar())

    def start(self, thread_id: str, goal: str, utterance: str, mode: ScreenMode, *,
              marked: bool = False, earlier_words: Sequence[str] = ()) -> str:
        """Start looking and return the task's id. Sync: nothing can start between the
        check and the start. `marked` and `earlier_words` are as for `ScreenOperator.run`."""
        if self._closed:
            raise ScreenClosed
        if self._running is not None:
            raise ScreenBusy(self._running[0].goal)
        gate = ScreenGate(self._requests) if mode == "drive" else None
        task = _ScreenTask(f"scr-{uuid.uuid4().hex[:8]}", thread_id, goal, mode, gate, marked)
        operator = self._operator(gate, partial(self._note_action, task))
        # By the newest words only: what was said before doesn't make them a new request.
        if self._so_far[0] != (thread_id, utterance):
            self._so_far = ((thread_id, utterance), StepsSoFar())
        running = asyncio.create_task(_look(
            operator, task, utterance, self._so_far[1], earlier_words))
        self._running = (task, running)
        self._latest[thread_id] = task
        # A callback, not code in the coroutine: a task cancelled before its first step
        # never enters its coroutine, and this still runs.
        running.add_done_callback(partial(self._finish, task))
        return task.id

    async def stop(self, asked_from: str) -> bool:
        """Stop the running task; False when there was none to stop. It is stopped whichever
        conversation started it: after a reset, the user asks from a new one. `asked_from` (a
        thread, or the app itself) is only for the log."""
        if self._running is None:
            return False
        task, running = self._running
        logger.info("[screen] stopping task %s of %s, asked from %s",
                    task.id, task.thread_id, asked_from)
        if task.gate is not None:
            task.gate.close()  # first, so an approval that arrives now is refused
        running.cancel()
        await asyncio.wait({running})
        return task.state == "stopped"  # it may have ended by itself just before

    def decide(self, card_id: str, decision: Decision, by: AnsweredBy = "click") -> None:
        """The user's answer to the open card; UnknownCard when it isn't open (any more),
        ClickNeeded when a voice can't approve it."""
        gate = self._running_gate()
        if gate is None:
            raise UnknownCard(card_id)
        gate.decide(card_id, decision, by)

    def pause(self, reason: PauseReason) -> None:
        """The user took over. Nothing happens when no task drives."""
        gate = self._running_gate()
        if gate is not None:
            gate.pause(reason)

    def resume(self) -> None:
        gate = self._running_gate()
        if gate is not None:
            gate.resume()

    def _running_gate(self) -> ScreenGate | None:
        return self._running[0].gate if self._running is not None else None

    async def close(self, asked_from: str) -> bool:
        """The user left god mode: stop looking, and start nothing until `reopen`, since a
        turn still running could otherwise look again. Returns as `stop` does."""
        self._closed = True  # before the await, so nothing starts while the task unwinds
        return await self.stop(asked_from)

    def reopen(self) -> None:
        """The user sent the driver a message, so looking is theirs to ask for again."""
        self._closed = False

    async def shutdown(self) -> None:
        if self._running is not None:
            await self.stop(self._running[0].thread_id)

    def running_seconds(self) -> int | None:
        """How long the running task has been looking, whichever conversation started it."""
        if self._running is None:
            return None
        return int(time.monotonic() - self._running[0].started)

    def view(self, thread_id: str) -> dict[str, object] | None:
        """The thread's latest task, running or ended."""
        task = self._latest.get(thread_id)
        return task.view() if task is not None else None

    def result(self, thread_id: str) -> str | None:
        """The summary of the thread's last ended task."""
        return self._results.get(thread_id)

    def _note_action(self, task: _ScreenTask, record: ActionRecord) -> None:
        task.actions.append(record)
        if task.gate is not None and sent_steps([record]):
            task.gate.note_sent()
        self._log.append(task.thread_id, task.id, record)

    def _finish(self, task: _ScreenTask, ended: asyncio.Task[ScreenOutcome]) -> None:
        outcome = _outcome(task, ended)
        self._running = None
        if task.gate is not None:
            task.gate.end()
            task.step = ""  # it says what was done in the user's apps
        task.state, task.summary = outcome.state, outcome.summary
        self._results[task.thread_id] = outcome.summary
        try:
            self._store.add_thread_usage(
                task.thread_id, METER.take(_usage_owner(task.thread_id)))
            self._store.append_message(task.thread_id, ChatMessage(
                role="agent", content=f"{SCREEN_MARKER}{outcome.summary}",
                metadata={"screen_task": task.id, "state": outcome.state}))
        except Exception as exc:  # noqa: BLE001 — the task has ended; only its record is lost
            logger.error("[screen] could not save the result of task %s: %s",
                         task.id, type(exc).__name__)
