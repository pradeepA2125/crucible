"""Carrying out the steps that act in the user's apps, one at a time: judge what the step does,
announce it where it has a consequence, act, and look at what came of it.

What sends, deletes or shares is announced for a few seconds in which the user can stop it.
Nothing else stands before it, so what is done then must be exactly what was announced. What may
pay is never done."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.screen.consequence import Consequence, consequence_of, message_to_send, window_of
from agentd.screen.delivery import delivery_of, shows_trouble_later, user_name
from agentd.screen.effects import (
    Effect,
    can_hold_a_draft,
    classify,
    control_names,
    has_open_draft,
    is_row,
    may_end_a_draft,
    parse_chord,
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
    item_of,
    place_of,
    read_field,
    row_of,
    texts_inside,
)
from agentd.screen.recipients import who_gets_it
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
from agentd.screen.summary import NEEDS_COUNTDOWN, sent_steps, why_stuck

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

DRIVE_OFF_TIMEOUT_SEC = 2.0
_SHORT_TEXT = 300
COUNTDOWN_SEC = 3  # to stop it before something is sent, deleted or shared
# When to look for the effect of an action, each after the one before: many apps need a moment.
SETTLE_SEC = (0.0, 0.4, 1.0)
_MAX_UNCHANGED = 2
_MAX_REFUSALS = 2
_MAX_EXPIRED = 2  # countdowns for one control after which the window had changed
_MAX_TARGET_CHARS = 60
# This much of a typed text in a label is taken for an excerpt of it.
_TELLING_WORDS = 3
_TELLING_CHARS = 8

SECURE_FIELD = "I can't type into password fields."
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
# What is drawn can change without the listing.
_ONLY_THE_PICTURE_TELLS = (
    "The step was carried out. The listing shows no change, which says nothing of what is drawn: "
    "look at the picture before you go on.")
_ON_A_SPOT = ("click_at", "drag")
_NO_ANSWER = ("No answer came, so it isn't known whether the step happened. Don't repeat it. "
              "Check the listing first.")
_PAUSED = ("Not carried out: the user took over for a while, or a password was being entered. "
           "The window may be another one now. Decide again what to do.")
_NOT_DONE = "Not carried out. The app says:"
_ALL_TYPED = "The whole text is in the field, so don't type it again."
_NONE_TYPED = "Nothing was typed: the field is as it was."
_MAYBE_TYPED = "Part of the text may have been typed. Check the field."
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


class DrivingGate(Protocol):
    """The user's side of a run. Any method may raise RunFailed or RunStopped, with the sentence
    the user hears, to end it. A HostRequestError ends it too."""

    async def while_paused(self) -> None:
        """Return once the user has given the control back."""


class _Presence(BaseModel):
    is_there: bool  # false while the Mac is locked or somebody else is using it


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
    consequence: Consequence | None = None  # of a step that was announced

    @property
    def kind(self) -> str:
        return str(self.step["type"])


@dataclass(frozen=True)
class _Result:
    words: str
    look: Observation | None = None
    has_looked: bool = True


# ---------------------------------------------------------------- comparing looks


def _same_control(before: Observation, element: Element, after: Observation) -> Element | None:
    """The same control in a later look, where its id can be another one's. Without a name, or
    where several are called the same, it is the one in the same place and in the same entry."""
    later = equal_controls(before, element, after)
    is_named = bool(control_names(element) or texts_inside(before, element))
    if is_named and len(later) == 1 and len(equal_controls(before, element, before)) == 1:
        return later[0]
    entry = _entry_of(before, element)
    there = [each for each in later
             if _is_same_place(place_of(each), place_of(element))
             and _entry_of(after, each) == entry]
    return there[0] if len(there) == 1 else None


def _entry_of(look: Observation, element: Element) -> str:
    row = row_of(look, element)
    return item_of(look, row).text if row is not None else ""


def _is_same_place(one: Rect | None, other: Rect | None) -> bool:
    if one is None or other is None:
        return False
    return all(abs(a - b) <= 1 for a, b in (
        (one.x, other.x), (one.y, other.y), (one.width, other.width),
        (one.height, other.height)))


def _is_same_focus(before: Observation, after: Observation) -> bool:
    """Whether a key still acts on the same thing."""
    old, new = focused_element(before), focused_element(after)
    if old is None or new is None:
        return old is new
    if old.role in LIST_ROLES:
        return is_same_list(old, before, new, after)
    if not is_editable(old):  # Return and Space press it
        found = _same_control(before, old, after)
        return found is not None and found.id == new.id
    return field_key(old) == field_key(new)


def _written_field(run: ScreenRun, step: dict[str, object], look: Observation) -> Element | None:
    """The field with the message that the step sends, where that is known."""
    if step["type"] == "key":
        field = focused_element(look)
    else:
        element = element_by_id(look, step["element_id"])
        field = (message_to_send(look, element, run.last_typed, run.typed)
                 if element is not None else None)
    return (field if field is not None and is_editable(field)
            and not is_address_bar(look, field) else None)


def _still_the_same(
    run: ScreenRun, consequence: Consequence, step: dict[str, object], before: Observation,
    after: Observation,
) -> dict[str, object] | None:
    """The step for the later look, when it is still for what was announced: the same window, the
    same people and text, the same control. Whatever else moved doesn't matter."""
    if after.observation is None or window_of(before) != window_of(after):
        return None
    if step["type"] == "key":
        moved = step if _is_same_focus(before, after) else None
    else:
        element = element_by_id(before, step["element_id"])
        same = _same_control(before, element, after) if element is not None else None
        moved = {**step, "element_id": same.id} if same is not None else None
    if moved is None:
        return None
    if consequence.kind != "send":  # what is selected may be what it deletes
        is_same = consequence_of(moved, after, run.typed, run.last_typed) == consequence
        return moved if is_same else None
    field = _written_field(run, step, before)
    if field is None:
        return moved
    later = _written_field(run, moved, after)
    if (later is None or field_key(later) != field_key(field)
            or who_gets_it(before, field) != who_gets_it(after, later)):
        return None
    return moved if has_same_text(
        read_field(before, field).text, read_field(after, later).text) else None


def _announcement(attempt: _Attempt, consequence: Consequence) -> str:
    """For the strip: what the countdown is for."""
    doing = {"send": "Sending", "delete": "Deleting", "share": "Sharing"}.get(consequence.kind)
    if consequence.kind == "replace":
        return "Replacing the text"
    return f"{doing} in {attempt.app}" if doing else _doing(attempt)


def _count_expired(run: ScreenRun, attempt: _Attempt) -> None:
    """The window changed during the countdown. The second time for the same control ends the
    run: a window that keeps changing would go on announcing."""
    control = _control(attempt)
    run.expired[control] += 1
    if run.expired[control] < _MAX_EXPIRED:
        return
    more = "Nothing more" if sent_steps(run.actions) else "Nothing"
    raise RunFailed(f"The window keeps changing, so I stopped before {_acting_on(attempt)}. "
                    f"{more} was sent.")


def _is_in_a_conversation(look: Observation, field: Element) -> bool:
    """Or in a document. The address bar belongs to neither."""
    return is_editable(field) and not is_address_bar(look, field)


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
    """What the user sees while the step is carried out. It is on the
    strip, so a name that may be a message's text is replaced by the kind of control."""
    control = name_or_kind(attempt.target, attempt.role)
    return {
        "press": f"Pressing {control}",
        "type": f"Typing into {control}",
        "key": f"Pressing {attempt.target}",
        "click_at": f"Clicking in {attempt.app}",
        "drag": f"Dragging in {attempt.app}",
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
                        attempt.result, attempt.role, _field_id(attempt))


class Driver:
    def __init__(self, requests: HostRequests, gate: DrivingGate,
                 on_action: Callable[[ActionRecord], None] | None = None) -> None:
        self._requests = requests
        self._gate = gate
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
            result = (await self._on_a_spot(run, attempt) if attempt.kind in _ON_A_SPOT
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
        if attempt.consequence is not None and attempt.result in CARRIED_OUT:
            run.so_far.done.append(attempt.consequence)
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
        if kind in _ON_A_SPOT:
            return self._for_a_spot(run, step, look, app)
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

    def _for_a_spot(
        self, run: ScreenRun, step: dict[str, object], look: Observation, app: str,
    ) -> _Attempt:
        """A spot of the picture. Where the listing has a control, the step is a press on it, with
        all that goes for one."""
        def on_screen(x: str, y: str) -> tuple[float, float]:
            picture = run.picture
            point = (picture.on_screen(float(str(step[x])), float(str(step[y])))
                     if picture is not None and picture.observation == look.observation else None)
            if point is None:
                raise UnusableReply(_NOT_IN_THE_PICTURE, step)
            return point

        point, is_drag = on_screen("x", "y"), step["type"] == "drag"
        control = control_at(look, point)
        if control is not None and not is_drag:
            return self._attempt_for(run, {
                "type": "press", "element_id": control.id,
                "effect": step["effect"]})
        declared = str(step["effect"])
        # An entry of a list can be dropped into a bin or a shared folder. A drag sends no draft.
        is_serious = (declared in NEEDS_COUNTDOWN or asks_for_money(look)
                      or (control is not None and is_row(control) if is_drag
                          else has_open_draft(look, run.typed, _draft_app(run))))
        effect: Effect = "destructive" if declared == "destructive" else (
            "outward" if is_serious else "write")
        step = {**step, "x": point[0], "y": point[1]}
        if is_drag:
            step["to_x"], step["to_y"] = on_screen("to_x", "to_y")
        return _Attempt(step, look, effect, app, "", DRAWN)

    async def _on_a_spot(self, run: ScreenRun, attempt: _Attempt) -> _Result:
        """Nothing says what is drawn there, so what the model says it does decides."""
        look = attempt.look
        assert look is not None  # checked before the attempt
        if attempt.effect in NEEDS_COUNTDOWN:
            if asks_for_money(look):
                attempt.result = "left_to_user"
                return _Result(_LEFT_TO_USER, look)
            fresh = await self._count_down(run, attempt, _doing(attempt), look)
            if window_of(fresh) != window_of(look):
                return _Result(_CHANGED_MEANWHILE, fresh)
            attempt.look = fresh
        return await self._act(run, attempt)

    async def _announce_first(self, run: ScreenRun, attempt: _Attempt) -> _Result | None:
        """Say what is about to happen and give the user time to stop it. None when it may go on.
        Paying is left to the user."""
        look = attempt.look
        assert look is not None  # only opening an app goes without, and that has no consequence
        consequence = consequence_of(attempt.step, look, run.typed, run.last_typed)
        if consequence.pays:
            attempt.result = "left_to_user"
            return _Result(_LEFT_TO_USER, look)
        if consequence.kind in ("send", "share") and any(
                map(consequence.is_repeat_of, run.so_far.done)):
            attempt.result = "not_repeated"
            return _Result(_SENT_BEFORE, look)
        if consequence.kind == "replace" and len(consequence.text) <= _SHORT_TEXT:
            return None  # a few words in a field: nothing goes out, and undo brings them back
        logger.info("[screen] counting down: %s", consequence.kind)
        fresh = await self._count_down(run, attempt, _announcement(attempt, consequence), look)
        step = _still_the_same(run, consequence, attempt.step, look, fresh)
        if step is None:
            _count_expired(run, attempt)
            return _Result(_CHANGED_MEANWHILE, fresh)
        attempt.step, attempt.look = step, fresh
        attempt.consequence = consequence_of(step, fresh, run.typed, run.last_typed)
        if attempt.consequence.pays:
            attempt.result = "left_to_user"
            return _Result(_LEFT_TO_USER, fresh)
        return None

    async def _count_down(
        self, run: ScreenRun, attempt: _Attempt, doing: str, look: Observation,
    ) -> Observation:
        """The window as it is when the time is over. Stopping ends the run from outside."""
        await self._make_sure_of_the_user(attempt)
        for left in range(COUNTDOWN_SEC, 0, -1):
            run.announce(f"{doing} in {left}…")
            await asyncio.sleep(1)
        # The answer also waits for words the user has just begun: they may be "stop".
        await self._make_sure_of_the_user(attempt)
        run.look = await look_at(self._requests, look.app.bundle_id or look.app.name)
        return run.look

    async def _make_sure_of_the_user(self, attempt: _Attempt) -> None:
        if not (await _or_end(ask(self._requests, _Presence, "screen.presence", {}))).is_there:
            attempt.result = "not_done"
            raise RunStopped(_NOBODY_THERE)

    async def _attempt(self, run: ScreenRun, attempt: _Attempt) -> _Result:
        if _is_in_secure_field(attempt):
            attempt.result = "secure_field"
            return self._refused(run, SECURE_FIELD, SECURE_FIELD)
        if attempt.effect in NEEDS_COUNTDOWN:
            try:
                held_back = await self._announce_first(run, attempt)
            except HostRequestError as exc:
                sentence = run.host_failed(exc)
                return _Result(f"{_NOT_DONE}\n{untrusted(attempt.kind, {}, sentence)}")
            if held_back is not None:
                return held_back
        return await self._act(run, attempt)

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
                before, after, with_places=attempt.kind in ("scroll", *_ON_A_SPOT)):
            run.unchanged, run.why_stuck = 0, ""
            note_deliveries(run)
            return _Result(_IS_SHOWN if run.steps in run.shown_as_sent else _WAS_DONE, after)
        attempt.result = "no_change"
        if attempt.kind in _ON_A_SPOT:
            return _Result(_ONLY_THE_PICTURE_TELLS, after)
        run.why_stuck = why_stuck(_record(run, attempt), "")
        self._count_unchanged(run)
        return _Result(_NO_CHANGE, after)

    @staticmethod
    def _remember_sending(run: ScreenRun, attempt: _Attempt) -> None:
        look, consequence = attempt.look, attempt.consequence
        if look is None or consequence is None or consequence.kind != "send":
            return
        field = _written_field(run, attempt.step, look)
        if field is not None:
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
    if attempt.kind == "drag":
        return {**args, "x": step["x"], "y": step["y"], "toX": step["to_x"], "toY": step["to_y"]}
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
    """The app in which the latest draft was typed, unless a step that by its name sends,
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
