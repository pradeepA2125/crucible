"""Model calls whose content must not reach disk or the log. The screen operator's requests
and replies hold what is on the user's screen, so while `private_call()` is active the
transports write no debug dump and log no request, reply or exception message, and tracing
captures no content. Like
USAGE_OWNER it is a context variable, so tasks and `to_thread` calls started inside it see
it too."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_PRIVATE_CALL: ContextVar[bool] = ContextVar("crucible_private_call", default=False)


def is_private_call() -> bool:
    return _PRIVATE_CALL.get()


@contextmanager
def private_call() -> Iterator[None]:
    token = _PRIVATE_CALL.set(True)
    try:
        yield
    finally:
        _PRIVATE_CALL.reset(token)


def error_kinds(exc: BaseException) -> str:
    """The types and statuses behind a failure. Never a message: a parse error, and some
    providers' errors, quote the request or the model's reply."""
    kinds: list[str] = []
    current: BaseException | None = exc
    while current is not None:
        status = getattr(current, "status_code", getattr(current, "status", None))
        kinds.append(type(current).__name__
                     + (f" (status {status})" if isinstance(status, int) else ""))
        current = current.__cause__
    return " from ".join(kinds)


def log_detail(exc: BaseException) -> object:
    """What a transport may log about a failure: the exception itself, or only its types
    and statuses while the call is private."""
    return error_kinds(exc) if is_private_call() else exc
