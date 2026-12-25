"""A model or its provider declined to answer. The same request gets the same answer, so there is
nothing to correct or to repeat."""
from __future__ import annotations


class ModelRefused(RuntimeError):
    """`category` is the provider's own short name for the reason, when it gives one."""

    def __init__(self, provider: str, category: str = "") -> None:
        reason = f" ({category.replace('_', ' ')})" if category else ""
        super().__init__(f"{provider} declined this request{reason}.")
        self.category = category


def find_refusal(exc: BaseException | None) -> ModelRefused | None:
    while exc is not None and not isinstance(exc, ModelRefused):
        exc = exc.__cause__
    return exc
