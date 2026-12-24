"""Carrying out the steps that act in the user's apps, one at a time: judge what the step does,
ask the user where that is needed, act, and look at what came of it.

Nothing `outward` or `destructive` happens without a decision from the gate, and only for the
very thing the card showed. In "Don't ask" the gate also lets through what the user asked for in
their own words."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.screen.asked_for import WasAskedFor, user_name
from agentd.screen.belonging import Belonging, text_around_all
from agentd.screen.cards import (
    ApprovalCard,
    beside_send,
    build_card,
    build_click_card,
    message_to_send,
    what_they_belong_to,
)
from agentd.screen.conversation import (
    DOUBT,
    composer_changes,
    conversation_changes,
    without_drafts_button,
)
from agentd.screen.delivery import delivery_of, shows_trouble_later
from agentd.screen.effects import (
    Effect,
    can_hold_a_draft,
    classify,
    has_open_draft,
    may_end_a_draft,
    parse_chord,
    press_target,
)
from agentd.screen.names import DRAWN, name_or_kind, repeatable_name
from agentd.screen.paying import asks_for_money, raised_if_it_may_pay
from agentd.screen.pictures import control_at
from agentd.screen.prompts import (
    UNKNOWN_ELEMENT,
    Element,
    Observation,
    one_line,
    render_observation,
)
from agentd.screen.reading import (
    LIST_ROLES,
    PRESSABLE_ROLES,
    Rect,
    element_by_id,
    equal_controls,
    field_key,
    focused_element,
    has_same_text,
    is_address_bar,
    is_editable,
    is_same_list,
    place_of,
    read_field,
    texts_inside,
    without_unread_count,
)
from agentd.screen.recipients import are_recipients_named, who_gets_it
from agentd.screen.run import (
    CARRIED_OUT,
    ActionRecord,
    RunFailed,
    RunStopped,
    ScreenRun,
    UnusableReply,
    ask,
    is_changed,
    look_at,
    raise_if_stopped,
    untrusted,
)
from agentd.screen.summary import NEEDS_APPROVAL, sent_steps, why_stuck

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

DRIVE_OFF_TIMEOUT_SEC = 2.0
_SHORT_TEXT = 300
COUNTDOWN_SEC = 3  # to stop it before something is sent, deleted or shared
# When to look for the effect of an action, each after the one before: many apps need a moment.
SETTLE_SEC = (0.0, 0.4, 1.0)
# Before a card: looks so far apart until two are alike, for no more than this in all. An app that
# just got a text adds buttons, and one that was offline loads messages.
STEADY_SEC = (0.5, 0.5, 0.5, 0.5)
_MAX_STEADY_SEC = 2.0
_MAX_UNCHANGED = 2
_MAX_REFUSALS = 2
_MAX_EXPIRED = 2  # approvals for one control
_MAX_MOVED = 2  # steps for one control that go back without a card
_MAX_TARGET_CHARS = 60
# This much of a typed text in a label is taken for an excerpt of it.
_TELLING_WORDS = 3
_TELLING_CHARS = 8

SECURE_FIELD = "I can't type into password fields."
NOT_SENT = "I didn't send it. The draft is still there."
LEFT_ALONE = "I left it as it was."
_MESSAGE_CHANGED = "the message changed after you approved"
_CHANGED = "this changed after you approved"
_ELSEWHERE = "this may be another conversation or window now"
_NOT_SURE_IT_IS_THE_SAME = "I can't tell whether this is still the same place"
_EARLIER_TRY = {
    "uncertain": "An earlier try was cut off, so this may already have happened. Check the app.",
    "no_change": ("An earlier try went out, but nothing visible changed, so this may already "
                  "have happened. Check the app.")}

_NOT_SURE_IT_WAS_ASKED = "I'm not sure you asked for this."
_NOT_NAMED = "I can't tell that you named everyone who gets this."
_UNKNOWN_STEP = "I can't tell what this step would do."
_MAY_INCLUDE_MORE = "I can't be sure what else this includes."
_MAY_BE_SENT = "I may already have sent something here."
_MAY_BE_DONE = "I may already have done this."
_AFTER_A_CHANGE = "You asked for a change, so please check this."
_CHANGED_WHILE_CHECKING = "This changed while I was checking."
_MOVED_WHILE_CHECKING = "This changed to another conversation or window while I was checking."
_PAYING = "This might cost money, so it needs your click."
_CHECKING = "Checking that you asked for this"
_LOOKING_AGAIN = "Looking at the window again"
_CHANGING = "Working on your change"

_LOOK_FIRST = "Observe the app first: an action needs a listing to refer to."
_NOT_A_FIELD = ("Only a text field can be typed into: AXTextField, AXTextArea, AXComboBox or "
                "AXSearchField.")
_LINE_BREAK = re.compile("[\n\v\f\r\x85\u2028\u2029]")
_NO_LINE_BREAK = "A line break can only be typed into an AXTextArea. Leave it out."
_NOT_IN_THE_PICTURE = (
    "That spot isn't in the picture of the window as it is now. Choose one from the latest "
    "picture, or use the listing.")
_LISTING = "The window now:"
_NO_LISTING = "The app couldn't be looked at after that. Observe it before the next step."
_WAS_DONE = "The step was carried out."
_IS_SHOWN = f"{_WAS_DONE} The chat now shows the text as a new message, so it was sent."
_NO_CHANGE = ("The step was carried out, but nothing in the window changed. Don't repeat it "
              "unless there is a reason to expect something else.")
_NO_ANSWER = ("No answer came, so it isn't known whether the step happened. Don't repeat it. "
              "Check the listing first.")
_PAUSED = ("Not carried out: the user took over for a while, or a password was being entered. "
           "The window may be another one now. Decide again what to do.")
_NOT_DONE = "Not carried out. The app says:"
_ALL_TYPED = "The whole text is in the field, so don't type it again."
_NONE_TYPED = "Nothing was typed: the field is as it was."
_MAYBE_TYPED = "Part of the text may have been typed. Check the field."
_NOT_FOUND = ("Not carried out: once it was approved, that control was no longer there or could "
              "not be told from another one. Decide again what to do.")
_GONE_BEFORE_ASKING = (
    "Not carried out: the window was still changing, and that control is no longer there or can't "
    "be told from another one. Decide again what to do.")
_MOVED_BEFORE_ASKING = (
    "Not carried out, and the user wasn't asked: the window changed after you chose this step, and "
    "it may show another conversation now. Look at the listing and decide again what to do.")
_MOVED_AFTER_APPROVAL = (
    "Not carried out: after this step was approved the window changed, and it may show another "
    "conversation now. Look at the listing and decide again what to do.")
_ASKED_TO_CHANGE = ("Not carried out: the user saw this step and wants something changed first. "
                    "Their words are the last entry of user_changes.")

_LEFT_TO_USER = (
    "Not carried out: this may pay, subscribe or book, and only the user presses such a button. "
    "Finish with done and say that it is ready for them to press.")
_NOBODY_THERE = "Your Mac was locked, so I stopped before that step."
_SENT_BEFORE = (
    "Not carried out: this very message was sent already. If nothing is left to do, finish.")
_CHANGED_MEANWHILE = (
    "Not carried out: the window changed right before it. Look at the listing and decide again.")

_SENDING_ACTIONS = frozenset({"press", "key"})
_PAUSES = frozenset({"paused", "secure_input"})
# The window isn't the one the step was chosen from.
_STALE = frozenset({"window_changed", "gone"})


@dataclass(frozen=True)
class Decision:
    kind: Literal["approve", "reject", "change"]
    text: str = ""
    by: Literal["click", "voice", "setting"] = "click"


class ApprovalGate(Protocol):
    """The user's side of a run. Any method may raise RunFailed or RunStopped, with the
    sentence the user hears, to end it. A HostRequestError ends it too."""

    async def ask(self, card: ApprovalCard) -> Decision:
        """Show the card and wait for the user's decision. Everything about the card is the
        gate's: resting the helper before it, closing it, and driving on after the decision."""

    def let_through(self, card: ApprovalCard) -> Decision:
        """Approve this step without showing its card: the user chose not to be asked, and asked
        for it themselves."""

    async def while_paused(self) -> None:
        """Return once the user has given the control back."""


# "countdown" is what the app uses: no card, only time to stop. "away": the Mac is locked, or
# somebody else is using it, so nobody could.
ApprovalMode = Literal["click", "voice", "never", "countdown", "away"]


class _Approvals(BaseModel):
    mode: ApprovalMode


class _Acted(BaseModel):
    ok: bool
    reason: str = ""
    sentence: str = ""


@dataclass
class _Attempt:
    """One acting step under way. Its result is kept up to date, so that the record is true
    whenever the run ends."""
    step: dict[str, object]
    look: Observation | None
    effect: Effect
    app: str
    target: str
    role: str = ""  # the control's
    result: str = "not_done"
    drafted_before: int | None = None  # the run's drafted_at before this one typed
    approved_by: Literal["", "click", "voice", "setting"] = ""
    card: ApprovalCard | None = None  # as it was approved
    has_changed_unasked: bool = False  # something changed while a yes of the check was carried out

    @property
    def kind(self) -> str:
        return str(self.step["type"])


@dataclass(frozen=True)
class _Result:
    words: str
    look: Observation | None = None
    has_looked: bool = True


# ---------------------------------------------------------------- comparing looks


def _is_same_place(one: Rect | None, other: Rect | None) -> bool:
    if one is None or other is None:
        return False
    return all(abs(a - b) <= 1 for a, b in (
        (one.x, other.x), (one.y, other.y), (one.width, other.width),
        (one.height, other.height)))


def _alike(
    run: ScreenRun, before: Observation, element: Element, look: Observation,
) -> list[tuple[Element, Belonging]]:
    """The controls in a look that equal this one of an earlier look, with what each belongs to."""
    controls = equal_controls(before, element, look)
    if not controls:
        return []
    belongings = what_they_belong_to(look, controls, run.last_typed, run.typed)
    return [(control, belongings[control.id]) for control in controls]


def find_again(
    run: ScreenRun, element: Element, before: Observation, after: Observation,
) -> Element | None:
    """The same control in a later look, where its id can be another one's. None when it is
    gone, belongs to something else, or can't be told apart."""
    own, found = _find_by_belonging(run, element, before, after)
    return found[0] if found is not None and own.is_same_as(found[1]) else None


def _find_by_belonging(
    run: ScreenRun, element: Element, before: Observation, after: Observation,
) -> tuple[Belonging, tuple[Element, Belonging] | None]:
    """What the control belongs to, and the one that belongs to the same later. What stands
    near them doesn't tell equal ones apart here: another entry can have moved in between."""
    equals = _alike(run, before, element, before)
    own = next(belonging for control, belonging in equals if control.id == element.id)
    was_one_of = [control for control, belonging in equals if own.says_the_same_as(belonging)]
    later = [(control, belonging) for control, belonging in _alike(run, before, element, after)
             if own.says_the_same_as(belonging)]
    same = [control for control, _ in later]
    if not same:
        return own, None
    is_named = bool((element.label or "").strip() or (element.value or "").strip()
                    or texts_inside(before, element))
    if is_named and len(was_one_of) == len(same) == 1:
        return own, later[0]
    if len(was_one_of) > 1 or len(same) > 1:
        # An entry may have moved up or down into its place, unless one unchanged item holds all.
        held = text_around_all(before, was_one_of)
        is_in_place = bool(held) and held == text_around_all(after, same)
        if not is_in_place and is_changed(before, after, with_places=True):
            return own, None
    there = [each for each in later if _is_same_place(place_of(each[0]), place_of(element))]
    return own, there[0] if len(there) == 1 else None


def _why_not_found(
    run: ScreenRun, element: Element, before: Observation, after: Observation,
) -> tuple[str, ...]:
    """What `find_again` failed at, for the log: never anything that was read."""
    if not equal_controls(before, element, after):
        return ("control",)
    own, found = _find_by_belonging(run, element, before, after)
    if found is not None:
        return ("nearby",)
    is_same = any(own.says_the_same_as(belonging)
                  for _, belonging in _alike(run, before, element, after))
    return ("several alike",) if is_same else ("belonging",)


@dataclass(frozen=True)
class _Moved:
    """The step for a later look; None when what it acts on isn't there any more. Then the names
    of the checks that failed."""
    step: dict[str, object] | None
    failed: tuple[str, ...] = ()


def _moved_to(
    run: ScreenRun, step: dict[str, object], before: Observation, after: Observation,
) -> _Moved:
    if step["type"] == "key":
        is_same = _is_same_focus(run, before, after)
        return _Moved(step) if is_same else _Moved(None, ("cursor",))
    element = element_by_id(before, step["element_id"])
    if element is None:
        return _Moved(None, ("control",))
    equals = equal_controls(before, element, after)
    # What stands around a field is compared as a whole afterwards (`_other_conversation`).
    is_only_one = len(equals) == 1 and len(equal_controls(before, element, before)) == 1
    if step["type"] == "type" and is_only_one and _is_in_a_conversation(before, element):
        return _Moved({**step, "element_id": equals[0].id})
    found = find_again(run, element, before, after)
    if found is None:
        return _Moved(None, _why_not_found(run, element, before, after))
    return _Moved({**step, "element_id": found.id})


def _is_same_focus(run: ScreenRun, before: Observation, after: Observation) -> bool:
    """Whether a key still acts on the same thing."""
    # The text around the cursor may differ: that is for the card to show.
    old, new = focused_element(before), focused_element(after)
    if old is None or new is None:
        return old is new
    if old.role in LIST_ROLES:  # the card shows what is selected in it
        return is_same_list(old, before, new, after)
    if not is_editable(old):  # Return and Space press it
        found = find_again(run, old, before, after)
        return found is not None and found.id == new.id
    return field_key(old) == field_key(new)


def _written_field(run: ScreenRun, step: dict[str, object], look: Observation) -> Element | None:
    """The field that the step types into, sends or changes with a key, where that is known."""
    if step["type"] == "key":
        field = focused_element(look)
    else:
        element = element_by_id(look, step["element_id"])
        if element is None:
            return None
        field = element if step["type"] == "type" else message_to_send(
            look, element, run.last_typed, run.typed)
    return field if field is not None and _is_in_a_conversation(look, field) else None


def _is_in_a_conversation(look: Observation, field: Element) -> bool:
    """Or in a document. The address bar belongs to neither."""
    return is_editable(field) and not is_address_bar(look, field)


def _other_conversation(
    run: ScreenRun, old_step: dict[str, object], before: Observation,
    step: dict[str, object], after: Observation,
) -> dict[str, str]:
    """The checks that say the step would now act in another conversation, with details for the
    log. They come on top of what the card compares, so they can only add a question."""
    field, later = _written_field(run, old_step, before), _written_field(run, step, after)
    if field is None or later is None:  # then the cards differ, or say that it isn't known
        return {}
    return conversation_changes(
        field, before, later, after, is_typing=step["type"] == "type")


def _around_send(
    old_step: dict[str, object], before: Observation, step: dict[str, object],
    after: Observation,
) -> tuple[list[str], list[str]]:
    """What came and what went around the button, for a press on Send."""
    if step["type"] != "press":
        return [], []
    send, later = (element_by_id(look, each["element_id"])
                   for look, each in ((before, old_step), (after, step)))
    if send is None or later is None or press_target(before, send).kind != "send":
        return [], []
    return composer_changes(send, before, later, after)


def _is_same_box(
    run: ScreenRun, old_step: dict[str, object], before: Observation,
    step: dict[str, object], after: Observation,
) -> bool:
    """For a press on Send where it isn't known which field holds the message, so that
    `_other_conversation` has nothing to go by."""
    return (_written_field(run, old_step, before) is not None
            and _written_field(run, step, after) is not None
            ) or not any(_around_send(old_step, before, step, after))


def _without_drafts(
    run: ScreenRun, step: dict[str, object], card: ApprovalCard, before: Observation,
    after: Observation,
) -> tuple[Observation, Observation]:
    """The two looks as they are compared for this step. Only for a plain send may one button
    come or go (conversation.py)."""
    field = _written_field(run, step, before)
    if (step["type"] not in _SENDING_ACTIONS or card.kind != "send" or card.needs_click
            or field is None):
        return before, after
    later = [each for each in after.elements if field_key(each) == field_key(field)]
    if len(later) != 1:
        return before, after
    return without_drafts_button(field, before, later[0], after)


def _title(look: Observation) -> str:
    return one_line(without_unread_count(look.window.title or ""))


def _same_message(
    run: ScreenRun, card: ApprovalCard, step: dict[str, object], before: Observation,
    after: Observation,
) -> dict[str, object] | None:
    """The step for the later look when it still sends what the card shows: the same message, in
    the same window, to the same people, with the same button. Nothing else in the window counts:
    a chat moves all the time. None when that isn't so or when it isn't known who gets it; then
    everything is compared."""
    if (card.kind != "send" or card.needs_click or before.app != after.app
            or _title(before) != _title(after)):
        return None
    field = _written_field(run, step, before)
    if field is None or not (who := who_gets_it(before, field)):
        return None
    fields = equal_controls(before, field, after)
    if len(fields) != 1 or who_gets_it(after, fields[0]) != who:
        return None
    old, new = read_field(before, field), read_field(after, fields[0])
    if not (old.is_complete and new.is_complete and has_same_text(old.text, new.text)):
        return None
    if step["type"] == "key":
        focused = focused_element(after)
        return step if focused is not None and focused.id == fields[0].id else None
    button = element_by_id(before, step["element_id"])
    if button is None or len(equal_controls(before, button, before)) != 1:
        return None
    buttons = equal_controls(before, button, after)
    if len(buttons) != 1 or press_target(after, buttons[0]).kind != "send":
        return None
    return {**step, "element_id": buttons[0].id}


def _still_the_same(
    run: ScreenRun, card: ApprovalCard, step: dict[str, object], before: Observation,
    after: Observation,
) -> dict[str, object] | None:
    """The step for the later look, when it is still for what was announced: the same window, the
    same people and text, the same control."""
    if (after.observation is None or before.app != after.app or _title(before) != _title(after)):
        return None
    field, focused = _written_field(run, step, before), focused_element(after)
    if step["type"] == "key":
        moved: dict[str, object] | None = step if _is_same_focus(run, before, after) else None
    else:
        element = element_by_id(before, step["element_id"])
        equals = equal_controls(before, element, after) if element is not None else []
        is_one = element is not None and len(equals) == len(
            equal_controls(before, element, before)) == 1
        moved = ({**step, "element_id": equals[0].id} if is_one
                 else _moved_to(run, step, before, after).step)
    if moved is None or field is None or card.kind != "send":
        return moved
    fields = equal_controls(before, field, after)
    later = fields[0] if len(fields) == 1 else (
        focused if focused is not None and focused in fields else None)
    if later is None or who_gets_it(before, field) != who_gets_it(after, later):
        return None
    return moved if has_same_text(
        read_field(before, field).text, read_field(after, later).text) else None


def _about_to(attempt: _Attempt, card: ApprovalCard, look: Observation) -> str:
    """For the strip: what the countdown is for."""
    doing = {"send": "Sending", "delete": "Deleting", "share": "Sharing",
             "replace": "Replacing the text"}.get(card.kind)
    if doing is None:
        return _doing(attempt)
    return f"{doing} in {attempt.app}" if card.kind != "replace" else doing


def _goes_back(run: ScreenRun, attempt: _Attempt, moved_on: Mapping[str, str]) -> bool:
    """Whether the model must choose the step again, since it chose it for another conversation,
    or may have. Not for ever: then the card says so."""
    control = _control(attempt)
    if not moved_on or run.moved_before_asking[control] >= _MAX_MOVED:
        return False
    run.moved_before_asking[control] += 1
    logger.info("[screen] no card for a %s: %s", attempt.kind, ", ".join(_for_the_log(moved_on)))
    return True


def _is_only_a_doubt(elsewhere: Mapping[str, str]) -> bool:
    return set(elsewhere) == {DOUBT}


def _acted_on(attempt: _Attempt, look: Observation) -> Element | None:
    if attempt.kind == "key":
        return focused_element(look)
    return element_by_id(look, attempt.step["element_id"])


def _is_still_there(attempt: _Attempt, before: Observation, after: Observation) -> bool:
    """Whether what it acts on, or its equal, is there and only belongs to something else."""
    element = _acted_on(attempt, before)
    return element is not None and bool(equal_controls(before, element, after))


def _count_expired(run: ScreenRun, attempt: _Attempt) -> None:
    """An approval that no longer counted because of what is around the control. The second one
    for the same control ends the run: a window that keeps changing would go on asking."""
    control = _control(attempt)
    run.expired[control] += 1
    if run.expired[control] < _MAX_EXPIRED:
        return
    more = "Nothing more" if sent_steps(run.actions) else "Nothing"
    raise RunFailed(f"The window keeps changing, so I stopped before {_acting_on(attempt)}. "
                    f"{more} was sent.")


def _control(attempt: _Attempt) -> tuple[str, str, str]:
    return attempt.kind, attempt.role, attempt.target


def _acting_on(attempt: _Attempt) -> str:
    name = attempt.target if attempt.kind == "key" else repeatable_name(
        attempt.target, attempt.role)
    verb = "typing into" if attempt.kind == "type" else "pressing"
    return f"{verb} {f'“{name}”' if name else name_or_kind('', attempt.role)}"


# ---------------------------------------------------------------- what is recorded


def _runs_of_words(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", text)
    return {tuple(words[at:at + _TELLING_WORDS])
            for at in range(len(words) - _TELLING_WORDS + 1)}


def _holds_part_of(text: str, typed: Iterable[str]) -> bool:
    """Whether a text repeats something that was typed, or an excerpt of it: a list of chats
    shows how the latest message begins."""
    name = one_line(text).casefold()
    runs = _runs_of_words(name)
    for part in (one_line(typed_text).casefold() for typed_text in typed):
        if part and re.search(rf"(?<!\w){re.escape(part)}(?!\w)", name):
            return True
        if len(part) > _TELLING_CHARS and part[:_TELLING_CHARS] in name:
            return True
        if runs & _runs_of_words(part):
            return True
    return False


def _target_name(look: Observation, element: Element, typed: Iterable[str]) -> str:
    """The control's label, or a button's caption. Empty when it has none, or when it repeats
    something that was typed."""
    name = element.label or ""
    if not name.strip() and element.role in PRESSABLE_ROLES:
        name = " ".join(texts_inside(look, element))
    return "" if _holds_part_of(name, typed) else one_line(name, _MAX_TARGET_CHARS)


def _doing(attempt: _Attempt) -> str:
    """What the user sees while the step is carried out. It is shown outside the approval
    card, so a name that may be a message's text is replaced by the kind of control."""
    control = name_or_kind(attempt.target, attempt.role)
    return {
        "press": f"Pressing {control}",
        "type": f"Typing into {control}",
        "key": f"Pressing {attempt.target}",
        "click_at": f"Clicking in {attempt.app}",
        "scroll": "Scrolling",
    }.get(attempt.kind, f"Opening {attempt.app}")


def note_deliveries(run: ScreenRun) -> None:
    """Which of the sent messages the latest look shows. Where it doesn't tell, such as in another
    window, what an earlier look told stays."""
    if run.look is None:
        return
    # The latest first: one new message counts for one press, and an earlier one that showed
    # nothing until then may have come to nothing.
    for step, (field, before) in sorted(run.sends.items(), key=lambda send: -send[0]):
        if delivery_of(field, before, run.look, user_name()) == "sent":
            if all(other <= step for other in run.shown_as_sent):
                run.shown_as_sent.add(step)
        elif shows_trouble_later(before, run.look):
            run.shown_as_sent.discard(step)


def _record(run: ScreenRun, attempt: _Attempt) -> ActionRecord:
    return ActionRecord(run.steps, attempt.kind, attempt.effect, attempt.app, attempt.target,
                        attempt.result, attempt.role, _field_id(attempt), attempt.approved_by)


class Driver:
    def __init__(self, requests: HostRequests, gate: ApprovalGate, was_asked_for: WasAskedFor,
                 on_action: Callable[[ActionRecord], None] | None = None) -> None:
        self._requests = requests
        self._gate = gate
        self._was_asked_for = was_asked_for
        self._on_action = on_action

    async def switch_on(self) -> None:
        await _or_end(self._requests.call("screen.drive", {"state": "on"}))

    async def switch_off(self) -> None:
        """Must follow every run, since a stop holds until then. It has a task of its own, so a
        cancelled run still sends it, and it is bounded, so nobody waits long for it."""
        sending = asyncio.create_task(self._send_off())
        while not sending.done():
            try:
                await asyncio.shield(sending)
            except asyncio.CancelledError:
                continue  # the run is over either way

    async def _send_off(self) -> None:
        try:
            await asyncio.wait_for(
                self._requests.call("screen.drive", {"state": "off"}), DRIVE_OFF_TIMEOUT_SEC)
        except (TimeoutError, HostRequestError) as exc:
            logger.warning("[screen] could not switch driving off: %s", type(exc).__name__)

    async def carry_out(self, run: ScreenRun, step: dict[str, object]) -> None:
        """Do one acting step and record its result in the history."""
        attempt = self._attempt_for(run, step)
        try:
            result = (await self._click_at(run, attempt) if attempt.kind == "click_at"
                      else await self._attempt(run, attempt))
        finally:
            self._note(run, attempt)
        words, listing = result.words, ""
        if result.look is not None:
            words = f"{words} {_LISTING}"
            listing = untrusted(
                "observe", {}, render_observation(result.look, for_acting=True))
        elif result.has_looked:
            words = f"{words}\n{_NO_LISTING}"
        run.record(step, attempt.kind, words, listing)

    def _note(self, run: ScreenRun, attempt: _Attempt) -> None:
        record = _record(run, attempt)
        if attempt.card is not None and attempt.result in CARRIED_OUT:
            run.so_far.approved.append(attempt.card)
        run.actions.append(record)
        if self._on_action is None:
            return
        try:
            self._on_action(record)
        except Exception as exc:  # noqa: BLE001 — a lost record must not hide how the run ended
            logger.error("[screen] could not note an action: %s", type(exc).__name__)

    # ------------------------------------------------------------ before acting

    def _attempt_for(self, run: ScreenRun, step: dict[str, object]) -> _Attempt:
        """Checks that the step can be meant; a correction for the model otherwise."""
        kind, look = str(step["type"]), run.look
        if kind == "open_app":
            app = one_line(str(step["app"]))
            return _Attempt({**step, "app": app}, look, "read", app, "")
        if look is None or look.observation is None:
            raise UnusableReply(_LOOK_FIRST, step)
        app = one_line(look.app.name)
        if kind == "click_at":
            return self._click_for(run, step, look, app)
        if kind == "key":
            return _Attempt(step, look, _effect_of(run, step, look), app, str(step["keys"]))
        element = element_by_id(look, str(step["element_id"]).strip())
        if element is None:
            raise UnusableReply(UNKNOWN_ELEMENT, step)
        step = {**step, "element_id": element.id}
        typed = list(run.typed_texts)
        if kind == "type":
            _check_text(step, element)
            typed.append(str(step["text"]))
        effect: Effect = "read" if kind == "scroll" else _effect_of(run, step, look)
        return _Attempt(
            step, look, effect, app, _target_name(look, element, typed), element.role)

    def _click_for(
        self, run: ScreenRun, step: dict[str, object], look: Observation, app: str,
    ) -> _Attempt:
        """A spot of the picture. Where the listing has a control, the step is a press on it, with
        all that goes for one."""
        point = (run.picture.on_screen(float(str(step["x"])), float(str(step["y"])))
                 if run.picture is not None and run.picture.observation == look.observation
                 else None)
        if point is None:
            raise UnusableReply(_NOT_IN_THE_PICTURE, step)
        control = control_at(look, point)
        if control is not None:
            return self._attempt_for(run, {
                "type": "press", "element_id": control.id,
                "effect": step["effect"]})
        declared = str(step["effect"])
        is_serious = (declared in NEEDS_APPROVAL or asks_for_money(look)
                      or has_open_draft(look, run.typed, _draft_app(run)))
        effect: Effect = "destructive" if declared == "destructive" else (
            "outward" if is_serious else "write")
        return _Attempt({**step, "x": point[0], "y": point[1]}, look, effect, app, "", DRAWN)

    async def _click_at(self, run: ScreenRun, attempt: _Attempt) -> _Result:
        """Nothing says what is drawn there, so the user allows it once for each window, and each
        time for a click that may send, delete or pay."""
        look = attempt.look
        assert look is not None  # checked before the attempt
        window = look.app.name, _title(look)
        is_serious = attempt.effect in NEEDS_APPROVAL
        if (mode := await self._approvals()) in ("countdown", "away"):
            if is_serious and (result := await self._count_down_click(run, look, mode)):
                attempt.result = "left_to_user"
                return result
            attempt.approved_by = "setting" if is_serious else ""
            attempt.look = run.look or look
            return await self._act(run, attempt)
        if is_serious or window not in run.drawn_windows:
            decision = await _or_end(self._gate.ask(build_click_card(
                look, float(str(attempt.step["x"])), float(str(attempt.step["y"])),
                is_serious=is_serious, needs_click=is_serious and asks_for_money(look))))
            if decision.kind == "change":
                attempt.result = "change_requested"
                run.user_changes.append(decision.text.strip())
                run.so_far.has_change = True
                run.announce(_CHANGING)
                return _Result(_ASKED_TO_CHANGE, has_looked=False)
            if decision.kind != "approve":
                attempt.result = "rejected"
                raise RunStopped(LEFT_ALONE)
            if is_serious:
                attempt.approved_by = decision.by
            else:
                run.drawn_windows.add(window)
            fresh = await look_at(self._requests, look.app.bundle_id or look.app.name)
            run.look = fresh
            if (_title(fresh) != window[1] or not fresh.elements
                    or fresh.elements[0].frame != look.elements[0].frame):
                return _Result(_NOT_FOUND, fresh)
            attempt.look = fresh
        return await self._act(run, attempt)

    async def _count_down_click(
        self, run: ScreenRun, look: Observation, mode: ApprovalMode,
    ) -> _Result | None:
        if asks_for_money(look):
            return _Result(_LEFT_TO_USER, look)
        if mode == "away":
            raise RunStopped(_NOBODY_THERE)
        for left in range(COUNTDOWN_SEC, 0, -1):
            run.announce(f"Clicking in {left}…")
            await asyncio.sleep(1)
        run.look = await look_at(self._requests, look.app.bundle_id or look.app.name)
        return None if _title(run.look) == _title(look) else _Result(_CHANGED_MEANWHILE, run.look)

    async def _attempt(self, run: ScreenRun, attempt: _Attempt) -> _Result:
        if _is_in_secure_field(attempt):
            attempt.result = "secure_field"
            return self._refused(run, SECURE_FIELD, SECURE_FIELD)
        if attempt.effect in NEEDS_APPROVAL:
            try:
                held_back = await self._ask_first(run, attempt)
            except HostRequestError as exc:
                sentence = run.host_failed(exc)
                return _Result(f"{_NOT_DONE}\n{untrusted(attempt.kind, {}, sentence)}")
            if held_back is not None:
                return held_back
        return await self._act(run, attempt)

    async def _count_down(self, run: ScreenRun, attempt: _Attempt, mode: ApprovalMode) -> (
            _Result | None):
        """Say what is about to happen and give the user time to stop it. None when it may go on:
        the same message to the same people, or the same control. Paying is left to the user."""
        look = attempt.look
        assert look is not None  # only opening an app goes without, and that never asks
        card = self._card(run, attempt, look)
        if card.needs_click:
            attempt.result = "left_to_user"
            return _Result(_LEFT_TO_USER, look)
        if mode == "away":
            attempt.result = "rejected"
            raise RunStopped(_NOBODY_THERE)
        if card.kind in ("send", "share") and any(
                card.fingerprint() == earlier.fingerprint() for earlier in run.so_far.approved):
            attempt.result = "not_repeated"
            return _Result(_SENT_BEFORE, look)
        if card.kind == "replace" and len(" ".join(card.content)) <= _SHORT_TEXT:
            attempt.approved_by = "setting"
            return None  # a few words in a field: nothing goes out, and undo brings them back
        doing = _about_to(attempt, card, look)
        logger.info("[screen] counting down: %s", card.kind)
        for left in range(COUNTDOWN_SEC, 0, -1):
            run.announce(f"{doing} in {left}…")
            await asyncio.sleep(1)
        fresh = await look_at(self._requests, look.app.bundle_id or look.app.name)
        run.look = fresh
        step = _still_the_same(run, card, attempt.step, look, fresh)
        if step is None:
            _count_expired(run, attempt)
            return _Result(_CHANGED_MEANWHILE, fresh)
        self._go_by(run, attempt, step, fresh)
        later = self._card(run, attempt, fresh)
        if later.needs_click:
            attempt.result = "left_to_user"
            return _Result(_LEFT_TO_USER, fresh)
        attempt.approved_by, attempt.card = "setting", later
        return None

    async def _ask_first(self, run: ScreenRun, attempt: _Attempt) -> _Result | None:
        """None once exactly what is there now is approved."""
        mode: ApprovalMode | None = await self._approvals()
        if mode in ("countdown", "away"):
            return await self._count_down(run, attempt, mode)
        chosen_step, chosen_look = attempt.step, attempt.look
        assert chosen_look is not None  # only opening an app goes without, and that never asks
        if not await self._settle(run, attempt):
            return _Result(_GONE_BEFORE_ASKING, run.look)
        look = attempt.look
        assert look is not None
        card, had_doubt, was_shown = self._card(run, attempt, look), False, False
        logger.info("[screen] a %s needs approval: %s, by itself %s, kind %s", attempt.kind,
                    attempt.effect, classify({**attempt.step, "effect": "read"}, look, run.typed,
                                             _draft_app(run)), card.kind)
        moved_on = self._moved_on(run, chosen_step, chosen_look, attempt, card)
        if _goes_back(run, attempt, moved_on):
            return _Result(_MOVED_BEFORE_ASKING, look)
        if moved_on:
            card = _with_note(card, f"{_ELSEWHERE[0].upper()}{_ELSEWHERE[1:]}.")
        while True:
            # Once the user has seen it, the answer is theirs.
            decision = (await _or_end(self._gate.ask(card)) if was_shown
                        else await self._decision_on(run, attempt, card, mode))
            mode = None  # read again from now on
            is_unasked = decision.by == "setting"
            was_shown = was_shown or not is_unasked
            if decision.kind == "change":
                attempt.result = "change_requested"
                run.user_changes.append(decision.text.strip())
                run.so_far.has_change = True
                run.announce(_CHANGING)
                return _Result(_ASKED_TO_CHANGE, has_looked=False)
            if decision.kind != "approve":
                attempt.result = "rejected"
                raise RunStopped(NOT_SENT if card.kind == "send" else LEFT_ALONE)
            if not is_unasked:
                run.announce(_LOOKING_AGAIN)
            fresh = await look_at(self._requests, look.app.bundle_id or look.app.name)
            same = (_same_message(run, card, attempt.step, look, fresh)
                    if fresh.observation is not None else None)
            if same is not None:
                self._go_by(run, attempt, same, fresh)
                later = self._card(run, attempt, fresh)
                if later.kind == "send" and not later.needs_click and not (
                        is_unasked and await self._approvals() != "never"):
                    run.look = fresh
                    attempt.approved_by, attempt.card = decision.by, later
                    return None
                card, look = later, fresh
                continue
            old, new = _without_drafts(run, attempt.step, card, look, fresh)
            moved = _moved_to(run, attempt.step, old, new)
            step = moved.step
            run.look = fresh
            if step is None or fresh.observation is None:
                self._note_expired(attempt, moved.failed or ("observation",))
                if is_unasked:
                    run.unasked_expired[_control(attempt)] = _MAX_EXPIRED
                elif _is_still_there(attempt, look, fresh):
                    _count_expired(run, attempt)
                return _Result(_NOT_FOUND, fresh)
            elsewhere = _other_conversation(run, attempt.step, old, step, new)
            is_same_box = _is_same_box(run, attempt.step, old, step, new)
            asked = attempt.step, look
            before = self._card(run, attempt, old)
            self._go_by(run, attempt, step, fresh)
            after = self._card(run, attempt, new)
            approved, card, look = card, self._card(run, attempt, fresh), fresh
            may_go = approved.needs_click or not card.needs_click
            if not elsewhere and is_same_box and may_go and before.covers(after):
                if is_unasked and await self._approvals() != "never":
                    continue  # they want to be asked after all
                attempt.approved_by, attempt.card = decision.by, card
                return None
            self._note_expired(attempt, _for_the_log(elsewhere) or (
                before.changes_to(after) if is_same_box else ("composer",)))
            if not is_unasked:
                # A doubt only counts when the window changed again after it.
                if card.content == approved.content and (
                        not _is_only_a_doubt(elsewhere) or had_doubt):
                    _count_expired(run, attempt)
                had_doubt = _is_only_a_doubt(elsewhere)
            # The window is still changing, so this waits for it as the first time.
            if not await self._settle(run, attempt):
                return _Result(_NOT_FOUND, run.look)
            assert attempt.look is not None
            card, look = self._card(run, attempt, attempt.look), attempt.look
            moved_on = self._moved_on(run, step, fresh, attempt, card)
            elsewhere = _both(elsewhere, moved_on)
            beside = beside_send(*_around_send(*asked, attempt.step, look))
            if is_unasked:  # another place, or a doubt about it, is for the user to judge
                run.unasked_expired[_control(attempt)] += _MAX_EXPIRED if elsewhere else 1
            if _goes_back(run, attempt, moved_on):
                return _Result(_MOVED_AFTER_APPROVAL, look)
            if is_unasked:
                card = _with_note(_with_note(card, beside), _doubt_about(elsewhere))
                attempt.has_changed_unasked = True
                continue
            card = _with_note(card, _why_again(approved, card, elsewhere, beside))

    async def _settle(self, run: ScreenRun, attempt: _Attempt) -> bool:
        """Look again until nothing changes any more in what the card shows and an approval
        depends on. False when the step no longer finds its control in the last look."""
        assert attempt.look is not None
        is_there, until = True, time.monotonic() + _MAX_STEADY_SEC
        for delay in STEADY_SEC:
            await asyncio.sleep(delay)
            before, step = attempt.look, attempt.step
            fresh = await look_at(self._requests, before.app.bundle_id or before.app.name)
            latest, run.look = run.look, fresh
            old_card = self._card(run, attempt, before)
            same = _same_message(run, old_card, step, before, fresh)
            if same is not None and fresh.observation is not None:
                self._go_by(run, attempt, same, fresh)
                is_there = True
                break
            moved = _moved_to(
                run, step, *_without_drafts(run, step, old_card, before, fresh))
            was_there, is_there = is_there, moved.step is not None and fresh.observation is not None
            if moved.step is not None and is_there:
                self._go_by(run, attempt, moved.step, fresh)
                card = self._card(run, attempt, fresh)
                # Every change counts here, also one that an approval would outlast.
                is_steady = (
                    was_there and old_card.covers(card) and card.covers(old_card)
                    and not _other_conversation(run, step, before, moved.step, fresh))
                if is_steady:
                    break
            elif not was_there and latest is not None and not is_changed(latest, fresh):
                break  # it is gone for good
            if time.monotonic() >= until:
                break
        return is_there

    @staticmethod
    def _moved_on(
        run: ScreenRun, step: dict[str, object], look: Observation, attempt: _Attempt,
        card: ApprovalCard,
    ) -> dict[str, str]:
        """What says that the attempt, as it is now, is for another conversation than this
        earlier step."""
        assert attempt.look is not None
        if _same_message(run, card, step, look, attempt.look) is not None:
            return {}
        old, new = _without_drafts(run, step, card, look, attempt.look)
        return _other_conversation(run, step, old, attempt.step, new)

    @staticmethod
    def _go_by(
        run: ScreenRun, attempt: _Attempt, step: dict[str, object], look: Observation,
    ) -> None:
        """Carry the step out from this later look. What it does is never judged as less."""
        attempt.step, attempt.look = step, look
        judged = _effect_of(run, step, look)
        if judged in NEEDS_APPROVAL:
            attempt.effect = judged

    async def _decision_on(
        self, run: ScreenRun, attempt: _Attempt, card: ApprovalCard,
        mode: ApprovalMode | None = None,
    ) -> Decision:
        """The user's decision, or in "Don't ask" that they asked for this very step. All that
        can go wrong there ends in the card, which says why."""
        if (mode or await self._approvals()) != "never":
            return await _or_end(self._gate.ask(card))
        reason = self._reason_to_ask(run, attempt, card)
        if reason is None:
            run.announce(_CHECKING)
            was_asked_for = await self._was_asked_for(run, card)
            if await self._approvals() != "never":
                return await _or_end(self._gate.ask(card))
            if was_asked_for:
                return self._gate.let_through(card)
            reason = _NOT_SURE_IT_WAS_ASKED
        return await _or_end(self._gate.ask(_with_note(card, reason)))

    @staticmethod
    def _reason_to_ask(run: ScreenRun, attempt: _Attempt, card: ApprovalCard) -> str | None:
        """What code alone can tell, before a model is asked: what the card says about why it is
        shown, empty when its own note does. None when nothing speaks against."""
        if card.needs_click:
            return _PAYING
        if run.so_far.has_change:
            return _AFTER_A_CHANGE
        if not card.can_go_unasked:
            return _UNKNOWN_STEP
        if card.note:
            return ""
        if run.unasked_expired[_control(attempt)] >= _MAX_EXPIRED:
            # Counted for every step with this control: this one may not have been checked at all.
            return (_CHANGED_WHILE_CHECKING if attempt.has_changed_unasked
                    else _NOT_SURE_IT_WAS_ASKED)
        if any(card.is_repeat_of(earlier) for earlier in run.so_far.approved):
            return _MAY_BE_SENT if card.kind in ("send", "share") else _MAY_BE_DONE
        if not card.is_complete:
            return _MAY_INCLUDE_MORE
        if card.kind in ("send", "share") and not (attempt.look and are_recipients_named(
                attempt.look, (run.utterance,), user_name(),
                is_message=card.kind == "send")):
            return _NOT_NAMED
        return None

    async def _approvals(self) -> ApprovalMode:
        """How the user wants to be asked, at this moment."""
        try:
            return (await ask(self._requests, _Approvals, "screen.approvals", {})).mode
        except HostRequestError as exc:
            raise_if_stopped(exc)
            return "click"

    @staticmethod
    def _note_expired(attempt: _Attempt, failed: Iterable[str]) -> None:
        logger.info("[screen] an approved %s wasn't carried out: %s",
                    attempt.kind, ", ".join(failed))

    @staticmethod
    def _card(run: ScreenRun, attempt: _Attempt, look: Observation) -> ApprovalCard:
        card = build_card(attempt.step, look, attempt.effect,
                          last_typed=run.last_typed, typed=run.typed)
        if attempt.kind not in _SENDING_ACTIONS:
            return card
        # Any approved press or key in this app: Return after an unanswered Send sends too.
        went_out = [action.result for action in sent_steps(run.actions)
                    if action.app == attempt.app and action.action in _SENDING_ACTIONS]
        note = _EARLIER_TRY.get(went_out[-1]) if went_out else None
        return _with_note(card, note) if note else card

    # ------------------------------------------------------------ acting

    async def _act(self, run: ScreenRun, attempt: _Attempt) -> _Result:
        run.announce(_doing(attempt))
        before = attempt.look
        if attempt.kind == "type":
            _note_typing(run, attempt)
        elif _opens_an_address(attempt):
            run.addresses_opened.append(run.steps)
        elif before is not None and may_end_a_draft(attempt.step, before):
            run.sending_steps.append(run.steps)
        self._remember_sending(run, attempt)
        attempt.result = "uncertain"  # from here on it may happen, whatever comes back
        try:
            acted = await ask(self._requests, _Acted, "screen.act", _act_args(attempt))
        except HostRequestError as exc:
            sentence = run.host_failed(exc)
            return _Result(f"{_NO_ANSWER}\n{untrusted(attempt.kind, {}, sentence)}",
                           await self._look_once(run))
        run.host_errors = 0
        if not acted.ok:
            return await self._not_done(run, attempt, acted)
        run.refusals = 0
        attempt.result = "done"
        if attempt.kind == "type":
            _note_typed(run, attempt)
        after = await self._look_after(run, attempt)
        if after is None:
            return _Result(_WAS_DONE)
        run.look = after
        if before is None or is_changed(
                before, after, with_places=attempt.kind == "scroll"):
            run.unchanged, run.why_stuck = 0, ""
            note_deliveries(run)
            return _Result(_IS_SHOWN if run.steps in run.shown_as_sent else _WAS_DONE, after)
        attempt.result = "no_change"
        run.why_stuck = why_stuck(_record(run, attempt), "")
        self._count_unchanged(run)
        return _Result(_NO_CHANGE, after)

    @staticmethod
    def _remember_sending(run: ScreenRun, attempt: _Attempt) -> None:
        look = attempt.look
        if look is None or attempt.card is None or attempt.card.kind != "send":
            return
        field = _written_field(run, attempt.step, look)
        if field is not None and attempt.kind in _SENDING_ACTIONS:
            run.sends[run.steps] = field, look

    async def _not_done(self, run: ScreenRun, attempt: _Attempt, acted: _Acted) -> _Result:
        reason, sentence = acted.reason, one_line(acted.sentence)
        logger.info("[screen] %s broke off: %s, %s", attempt.kind, reason, sentence)
        is_partly_typed = attempt.kind == "type" and reason in _PAUSES | _STALE
        attempt.result = "uncertain" if is_partly_typed else reason or "not_done"
        said = f"{_NOT_DONE}\n{untrusted(attempt.kind, {}, sentence)}"
        if reason not in _PAUSES:
            run.why_stuck = why_stuck(_record(run, attempt), sentence)
        if reason == "refused":
            return self._refused(run, sentence, said)
        run.refusals = 0
        if reason in _PAUSES:
            await _or_end(self._gate.while_paused())
            said = _PAUSED
        if is_partly_typed:
            after = await self._look_once(run)
            if reason in _STALE:  # a slow app can still show the old text
                await asyncio.sleep(SETTLE_SEC[-1])
                after = await self._look_once(run)
            told = _settle_typing(run, attempt, after, was_paused=reason in _PAUSES)
            if reason in _STALE:
                before = attempt.look
                if before and after and not is_changed(before, after):
                    self._count_unchanged(run)
                else:
                    run.unchanged = 0
            return _Result(f"{said}\n{told}", after)
        if reason in _PAUSES:
            return _Result(said, await self._look_once(run))
        if reason not in _STALE:
            self._count_unchanged(run)
            return _Result(said, await self._look_once(run))
        before = run.look
        after = await self._look_once(run)
        if before is not None and after is not None and not is_changed(before, after):
            self._count_unchanged(run)
        else:
            run.unchanged = 0
        return _Result(said, after)

    @staticmethod
    def _refused(run: ScreenRun, sentence: str, said: str) -> _Result:
        run.refusals += 1
        if run.refusals >= _MAX_REFUSALS:
            raise RunFailed(sentence)
        return _Result(said, has_looked=False)

    @staticmethod
    def _count_unchanged(run: ScreenRun) -> None:
        run.unchanged += 1
        if run.unchanged >= _MAX_UNCHANGED:
            raise RunFailed(run.why_stuck)

    # ------------------------------------------------------------ looking

    async def _look_once(self, run: ScreenRun) -> Observation | None:
        """At whatever is in front now. None when that can't be looked at; ids from before
        must then not be used."""
        run.look = None
        try:
            run.look = await look_at(self._requests)
        except HostRequestError as exc:
            raise_if_stopped(exc)
        return run.look

    async def _look_after(self, run: ScreenRun, attempt: _Attempt) -> Observation | None:
        """The window once the step shows an effect, or as it still is after a while. The last
        look is at the app in front, since a link can open another one."""
        before = attempt.look
        app = attempt.app
        if attempt.kind != "open_app" and before is not None:
            app = before.app.bundle_id or before.app.name
        latest: Observation | None = None
        run.look = None
        for at, delay in enumerate(SETTLE_SEC, start=1):
            await asyncio.sleep(delay)
            try:
                latest = await look_at(self._requests, "" if at == len(SETTLE_SEC) else app)
            except HostRequestError as exc:
                raise_if_stopped(exc)
                continue
            if before is None or is_changed(
                    before, latest, with_places=attempt.kind == "scroll"):
                break
        return latest


async def _or_end(asked: Awaitable[_T]) -> _T:
    """For what a run can't go on without: a failure ends it."""
    try:
        return await asked
    except HostRequestError as exc:
        raise_if_stopped(exc)
        raise RunFailed(one_line(str(exc))) from exc


def _is_in_secure_field(attempt: _Attempt) -> bool:
    if attempt.look is None or attempt.kind not in ("type", "key"):
        return False
    element = (focused_element(attempt.look) if attempt.kind == "key"
               else element_by_id(attempt.look, attempt.step["element_id"]))
    return element is not None and element.secure


def _check_text(step: dict[str, object], element: Element) -> None:
    """What the helper would refuse in any case, found before the user is asked."""
    if element.secure:
        return  # refused with its own sentence
    if not is_editable(element):
        raise UnusableReply(_NOT_A_FIELD, step)
    if _LINE_BREAK.search(str(step["text"])) and element.role != "AXTextArea":
        raise UnusableReply(_NO_LINE_BREAK, step)


def _for_the_log(changes: Mapping[str, str]) -> list[str]:
    return [f"{name} ({detail})" if detail else name for name, detail in changes.items()]


def _doubt_about(elsewhere: Mapping[str, str]) -> str:
    if not elsewhere:
        return ""
    return f"{_NOT_SURE_IT_IS_THE_SAME}." if _is_only_a_doubt(elsewhere) else _MOVED_WHILE_CHECKING


def _both(one: Mapping[str, str], other: Mapping[str, str]) -> dict[str, str]:
    """A doubt says nothing beside a change that was seen."""
    changes = {**one, **other}
    return {name: detail for name, detail in changes.items() if name != DOUBT} or changes


def _why_again(
    approved: ApprovalCard, card: ApprovalCard, elsewhere: Mapping[str, str], beside: str,
) -> str:
    """All the reasons: the next approval settles only what its card named."""
    is_send, has_doubt = approved.kind == "send", _is_only_a_doubt(elsewhere)
    reasons = []
    is_other_card = card.fingerprint() != approved.fingerprint()
    if card.content != approved.content or not elsewhere and (is_other_card or not beside):
        reasons.append(_MESSAGE_CHANGED if is_send and is_other_card else _CHANGED)
    if elsewhere:
        reasons.append(_NOT_SURE_IT_IS_THE_SAME if has_doubt else _ELSEWHERE)
    why = " and ".join(reasons)
    note = f"{why}, so nothing" if why else "nothing"
    note = f"{note[0].upper()}{note[1:]} was {'sent' if is_send else 'done'}."
    return " ".join(filter(None, (
        note, beside, "Please check it once more." if has_doubt else "")))


def _with_note(card: ApprovalCard, note: str) -> ApprovalCard:
    return replace(card, note=" ".join(part for part in (note, card.note) if part))


def _act_args(attempt: _Attempt) -> dict[str, object]:
    """The step as the desktop app takes it (apps/desktop/src/screen/ops.ts)."""
    step, look = attempt.step, attempt.look
    if attempt.kind == "open_app":
        return {"action": "open", "app": step["app"]}
    assert look is not None and look.observation is not None  # checked before the attempt
    args: dict[str, object] = {"action": attempt.kind, "observation": look.observation}
    if attempt.kind == "key":
        return {**args, "key": step["keys"]}
    if attempt.kind == "click_at":
        return {**args, "action": "click", "x": step["x"], "y": step["y"]}
    args["element"] = step["element_id"]
    if attempt.kind == "type":
        args |= {"text": step["text"], "replace": bool(step.get("replace"))}
    elif attempt.kind == "scroll":
        args["direction"] = step["direction"]
    return args


def _opens_an_address(attempt: _Attempt) -> bool:
    """Return in an address bar, which never sends a draft."""
    if attempt.kind != "key" or attempt.look is None:
        return False
    chord, field = parse_chord(attempt.step["keys"]), focused_element(attempt.look)
    return (chord is not None and chord.key == "return" and field is not None
            and is_address_bar(attempt.look, field))


def _effect_of(run: ScreenRun, step: dict[str, object], look: Observation) -> Effect:
    return raised_if_it_may_pay(
        classify(step, look, run.typed, _draft_app(run)), step, look, run.typed)


def _draft_app(run: ScreenRun) -> str | None:
    """The app in which the latest draft was typed, unless an approved step that by its name sends,
    posts, buys or deletes was carried out there since. Any other can be the "Next" of a form."""
    if run.drafted_at is None:
        return None
    app = next((action.app for action in run.actions if action.step == run.drafted_at), None)
    is_let_go = any(
        action.app == app and action.step > run.drafted_at and action.result == "done"
        and action.step in run.sending_steps for action in sent_steps(run.actions))
    return None if is_let_go else app


def _typed_field(attempt: _Attempt) -> tuple[Observation, Element]:
    assert attempt.look is not None  # checked before the attempt
    field = element_by_id(attempt.look, attempt.step["element_id"])
    assert field is not None
    return attempt.look, field


def _field_id(attempt: _Attempt) -> str:
    """Tells the field of a typing step from every other. Empty when typing there again leaves
    open what the first try did: a line break can have sent it."""
    if attempt.kind != "type" or "\n" in str(attempt.step["text"]):
        return ""
    look, field = _typed_field(attempt)
    place = place_of(field)
    if place is None:
        return ""
    return "|".join((look.app.name, look.window.title or "", field_key(field),
                     f"{place.x},{place.y}"))


def _note_typing(run: ScreenRun, attempt: _Attempt) -> None:
    """Before the text goes out: from now on the field may hold some of it."""
    look, field = _typed_field(attempt)
    attempt.drafted_before = run.drafted_at
    run.last_typed = field_key(field)
    run.typed.setdefault(run.last_typed, "")
    text = str(attempt.step["text"])
    run.typed_texts.append(text)
    if text.strip() and can_hold_a_draft(look, field):
        run.drafted_at = run.steps


def _settle_typing(
    run: ScreenRun, attempt: _Attempt, after: Observation | None, *, was_paused: bool,
) -> str:
    """What came of typing that broke off, read from the field itself. It stays uncertain when
    the field can't be read or holds something else."""
    before, field = _typed_field(attempt)
    alike = [] if after is None or after.app.name != before.app.name else [
        element for element in after.elements if field_key(element) == field_key(field)]
    if after is None or len(alike) != 1:
        return _MAYBE_TYPED
    old, new = read_field(before, field), read_field(after, alike[0])
    if not old.is_complete or not new.is_complete:
        return _MAYBE_TYPED
    text, is_same_window = str(attempt.step["text"]), after.window.title == before.window.title
    if has_same_text(new.text, old.text):
        # In another window the same, often empty, field proves nothing. A line break can have
        # sent the text, and so can the user during a pause: that empties the field again.
        if not is_same_window or was_paused or "\n" in text:
            return _MAYBE_TYPED
        attempt.result = "not_done"
        run.drafted_at = attempt.drafted_before
        return _NONE_TYPED
    is_alone = bool(attempt.step.get("replace")) or not old.text.strip()
    is_only_here = is_same_window or text not in run.typed_texts[:-1]
    if is_alone and is_only_here and has_same_text(new.text, text):
        attempt.result = "done"
        if not was_paused:  # else the user may have written some of it
            _note_typed(run, attempt)
        return _ALL_TYPED
    return _MAYBE_TYPED


def _note_typed(run: ScreenRun, attempt: _Attempt) -> None:
    """Keeps all of what the operator put in the field. Where the user's text stands too, what
    is noted differs from what the field holds, so replacing it asks."""
    look, field = _typed_field(attempt)
    key, text = field_key(field), str(attempt.step["text"])
    present = read_field(look, field)
    is_empty = present.is_complete and not present.text.strip()
    is_own = has_same_text(present.text, run.typed[key])
    if not attempt.step.get("replace") and not is_empty:
        text = run.typed[key] + text if is_own else ""
    run.typed[key] = text
