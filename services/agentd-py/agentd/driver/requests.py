"""Requests the god mode driver hands to the desktop app (god mode spec, "The desktop host
carries out the driver's tool calls").

The driver backend belongs to no project and holds no other backend's credentials. Its tools
put a request here; the app, which sees every project, long-polls for requests, carries each
one out against the right project's backend, and answers. Single-process asyncio: every
method that checks and then changes state does so with no await in between."""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

HOST_TIMEOUT_SEC = 90.0
HOST_ATTACHED_WINDOW_SEC = 30.0
MAX_WAIT_SEC = 25.0
_TIMEOUT_ENV = "CRUCIBLE_DRIVER_HOST_TIMEOUT_SEC"
# Answered ids are remembered so a second answer is told apart from an unknown one.
_ANSWERED_LIMIT = 256


class HostRequestError(Exception):
    """The app refused or could not carry out a request. str() is one sentence the driver
    can say to the user."""


class HostTimeout(HostRequestError):
    """No answer came in time. The app may still have carried the request out."""


class UnknownRequest(KeyError):
    """No request with this id is waiting (never existed, timed out, or was cancelled)."""


class AlreadyAnswered(Exception):
    """This request already has its answer; the first one stands."""


@dataclass(frozen=True)
class HostRequest:
    id: str
    op: str
    args: dict[str, object]


def _timeout_from_env() -> float:
    try:
        value = float(os.environ.get(_TIMEOUT_ENV, ""))
    except ValueError:
        return HOST_TIMEOUT_SEC
    return value if value > 0 else HOST_TIMEOUT_SEC


class HostRequests:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 timeout_sec: float | None = None) -> None:
        self._clock = clock
        self.timeout_sec = _timeout_from_env() if timeout_sec is None else timeout_sec
        self._last_poll: float | None = None
        self._unsent: list[HostRequest] = []
        self._waiting: dict[str, asyncio.Future[dict[str, object]]] = {}
        self._answered: dict[str, None] = {}
        self._arrived = asyncio.Event()

    def host_attached(self) -> bool:
        """The app polled recently. It polls continuously while god mode is on, so a gap
        means it is closed or god mode is off."""
        return (self._last_poll is not None
                and self._clock() - self._last_poll <= HOST_ATTACHED_WINDOW_SEC)

    async def call(self, op: str, args: dict[str, object]) -> dict[str, object]:
        """Ask the app to carry out `op` and wait for its answer."""
        if not self.host_attached():
            raise HostRequestError("The desktop app is not connected.")
        request = HostRequest(id=uuid.uuid4().hex, op=op, args=args)
        answer: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
        self._waiting[request.id] = answer
        self._unsent.append(request)
        self._arrived.set()
        try:
            return await asyncio.wait_for(answer, timeout=self.timeout_sec)
        except TimeoutError:
            raise HostTimeout("The desktop app did not answer in time.") from None
        finally:
            # Timeout and cancellation both end here: nothing stays pending.
            self._waiting.pop(request.id, None)
            self._unsent = [r for r in self._unsent if r.id != request.id]

    async def take(self, wait_sec: float) -> list[HostRequest]:
        """Every request not yet handed out; when there is none, wait briefly for one."""
        self._last_poll = self._clock()
        if not self._unsent and wait_sec > 0:
            self._arrived.clear()
            try:
                await asyncio.wait_for(self._arrived.wait(), timeout=min(wait_sec, MAX_WAIT_SEC))
            except TimeoutError:
                pass
            self._last_poll = self._clock()
        handed, self._unsent = self._unsent, []
        return handed

    def give_back(self, taken: list[HostRequest]) -> None:
        """Offer again what a poll took but could not deliver (its client had gone). A
        request that was answered or given up on meanwhile is not offered twice."""
        returned = [r for r in taken if r.id in self._waiting and not self._waiting[r.id].done()]
        if returned:
            self._unsent = returned + self._unsent
            self._arrived.set()

    def answer(self, request_id: str, *, ok: bool, result: dict[str, object] | None = None,
               error: str = "") -> None:
        waiting = self._waiting.get(request_id)
        if waiting is None or waiting.done():
            if request_id in self._answered:
                raise AlreadyAnswered(request_id)
            raise UnknownRequest(request_id)
        self._answered[request_id] = None
        # An app that is answering is connected, even if one request kept it from polling.
        self._last_poll = self._clock()
        while len(self._answered) > _ANSWERED_LIMIT:
            del self._answered[next(iter(self._answered))]
        if ok:
            waiting.set_result(result or {})
        else:
            waiting.set_exception(
                HostRequestError(error.strip() or "The desktop app could not do that."))
