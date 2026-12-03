# SPDX-License-Identifier: Apache-2.0
"""NIMProvider — NVIDIA NIM, OpenAI-shaped."""

import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    # The shaping helpers are provider-agnostic and stay free of the SDK, so the
    # SDK's own parameter types are attached here, at the one call that needs them.
    from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolUnionParam

from ..base import LLMProvider, ToolCall, ToolCompletion, _temp_params
from ..openai_shape import (
    _apply_openai_reasoning,
    _content_or_reasoning,
    _openai_tool_result_message,
    _openai_tools,
    _parse_tool_arguments,
    _usage_from_openai,
    openai_messages,
)
from ..pricing import calc_cost
from ..retry import attempt_timeout, is_retryable

logger: logging.Logger = logging.getLogger(__name__)


class NIMToolsError(RuntimeError):
    """A tool call NIM refused, most often because the model takes no tools."""

    def __init__(self, exc: Exception) -> None:
        super().__init__(
            f"NIM tool calling failed; verify the selected model supports tools: {exc}"
        )


class NIMProvider(LLMProvider):
    """NVIDIA NIM — OpenAI-compatible API hosted at integrate.api.nvidia.com.
    Free tier: 1000 requests/month per model. No local GPU required.

    Popular free models:
      meta/llama-3.1-8b-instruct          — fast, lightweight
      meta/llama-3.3-70b-instruct         — strong general purpose
      mistralai/mistral-7b-instruct-v0.3  — fast & capable
      mistralai/mixtral-8x7b-instruct-v0.1
      google/gemma-3-27b-it
      microsoft/phi-3-mini-128k-instruct
      deepseek-ai/deepseek-r1             — reasoning model
      deepseek-ai/deepseek-r1-distill-qwen-7b
      nvidia/llama-3.1-nemotron-70b-instruct
      nvidia/llama-3.3-nemotron-super-49b-v1

    Get a free API key at: https://build.nvidia.com
    """

    NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"

    def __init__(
        self,
        model: str = "meta/llama-3.3-70b-instruct",
        api_key: str | None = None,
        base_url: str = NIM_BASE_URL,
    ) -> None:
        import openai  # optional dependency: the `openai` extra

        self.model = model
        self.base_url = base_url
        # No retries of the SDK's own: `LLMProvider` retries, with one policy
        # for every provider, and the two would multiply. The timeout is the
        # configured one for the same reason: left to the SDK's default, a
        # setting of "no limit" would still be cut off at the SDK's.
        self.client: Any = openai.AsyncOpenAI(
            api_key=api_key or "dummy",  # NIM free tier may not require a key locally
            base_url=base_url,
            max_retries=0,
            timeout=attempt_timeout(),
        )

    @classmethod
    def supports_blocks(cls) -> bool:
        """Block content is translated to this format's parts on the way out
        (see ``openai_shape.openai_content``), so a list content is safe here.
        """
        return True

    async def _create_completion(self, params: dict[str, Any]) -> Any:
        """Create a completion, retrying without reasoning knobs if rejected.

        Some NIM models don't accept the ``enable_thinking`` chat-template flag
        or ``reasoning_effort``; rather than fail the whole turn, drop those
        knobs and retry once so non-reasoning models keep working.
        """
        try:
            return await self.client.chat.completions.create(**params)
        except Exception as exc:
            msg = str(exc).lower()
            retryable = any(
                token in msg
                for token in ("reasoning", "enable_thinking", "chat_template", "extra_body")
            )
            if retryable and ("extra_body" in params or "reasoning_effort" in params):
                params.pop("extra_body", None)
                params.pop("reasoning_effort", None)
                return await self.client.chat.completions.create(**params)
            raise

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        full_messages = (
            [{"role": "system", "content": system}] if system else []
        ) + openai_messages(messages)
        params: dict[str, Any] = {
            "model": self.model,
            "messages": full_messages,
            "max_tokens": kwargs.get("max_tokens", 8192),
            **_temp_params(kwargs),
        }
        _apply_openai_reasoning(params, self.model, kwargs.get("reasoning_effort"))
        response = await self._create_completion(params)
        text = _content_or_reasoning(response.choices[0].message)
        input_tok = response.usage.prompt_tokens if response.usage else 0
        output_tok = response.usage.completion_tokens if response.usage else 0
        usage = {
            "input_tokens": input_tok,
            "output_tokens": output_tok,
            "cost_usd": calc_cost(self.model, input_tok, output_tok),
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
            "max_tokens": kwargs.get("max_tokens", 8192),
            **_temp_params(kwargs),
        }
        _apply_openai_reasoning(params, self.model, kwargs.get("reasoning_effort"))
        try:
            response = await self._create_completion(params)
        except Exception as exc:
            if is_retryable(exc):
                # A rate limit, a busy service or an unreachable one says
                # nothing about whether the model supports tools. Re-raised as
                # it came, because the retry policy reads the status off the
                # exception, and a `RuntimeError` carrying it only in its text
                # is a failure nothing will try again.
                raise
            raise NIMToolsError(exc) from exc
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
        params: dict[str, Any] = {
            "model": self.model,
            "messages": full_messages,
            "max_tokens": kwargs.get("max_tokens", 8192),
            "stream": True,
            **_temp_params(kwargs),
        }
        _apply_openai_reasoning(params, self.model, kwargs.get("reasoning_effort"))
        stream_cm = await self._create_completion(params)
        async with stream_cm as s:
            async for chunk in s:
                if not chunk.choices:
                    if chunk.usage:
                        input_tokens = chunk.usage.prompt_tokens
                        output_tokens = chunk.usage.completion_tokens
                    continue
                delta = chunk.choices[0].delta.content
                if not delta:
                    # Reasoning models stream chain-of-thought on a separate
                    # field; surface it so a thinking response isn't silent.
                    delta = getattr(chunk.choices[0].delta, "reasoning_content", None)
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
