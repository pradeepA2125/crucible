"""The screen operator: a small loop that looks at apps on the user's Mac and answers one
question about them, highlights where something is, or, in drive mode, does something in them.

It reaches the screen only through the desktop app, over the driver's screen request lane, and
runs on whatever model the user has configured. What drive mode does to an app is in
`driving.py`."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

from agentd.chat.driven import framed_reading
from agentd.driver.requests import HostRequestError, HostRequests
from agentd.private_call import error_kinds, private_call
from agentd.providers.availability import find_context_overflow, is_provider_unavailable
from agentd.providers.contracts import ModelJsonTransport
from agentd.providers.plan_access import describe_access_stop, find_access_stop
from agentd.providers.side_calls import record_usage
from agentd.reasoning.react_common import accepts_kwarg
from agentd.screen.asked_for import was_asked_for
from agentd.screen.driving import ApprovalGate, Driver, note_deliveries
from agentd.screen.names import name_or_kind
from agentd.screen.pictures import Picture, Pictures
from agentd.screen.prompts import (
    ACTING_STEPS,
    CLEARED,
    MAX_TOTAL_WAIT_SEC,
    POINTED,
    UNKNOWN_ELEMENT,
    UNREADABLE_REPLY,
    AppList,
    Observation,
    ScreenMode,
    ScreenView,
    build_step_payload,
    render_apps,
    render_observation,
    render_screen,
    screen_step_schema,
    screen_system_prompt,
    step_problem,
)
from agentd.screen.reading import element_by_id
from agentd.screen.run import (
    STOPPED_WHILE_ACTING,
    ActionRecord,
    RunFailed,
    RunStopped,
    ScreenRun,
    StepsSoFar,
    UnusableReply,
    ask,
    is_changed,
    look_at,
    untrusted,
)
from agentd.screen.summary import (
    CLAIM_CORRECTION,
    ended_summary,
    finished_summary,
    is_unbacked_claim,
    spoken,
    with_reason,
)
from agentd.trust.config import is_injection_defense_enabled

logger = logging.getLogger(__name__)

CLEAR_TIMEOUT_SEC = 2.0
WAIT_LOOK_SEC = 1.0  # while waiting, a look this often
_MAX_UNUSABLE_REPLIES = 3
_MAX_STEPS: dict[ScreenMode, int] = {"read": 20, "guide": 20, "drive": 40}

_OUT_OF_STEPS = "I ran out of steps before finishing."
_NO_USABLE_REPLY = "The model kept replying in a way I could not use, so I had to stop."
_PROVIDER_FAILED = "The model provider returned an error, so I had to stop."
_BLIND = "The model in use can't look at pictures."
_NO_TIME_LEFT = (
    "There is no waiting time left. If the app is ready now, go on. If it still isn't, finish with "
    "done and say that it wasn't ready.")
STOPPED = "I stopped looking at the screen."


@dataclass(frozen=True)
class ScreenOutcome:
    state: Literal["done", "failed", "stopped"]
    summary: str
    steps: int


# A transport's own words about the shape of a reply, never the reply itself.
_SCHEMA_PROBLEM = re.compile(r"does not match the requested schema: ([^\n]{1,240})")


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


def _usage_callback(transport: ModelJsonTransport) -> dict[str, Any]:
    """Some transports report tokens only through on_usage, and not every one takes it. Ask
    the transport itself: the rate limiter around it accepts any keyword."""
    target = getattr(transport, "wrapped", transport).generate_json
    return {"on_usage": record_usage} if accepts_kwarg(target, "on_usage") else {}


def _seen(picture: Picture | None, screens: Sequence[str]) -> dict[str, Any]:
    images = list(screens) or ([picture.data_url] if picture else [])
    return {"image_attachments": images} if images else {}


class ScreenOperator:
    def __init__(self, requests: HostRequests, transport: ModelJsonTransport, model: str, *,
                 max_steps: int | None = None, gate: ApprovalGate | None = None,
                 on_action: Callable[[ActionRecord], None] | None = None) -> None:
        """`gate` is needed to drive. `on_action` hears of every acting step as it ends."""
        self._requests = requests
        self._transport = transport
        self._model = model
        self._max_steps = max_steps
        self._pictures = Pictures(requests, transport, model)
        self._driver = Driver(
            requests, gate, partial(was_asked_for, transport, model), on_action,
        ) if gate is not None else None

    async def run(self, goal: str, utterance: str, mode: ScreenMode,
                  on_step: Callable[[str], None], *, marked: bool = False,
                  so_far: StepsSoFar | None = None,
                  earlier_words: Sequence[str] = ()) -> ScreenOutcome:
        """Go on until the goal is met. Cancelling the task that runs this ends it with a
        `stopped` outcome instead of raising.

        `marked`: whoever wrote the goal had read other conversations or the screen before, so
        it is given as a reading, and only the utterance is an instruction.

        `so_far`: what was decided about earlier steps for the same words. This run adds to it.

        `earlier_words`: what the user said before the utterance. Only the model that chooses the
        steps gets them; what checks a step goes by the utterance alone."""
        run = ScreenRun(
            framed_reading(goal) if marked else goal, utterance, mode, on_step,
            system_prompt=screen_system_prompt(
                mode, framed=marked or is_injection_defense_enabled(), marked=marked),
            is_goal_marked=marked, earlier_words=tuple(earlier_words),
            so_far=so_far or StepsSoFar())
        with private_call():  # its requests and replies hold what is on the screen
            if mode == "drive":
                return await self._drive(run)
            return await self._look(run)

    async def _look(self, run: ScreenRun) -> ScreenOutcome:
        try:
            summary = await self._work(run)
        except RunFailed as exc:
            return ScreenOutcome("failed", str(exc), run.steps)
        except RunStopped as exc:
            return ScreenOutcome("stopped", str(exc), run.steps)
        except asyncio.CancelledError:
            await self._clear_after_stop()
            return ScreenOutcome("stopped", STOPPED, run.steps)
        return ScreenOutcome("done", spoken(summary), run.steps)

    async def _drive(self, run: ScreenRun) -> ScreenOutcome:
        if self._driver is None:
            raise ValueError("driving needs an approval gate")
        state: Literal["failed", "stopped"]
        try:
            await self._driver.switch_on()
            summary = await self._work(run)
        except RunFailed as exc:
            state, sentence = "failed", str(exc)
        except RunStopped as exc:
            state, sentence = "stopped", str(exc)
        except asyncio.CancelledError:
            state, sentence = "stopped", STOPPED_WHILE_ACTING
        else:
            note_deliveries(run)
            return ScreenOutcome("done", finished_summary(
                with_reason(summary, run.why_stuck), run.actions, drafted_at=run.drafted_at,
                addresses_opened=run.addresses_opened,
                is_draft_untouched=run.is_draft_untouched,
                shown_as_sent=run.shown_as_sent), run.steps)
        finally:
            await self._driver.switch_off()
        return ScreenOutcome(state, ended_summary(
            sentence, run.actions, drafted_at=run.drafted_at,
            addresses_opened=run.addresses_opened, shown_as_sent=run.shown_as_sent), run.steps)

    def _steps_allowed(self, run: ScreenRun) -> int:
        return _MAX_STEPS[run.mode] if self._max_steps is None else self._max_steps

    async def _work(self, run: ScreenRun) -> str:
        """The summary of a finished run. Every model reply uses a step, usable or not."""
        while run.steps < self._steps_allowed(run):
            run.steps += 1
            try:
                reply = await self._next_step(run)
                if reply["type"] != "done":
                    await self._carry_out(run, reply)
                elif self._is_accepted(run, reply):
                    return str(reply["summary"])
            except UnusableReply as exc:
                run.unusable_replies += 1
                if run.unusable_replies >= _MAX_UNUSABLE_REPLIES:
                    raise RunFailed(_NO_USABLE_REPLY) from exc
                run.record(exc.reply, "", str(exc))
            else:
                run.unusable_replies = 0
        raise RunFailed(_OUT_OF_STEPS)

    def _is_accepted(self, run: ScreenRun, reply: dict[str, object]) -> bool:
        """A summary that claims something no step did is sent back once: the model may
        have forgotten to do it. After that the claim is left out (`finished_summary`)."""
        if (run.mode != "drive" or run.was_claim_corrected
                or run.steps >= self._steps_allowed(run)
                or not is_unbacked_claim(
                    str(reply["summary"]), run.actions, drafted_at=run.drafted_at,
                    addresses_opened=run.addresses_opened,
                    shown_as_sent=run.shown_as_sent)):
            return True
        run.was_claim_corrected = True
        run.record(reply, "done", CLAIM_CORRECTION)
        return False

    async def _next_step(self, run: ScreenRun) -> dict[str, object]:
        # The controller's own choice (reasoning/engine.py), read again for every step: a
        # transport drops these flags mid-run when its endpoint can't honour a union. Older
        # transports lack them.
        screens, run.screen_pictures = run.screen_pictures, []
        picture = run.picture = None if screens else await self._pictures.of_latest_look(run)
        schema = screen_step_schema(
            run.mode, has_picture=picture is not None,
            tight=getattr(self._transport, "supports_oneof_grammar", False),
            anyof=getattr(self._transport, "supports_anyof_grammar", False))
        try:
            reply = await self._transport.generate_json(
                model=self._model, schema_name="screen_step", schema=schema,
                system_instructions=run.system_prompt,
                user_payload=build_step_payload(
                    run.goal, run.utterance, run.mode, run.history,
                    step=run.steps, max_steps=self._steps_allowed(run),
                    user_changes=run.user_changes, earlier_words=run.earlier_words,
                    picture_size=(picture.width, picture.height) if picture else None,
                    shows_screen=bool(screens)),
                **_seen(picture, screens),
                **_usage_callback(self._transport))
        except Exception as exc:
            stop = find_access_stop(exc)
            if stop is not None:
                raise RunFailed(describe_access_stop(stop)) from exc
            unusable = _is_unusable_output(exc)
            problem = _SCHEMA_PROBLEM.search(str(exc)) if unusable else None
            logger.warning("[screen] %s: model=%s mode=%s step=%d/%d error=%s",
                           "unusable reply" if unusable else "provider error",
                           self._model, run.mode, run.steps, self._steps_allowed(run),
                           problem.group(1) if problem else error_kinds(exc))
            has_images = picture is not None or bool(screens)
            if has_images and not unusable and not is_provider_unavailable(exc):
                # The endpoint may not take pictures after all: once more without.
                run.has_no_pictures = True
                return await self._next_step(run)
            if unusable:
                raise UnusableReply(f"{UNREADABLE_REPLY} The problem: {problem.group(1)}"
                                    if problem else UNREADABLE_REPLY) from exc
            raise RunFailed(_PROVIDER_FAILED) from exc
        if not isinstance(reply, dict):  # the protocol promises one; a model reply decides it
            raise UnusableReply(UNREADABLE_REPLY)
        correction = step_problem(reply, run.mode, has_picture=picture is not None)
        if correction is not None:
            raise UnusableReply(correction, reply)
        return reply

    async def _carry_out(self, run: ScreenRun, reply: dict[str, object]) -> None:
        if reply["type"] in ACTING_STEPS and self._driver is not None:
            await self._driver.carry_out(run, reply)
        else:
            await self._look_step(run, reply)

    async def _look_step(self, run: ScreenRun, reply: dict[str, object]) -> None:
        """Do one step that changes nothing and record its result. A refusal is recorded too,
        and two in a row end the run with the app's own sentence."""
        kind = str(reply["type"])
        listing = ""
        try:
            if kind == "observe":
                result = await self._observe(run, str(reply.get("app") or "").strip())
            elif kind == "wait":
                result = await self._wait(run, reply)
            elif kind == "see_screen":
                result = await self._see_screen(run)
            elif kind == "list_apps":
                result = await self._list_apps(run)
            elif kind == "point":
                result = await self._point(run, reply)
            else:
                run.announce("Clearing the highlight")
                await self._requests.call("screen.clear", {})
                result = CLEARED
        except HostRequestError as exc:
            # It can name an app, and an app chooses its own name.
            args = {k: v for k, v in reply.items() if k not in ("type", "thought")}
            result = untrusted(kind, args, run.host_failed(exc))
        else:
            run.host_errors = 0
            if run.mode == "drive" and kind in ("observe", "wait"):
                is_out_of_time = kind == "wait" and run.waited >= MAX_TOTAL_WAIT_SEC
                result, listing = _NO_TIME_LEFT if is_out_of_time else "", result
        run.record(reply, kind, result, listing)

    async def _observe(self, run: ScreenRun, app: str) -> str:
        run.announce(f"Looking at {app or 'the front app'}")
        return await self._listing(run, app)

    async def _wait(self, run: ScreenRun, reply: dict[str, object]) -> str:
        app = run.look.app if run.look is not None else None
        run.announce(f"Waiting for {app.name if app else 'the app'}")
        name = (app.bundle_id or app.name) if app else ""
        before, look = run.look, None
        left = min(float(str(reply["seconds"])), MAX_TOTAL_WAIT_SEC - run.waited)
        while left > 0:
            pause = min(WAIT_LOOK_SEC, left)
            await asyncio.sleep(pause)
            run.waited += pause
            left -= pause
            look = await look_at(self._requests, name)
            if before is None or is_changed(before, look):
                break
        return self._listed(run, look or await look_at(self._requests, name), name)

    async def _listing(self, run: ScreenRun, app: str) -> str:
        return self._listed(run, await look_at(self._requests, app), app)

    @staticmethod
    def _listed(run: ScreenRun, look: Observation, app: str) -> str:
        run.saw(look)
        return untrusted("observe", {"app": app} if app else {},
                         render_observation(look, for_acting=run.mode == "drive"))

    async def _see_screen(self, run: ScreenRun) -> str:
        run.announce("Looking at the screen")
        view = await ask(self._requests, ScreenView, "screen.view", {})
        if view.pictures and not await self._pictures.can_see():
            view = view.model_copy(update={"pictures": [], "problem": _BLIND})
        run.screen_pictures = [
            f"data:image/png;base64,{picture.png}" for picture in view.pictures]
        return untrusted("see_screen", {}, render_screen(view))

    async def _list_apps(self, run: ScreenRun) -> str:
        run.announce("Listing open apps")
        return untrusted("list_apps", {}, render_apps(
            await ask(self._requests, AppList, "screen.apps", {})))

    async def _point(self, run: ScreenRun, reply: dict[str, object]) -> str:
        element = (element_by_id(run.look, str(reply["element_id"]).strip())
                   if run.look is not None else None)
        if element is None:
            raise UnusableReply(UNKNOWN_ELEMENT, reply)
        run.announce(f"Pointing at {name_or_kind(element.label or '', element.role)}")
        await self._requests.call(
            "screen.point", {"rect": element.frame, "note": reply["note"]})
        return POINTED

    async def _clear_after_stop(self) -> None:
        """A stopped run must not leave its highlight behind, or keep the user waiting."""
        try:
            await asyncio.wait_for(
                self._requests.call("screen.clear", {}), timeout=CLEAR_TIMEOUT_SEC)
        except (TimeoutError, HostRequestError, asyncio.CancelledError) as exc:
            logger.warning("[screen] could not clear the highlight after a stop: %r", exc)
