# SPDX-License-Identifier: Apache-2.0
"""OllamaProvider — a local model over HTTP."""

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import aiohttp

from ..attachments import NO_DOCUMENTS, UNREADABLE
from ..base import LLMProvider, ToolCall, ToolCompletion, _ollama_options
from ..openai_shape import _openai_tools, _parse_tool_arguments

logger: logging.Logger = logging.getLogger(__name__)


_OLLAMA_TIMEOUT = aiohttp.ClientTimeout(total=600, sock_connect=10)
_OLLAMA_STREAM_TIMEOUT = aiohttp.ClientTimeout(sock_connect=10, sock_read=120)


def _think(kwargs: dict[str, Any]) -> dict[str, Any]:
    """``{"think": False}`` when the caller asked for no reasoning, else nothing.

    Ollama's ``think`` switches a thinking model's reasoning on or off. Off is
    accepted by a model that cannot think at all; on is refused by one ("does not
    support thinking"), so only off is sent, and an unset effort leaves the model's
    own default.
    """
    return {"think": False} if kwargs.get("reasoning_effort") == "none" else {}


class OllamaProvider(LLMProvider):
    """Local LLM via Ollama."""

    def __init__(self, model: str = "llama3", base_url: str = "http://localhost:11434") -> None:
        self.model = model
        self.base_url = base_url

    @classmethod
    def supports_blocks(cls) -> bool:
        """Block content is translated on the way out (images to the
        message-level ``images`` field) in ``_chat_messages``, so a list
        content is safe here. Whether the *model* does anything with an image
        is its own question — a non-vision model ignores the field.
        """
        return True

    @staticmethod
    def _chat_messages(messages: list[dict[str, Any]], system: str = "") -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            content = m.get("content") if isinstance(m, dict) else m
            if isinstance(content, list):
                # Blocks → this format: text joins into content, images go to
                # the message-level `images` field (the only place /api/chat
                # takes them), documents become a marker — there is no inline
                # document part, and the name note to_blocks emits already says
                # what the file was called.
                text_parts: list[str] = []
                images: list[str] = []
                for block in content:
                    if not isinstance(block, dict):
                        text_parts.append(str(block))
                        continue
                    block_type = block.get("type")
                    if block_type == "text":
                        text_parts.append(str(block.get("text", "")))
                    elif block_type == "image":
                        data = (block.get("source") or {}).get("data") or ""
                        if data:
                            images.append(data)
                        else:
                            text_parts.append(UNREADABLE)
                    elif block_type == "document":
                        text_parts.append(NO_DOCUMENTS)
                    else:
                        # Not an attachment block. Content here is a flat
                        # string, so there is nowhere to pass one through to.
                        text_parts.append(str(block))
                m = {**m, "content": "\n".join(p for p in text_parts if p)}
                if images:
                    m["images"] = images
            out.append(m)
        if not system:
            return out
        return [{"role": "system", "content": system}, *out]

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        payload = {
            "model": self.model,
            "messages": self._chat_messages(messages, system),
            "stream": False,
            **_ollama_options(kwargs),
            **_think(kwargs),
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.base_url}/api/chat", json=payload, timeout=_OLLAMA_TIMEOUT
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
        text = (data.get("message") or {}).get("content") or ""
        prompt_eval = data.get("prompt_eval_count", 0)
        eval_count = data.get("eval_count", 0)
        usage = {"input_tokens": prompt_eval, "output_tokens": eval_count, "cost_usd": 0.0}
        return text, usage

    async def _complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str = "",
        **kwargs: Any,
    ) -> ToolCompletion:
        ollama_messages = []
        for message in messages:
            if message.get("role") == "tool":
                ollama_messages.append(
                    {
                        "role": "tool",
                        "content": str(message.get("content", "")),
                        "tool_name": message.get("name") or message.get("tool_name") or "",
                    }
                )
            else:
                ollama_messages.append(message)
        payload = {
            "model": self.model,
            "messages": self._chat_messages(ollama_messages, system),
            "stream": False,
            "tools": _openai_tools(tools),
            **_ollama_options(kwargs),
            **_think(kwargs),
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.base_url}/api/chat", json=payload, timeout=_OLLAMA_TIMEOUT
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()

        message = data.get("message") or {}
        raw_calls = message.get("tool_calls") or []
        tool_calls: list[ToolCall] = []
        for idx, call in enumerate(raw_calls):
            function = call.get("function", {}) if isinstance(call, dict) else {}
            tool_calls.append(
                ToolCall(
                    id=str(call.get("id") or f"ollama_tool_{idx}")
                    if isinstance(call, dict)
                    else f"ollama_tool_{idx}",
                    name=str(function.get("name") or ""),
                    arguments=_parse_tool_arguments(function.get("arguments") or {}),
                )
            )
        usage = {
            "input_tokens": data.get("prompt_eval_count", 0),
            "output_tokens": data.get("eval_count", 0),
            "cost_usd": 0.0,
        }
        assistant_message = {
            "role": "assistant",
            "content": message.get("content", ""),
        }
        if raw_calls:
            assistant_message["tool_calls"] = raw_calls
        return ToolCompletion(
            content=message.get("content", "") or "",
            usage=usage,
            tool_calls=tool_calls,
            assistant_message=assistant_message,
        )

    async def _stream(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> AsyncIterator[str | dict[str, Any]]:
        """Yield text chunks as they arrive. Final item is a dict with usage."""
        payload = {
            "model": self.model,
            "messages": self._chat_messages(messages, system),
            "stream": True,
            **_ollama_options(kwargs),
            **_think(kwargs),
        }
        input_tokens = output_tokens = 0
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.base_url}/api/chat", json=payload, timeout=_OLLAMA_STREAM_TIMEOUT
            ) as resp:
                resp.raise_for_status()
                async for raw in resp.content:
                    if not raw.strip():
                        continue
                    try:
                        data = json.loads(raw)
                    except Exception:  # noqa: S112  # one unparsable frame in a stream, not the stream
                        continue
                    delta = (data.get("message") or {}).get("content", "")
                    if delta:
                        yield delta
                    if data.get("done"):
                        input_tokens = data.get("prompt_eval_count", 0)
                        output_tokens = data.get("eval_count", 0)
        yield {"input_tokens": input_tokens, "output_tokens": output_tokens, "cost_usd": 0.0}
