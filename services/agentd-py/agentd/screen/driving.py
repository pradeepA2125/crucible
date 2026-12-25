"""Carrying out the steps that act in the user's apps, one at a time: hear what the step does
(judging.py), announce it where it sends or loses something, act, and look at what came of it.

What is announced can be stopped for a few seconds. Nothing else stands before it, so the window
must then still hold what it held: the same texts, the same control. What pays is never done."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from typing import Protocol, TypeVar

from pydantic import BaseModel

from agentd.driver.requests import HostRequestError, HostRequests
from agentd.screen.judging import Judge
from agentd.screen.names import DRAWN, name_or_kind, repeatable_name
from agentd.screen.pictures import control_at
from agentd.screen.prompts import (
    UNKNOWN_ELEMENT,
    Effect,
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
    selected_items,
    texts_inside,
    without_unread_count,
)
from agentd.screen.run import (
    CARRIED_OUT,
    ActionRecord,
    Content,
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
from agentd.screen.summary import NEEDS_COUNTDOWN, why_stuck, with_consequence

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

DRIVE_OFF_TIMEOUT_SEC = 2.0
_SHORT_TEXT = 300  # undo brings that much back
COUNTDOWN_SEC = 3  # to stop it before something is sent, deleted or shared
# When to look for the effect of an action, each after the one before: many apps need a moment.
SETTLE_SEC = (0.0, 0.4, 1.0)
_QUICK_SEC = (0.0, 0.15)  # before the next step of a list, for what a listing may not show
_MAX_FAILED = 3  # of one control
_MAX_UNCHANGED = 3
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
_WAS_SENT = f"{_WAS_DONE} Look whether it went out before you say so."
_NO_CHANGE = ("The step was carried out, but nothing in the window changed. Don't repeat it "
              "unless there is a reason to expect something else.")
# What is drawn can change without the listing.
_ONLY_THE_PICTURE_TELLS = (
    "The step was carried out. The listing shows no change, which says nothing of what is drawn: "
    "look at the picture before you go on.")
_CLICK_IT = ("Some controls ignore being pressed this way. If the picture shows it, click it "
             "there with click_at: that is a real click.")
_MOVES = ("scroll", "window")  # they may change only where things are
_ON_A_SPOT = ("click_at", "drag")
_ON_WHAT_IS_DRAWN = (*_ON_A_SPOT, "type_at_cursor")
_RETURN_IS_A_STEP = "Leave the line break out: Return is a step of its own."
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
_COMES_ALONE = (
    "Not carried out: what sends, loses or pays something isn't done from a list. If it is right, "
    "send it as a step of its own.")
_LIST_ENDED = "The rest of the list was not carried out. Go on from the listing."
_NOT_THE_SAME = "The window changed after that."
_NOT_FOUND = "Not carried out: that control isn't there any more."
_CHANGED_MEANWHILE = (
    "Not carried out: the window changed right before it. Look at the listing and decide again.")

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
    is_listed: bool = False  # part of a list of steps
    is_followed: bool = False  # and another one comes after it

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
    is_named = bool((element.label or element.value or "").strip() or texts_inside(before, element))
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


def content_of(look: Observation) -> Content:
    """Without the address bar, which changes by itself."""
    texts = [(field_key(field), "".join(read_field(look, field).text.split()))
             for field in look.elements
             if is_editable(field) and not field.secure and not is_address_bar(look, field)]
    return Content(
        (look.app.bundle_id or look.app.name,
         one_line(without_unread_count(look.window.title or ""))),
        tuple((name, text) for name, text in texts if text),
        tuple(item.text for item in selected_items(look)))


def _still_the_same(
    attempt: _Attempt, before: Observation, after: Observation,
) -> dict[str, object] | None:
    """The step for the later look, when that still holds what was announced. Whatever else moved
    doesn't matter."""
    old, new, step = content_of(before), content_of(after), attempt.step
    # What is selected may be what gets lost. For a message it says nothing.
    if after.observation is None or (old.window, old.fields) != (new.window, new.fields) or (
            attempt.effect == "loses" and old.selected != new.selected):
        return None
    if attempt.kind in _ON_A_SPOT:
        return step
    if attempt.kind in ("key", "type_at_cursor"):
        return step if _is_same_focus(before, after) else None
    element = element_by_id(before, step["element_id"])
    same = _same_control(before, element, after) if element is not None else None
    return {**step, "element_id": same.id} if same is not None else None


def _announcement(attempt: _Attempt) -> str:
    """For the strip: what the countdown is for."""
    if attempt.kind == "type":
        return "Replacing the text"
    return f"{'Sending' if attempt.effect == 'sends' else 'Deleting'} in {attempt.app}"


def _count_expired(run: ScreenRun, attempt: _Attempt) -> None:
    """The window changed during the countdown. The second time for the same control ends the
    run: a window that keeps changing would go on announcing."""
    control = _control(attempt)
    run.expired[control] += 1
    if run.expired[control] < _MAX_EXPIRED:
        return
    more = "Nothing more" if with_consequence(run.actions) else "Nothing"
    raise RunFailed(f"The window keeps changing, so I stopped before {_acting_on(attempt)}. "
                    f"{more} was sent.")


def _control(attempt: _Attempt) -> tuple[str, str, str]:
    return attempt.kind, attempt.role, attempt.target


def _identity(element: Element) -> tuple[object, ...]:
    return element.role, element.label, place_of(element)


def _whole_target(attempt: _Attempt) -> tuple[object, ...]:
    """The control with its place, since many have no name."""
    step, look = attempt.step, attempt.look
    element = element_by_id(look, step.get("element_id")) if look else None
    place = place_of(element) if element else (step.get("x"), step.get("y"))
    return (*_control(attempt), attempt.app, place)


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
        "type_at_cursor": f"Typing in {attempt.app}",
        "click_at": f"Clicking in {attempt.app}",
        "drag": f"Dragging in {attempt.app}",
        "scroll": "Scrolling",
        "window": f"Changing the window of {attempt.app}",
    }.get(attempt.kind, f"Opening {attempt.app}")


def _record(run: ScreenRun, attempt: _Attempt) -> ActionRecord:
    return ActionRecord(run.steps, attempt.kind, attempt.effect, attempt.app, attempt.target,
                        attempt.result, attempt.role)


class Driver:
    def __init__(self, requests: HostRequests, gate: DrivingGate, judge: Judge,
                 on_action: Callable[[ActionRecord], None] | None = None) -> None:
        self._requests = requests
        self._gate = gate
        self._judge = judge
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
        """Do one acting step, or a list of them, and record what came of it in the history."""
        if step["type"] == "several":
            words, look, has_looked = await self._several(run, step)
        else:
            attempt = self._attempt_for(run, step)
            result = await self._do(run, step, attempt)
            words, look, has_looked = result.words, result.look, result.has_looked
        listing = ""
        if look is not None:
            words = f"{words} {_LISTING}"
            listing = untrusted("observe", {}, render_observation(look, for_acting=True))
        elif has_looked:
            words = f"{words}\n{_NO_LISTING}"
        run.record(step, str(step["type"]), words, listing)

    async def _several(
        self, run: ScreenRun, reply: dict[str, object],
    ) -> tuple[str, Observation | None, bool]:
        """Steps the model chose together, from one listing. After each the window is looked at,
        and the list ends as soon as it isn't what the next step was chosen for."""
        steps, chosen_from = reply["steps"], run.look
        assert isinstance(steps, list)  # checked with the reply
        told: list[str] = []
        result = _Result("", run.look)
        for at, step in enumerate(steps, 1):
            try:
                now = _as_listed_now(step, chosen_from, run.look) if at > 1 else step
                attempt = self._attempt_for(run, now)
            except UnusableReply as exc:
                if at == 1:
                    raise UnusableReply(str(exc), reply) from exc
                told.append(f"{at}. {exc}")
                break
            attempt.is_listed, attempt.is_followed = len(steps) > 1, at < len(steps)
            result = await self._do(run, now, attempt)
            told.append(f"{at}. {result.words}")
            if attempt.is_followed and not _may_go_on(run, attempt, chosen_from, result.look):
                if attempt.result in CARRIED_OUT:
                    told.append(_NOT_THE_SAME)
                break
        if at < len(steps):
            told.append(_LIST_ENDED)
        return "\n".join(told), result.look, result.has_looked

    async def _do(
        self, run: ScreenRun, step: dict[str, object], attempt: _Attempt,
    ) -> _Result:
        """`step` as the model gave it, for a spot in pixels of the picture."""
        try:
            if (attempt.kind in ("press", "key", *_ON_WHAT_IS_DRAWN)
                    and not _is_in_secure_field(attempt)):
                assert attempt.look is not None  # checked before the attempt
                asked = attempt.step if attempt.kind not in _ON_A_SPOT else step
                attempt.effect = await self._judge.effect_of(run, asked, attempt.look)
            return await self._attempt(run, attempt)
        finally:
            self._note(run, attempt)

    def _note(self, run: ScreenRun, attempt: _Attempt) -> None:
        record = _record(run, attempt)
        if attempt.effect == "sends" and attempt.look and attempt.result in CARRIED_OUT:
            run.so_far.sent.append(content_of(attempt.look))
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
            return _Attempt({**step, "app": app}, look, "harmless", app, "")
        if look is None or look.observation is None:
            raise UnusableReply(_LOOK_FIRST, step)
        app = one_line(look.app.name)
        if kind in _ON_A_SPOT:
            return self._for_a_spot(run, step, look, app)
        if kind == "key":
            return _Attempt(step, look, "harmless", app, str(step["keys"]))
        if kind == "window":
            return _Attempt(step, look, "harmless", app, "")
        if kind == "type_at_cursor":
            return self._for_the_cursor(run, step, look, app)
        element = element_by_id(look, str(step["element_id"]).strip())
        if element is None:
            raise UnusableReply(UNKNOWN_ELEMENT, step)
        step = {**step, "element_id": element.id}
        typed = list(run.typed_texts)
        if kind == "type":
            _check_text(step, element)
            typed.append(str(step["text"]))
        effect: Effect = "loses" if kind == "type" and _loses_a_text(run, step, element, look) \
            else "harmless"  # a press is judged before it is carried out
        return _Attempt(
            step, look, effect, app, _target_name(look, element, typed), element.role)

    def _for_the_cursor(
        self, run: ScreenRun, step: dict[str, object], look: Observation, app: str,
    ) -> _Attempt:
        """Typing without a listed field. Where the cursor is in one, that is what is typed into."""
        field = focused_element(look)
        if field is not None and is_editable(field) and not field.secure:
            return self._attempt_for(run, {**step, "type": "type", "element_id": field.id})
        if _LINE_BREAK.search(str(step["text"])):
            raise UnusableReply(_RETURN_IS_A_STEP, step)
        return _Attempt(step, look, "harmless", app, "", DRAWN)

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
        control = None if is_drag else control_at(look, point)
        if control is not None and _identity(control) not in run.unmoved:
            return self._attempt_for(run, {
                "type": "press", "element_id": control.id,
                "effect": step["effect"]})
        step = {**step, "x": point[0], "y": point[1]}
        if control is not None:
            return _Attempt(step, look, "harmless", app,
                            _target_name(look, control, run.typed_texts), control.role)
        if is_drag:
            step["to_x"], step["to_y"] = on_screen("to_x", "to_y")
        return _Attempt(step, look, "harmless", app, "", DRAWN)

    async def _announce_first(self, run: ScreenRun, attempt: _Attempt) -> _Result | None:
        """Say what is about to happen and give the user time to stop it. None when it may go on."""
        look = attempt.look
        assert look is not None  # only opening an app goes without, and that has no consequence
        content = content_of(look)
        if attempt.effect == "sends" and content.fields and any(
                (content.window, content.fields) == (sent.window, sent.fields)
                for sent in run.so_far.sent):
            attempt.result = "not_repeated"
            return _Result(_SENT_BEFORE, look)
        logger.info("[screen] counting down: %s", attempt.effect)
        fresh = await self._count_down(run, attempt, _announcement(attempt), look)
        step = _still_the_same(attempt, look, fresh)
        if step is None:
            _count_expired(run, attempt)
            return _Result(_CHANGED_MEANWHILE, fresh)
        attempt.step, attempt.look = step, fresh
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
        if attempt.is_listed and attempt.effect != "harmless":
            return _Result(_COMES_ALONE, attempt.look)
        if attempt.effect == "pays":
            attempt.result = "left_to_user"
            return _Result(_LEFT_TO_USER, attempt.look)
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
        elif attempt.kind == "type_at_cursor":
            run.typed_texts.append(str(attempt.step["text"]))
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
        run.failed.pop(_whole_target(attempt), None)
        attempt.result = "done"
        if attempt.kind == "type":
            _note_typed(run, attempt)
        after = await self._look_after(run, attempt)
        if after is None:
            return _Result(_WAS_DONE)
        run.look = after
        if before is None or is_changed(
                before, after, with_places=attempt.kind in (*_MOVES, *_ON_WHAT_IS_DRAWN)):
            run.unchanged, run.why_stuck = 0, ""
            return _Result(_WAS_SENT if attempt.effect == "sends" else _WAS_DONE, after)
        attempt.result = "no_change"
        if attempt.kind in _ON_WHAT_IS_DRAWN:
            return _Result(_WAS_DONE if attempt.is_followed else _ONLY_THE_PICTURE_TELLS, after)
        if _is_quick(attempt):  # too early to say that it did nothing
            return _Result(_WAS_DONE, after)
        run.why_stuck = why_stuck(_record(run, attempt), "")
        self._count_unchanged(run)
        return _Result(f"{_NO_CHANGE}{_note_unmoved(run, attempt)}", after)

    async def _not_done(self, run: ScreenRun, attempt: _Attempt, acted: _Acted) -> _Result:
        reason, sentence = acted.reason, one_line(acted.sentence)
        logger.info("[screen] %s broke off: %s, %s", attempt.kind, reason, sentence)
        is_partly_typed = attempt.kind == "type" and reason in _PAUSES | _STALE
        if attempt.kind == "type_at_cursor" and reason in _PAUSES | _STALE:
            attempt.result, is_partly_typed = "uncertain", False
        else:
            attempt.result = "uncertain" if is_partly_typed else reason or "not_done"
        said = f"{_NOT_DONE}\n{untrusted(attempt.kind, {}, sentence)}"
        if reason not in _PAUSES:
            run.why_stuck = why_stuck(_record(run, attempt), sentence)
            # Something else in between, such as opening the app again, doesn't make it work.
            run.failed[_whole_target(attempt)] += 1
            if run.failed[_whole_target(attempt)] >= _MAX_FAILED:
                raise RunFailed(run.why_stuck)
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
            said = f"{said}{_note_unmoved(run, attempt)}"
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
        delays = _QUICK_SEC if _is_quick(attempt) else SETTLE_SEC
        for at, delay in enumerate(delays, start=1):
            await asyncio.sleep(delay)
            try:
                latest = await look_at(self._requests, "" if at == len(delays) else app)
            except HostRequestError as exc:
                raise_if_stopped(exc)
                continue
            if before is None or is_changed(
                    before, latest, with_places=attempt.kind in _MOVES):
                break
        return latest


def _note_unmoved(run: ScreenRun, attempt: _Attempt) -> str:
    """After a press that did nothing: what can be tried instead."""
    if attempt.kind != "press" or run.picture is None or attempt.look is None:
        return ""
    element = element_by_id(attempt.look, attempt.step["element_id"])
    if element is None:
        return ""
    run.unmoved.add(_identity(element))
    return f"\n{_CLICK_IT}"


def _is_quick(attempt: _Attempt) -> bool:
    return attempt.is_followed and attempt.kind in ("key", *_ON_WHAT_IS_DRAWN)


def _as_listed_now(
    step: dict[str, object], chosen_from: Observation | None, now: Observation | None,
) -> dict[str, object]:
    """The step with the id its control has in the latest listing."""
    if "element_id" not in step or not isinstance(step["element_id"], str):
        return step
    element = element_by_id(chosen_from, step["element_id"].strip()) if chosen_from else None
    if element is None or chosen_from is None or now is None:
        raise UnusableReply(UNKNOWN_ELEMENT, step)
    found = _same_control(chosen_from, element, now)
    if found is None:  # a field that was typed into since
        alike = [each for each in now.elements if field_key(each) == field_key(element)
                 and _is_same_place(place_of(each), place_of(element))]
        if len(alike) != 1:
            raise UnusableReply(_NOT_FOUND, step)
        found = alike[0]
    return {**step, "element_id": found.id}


def _dialogs(look: Observation) -> int:
    return sum(each.dialog for each in look.elements)


def _may_go_on(
    run: ScreenRun, attempt: _Attempt, chosen_from: Observation | None, now: Observation | None,
) -> bool:
    """Whether the next step of a list still meets what it was chosen for."""
    if (not chosen_from or not now or not chosen_from.elements or not now.elements
            or attempt.result not in ("done", "no_change")):
        return False
    if attempt.result == "no_change" and not _is_quick(attempt):
        return False
    if (content_of(chosen_from).window != content_of(now).window
            or place_of(chosen_from.elements[0]) != place_of(now.elements[0])
            or _dialogs(chosen_from) != _dialogs(now)):
        return False
    if run.picture is not None and now.observation is not None:
        # The window hasn't moved, so a spot of the picture is still where it was.
        run.picture = replace(run.picture, observation=now.observation)
    return True


async def _or_end(asked: Awaitable[_T]) -> _T:
    """For what a run can't go on without: a failure ends it."""
    try:
        return await asked
    except HostRequestError as exc:
        raise_if_stopped(exc)
        raise RunFailed(one_line(str(exc))) from exc


def _is_in_secure_field(attempt: _Attempt) -> bool:
    if attempt.look is None or attempt.kind not in ("type", "type_at_cursor", "key"):
        return False
    element = (focused_element(attempt.look) if attempt.kind != "type"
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
    if attempt.kind == "type_at_cursor":
        return {**args, "action": "type", "text": step["text"]}
    if attempt.kind == "window":
        return {**args, "state": step["state"]}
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


def _loses_a_text(
    run: ScreenRun, step: dict[str, object], field: Element, look: Observation,
) -> bool:
    """Whether it takes the place of a longer text that isn't the run's own."""
    old = read_field(look, field).text
    return bool(step.get("replace")) and len(old.strip()) > _SHORT_TEXT and not has_same_text(
        old, run.typed.get(field_key(field), ""))


def _typed_field(attempt: _Attempt) -> tuple[Observation, Element]:
    assert attempt.look is not None  # checked before the attempt
    field = element_by_id(attempt.look, attempt.step["element_id"])
    assert field is not None
    return attempt.look, field


def _note_typing(run: ScreenRun, attempt: _Attempt) -> None:
    """Before the text goes out: from now on the field may hold some of it."""
    _, field = _typed_field(attempt)
    run.typed.setdefault(field_key(field), "")
    run.typed_texts.append(str(attempt.step["text"]))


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
