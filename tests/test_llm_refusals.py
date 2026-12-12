# SPDX-License-Identifier: Apache-2.0
"""A setting a model refuses: dropped, asked again, remembered (`llm.refusals`), and each provider's use of it.

The core is tested once, on a request of plain settings. Each provider then has its
own tests, since each API words a refusal its own way: OpenAI's through the SDK's
real `BadRequestError` and its ``param``/``code``, the others through the words of
their errors. The conftest forgets every refusal between tests.
"""

import logging
import types
from typing import Any

import pytest

from tests.optional_deps import ensure_importable  # pyright: ignore[reportMissingImports]

ensure_importable("openai")

import httpx2
import openai

from wactorz.agents.llm import refusals
from wactorz.agents.llm.providers.gemini import GeminiProvider
from wactorz.agents.llm.providers.nim import NIMProvider
from wactorz.agents.llm.providers.openai import OpenAIProvider
from wactorz.agents.llm.refusals import Droppable, refuses_field, send_dropping

MODEL = "a-model"


def _setting(name: str) -> Droppable:
    return Droppable(
        name,
        lambda params: name in params,
        lambda params: params.pop(name),
        lambda exc: refuses_field(exc, name),
    )


TEMPERATURE, EFFORT = _setting("temperature"), _setting("reasoning_effort")


class Server:
    """Answers each request from a queue, keeping a copy of what it was sent."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.sent: list[dict[str, Any]] = []

    async def __call__(self, params: dict[str, Any]) -> Any:
        self.sent.append(dict(params))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


# ── The core ─────────────────────────────────────────────────────────────────


async def test_a_refused_setting_is_dropped_asked_again_and_left_out_after() -> None:
    server = Server(RuntimeError("temperature is not supported by this model"), "ok", "ok")

    assert (
        await send_dropping(MODEL, "t", {"temperature": 0.2, "x": 1}, server, (TEMPERATURE,))
        == "ok"
    )
    await send_dropping(MODEL, "t", {"temperature": 0.2, "x": 1}, server, (TEMPERATURE,))

    assert server.sent == [{"temperature": 0.2, "x": 1}, {"x": 1}, {"x": 1}]


async def test_a_second_setting_refused_in_turn_is_dropped_too_each_once() -> None:
    server = Server(
        RuntimeError("Unsupported parameter: temperature"),
        RuntimeError("Unknown parameter: reasoning_effort"),
        "ok",
    )

    await send_dropping(
        MODEL, "t", {"temperature": 0.2, "reasoning_effort": "none"}, server, (TEMPERATURE, EFFORT)
    )

    assert server.sent == [
        {"temperature": 0.2, "reasoning_effort": "none"},
        {"reasoning_effort": "none"},
        {},
    ]


async def test_the_same_setting_refused_again_is_raised_not_looped() -> None:
    both = (TEMPERATURE, _setting("temperature"))
    server = Server(
        RuntimeError("temperature unsupported"), RuntimeError("temperature unsupported")
    )

    with pytest.raises(RuntimeError):
        await send_dropping(MODEL, "t", {"temperature": 0.2}, server, both)

    assert len(server.sent) == 2


@pytest.mark.parametrize(
    "error",
    [
        # A value out of range: the setting is taken, the configuration is wrong.
        RuntimeError("Invalid 'temperature': decimal above maximum value. Expected a value <= 2"),
        RuntimeError("temperature must be less than or equal to 1"),
        # Nothing to do with a setting.
        RuntimeError("rate limited"),
    ],
)
async def test_an_error_that_refuses_no_setting_is_raised_as_it_came(error: Exception) -> None:
    server = Server(error)

    with pytest.raises(RuntimeError) as caught:
        await send_dropping(MODEL, "t", {"temperature": 3.0}, server, (TEMPERATURE,))

    assert caught.value is error
    assert not refusals.has_refused(MODEL, "temperature")


async def test_another_model_still_gets_the_setting() -> None:
    server = Server(RuntimeError("temperature unsupported"), "ok", "ok")
    await send_dropping(MODEL, "t", {"temperature": 0.2}, server, (TEMPERATURE,))

    await send_dropping("another-model", "t", {"temperature": 0.2}, server, (TEMPERATURE,))

    assert server.sent[-1] == {"temperature": 0.2}


async def test_the_first_refusal_per_model_and_setting_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = Server(RuntimeError("temperature unsupported"), "ok", "ok")
    with caplog.at_level(logging.WARNING, logger=refusals.__name__):
        await send_dropping(MODEL, "openai", {"temperature": 0.2}, server, (TEMPERATURE,))
        # Learned: the next request goes without it, and says nothing.
        await send_dropping(MODEL, "openai", {"temperature": 0.2}, server, (TEMPERATURE,))

    assert [r.getMessage() for r in caplog.records] == [
        "[openai] a-model does not accept `temperature`; retrying without it and leaving it out "
        "for the rest of this process"
    ]


# ── OpenAI: the SDK's own error, read by param and code ──────────────────────


def _openai_error(param: str, code: str, message: str) -> openai.BadRequestError:
    request = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
    return openai.BadRequestError(
        message,
        response=httpx2.Response(400, request=request),
        body={"message": message, "type": "invalid_request_error", "param": param, "code": code},
    )


class _Completions:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **params: Any) -> Any:
        self.calls.append(dict(params))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _ok() -> Any:
    message = types.SimpleNamespace(content="ok", reasoning_content=None, tool_calls=None)
    usage = types.SimpleNamespace(prompt_tokens=1, completion_tokens=1)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)], usage=usage)


def _openai(model: str, completions: _Completions, base_url: str | None = None) -> OpenAIProvider:
    provider = OpenAIProvider.__new__(OpenAIProvider)
    provider.model, provider.base_url = model, base_url
    provider.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=completions))  # pyright: ignore[reportAttributeAccessIssue]
    return provider


async def test_openai_drops_a_temperature_its_reasoning_model_refuses_and_remembers() -> None:
    refused = _openai_error(
        "temperature",
        "unsupported_value",
        "Unsupported value: 'temperature' does not support 0.2 with this model. "
        "Only the default (1) value is supported.",
    )
    completions = _Completions(refused, _ok(), _ok())
    provider = _openai("gpt-5.4-mini", completions)

    await provider._complete([{"role": "user", "content": "x"}], temperature=0.2)  # pyright: ignore[reportPrivateUsage]
    await provider._complete([{"role": "user", "content": "x"}], temperature=0.2)  # pyright: ignore[reportPrivateUsage]

    assert [call.get("temperature") for call in completions.calls] == [0.2, None, None]


async def test_openai_reports_a_temperature_out_of_range() -> None:
    out_of_range = _openai_error(
        "temperature",
        "decimal_above_max_value",
        "Invalid 'temperature': decimal above maximum value.",
    )
    provider = _openai("gpt-4o", _Completions(out_of_range))

    with pytest.raises(openai.BadRequestError):
        await provider._complete([{"role": "user", "content": "x"}], temperature=3.0)  # pyright: ignore[reportPrivateUsage]


async def test_openai_remembers_a_refused_effort_so_it_is_refused_once() -> None:
    refused = _openai_error(
        "reasoning_effort", "unsupported_parameter", "Unsupported parameter: 'reasoning_effort'."
    )
    completions = _Completions(refused, _ok(), _ok())
    provider = _openai("gpt-4o", completions)

    for _ in range(2):
        await provider._complete([{"role": "user", "content": "x"}], reasoning_effort="high")  # pyright: ignore[reportPrivateUsage]

    assert ["reasoning_effort" in call for call in completions.calls] == [True, False, False]


async def test_a_server_that_refuses_the_template_switch_is_asked_without_it() -> None:
    # The words a compatible server gives for a field it does not take (pydantic's, as vLLM-style servers use).
    refused = RuntimeError("chat_template_kwargs: Extra inputs are not permitted")
    completions = _Completions(refused, _ok())
    provider = _openai("qwen3-8b", completions, base_url="http://vllm.local:8000/v1")

    await provider._complete([{"role": "user", "content": "x"}], reasoning_effort="none")  # pyright: ignore[reportPrivateUsage]

    assert "extra_body" in completions.calls[0]
    assert "extra_body" not in completions.calls[1]
    assert completions.calls[1]["reasoning_effort"] == "none"


# ── NIM: its two reasoning settings together, and only on a real refusal ─────


def _nim(model: str, completions: _Completions) -> NIMProvider:
    provider = NIMProvider.__new__(NIMProvider)
    provider.model, provider.base_url = model, NIMProvider.NIM_BASE_URL
    provider.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=completions))  # pyright: ignore[reportAttributeAccessIssue]
    return provider


async def test_nim_raises_an_error_that_merely_mentions_reasoning() -> None:
    overloaded = RuntimeError("The reasoning model is overloaded, try again later")
    completions = _Completions(overloaded)

    with pytest.raises(RuntimeError, match="overloaded"):
        await _nim("deepseek-ai/deepseek-r1", completions)._complete(
            [{"role": "user", "content": "x"}]
        )  # pyright: ignore[reportPrivateUsage]

    assert len(completions.calls) == 1


async def test_nim_drops_a_refused_temperature() -> None:
    completions = _Completions(RuntimeError("temperature is not supported for this model"), _ok())

    await _nim("deepseek-ai/deepseek-r1", completions)._complete(  # pyright: ignore[reportPrivateUsage]
        [{"role": "user", "content": "x"}], temperature=0.2
    )

    assert "temperature" not in completions.calls[1]


# ── Gemini: the setting on the SDK's config object ───────────────────────────


def _gemini(model: str, client: Any) -> GeminiProvider:
    genai_types = pytest.importorskip("google.genai.types")
    provider = GeminiProvider.__new__(GeminiProvider)
    provider.model_name = model
    provider._types = genai_types  # pyright: ignore[reportPrivateUsage]
    provider.client = client  # pyright: ignore[reportAttributeAccessIssue]
    return provider


class _GeminiModels:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.temperatures: list[Any] = []

    async def generate_content(self, **kwargs: Any) -> Any:
        self.temperatures.append(kwargs["config"].temperature)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return types.SimpleNamespace(text="ok", usage_metadata=None, candidates=[])

    def generate_content_stream(self, **kwargs: Any) -> Any:
        self.temperatures.append(kwargs["config"].temperature)
        yield types.SimpleNamespace(text="ok", usage_metadata=None)


async def test_gemini_drops_a_refused_temperature_on_its_config_and_remembers() -> None:
    models = _GeminiModels(
        RuntimeError("400 INVALID_ARGUMENT: temperature is not supported for this model"),
        "ok",
        "ok",
    )
    provider = _gemini(
        "gemini-3.6-flash",
        types.SimpleNamespace(aio=types.SimpleNamespace(models=models), models=models),
    )

    await provider._complete([{"role": "user", "content": "x"}], temperature=0.2)  # pyright: ignore[reportPrivateUsage]
    # Its stream, read in a thread and not retried, leaves out what the model refused.
    async for _ in provider._stream([{"role": "user", "content": "x"}], temperature=0.2):  # pyright: ignore[reportPrivateUsage]
        pass

    assert models.temperatures == [0.2, None, None]


class _RefusingStream(_GeminiModels):
    """A stream that fails before its first chunk while the config carries a temperature."""

    def generate_content_stream(self, **kwargs: Any) -> Any:
        self.temperatures.append(kwargs["config"].temperature)
        if kwargs["config"].temperature is not None:
            raise RuntimeError("400 INVALID_ARGUMENT: temperature is not supported for this model")
        yield types.SimpleNamespace(text="ok", usage_metadata=None)


async def test_a_stream_alone_learns_a_refused_temperature_and_answers() -> None:
    # Two stream calls and nothing else: the first is refused before any text, dropped and
    # started again; the second leaves the temperature out from the start.
    models = _RefusingStream()
    provider = _gemini(
        "gemini-3.6-flash",
        types.SimpleNamespace(aio=types.SimpleNamespace(models=models), models=models),
    )

    answers = []
    for _ in range(2):
        chunks = [
            c async for c in provider._stream([{"role": "user", "content": "x"}], temperature=0.2)
        ]  # pyright: ignore[reportPrivateUsage]
        answers.append("".join(c for c in chunks if isinstance(c, str)))

    assert answers == ["ok", "ok"]
    assert models.temperatures == [0.2, None, None]


# ── A value rejected is not a field refused ──────────────────────────────────

LUDICROUS = (
    "Unsupported value: 'reasoning_effort' does not support 'ludicrous' with this model. "
    "Supported values are: 'low', 'medium', and 'high'."
)


@pytest.mark.parametrize(
    "error",
    [
        _openai_error("reasoning_effort", "unsupported_value", LUDICROUS),
        RuntimeError(LUDICROUS),
        RuntimeError("temperature 5 is not supported: it must be between 0 and 2"),
    ],
)
def test_a_value_the_model_rejects_is_not_a_refusal_of_its_field(error: Exception) -> None:
    assert not refuses_field(error, "reasoning_effort", "temperature")


async def test_an_effort_the_model_has_no_level_for_reaches_the_caller_and_is_not_remembered() -> (
    None
):
    completions = _Completions(
        _openai_error("reasoning_effort", "unsupported_value", LUDICROUS), _ok()
    )
    provider = _openai("gpt-5.4-mini", completions)

    with pytest.raises(openai.BadRequestError):
        await provider._complete([{"role": "user", "content": "x"}], reasoning_effort="ludicrous")  # pyright: ignore[reportPrivateUsage]
    # A valid effort afterwards still goes out: nothing was learned from the bad one.
    await provider._complete([{"role": "user", "content": "x"}], reasoning_effort="high")  # pyright: ignore[reportPrivateUsage]

    assert len(completions.calls) == 2
    assert completions.calls[1]["reasoning_effort"] == "high"
    assert not refusals.has_refused("gpt-5.4-mini", "reasoning_effort")


# ── A compatible server without all of OpenAI's API (`OPENAI_URL`) ───────────

COMPATIBLE = "http://llama.local:8080/v1"


async def test_a_server_that_predates_max_completion_tokens_gets_the_limit_as_max_tokens() -> None:
    refused = RuntimeError("Unrecognized request argument supplied: max_completion_tokens")
    completions = _Completions(refused, _ok(), _ok())
    provider = _openai("llama-3.1-8b", completions, base_url=COMPATIBLE)

    for _ in range(2):
        await provider._complete([{"role": "user", "content": "x"}], max_tokens=10)  # pyright: ignore[reportPrivateUsage]

    # Renamed, not dropped: the limit still goes, under the name the server knows.
    assert completions.calls[0]["max_completion_tokens"] == 10
    assert [("max_completion_tokens" in c, c.get("max_tokens")) for c in completions.calls[1:]] == [
        (False, 10),
        (False, 10),
    ]


async def test_a_limit_over_the_servers_context_is_reported_not_renamed() -> None:
    # vLLM's words for a limit above the model's context: a value, not the field.
    too_big = RuntimeError(
        "max_completion_tokens=8192 cannot be greater than max_model_len=4096. Please request fewer output tokens."
    )
    completions = _Completions(too_big)

    with pytest.raises(RuntimeError, match="max_model_len"):
        await _openai("qwen3", completions, base_url=COMPATIBLE)._complete(  # pyright: ignore[reportPrivateUsage]
            [{"role": "user", "content": "x"}], max_tokens=8192
        )


async def test_a_server_without_stream_usage_still_streams() -> None:
    refused = RuntimeError("stream_options: Extra inputs are not permitted")
    stream = _StreamOf(["ok"])
    completions = _Completions(refused, stream)
    provider = _openai("llama-3.1-8b", completions, base_url=COMPATIBLE)

    got = [item async for item in provider._stream([{"role": "user", "content": "x"}])]  # pyright: ignore[reportPrivateUsage]

    assert got[0] == "ok"
    assert "stream_options" in completions.calls[0]
    assert "stream_options" not in completions.calls[1]


@pytest.mark.parametrize(
    ("base_url", "asked", "sent"),
    [
        # OpenAI's own API: its default when none is named.
        (None, {}, 16384),
        # A compatible server: no limit the caller did not name, since its context may be smaller.
        (COMPATIBLE, {}, None),
        # A limit named is sent either way.
        (COMPATIBLE, {"max_tokens": 10}, 10),
        (None, {"max_tokens": 10}, 10),
    ],
)
async def test_the_output_limit_sent(
    base_url: str | None, asked: dict[str, Any], sent: int | None
) -> None:
    completions = _Completions(_ok())

    await _openai("a-model", completions, base_url=base_url)._complete(
        [{"role": "user", "content": "x"}], **asked
    )  # pyright: ignore[reportPrivateUsage]

    assert completions.calls[0].get("max_completion_tokens") == sent


class _StreamOf:
    """An OpenAI stream of ``texts``, as an async context manager over chunks."""

    def __init__(self, texts: list[str]) -> None:
        self.chunks = [
            types.SimpleNamespace(
                choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=t))], usage=None
            )
            for t in texts
        ]

    async def __aenter__(self) -> "_StreamOf":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def __aiter__(self) -> "_StreamOf":
        return self

    async def __anext__(self) -> Any:
        if not self.chunks:
            raise StopAsyncIteration
        return self.chunks.pop(0)
