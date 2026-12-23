"""The voice agent: turn completeness, the action it picks, narration and its history."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

import pytest

from agentd.chat import voice_agent
from agentd.chat.controller import VOICE_CARD_GONE_TEXT, VOICE_CHANGE_TOO_LONG_TEXT
from agentd.chat.models import ChatMessage
from agentd.chat.voice_agent import (
    _DECIDE_CLOSING,
    _DECIDE_SYSTEM,
    VOICE_CANNOT_CHANGE_TEXT,
    VOICE_CHANGE_CARD_TEXT,
    VOICE_CHECKIN_TEXT,
    VOICE_DECISION_SCHEMA,
    VOICE_IDLE_STEER_TEXT,
    VOICE_WAITING,
    OpenCard,
    VoiceAgent,
    VoiceAgentUnavailable,
    VoiceContext,
    _normalize,
    voice_history,
)
from agentd.driver.prompts import SCREEN_NEEDS_USER
from agentd.private_call import is_private_call
from agentd.screen.effects import CardKind
from agentd.screen.meaning import MEANING_SCHEMA, MEANING_SYSTEM, MEANING_TIMEOUT_SEC

PROGRESS = {"phase": "ACTIVE", "recent_tools": [], "todos": [], "waiting_on": [],
            "agents_running": 0, "tool_calls_so_far": 3}


class FakeJson:
    """A transport whose JSON reply, text reply or stall the test chooses."""

    def __init__(self, reply: dict[str, object] | None = None, *, text: str = "",
                 gate: asyncio.Event | None = None) -> None:
        self.reply = reply or {}
        self.text = text
        self.gate = gate
        self.calls: list[dict[str, object]] = []

    async def generate_json(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        if self.gate is not None:
            await self.gate.wait()
        return dict(self.reply)

    async def generate_text(self, **kwargs: object) -> str:
        self.calls.append(kwargs)
        if self.gate is not None:
            await self.gate.wait()
        return self.text


def _agent(transport: FakeJson | None) -> VoiceAgent:
    return VoiceAgent((lambda: (transport, "main-model")) if transport is not None else None)


def _ctx(utterance: str = "use sqlite", *, final_call: bool = False,
         progress: dict[str, object] | None = None) -> VoiceContext:
    return VoiceContext(utterance=utterance, silence_ms=700, final_call=final_call,
                        history=[], progress=progress)


def _reply(turn: str = "complete", action: str = "reply", say: str = "Sure.",
           request: str = "") -> dict[str, object]:
    return {"turn": turn, "action": action, "say": say, "request": request}


@pytest.mark.asyncio
async def test_unfinished_turn_always_listens() -> None:
    agent = _agent(FakeJson(_reply("cut_off", "start_task", "ok", "x")))
    decision = await agent.decide("t1", _ctx())
    assert decision.action == "listen"
    assert decision.turn == "cut_off"


@pytest.mark.asyncio
async def test_final_call_turns_listen_into_checkin() -> None:
    agent = _agent(FakeJson(_reply("thinking", "listen", "")))
    decision = await agent.decide("t1", _ctx(final_call=True))
    assert decision.action == "clarify"
    assert decision.say == VOICE_CHECKIN_TEXT


@pytest.mark.asyncio
async def test_task_while_busy_becomes_steer() -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request="use sqlite")))
    decision = await agent.decide("t1", _ctx(progress=PROGRESS))
    assert decision.action == "steer"


@pytest.mark.asyncio
async def test_steer_while_idle_asks_before_starting_work() -> None:
    # A correction for a turn that already ended must not silently become a new task.
    agent = _agent(FakeJson(_reply(action="steer", say="On it.", request="revert that")))
    decision = await agent.decide("t1", _ctx("stop, revert that", progress=None))
    assert decision.action == "clarify"
    assert decision.say == VOICE_IDLE_STEER_TEXT


@pytest.mark.asyncio
async def test_a_vague_referential_request_becomes_a_clarifying_question() -> None:
    # "Do it" with nothing resolved must never start work on a guess.
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request="Do it.")))
    decision = await agent.decide("t1", _ctx("do it"))
    assert decision.action == "clarify"
    assert decision.say == "Which change should I make?"


@pytest.mark.asyncio
async def test_a_vague_referential_steer_becomes_a_clarifying_question() -> None:
    agent = _agent(FakeJson(_reply(action="steer", say="OK.", request="")))
    decision = await agent.decide("t1", _ctx("Go ahead!", progress=PROGRESS))
    assert decision.action == "clarify"
    assert decision.say == "Which change should I make?"


@pytest.mark.asyncio
@pytest.mark.parametrize("reading", [
    "Fix the login bug.", "Add the contact form.", "Rename UserService to AccountService.",
    "Yes, also update the tests."])
async def test_a_short_resolved_reading_still_starts(reading: str) -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request=reading)))
    decision = await agent.decide("t1", _ctx("do it"))
    assert decision.action == "start_task"
    assert decision.request == reading


@pytest.mark.asyncio
@pytest.mark.parametrize("utterance", [
    "Yeah, do it.", "Okay, go ahead.", "yes please", "just do it", "sure, go ahead", "Do it!"])
async def test_vague_referential_phrasings_ask(utterance: str) -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.",
                                   request="Do what we discussed.")))
    decision = await agent.decide("t1", _ctx(utterance))
    assert decision.action == "clarify"
    assert decision.say == "Which change should I make?"


@pytest.mark.asyncio
async def test_a_real_request_is_never_guarded() -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request="Do it now.")))
    decision = await agent.decide("t1", _ctx("do the login page now"))
    assert decision.action == "start_task"


@pytest.mark.asyncio
async def test_a_resolved_referential_request_starts() -> None:
    raw = {**_reply(action="start_task", say="On it.",
                    request="Add a contact form to the About page"),
           "basis": "user: should About have a contact form?\nvoice: Yes, name and email."}
    decision = await _agent(FakeJson(raw)).decide("t1", _ctx("do it"))
    assert decision.action == "start_task"
    assert decision.request == "Add a contact form to the About page"
    assert decision.basis == "user: should About have a contact form?\nvoice: Yes, name and email."


@pytest.mark.asyncio
async def test_empty_request_uses_utterance() -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request="  ")))
    decision = await agent.decide("t1", _ctx("review the voice feature"))
    assert decision.request == "review the voice feature"


@pytest.mark.asyncio
async def test_reply_without_say_becomes_checkin() -> None:
    agent = _agent(FakeJson(_reply(action="reply", say="")))
    decision = await agent.decide("t1", _ctx())
    assert decision.action == "clarify"
    assert decision.say == VOICE_CHECKIN_TEXT


@pytest.mark.asyncio
async def test_say_is_capped_at_400() -> None:
    agent = _agent(FakeJson(_reply(say="word " * 200)))
    decision = await agent.decide("t1", _ctx())
    assert len(decision.say) <= 400


@pytest.mark.asyncio
async def test_unknown_values_are_unavailable() -> None:
    agent = _agent(FakeJson({"turn": "maybe", "action": "dance", "say": "", "request": ""}))
    with pytest.raises(VoiceAgentUnavailable):
        await agent.decide("t1", _ctx())


@pytest.mark.asyncio
async def test_decide_payload_carries_utterance_history_and_progress(
        monkeypatch: pytest.MonkeyPatch) -> None:
    transport = FakeJson(_reply())
    agent = _agent(transport)
    ctx = VoiceContext(utterance="how is it going", silence_ms=900, final_call=False,
                       history=[{"role": "user", "text": "hi"}], progress=PROGRESS)
    await agent.decide("t1", ctx)
    call = transport.calls[-1]
    assert call["schema_name"] == "voice_decision"
    assert call["model"] == "main-model"
    assert call["user_payload"] == {
        "utterance": "how is it going", "silence_ms": 900, "final_call": False,
        "history": [{"role": "user", "text": "hi"}], "progress": PROGRESS, "project": ""}
    monkeypatch.setenv("CRUCIBLE_VOICE_MODEL", "fast-model")
    await agent.decide("t1", ctx)
    assert transport.calls[-1]["model"] == "fast-model"


@pytest.mark.asyncio
async def test_no_transport_or_timeout_raises_unavailable(
        monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(VoiceAgentUnavailable):
        await _agent(None).decide("t1", _ctx())
    monkeypatch.setenv("CRUCIBLE_VOICE_DECIDE_TIMEOUT_SEC", "0.05")
    stalled = _agent(FakeJson(_reply(), gate=asyncio.Event()))
    with pytest.raises(VoiceAgentUnavailable):
        await stalled.decide("t1", _ctx())


def test_history_skips_breadcrumbs_cards_and_empty() -> None:
    messages = [
        ChatMessage(role="user", content="build a tetris game"),
        ChatMessage(role="agent", content="✓ Edit accepted", metadata={"breadcrumb": True}),
        ChatMessage(role="agent", content="diff", type="diff_card"),
        ChatMessage(role="agent", content=""),
        ChatMessage(role="agent", content="x" * 2000),
        ChatMessage(role="user", content="how is it going", metadata={"voice": "exchange"}),
        ChatMessage(role="agent", content="Halfway.", metadata={"voice": "exchange"}),
    ]
    history = voice_history(messages)
    assert history[0] == {"role": "user", "text": "build a tetris game"}
    # The latest written answer stays long even with spoken lines after it.
    assert history[1]["role"] == "agent" and len(history[1]["text"]) == 2000
    assert history[2:] == [{"role": "user", "text": "how is it going"},
                           {"role": "voice", "text": "Halfway."}]


def test_history_keeps_the_newest_12() -> None:
    messages = [ChatMessage(role="user", content=f"m{i}") for i in range(20)]
    history = voice_history(messages)
    assert len(history) == 12
    assert history[-1]["text"] == "m19"
    assert history[0]["text"] == "m8"


@pytest.mark.asyncio
async def test_narrate_returns_plain_speech() -> None:
    transport = FakeJson(text="  **Done.** Edited `a.py`.  ")
    spoken = await _agent(transport).narrate("t1", "fix it", "y" * 20000)
    assert spoken == "**Done.** Edited `a.py`."
    call = transport.calls[-1]
    assert "Never read code" in str(call["system_instructions"])
    payload = call["user_payload"]
    assert isinstance(payload, dict)
    assert payload["heard"] == "fix it"
    assert len(str(payload["answer"])) == 16000


@pytest.mark.asyncio
async def test_narrate_empty_reply_is_unavailable() -> None:
    with pytest.raises(VoiceAgentUnavailable):
        await _agent(FakeJson(text="   ")).narrate("t1", "fix it", "Done.")


# --- provider-general behavior: model choice, effort, retries, correction, logging ---

from agentd.providers.claude_subscription import (  # noqa: E402
    ClaudeRequestError,
    ClaudeSubscriptionTransport,
)
from agentd.providers.reasoning_effort import (  # noqa: E402
    EFFORT_OVERRIDE,
    EffortSupport,
    ReasoningEffort,
)
from agentd.providers.side_calls import CLAUDE_SMALL_MODEL  # noqa: E402


class Scripted(FakeJson):
    """Replies in order; records the model, effort override and retry hook per call."""

    def __init__(self, *replies: object, low: bool = False) -> None:
        super().__init__()
        self.replies = list(replies)
        self.low = low
        self.seen: list[tuple[str, object]] = []

    async def reasoning_effort_support(self, model: str) -> EffortSupport:
        return EffortSupport(supported=frozenset({ReasoningEffort.LOW}) if self.low
                             else frozenset())

    async def generate_json(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        self.seen.append((str(kwargs["model"]), EFFORT_OVERRIDE.get()))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        assert isinstance(reply, dict)
        return dict(reply)


class ScriptedClaude(ClaudeSubscriptionTransport, Scripted):
    def __init__(self, *replies: object) -> None:
        Scripted.__init__(self, *replies)

    async def generate_json(self, **kwargs: object) -> dict[str, object]:  # type: ignore[override]
        return await Scripted.generate_json(self, **kwargs)

    async def reasoning_effort_support(self, model: str) -> EffortSupport:
        return await Scripted.reasoning_effort_support(self, model)


def _on(transport: object) -> VoiceAgent:
    return VoiceAgent(lambda: (transport, "main-model"))


@pytest.mark.asyncio
async def test_claude_plan_decides_on_the_small_model() -> None:
    transport = ScriptedClaude(_reply())
    await _on(transport).decide("t1", _ctx())
    assert transport.seen[0][0] == CLAUDE_SMALL_MODEL


@pytest.mark.asyncio
async def test_voice_model_env_wins_over_the_small_model(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRUCIBLE_VOICE_MODEL", "picked-model")
    transport = ScriptedClaude(_reply())
    await _on(transport).decide("t1", _ctx())
    assert transport.seen[0][0] == "picked-model"


@pytest.mark.asyncio
async def test_rejected_small_model_falls_back_to_main_and_is_remembered() -> None:
    transport = ScriptedClaude(ClaudeRequestError("no", status=404), _reply(), _reply())
    agent = _on(transport)
    await agent.decide("t1", _ctx())
    await agent.decide("t1", _ctx())
    assert [model for model, _ in transport.seen] == [
        CLAUDE_SMALL_MODEL, "main-model", "main-model"]


@pytest.mark.asyncio
async def test_rate_limit_is_not_a_model_rejection() -> None:
    transport = ScriptedClaude(ClaudeRequestError("slow down", status=429))
    with pytest.raises(VoiceAgentUnavailable):
        await _on(transport).decide("t1", _ctx())
    assert len(transport.seen) == 1


@pytest.mark.asyncio
async def test_decide_runs_at_low_effort_where_supported() -> None:
    low, default = Scripted(_reply(), low=True), Scripted(_reply())
    await _on(low).decide("t1", _ctx())
    await _on(default).decide("t1", _ctx())
    assert low.seen[0][1] == ReasoningEffort.LOW
    assert default.seen[0][1] is None


@pytest.mark.asyncio
async def test_transport_retries_are_cut_off() -> None:
    transport = Scripted(_reply())
    await _on(transport).decide("t1", _ctx())
    on_retry = transport.calls[0]["on_retry"]
    assert callable(on_retry)
    with pytest.raises(VoiceAgentUnavailable):
        on_retry(1, 4, "rate_limit", "429")


@pytest.mark.asyncio
async def test_unusable_reply_is_corrected_once() -> None:
    bad = {"turn": "maybe", "action": "dance", "say": "", "request": ""}
    transport = Scripted(bad, _reply(say="Hi."))
    decision = await _on(transport).decide("t1", _ctx())
    assert decision.say == "Hi."
    payload = transport.calls[1]["user_payload"]
    assert isinstance(payload, dict) and "correction" in payload
    assert "correction" not in transport.calls[0]["user_payload"]  # type: ignore[operator]


@pytest.mark.asyncio
async def test_decide_logs_model_turn_action_and_latency(
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="agentd.chat.voice_agent")
    await _on(Scripted(_reply())).decide("t1", _ctx())
    line = next(r.getMessage() for r in caplog.records if "[voice] decide" in r.getMessage())
    assert "model=main-model" in line and "turn=complete" in line
    assert "action=reply" in line and "ms=" in line
    assert "silence_ms=700" in line and "final=False" in line
    assert "heard='use sqlite'" in line and "say='Sure.'" in line


@pytest.mark.asyncio
async def test_decide_log_caps_long_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="agentd.chat.voice_agent")
    await _on(Scripted(_reply())).decide("t1", _ctx("word " * 200))
    line = next(r.getMessage() for r in caplog.records if "[voice] decide" in r.getMessage())
    assert len(line) < 900


@pytest.mark.asyncio
async def test_narrate_logs_what_it_said(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="agentd.chat.voice_agent")
    await _agent(FakeJson(text="Done. Tests pass.")).narrate("t1", "fix it", "Long answer")
    line = next(r.getMessage() for r in caplog.records if "[voice] narrate" in r.getMessage())
    assert "said='Done. Tests pass.'" in line and "ms=" in line


@pytest.mark.asyncio
async def test_decide_prompt_asks_for_the_object_only() -> None:
    transport = Scripted(_reply())
    await _on(transport).decide("t1", _ctx())
    assert "only" in str(transport.calls[0]["system_instructions"]).split("\n")[-1].lower()


@pytest.mark.asyncio
async def test_ended_sign_in_is_reported_in_the_providers_words_without_a_fallback() -> None:
    from agentd.providers.claude_subscription import ClaudeAccessStopped

    stopped = ClaudeAccessStopped("Connect again in Crucible settings.",
                                  kind="session_invalid", status=401, request_id=None)
    transport = ScriptedClaude(stopped)
    with pytest.raises(VoiceAgentUnavailable, match="Connect again"):
        await _on(transport).decide("t1", _ctx())
    assert len(transport.seen) == 1


class StrictText:
    """A transport whose generate_text takes no retry or usage hooks (the Claude plan's)."""

    async def generate_text(self, *, model: str, system_instructions: str,
                            user_payload: dict[str, object]) -> str:
        return "Done. The tests pass."


class PassThrough:
    """The rate limiter: accepts any keyword and forwards it to what it wraps."""

    def __init__(self, inner: object) -> None:
        self.wrapped = inner

    async def generate_text(self, **kwargs: object) -> object:
        return await self.wrapped.generate_text(**kwargs)  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_narrate_passes_only_hooks_the_wrapped_transport_accepts() -> None:
    spoken = await _on(PassThrough(StrictText())).narrate("t1", "fix it", "Long answer")
    assert spoken == "Done. The tests pass."


@pytest.mark.asyncio
async def test_decide_payload_names_the_open_project() -> None:
    transport = FakeJson(_reply())
    ctx = VoiceContext(utterance="what does this repo do", silence_ms=700, final_call=False,
                       history=[], progress=None, project="pradeep-site")
    await _agent(transport).decide("t1", ctx)
    payload = transport.calls[-1]["user_payload"]
    assert isinstance(payload, dict) and payload["project"] == "pradeep-site"


def test_history_keeps_the_latest_answer_long_enough_to_explain() -> None:
    old, latest = "o" * 3000, "n" * 6000
    messages = [ChatMessage(role="agent", content=old), ChatMessage(role="user", content="explain"),
                ChatMessage(role="agent", content=latest)]
    history = voice_history(messages)
    assert len(history[0]["text"]) == 1200
    assert len(history[-1]["text"]) == 4000


def test_decide_prompt_covers_idle_follow_ups_final_call_and_mishearings() -> None:
    from agentd.chat.voice_agent import _DECIDE_SYSTEM

    prompt = _DECIDE_SYSTEM.lower()
    assert "never choose steer" in prompt
    assert "last answer" in prompt
    assert "final_call" in prompt and "did you mean" in prompt
    assert "misheard" in prompt and "project" in prompt


@pytest.mark.asyncio
async def test_final_call_payload_asks_for_a_specific_question() -> None:
    transport = FakeJson(_reply("thinking", "listen", ""), )
    await _agent(transport).decide("t1", _ctx("this rapport, this rapport, this", final_call=True))
    payload = transport.calls[-1]["user_payload"]
    assert isinstance(payload, dict)
    assert "question about what you heard" in str(payload["instruction"])
    await _agent(transport).decide("t1", _ctx("use sqlite"))
    assert "instruction" not in transport.calls[-1]["user_payload"]  # type: ignore[operator]


# --- plan 2, task 4: the ChatGPT voice model and a per-session override ---

from agentd.chat.voice_agent import CHATGPT_VOICE_MODEL  # noqa: E402
from agentd.providers.openai_transport import OpenAIJsonTransport  # noqa: E402
from agentd.providers.plan_access import PlanUnsupportedCapability  # noqa: E402


class ScriptedChatGPT(OpenAIJsonTransport, Scripted):
    def __init__(self, *replies: object) -> None:
        Scripted.__init__(self, *replies)
        self._plan_route = True

    async def generate_json(self, **kwargs: object) -> dict[str, object]:  # type: ignore[override]
        return await Scripted.generate_json(self, **kwargs)

    async def reasoning_effort_support(self, model: str) -> EffortSupport:  # type: ignore[override]
        return await Scripted.reasoning_effort_support(self, model)


def _ctx_with(override: str) -> VoiceContext:
    return VoiceContext(utterance="use sqlite", silence_ms=700, final_call=False, history=[],
                        progress=None, model_override=override)


@pytest.mark.asyncio
async def test_chatgpt_plan_decides_on_luna() -> None:
    transport = ScriptedChatGPT(_reply())
    await _on(transport).decide("t1", _ctx())
    assert CHATGPT_VOICE_MODEL == "gpt-6-luna"
    assert transport.seen[0][0] == "gpt-6-luna"


@pytest.mark.asyncio
async def test_voice_model_override_wins_over_the_default() -> None:
    transport = ScriptedChatGPT(_reply())
    await _on(transport).decide("t1", _ctx_with("gpt-6.1-terra"))
    assert transport.seen[0][0] == "gpt-6.1-terra"


@pytest.mark.asyncio
async def test_env_wins_over_the_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRUCIBLE_VOICE_MODEL", "env-model")
    transport = ScriptedChatGPT(_reply())
    await _on(transport).decide("t1", _ctx_with("gpt-6.1-terra"))
    assert transport.seen[0][0] == "env-model"


@pytest.mark.asyncio
async def test_plan_refusing_the_voice_model_falls_back() -> None:
    refused = PlanUnsupportedCapability("The 'gpt-6-luna' model is not supported.", status=400)
    transport = ScriptedChatGPT(refused, _reply(), _reply())
    agent = _on(transport)
    await agent.decide("t1", _ctx())
    await agent.decide("t1", _ctx())
    assert [model for model, _ in transport.seen] == ["gpt-6-luna", "main-model", "main-model"]


@pytest.mark.asyncio
async def test_narrate_uses_the_override() -> None:
    transport = FakeJson(text="Done.")
    await _agent(transport).narrate("t1", "fix it", "Done.", model_override="picked-model")
    assert transport.calls[-1]["model"] == "picked-model"


@pytest.mark.asyncio
async def test_decide_allows_twelve_seconds_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    # Live 2026-11-11: gpt-6-luna on the ChatGPT plan took 5.1-7.7 s, and three turns failed
    # at an 8 s limit that a little more patience would have answered.
    monkeypatch.delenv("CRUCIBLE_VOICE_DECIDE_TIMEOUT_SEC", raising=False)
    import agentd.chat.voice_agent as voice_agent

    seen: list[float] = []
    real_wait_for = asyncio.wait_for

    async def recording_wait_for(awaitable, timeout):  # type: ignore[no-untyped-def]
        seen.append(timeout)
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(voice_agent.asyncio, "wait_for", recording_wait_for)
    await _agent(FakeJson(_reply())).decide("t1", _ctx())
    assert seen == [12.0]


# --- extra decide rules (god mode plan 6, task 2) ---------------------------------------

@pytest.mark.asyncio
async def test_decide_rules_are_added_before_the_closing_line() -> None:
    transport = Scripted(_reply())
    await VoiceAgent(lambda: (transport, "main-model"), decide_rules="RULE X").decide("t1", _ctx())
    system = str(transport.calls[0]["system_instructions"])
    assert "RULE X" in system
    assert system.split("\n")[-1].startswith("Reply with only the decision object")


@pytest.mark.asyncio
async def test_without_rules_the_decide_prompt_is_unchanged() -> None:
    transport = Scripted(_reply())
    await _on(transport).decide("t1", _ctx())
    assert transport.calls[0]["system_instructions"] == _DECIDE_SYSTEM


# --- words said to an approval card -----------------------------------------------------

_CARD_KINDS: tuple[CardKind, ...] = ("send", "delete", "replace", "buy", "share", "other")


class CardJson(FakeJson):
    """Answers what the words mean and the normal decision apart, and says which were asked."""

    def __init__(self, meaning: object, reply: dict[str, object] | None = None, *,
                 decision_gate: asyncio.Event | None = None) -> None:
        super().__init__(reply or _reply(action="start_task", say="On it.", request="Open Slack"))
        self.meaning = meaning
        self.decision_gate = decision_gate
        self.cancelled = 0
        self.private: list[bool] = []

    async def generate_json(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        self.private.append(is_private_call())
        if kwargs["schema_name"] == "card_answer":
            await asyncio.sleep(0)  # as a real call: the other one has begun by now
            if isinstance(self.meaning, Exception):
                raise self.meaning
            return {"meaning": self.meaning}
        try:
            if self.decision_gate is not None:
                await self.decision_gate.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return dict(self.reply)

    def asked(self, schema_name: str) -> list[dict[str, object]]:
        return [call for call in self.calls if call["schema_name"] == schema_name]


def _to_card(utterance: str = "zebra words", kind: CardKind = "send", *,
             final_call: bool = False) -> VoiceContext:
    return replace(_ctx(utterance, final_call=final_call),
                   card=OpenCard("card-1", kind), spoken_to="card-1")


@pytest.mark.asyncio
@pytest.mark.parametrize("meaning", ["approve", "reject", "stop"])
async def test_a_clear_answer_does_not_wait_for_the_normal_decision(meaning: str) -> None:
    transport = CardJson(meaning, decision_gate=asyncio.Event())  # which never answers
    decision = await asyncio.wait_for(_agent(transport).decide("t1", _to_card()), 2)
    assert (decision.meaning, decision.turn, decision.action, decision.say, decision.request) == (
        meaning, "complete", "reply", "", "")
    assert decision.is_card_answer
    # Both were asked at once, and the one that isn't needed ends.
    assert (len(transport.asked("voice_decision")), transport.cancelled) == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("meaning", ["unsure", "change"])
@pytest.mark.parametrize("turn", ["cut_off", "thinking"])
async def test_an_unfinished_answer_is_listened_to_until_the_final_call(
        meaning: str, turn: str) -> None:
    unfinished = _reply(turn, "listen", "")
    decision = await _agent(CardJson(meaning, unfinished)).decide("t1", _to_card())
    assert (decision.action, decision.turn) == ("listen", turn)
    final = await _agent(CardJson(meaning, unfinished)).decide("t1", _to_card(final_call=True))
    assert (final.meaning, final.action) == (
        meaning, "change_card" if meaning == "change" else "reply")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _CARD_KINDS)
async def test_only_a_message_can_be_changed(kind: CardKind) -> None:
    decision = await _agent(CardJson("change")).decide("t1", _to_card("say 3:15", kind))
    assert (decision.meaning, decision.action, decision.say) == (
        ("change", "change_card", "I'll change it.") if kind == "send"
        else ("change", "reply", "I can't change this step. The card is still open."))
    # A refused change is a fixed sentence about the card, so it isn't kept.
    assert decision.is_card_answer == (kind != "send")


@pytest.mark.asyncio
async def test_words_that_are_no_answer_get_the_normal_decision() -> None:
    decision = await _agent(CardJson("other")).decide("t1", _to_card())
    assert (decision.meaning, decision.action, decision.say, decision.request) == (
        "other", "start_task", "On it.", "Open Slack")
    assert not decision.is_card_answer


@pytest.mark.asyncio
@pytest.mark.parametrize("meaning", [
    "yes", "APPROVE", "", None, 1, ["approve"], ValueError("could not parse: zebra")])
async def test_a_meaning_that_is_none_of_the_six_is_a_failure(
        meaning: object, caplog: pytest.LogCaptureFixture) -> None:
    transport = CardJson(meaning)
    decision = await _agent(transport).decide("t1", _to_card())
    # Never a guess, never the normal decision instead, and never asked twice.
    assert (decision.meaning, decision.action, decision.say) == (None, "reply", "")
    assert len(transport.asked("card_answer")) == 1
    assert "zebra" not in caplog.text


@pytest.mark.asyncio
async def test_a_meaning_that_takes_too_long_is_a_failure(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voice_agent, "MEANING_TIMEOUT_SEC", 0.02)
    transport = FakeJson(gate=asyncio.Event())
    decision = await asyncio.wait_for(_agent(transport).decide("t1", _to_card()), 2)
    assert (decision.meaning, decision.action, decision.say) == (None, "reply", "")
    assert MEANING_TIMEOUT_SEC == 8.0


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "name"), [
    ("send", "send"), ("delete", "delete"), ("replace", "replace"), ("share", "share"),
    ("buy", "buy"), ("other", "step")])
async def test_the_meaning_is_judged_by_the_words_and_the_kind_alone(
        kind: CardKind, name: str) -> None:
    transport = CardJson("approve")
    await _agent(transport).decide("t1", replace(
        _to_card("Send it.", kind), history=[{"role": "user", "text": "secret"}],
        project="secret", progress={"secret": 1}, model_override="quick"))
    (call,) = transport.asked("card_answer")
    assert call["user_payload"] == {"card": name, "words": "Send it."}
    assert (call["system_instructions"], call["schema"], call["model"]) == (
        MEANING_SYSTEM, MEANING_SCHEMA, "quick")
    assert "secret" not in str(call) and transport.private == [True, True]


@pytest.mark.asyncio
async def test_words_to_a_card_that_closed_are_still_understood() -> None:
    # The app says that the card is gone; "Send it" must not become a new request.
    for card in (None, OpenCard("card-2", "delete")):
        transport = CardJson("approve", decision_gate=asyncio.Event())
        decision = await _agent(transport).decide("t1", replace(
            _ctx("Send it."), card=card, spoken_to="card-1"))
        assert decision.meaning == "approve"
        # Another card's kind says nothing about the one they meant.
        assert transport.asked("card_answer")[0]["user_payload"] == {
            "card": "step", "words": "Send it."}


@pytest.mark.asyncio
@pytest.mark.parametrize("rules", ["", "Extra rules."])
@pytest.mark.parametrize("kind", _CARD_KINDS)
async def test_the_normal_decision_knows_what_is_waiting(kind: CardKind, rules: str) -> None:
    transport = CardJson("other")
    agent = VoiceAgent(lambda: (transport, "m"), decide_rules=rules)
    # Said to the card, or begun before it: then nobody asks what it means as an answer.
    for spoken_to in ("card-1", ""):
        await agent.decide("t1", replace(_to_card(kind=kind), spoken_to=spoken_to))
        assert len(transport.asked("card_answer")) == 1
        prompt = str(transport.asked("voice_decision")[-1]["system_instructions"])
        assert VOICE_WAITING[kind] in prompt and rules in prompt
        assert prompt.endswith(_DECIDE_CLOSING)
        assert "You can't see" not in prompt
        # A yes to a question of its own could be taken for one to the card.
        assert "Ask nothing" in prompt and "the words yes and no" in prompt
        assert transport.asked("voice_decision")[-1]["schema"] is VOICE_DECISION_SCHEMA


@pytest.mark.asyncio
async def test_a_vague_yes_begun_before_the_card_hears_what_is_waiting() -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request="Go ahead.")))
    decision = await agent.decide("t1", replace(_to_card("Yes."), spoken_to=""))
    # No question: the app would take the next yes for an answer to it.
    assert (decision.action, decision.say) == ("reply", "The message is waiting for you.")


@pytest.mark.asyncio
async def test_what_needs_a_click_is_said_to_wait_for_one() -> None:
    agent = _agent(FakeJson(_reply(action="start_task", say="On it.", request="Go ahead.")))
    ctx = replace(_ctx("Yes."), card=OpenCard("card-1", "other", needs_click=True))
    decision = await agent.decide("t1", ctx)
    assert (decision.action, decision.say) == (
        "reply", "The next step is waiting for your click.")


def test_the_normal_decision_can_never_answer_a_card() -> None:
    for card in (None, *(OpenCard("card-1", kind) for kind in _CARD_KINDS)):
        ctx = replace(_ctx("send it to him"), card=card, spoken_to="card-1")
        for action in ("approve", "reject", "send", "stop", "change_card"):
            with pytest.raises(VoiceAgentUnavailable):
                _normalize(_reply(action=action), ctx)
    assert "approve" not in str(VOICE_DECISION_SCHEMA)


@pytest.mark.asyncio
async def test_words_said_while_a_card_is_open_are_not_logged(
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    is_private: list[bool] = []

    class Watching(FakeJson):
        async def generate_json(self, **kwargs: object) -> dict[str, object]:
            is_private.append(is_private_call())
            return await super().generate_json(**kwargs)

    card = OpenCard("card-1", "send")
    reply = _reply(say="Zebra reply", request="zebra request")
    await _agent(Watching(reply)).decide("t1", replace(_ctx("zebra words"), card=card))
    assert is_private == [True]
    assert "zebra" not in caplog.text.lower() and "decide model=" in caplog.text
    await _agent(Watching(reply)).decide("t1", _ctx("zebra words"))
    assert is_private == [True, False] and "zebra words" in caplog.text


@pytest.mark.asyncio
async def test_a_failed_call_while_a_card_is_open_logs_only_the_kind_of_failure(
        caplog: pytest.LogCaptureFixture) -> None:
    transport = Scripted(ValueError("could not parse: zebra"))
    with pytest.raises(VoiceAgentUnavailable) as failed:
        await _on(transport).decide(
            "t1", replace(_ctx("zebra words"), card=OpenCard("card-1", "send")))
    assert "ValueError" in caplog.text
    assert "zebra" not in caplog.text + str(failed.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("meaning", [
    "approve", "reject", "change", "stop", "unsure", "other", "nonsense"])
async def test_an_answer_to_a_card_is_logged_without_its_words(
        meaning: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    reply = {**_reply(say="Zebra reply", request="zebra request"), "basis": "user: zebra basis"}
    await _agent(CardJson(meaning, reply)).decide("t1", _to_card("zebra words"))
    assert "an answer to a card" in caplog.text and "zebra" not in caplog.text.lower()
    if meaning == "other":
        assert "decide model=" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("meaning", "action"), [("unsure", "reply"), ("change", "change_card")])
async def test_an_answer_stands_when_the_normal_decision_is_late_or_fails(
        meaning: str, action: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert voice_agent.UNFINISHED_WAIT_SEC == 2.0
    failing = await _agent(CardJson(meaning, {"turn": "?"})).decide("t1", _to_card())
    monkeypatch.setattr(voice_agent, "UNFINISHED_WAIT_SEC", 0.02)
    slow = CardJson(meaning, decision_gate=asyncio.Event())
    late = await asyncio.wait_for(_agent(slow).decide("t1", _to_card()), 2)
    for decision in (failing, late):
        assert (decision.meaning, decision.turn, decision.action) == (meaning, "complete", action)
    assert slow.cancelled == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    _reply("thinking", "listen", ""), _reply(action="listen", say=""), _reply(say="")])
async def test_there_is_no_check_in_while_a_card_is_open(reply: dict[str, object]) -> None:
    transport = CardJson("other", reply)
    decision = await _agent(transport).decide("t1", _to_card(final_call=True))
    assert (decision.action, decision.say) == ("reply", "The message is waiting for you.")
    (call,) = transport.asked("voice_decision")
    assert "instruction" not in str(call["user_payload"])  # which asks for a question


def test_no_sentence_said_around_a_card_holds_an_answer_to_it() -> None:
    # The microphone may pick up the last word of one of these, and it comes back as the user's.
    said = [*VOICE_WAITING.values(), VOICE_CANNOT_CHANGE_TEXT, VOICE_CHANGE_CARD_TEXT,
            VOICE_CARD_GONE_TEXT, VOICE_CHANGE_TOO_LONG_TEXT]
    answers = {"yes", "no", "okay", "ok", "sure", "go", "stop", "wait", "approve", "approval"}
    for sentence in said:
        assert not answers & set(sentence.lower().strip(".").split()), sentence
        assert not sentence.endswith("?")
    assert VOICE_WAITING["send"] in SCREEN_NEEDS_USER["waiting"]
    assert "your yes" not in SCREEN_NEEDS_USER["waiting"]
