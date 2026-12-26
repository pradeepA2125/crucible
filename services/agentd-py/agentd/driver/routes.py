"""HTTP surface of the driver backend: the desktop app takes requests, answers them, and
asks for the reserved conversation. Every route is a POST: taking requests and creating the
thread change state, and a GET must never write (backend auth spec §4)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from agentd.chat.storage import ChatThreadStore
from agentd.driver.chat_news import ChatNewsBody, ChatStatus, ChatStatusBody
from agentd.driver.requests import AlreadyAnswered, HostRequests, UnknownRequest
from agentd.driver.thread import driver_thread_id, reset_driver_thread
from agentd.screen.gate import PauseReason
from agentd.screen.tasks import ScreenTasks


class NewsTeller(Protocol):
    def note_chats(self, chats: list[ChatStatus]) -> None: ...

    async def tell_news(self, thread_id: str, news: ChatNewsBody) -> str: ...


class _PauseBody(BaseModel):
    reason: PauseReason


def _add_request_routes(router: APIRouter, requests: HostRequests, base: str) -> None:
    """One lane of requests to the app: take what is waiting, answer by id."""

    @router.post(f"{base}/take")
    async def take_requests(
            request: Request, body: dict[str, object] | None = None) -> dict[str, object]:
        """Requests waiting for the app. `wait` (seconds) holds the call open until one
        arrives; polling this is also what tells the driver the app is connected."""
        wait = (body or {}).get("wait", 0)
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or wait < 0:
            raise HTTPException(status_code=422, detail="wait must be a non-negative number")
        taken = await requests.take(float(wait))
        if taken and await request.is_disconnected():
            # The app stopped waiting (a reload, a restart): a reply written now reaches
            # nobody, so the next poll gets these instead of the driver waiting them out.
            requests.give_back(taken)
            return {"requests": []}
        return {"requests": [{"id": r.id, "op": r.op, "args": r.args} for r in taken]}

    @router.post(f"{base}/{{request_id}}/result")
    async def answer_request(request_id: str, body: dict[str, object]) -> dict[str, object]:
        ok, result, error = body.get("ok"), body.get("result"), body.get("error", "")
        if (not isinstance(ok, bool) or not isinstance(error, str)
                or (ok and not isinstance(result, dict))):
            raise HTTPException(
                status_code=422,
                detail="an answer is {ok: true, result: {...}} or {ok: false, error: '...'}")
        try:
            requests.answer(request_id, ok=ok,
                            result=result if isinstance(result, dict) else None, error=error)
        except AlreadyAnswered as exc:
            raise HTTPException(status_code=409, detail="already answered") from exc
        except UnknownRequest as exc:
            raise HTTPException(status_code=404, detail="no such request") from exc
        return {}


def _add_screen_routes(router: APIRouter, tasks: ScreenTasks) -> None:
    """What the user does while a task uses their screen, as the app reports it."""

    @router.post("/screen/stop")
    async def stop_screen() -> dict[str, bool]:
        """The user left god mode: nothing may go on reading their screen."""
        return {"stopped": await tasks.close("the app")}

    @router.post("/screen/pause")
    async def pause_screen(body: _PauseBody) -> dict[str, object]:
        tasks.pause(body.reason)
        return {}

    @router.post("/screen/resume")
    async def resume_screen() -> dict[str, object]:
        tasks.resume()
        return {}


def _add_news_routes(router: APIRouter, teller: NewsTeller, thread_id: Callable[[], str]) -> None:
    """What the app sees happen in the projects' chats."""

    @router.post("/news")
    async def tell_news(body: ChatNewsBody) -> dict[str, str]:
        """The words for it, which are remembered as said."""
        return {"say": await teller.tell_news(thread_id(), body)}

    @router.post("/chats")
    async def note_chats(body: ChatStatusBody) -> dict[str, object]:
        """How the chats god mode sent work to stand now."""
        teller.note_chats(body.chats)
        return {}


def build_driver_router(requests: HostRequests, store: ChatThreadStore,
                        workspace: str, *,
                        screen_requests: HostRequests | None = None,
                        screen_tasks: ScreenTasks | None = None,
                        teller: NewsTeller | None = None) -> APIRouter:
    router = APIRouter(prefix="/v1/driver")
    _add_request_routes(router, requests, "/requests")
    if screen_requests is not None:
        # Its own lane: reading the screen is slow and must not hold up project requests.
        _add_request_routes(router, screen_requests, "/screen/requests")

    if screen_tasks is not None:
        _add_screen_routes(router, screen_tasks)

    if teller is not None:
        _add_news_routes(router, teller, lambda: driver_thread_id(store, workspace))

    @router.post("/thread")
    async def current_thread() -> dict[str, str]:
        return {"thread_id": driver_thread_id(store, workspace)}

    @router.post("/thread/reset")
    async def new_thread() -> dict[str, str]:
        return {"thread_id": reset_driver_thread(store, workspace)}

    return router
