# SPDX-License-Identifier: Apache-2.0
"""OpenAIProvider — the OpenAI SDK, and the wire format others reuse."""

import logging
from collections.abc import AsyncIterator
from functools import partial
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    # The shaping helpers are provider-agnostic and stay free of the SDK, so the
    # SDK's own parameter types are attached here, at the one call that needs them.
    from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolUnionParam

from ..base import ClientProvider, ToolCall, ToolCompletion, _temp_params
from ..openai_shape import (
    MAX_COMPLETION_TOKENS,
    REASONING_EFFORT,
    STREAM_USAGE,
    TEMPERATURE,
    TEMPLATE_THINKING,
    _openai_tool_result_message,
    _openai_tools,
    _parse_tool_arguments,
    _usage_from_openai,
    openai_messages,
)
from ..pricing import calc_cost
from ..refusals import send_dropping
from ..retry import attempt_timeout

logger: logging.Logger = logging.getLogger(__name__)

# The model a provider built with none named uses. It calls tools on Chat
# Completions with reasoning off by default, which is how Wactorz asks for them.
DEFAULT_MODEL = "gpt-5.4-mini"

#: The output limit sent to OpenAI's own API when the caller names none.
DEFAULT_MAX_TOKENS = 16384

#: What an OpenAI request may leave out, or rename, when its model or server refuses it.
#: Most of these are for servers that speak the API without all of it (`OPENAI_URL`).
_DROPPABLE = (TEMPERATURE, REASONING_EFFORT, TEMPLATE_THINKING, MAX_COMPLETION_TOKENS, STREAM_USAGE)


class OpenAIProvider(ClientProvider):
    """OpenAI's Chat Completions API, through the ``openai`` package, or any server that speaks
    it at ``base_url``.
    """

    def __init__(
        self, model: str = DEFAULT_MODEL, api_key: str | None = None, base_url: str | None = None
    ) -> None:
        import openai  # optional dependency: the `openai` extra

        # Two calls rather than a conditional `**{...}`: unpacking a dict of
        # unknown keys means a type checker cannot tell which parameter each
        # value lands on, so it reports the conflict against every one of them
        # — eight errors for a line that was always correct.
        # No retries of the SDK's own: `LLMProvider` retries, with one policy
        # for every provider, and the two would multiply. The timeout is the
        # configured one for the same reason: left to the SDK's default, a
        # setting of "no limit" would still be cut off at the SDK's.
        timeout = attempt_timeout()
        self._keep_client(
            partial(
                openai.AsyncOpenAI,
                api_key=api_key,
                base_url=base_url,
                max_retries=0,
                timeout=timeout,
            )
            if base_url
            else partial(openai.AsyncOpenAI, api_key=api_key, max_retries=0, timeout=timeout)
        )
        self.model = model
        self.base_url: str | None = base_url or None

    @classmethod
    def supports_blocks(cls) -> bool:
        """Block content is translated to this format's parts on the way out
        (see ``openai_shape.openai_content``), so a list content is safe here.
        """
        return True

    def _token_limit(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """The output limit to send: the caller's, else OpenAI's default for OpenAI's own API.

        A server at ``base_url`` that is not OpenAI's gets no limit the caller did not
        name: its model may have a context smaller than any default chosen here, and a
        limit above it is refused on every call ("cannot be greater than
        max_model_len"). The server then applies its own.
        """
        if (limit := kwargs.get("max_tokens")) is not None:
            return {"max_completion_tokens": limit}
        return {} if self.base_url is not None else {"max_completion_tokens": DEFAULT_MAX_TOKENS}

    def _apply_reasoning(self, params: dict[str, Any], reasoning_effort: str | None) -> None:
        """Set how much the model reasons, in place: the same on every path.

        ``reasoning_effort`` goes as given ("none" included, which OpenAI's API takes
        as off). A server at ``base_url`` that is not OpenAI's runs open models whose
        chat template leaves thinking on unless told otherwise, so with no effort, or
        "none", it is also told off through the template. Mistral models refuse both.
        """
        if "mistral" in self.model.lower():
            return
        if reasoning_effort in (None, "none") and self.base_url is not None:
            params["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        if reasoning_effort:
            params["reasoning_effort"] = reasoning_effort

    async def _create(self, params: dict[str, Any]) -> Any:
        """One request; a setting the model refuses is dropped and remembered (`llm.refusals`)."""
        return await send_dropping(
            self.model,
            "openai",
            params,
            lambda sent: self.client.chat.completions.create(**sent),
            _DROPPABLE,
        )

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        full_messages = (
            [{"role": "system", "content": system}] if system else []
        ) + openai_messages(messages)
        params: dict[str, Any] = {
            "model": self.model,
            "messages": full_messages,
            **self._token_limit(kwargs),
            **_temp_params(kwargs),
        }
        self._apply_reasoning(params, kwargs.get("reasoning_effort"))
        response = await self._create(params)
        text = response.choices[0].message.content or ""
        usage = {
            "input_tokens": response.usage.prompt_tokens,
            "output_tokens": response.usage.completion_tokens,
            "cost_usd": calc_cost(
                self.model, response.usage.prompt_tokens, response.usage.completion_tokens
            ),
        }
        return text, usage

    async def _complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str = "",
        **kwargs: Any,
    ) -> ToolCompletion:
        full_messages = (
            [{"role": "system", "content": system}] if system else []
        ) + openai_messages(
            [_openai_tool_result_message(m) if m.get("role") == "tool" else m for m in messages]
        )
        params: dict[str, Any] = {
            "model": self.model,
            "messages": cast("list[ChatCompletionMessageParam]", full_messages),
            "tools": cast("list[ChatCompletionToolUnionParam]", _openai_tools(tools)),
            "tool_choice": kwargs.get("tool_choice", "auto"),
            **self._token_limit(kwargs),
            **_temp_params(kwargs),
        }
        self._apply_reasoning(params, kwargs.get("reasoning_effort"))
        response = await self._create(params)
        message = response.choices[0].message
        raw_calls = getattr(message, "tool_calls", None) or []
        tool_calls = [
            ToolCall(
                id=getattr(call, "id", ""),
                name=getattr(getattr(call, "function", None), "name", ""),
                arguments=_parse_tool_arguments(
                    getattr(getattr(call, "function", None), "arguments", "{}")
                ),
            )
            for call in raw_calls
        ]
        assistant_message = {
            "role": "assistant",
            "content": getattr(message, "content", None),
        }
        if raw_calls:
            assistant_message["tool_calls"] = [
                {
                    "id": getattr(call, "id", ""),
                    "type": "function",
                    "function": {
                        "name": getattr(getattr(call, "function", None), "name", ""),
                        "arguments": getattr(getattr(call, "function", None), "arguments", "{}"),
                    },
                }
                for call in raw_calls
            ]
        return ToolCompletion(
            content=getattr(message, "content", None) or "",
            usage=_usage_from_openai(self.model, getattr(response, "usage", None)),
            tool_calls=tool_calls,
            assistant_message=assistant_message,
        )

    async def _stream(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> AsyncIterator[str | dict[str, Any]]:
        """Yield text chunks as they arrive. Final item is a dict with usage."""
        full_messages = (
            [{"role": "system", "content": system}] if system else []
        ) + openai_messages(messages)
        input_tokens = output_tokens = 0
        params = {
            "model": self.model,
            "messages": full_messages,
            **self._token_limit(kwargs),
            "stream": True,
            "stream_options": {"include_usage": True},
            **_temp_params(kwargs),
        }
        self._apply_reasoning(params, kwargs.get("reasoning_effort"))
        stream = await self._create(params)
        async with stream as s:
            async for chunk in s:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    yield delta
                if chunk.usage:
                    input_tokens = chunk.usage.prompt_tokens
                    output_tokens = chunk.usage.completion_tokens
        yield {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": calc_cost(self.model, input_tokens, output_tokens),
        }


# A host that never completes the connection is dead and should fail fast, but
# Ollama is usually a LAN box that can legitimately think for minutes on a large
# prompt — so the whole-request ceiling is deliberately generous. Streaming gets
# no ceiling at all: a long answer is not a fault, and a total would cut off
# healthy generations. What means something there is silence, so the gap between
# chunks is bounded instead.
