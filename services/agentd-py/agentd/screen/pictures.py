"""A picture of the window for the operator's model, beside the list of its elements. It shows what
the list leaves out: what is drawn, what covers what, how the page is laid out.

A picture only helps the model choose a step. What a step does, and whether it is announced
first, is decided without it. No picture is kept, logged or put into the history."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from pydantic import BaseModel

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.providers.contracts import ModelJsonTransport
from agentd.providers.image_capabilities import resolve_image_capability
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import (
    ITEM_ROLES,
    PRESSABLE_ROLES,
    Point,
    Rect,
    elements_around,
    is_editable,
    place_of,
)
from agentd.screen.run import ScreenRun, ask, raise_if_stopped

logger = logging.getLogger(__name__)

_CLICKED_WHOLE = PRESSABLE_ROLES | (ITEM_ROLES - {"AXGroup"})
_MAX_FAILURES = 2  # then this run goes on without
# The helper's sentence (WindowPicture.swift). It is over once the app is brought to the front.
_IN_ANOTHER_SPACE = "That window is in another space, so there is no picture of it."


class _Answer(BaseModel):
    png: str
    width: int
    height: int


@dataclass(frozen=True)
class Picture:
    data_url: str
    width: int
    height: int
    observation: int  # the look that it belongs to
    window: Rect

    def on_screen(self, x: float, y: float) -> Point | None:
        """Where a point of the picture is on the screen; None outside the picture."""
        if not (0 <= x < self.width and 0 <= y < self.height):
            return None
        return (self.window.x + x * self.window.width / self.width,
                self.window.y + y * self.window.height / self.height)


class Pictures:
    def __init__(self, requests: HostRequests, transport: ModelJsonTransport, model: str) -> None:
        self._requests = requests
        self._transport = transport
        self._model = model
        self._can_see: bool | None = None

    async def can_see(self) -> bool:
        if self._can_see is None:
            capability = await resolve_image_capability(self._transport, self._model)
            self._can_see = capability.supported
        return self._can_see

    async def of_latest_look(self, run: ScreenRun) -> Picture | None:
        """None when there is nothing to show, or when macOS or the model
        allows no picture. The run then goes on with the list alone."""
        look = run.look
        window = place_of(look.elements[0]) if look is not None and look.elements else None
        if run.has_no_pictures or look is None or look.observation is None or window is None:
            return None
        if not await self.can_see():
            run.has_no_pictures = True
            return None
        try:
            answer = await ask(
                self._requests, _Answer, "screen.picture", {"observation": look.observation})
        except HostRequestError as exc:
            raise_if_stopped(exc)
            run.picture_failures += str(exc) != _IN_ANOTHER_SPACE
            run.has_no_pictures = run.picture_failures >= _MAX_FAILURES
            logger.info("[screen] no picture of the window: %s", exc)
            return None
        run.picture_failures = 0
        return Picture(f"data:image/png;base64,{answer.png}", answer.width, answer.height,
                       look.observation, window)


def control_at(look: Observation, point: Point) -> Element | None:
    """The control that a click on this spot reaches, as far as the list tells: what comes later in
    it lies on top. None when what is on top there is no control and in none."""
    covering = [each for each in look.elements
                if (place := place_of(each)) is not None and place.covers(point)]
    if not covering:
        return None
    on_top = covering[-1]
    return next((each for each in (on_top, *reversed(elements_around(look, on_top)))
                 if each.role in _CLICKED_WHOLE or is_editable(each)), None)
