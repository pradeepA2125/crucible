"""The user's side of one driving run: the approval card and its answer, taking over and handing
back, and what the app's strip says.

A step is approved by `ScreenGate.decide`, or by `let_through` when the user chose not to be asked
and asked for the step themselves. An answer counts once, and only for the card that is open at
that moment. Buying something is approved with a click, never by voice or by that choice."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from typing import Literal

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.screen.cards import ApprovalCard
from agentd.screen.driving import ApprovalGate, Decision
from agentd.screen.run import STOPPED_WHILE_ACTING, RunFailed, RunStopped, raise_if_stopped

logger = logging.getLogger(__name__)

CARD_TIMEOUT_SEC = 900.0
# An action can be refused as paused before the app's message about the pause arrives.
PAUSE_NOTICE_SEC = 2.0
MAX_CHANGE_CHARS = 2_000

CARD_NOT_SHOWN = "I couldn't show you the approval card, so I stopped."
NO_ANSWER = "You didn't answer, so I stopped. Nothing was sent."
NO_ANSWER_THIS_TIME = "You didn't answer, so I stopped. Nothing more was sent."
# Card titles that never quote the screen. The others can: a list row is named by its text.
_FIXED_TITLES = frozenset({"send", "buy", "share"})
_NEUTRAL_TITLE = "Go on with this step?"

PauseReason = Literal["user_input", "secure_input"]
AnsweredBy = Literal["click", "voice"]
GateState = Literal["running", "waiting", "paused"]


class UnknownCard(Exception):
    """No card with this id is open: never shown, already answered, or its run has ended."""


class ClickNeeded(Exception):
    """Only a click approves this card; it stays open."""


class UnusableChange(ValueError):
    """What the user wants changed is empty or too long."""


@dataclass(frozen=True)
class _OpenCard:
    card: ApprovalCard
    answer: asyncio.Future[Decision | None]  # None: nobody answered in time


def _expire(answer: asyncio.Future[Decision | None]) -> None:
    if not answer.done():
        answer.set_result(None)


class _Strip:
    """Keeps the app's strip up to date without holding up the run. A status that is overtaken
    before it went out is skipped, and one that fails is let go: the next one corrects it.

    It never sends "paused". The app shows a pause itself, over whatever is sent here, from the
    moment it happens until Continue; a "paused" of ours could only outlast it."""

    def __init__(self, requests: HostRequests) -> None:
        self._requests = requests
        self._next: dict[str, object] | None = None
        self._sending: asyncio.Task[None] | None = None
        self._was_shown = False
        self._is_closed = False

    def show(self, state: Literal["driving", "waiting"], title: str, detail: str) -> None:
        if self._is_closed:
            return
        self._was_shown = True
        self._next = {"state": state, "title": title, "detail": detail}
        if self._sending is None or self._sending.done():
            self._sending = asyncio.create_task(self._send_latest())

    def close(self) -> None:
        self._is_closed = True
        if self._sending is not None:
            self._sending.cancel()

    def hide(self) -> None:
        """After the run: a status that reached the app after `drive off` would otherwise stay.
        Not awaited, but it is queued before anything the next run sends."""
        self.close()
        if self._was_shown:
            self._sending = asyncio.create_task(
                self._send({"state": "idle", "title": "", "detail": ""}))

    async def _send_latest(self) -> None:
        while self._next is not None:
            status, self._next = self._next, None
            await self._send(status)

    async def _send(self, status: dict[str, object]) -> None:
        try:
            await self._requests.call("screen.status", status)
        except HostRequestError as exc:
            logger.info("[screen] the strip was not updated: %s", type(exc).__name__)


class ScreenGate(ApprovalGate):
    """One per run, so nothing of an earlier run can count for a later one."""

    def __init__(self, requests: HostRequests) -> None:
        self._requests = requests
        self._strip = _Strip(requests)
        self._step = ""
        self._open: _OpenCard | None = None
        self._is_closed = False
        self._has_sent = False  # some approved step of this run was carried out, or may have been
        self._is_paused = asyncio.Event()
        self._is_free = asyncio.Event()
        self._is_free.set()

    # ------------------------------------------------------------ the user

    def decide(self, card_id: str, decision: Decision, by: AnsweredBy = "click") -> None:
        """The user's answer to the open card."""
        if decision.kind == "change" and (
                not decision.text.strip() or len(decision.text) > MAX_CHANGE_CHARS):
            raise UnusableChange(f"a change needs a text of at most {MAX_CHANGE_CHARS} characters")
        waiting = self._open
        if waiting is None or waiting.card.id != card_id or waiting.answer.done():
            raise UnknownCard(card_id)
        if by == "voice" and decision.kind == "approve":
            if waiting.card.needs_click:
                raise ClickNeeded(card_id)
            logger.info("[screen] approved by voice: %s", waiting.card.kind)
        self._open = None
        waiting.answer.set_result(replace(decision, by=by))

    def pause(self, reason: PauseReason) -> None:
        """The user took over. An open card stays as it is; the pause counts after it."""
        logger.info("[screen] paused: %s", reason)
        self._is_free.clear()
        self._is_paused.set()

    def resume(self) -> None:
        self._is_paused.clear()
        self._is_free.set()

    # ------------------------------------------------------------ the task

    @property
    def state(self) -> GateState:
        if self._open is not None:
            return "waiting"
        return "paused" if self._is_paused.is_set() else "running"

    def card_view(self) -> dict[str, object] | None:
        """The open card without anything read from the screen."""
        if self._open is None:
            return None
        card = self._open.card
        title = card.title if card.kind in _FIXED_TITLES else _NEUTRAL_TITLE
        return {"id": card.id, "kind": card.kind, "title": title,
                "needs_click": card.needs_click}

    def note_step(self, step: str) -> None:
        self._step = step
        self._show_driving()

    def note_sent(self) -> None:
        """An approved step was carried out, or may have been."""
        self._has_sent = True

    def close(self) -> None:
        """The run is being stopped: from now on no answer counts."""
        self._is_closed = True
        self._open = None
        self._strip.close()

    def end(self) -> None:
        """The run is over, and has switched driving off."""
        self.close()
        self._strip.hide()

    # ------------------------------------------------------------ the operator

    async def ask(self, card: ApprovalCard) -> Decision:
        await self._requests.call("screen.drive", {"state": "resting"})
        decision = await self._answer_to(card)
        await self._requests.call("screen.card_clear", {})
        # Also when the user has taken over: the app offers Continue only once the helper no
        # longer rests. The next action is then refused as paused.
        await self._requests.call("screen.drive", {"state": "on"})
        self._show_driving()
        return decision

    def let_through(self, card: ApprovalCard) -> Decision:
        if self._is_closed:
            raise RunStopped(STOPPED_WHILE_ACTING)
        if not card.can_go_unasked:
            raise ClickNeeded(card.id)
        logger.info("[screen] approved by the setting: %s", card.kind)
        return Decision("approve", by="setting")

    async def while_paused(self) -> None:
        if not self._is_paused.is_set():
            try:
                async with asyncio.timeout(PAUSE_NOTICE_SEC):
                    await self._is_paused.wait()
            except TimeoutError:
                return  # it was over before we heard of it
        await self._is_free.wait()

    # ------------------------------------------------------------ inside

    async def _answer_to(self, card: ApprovalCard) -> Decision:
        """Show the card and wait. However this ends, also when it is cancelled, the card is
        closed at once, so a late answer finds none."""
        if self._is_closed:
            raise RunStopped(STOPPED_WHILE_ACTING)
        loop = asyncio.get_running_loop()
        # Open before it is sent: the user's answer can overtake the app's own.
        waiting = self._open = _OpenCard(card, loop.create_future())
        try:
            await self._show(card)
            expiry = loop.call_later(CARD_TIMEOUT_SEC, _expire, waiting.answer)
            try:
                decision = await waiting.answer
            finally:
                expiry.cancel()
        finally:
            self._open = None
        if decision is None:
            # Failed, not stopped: a stop by the user is silent, and this must be heard.
            raise RunFailed(NO_ANSWER_THIS_TIME if self._has_sent else NO_ANSWER)
        return decision

    async def _show(self, card: ApprovalCard) -> None:
        what = "this message" if card.kind == "send" else "this step"
        self._strip.show("waiting", "Waiting for you", f"Approve or change {what}")
        try:
            await self._requests.call("screen.card", {"card": card.to_payload()})
        except HostRequestError as exc:
            raise_if_stopped(exc)
            raise RunFailed(CARD_NOT_SHOWN) from exc

    def _show_driving(self) -> None:
        self._strip.show("driving", "Crucible is driving", self._step)
