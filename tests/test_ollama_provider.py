# SPDX-License-Identifier: Apache-2.0
import json as json_
import unittest
from dataclasses import replace
from unittest.mock import patch

import aiohttp

from tests.optional_deps import ensure_importable  # pyright: ignore[reportMissingImports]

ensure_importable("openai")

from typing import Any

from wactorz.agents.llm.retry import ProviderUnavailable
from wactorz.agents.llm_agent import OllamaProvider
from wactorz.config import CONFIG


class _FakeResponse:
    def __init__(self, json_data=None, content_chunks=None, status=200) -> None:
        self._json_data = json_data or {}
        self.content = _FakeContent(content_chunks or [])
        self.status = status

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                request_info=None,  # pyright: ignore[reportArgumentType]
                history=(),
                status=self.status,
                message="boom",
            )

    async def __aenter__(self) -> "_FakeResponse":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def json(self) -> Any | dict[Any, Any]:
        return self._json_data


class _FakeContent:
    def __init__(self, chunks) -> None:
        self._chunks = list(chunks)

    def __aiter__(self) -> "_FakeContent":
        self._iter = iter(self._chunks)
        return self

    async def __anext__(self) -> Any:
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


class _FakeSession:
    def __init__(self, response, calls) -> None:
        self._response = response
        self._calls = calls

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    def post(self, url, json, timeout=None) -> Any:
        self._calls.append({"url": url, "json": json, "timeout": timeout})
        return self._response


class OllamaProviderTest(unittest.IsolatedAsyncioTestCase):
    # The provider does a function-local ``import aiohttp; aiohttp.ClientSession()``.
    # Patch only that attribute on the real module — never swap the whole module in
    # sys.modules, which changes aiohttp's class identity for every later test.

    async def test_complete_sends_system_prompt_as_system_message(self) -> None:
        calls = []
        session = _FakeSession(
            _FakeResponse(
                json_data={
                    "message": {"content": "hello"},
                    "prompt_eval_count": 3,
                    "eval_count": 2,
                }
            ),
            calls,
        )

        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: session):
            text, usage = await provider.complete(
                messages=[{"role": "user", "content": "ping"}],
                system="You are concise.",
            )

        self.assertEqual(text, "hello")
        self.assertEqual(usage["input_tokens"], 3)
        self.assertEqual(usage["output_tokens"], 2)
        self.assertEqual(
            calls[0]["json"]["messages"],
            [
                {"role": "system", "content": "You are concise."},
                {"role": "user", "content": "ping"},
            ],
        )
        self.assertNotIn("system", calls[0]["json"])

    async def test_stream_sends_system_prompt_as_system_message(self) -> None:
        calls = []
        chunks = [
            json_.dumps({"message": {"content": "he"}, "done": False}).encode(),
            json_.dumps(
                {
                    "message": {"content": "llo"},
                    "done": True,
                    "prompt_eval_count": 5,
                    "eval_count": 7,
                }
            ).encode(),
        ]
        session = _FakeSession(_FakeResponse(content_chunks=chunks), calls)

        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        parts = []
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: session):
            async for chunk in provider.stream(
                messages=[{"role": "user", "content": "ping"}],
                system="You are concise.",
            ):
                parts.append(chunk)

        self.assertEqual(parts[:-1], ["he", "llo"])
        self.assertEqual(parts[-1]["input_tokens"], 5)
        self.assertEqual(parts[-1]["output_tokens"], 7)
        self.assertEqual(
            calls[0]["json"]["messages"],
            [
                {"role": "system", "content": "You are concise."},
                {"role": "user", "content": "ping"},
            ],
        )
        self.assertNotIn("system", calls[0]["json"])


class OllamaTimeoutTest(unittest.IsolatedAsyncioTestCase):
    """A wedged Ollama must not hang the turn forever.

    Ollama is often reached over a LAN and can legitimately think for minutes, so
    the bound differs by call shape: a whole-request ceiling for the one-shot
    calls, and for streaming a gap-between-chunks bound instead — a long answer
    is not a fault, but silence is.
    """

    def _session(self, calls, **resp_kw) -> "_FakeSession":
        return _FakeSession(
            _FakeResponse(json_data={"message": {"content": "hi"}}, **resp_kw), calls
        )

    async def test_complete_bounds_the_request(self) -> None:
        calls = []
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: self._session(calls)):
            await provider.complete(messages=[{"role": "user", "content": "ping"}])

        timeout = calls[0]["timeout"]
        self.assertIsNotNone(timeout, "no timeout passed — a wedged server hangs the turn")
        self.assertIsNotNone(timeout.total)
        self.assertIsNotNone(timeout.sock_connect)

    async def test_complete_with_tools_bounds_the_request(self) -> None:
        calls = []
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: self._session(calls)):
            await provider.complete_with_tools(
                messages=[{"role": "user", "content": "ping"}], tools=[]
            )

        self.assertIsNotNone(calls[0]["timeout"])
        self.assertIsNotNone(calls[0]["timeout"].total)

    async def test_stream_bounds_the_gap_between_chunks_not_the_whole_stream(self) -> None:
        calls = []
        session = _FakeSession(_FakeResponse(content_chunks=[b'{"done":true}']), calls)
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: session):
            async for _ in provider.stream(messages=[{"role": "user", "content": "ping"}]):
                pass

        timeout = calls[0]["timeout"]
        self.assertIsNotNone(timeout)
        self.assertIsNotNone(timeout.sock_read, "a stalled stream would never be noticed")
        self.assertIsNone(timeout.total, "a total would cut off a long but healthy stream")


class OllamaTokenLimitTest(unittest.IsolatedAsyncioTestCase):
    """The output limit a caller names reaches Ollama, as ``options.num_predict``.

    Ollama's own default is no limit, so without it a classifier asking for one
    word gets as many as the model cares to write, on every path.
    """

    def _session(self, calls: list[dict[str, Any]]) -> "_FakeSession":
        return _FakeSession(_FakeResponse(json_data={"message": {"content": "hi"}}), calls)

    async def test_every_path_sends_the_limit_asked_for(self) -> None:
        calls: list[dict[str, Any]] = []
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        asked = [{"role": "user", "content": "ping"}]
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: self._session(calls)):
            await provider.complete(messages=asked, max_tokens=10)
            await provider.complete_with_tools(messages=asked, tools=[], max_tokens=10)
        streamed = _FakeSession(_FakeResponse(content_chunks=[b'{"done":true}']), calls)
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: streamed):
            async for _ in provider.stream(messages=asked, max_tokens=10):
                pass

        self.assertEqual([call["json"]["options"]["num_predict"] for call in calls], [10, 10, 10])

    async def test_without_a_limit_the_models_own_default_stands(self) -> None:
        calls: list[dict[str, Any]] = []
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with (
            patch("wactorz.config.CONFIG", replace(CONFIG, llm_temperature=None)),
            patch.object(aiohttp, "ClientSession", lambda *a, **k: self._session(calls)),
        ):
            await provider.complete(messages=[{"role": "user", "content": "ping"}])

        self.assertNotIn("options", calls[0]["json"])

    async def test_the_limit_and_the_temperature_go_together(self) -> None:
        calls: list[dict[str, Any]] = []
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: self._session(calls)):
            await provider.complete(
                messages=[{"role": "user", "content": "ping"}], max_tokens=300, temperature=0.2
            )

        self.assertEqual(calls[0]["json"]["options"], {"temperature": 0.2, "num_predict": 300})


class OllamaThinkTest(unittest.IsolatedAsyncioTestCase):
    """ "No reasoning" reaches Ollama as ``think: false``, on every path; nothing else is sent.

    Off is accepted by a model that cannot think; on is refused by one, so a level
    asked for is not sent, and an unset effort leaves the model's own default.
    """

    async def _sent(self, **kwargs: Any) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []
        provider = OllamaProvider(model="qwen3", base_url="http://ollama.local")
        asked = [{"role": "user", "content": "ping"}]
        answered = _FakeSession(_FakeResponse(json_data={"message": {"content": "hi"}}), calls)
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: answered):
            await provider.complete(messages=asked, **kwargs)
            await provider.complete_with_tools(messages=asked, tools=[], **kwargs)
        streamed = _FakeSession(_FakeResponse(content_chunks=[b'{"done":true}']), calls)
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: streamed):
            async for _ in provider.stream(messages=asked, **kwargs):
                pass
        return [call["json"] for call in calls]

    async def test_no_reasoning_is_think_false_on_every_path(self) -> None:
        sent = await self._sent(reasoning_effort="none")

        self.assertEqual([body.get("think") for body in sent], [False, False, False])

    async def test_an_unset_effort_leaves_the_models_default(self) -> None:
        sent = await self._sent()

        self.assertFalse(any("think" in body for body in sent))

    async def test_a_level_is_not_sent_since_a_model_that_cannot_think_refuses_it(self) -> None:
        sent = await self._sent(reasoning_effort="high")

        self.assertFalse(any("think" in body for body in sent))


class OllamaErrorTest(unittest.IsolatedAsyncioTestCase):
    """HTTP failures must surface, not be read as an empty reply.

    A 5xx is transient, so it is retried and then reported as
    `ProviderUnavailable`, with the `ClientResponseError` kept as the cause.
    What these assert is unchanged: the failure reaches the caller.
    """

    async def test_complete_raises_on_http_error(self) -> None:
        calls = []
        session = _FakeSession(_FakeResponse(json_data={}, status=500), calls)
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: session):
            with self.assertRaises(ProviderUnavailable) as caught:
                await provider.complete(messages=[{"role": "user", "content": "ping"}])
        self.assertIsInstance(caught.exception.__cause__, aiohttp.ClientResponseError)

    async def test_complete_with_tools_raises_on_http_error(self) -> None:
        calls = []
        session = _FakeSession(_FakeResponse(json_data={}, status=503), calls)
        provider = OllamaProvider(model="llama3", base_url="http://ollama.local")
        with patch.object(aiohttp, "ClientSession", lambda *a, **k: session):
            with self.assertRaises(ProviderUnavailable) as caught:
                await provider.complete_with_tools(
                    messages=[{"role": "user", "content": "ping"}], tools=[]
                )
        self.assertIsInstance(caught.exception.__cause__, aiohttp.ClientResponseError)
