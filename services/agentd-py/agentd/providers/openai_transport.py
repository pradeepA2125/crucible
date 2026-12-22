"""OpenAI Responses API transport, for an API key or a ChatGPT plan sign-in.

Every request streams with `store: false` and an `input` array. That is what the
ChatGPT plan route requires, and it is equally valid with an API key, so both
credential kinds share one request builder; `plan_route` only strips the fields the
plan route rejects. Success means a `response.completed` event — a stream that ends
without one is a transient failure, and `response.failed` / `response.incomplete` are
errors (https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference).

Schemas go through the strict-schema codec (`openai_strict_schema`), so the engine
sends and receives the same shapes it does on every other provider.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
from uuid import uuid4

import openai
from openai import AsyncOpenAI

from agentd.performance import mark, profile_async, span
from agentd.providers.context_observation import (
    ContextInputObserver,
    begin_context,
    estimate_request_input,
    finish_context,
    report_context,
)
from agentd.providers.context_overflow import detect_overflow
from agentd.providers.contracts import (
    ModelJsonTransport,
    normalize_image_attachments,
    payload_without_image_attachments,
)
from agentd.providers.image_capabilities import require_image_capability
from agentd.providers.image_parts import history_messages, redact_image_parts
from agentd.providers.openai_compatible_transport import (
    TransientTransportError,
    _classify_retry_reason,
    _jittered,
    _within_deadline,
)
from agentd.providers.openai_native import (
    HISTORY_KEY,
    SessionInputs,
    native_actions,
    session_id_for,
    to_native_input,
)
from agentd.providers.openai_strict_schema import encode_strict_schema
from agentd.providers.plan_access import (
    TRANSIENT_PLAN_CODES,
    PlanNotEligible,
    PlanSessionInvalid,
    PlanUnsupportedCapability,
    classify_plan_error,
)
from agentd.providers.private_call import is_private_call
from agentd.providers.reasoning_effort import EFFORT_OVERRIDE, EffortSupport, ReasoningEffort
from agentd.providers.token_progress import ProgressTicker, int_or_none
from agentd.providers.usage import METER, USAGE_OWNER
from agentd.runtime.artifacts import provider_debug_root

logger = logging.getLogger(__name__)

# The only request fields sent on the plan route. Everything on the preview's
# unsupported list (temperature, max_output_tokens, metadata, truncation, user,
# previous_response_id, …) is absent by construction; this set makes that checkable.
PLAN_ROUTE_FIELDS = frozenset({
    "model", "instructions", "input", "stream", "store", "text", "reasoning", "include",
    "tools", "tool_choice", "parallel_tool_calls",
})
_RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
_THINKING_EVENTS = frozenset({
    "response.reasoning_summary_text.delta", "response.reasoning_text.delta",
})
_SCHEMA_NAME_RE = re.compile(r"[^A-Za-z0-9_-]")
# Our rungs to the Responses API's values. OFF is "none": the live plan route lists
# none/low/medium/high/xhigh/max for gpt-5.6 models.
_EFFORT_WIRE: dict[ReasoningEffort, str] = {
    ReasoningEffort.OFF: "none", ReasoningEffort.NONE: "none",
    ReasoningEffort.MINIMAL: "minimal", ReasoningEffort.XHIGH: "xhigh",
    ReasoningEffort.ULTRA: "ultra", ReasoningEffort.LOW: "low",
    ReasoningEffort.MEDIUM: "medium", ReasoningEffort.HIGH: "high", ReasoningEffort.MAX: "max",
}


class BearerSource(Protocol):
    async def bearer(self) -> str: ...

    async def on_unauthorized(self) -> bool:
        """After a 401: get a fresh credential. True means retrying is worthwhile."""
        ...


class StaticBearer:
    """An API key. Nothing to refresh."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def bearer(self) -> str:
        return self._api_key

    async def on_unauthorized(self) -> bool:
        return False


@dataclass(frozen=True)
class _Reply:
    text: str
    call: tuple[str, str] | None = None  # legacy singleton
    calls: list[tuple[str, str, str]] = field(default_factory=list)


class _Unauthorized(Exception):
    def __init__(self, cause: openai.APIStatusError) -> None:
        super().__init__(str(cause))
        self.cause = cause


def _add_native_images(
    items: list[dict[str, Any]], attachments: object, supports_vision: bool,
) -> None:
    if not supports_vision or not items:
        return
    images = normalize_image_attachments(attachments)
    if not images:
        return
    target = items[-1]
    if target.get("role") != "user":
        return
    text = target.get("content")
    if not isinstance(text, str):
        return
    target["content"] = [{"type": "input_text", "text": text}]
    target["content"].extend(
        {"type": "input_image", "image_url": url, "detail": "high"}
        for url, _mime, _data in images
    )


class OpenAIJsonTransport(ModelJsonTransport):
    supports_vision: bool = True
    supports_anyof_grammar: bool = True
    supports_token_progress: bool = True
    supports_context_input: bool = True

    def __init__(
        self,
        *,
        api_key: str | None = None,
        bearer: BearerSource | None = None,
        plan_route: bool = False,
        max_output_tokens: int | None = None,
        timeout_sec: float = 120.0,
        stream_timeout_sec: float = 600.0,
        max_retries: int = 4,
        retry_base_delay: float = 5.0,
        responses_client: Any | None = None,
        native_tools: bool | None = None,
        plan_model_lookup: Callable[[str], Any] | None = None,
    ) -> None:
        self._plan_model_lookup = plan_model_lookup
        self._plan_route = plan_route
        # Actions as native function calls with history as native items (see
        # openai_native.py). The plan route's Codex-tuned models need it; the API-key
        # route keeps schema-constrained text unless asked.
        self._native_tools = plan_route if native_tools is None else native_tools
        self._max_output_tokens = max_output_tokens
        self._timeout_sec = timeout_sec
        self._stream_timeout_sec = stream_timeout_sec
        self._max_retries = max(0, max_retries)
        self._retry_base_delay = retry_base_delay
        self._fixed_responses = responses_client
        self._effort: ReasoningEffort | None = None
        self._effort_rejected: dict[ReasoningEffort, str] = {}
        self._client_token: str | None = None
        self._client_responses: Any = None
        self._sessions = SessionInputs()
        # Unowned calls (validation/background work) still need a stable cache
        # stream, isolated from other transport instances/accounts.
        self._cache_owner = f"transport:{uuid4()}"
        if bearer is not None:
            self._bearer: BearerSource = bearer
        else:
            resolved = api_key or os.getenv("OPENAI_API_KEY")
            if not resolved and responses_client is None:
                msg = "OPENAI_API_KEY is required for OpenAIJsonTransport"
                raise RuntimeError(msg)
            self._bearer = StaticBearer(resolved or "")

    # ------------------------------------------------------------ reasoning effort

    def set_reasoning_effort(self, level: ReasoningEffort | None) -> None:
        """The effective rung (already clamped by the runtime). None sends no field."""
        self._effort = level

    async def reasoning_effort_support(self, model: str) -> EffortSupport:
        """Plan catalog options take precedence; API-key/unknown catalogs use fallback.

        A probative rejection overrides stale metadata for this transport.
        """
        if self._plan_route and self._plan_model_lookup is not None:
            entry = await self._plan_model_lookup(model)
            support = getattr(entry, "reasoning_effort_support", None)
            if isinstance(support, EffortSupport) and support.control is not None:
                # Learned rejections override a catalog that is temporarily stale.
                options = tuple(
                    row for row in support.control.options
                    if row.value not in self._effort_rejected
                )
                default = support.control.default
                return EffortSupport(
                    supported=support.supported - self._effort_rejected.keys(),
                    unsupported=dict(self._effort_rejected),
                    control=replace(
                        support.control, options=options,
                        default=default if default not in self._effort_rejected else None,
                    ),
                )
        return EffortSupport(unsupported=dict(self._effort_rejected))

    def _note_effort_rejection(self, exc: Exception, body: dict[str, Any]) -> bool:
        """A 400 naming `reasoning.effort` proves THIS rung is unsupported: mark it,
        drop the field for this process, and let the caller retry once without it."""
        override = EFFORT_OVERRIDE.get()
        if (override is None and self._effort is None) or "effort" not in body.get("reasoning", {}):
            return False
        if getattr(exc, "status_code", None) != 400:
            return False
        if getattr(exc, "param", None) != "reasoning.effort":
            return False
        if override is not None:
            # Only this call asked for it: drop it here and keep the saved effort.
            body["reasoning"].pop("effort", None)
            if not body["reasoning"]:
                body.pop("reasoning")
            return True
        assert self._effort is not None
        self._effort_rejected[self._effort] = f"this model rejected '{self._effort}'"
        logger.warning("[effort] OpenAI rejected reasoning effort %s; dropping it", self._effort)
        self._effort = None
        body["reasoning"].pop("effort", None)
        if not body["reasoning"]:
            body.pop("reasoning")
        return True

    # ------------------------------------------------------------ public API

    async def generate_json(
        self,
        *,
        model: str,
        schema_name: str,
        schema: dict[str, object],
        system_instructions: str,
        user_payload: dict[str, object],
        image_attachments: object = None,
        image_assets: object = None,
        on_thinking: Callable[[str], None] | None = None,
        on_retry: Callable[[int, int, str, str], None] | None = None,
        on_progress: Callable[..., None] | None = None,
        on_usage: Callable[[int, int], None] | None = None,
        on_context_input: ContextInputObserver | None = None,
    ) -> dict[str, object]:
        await require_image_capability(self, model, image_assets, image_attachments)
        if self._native_tools:
            return await self._generate_native(
                model=model, schema_name=schema_name, schema=schema,
                system_instructions=system_instructions, user_payload=user_payload,
                image_attachments=image_attachments, image_assets=image_assets,
                on_thinking=on_thinking, on_retry=on_retry, on_progress=on_progress,
                on_usage=on_usage, on_context_input=on_context_input)
        codec = encode_strict_schema(schema)
        body = self._body(model, system_instructions, user_payload, image_attachments)
        if image_assets:
            body["input"] = history_messages(
                user_payload, image_assets, "responses", image_attachments)
        body["text"] = {"format": {
            "type": "json_schema",
            "name": _SCHEMA_NAME_RE.sub("_", schema_name)[:64],
            "schema": codec.schema,
            "strict": True,
        }}
        text = (await self._run(body, on_thinking, on_retry, on_progress, on_usage,
                                first_action=True, on_context_input=on_context_input)).text
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            msg = f"OpenAI output is not valid JSON: {text[:500]}"
            raise RuntimeError(msg) from exc
        if not isinstance(payload, dict):
            msg = "OpenAI output must be a JSON object"
            raise RuntimeError(msg)
        return codec.decode(payload)

    async def generate_text(
        self,
        *,
        model: str,
        system_instructions: str,
        user_payload: dict[str, object],
        on_thinking: Callable[[str], None] | None = None,
        on_context_input: ContextInputObserver | None = None,
    ) -> str:
        body = self._body(model, system_instructions, user_payload)
        return (await self._run(body, on_thinking, None, None, None,
                               on_context_input=on_context_input)).text.strip()

    async def _generate_native(
        self,
        *,
        model: str,
        schema_name: str,
        schema: dict[str, object],
        system_instructions: str,
        user_payload: dict[str, object],
        image_attachments: object = None,
        image_assets: object = None,
        on_thinking: Callable[[str], None] | None,
        on_retry: Callable[[int, int, str, str], None] | None,
        on_progress: Callable[..., None] | None,
        on_usage: Callable[[int, int], None] | None,
        on_context_input: ContextInputObserver | None = None,
    ) -> dict[str, object]:
        actions = native_actions(schema, schema_name)
        instructions = system_instructions + actions.instructions
        body = self._body(model, instructions, user_payload, image_attachments)
        items = to_native_input(user_payload, actions, image_assets)
        _add_native_images(items, image_attachments, self.supports_vision)
        body["tools"] = actions.tools
        # One native action per response; tool_calls carries the entire scheduler batch.
        body["tool_choice"] = actions.tool_choice
        body["parallel_tool_calls"] = False
        has_history = isinstance(user_payload.get(HISTORY_KEY), list)
        # Without history the one message changes every call: the stream is its instructions.
        session = (session_id_for(USAGE_OWNER.get(), instructions,
                                  items[0] if has_history else None)
                   if self._plan_route else None)
        key = None
        if session is not None and has_history:
            key = SessionInputs.key(session, schema_name, instructions, actions.tools)
            body["input"] = self._sessions.build(key, items)
        else:
            body["input"] = items
        headers = {"session_id": session} if session is not None else None
        _dump_native_request(schema_name, body)
        reply = await self._run(body, on_thinking, on_retry, on_progress, on_usage,
                                native=True, headers=headers, on_context_input=on_context_input)
        assert reply.call is not None  # _stream_once raises when the model didn't call
        if len(reply.calls) > 1:
            raise RuntimeError("multiple function calls on a single-action provider path; "
                               "mixed actions are invalid")
        result = actions.decode_call(*reply.call)
        if key is not None:
            self._sessions.commit(key, items, body["input"])
        if result.get("type") == "tool_calls" and reply.calls:
            result["provider_call_id"] = reply.calls[0][2]
        return result

    # ------------------------------------------------------------ request

    def _body(
        self, model: str, system_instructions: str, user_payload: dict[str, object],
        image_attachments: object = None,
    ) -> dict[str, Any]:
        text = json.dumps(payload_without_image_attachments(user_payload))
        images = normalize_image_attachments(image_attachments)
        content: object = text
        if images and self.supports_vision:
            content = [{"type": "input_text", "text": text}]
            content.extend(
                {"type": "input_image", "image_url": url, "detail": "high"}
                for url, _mime, _data in images
            )
        body: dict[str, Any] = {
            "model": model,
            "instructions": system_instructions,
            "input": [{"role": "user", "content": content}],
            "stream": True,
            "store": False,
        }
        if self._max_output_tokens is not None and not self._plan_route:
            body["max_output_tokens"] = self._max_output_tokens
        reasoning: dict[str, str] = {}
        if self._plan_route:
            # Plan models default to no summary, which leaves the thinking pane empty for
            # the whole turn. Not asked for on the API-key route: summaries there can
            # require organization verification.
            reasoning["summary"] = "auto"
        effort = EFFORT_OVERRIDE.get() or self._effort
        if effort is not None:
            reasoning["effort"] = _EFFORT_WIRE[effort]
        if reasoning:
            body["reasoning"] = reasoning
        return body

    @profile_async("provider.auth")
    async def _responses(self) -> Any:
        if self._fixed_responses is not None:
            return self._fixed_responses
        token = await self._bearer.bearer()
        if token != self._client_token:
            # The SDK's own retries are off: one retry policy (ours) decides what a
            # failure means, including the plan errors that must never be retried.
            client = AsyncOpenAI(api_key=token, max_retries=0, timeout=self._timeout_sec,
                                 base_url="https://api.openai.com/v1")
            self._client_token, self._client_responses = token, client.responses
        return self._client_responses

    async def _run(
        self,
        body: dict[str, Any],
        on_thinking: Callable[[str], None] | None,
        on_retry: Callable[[int, int, str, str], None] | None,
        on_progress: Callable[..., None] | None,
        on_usage: Callable[[int, int], None] | None,
        *,
        first_action: bool = False,
        native: bool = False,
        headers: dict[str, str] | None = None,
        on_context_input: ContextInputObserver | None = None,
    ) -> _Reply:
        if self._plan_route:
            extra = set(body) - PLAN_ROUTE_FIELDS
            if extra:
                msg = f"plan route request carries unsupported fields: {sorted(extra)}"
                raise ValueError(msg)
            if not headers or "session_id" not in headers:
                # Apply to ALL entry points, including plain text and strict JSON.
                # Resolve before the retry loop: refresh/transient retries must
                # retain the same stream. Dynamic input must not name the stream.
                shape = {k: body[k] for k in (
                    "model", "tools", "tool_choice", "parallel_tool_calls", "text", "reasoning",
                ) if k in body}
                session = session_id_for(
                    USAGE_OWNER.get() or self._cache_owner,
                    body.get("instructions", ""), shape,
                )
                assert session is not None
                headers = {**(headers or {}), "session_id": session}
        # A 401 gets exactly one refresh-and-retry, outside the transient retry budget.
        refreshed = False
        attempt = 0
        while True:
            try:
                return await self._stream_once(body, on_thinking, on_progress, on_usage,
                                               first_action=first_action, native=native,
                                               headers=headers, on_context_input=on_context_input)
            except _Unauthorized as exc:
                if not refreshed and await self._bearer.on_unauthorized():
                    refreshed = True
                    continue
                raise self._unauthorized_error(exc.cause) from exc.cause
            except Exception as exc:
                if self._note_effort_rejection(exc, body):
                    continue
                if not _is_transient(exc) or attempt >= self._max_retries:
                    raise
                attempt += 1
                await self._backoff(attempt, exc, on_retry)

    @profile_async("provider.retry_wait")
    async def _backoff(
        self, attempt: int, exc: Exception,
        on_retry: Callable[[int, int, str, str], None] | None,
    ) -> None:
        delay = _jittered(min(self._retry_base_delay * (2 ** (attempt - 1)), 60.0))
        logger.warning("OpenAI transient error (attempt %d/%d), retrying in %.0fs: %s",
                       attempt, self._max_retries, delay, exc.__class__.__name__)
        if callable(on_retry):
            on_retry(attempt, self._max_retries, _classify_retry_reason(exc),
                     f"⏳ {exc.__class__.__name__} — retrying in {delay:.0f}s "
                     f"(attempt {attempt}/{self._max_retries})…")
        await asyncio.sleep(delay)

    async def _stream_once(
        self,
        body: dict[str, Any],
        on_thinking: Callable[[str], None] | None,
        on_progress: Callable[..., None] | None,
        on_usage: Callable[[int, int], None] | None,
        *,
        first_action: bool = False,
        native: bool = False,
        headers: dict[str, str] | None = None,
        on_context_input: ContextInputObserver | None = None,
    ) -> _Reply:
        # Client acquisition is not a physical request and must not replace context.
        responses = await self._responses()
        # Keep observation settlement outside all early-return/error paths.
        begin_context(on_context_input, body)
        try:
            return await self._stream_once_observed(
                responses, body, on_thinking, on_progress, on_usage,
                first_action=first_action, native=native, headers=headers,
                on_context_input=on_context_input)
        finally:
            finish_context(on_context_input)

    @profile_async("provider.stream")
    async def _stream_once_observed(
        self,
        responses: Any,
        body: dict[str, Any],
        on_thinking: Callable[[str], None] | None,
        on_progress: Callable[..., None] | None,
        on_usage: Callable[[int, int], None] | None,
        *,
        first_action: bool = False,
        native: bool = False,
        headers: dict[str, str] | None = None,
        on_context_input: ContextInputObserver | None = None,
    ) -> _Reply:
        ticker = ProgressTicker(on_progress, input_n=estimate_request_input(
            str(body.get("model", "")), body))
        ticker.start()
        try:
            extra = {"extra_headers": headers} if headers else {}
            with span("provider.response_headers"):
                stream = await asyncio.wait_for(responses.create(**body, **extra),
                                                timeout=self._timeout_sec)
        except TimeoutError as exc:
            msg = f"OpenAI responses.create timed out after {self._timeout_sec}s"
            raise TransientTransportError(msg) from exc
        except openai.APIStatusError as exc:
            raise self._status_error(exc) from exc

        texts: dict[str | None, list[str]] = {}  # per output item: never join items
        phases: dict[str | None, str | None] = {}
        call: tuple[str, str] | None = None
        calls: dict[int, tuple[str, str, str]] = {}
        completed: Any = None
        summary_parts = 0
        first_content = True
        try:
            async for event in _within_deadline(stream, self._stream_timeout_sec):
                kind = getattr(event, "type", "")
                if first_content and (kind in _THINKING_EVENTS or kind in {
                    "response.output_text.delta", "response.function_call_arguments.delta"
                }):
                    mark("provider.first_content")
                    first_content = False
                if kind == "response.output_text.delta":
                    texts.setdefault(getattr(event, "item_id", None), []).append(event.delta)
                    ticker.output(event.delta)
                elif kind == "response.function_call_arguments.delta":
                    # Native actions carry edits/reports in argument deltas rather
                    # than output_text. Count them while they arrive; execution
                    # still uses only the completed, validated action below.
                    ticker.output(event.delta)
                elif kind == "response.output_item.done":
                    item = getattr(event, "item", None)
                    if native and getattr(item, "type", None) == "function_call":
                        name = str(getattr(item, "name", ""))
                        arguments = str(getattr(item, "arguments", "") or "{}")
                        identity = str(getattr(item, "call_id", "") or getattr(item, "id", ""))
                        calls[int(getattr(event, "output_index", len(calls)))] = (
                            name,
                            arguments,
                            identity,
                        )
                        if call is None:
                            call = (name, arguments)
                    elif native and getattr(item, "type", None) == "message":
                        # A preamble ("I'll read the file first") — prose, not an action.
                        preamble = "".join(texts.get(getattr(item, "id", None), []))
                        if preamble.strip() and callable(on_thinking):
                            on_thinking(preamble + "\n\n")
                    elif getattr(item, "type", None) == "message":
                        item_id = getattr(item, "id", None)
                        phases[item_id] = getattr(item, "phase", None)
                        action = "".join(texts.get(item_id, []))
                        if first_action and _is_json_object(action):
                            # The one action we asked for. What follows is the model
                            # acting out results it never received; stop paying for it.
                            await _close(stream)
                            ticker.finish()
                            return _Reply(action)
                elif kind == "response.reasoning_summary_part.added":
                    # Each part is its own headline; keep them on separate lines.
                    if summary_parts and callable(on_thinking):
                        on_thinking("\n\n")
                    summary_parts += 1
                elif kind in _THINKING_EVENTS:
                    if callable(on_thinking):
                        on_thinking(event.delta)
                    ticker.thinking(event.delta)
                elif kind == "response.completed":
                    completed = event.response
                    report_context(
                        on_context_input, getattr(completed, "usage", None), "input_tokens")
                    break
                elif kind == "response.failed":
                    raise _failed_error(getattr(event.response, "error", None))
                elif kind == "response.incomplete":
                    details = getattr(event.response, "incomplete_details", None)
                    reason = getattr(details, "reason", None) or "unknown"
                    msg = f"OpenAI response incomplete ({reason}); output was cut off"
                    raise RuntimeError(msg)
                elif kind == "error":
                    # The plan route nests the details: {"type": "error", "error": {…}}.
                    raise _failed_error(getattr(event, "error", None) or event)
        except openai.APIStatusError as exc:
            raise self._status_error(exc) from exc
        except openai.APIError as exc:
            # An SSE `error` event inside an HTTP 200 stream: the SDK raises a plain
            # APIError carrying the event's code. Measured live: this is how the plan
            # route reports its usage limit, not with the documented 429.
            if isinstance(exc, openai.APIConnectionError):
                raise
            raise _failed_error(exc) from exc
        if completed is None:
            msg = "OpenAI stream ended before response.completed"
            raise TransientTransportError(msg)

        usage = getattr(completed, "usage", None)
        input_tokens = int_or_none(getattr(usage, "input_tokens", None))
        output_tokens = int_or_none(getattr(usage, "output_tokens", None))
        reasoning_tokens = int_or_none(getattr(
            getattr(usage, "output_tokens_details", None), "reasoning_tokens", None))
        ticker.finish(thinking_tokens=reasoning_tokens, output_tokens=output_tokens,
                      input_tokens=input_tokens)
        cached = int_or_none(getattr(
            getattr(usage, "input_tokens_details", None), "cached_tokens", None))
        from agentd.performance import context_measurement
        context_measurement({"layer": "provider_usage", "input_tokens": input_tokens,
                             "output_tokens": output_tokens, "cached_input_tokens": cached,
                             "reasoning_tokens": reasoning_tokens})
        if cached:
            # Per agent/thread/team, next to the prompt tokens the loop records: the
            # share of input the provider served from cache (what a plan can discount).
            METER.record(USAGE_OWNER.get(), cached=cached)
        if on_usage is None:
            # Auxiliary memory calls have no engine usage callback. Their input
            # and output must still be visible in the owner's quota accounting.
            METER.record(USAGE_OWNER.get(), prompt=input_tokens or 0,
                         completion=output_tokens or 0)
        if self._plan_route and input_tokens:
            # One line per call, so a miss shows up with its owner instead of only in totals.
            logger.info("[cache] owner=%s session=%s input=%d cached=%d (%d%%)",
                        USAGE_OWNER.get(), bool(headers), input_tokens, cached or 0,
                        100 * (cached or 0) // input_tokens)
        if on_usage is not None and input_tokens is not None and output_tokens is not None:
            on_usage(input_tokens, output_tokens)

        text = _answer_text(texts, phases)
        if native:
            if call is None:
                # A correctable model error: the loop's malformed-output path retries.
                msg = f"the model replied without calling a function: {text[:300]!r}"
                raise RuntimeError(msg)
            return _Reply(text, call, [calls[key] for key in sorted(calls)])
        if not text.strip():
            msg = "OpenAI response contained no output_text"
            raise RuntimeError(msg)
        return _Reply(text)

    # ------------------------------------------------------------ errors

    def _status_error(self, exc: openai.APIStatusError) -> Exception:
        body = exc.body if isinstance(exc.body, dict) else {}
        nested = body.get("error")
        error = nested if isinstance(nested, dict) else body
        code = getattr(exc, "code", None) or error.get("code")
        message = str(error.get("message") or body.get("detail") or exc.message)
        if self._plan_route and exc.status_code == 400 and (
            "image" in str(code).lower() or "image input" in message.lower()
        ):
            return PlanUnsupportedCapability(message, status=400, request_id=exc.request_id)
        stopped = classify_plan_error(code, message, status=exc.status_code,
                                      request_id=exc.request_id,
                                      param=getattr(exc, "param", None) or body.get("param"))
        if stopped is not None:
            return stopped
        overflow = detect_overflow(exc.status_code, f"{code}: {message}")
        if overflow is not None:
            return overflow
        if code in TRANSIENT_PLAN_CODES:
            return TransientTransportError(f"{code}: {message}")
        if exc.status_code == 401:
            return _Unauthorized(exc)
        if self._plan_route and exc.status_code == 400 and code is None and "detail" in body:
            # A direct-route admission refusal ({"detail": …}), e.g. a model this account
            # can't use. Input-determined: a retry or a correction message can't fix it.
            return PlanUnsupportedCapability(message, status=400, request_id=exc.request_id)
        if self._plan_route and exc.status_code == 403:
            # A direct-route admission refusal ({"detail": …}): policy or region.
            return PlanNotEligible(message, status=403, request_id=exc.request_id)
        return exc

    def _unauthorized_error(self, exc: openai.APIStatusError) -> Exception:
        if not self._plan_route:
            return exc
        body = exc.body if isinstance(exc.body, dict) else {}
        message = str(body.get("message") or body.get("detail") or exc.message)
        return PlanSessionInvalid(message, status=401, request_id=exc.request_id,
                                  code=getattr(exc, "code", None))


def _answer_text(texts: dict[str | None, list[str]], phases: dict[str | None, str | None]) -> str:
    """Plain-text reply: the `final_answer` message, else the last message.

    A response can hold several message items (`commentary` ones, then `final_answer`)
    and `response.completed` carries no output to read instead, so deltas are never
    joined across items. Structured output doesn't get here: it takes the FIRST
    complete action and stops (see `_stream_once`).
    """
    if not texts:
        return ""
    finals = [item for item, phase in phases.items() if phase == "final_answer" and item in texts]
    chosen = finals[-1] if finals else list(texts)[-1]
    return "".join(texts[chosen])


def _dump_native_request(schema_name: str, body: dict[str, Any]) -> None:
    """The exact native request (no credentials: those ride the HTTP header), so what
    the model saw stays inspectable next to the engine's own turn artifacts."""
    if is_private_call():
        return
    try:
        directory = provider_debug_root("chatgpt")
        directory.mkdir(parents=True, exist_ok=True)
        name = _SCHEMA_NAME_RE.sub("_", schema_name)[:64]
        (directory / f"native-{name}.json").write_text(
            json.dumps(redact_image_parts(body), indent=1, default=str), encoding="utf-8")
    except Exception:  # noqa: BLE001 — debugging aid only, never fails a call
        logger.debug("could not write the native request dump", exc_info=True)


def _is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except json.JSONDecodeError:
        return False


async def _close(stream: Any) -> None:
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            await close()
        except Exception:  # noqa: BLE001 — abandoning the stream anyway
            logger.debug("closing an abandoned response stream failed",
                         exc_info=not is_private_call())


def _failed_error(error: Any) -> Exception:
    code = getattr(error, "code", None)
    message = str(getattr(error, "message", None) or code or "response failed")
    stopped = classify_plan_error(code, message, param=getattr(error, "param", None))
    if stopped is not None:
        return stopped
    overflow = detect_overflow(None, f"{code}: {message}")
    if overflow is not None:
        return overflow
    if code in TRANSIENT_PLAN_CODES or code in ("server_error", "rate_limit_exceeded"):
        return TransientTransportError(f"{code}: {message}")
    return RuntimeError(f"OpenAI response failed ({code}): {message}")


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, TransientTransportError | TimeoutError | openai.APIConnectionError):
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status in _RETRYABLE_STATUS
