# SPDX-License-Identifier: Apache-2.0
"""Gemini asked for no reasoning: each model's lowest thinking level, on every path.

Gemini cannot switch thinking off, and thought tokens count against
``max_output_tokens``: a model that thinks by default can spend a short answer on
thinking. The configs are built with the SDK's real types, so a field or a level the
SDK does not know fails here rather than at Google.
"""

import types
from collections.abc import Iterator
from typing import Any

import pytest

genai_types = pytest.importorskip("google.genai.types")

from wactorz.agents.llm.providers.gemini import GeminiProvider, least_thinking

ASKED = [{"role": "user", "content": "x"}]


class _Models:
    """``client.models`` and ``client.aio.models``, keeping each request's config."""

    def __init__(self) -> None:
        self.configs: list[Any] = []

    async def generate_content(self, **kwargs: Any) -> Any:
        self.configs.append(kwargs["config"])
        return types.SimpleNamespace(text="ok", usage_metadata=None, candidates=[])

    def generate_content_stream(self, **kwargs: Any) -> Iterator[Any]:
        self.configs.append(kwargs["config"])
        yield types.SimpleNamespace(text="ok", usage_metadata=None)


def _provider(model: str) -> tuple[GeminiProvider, _Models]:
    models = _Models()
    provider = GeminiProvider.__new__(GeminiProvider)
    provider.model_name = model
    provider._types = genai_types  # pyright: ignore[reportPrivateUsage]
    provider.client = types.SimpleNamespace(models=models, aio=types.SimpleNamespace(models=models))  # pyright: ignore[reportAttributeAccessIssue]
    return provider, models


async def _every_path(model: str, **kwargs: Any) -> list[Any]:
    provider, models = _provider(model)
    await provider._complete(ASKED, **kwargs)  # pyright: ignore[reportPrivateUsage]
    await provider._complete_with_tools(ASKED, [{"name": "look"}], **kwargs)  # pyright: ignore[reportPrivateUsage]
    async for _ in provider._stream(ASKED, **kwargs):  # pyright: ignore[reportPrivateUsage]
        pass
    return [config.thinking_config for config in models.configs]


@pytest.mark.parametrize(
    ("model", "level"),
    [
        ("gemini-3.6-flash", genai_types.ThinkingLevel.MINIMAL),
        ("gemini-3-flash-preview", genai_types.ThinkingLevel.MINIMAL),
        # No minimal on these: low is the least they take.
        ("gemini-3.8-flash", genai_types.ThinkingLevel.LOW),
        ("gemini-3.1-pro-preview", genai_types.ThinkingLevel.LOW),
        # Served by 3.8 Flash, so it takes 3.8 Flash's least.
        ("gemini-2.5-pro", genai_types.ThinkingLevel.LOW),
    ],
)
async def test_no_reasoning_is_the_models_lowest_level_on_every_path(
    model: str, level: Any
) -> None:
    configs = await _every_path(model, reasoning_effort="none")

    assert [config.thinking_level for config in configs] == [level] * 3


@pytest.mark.parametrize(
    "model",
    [
        # Already at their least: `low` would switch thinking on for 2.5 Flash-Lite.
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        # Served by 3.5 Flash-Lite, already at its least.
        "gemini-2.5-flash",
        # Not listed: not sent a level it may refuse.
        "gemini-9-ultra",
    ],
)
async def test_a_model_already_at_its_least_or_unknown_is_sent_no_level(model: str) -> None:
    assert await _every_path(model, reasoning_effort="none") == [None] * 3


async def test_an_unset_effort_leaves_every_model_its_default() -> None:
    assert await _every_path("gemini-3.6-flash") == [None] * 3


def test_the_most_specific_name_wins() -> None:
    # 3.8 Flash has no minimal; a shorter prefix must not hand it one.
    assert least_thinking("gemini-3.8-flash") == "LOW"
    assert least_thinking("gemini-3-flash-preview") == "MINIMAL"
