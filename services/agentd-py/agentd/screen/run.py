"""One run of the screen operator: what it has seen and done so far, how it ends early, and its
questions to the desktop app."""
from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.reasoning.react_common import assistant_turn
from agentd.screen.cards import ApprovalCard
from agentd.screen.effects import Effect
from agentd.screen.prompts import Element, Observation, ScreenMode, one_line
from agentd.trust.config import is_injection_defense_enabled
from agentd.trust.tool_output import frame_tool_output

if TYPE_CHECKING:
    from agentd.screen.pictures import Picture

logger = logging.getLogger(__name__)

OLDER_LISTING = "(an older listing was here)"
_LISTINGS_KEPT = 2
_MAX_HOST_ERRORS = 2
_STEP_TEXT_MAX = 80
_HOST_ERROR_MAX = 300
_BAD_ANSWER = "The desktop app sent an answer I could not read."
# How the app answers once the user stopped the task (screen/control.ts).
_TASK_STOPPED = "The task was stopped."
STOPPED_WHILE_ACTING = "I stopped."

Answer = TypeVar("Answer", bound=BaseModel)


class RunFailed(Exception):
    """The run cannot go on. str() is the sentence the user hears."""


class RunStopped(Exception):
    """The user ended the run. str() is the sentence the user hears."""


class UnusableReply(Exception):
    """The model's reply is not a step that can be carried out. str() is the correction."""

    def __init__(self, correction: str, reply: dict[str, object] | None = None) -> None:
        super().__init__(correction)
        self.reply = reply


def _state(look: Observation, *, with_places: bool) -> list[object]:
    return [look.app.name, look.window.title, look.focused, *(
        (element.role, element.label, element.value, element.selected, element.enabled,
         element.frame if with_places else None) for element in look.elements)]


def is_changed(before: Observation, after: Observation, *, with_places: bool = False) -> bool:
    """`with_places` for scrolling, which may only move what is listed."""
    return _state(before, with_places=with_places) != _state(after, with_places=with_places)


# Results of steps that happened, or may have.
CARRIED_OUT = frozenset({"done", "no_change", "uncertain"})


@dataclass(frozen=True)
class ActionRecord:
    """What came of one acting step. `target` is the control's label, a key's name, or empty;
    never a text that was typed.

    `result` is one of: done, no_change (sent, and nothing changed), uncertain (no answer, or
    typing that broke off), rejected, change_requested, secure_field, not_done, or the reason
    for which the app didn't act."""
    step: int
    action: str
    effect: Effect
    app: str
    target: str
    result: str
    role: str = ""  # the control's; without it the name isn't repeated anywhere (names.py)
    # Of the field typed into. Holds screen text, so it is never logged or said.
    field_id: str = field(default="", compare=False, repr=False)
    # Empty when it needed no approval or had none. "setting": the user chose not to be asked.
    approved_by: Literal["", "click", "voice", "setting"] = ""


@dataclass
class StepsSoFar:
    """What the user decided about the steps for the same words. All tasks for them share it
    (ScreenTasks), so that starting again can't get around a card."""
    # Steps carried out after an approval: none of them is done again unasked.
    approved: list[ApprovalCard] = field(default_factory=list)
    # The user asked for a change. In "Don't ask" every step is then shown, and approving one
    # doesn't end that: another text or message could still go out unseen.
    has_change: bool = False


@dataclass
class ScreenRun:
    goal: str
    utterance: str
    mode: ScreenMode
    on_step: Callable[[str], None]
    system_prompt: str
    is_goal_marked: bool = False  # whoever wrote the goal had read other text before
    # What the user said before the utterance: for choosing steps, never for allowing one.
    earlier_words: tuple[str, ...] = ()
    history: list[dict[str, object]] = field(default_factory=list)
    look: Observation | None = None  # the latest
    steps: int = 0
    unusable_replies: int = 0  # in a row
    host_errors: int = 0  # in a row
    # The rest is for driving.
    user_changes: list[str] = field(default_factory=list)
    actions: list[ActionRecord] = field(default_factory=list)
    typed: dict[str, str] = field(default_factory=dict)  # by field_key
    last_typed: str | None = None
    typed_texts: list[str] = field(default_factory=list)
    # The step that last typed something that could be sent: not a search or an address.
    drafted_at: int | None = None
    addresses_opened: list[int] = field(default_factory=list)  # the steps that did
    sending_steps: list[int] = field(default_factory=list)  # may_end_a_draft
    unchanged: int = 0  # acting steps in a row
    refusals: int = 0  # in a row
    # Why the last step got nowhere, as the user may hear it. Empty after one that did something.
    why_stuck: str = ""
    # Sent messages by step: the field with the text, and the look before.
    sends: dict[int, tuple[Element, Observation]] = field(default_factory=dict)
    shown_as_sent: set[int] = field(default_factory=set)  # those the chat then showed
    waited: float = 0  # seconds, in all
    was_claim_corrected: bool = False
    has_no_pictures: bool = False  # not allowed, or the model can't see
    picture_failures: int = 0  # in a row
    picture: Picture | None = None  # what the model saw when it chose the latest step
    # Of the whole screen, for the next call only.
    screen_pictures: list[str] = field(default_factory=list)
    # Windows, by app and title, in which the user lets it click on what is only drawn.
    drawn_windows: set[tuple[str, str]] = field(default_factory=set)
    # Approvals that no longer counted, by step type, role and name of the control.
    expired: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    # How often the conversation had changed before a card for this control could be shown.
    moved_before_asking: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    so_far: StepsSoFar = field(default_factory=StepsSoFar)
    # As `expired`, in "Don't ask": how often a yes of the check no longer counted.
    unasked_expired: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    # The history entries that hold a listing, with what is left of them without it.
    _listings: list[tuple[dict[str, object], str]] = field(default_factory=list)

    @property
    def is_draft_untouched(self) -> bool:
        """Nothing was carried out after the latest draft was typed, so nothing can have sent
        it. Except a line break, which some chat apps take as Return."""
        return self.drafted_at is not None and not any(
            "\n" in text for text in self.typed_texts) and not any(
            action.step > self.drafted_at and action.result in CARRIED_OUT
            for action in self.actions)

    def announce(self, text: str) -> None:
        self.on_step(one_line(text, _STEP_TEXT_MAX))

    def saw(self, look: Observation) -> None:
        """A look that wasn't part of an action. An effect that only shows now still counts."""
        if (self.look is not None and look.app.name == self.look.app.name
                and is_changed(self.look, look)):
            self.unchanged, self.why_stuck = 0, ""
        self.look = look

    def record(self, reply: dict[str, object] | None, label: str, result: str,
               listing: str = "") -> None:
        """One step in the controller loop's history shape. Text that was never a step is
        recorded as an empty object, as that loop does. Of the listings given as such, only
        the latest ones stay."""
        turn: dict[str, object] = {"role": "assistant", "content": "{}"}
        if reply is not None and isinstance(reply.get("type"), str):
            turn = assistant_turn(reply)
        entry: dict[str, object] = {
            "role": "tool_result", "tool": label, "content": _joined(result, listing)}
        self.history += [turn, entry]
        if not listing:
            return
        self._listings.append((entry, _joined(result, OLDER_LISTING)))
        while len(self._listings) > _LISTINGS_KEPT:
            older, content = self._listings.pop(0)
            older["content"] = content

    def host_failed(self, exc: HostRequestError) -> str:
        """The app's sentence, for the model. The second failure in a row ends the run."""
        raise_if_stopped(exc)
        sentence = one_line(str(exc), _HOST_ERROR_MAX)
        self.host_errors += 1
        if self.host_errors >= _MAX_HOST_ERRORS:
            raise RunFailed(sentence) from exc
        return sentence


def raise_if_stopped(exc: HostRequestError) -> None:
    """The app refuses everything once the user stopped the task there."""
    if str(exc) == _TASK_STOPPED:
        raise RunStopped(STOPPED_WHILE_ACTING) from exc


def _joined(result: str, listing: str) -> str:
    return "\n".join(part for part in (result, listing) if part)


def untrusted(tool: str, args: dict[str, object], text: str) -> str:
    if not is_injection_defense_enabled():
        return text
    return frame_tool_output(tool, args, text).content


async def ask(
    requests: HostRequests, shape: type[Answer], op: str, args: dict[str, object],
) -> Answer:
    answer = await requests.call(op, args)
    try:
        return shape.model_validate(answer)
    except ValidationError as exc:
        # Only where it went wrong: the values are the user's screen.
        logger.warning("[screen] unreadable answer to %s: %s", op,
                       [(error["loc"], error["type"]) for error in exc.errors()[:3]])
        raise HostRequestError(_BAD_ANSWER) from None


async def look_at(requests: HostRequests, app: str = "") -> Observation:
    """Without an app: the one in front, not counting Crucible."""
    return await ask(requests, Observation, "screen.observe", {"app": app} if app else {})
