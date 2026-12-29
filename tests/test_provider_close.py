# SPDX-License-Identifier: Apache-2.0
"""A closed provider leaves no connection open, and opens afresh when used again.

Run against the real SDKs and a local server that counts the connections it has.
"""

import asyncio
import json
import types
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from wactorz import evalharness, llm_factory
from wactorz.agents.llm.base import ClientProvider, LLMProvider
from wactorz.agents.llm.providers.anthropic import AnthropicProvider
from wactorz.agents.llm.providers.gemini import GeminiProvider
from wactorz.agents.llm.providers.nim import NIMProvider
from wactorz.agents.llm.providers.openai import OpenAIProvider
from wactorz.llm_factory import close_provider

MESSAGES = [{"role": "user", "content": "hi"}]

OPENAI_REPLY = {
    "id": "c",
    "object": "chat.completion",
    "created": 1,
    "model": "m",
    "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hello"}}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}
ANTHROPIC_REPLY = {
    "id": "m",
    "type": "message",
    "role": "assistant",
    "model": "m",
    "content": [{"type": "text", "text": "hello"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}
GEMINI_REPLY = {
    "candidates": [
        {"content": {"role": "model", "parts": [{"text": "hello"}]}, "finishReason": "STOP"}
    ],
    "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
}


OPENAI_STREAM = [
    {**OPENAI_REPLY, "choices": [{"index": 0, "delta": {"content": "hel"}}], "usage": None},
    {**OPENAI_REPLY, "choices": [{"index": 0, "delta": {"content": "lo"}}], "usage": None},
    {**OPENAI_REPLY, "choices": []},
]
ANTHROPIC_STREAM = [
    {"type": "message_start", "message": {**ANTHROPIC_REPLY, "content": [], "stop_reason": None}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hel"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
    {"type": "content_block_stop", "index": 0},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
        "usage": {"output_tokens": 1},
    },
    {"type": "message_stop"},
]
GEMINI_STREAM = [
    {"candidates": [{"content": {"role": "model", "parts": [{"text": "hel"}]}}]},
    {
        **GEMINI_REPLY,
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": "lo"}]}, "finishReason": "STOP"}
        ],
    },
]


class ModelServer:
    """Answers every provider's request, streamed or whole, keeping each connection alive."""

    def __init__(self) -> None:
        self.url = ""
        self.open: set[asyncio.StreamWriter] = set()
        self.accepted = 0
        self.streamed = 0
        #: Cleared, a streamed answer stops before its last event.
        self.may_finish = asyncio.Event()
        self.may_finish.set()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.open.add(writer)
        self.accepted += 1
        try:
            while True:
                await self._answer(reader, writer)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open.discard(writer)
            writer.close()

    async def _answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower().splitlines()
        length = next(int(h.partition(":")[2]) for h in head if h.startswith("content-length:"))
        body = json.loads(await reader.readexactly(length))
        if "generatecontent" in head[0]:
            whole, events, streamed = GEMINI_REPLY, GEMINI_STREAM, "streamgenerate" in head[0]
        elif "/messages" in head[0]:
            whole, events, streamed = ANTHROPIC_REPLY, ANTHROPIC_STREAM, body.get("stream")
        else:
            whole, events, streamed = OPENAI_REPLY, OPENAI_STREAM, body.get("stream")
        if not streamed:
            reply = json.dumps(whole).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
                b"content-length: %d\r\n\r\n%s" % (len(reply), reply)
            )
            await writer.drain()
            return
        self.streamed += 1
        writer.write(
            b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
            b"transfer-encoding: chunked\r\n\r\n"
        )
        for event in events:
            if event is events[-1]:
                await self._until_finish_or_hang_up(reader)
            kind = f"event: {event['type']}\n" if "type" in event else ""
            data = f"{kind}data: {json.dumps(event)}\n\n".encode()
            writer.write(b"%x\r\n%s\r\n" % (len(data), data))
            await writer.drain()
        writer.write(b"0\r\n\r\n")
        await writer.drain()

    async def _until_finish_or_hang_up(self, reader: asyncio.StreamReader) -> None:
        while not self.may_finish.is_set():
            # A client that closes with data unread resets the connection, which the
            # reader keeps as an exception and not as an end of the stream.
            if reader.at_eof() or reader.exception() is not None:
                raise ConnectionResetError
            await asyncio.sleep(0.01)

    async def all_closed(self) -> None:
        async with asyncio.timeout(10):
            while self.open:
                await asyncio.sleep(0.01)


@pytest.fixture(name="server")
async def server_fixture(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[ModelServer]:
    model_server = ModelServer()
    listening = await asyncio.start_server(model_server.handle, "127.0.0.1", 0)
    model_server.url = f"http://127.0.0.1:{listening.sockets[0].getsockname()[1]}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", model_server.url)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", model_server.url)
    yield model_server
    listening.close()
    for writer in list(model_server.open):
        writer.close()


def _openai(url: str) -> ClientProvider:
    pytest.importorskip("openai.types")
    return OpenAIProvider("m", "key", f"{url}/v1")


def _nim(url: str) -> ClientProvider:
    pytest.importorskip("openai.types")
    return NIMProvider("m", "key", f"{url}/v1")


def _anthropic(_url: str) -> ClientProvider:
    pytest.importorskip("anthropic.types")
    return AnthropicProvider("m", "key")


def _gemini(_url: str) -> ClientProvider:
    pytest.importorskip("google.genai")
    return GeminiProvider("m", "key")


async def _complete(provider: LLMProvider) -> str:
    return (await provider.complete(MESSAGES))[0]


async def _stream(provider: LLMProvider) -> str:
    return "".join([item async for item in provider.stream(MESSAGES) if isinstance(item, str)])


BUILDERS = [
    pytest.param(_openai, id="openai"),
    pytest.param(_nim, id="nim"),
    pytest.param(_anthropic, id="anthropic"),
    pytest.param(_gemini, id="gemini"),
]


@pytest.mark.parametrize(
    "ask", [pytest.param(_complete, id="whole"), pytest.param(_stream, id="streamed")]
)
@pytest.mark.parametrize("build", BUILDERS)
async def test_closing_ends_the_connection_and_the_next_request_opens_another(
    server: ModelServer, build: Callable[[str], ClientProvider], ask: Callable[[LLMProvider], Any]
) -> None:
    # Held to the end, so nothing here is closed by the garbage collector.
    provider = build(server.url)
    first = provider.client

    assert await ask(provider) == "hello"
    assert len(server.open) == 1
    await provider.aclose()
    await provider.aclose()
    await server.all_closed()

    assert await ask(provider) == "hello"
    assert provider.client is not first
    assert server.accepted == 2
    assert server.streamed == (2 if ask is _stream else 0)
    await close_provider(provider)
    await server.all_closed()


@pytest.mark.parametrize("build", BUILDERS)
async def test_closing_ends_an_answer_still_arriving(
    server: ModelServer, build: Callable[[str], ClientProvider]
) -> None:
    server.may_finish.clear()
    provider = build(server.url)
    answer = provider.stream(MESSAGES)
    assert await anext(answer) == "hel"

    await provider.aclose()

    if build is _gemini:
        # Its stream is read in a thread, which notices the close at the next data.
        server.may_finish.set()
    await server.all_closed()
    server.may_finish.set()
    await answer.aclose()


async def test_an_sdk_without_a_close_is_only_let_go() -> None:
    provider = GeminiProvider.__new__(GeminiProvider)
    provider.client = types.SimpleNamespace(aio=types.SimpleNamespace())

    await provider.aclose()

    assert provider._client is None


async def test_the_evaluation_harness_closes_each_model_it_ran(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    closed: list[str] = []

    class Model(LLMProvider):
        def __init__(self, name: str) -> None:
            self.name = name

        async def aclose(self) -> None:
            closed.append(self.name)

    monkeypatch.setattr(llm_factory, "create_provider", lambda name, _model=None: Model(name))

    await evalharness.run_eval(["one:a", "two:b"], [], repeat=1, out_dir=tmp_path)

    assert closed == ["one", "two"]
