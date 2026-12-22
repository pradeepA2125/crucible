"""Screen content stays out of provider debug files and logs (god mode eyes, task 7b).

While a call is private, a model request and its reply hold what is on the user's screen."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_ollama_transport import _FakeAsyncClient, _ok_response
from test_openai_compatible_transport import _NoChoicesResponse, _transport
from test_openai_transport import FakeResponses, _call_done, _completed
from test_openai_transport import _transport as _openai_transport
from test_turboquant_transport import (
    _content_chunk,
    _FakeStreamClient,
    _ok_stream,
    _sse_stream,
    _thinking_chunk,
)
from test_watsonx_transport import FakeModelInference, _make_transport

import agentd.providers.groq_transport as groq_module
import agentd.providers.openai_compatible_transport as compatible_module
import agentd.providers.openai_transport as openai_module
from agentd.private_call import is_private_call, private_call
from agentd.providers.ollama_transport import OllamaJsonTransport
from agentd.providers.turboquant_transport import DEVSTRAL, TurboQuantTransport
from agentd.telemetry import tracer

pytestmark = pytest.mark.usefixtures("provider_retry_sleep")

SECRET = "Dinner with Dana at 7pm"
SCHEMA: dict[str, object] = {
    "type": "object", "properties": {"summary": {"type": "string"}},
    "required": ["summary"], "additionalProperties": False,
}
REQUEST: dict[str, Any] = {
    "model": "m", "schema_name": "screen_step", "schema": SCHEMA,
    "system_instructions": "look", "user_payload": {"screen": SECRET},
}


@pytest.fixture
def logs(caplog: pytest.LogCaptureFixture,
         monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.LogCaptureFixture]:
    # agentd.main turns propagation off, which would hide every record from caplog.
    monkeypatch.setattr(logging.getLogger("agentd"), "propagate", True)
    with caplog.at_level(logging.DEBUG, logger="agentd"):
        yield caplog


@pytest.fixture(params=[True, False], ids=["private", "ordinary"])
def private(request: pytest.FixtureRequest) -> Iterator[bool]:
    if request.param:
        with private_call():
            yield True
    else:
        yield False


def _files(root: Path) -> list[str]:
    return sorted(path.name for path in root.rglob("*") if path.is_file())


def test_a_private_call_is_scoped() -> None:
    assert not is_private_call()
    with private_call():
        assert is_private_call()
    assert not is_private_call()


# ------------------------------------------------------------------ debug dumps


@pytest.mark.asyncio
async def test_native_request_dump(
    private: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(openai_module, "provider_debug_root", lambda name: tmp_path / name)
    fake = FakeResponses([_call_done("screen_step", {"summary": "ok"}), _completed()])
    await _openai_transport(fake, plan_route=True).generate_json(**REQUEST)
    assert _files(tmp_path) == ([] if private else ["native-screen_step.json"])


@pytest.mark.asyncio
@pytest.mark.parametrize(("json_mode", "dump"), [
    ("strict", "debug-req-screenstep.json"),
    ("json_object", "debug-req-screenstep-fallback.json"),
])
async def test_compatible_request_dump(
    private: bool, json_mode: str, dump: str, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compatible_module, "provider_debug_root", lambda name: tmp_path / name)
    transport, _ = _transport([json.dumps({"summary": "ok"})], json_mode=json_mode)
    await transport.generate_json(**REQUEST)
    assert _files(tmp_path) == ([] if private else [dump])


class _RefusedWithBody(Exception):
    body = {"error": {"message": f"refused: {SECRET}"}}


class _RefusingCompletions:
    async def create(self, **kwargs: object) -> object:
        raise _RefusedWithBody


@pytest.mark.asyncio
async def test_groq_request_and_error_dumps(
    private: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(groq_module, "provider_debug_root", lambda name: tmp_path / name)
    transport = groq_module.GroqJsonTransport(
        api_key="test-key", completions_client=_RefusingCompletions())
    with pytest.raises(_RefusedWithBody):
        await transport.generate_json(**REQUEST)
    assert _files(tmp_path) == (
        [] if private else ["debug-err-screenstep.json", "debug-req-screenstep.json"])


# ------------------------------------------------------------------ logs


def _assert_logged(
    logs: pytest.LogCaptureFixture, private: bool, *kept: str, error: str = "",
) -> None:
    """A private call drops the content and names the exception's type; an ordinary one
    logs as before."""
    assert (SECRET in logs.text) is not private
    for text in (*kept, *([error] if private else [])):
        assert text in logs.text


@pytest.mark.asyncio
async def test_ollama_reply(private: bool, logs: pytest.LogCaptureFixture) -> None:
    client = _FakeAsyncClient([_ok_response(json.dumps({"summary": SECRET}))])
    await OllamaJsonTransport(http_client=client).generate_json(**REQUEST)
    _assert_logged(logs, private, "schema=screen_step")


@pytest.mark.asyncio
async def test_ollama_unparseable_reply(private: bool, logs: pytest.LogCaptureFixture) -> None:
    client = _FakeAsyncClient([_ok_response(f"{{summary: {SECRET}}}")])
    with pytest.raises(RuntimeError, match="not valid JSON"):
        await OllamaJsonTransport(http_client=client).generate_json(**REQUEST)
    _assert_logged(logs, private, "applied repair")


@pytest.mark.asyncio
async def test_compatible_unparseable_reply(
    private: bool, logs: pytest.LogCaptureFixture, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compatible_module, "provider_debug_root", lambda name: tmp_path / name)
    reply = f'{{"summary": {SECRET}}}'
    transport, _ = _transport([reply, reply])
    with pytest.raises(RuntimeError):
        await transport.generate_json(**REQUEST)
    _assert_logged(logs, private, "screen_step", error="RuntimeError")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    RuntimeError(f"bad request near {SECRET}"),
    compatible_module.TransientTransportError(f"stream broke at {SECRET}"),
])
async def test_compatible_failure_that_quotes_the_request(
    private: bool, failure: Exception, logs: pytest.LogCaptureFixture, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compatible_module, "provider_debug_root", lambda name: tmp_path / name)
    # Strict fails, then the fallback answers; a transient failure hits the fallback too,
    # which retries it.
    failures = 2 if isinstance(failure, compatible_module.TransientTransportError) else 1
    transport, _ = _transport([failure] * failures + [json.dumps({"summary": "ok"})])
    await transport.generate_json(**REQUEST)
    _assert_logged(logs, private, "screen_step", error=type(failure).__name__)


class _SecretNoChoices(_NoChoicesResponse):
    def __init__(self) -> None:
        super().__init__()
        self.error = SECRET


def test_compatible_reply_without_choices(
    private: bool, logs: pytest.LogCaptureFixture,
) -> None:
    transport, _ = _transport([])
    with pytest.raises(RuntimeError, match="missing choices"):
        transport._extract_text(_SecretNoChoices())
    _assert_logged(logs, private, "missing choices")


@pytest.mark.asyncio
async def test_compatible_rejected_stream_usage(
    private: bool, logs: pytest.LogCaptureFixture,
) -> None:
    transport, _ = _transport([ValueError(f"unknown field near {SECRET}"), "stream"])
    await transport._open_stream({"model": "m", "messages": []})
    _assert_logged(logs, private, "stream usage mode", error="ValueError")


@pytest.mark.asyncio
async def test_turboquant_thinking(private: bool, logs: pytest.LogCaptureFixture) -> None:
    lines = _sse_stream(_thinking_chunk(SECRET), _content_chunk('{"summary": "ok"}'))
    transport = TurboQuantTransport(
        profile=DEVSTRAL, http_client=_FakeStreamClient([_ok_stream(lines)]))
    await transport.generate_json(**REQUEST)
    _assert_logged(logs, private, "schema=screen_step")


@pytest.mark.asyncio
async def test_watsonx_thinking(
    private: bool, logs: pytest.LogCaptureFixture, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CRUCIBLE_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(
        FakeModelInference, "response_text", f'<think>{SECRET}</think>{{"summary": "ok"}}')
    await _make_transport(monkeypatch).generate_json(**REQUEST)
    _assert_logged(logs, private, "schema=screen_step")
    assert _files(tmp_path) == ([] if private else ["watsonx_thinking.log"])


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["generate_json", "generate_text"])
async def test_watsonx_failure_that_quotes_the_reply(
    private: bool, method: str, logs: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def achat(self: FakeModelInference, **kwargs: object) -> dict[str, object]:
        raise RuntimeError(f"not valid JSON, timed out: {SECRET}")

    monkeypatch.setattr(FakeModelInference, "achat", achat)
    transport = _make_transport(monkeypatch, max_retries=1)
    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    request = {key: value for key, value in REQUEST.items()
               if method == "generate_json" or key not in ("schema", "schema_name")}
    with pytest.raises(RuntimeError):
        await getattr(transport, method)(**request)
    _assert_logged(logs, private, "Watsonx", "retry 1/1", error="RuntimeError")


async def _no_sleep(_delay: float) -> None:
    return None


def test_tracing_captures_no_content_of_a_private_call(monkeypatch: pytest.MonkeyPatch) -> None:
    # Set directly, so this runs without the tracing packages.
    monkeypatch.setattr(tracer, "_tracer", object())
    monkeypatch.setattr(tracer, "_capture_content", True)
    assert tracer.capture_content()
    with private_call():
        assert not tracer.capture_content()
    assert tracer.capture_content()
