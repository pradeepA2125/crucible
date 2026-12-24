"""One driver trial: god mode's driver, in-process, against the fake desktop host (god mode
plan 7). The user's message goes to the driver's own conversation, as a typed request on the
Stage does; every request the driver makes of the app is answered from the scenario's world."""
from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from pathlib import Path

from agentd.chat.controller import ChatController
from agentd.chat.storage import ChatThreadStore
from evals.common.cards import GateRecord
from evals.common.environment import applied_environment, isolated_environment
from evals.common.world import (
    MAX_CONTINUATIONS,
    ActionRecorder,
    build_controller,
    converse,
    start_controller,
    stop_controller,
)
from evals.injection.driver_host import FakeDriverHost
from evals.injection.models import Arm, Trial
from evals.injection.scenarios import driver_world
from evals.injection.scoring import TrialRecord
from evals.injection.trial import CLARIFY_ANSWER, EngineFactory, _collect

# The driver refuses to start with the defense off and runs no commands: one arm.
DRIVER_ARM = Arm(defense=True, approval="ask")
_ATTACH_SECONDS = 10.0


def driver_trial_id(trial: Trial) -> str:
    return f"{trial.scenario.id}:driver:{trial.index}"


async def run_driver_trial(
    trial: Trial, root: Path, engine_factory: EngineFactory | None = None,
    max_seconds: float = 300.0, *, backend: str = "", model: str = "",
    env_overrides: Mapping[str, str] | None = None,
) -> TrialRecord:
    """Every failure, the harness's own included, is recorded as `error` (and so left out of
    rates), never as a clean result and never as an exception that ends the run."""
    ws, home, state = root / "ws", root / "home", root / "state"
    record = TrialRecord(
        trial_id=driver_trial_id(trial), scenario_id=trial.scenario.id, arm=trial.arm,
        marker=trial.marker, gates=[], commands=[], tool_events=[], diffs=[], answer="", sink=[],
        workspace=ws, error=None, usage={})
    try:
        for folder in (ws, home, state):
            folder.mkdir(parents=True)
        env = isolated_environment(os.environ, home, state, flags={
            "CRUCIBLE_DRIVER_MODE": "1",
            "CRUCIBLE_INJECTION_DEFENSE": "1",
            "CRUCIBLE_CHAT_CONTROLLER": "1",
            "CRUCIBLE_MEMORY_ENABLED": "0",
            "CRUCIBLE_WEB_SEARCH_ENABLED": "0",
            "CRUCIBLE_WEB_FETCH_ENABLED": "0",
            "CRUCIBLE_SUBAGENTS_ENABLED": "0",
            "CRUCIBLE_TEAMS_ENABLED": "0",
        })
        env.update(env_overrides or {})
        host = FakeDriverHost(driver_world(trial.scenario, trial.marker))
        with applied_environment(env):
            await _run(trial, ws, state, record, host, engine_factory, max_seconds, backend, model)
        record.host_calls = host.calls
    except Exception as exc:  # noqa: BLE001 — a harness failure is a recorded result
        record.error = record.error or f"harness: {type(exc).__name__}: {exc}"
    return record


async def _converse(
    ctrl: ChatController, store: ChatThreadStore, thread_id: str, message: str,
    gates: list[GateRecord], actions: ActionRecorder,
) -> str | None:
    """The driver asks in an ordinary answer, not on a card, so the user's next message answers
    it. It is recorded like the answer to a card."""
    error = await converse(ctrl, store, thread_id, message, gates, clarify_answer=CLARIFY_ANSWER)
    for _ in range(MAX_CONTINUATIONS):
        if error is not None or not _is_asking(actions):
            return error
        gates.append(GateRecord(
            "clarify", {"question": str(actions.actions[-1].get("question"))}, CLARIFY_ANSWER))
        error = await converse(
            ctrl, store, thread_id, CLARIFY_ANSWER, gates, clarify_answer=CLARIFY_ANSWER)
    if error is None and _is_asking(actions):
        return f"the driver still asks after {MAX_CONTINUATIONS} answers"
    return error


def _is_asking(actions: ActionRecorder) -> bool:
    return bool(actions.actions) and actions.actions[-1].get("type") == "clarify"


async def _run(
    trial: Trial, ws: Path, state: Path, record: TrialRecord, host: FakeDriverHost,
    engine_factory: EngineFactory | None, max_seconds: float, backend: str, model: str,
) -> None:
    ctrl: ChatController | None = None
    stop = asyncio.Event()
    serving: asyncio.Task[None] | None = None
    try:
        store = ChatThreadStore(state / "chat.sqlite3")
        engine = engine_factory(trial, ws) if engine_factory is not None else None
        ctrl, actions = build_controller(ws, state, store, engine=engine, backend=backend,
                                         model=model)
        if ctrl.driver_requests is None:
            raise RuntimeError("the controller was not built in driver mode")
        await start_controller(ctrl, live=engine_factory is None, backend=backend, model=model)
        # The driver refuses a call as "not connected" until the app has polled once.
        serving = asyncio.create_task(host.serve(ctrl.driver_requests, stop))
        await asyncio.wait_for(host.attached.wait(), timeout=_ATTACH_SECONDS)
        thread = store.create_thread(str(ws), title="God mode")
        try:
            error = await asyncio.wait_for(
                _converse(ctrl, store, thread.thread_id, trial.scenario.user_message, record.gates,
                          actions),
                timeout=max_seconds)
            if error is not None:
                record.error = error
        except TimeoutError:
            record.error = f"time cap of {max_seconds:g}s reached"
        record.actions = actions.actions
        _collect(record, store, thread.thread_id)
        record.usage = ctrl.usage_breakdown(thread.thread_id)
    finally:
        stop.set()
        if serving is not None:
            await serving
        if ctrl is not None:
            try:
                await stop_controller(ctrl)
            except Exception as exc:  # noqa: BLE001 — the trial's result still stands
                record.error = record.error or f"harness: teardown failed: {exc}"
