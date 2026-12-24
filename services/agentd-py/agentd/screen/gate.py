"""The user's side of one driving run: taking over and handing back, and the text on the strip."""
from __future__ import annotations

import asyncio
import logging
from typing import Literal

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.screen.driving import DrivingGate

logger = logging.getLogger(__name__)

# An action can be refused as paused before the app's message about the pause arrives.
PAUSE_NOTICE_SEC = 2.0

PauseReason = Literal["user_input", "secure_input"]
GateState = Literal["running", "paused"]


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

    def show(self, detail: str) -> None:
        if self._is_closed:
            return
        self._was_shown = True
        self._next = {
            "state": "driving", "title": "Crucible is driving", "detail": detail}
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


class ScreenGate(DrivingGate):
    """One per run, so nothing of an earlier run can count for a later one."""

    def __init__(self, requests: HostRequests) -> None:
        self._strip = _Strip(requests)
        self._is_paused = asyncio.Event()
        self._is_free = asyncio.Event()
        self._is_free.set()

    def pause(self, reason: PauseReason) -> None:
        """The user took over."""
        logger.info("[screen] paused: %s", reason)
        self._is_free.clear()
        self._is_paused.set()

    def resume(self) -> None:
        self._is_paused.clear()
        self._is_free.set()

    @property
    def state(self) -> GateState:
        return "paused" if self._is_paused.is_set() else "running"

    def note_step(self, step: str) -> None:
        self._strip.show(step)

    def close(self) -> None:
        """The run is being stopped."""
        self._strip.close()

    def end(self) -> None:
        """The run is over, and has switched driving off."""
        self.close()
        self._strip.hide()

    async def while_paused(self) -> None:
        if not self._is_paused.is_set():
            try:
                async with asyncio.timeout(PAUSE_NOTICE_SEC):
                    await self._is_paused.wait()
            except TimeoutError:
                return  # it was over before we heard of it
        await self._is_free.wait()
