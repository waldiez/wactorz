# SPDX-License-Identifier: Apache-2.0
"""What every provider implements, and the shapes they exchange.

The three public methods check the spend cap, apply the retry and timeout policy
in ``retry.py``, and delegate to the ``_``-prefixed implementation a provider
supplies -- so no provider can be reached without either, and a new one inherits
both. They also record how each request ended and how long it took, for
``/metrics``.
"""

import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from ...monitoring import llm_metrics
from .cost import check_cost_limit
from .retry import ProviderUnavailable, call_with_retry, stream_with_retry

T = TypeVar("T")

logger: logging.Logger = logging.getLogger(__name__)


def _resolve_temperature(kwargs: dict[str, Any]) -> float | None:
    """Explicit call-site ``temperature`` kwarg, else the global
    ``LLM_TEMPERATURE`` env setting, else None (keep the provider's default).
    """
    temperature = kwargs.get("temperature")
    if temperature is not None:
        return float(temperature)
    from ...config import CONFIG

    return CONFIG.llm_temperature


def _temp_params(kwargs: dict[str, Any]) -> dict[str, Any]:
    """``{"temperature": t}`` when a temperature is configured, else ``{}``."""
    temperature = _resolve_temperature(kwargs)
    return {} if temperature is None else {"temperature": temperature}


def _ollama_options(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Ollama's ``options``: the temperature, and the output limit a caller named.

    Ollama takes both under ``options``, not at the top level, and calls the limit
    ``num_predict``. Its own default is no limit at all, so a caller asking for a few
    tokens (a classifier's one word) would otherwise get as many as the model likes.
    With no limit named, the model's own default stands.
    """
    options: dict[str, Any] = {}
    temperature = _resolve_temperature(kwargs)
    if temperature is not None:
        options["temperature"] = temperature
    if max_tokens := kwargs.get("max_tokens"):
        options["num_predict"] = int(max_tokens)
    return {"options": options} if options else {}


class LLMProvider:
    """Base class for LLM providers.

    Every route to a paid model goes through one of the three public methods
    here, and each checks the spend limit before delegating to the provider's
    own ``_``-prefixed implementation. Subclasses implement those and inherit
    the check, so a new provider — or a new call site — cannot reach the model
    without it. The limit previously guarded three call sites in this class
    while the providers were reachable directly, which most callers did.
    """

    # ── Public surface: guarded, and not meant to be overridden ─────────────

    def _label(self, call: str) -> str:
        """How this provider names itself in a retry log line."""
        return f"{type(self).__name__}.{call}"

    def _record(self, started: float, failure: Exception | None) -> None:
        """Count a request that has ended, as answered or by how it failed."""
        if failure is None:
            outcome = llm_metrics.OK
        elif isinstance(failure, ProviderUnavailable):
            outcome = llm_metrics.UNAVAILABLE
        else:
            outcome = llm_metrics.ERROR
        llm_metrics.record(type(self).__name__, outcome, time.perf_counter() - started)

    async def _measured(self, request: Callable[[], Awaitable[T]]) -> T:
        """Await ``request()``, recording how it ended and how long it took.

        A cancelled request is not recorded: nobody was refused an answer, the
        caller stopped waiting for one.
        """
        started = time.perf_counter()
        try:
            result = await request()
        except Exception as exc:
            self._record(started, exc)
            raise
        self._record(started, None)
        return result

    async def complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        """Returns (text, usage) where usage = {input_tokens, output_tokens, cost_usd}"""
        check_cost_limit()
        return await self._measured(
            lambda: call_with_retry(
                lambda: self._complete(messages, system, **kwargs), self._label("complete")
            )
        )

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str = "",
        **kwargs: Any,
    ) -> "ToolCompletion":
        """The model's reply to ``messages`` with ``tools`` offered, retried as every call is;
        refused when the spend limit is reached.
        """
        check_cost_limit()
        return await self._measured(
            lambda: call_with_retry(
                lambda: self._complete_with_tools(messages, tools, system, **kwargs),
                self._label("complete_with_tools"),
            )
        )

    async def stream(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> AsyncGenerator[str | dict[str, Any], None]:
        """Yield response chunks as they arrive, a final usage dict last.

        The check runs on first iteration rather than at call time, because
        that is when the request is actually made — and it is where a caller
        that builds the generator early still gets an honest answer. The same
        goes for a retry: it can only cover the part of the stream nobody has
        read yet. The request is recorded when the stream ends or fails, so its
        duration is the time to the last chunk; one the reader abandons part
        way is not recorded.
        """
        check_cost_limit()
        started = time.perf_counter()
        try:
            async for chunk in stream_with_retry(
                lambda: self._stream(messages, system, **kwargs), self._label("stream")
            ):
                yield chunk
        except Exception as exc:
            self._record(started, exc)
            raise
        self._record(started, None)

    @classmethod
    def supports_streaming(cls) -> bool:
        """Whether this provider implements streaming.

        `hasattr(provider, "stream")` cannot answer this any more: `stream` is
        defined here, so every provider has one. What varies is whether
        `_stream` was overridden.
        """
        return cls._stream is not LLMProvider._stream

    @classmethod
    def supports_blocks(cls) -> bool:
        """Whether this provider takes list-of-block message content.

        Off by default, and the default is the safe answer: a provider that
        flattens content with `str()` would put a base64 payload into the prompt
        rather than drop it. Callers send `attachments.flatten` instead when this
        is False, so every provider names the file and reads text attachments —
        only the image itself needs the provider to say yes.
        """
        return False

    async def aclose(self) -> None:
        """Release what this provider holds open, such as a client's connections.

        Nothing by default. Whoever owns the provider calls it once it is done
        with it: the app for the system's, an agent for one it built for itself.
        Safe to call twice, and a provider used again after it opens afresh.
        """

    # ── Provider implementations ────────────────────────────────────────────

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        raise NotImplementedError

    async def _complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str = "",
        **kwargs: Any,
    ) -> "ToolCompletion":
        raise NotImplementedError(f"{self.__class__.__name__} does not support tool calls")

    async def _stream(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> AsyncIterator[str | dict[str, Any]]:
        raise NotImplementedError(f"{self.__class__.__name__} does not support streaming")
        yield ""  # pragma: no cover - unreachable, makes this an async generator


class ClientProvider(LLMProvider):
    """A provider that sends its requests through an SDK client it keeps open.

    An SDK client refuses requests once it is closed, so ``aclose`` lets go of it
    and the next request opens another. A provider passes what opens one to
    ``_keep_client`` and uses ``self.client``.
    """

    _client: Any = None
    _open_client: Callable[[], Any]

    def _keep_client(self, open_client: Callable[[], Any]) -> None:
        """Open a client now, so bad settings fail here, and again after a close."""
        self._open_client = open_client
        self._client = open_client()

    @property
    def client(self) -> Any:
        """The SDK's client, opened again if this provider was closed."""
        if self._client is None:
            self._client = self._open_client()
        return self._client

    @client.setter
    def client(self, client: Any) -> None:
        self._client = client

    async def aclose(self) -> None:
        """Close the client and its connections; the next request opens another."""
        client, self._client = self._client, None
        if client is not None:
            await self._close_client(client)

    async def _close_client(self, client: Any) -> None:
        await client.close()


@dataclass
class ToolCall:
    """Provider-neutral LLM tool request."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCompletion:
    """Provider-neutral LLM response that may request tool execution."""

    content: str
    usage: dict[str, Any]
    tool_calls: list[ToolCall] = field(default_factory=list)
    assistant_message: dict[str, Any] | None = None
