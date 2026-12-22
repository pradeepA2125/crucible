"""The screen operator: a small loop that looks at apps on the user's Mac and answers one
question about them, or highlights where something is. It is read-only.

It sees the screen only through the desktop app, over the driver's screen request lane, and
runs on whatever model the user has configured."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.private_call import error_kinds, private_call
from agentd.providers.availability import find_context_overflow, is_provider_unavailable
from agentd.providers.contracts import ModelJsonTransport
from agentd.providers.plan_access import describe_access_stop, find_access_stop
from agentd.providers.side_calls import record_usage
from agentd.reasoning.react_common import accepts_kwarg, assistant_turn
from agentd.screen.prompts import (
    CLEARED,
    POINTED,
    UNKNOWN_ELEMENT,
    UNREADABLE_REPLY,
    AppList,
    Element,
    Observation,
    ScreenMode,
    build_step_payload,
    one_line,
    render_apps,
    render_observation,
    screen_step_schema,
    screen_system_prompt,
    step_problem,
)
from agentd.trust.config import is_injection_defense_enabled
from agentd.trust.tool_output import frame_tool_output

logger = logging.getLogger(__name__)

CLEAR_TIMEOUT_SEC = 2.0
_MAX_UNUSABLE_REPLIES = 3
_MAX_HOST_ERRORS = 2
_STEP_TEXT_MAX = 80
_HOST_ERROR_MAX = 300
_SUMMARY_MAX = 600  # about 40 seconds of speech
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)]*(?=\s)|[。！？]")

_OUT_OF_STEPS = "I ran out of steps before finishing."
_NO_USABLE_REPLY = "The model kept replying in a way I could not use, so I had to stop."
_PROVIDER_FAILED = "The model provider returned an error, so I had to stop."
STOPPED = "I stopped looking at the screen."
_BAD_ANSWER = "The desktop app sent an answer I could not read."

_Answer = TypeVar("_Answer", bound=BaseModel)


@dataclass(frozen=True)
class ScreenOutcome:
    state: Literal["done", "failed", "stopped"]
    summary: str
    steps: int


class _RunFailed(Exception):
    """The run cannot go on. str() is the sentence the user hears."""


class _UnusableReply(Exception):
    """The model's reply is not a step that can be carried out. str() is the correction."""

    def __init__(self, correction: str, reply: dict[str, object] | None = None) -> None:
        super().__init__(correction)
        self.reply = reply


@dataclass
class _Run:
    goal: str
    utterance: str
    mode: ScreenMode
    on_step: Callable[[str], None]
    system_prompt: str
    history: list[dict[str, object]] = field(default_factory=list)
    elements: dict[str, Element] = field(default_factory=dict)  # the latest observation's
    steps: int = 0
    unusable_replies: int = 0  # in a row
    host_errors: int = 0  # in a row

    def announce(self, text: str) -> None:
        self.on_step(one_line(text, _STEP_TEXT_MAX))

    def record(self, reply: dict[str, object] | None, label: str, result: str) -> None:
        """One step in the controller loop's history shape. Text that was never a step is
        recorded as an empty object, as that loop does."""
        turn: dict[str, object] = {"role": "assistant", "content": "{}"}
        if reply is not None and isinstance(reply.get("type"), str):
            turn = assistant_turn(reply)
        self.history += [turn, {"role": "tool_result", "tool": label, "content": result}]


def _is_unusable_output(exc: Exception) -> bool:
    """The model answered but its reply could not be parsed, as opposed to the provider
    failing. Transports raise both as a RuntimeError; a provider failure carries a status or
    an SDK, HTTP or network error as its cause, a bad reply at most a parse error (a
    ValueError). Only explicit causes count: a parse error is often raised while an earlier,
    already handled failure is still its context."""
    if is_provider_unavailable(exc) or find_context_overflow(exc) is not None:
        return False
    current: BaseException | None = exc
    while current is not None:
        status = getattr(current, "status_code", getattr(current, "status", None))
        if not isinstance(current, RuntimeError | ValueError) or status is not None:
            return False
        current = current.__cause__
    return True


def _untrusted(tool: str, args: dict[str, object], text: str) -> str:
    if not is_injection_defense_enabled():
        return text
    return frame_tool_output(tool, args, text).content


def _spoken(summary: str) -> str:
    """The summary, cut to its limit after a sentence, or after a word when that would drop
    more than half of what fits."""
    text = summary.strip()
    if len(text) <= _SUMMARY_MAX:
        return text
    # One more character, so a sentence that ends exactly at the limit is seen to end.
    ends = [match.end() for match in _SENTENCE_END.finditer(text[:_SUMMARY_MAX + 1])
            if match.end() <= _SUMMARY_MAX]
    if ends and ends[-1] >= _SUMMARY_MAX // 2:
        return text[:ends[-1]]
    kept = text[:_SUMMARY_MAX - 1]
    if not text[_SUMMARY_MAX - 1].isspace():  # the cut falls inside a word
        kept = kept.rsplit(None, 1)[0]
    return kept.rstrip() + "…"


def _usage_callback(transport: ModelJsonTransport) -> dict[str, Any]:
    """Some transports report tokens only through on_usage, and not every one takes it. Ask
    the transport itself: the rate limiter around it accepts any keyword."""
    target = getattr(transport, "wrapped", transport).generate_json
    return {"on_usage": record_usage} if accepts_kwarg(target, "on_usage") else {}


class ScreenOperator:
    def __init__(self, requests: HostRequests, transport: ModelJsonTransport, model: str, *,
                 max_steps: int = 20) -> None:
        self._requests = requests
        self._transport = transport
        self._model = model
        self._max_steps = max_steps

    async def run(self, goal: str, utterance: str, mode: ScreenMode,
                  on_step: Callable[[str], None]) -> ScreenOutcome:
        """Look until the goal is answered. Cancelling the task that runs this ends it with
        a `stopped` outcome instead of raising."""
        run = _Run(
            goal, utterance, mode, on_step,
            system_prompt=screen_system_prompt(mode, framed=is_injection_defense_enabled()))
        try:
            with private_call():  # its requests and replies hold what is on the screen
                summary = await self._work(run)
        except _RunFailed as exc:
            return ScreenOutcome("failed", str(exc), run.steps)
        except asyncio.CancelledError:
            await self._clear_after_stop()
            return ScreenOutcome("stopped", STOPPED, run.steps)
        return ScreenOutcome("done", summary, run.steps)

    async def _work(self, run: _Run) -> str:
        """The summary of a finished run. Every model reply uses a step, usable or not."""
        while run.steps < self._max_steps:
            run.steps += 1
            try:
                reply = await self._next_step(run)
                if reply["type"] == "done":
                    return _spoken(str(reply["summary"]))
                await self._carry_out(run, reply)
            except _UnusableReply as exc:
                run.unusable_replies += 1
                if run.unusable_replies >= _MAX_UNUSABLE_REPLIES:
                    raise _RunFailed(_NO_USABLE_REPLY) from exc
                run.record(exc.reply, "", str(exc))
            else:
                run.unusable_replies = 0
        raise _RunFailed(_OUT_OF_STEPS)

    async def _next_step(self, run: _Run) -> dict[str, object]:
        # The controller's own choice (reasoning/engine.py), read again for every step: a
        # transport drops these flags mid-run when its endpoint can't honour a union. Older
        # transports lack them.
        schema = screen_step_schema(
            run.mode, tight=getattr(self._transport, "supports_oneof_grammar", False),
            anyof=getattr(self._transport, "supports_anyof_grammar", False))
        try:
            reply = await self._transport.generate_json(
                model=self._model, schema_name="screen_step", schema=schema,
                system_instructions=run.system_prompt,
                user_payload=build_step_payload(
                    run.goal, run.utterance, run.mode, run.history,
                    step=run.steps, max_steps=self._max_steps),
                **_usage_callback(self._transport))
        except Exception as exc:
            stop = find_access_stop(exc)
            if stop is not None:
                raise _RunFailed(describe_access_stop(stop)) from exc
            unusable = _is_unusable_output(exc)
            logger.warning("[screen] %s: model=%s mode=%s step=%d/%d error=%s",
                           "unusable reply" if unusable else "provider error",
                           self._model, run.mode, run.steps, self._max_steps, error_kinds(exc))
            if unusable:
                raise _UnusableReply(UNREADABLE_REPLY) from exc
            raise _RunFailed(_PROVIDER_FAILED) from exc
        if not isinstance(reply, dict):  # the protocol promises one; a model reply decides it
            raise _UnusableReply(UNREADABLE_REPLY)
        problem = step_problem(reply, run.mode)
        if problem is not None:
            raise _UnusableReply(problem, reply)
        return reply

    async def _carry_out(self, run: _Run, reply: dict[str, object]) -> None:
        """Do one step and record its result. A refusal is recorded too, and two in a row
        end the run with the app's own sentence."""
        kind = str(reply["type"])
        try:
            if kind == "observe":
                result = await self._observe(run, str(reply.get("app") or "").strip())
            elif kind == "list_apps":
                result = await self._list_apps(run)
            elif kind == "point":
                result = await self._point(run, reply)
            else:
                run.announce("Clearing the highlight")
                await self._requests.call("screen.clear", {})
                result = CLEARED
        except HostRequestError as exc:
            sentence = one_line(str(exc), _HOST_ERROR_MAX)
            run.host_errors += 1
            if run.host_errors >= _MAX_HOST_ERRORS:
                raise _RunFailed(sentence) from exc
            # It can name an app, and an app chooses its own name.
            args = {k: v for k, v in reply.items() if k not in ("type", "thought")}
            result = _untrusted(kind, args, sentence)
        else:
            run.host_errors = 0
        run.record(reply, kind, result)

    async def _observe(self, run: _Run, app: str) -> str:
        run.announce(f"Looking at {app or 'the front app'}")
        args: dict[str, object] = {"app": app} if app else {}
        observation = await self._ask(Observation, "screen.observe", args)
        run.elements = {element.id: element for element in observation.elements}
        return _untrusted("observe", args, render_observation(observation))

    async def _list_apps(self, run: _Run) -> str:
        run.announce("Listing open apps")
        return _untrusted("list_apps", {}, render_apps(
            await self._ask(AppList, "screen.apps", {})))

    async def _point(self, run: _Run, reply: dict[str, object]) -> str:
        element = run.elements.get(str(reply["element_id"]).strip())
        if element is None:
            raise _UnusableReply(UNKNOWN_ELEMENT, reply)
        run.announce(f"Pointing at {element.label or element.role}")
        await self._requests.call(
            "screen.point", {"rect": element.frame, "note": reply["note"]})
        return POINTED

    async def _ask(self, shape: type[_Answer], op: str, args: dict[str, object]) -> _Answer:
        answer = await self._requests.call(op, args)
        try:
            return shape.model_validate(answer)
        except ValidationError as exc:
            # Only where it went wrong: the values are the user's screen.
            logger.warning("[screen] unreadable answer to %s: %s", op,
                           [(error["loc"], error["type"]) for error in exc.errors()[:3]])
            raise HostRequestError(_BAD_ANSWER) from None

    async def _clear_after_stop(self) -> None:
        """A stopped run must not leave its highlight behind, or keep the user waiting."""
        try:
            await asyncio.wait_for(
                self._requests.call("screen.clear", {}), timeout=CLEAR_TIMEOUT_SEC)
        except (TimeoutError, HostRequestError, asyncio.CancelledError) as exc:
            logger.warning("[screen] could not clear the highlight after a stop: %r", exc)
