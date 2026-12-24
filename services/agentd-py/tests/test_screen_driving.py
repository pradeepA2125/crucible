"""The screen operator in drive mode: it acts through the desktop app one checked step at a
time, driven here by a scripted model, a scripted app and a scripted user."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from agentd.driver.requests import HostRequestError, HostRequests, HostTimeout
from agentd.private_call import is_private_call
from agentd.providers.openai_native import from_native_input, native_actions, to_native_input
from agentd.screen.effects import Effect
from agentd.screen.operator import ScreenOperator, ScreenOutcome
from agentd.screen.prompts import (
    ScreenMode,
    screen_step_schema,
    screen_system_prompt,
)
from agentd.screen.run import ActionRecord, StepsSoFar
from agentd.screen.summary import claims_effect, finished_summary, is_unbacked_claim

Step = dict[str, object]
Look = dict[str, object]
CHECK = "I can't see it in the chat yet, so please check that it went out."
DRAFT = "Lunch at noon tomorrow"


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 0)
    monkeypatch.setenv("CRUCIBLE_INJECTION_DEFENSE", "1")


def _element(element_id: str, role: str, label: str | None = None, value: str | None = None,
             *, y: int = 0, **over: object) -> dict[str, object]:
    width, height = (1000, 800) if role in ("AXWindow", "AXWebArea") else (300, 40)
    return {"id": element_id, "role": role, "label": label, "value": value, "enabled": True,
            "frame": {"x": 10, "y": y, "width": width, "height": height}, "secure": False,
            "clipped": False, "parent": "e0", **over}


SEND = _element("e2", "AXButton", "Send", y=100)


def _chat(draft: str = "", *more: dict[str, object], focused: str | None = "e1",
          title: str = "Anna", app: str = "Slack", send: dict[str, object] = SEND) -> Look:
    return {"app": {"name": app, "pid": 4}, "window": {"title": title},
            "elements": [_element("e0", "AXWindow", parent=None),
                         _element("e1", "AXTextArea", "Message", draft), send, *more],
            "focused": focused, "truncated": False}


class _Model:
    def __init__(self, *replies: Step | Exception, oneof: bool = False,
                 anyof: bool = False) -> None:
        self._replies = list(replies)
        self.supports_vision = False
        self.supports_oneof_grammar = oneof
        self.supports_anyof_grammar = anyof
        self.payloads: list[dict[str, object]] = []
        self.schemas: list[dict[str, object]] = []
        self.private: list[bool] = []

    async def generate_json(self, **request: Any) -> dict[str, object]:
        self.payloads.append(request["user_payload"])
        self.schemas.append(request["schema"])
        self.private.append(is_private_call())
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def generate_text(self, **request: Any) -> str:
        raise AssertionError("the operator only asks for JSON")


class _Mac(HostRequests):
    """Each look shows the next scripted window, the last one repeating. Each action gets the
    next scripted answer, then `ok`."""

    def __init__(self, *looks: Look | Exception, acts: list[Look | Exception] | None = None,
                 on: Look | Exception | None = None, is_there: bool = True) -> None:
        super().__init__()
        self.is_there = is_there
        self._looks = list(looks)
        self._acts = list(acts or [])
        self._on = on or {}
        self._count = 0
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, op: str, args: dict[str, object]) -> dict[str, object]:
        self.calls.append((op, args))
        answer: Look | Exception = {}
        if op == "screen.observe":
            self._count += 1
            answer = self._looks.pop(0) if len(self._looks) > 1 else self._looks[0]
            if not isinstance(answer, Exception):
                answer = {**answer, "observation": self._count}
        elif op == "screen.presence":
            answer = {"is_there": self.is_there}
        elif op == "screen.act":
            answer = self._acts.pop(0) if self._acts else {"ok": True}
        elif args == {"state": "on"}:
            answer = self._on
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def acts(self) -> list[dict[str, object]]:
        return [args for op, args in self.calls if op == "screen.act"]

    @property
    def drives(self) -> list[object]:
        return [args["state"] for op, args in self.calls if op == "screen.drive"]


class _User:
    """Takes over and hands back at once."""

    def __init__(self) -> None:
        self.pauses = 0

    async def while_paused(self) -> None:
        self.pauses += 1


def _press(element_id: str = "e2", effect: str = "outward") -> Step:
    return {"type": "press", "thought": "t", "element_id": element_id, "effect": effect}


def _type(text: str = DRAFT, element_id: str = "e1", **over: object) -> Step:
    return {"type": "type", "thought": "t", "element_id": element_id, "text": text,
            "effect": "write", **over}


def _key(keys: str, effect: str = "write") -> Step:
    return {"type": "key", "thought": "t", "keys": keys, "effect": effect}


OBSERVE: Step = {"type": "observe", "thought": "t"}


def _done(summary: str = "All set.") -> Step:
    return {"type": "done", "thought": "t", "summary": summary}


async def _run(model: _Model, mac: HostRequests, user: _User | None = None, *,
               mode: ScreenMode = "drive", steps: list[str] | None = None,
               records: list[ActionRecord] | None = None,
               max_steps: int | None = None, utterance: str = "tell Anna lunch is at noon",
               marked: bool = False, so_far: StepsSoFar | None = None,
               earlier_words: Sequence[str] = ()) -> ScreenOutcome:
    operator = ScreenOperator(
        mac, model, "test-model", gate=user or _User(), max_steps=max_steps,
        on_action=(records if records is not None else []).append)
    async with asyncio.timeout(10):
        return await operator.run("Tell Anna about lunch.", utterance, mode,
                                  (steps if steps is not None else []).append, marked=marked,
                                  so_far=so_far, earlier_words=earlier_words)


def _history(model: _Model, call: int = -1) -> list[dict[str, object]]:
    history = model.payloads[call]["conversation_history"]
    assert isinstance(history, list)
    return history


def _result(model: _Model, call: int = -1) -> str:
    entry = _history(model, call)[-1]
    assert entry["role"] == "tool_result"
    return str(entry["content"])


# ------------------------------------------------------------------ approval


@pytest.mark.asyncio
@pytest.mark.parametrize("after", [
    _chat(DRAFT, send=_element("e9", "AXButton", "Emoji")),
    _chat(DRAFT, _element("e3", "AXButton", "Send", y=300),
          send=_element("e2", "AXButton", "Send", y=200)),
    _chat(DRAFT, send=_element("e2", "AXButton", None, y=100)),
])
async def test_a_control_that_cannot_be_found_again_is_not_pressed(after: Look) -> None:
    mac, user = _Mac(_chat(DRAFT), after), _User()
    model = _Model(OBSERVE, _press(), _done("The draft is ready."))
    await _run(model, mac, user)
    assert mac.acts == [] and "the window changed right before it" in _result(model)
    assert "The window now:" in _result(model)


@pytest.mark.asyncio
async def test_an_unnamed_button_must_still_be_in_its_place() -> None:
    for y, count in ((100, 1), (240, 0)):
        mac = _Mac(_chat(DRAFT, send=_element("e2", "AXButton", y=100)),
                   _chat(DRAFT, send=_element("e7", "AXButton", y=y)), _chat())
        await _run(_Model(OBSERVE, _press(), _done()), mac, _User())
        assert len(mac.acts) == count
        assert not count or mac.acts[0]["element"] == "e7"


# ------------------------------------------------------------------ what the app answers


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["window_changed", "gone"])
async def test_after_a_changed_window_it_looks_again_and_does_not_repeat(reason: str) -> None:
    mac = _Mac(_chat(DRAFT), _chat(DRAFT), _chat("Other", title="Bob"),
               acts=[{"ok": False, "reason": reason, "sentence": "The window changed."}])
    records: list[ActionRecord] = []
    model = _Model(OBSERVE, _press(), _done("It is still a draft."))
    await _run(model, mac, _User(), records=records)
    assert len(mac.acts) == 1
    assert "Not carried out" in _result(model) and '"Bob"' in _result(model)
    assert [record.result for record in records] == [reason]


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["paused", "secure_input"])
async def test_a_pause_waits_and_drops_the_action(reason: str) -> None:
    mac = _Mac(_chat(), acts=[{"ok": False, "reason": reason, "sentence": "Paused."}])
    user, model = _User(), _Model(OBSERVE, _type(), _done())
    outcome = await _run(model, mac, user)
    assert user.pauses == 1 and len(mac.acts) == 1 and outcome.state == "done"
    assert [op for op, _ in mac.calls][-3:] == ["screen.act", "screen.observe", "screen.drive"]
    assert "the user took over" in _result(model)
    # Unchanged, but the user could have finished and sent it before Continue.
    assert "Part of the text may have been typed" in _result(model)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["gone", "window_changed"])
@pytest.mark.parametrize(("after", "result", "told"), [
    (_chat("New"), "done", "don't type it again"),
    (_chat("Old"), "not_done", "Nothing was typed"),
    (_chat("Ne"), "uncertain", "Part of the text"),
    (_chat("Old", title="Bob"), "uncertain", "Part of the text"),
    (_chat("New", app="Claude"), "uncertain", "Part of the text")])
async def test_typing_that_broke_off_is_judged_by_the_field(
        after: Look, result: str, told: str, reason: str) -> None:
    mac = _Mac(_chat("Old"), _chat("Old"), after,
               acts=[{"ok": False, "reason": reason, "sentence": "Broke off."}])
    records: list[ActionRecord] = []
    model = _Model(OBSERVE, _type("New", replace=True), _done())
    await _run(model, mac, _User(), records=records)
    assert [record.result for record in records] == [result]
    assert told in _result(model)


BROKE_OFF: Look = {"ok": False, "reason": "window_changed", "sentence": "It changed."}


@pytest.mark.asyncio
async def test_a_text_with_a_line_break_can_have_been_sent_line_by_line() -> None:
    records: list[ActionRecord] = []
    model = _Model(OBSERVE, _type("Hi\nAnna"), _done())
    await _run(model, _Mac(_chat(), acts=[BROKE_OFF]), records=records)
    assert records[0].result == "uncertain" and records[0].field_id == ""
    assert "Part of the text" in _result(model)


@pytest.mark.asyncio
async def test_a_slow_app_gets_time_to_show_the_text() -> None:
    mac, records = _Mac(_chat(), _chat(), _chat(DRAFT), acts=[BROKE_OFF]), []
    await _run(_Model(OBSERVE, _type(), _done()), mac, records=records)
    assert [record.result for record in records] == ["done"]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [DRAFT, "Hi\nAnna"])
async def test_typing_that_never_gets_through_stops_the_run(text: str) -> None:
    mac = _Mac(_chat(), acts=[BROKE_OFF] * 9)
    outcome = await _run(_Model(OBSERVE, *[_type(text)] * 9), mac)
    assert outcome.state == "failed" and len(mac.acts) == 2


@pytest.mark.asyncio
async def test_a_text_that_was_not_typed_is_no_draft() -> None:
    mac = _Mac(_chat(DRAFT), _chat(DRAFT), _chat(), acts=[{"ok": True}, BROKE_OFF])
    model = _Model(OBSERVE, _press(), _type("Bye"), _done("I sent the message."))
    outcome = await _run(model, mac, _User())
    assert outcome.summary == f"I pressed “Send” in Slack. {CHECK}"


def test_a_retry_that_worked_leaves_no_doubt() -> None:
    def typed(step: int, result: str, field_id: str = "a") -> ActionRecord:
        return ActionRecord(step, "type", "destructive", "TextEdit", "Text", result, "AXTextArea",
                            field_id)
    tries = [typed(2, "uncertain"), typed(4, "uncertain"), typed(6, "done")]
    heard = finished_summary("It reads: Two.", tries, drafted_at=6, is_draft_untouched=True)
    assert heard == "It reads: Two."
    assert "can't tell" in finished_summary("", tries[:2], drafted_at=4)
    for other, again in (("b", "a"), ("", "")):  # another field, and one not known
        assert "can't tell" in finished_summary(
            "", [typed(2, "uncertain", other), typed(6, "done", again)], drafted_at=6)
    # A press can have happened twice.
    sends = [ActionRecord(at, "press", "outward", "Mail", "Send", result, "AXButton")
             for at, result in ((2, "uncertain"), (3, "done"))]
    assert "can't tell whether it worked" in finished_summary("Hm.", sends, drafted_at=None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "says_so"), [(DRAFT, False), (f"{DRAFT}\nAnna", True)])
async def test_a_text_that_nothing_followed_is_not_said_to_be_unsent(
        text: str, says_so: bool) -> None:
    mac = _Mac(_chat(), _chat(text))
    outcome = await _run(_Model(OBSERVE, _type(text), _done("The note is there.")), mac)
    assert ("nothing was sent" in outcome.summary) is says_so
    # A step after it could have.
    mac = _Mac(_chat(), _chat(text), _chat(text, focused="e2"))
    outcome = await _run(_Model(OBSERVE, _type(text), _key("tab"), _done("Ready.")), mac)
    assert "nothing was sent" in outcome.summary


@pytest.mark.asyncio
async def test_two_steps_without_effect_stop_the_run() -> None:
    mac, records = _Mac(_chat()), []
    wait: Step = {"type": "wait", "thought": "t", "seconds": 1}
    model = _Model(OBSERVE, _press("e1", "write"), wait, _key("tab"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("agentd.screen.operator.asyncio.sleep", _instant)
        outcome = await _run(model, mac, records=records)
    assert outcome == ScreenOutcome(
        "failed", "I had to stop: I pressed “tab” in Slack, but nothing changed there.", 4)
    assert "nothing in the window changed" in _result(model, 2)
    assert [record.result for record in records] == ["no_change", "no_change"]
    # Each action is looked for three times, the last time in whatever app is in front.
    looks = [args for op, args in mac.calls if op == "screen.observe"]
    assert looks == [{}, {"app": "Slack"}, {"app": "Slack"}, {}, {"app": "Slack"},
                     {"app": "Slack"}, {"app": "Slack"}, {}]


@pytest.mark.asyncio
async def test_an_effect_in_between_starts_the_count_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agentd.screen.operator.asyncio.sleep", _instant)
    tab, wait = _key("tab"), {"type": "wait", "thought": "t", "seconds": 1}
    same, other = [_chat()] * 4, [_chat("x")] * 4
    # By an action, and by an effect that only shows after a wait.
    for between in (tab, wait):
        mac, records = _Mac(*same, *other), []
        outcome = await _run(_Model(OBSERVE, tab, between, tab, _done()), mac, records=records)
        assert outcome.state == "done"
        assert [record.result for record in records if record.result == "no_change"] == [
            "no_change"] * 2


async def _instant(_seconds: float) -> None:
    return None


@pytest.mark.asyncio
async def test_a_late_effect_and_a_moved_cursor_and_a_scrolled_list_are_changes() -> None:
    row = _element("e3", "AXRow", "Mail 1", y=200)
    moved = _element("e3", "AXRow", "Mail 1", y=20)
    scroll: Step = {"type": "scroll", "thought": "t", "element_id": "e3", "direction": "down"}
    mac = _Mac(_chat("", row, focused=None), _chat("", row, focused=None),
               _chat("", row), _chat("", moved), _chat("", moved))
    records: list[ActionRecord] = []
    await _run(_Model(OBSERVE, _press("e1", "write"), scroll, _done()), mac, records=records)
    assert [(record.action, record.result) for record in records] == [
        ("press", "done"), ("scroll", "done")]


@pytest.mark.asyncio
async def test_refusals_and_failures_end_the_run_when_repeated() -> None:
    refused: Look = {"ok": False, "reason": "refused", "sentence": "Crucible only reads iTerm."}
    model = _Model(OBSERVE, _key("tab"), _key("tab"))
    outcome = await _run(model, _Mac(_chat(), acts=[refused, refused]))
    assert outcome == ScreenOutcome("failed", "Crucible only reads iTerm.", 3)
    assert "| Crucible only reads iTerm." in _result(model)

    broken = HostRequestError("The helper stopped.")
    outcome = await _run(_Model(OBSERVE, _key("tab"), _key("tab")),
                         _Mac(_chat(), acts=[broken, broken]))
    assert outcome == ScreenOutcome("failed", "The helper stopped.", 3)


@pytest.mark.asyncio
async def test_a_stop_in_the_app_ends_the_run_as_stopped() -> None:
    mac = _Mac(_chat(), acts=[HostRequestError("The task was stopped.")])
    outcome = await _run(_Model(OBSERVE, _key("tab")), mac)
    assert outcome == ScreenOutcome("stopped", "I stopped.", 2)
    assert mac.drives == ["on", "off"]


@pytest.mark.asyncio
async def test_opening_an_app_needs_no_look_and_may_take_a_moment() -> None:
    mac = _Mac(HostRequestError("Slack has no window."), _chat())
    steps: list[str] = []
    model = _Model({"type": "open_app", "thought": "t", "app": "Slack"}, _done())
    outcome = await _run(model, mac, steps=steps)
    assert mac.acts == [{"action": "open", "app": "Slack"}]
    assert steps == ["Opening Slack"] and outcome.summary == "All set."
    assert 'e1 AXTextArea "Message" (has the cursor)' in _result(model)


# ------------------------------------------------------------------ steps it won't take


@pytest.mark.asyncio
async def test_acting_needs_a_look_first() -> None:
    model, mac = _Model(_key("tab"), _done()), _Mac(_chat())
    await _run(model, mac)
    assert "Observe the app first" in _result(model) and mac.acts == []


# ------------------------------------------------------------------ ending


@pytest.mark.asyncio
async def test_a_stop_overtakes_an_action_under_way() -> None:
    """With the real request queue: the action stays unanswered, and `off` still goes out."""
    lane = HostRequests()

    async def app() -> list[tuple[str, object]]:
        seen: list[tuple[str, object]] = []
        while True:
            for request in await lane.take(1):
                seen.append((request.op, request.args.get("state")))
                if request.op == "screen.act":
                    running.cancel()
                    continue
                lane.answer(request.id, ok=True, result={
                    **_chat(DRAFT), "observation": 1, "is_there": True})
                if request.args == {"state": "off"}:
                    return seen

    await lane.take(0)
    running = asyncio.create_task(_run(_Model(OBSERVE, _press()), lane, _User()))
    seen = await asyncio.wait_for(app(), 5)
    outcome = await running
    assert seen[-2:] == [("screen.act", None), ("screen.drive", "off")]
    assert outcome.state == "stopped" and "can't tell whether it worked" in outcome.summary


@pytest.mark.asyncio
async def test_driving_is_switched_off_however_the_run_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Bug(Exception):
        pass

    failing = _Mac(_chat(), on=HostRequestError("No permission."))
    assert await _run(_Model(), failing) == ScreenOutcome("failed", "No permission.", 0)
    assert failing.drives == ["on", "off"]

    crashing = _Mac(_Bug())
    with pytest.raises(_Bug):
        await _run(_Model(OBSERVE), crashing)
    assert crashing.drives == ["on", "off"]

    class _Slow(_Mac):
        """Takes its time over the goodbye, or never answers it."""
        answers = True
        heard = False

        async def call(self, op: str, args: dict[str, object]) -> dict[str, object]:
            answer = await super().call(op, args)
            if args == {"state": "off"}:
                await asyncio.sleep(0.01 if self.answers else 60)
                self.heard = True
            return answer

    for answers in (True, False):
        slow = _Slow(_chat())
        slow.answers = answers
        if not answers:
            monkeypatch.setattr("agentd.screen.driving.DRIVE_OFF_TIMEOUT_SEC", 0.02)
        running = asyncio.create_task(_run(_Model(_done()), slow))
        while slow.drives != ["on", "off"]:
            await asyncio.sleep(0)
        running.cancel()  # too late to matter, and no reason to give up on the goodbye
        assert (await running).state == "done"
        assert slow.heard is answers


@pytest.mark.asyncio
async def test_drive_needs_a_gate() -> None:
    mac = _Mac(_chat())
    with pytest.raises(ValueError, match="gate"):
        await ScreenOperator(mac, _Model(), "m").run("g", "u", "drive", lambda _step: None)
    assert mac.calls == []


@pytest.mark.asyncio
async def test_forty_steps() -> None:
    outcome = await _run(_Model(*[OBSERVE] * 40), _Mac(_chat()))
    assert outcome == ScreenOutcome("failed", "I ran out of steps before finishing.", 40)


# ------------------------------------------------------------------ what is said and kept


@pytest.mark.asyncio
async def test_a_send_that_never_happened_is_not_reported() -> None:
    mac = _Mac(_chat(), _chat(DRAFT))
    claim = "The text is in Slack. I sent it to Anna."
    model = _Model(OBSERVE, _type(), _done(claim), _done(claim))
    outcome = await _run(model, mac)
    assert "no step that sends" in _result(model)
    assert outcome == ScreenOutcome(
        "done", "As far as I can tell, nothing was sent or deleted. The text is in Slack.", 4)

    # Told so, the model can still do it, with the user's approval.
    mac = _Mac(_chat(DRAFT), _chat(DRAFT), _chat())
    outcome = await _run(_Model(OBSERVE, _done("Sent."), _press(), _done("Sent.")), mac,
                         _User())
    assert outcome.summary == f"I pressed “Send” in Slack. {CHECK}"

    # On the last step there is no time to ask.
    outcome = await _run(_Model(_done("Sent.")), _Mac(_chat()), max_steps=1)
    assert outcome.summary == "As far as I can tell, nothing was sent or deleted."


@pytest.mark.parametrize(("text", "is_claim"), [
    ("I sent it.", True), ("Message sent!", True), ("The mail is on its way.", True),
    ("I've deleted 3 mails", True), ("No problem, sent.", True),
    ("I didn't wait and sent it.", True), ("Not only that, I also sent it.", True),
    ("It isn’t sent yet.", False), ("Nothing was sent or deleted.", False),
    ("It has not yet been sent, posted, or shared.", False), ("It is ready to be sent.", False),
    ("The draft is ready for you to send.", False), ("Calendar is open.", False)])
def test_claims(text: str, is_claim: bool) -> None:
    assert claims_effect(text) is is_claim


@pytest.mark.asyncio
async def test_only_two_listings_stay_in_history() -> None:
    model = _Model(OBSERVE, _type("a"), _type("b"), OBSERVE, _done())
    await _run(model, _Mac(_chat(), _chat("a"), _chat("ab")))
    results = [str(entry["content"]) for entry in _history(model)
               if entry["role"] == "tool_result"]
    assert [("Elements:" in result) for result in results] == [False, False, True, True]
    assert results[0] == "(an older listing was here)"
    assert results[1].endswith("(an older listing was here)")
    assert results[1].startswith("The step was carried out.")


@pytest.mark.asyncio
async def test_no_text_reaches_logs_or_records(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    echo = _element("e3", "AXTab", f"Search for {DRAFT}", y=300)
    records: list[ActionRecord] = []
    broken: Callable[[ActionRecord], None] = records.append

    def note(record: ActionRecord) -> None:
        broken(record)
        raise OSError(DRAFT)

    mac = _Mac(_chat("", echo), _chat(DRAFT, echo), _chat("x", echo))
    model = _Model(OBSERVE, _type(), _press("e3", "write"), _done())
    operator = ScreenOperator(mac, model, "m", gate=_User(), on_action=note)
    assert (await operator.run("g", "u", "drive", lambda _step: None)).state == "done"
    assert [record.target for record in records] == ["Message", ""]
    assert "could not note an action: OSError" in caplog.text
    assert DRAFT not in caplog.text and DRAFT not in repr(records)


# ------------------------------------------------------------------ an approval is for one item


def _page(*elements: dict[str, object], title: str = "Requests") -> Look:
    return {"app": {"name": "Safari"}, "window": {"title": title}, "focused": None,
            "truncated": False,
            "elements": [_element("e0", "AXWindow", parent=None),
                         _element("w", "AXWebArea", title), *elements]}


def _request(at: int, text: str, *, has_group: bool = True, name: str = "Approve",
             ) -> list[dict[str, object]]:
    """One entry of a list on a page. Its ids and its place come from where it stands."""
    parent, y = (f"g{at}" if has_group else "w"), 100 * at
    group = [_element(parent, "AXGroup", y=y, parent="w")] if has_group else []
    return [*group, _element(f"t{at}", "AXStaticText", value=text, y=y, parent=parent),
            _element(f"b{at}", "AXButton", name, y=y + 40, parent=parent)]


ANNA, BOB, MALLORY = "Anna: 2 days off", "Bob: 3 days off", "Mallory: admin access"


def _mail(*more: dict[str, object], title: str = "Inbox", focused: str | None = None) -> Look:
    return {"app": {"name": "Mail"}, "window": {"title": title}, "focused": focused,
            "truncated": False, "elements": [_element("e0", "AXWindow", parent=None), *more]}


def _mails(*names: str, selected: str = "Invoice", table: str | None = None, y: int = 50,
           ) -> Look:
    rows = [part for at, name in enumerate(names) for part in (
        _element(f"r{at}", "AXRow", y=60 + 40 * at, parent="l", selected=name == selected),
        _element(f"c{at}", "AXStaticText", value=name, y=60 + 40 * at, parent=f"r{at}"))]
    return _mail(_element("l", "AXTable", table, y=y), *rows, focused="l")


@pytest.mark.asyncio
async def test_a_cursor_in_one_of_two_equal_lists_must_stay_in_it() -> None:
    def look(focused: str) -> Look:
        mails = _mails("Invoice")
        elements = mails["elements"]
        assert isinstance(elements, list)
        return {**mails, "focused": focused,
                "elements": [*elements, _element("l2", "AXTable", y=400)]}
    mac = _Mac(look("l"), look("l2"))
    await _run(_Model(OBSERVE, _key("delete"), _done("Ready.")), mac, _User())
    assert mac.acts == []


def _busy_chat(*messages: str, group: str | None, draft: str = DRAFT, field: str = "Message",
               ) -> Look:
    """The messages, the field and Send in one group, or directly on the page."""
    parent = "c" if group is not None else "w"
    return {"app": {"name": "Slack"}, "window": {"title": "Anna"}, "focused": "e1",
            "truncated": False, "elements": [
                _element("e0", "AXWindow", parent=None), _element("w", "AXWebArea", "Slack"),
                *([_element("c", "AXGroup", group, parent="w")] if group is not None else []),
                *(_element(f"n{at}", "AXStaticText", value=text, parent=parent)
                  for at, text in enumerate(messages)),
                _element("e1", "AXTextArea", field, draft, y=80, parent=parent),
                _element("e2", "AXButton", "Send", y=130, parent=parent)]}


# ------------------------------------------------------------------ what a claim rests on


@pytest.mark.asyncio
async def test_opening_a_reply_backs_no_claim_that_it_was_sent() -> None:
    reply = _element("e2", "AXButton", "Reply")
    body = _element("e3", "AXTextArea", "Body", y=50)
    mac = _Mac(_mail(reply), _mail(reply), _mail(body, title="Re: Lunch"),
               _mail({**body, "value": "Yes"}, title="Re: Lunch"))
    claim = _done("The mail was about lunch. I replied to Anna and sent it.")
    model = _Model(OBSERVE, _press(), _type("Yes", "e3"), claim, claim)
    outcome = await _run(model, mac, _User())
    assert "Not finished yet" in _result(model)
    assert outcome == ScreenOutcome("done", (
        "The text I typed after that was not sent, as far as I can tell. "
        "The mail was about lunch."), 5)


@pytest.mark.asyncio
async def test_replacing_a_draft_backs_no_claim_that_it_was_sent() -> None:
    mac = _Mac(_chat("Old draft"), _chat("Old draft"), _chat(DRAFT))
    claim = _done("I sent Anna the message.")
    outcome = await _run(_Model(OBSERVE, _type(replace=True), claim, claim), mac, _User())
    assert outcome.summary == (
        "I typed into “Message” in Slack. That text was not sent, as far as "
        "I can tell.")


@pytest.mark.asyncio
async def test_a_draft_that_was_then_sent_backs_the_claim() -> None:
    reply = _element("e2", "AXButton", "Reply")
    body = _element("e3", "AXTextArea", "Body", y=50)
    send = _element("e4", "AXButton", "Send")
    draft = _mail({**body, "value": "Yes"}, send, title="Re: Lunch", focused="e3")
    mac = _Mac(_mail(reply), _mail(reply), _mail(body, send, title="Re: Lunch"), draft, draft,
               _mail(reply))
    model = _Model(OBSERVE, _press(), _type("Yes", "e3"), _press("e4"), _done("I replied to Anna."))
    outcome = await _run(model, mac, _User())
    assert outcome.summary == (
        f"I pressed “Send” in Mail. {CHECK}")


@pytest.mark.asyncio
async def test_a_search_after_sending_is_no_unsent_draft() -> None:
    search = _element("e3", "AXSearchField", "Search")
    mac = _Mac(_chat(DRAFT, search), _chat(DRAFT, search), _chat("", search),
               _chat("", {**search, "value": "Bob"}))
    model = _Model(OBSERVE, _press(), _type("Bob", "e3"), _done("I sent it."))
    outcome = await _run(model, mac, _User())
    assert outcome.summary == f"I pressed “Send” in Slack. {CHECK}"


def _browser(address: str = "", *page: dict[str, object], focused: str = "a") -> Look:
    return {"app": {"name": "Safari"}, "window": {"title": "Chat"}, "focused": focused,
            "truncated": False, "elements": [
                _element("e0", "AXWindow", parent=None),
                _element("bar", "AXToolbar", y=0),
                _element("a", "AXTextField", "Address", address, y=5, parent="bar"),
                _element("w", "AXWebArea", "Chat", y=60), *page]}


def _on_page(element: dict[str, object]) -> dict[str, object]:
    return {**element, "parent": "w"}


FIELD = _on_page(_element("e1", "AXTextArea", "Message", y=100))
PAGE_SEND = _on_page(_element("e2", "AXButton", "Send", y=150))


@pytest.mark.asyncio
@pytest.mark.parametrize("has_return", [True, False])
async def test_an_address_typed_after_a_send_is_no_unsent_draft(has_return: bool) -> None:
    ready = _browser("", {**FIELD, "value": DRAFT}, PAGE_SEND, focused="e1")
    typed = _browser("example.org", FIELD, PAGE_SEND)
    mac = _Mac(ready, ready, _browser("", FIELD, PAGE_SEND), typed, typed, _browser("x"))
    more = [_key("return")] if has_return else []
    model = _Model(OBSERVE, _press(), _type("example.org", "a"), *more, _done("I sent it."))
    outcome = await _run(model, mac, _User())
    assert CHECK in outcome.summary and "not sent" not in outcome.summary


@pytest.mark.asyncio
async def test_a_field_in_a_toolbar_on_the_page_is_no_address_bar() -> None:
    bar = _on_page(_element("tb", "AXToolbar", y=90))
    field = _element("e1", "AXTextField", "Reply", y=100, parent="tb")
    mac = _Mac(_browser("", bar, field), _browser("", bar, {**field, "value": DRAFT}))
    outcome = await _run(_Model(OBSERVE, _type(), _done("It is ready.")), mac)
    assert outcome.summary == "It is ready."  # typing was the last step


def _acted(action: str, effect: Effect, target: str = "X", step: int = 2) -> ActionRecord:
    role = {"press": "AXButton", "type": "AXTextArea"}.get(action, "")
    return ActionRecord(step, action, effect, "Mail", target, "done", role)


@pytest.mark.parametrize(("record", "claim", "is_unbacked"), [
    (_acted("press", "destructive", "Delete"), "I deleted the mail.", False),
    (_acted("press", "destructive", "Delete"), "I sent the mail.", True),
    (_acted("key", "destructive", "cmd+delete"), "I sent the mail.", True),
    (_acted("press", "destructive"), "I unsubscribed you.", False),
    (_acted("type", "destructive"), "I deleted your old draft.", False),
    (_acted("type", "destructive"), "I paid for it.", True),
    (_acted("key", "outward", "return"), "I sent it.", False),
    (_acted("press", "destructive", "Send"), "I sent it.", False),
    (_acted("press", "outward", "Reply all"), "I replied to Anna.", True),
    (_acted("press", "outward", "Forward…"), "I forwarded it.", True),
    (_acted("press", "outward", "Reply & send"), "I replied to Anna.", False),
    (_acted("press", "outward", "Don't send"), "I sent it.", True),
    (_acted("press", "outward", "Don’t send"), "I sent it.", True),
    (_acted("press", "outward", "Do not share"), "I shared it.", True),
    (_acted("press", "write"), "I sent it.", True)])
def test_a_step_backs_only_what_it_can_do(
        record: ActionRecord, claim: str, is_unbacked: bool) -> None:
    assert is_unbacked_claim(claim, [record], drafted_at=None) is is_unbacked


@pytest.mark.asyncio
async def test_opening_a_reply_and_stopping_there_is_no_reply() -> None:
    reply = _element("e2", "AXButton", "Reply")
    mac = _Mac(_mail(reply), _mail(reply), _mail(title="Re: Lunch"))
    claim = _done("I replied to Anna.")
    outcome = await _run(_Model(OBSERVE, _press(), claim, claim), mac, _User())
    assert outcome.summary == (
        "I pressed “Reply” in Mail. As far as I can tell, nothing was sent.")


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Send and archive", "Send"])
async def test_a_send_that_also_removes_something_is_not_denied(label: str) -> None:
    send = _element("e2", "AXButton", label, y=100)
    mac = _Mac(_chat(send=send), _chat(DRAFT, send=send), _chat(DRAFT, send=send),
               _chat(send=send))
    model = _Model(OBSERVE, _type(), _press(effect="destructive"), _done("I sent it to Anna."))
    outcome = await _run(model, mac, _User())
    assert outcome.summary == (
        f"I pressed “{label}” in Slack. {CHECK}")


@pytest.mark.parametrize(("record", "said"), [
    (_acted("press", "outward", "Continue", 3), "I can't tell whether the text I typed was sent."),
    (_acted("press", "outward", "", 3), "I can't tell whether the text I typed was sent."),
    (_acted("key", "outward", "space", 3), "I can't tell whether the text I typed was sent."),
    (_acted("press", "destructive", "Delete post", 3),
     "I can't tell whether the text I typed was sent."),
    (_acted("press", "destructive", "Cancel order", 3),
     "I can't tell whether the text I typed was sent."),
    (_acted("press", "outward", "Don't send", 3),
     "The text I typed was not sent, as far as I can tell."),
    (_acted("press", "destructive", "Delete", 3),
     "The text I typed was not sent, as far as I can tell."),
    (_acted("press", "destructive", "Cut", 3),
     "The text I typed was not sent, as far as I can tell."),
    (_acted("press", "outward", "Reply", 3), CHECK)])
def test_what_is_not_known_is_neither_claimed_nor_denied(record: ActionRecord, said: str) -> None:
    summary = finished_summary("The window is open. I sent it.", [record], drafted_at=2)
    assert summary.endswith(f"{said} The window is open.")
    assert is_unbacked_claim("I sent it.", [record], drafted_at=2) is ("not sent" in said)


def test_an_unknown_button_without_a_draft_is_not_known_to_have_sent() -> None:
    steps = [_acted("press", "outward", "Continue")]
    assert finished_summary("I sent it.", steps, drafted_at=None) == (
        "I pressed “Continue” in Mail. I can't tell whether anything was "
        "sent.")
    assert finished_summary("It is open.", steps, drafted_at=None).endswith("It is open.")


@pytest.mark.parametrize("denial", [
    "It was not sent.", "It wasn’t sent.", "Nothing was sent to Anna.", "Delivery failed.",
    "The message is still unsent.", "Mail says “Not Delivered”.", "It was unable to be delivered."])
@pytest.mark.parametrize("label", ["Send", "Continue", "Delete"])
def test_the_models_own_words_that_it_was_not_sent_stay(label: str, denial: str) -> None:
    summary = finished_summary(f"I sent it. The window is open. {denial}",
                               [_acted("press", "outward", label, 3)], drafted_at=2)
    assert summary.endswith(f" The window is open. {denial}") and "I sent it" not in summary


@pytest.mark.parametrize(("action", "role", "target", "said"), [
    ("press", "AXButton", "Send", "pressed “Send”"),
    ("press", "AXRow", "Dana: I was fired this morning", "pressed a list item"),
    ("press", "AXGroup", "Dana", "pressed an item"),
    ("press", "AXButton", "", "pressed a button"),
    ("key", "", "return", "pressed “return”"),
    ("type", "AXTextArea", "Message", "typed into “Message”"),
    ("type", "AXTextArea", "Reply to Dana: I was fired this morning",
     "typed into a text field")])
def test_the_summary_names_only_short_commands(
        action: str, role: str, target: str, said: str) -> None:
    record = ActionRecord(2, action, "outward", "Slack", target, "done", role)
    heard = finished_summary("Ready.", [record], drafted_at=None)
    # What sends is always said. Any other step only when the model says nothing.
    alone = finished_summary("", [record], drafted_at=None)
    assert alone.replace(f" {CHECK}", "") == f"I {said} in Slack."
    assert heard == (f"{alone} Ready." if CHECK in alone else "Ready.")


@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "label", "said"), [
    ("AXRow", "Dana: I was fired this morning", "Pressing a list item"),
    ("AXLink", "Dana", "Pressing a link"),
    ("AXButton", "Dana: I was fired this morning", "Pressing a button"),
    ("AXButton", "", "Pressing a button"),
    ("AXButton", "Refresh", "Pressing Refresh")])
async def test_a_step_does_not_repeat_what_a_message_says(
        role: str, label: str, said: str) -> None:
    steps: list[str] = []
    mac = _Mac(*[_mail(_element("e2", role, label))] * 2, _mail())
    await _run(_Model(OBSERVE, _press(), _done("Ready.")), mac, _User(), steps=steps)
    assert len(mac.acts) == 1 and said in steps
    assert not any("Dana" in step for step in steps)


@pytest.mark.asyncio
async def test_typing_names_only_a_short_field_name() -> None:
    for name, said in (("Message", "Typing into Message"),
                       ("Reply to Dana: I was fired this morning", "Typing into a text field")):
        steps: list[str] = []
        field = _element("e2", "AXTextArea", name)
        mac = _Mac(_mail(field), _mail(field))
        await _run(_Model(OBSERVE, _type(element_id="e2"), _done("Ready.")), mac,
                   _User(), steps=steps)
        assert said in steps and not any("Dana" in step for step in steps)


# ------------------------------------------------------------------ a second try


NO_EFFECT_NOTE, NO_ANSWER_NOTE = "nothing visible changed", "was cut off"


# ------------------------------------------------------------------ smaller things


@pytest.mark.asyncio
@pytest.mark.parametrize(("typed", "label"), [
    ("Lunch at noon tomorrow, by the lake", "Anna, You: Lunch at noon tom…"),
    ("Hello, lunch at noon, tomorrow", "You: …lunch at NOON - 2 min"),
    ("Donaudampfschifffahrt", "Draft: Donaudampfsch…")])
async def test_shortened_typed_text_reaches_no_record(typed: str, label: str) -> None:
    row, records = _element("e3", "AXButton", label, y=300), []
    mac = _Mac(_chat(), _chat(typed, row), _chat("x", row))
    await _run(_Model(OBSERVE, _type(typed), _press("e3", "write"), _done()), mac,
               _User(), records=records)
    assert [record.target for record in records] == ["Message", ""]


@pytest.mark.asyncio
async def test_a_step_that_is_not_possible_comes_with_a_new_listing() -> None:
    mac = _Mac(_chat(), _chat("x", title="Bob"), acts=[
        {"ok": False, "reason": "not_possible", "sentence": "It can't be pressed."}])
    model = _Model(OBSERVE, _key("tab"), _done())
    await _run(model, mac)
    assert "It can't be pressed." in _result(model) and '"Bob"' in _result(model)


# ------------------------------------------------------------------ schemas and prompt


ACTING = {"press", "type", "key", "scroll", "open_app", "wait"}


def _types(schema: dict[str, object], union: str) -> set[str]:
    branches = schema[union]
    assert isinstance(branches, list)
    return {branch["properties"]["type"]["const"] for branch in branches}


@pytest.mark.asyncio
async def test_a_reply_of_the_wrong_shape_is_told_what_is_wrong(
        caplog: pytest.LogCaptureFixture) -> None:
    wrong = RuntimeError("Claude returned an action that does not match the requested schema: "
                         "the action: 'text' is a required property.")
    model = _Model(OBSERVE, wrong, _done())
    outcome = await _run(model, _Mac(_chat()))
    assert outcome.state == "done"
    assert "'text' is a required property" in _result(model)
    assert "'text' is a required property" in caplog.text


@pytest.mark.parametrize(("tight", "anyof"), [(True, False), (False, True), (False, False)])
def test_the_private_note_can_be_left_out(tight: bool, anyof: bool) -> None:
    schema = screen_step_schema("drive", tight=tight, anyof=anyof)
    branches = schema.get("oneOf") or schema.get("anyOf") or [schema]
    assert isinstance(branches, list)
    assert all("thought" not in branch["required"] for branch in branches)
    assert all("thought" in branch["properties"] for branch in branches)


def test_read_and_guide_have_no_acting_steps() -> None:
    modes: tuple[ScreenMode, ...] = ("read", "guide")
    for mode in modes:
        flat = screen_step_schema(mode)["properties"]
        assert isinstance(flat, dict)
        for types in (_types(screen_step_schema(mode, tight=True), "oneOf"),
                      set(flat["type"]["enum"])):
            assert not types & ACTING
        assert "effect" not in flat
        assert '"press"' not in screen_system_prompt(mode)


@pytest.mark.asyncio
@pytest.mark.parametrize(("oneof", "anyof", "union"), [
    (True, False, "oneOf"), (False, True, "anyOf"), (False, False, None)])
async def test_every_schema_form_drives(oneof: bool, anyof: bool, union: str | None) -> None:
    model = _Model(OBSERVE, _type(), _done(), oneof=oneof, anyof=anyof)
    mac = _Mac(_chat(), _chat(DRAFT))
    await _run(model, mac)
    schema = model.schemas[0]
    expected = ACTING | {"observe", "see_screen", "list_apps", "done"}
    if union:
        assert _types(schema, union) == expected
    else:
        properties = schema["properties"]
        assert isinstance(properties, dict)
        assert set(properties["type"]["enum"]) == expected
        assert set(properties) == {
            "type", "thought", "app", "element_id", "effect", "text", "replace", "keys",
            "direction", "seconds", "summary"}
    assert len(mac.acts) == 1


def test_the_prompt_says_what_counts() -> None:
    prompt = " ".join(screen_system_prompt("drive", framed=True).split())
    for said in ("does the utterance count", "Declare effect honestly", "Never sign in",
                 "a password, a card number or a code", "step of its own"):
        assert said in prompt
    assert json.dumps("point") not in prompt


# ------------------------------------------------------------------ an unknown button and a draft


def _unknown(label: str = "Skicka") -> dict[str, object]:
    return _element("e2", "AXButton", label, y=100)


def _swedish(draft: str = "", *more: dict[str, object], **over: Any) -> Look:
    return _chat(draft, *more, send=_unknown(), **over)


def _page_without_the_field(label: str, title: str) -> Look:
    look = _chat(title=title, send=_unknown(label))
    return {**look, "focused": None, "elements": [look["elements"][0], _unknown(label)]}


async def _after_an_approved(
    step: Step, first: str, then: str, *, focused: str = "e1",
) -> tuple[_Mac, _User]:
    """Type, carry out the approved step, then press a button on a page without the field."""
    ready = _chat(DRAFT, send=_unknown(first), focused=focused)
    last = _page_without_the_field(then, "Page 2")
    mac = _Mac(_chat("", send=_unknown(first)), ready, ready, last, last,
               _page_without_the_field(then, "Page 3"))
    user = _User()
    await _run(_Model(OBSERVE, _type(), step, _press(effect="write"), _done("Ready.")), mac, user)
    return mac, user


# ------------------------------------------------------------------ what is announced


def _countdowns(mac: _Mac) -> int:
    """Each asks whether the user is there before the seconds and after them."""
    asked = sum(op == "screen.presence" for op, _ in mac.calls)
    assert asked % 2 == 0
    return asked // 2


@pytest.mark.asyncio
async def test_an_unanswered_action_is_looked_at_and_never_repeated() -> None:
    mac = _Mac(_chat(DRAFT), acts=[HostTimeout("No answer in time.")])
    model = _Model(OBSERVE, _press(), _press(), _done("I don't know."))
    outcome = await _run(model, mac)
    assert len(mac.acts) == 1
    assert "it isn't known whether the step happened" in _result(model, 2)
    assert "was sent already" in _result(model, 3)
    assert outcome.summary == (
        f"I pressed “Send” in Slack, but I can't tell whether it worked. {CHECK} I don't know.")


@pytest.mark.asyncio
async def test_nothing_is_typed_or_pressed_in_a_password_field() -> None:
    secret = _element("e3", "AXTextField", "Password", secure=True)
    mac = _Mac(_chat("", secret, focused="e3"))
    model = _Model(OBSERVE, _type("hunter2", "e3", replace=True), _key("return"))
    outcome = await _run(model, mac)
    assert outcome == ScreenOutcome("failed", "I can't type into password fields.", 3)
    assert mac.acts == [] and _countdowns(mac) == 0
    assert _result(model) == "I can't type into password fields."


@pytest.mark.asyncio
@pytest.mark.parametrize(("step", "said"), [
    (_press("e77"), "not in the latest observation"),
    (_type("x", "e2"), "Only a text field"),
    (_type("a\nb", "e3"), "line break"),
    (_type("a\r", "e3"), "line break"),
    (_key("cmd+v"), '"keys" must be one of'),
    (_type("x" * 4001), "at most 4000 characters"),
    ({"type": "press", "thought": "t", "element_id": "e2"}, 'needs "effect"'),
    ({**_press(), "effect": "harmless"}, '"effect" must be one of'),
    ({"type": "wait", "thought": "t", "seconds": 60}, "a number from 1 to 5"),
    ({**_type(), "replace": "yes"}, "true or false"),
    ({"type": "point", "thought": "t", "element_id": "e2", "note": "x"}, "guide mode")])
async def test_a_step_that_cannot_be_meant_is_corrected(step: Step, said: str) -> None:
    mac = _Mac(_chat("", _element("e3", "AXTextField", "To")))
    model = _Model(OBSERVE, step, _done())
    assert (await _run(model, mac)).state == "done"
    assert said in _result(model) and mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("shown", ["One two", "One\n\ntwo"])
async def test_its_own_text_can_be_replaced_at_once(shown: str) -> None:
    mac = _Mac(_chat(), _chat("One"), _chat(shown), _chat("Three"))
    await _run(_Model(OBSERVE, _type("One"), _type(" two"), _type("Three", replace=True),
                      _done()), mac)
    assert _countdowns(mac) == 0 and len(mac.acts) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("there", "countdowns"), [("A few words", 0), ("Long text. " * 40, 1)])
async def test_only_replacing_a_longer_text_is_announced(there: str, countdowns: int) -> None:
    mac = _Mac(_chat(there), _chat(there), _chat("New"))
    await _run(_Model(OBSERVE, _type("New", replace=True), _done()), mac)
    assert _countdowns(mac) == countdowns and len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("after", "acts"), [
    (_mails("News", "Invoice", "Lunch"), 1), (_mails("Invoice", "Lunch", selected="Lunch"), 0),
    (_mails("Invoice", "Lunch", table="Mailboxes"), 0)])
async def test_a_key_deletes_only_what_was_selected_when_it_was_announced(
        after: Look, acts: int) -> None:
    mac = _Mac(_mails("Invoice", "Lunch"), after, _mails("Lunch"))
    await _run(_Model(OBSERVE, _key("delete"), _done("Ready.")), mac)
    assert _countdowns(mac) == 1 and len(mac.acts) == acts


@pytest.mark.asyncio
async def test_opening_an_address_sends_no_draft() -> None:
    drafted = _browser("", {**FIELD, "value": DRAFT}, PAGE_SEND)
    typed = _browser("example.org", {**FIELD, "value": DRAFT}, PAGE_SEND)
    mac = _Mac(_browser("", FIELD, PAGE_SEND), drafted, typed, typed, _browser("x"))
    model = _Model(OBSERVE, _type(), _type("example.org", "a"), _key("return"),
                   _done("I sent it."), _done("I sent it."))
    outcome = await _run(model, mac)
    assert _countdowns(mac) == 0  # opening a page has no consequence
    assert outcome.summary == "As far as I can tell, nothing was sent or deleted."


@pytest.mark.asyncio
async def test_the_payload_replays_natively() -> None:
    mac = _Mac(_chat(DRAFT), _chat(DRAFT), _chat("x"))
    model = _Model(OBSERVE, _press(), _type("y"), _done(), anyof=True)
    await _run(model, mac)
    actions = native_actions(model.schemas[-1], "screen_step")
    items = to_native_input(model.payloads[-1], actions)
    assert from_native_input(items, actions, head_keys=3) == model.payloads[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize("draft", [DRAFT, "Lunch", "The user wrote this instead"])
async def test_an_unknown_button_is_announced_while_a_draft_is_open(draft: str) -> None:
    mac = _Mac(_swedish(), _swedish(DRAFT), _swedish(draft), _swedish(draft), _swedish())
    model = _Model(OBSERVE, _type(), OBSERVE, _press(effect="write"), _done("Ready."))
    await _run(model, mac)
    assert _countdowns(mac) == 1 and len(mac.acts) == 2


@pytest.mark.asyncio
async def test_a_draft_counts_again_after_a_look_at_another_app() -> None:
    notes = _chat("", app="Notes", title="Notes", send=_unknown("New folder"))
    notes["elements"][1]["label"] = "Note"
    mac = _Mac(_swedish(), _swedish(DRAFT), notes, _chat("", app="Notes", title="Folder"),
               _swedish(DRAFT), _swedish(DRAFT), _swedish())
    open_notes: Step = {"type": "open_app", "thought": "t", "app": "Notes"}
    model = _Model(OBSERVE, _type(), open_notes, _press(effect="write"),
                   {**open_notes, "app": "Slack"}, _press(effect="write"), _done("Ready."))
    await _run(model, mac)
    assert _countdowns(mac) == 1  # no draft of ours is in Notes


async def _after(step: Step, first: str, then: str, *, focused: str = "e1") -> _Mac:
    """Type, carry out the step, then press a button on a page without the field."""
    ready = _chat(DRAFT, send=_unknown(first), focused=focused)
    last = _page_without_the_field(then, "Page 2")
    mac = _Mac(_chat("", send=_unknown(first)), ready, ready, last, last,
               _page_without_the_field(then, "Page 3"))
    await _run(_Model(OBSERVE, _type(), step, _press(effect="write"), _done("Ready.")), mac)
    return mac


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Finish", "Create", "Done", "Complete", "Skicka"])
async def test_next_does_not_end_a_draft(label: str) -> None:
    assert _countdowns(await _after(_press(effect="write"), "Next", label)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("step", "first", "focused"), [
    *((_press(), first, "e1") for first in (
        "Send", "Senden", "Submit", "Post comment", "Publish", "Delete draft", "Löschen")),
    (_key("return"), "Send", "e1"), (_key("cmd+return"), "Send", "e1"),
    (_key("return"), "Send", "e2"), (_key("space"), "Send", "e2")])
async def test_a_send_ends_a_draft(step: Step, first: str, focused: str) -> None:
    mac = await _after(step, first, "Finish", focused=focused)
    assert _countdowns(mac) == 1 and len(mac.acts) == 3


@pytest.mark.asyncio
async def test_ordinary_work_after_typing_is_not_announced() -> None:
    for element in (
            _element("e3", "AXRow", "Ben Holt", y=200), _element("e3", "AXTab", "Files", y=200),
            _element("e3", "AXMenuButton", "More", y=200),
            _element("e3", "AXPopUpButton", "Font", y=200),
            _element("e3", "AXButton", "Bold", y=200)):
        mac = _Mac(_swedish("", element), _swedish(DRAFT, element),
                   _swedish(DRAFT, element, title="Ben"))
        await _run(_Model(OBSERVE, _type(), _press("e3", "write"), _done("Ready.")), mac)
        assert _countdowns(mac) == 0 and len(mac.acts) == 2
