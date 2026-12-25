# SPDX-License-Identifier: Apache-2.0
"""GeminiProvider — Google Gemini, whose SDK is sync-only."""

import asyncio
import logging
import queue
from collections.abc import AsyncIterator
from functools import partial
from typing import Any

from ..attachments import UNREADABLE
from ..base import ClientProvider, ToolCall, ToolCompletion, _temp_params
from ..pricing import calc_cost, served_as
from ..refusals import Droppable, drop_refused, leave_out_learned, refuses_field, send_dropping

logger: logging.Logger = logging.getLogger(__name__)

# The model a provider built with none named uses: a stable model, and the one
# Google serves requests for `gemini-2.5-flash` with, at the same price.
DEFAULT_MODEL = "gemini-3.5-flash-lite"


_GEMINI_STREAM_STALL_TIMEOUT = 60

#: The least thinking each model takes, by name prefix, most specific first, as Google's
#: thinking page lists the levels each supports. Gemini cannot switch thinking off: a
#: request for no reasoning gets the lowest level its model has, `minimal` ("near-off")
#: where there is one and `low` where there is not. Thought tokens count against
#: `max_output_tokens`, so without this a short answer can be spent on thinking.
#: A model whose default is already that low (the Flash-Lites; 2.5 Flash-Lite thinks
#: not at all) is left alone, since `low` would switch thinking on; so is a model not
#: listed, rather than sent a level it may refuse.
_LEAST_THINKING: tuple[tuple[str, str], ...] = (
    ("gemini-3.8-flash", "LOW"),
    ("gemini-3.6-flash", "MINIMAL"),
    ("gemini-3-flash", "MINIMAL"),
    ("gemini-3.1-pro", "LOW"),
    ("gemini-3-pro", "LOW"),
    ("gemini-4", "LOW"),
)


def _config_temperature(params: dict[str, Any]) -> Any:
    config = params["config"]
    return (
        config.get("temperature")
        if isinstance(config, dict)
        else getattr(config, "temperature", None)
    )


def _drop_config_temperature(params: dict[str, Any]) -> None:
    config = params["config"]
    if isinstance(config, dict):
        config.pop("temperature", None)
    else:
        config.temperature = None


#: What a Gemini request may leave out when its model refuses it. The setting lives on
#: the request's config, which the SDK builds as an object.
_DROPPABLE = (
    Droppable(
        "temperature",
        lambda params: _config_temperature(params) is not None,
        _drop_config_temperature,
        lambda exc: refuses_field(exc, "temperature"),
    ),
)


def least_thinking(model: str) -> str | None:
    """The ``ThinkingLevel`` name to send ``model`` for no reasoning, or None to send none.

    Read for the model that serves the request: a name Google answers with another
    model (``gemini-2.5-pro``, served by 3.8 Flash) takes that model's level.
    """
    served = served_as(model)
    for prefix, level in _LEAST_THINKING:
        if served.startswith(prefix):
            return level
    return None


#: JSON Schema keywords Gemini's function-declaration format has no field for.
#: Both spellings: the shared tool definitions use the JSON Schema name, and the
#: SDK renames it on the way out, so a schema that has already been through it
#: carries the other.
_UNSUPPORTED_SCHEMA_KEYS = frozenset({"additionalProperties", "additional_properties"})


def _gemini_schema(node: Any) -> Any:
    """A tool's parameter schema, minus the keywords Gemini rejects.

    Nothing fails until the request is made. The SDK's own `Schema` model
    declares `additional_properties`, so it validates and serializes happily and
    only the API refuses — with a 400 naming every declaration the keyword
    appears in. A filter written against the SDK's field list would let it
    straight through.

    `additionalProperties: false` earns its place in the shared definition —
    OpenAI's strict tool calling wants it — so it is dropped here at the
    boundary rather than removed at the source, the same split the content
    translation above uses.

    Recursive, because a nested object property carries the keyword too.
    """
    if isinstance(node, dict):
        return {k: _gemini_schema(v) for k, v in node.items() if k not in _UNSUPPORTED_SCHEMA_KEYS}
    if isinstance(node, list):
        return [_gemini_schema(v) for v in node]
    return node


def _gemini_parts(blocks: list[Any]) -> list[dict[str, Any]]:
    """Attachment blocks (the ``llm.attachments.to_blocks`` shape) as Gemini parts.

    Text stays text; images and documents become ``inline_data`` — Gemini reads
    both, PDFs included, so unlike the OpenAI-shaped providers nothing needs to
    be dropped to a marker here.

    Anything that is not an attachment block is passed through untouched. A
    list content is not always attachments: this provider's own tool loop feeds
    an assistant turn back as Gemini parts (``{"text": ...}``,
    ``{"function_call": ...}``), and translating those would drop the tool call
    while the ``function_response`` answering it stayed — leaving a request
    Gemini cannot make sense of.
    """
    parts: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            parts.append({"text": str(block)})
            continue
        block_type = block.get("type")
        if block_type == "text":
            parts.append({"text": str(block.get("text", ""))})
        elif block_type in ("image", "document"):
            source = block.get("source") or {}
            data = source.get("data") or ""
            if data:
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": source.get("media_type") or "application/octet-stream",
                            "data": data,
                        }
                    }
                )
            else:
                parts.append({"text": UNREADABLE})
        else:
            parts.append(block)
    return parts


class GeminiProvider(ClientProvider):
    """Google Gemini via the official google-genai SDK.
    Install: pip install google-genai

    Models to choose from (prices in docs/reference.md, *Google Gemini Pricing*):
      gemini-3.5-flash-lite   — the default (``DEFAULT_MODEL``)
      gemini-3.1-flash-lite   — cheaper still
      gemini-3.6-flash        — stronger, and dearer
      gemini-3.8-flash        — stronger again, at 3.6 Flash's price
      gemini-3.1-pro-preview  — Pro, in preview; dearer for prompts over 200K tokens
      gemini-2.5-flash-lite   — older and cheaper; Google has announced no shutdown date

    Get an API key at: https://aistudio.google.com
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
    ) -> None:
        from google import genai  # optional dependency: the `google` extra
        from google.genai import types as genai_types  # optional dependency: the `google` extra

        self.model_name = model
        self._keep_client(partial(genai.Client, api_key=api_key) if api_key else genai.Client)
        self._types = genai_types

    async def _close_client(self, client: Any) -> None:
        """Close both halves: streaming goes through the sync client, the rest through ``aio``.

        A stream still arriving is read in a thread, and ends when its next data does.
        An SDK too old to have either method closes its connections when dropped.
        """
        if hasattr(client, "close"):
            client.close()
        if hasattr(client.aio, "aclose"):
            await client.aio.aclose()

    def _thinking(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """``thinking_config`` for a request that asks for no reasoning, else nothing."""
        if kwargs.get("reasoning_effort") != "none":
            return {}
        level = least_thinking(self.model_name)
        if level is None:
            return {}
        return {
            "thinking_config": self._types.ThinkingConfig(
                thinking_level=getattr(self._types.ThinkingLevel, level)
            )
        }

    async def _generate(self, contents: Any, config: Any) -> Any:
        """One request; a setting the model refuses is dropped and remembered (`llm.refusals`)."""
        return await send_dropping(
            self.model_name,
            "gemini",
            {"config": config},
            lambda sent: self.client.aio.models.generate_content(
                model=self.model_name,
                contents=contents,  # pyright: ignore[reportArgumentType]
                config=sent["config"],
            ),
            _DROPPABLE,
        )

    @classmethod
    def supports_blocks(cls) -> bool:
        """Block content is translated to Gemini parts (``inline_data``) in
        ``_to_gemini_contents``, so a list content is safe here.
        """
        return True

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        contents = self._to_gemini_contents(messages)
        config = self._types.GenerateContentConfig(
            system_instruction=system or None,
            max_output_tokens=kwargs.get("max_tokens"),
            **_temp_params(kwargs),
            **self._thinking(kwargs),
        )

        # client.aio is the SDK's async surface; the sync `client.models` call
        # would block the shared event loop for the whole round-trip, starving
        # every other actor (and MQTT keepalive) until the model replies.
        response = await self._generate(contents, config)

        text = getattr(response, "text", "") or ""
        usage_meta = getattr(response, "usage_metadata", None)
        input_tokens = getattr(usage_meta, "prompt_token_count", 0) if usage_meta else 0
        output_tokens = getattr(usage_meta, "candidates_token_count", 0) if usage_meta else 0

        usage = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": calc_cost(self.model_name, input_tokens, output_tokens),
        }
        return text, usage

    async def _complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str = "",
        **kwargs: Any,
    ) -> ToolCompletion:
        contents = self._to_gemini_contents(messages)
        function_declarations = [self._gemini_function_declaration(tool) for tool in tools]
        config = self._types.GenerateContentConfig(
            system_instruction=system or None,
            tools=[self._types.Tool(function_declarations=function_declarations)],
            max_output_tokens=kwargs.get("max_tokens"),
            **_temp_params(kwargs),
            **self._thinking(kwargs),
        )
        # client.aio is the SDK's async surface; the sync `client.models` call
        # would block the shared event loop for the whole round-trip, starving
        # every other actor (and MQTT keepalive) until the model replies.
        response = await self._generate(contents, config)
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        # Gemini 3 returns an opaque signature on the part that made a call and
        # requires it back, on that same part, in the turn reporting the result.
        # Rebuilding the call from `ToolCall` alone drops it and the next request
        # is a 400. Collected in step with `tool_calls` so the two stay paired.
        signatures: list[bytes | None] = []
        for candidate in getattr(response, "candidates", []) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", []) or []:
                text = getattr(part, "text", None)
                if text:
                    text_parts.append(text)
                function_call = getattr(part, "function_call", None)
                if function_call:
                    call_id = str(
                        getattr(function_call, "id", "") or f"gemini_tool_{len(tool_calls)}"
                    )
                    args = getattr(function_call, "args", {}) or {}
                    tool_calls.append(
                        ToolCall(
                            id=call_id,
                            name=str(getattr(function_call, "name", "")),
                            arguments=args if isinstance(args, dict) else dict(args),
                        )
                    )
                    signatures.append(getattr(part, "thought_signature", None))
        usage_meta = getattr(response, "usage_metadata", None)
        input_tokens = getattr(usage_meta, "prompt_token_count", 0) if usage_meta else 0
        output_tokens = getattr(usage_meta, "candidates_token_count", 0) if usage_meta else 0
        assistant_parts: list[dict[str, Any]] = []
        if text_parts:
            assistant_parts.append({"text": "".join(text_parts)})
        # strict: the two lists are appended in step, and a mismatch would pair a
        # signature with the wrong call rather than fail.
        for call, signature in zip(tool_calls, signatures, strict=True):
            part: dict[str, Any] = {
                "function_call": {"id": call.id, "name": call.name, "args": call.arguments}
            }
            if signature is not None:
                # Sits on the part, not inside the call.
                part["thought_signature"] = signature
            assistant_parts.append(part)
        return ToolCompletion(
            content="".join(text_parts).strip(),
            usage={
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": calc_cost(self.model_name, input_tokens, output_tokens),
            },
            tool_calls=tool_calls,
            assistant_message={"role": "assistant", "content": assistant_parts},
        )

    def _gemini_function_declaration(self, tool: dict[str, Any]) -> Any:
        return self._types.FunctionDeclaration(
            name=tool["name"],
            description=tool.get("description", ""),
            parameters=_gemini_schema(tool.get("parameters", {"type": "object", "properties": {}})),
        )

    async def _stream(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> AsyncIterator[str | dict[str, Any]]:
        """Yield text chunks as they arrive. Final item is a dict with usage.

        A setting the model refuses before the first chunk is dropped, remembered and
        the stream started again (`llm.refusals`); after a chunk, a failure is reported
        in the final item, since starting again would repeat what was read.
        """
        contents = self._to_gemini_contents(messages)
        params: dict[str, Any] = {
            "config": self._types.GenerateContentConfig(
                system_instruction=system or None,
                max_output_tokens=kwargs.get("max_tokens"),
                **_temp_params(kwargs),
                **self._thinking(kwargs),
            )
        }
        leave_out_learned(self.model_name, params, _DROPPABLE)
        dropped: set[str] = set()
        while True:
            delivered = False
            try:
                async for item in self._stream_once(contents, params["config"]):
                    delivered = delivered or isinstance(item, str)
                    yield item
            except Exception as exc:
                if delivered or not drop_refused(
                    self.model_name, "gemini", params, exc, _DROPPABLE, dropped
                ):
                    raise
            else:
                return

    async def _stream_once(self, contents: Any, config: Any) -> AsyncIterator[str | dict[str, Any]]:
        """One streamed request: text as it arrives, then the usage; raised if it fails before text."""
        # Stream via SDK in a thread, bridge to async via queue
        q: queue.Queue[tuple[str, Any]] = queue.Queue()
        input_tokens = output_tokens = 0

        def _stream_thread() -> None:
            try:
                for chunk in self.client.models.generate_content_stream(
                    model=self.model_name,
                    contents=contents,  # pyright: ignore[reportArgumentType]
                    config=config,
                ):
                    text = getattr(chunk, "text", "")
                    if text:
                        q.put(("text", text))
                    usage_metadata = getattr(chunk, "usage_metadata", None)
                    if usage_metadata:
                        q.put(("usage", usage_metadata))
            except Exception as e:
                # The exception itself, not its text. What decides whether this
                # is worth another attempt -- the HTTP status, and the transport
                # failure it was raised from -- exists only on the object, and
                # `str()` keeps the part a human reads while dropping all of it.
                q.put(("error", e))
            finally:
                q.put(("done", None))

        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, _stream_thread)

        # Whether any of the answer has reached the reader, which decides how a
        # failure is reported. Nothing delivered yet means the attempt can be
        # made again from the start, so it is raised and the retry policy sees
        # it. Once a chunk is out, a second attempt would repeat text already
        # read, so the failure is described in the final item instead.
        delivered = False
        error: str | None = None
        while True:
            try:
                kind, value = await loop.run_in_executor(
                    None, lambda: q.get(timeout=_GEMINI_STREAM_STALL_TIMEOUT)
                )
            except queue.Empty:
                # Only Empty is an expected outcome here. A bare `except` also
                # caught bugs in this loop and ended the stream as if the model
                # had simply finished.
                error = f"stream stalled: nothing received for {_GEMINI_STREAM_STALL_TIMEOUT}s"
                logger.warning("[GeminiProvider] %s", error)
                if not delivered:
                    # `from None`: the queue going empty is this bridge's own
                    # way of noticing, not the reason the model went quiet.
                    raise TimeoutError(error) from None
                break
            if kind == "done":
                break
            elif kind == "text":
                delivered = True
                yield value
            elif kind == "usage":
                input_tokens = value.prompt_token_count or 0
                output_tokens = value.candidates_token_count or 0
            elif kind == "error":
                logger.error("[GeminiProvider] Stream error: %s", value)
                if not delivered:
                    raise value
                error = str(value)
                break

        # Text that arrived is real work and is delivered either way, but the
        # final item says whether the model actually finished. Without this a
        # truncated reply is indistinguishable from a complete one, so the chat
        # log, the feed and any retry logic all treat half an answer as whole.
        # Usage is reported regardless: tokens spent were spent.
        final: dict[str, Any] = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": calc_cost(self.model_name, input_tokens, output_tokens),
        }
        if error:
            final["error"] = error
        yield final

    @staticmethod
    def _to_gemini_contents(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert OpenAI-style messages to Gemini contents format."""
        contents = []
        for m in messages:
            role = m.get("role", "user")
            if role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "function_response": {
                                    "id": m.get("tool_call_id") or m.get("id") or "",
                                    "name": m.get("name") or m.get("tool_name") or "",
                                    "response": {"result": str(m.get("content", ""))},
                                }
                            }
                        ],
                    }
                )
                continue
            content = m.get("content", "")
            parts = (
                _gemini_parts(content) if isinstance(content, list) else [{"text": str(content)}]
            )
            # Gemini uses "user" and "model" (not "assistant")
            gemini_role = "model" if role == "assistant" else "user"
            # Merge consecutive same-role messages (Gemini requires alternating)
            if contents and contents[-1]["role"] == gemini_role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": gemini_role, "parts": parts})
        return contents
