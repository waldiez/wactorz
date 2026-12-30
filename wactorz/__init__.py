# SPDX-License-Identifier: Apache-2.0
"""Wactorz - Actor-Model Multi-Agent Framework"""

from typing import TYPE_CHECKING

# Before the rest: the Windows fixups must run before anything below imports aiohttp.
from . import _bootstrap  # pyright: ignore[reportUnusedImport]
from ._on_first_use import loader
from ._version import __version__

# Each name is loaded when it is first used, so that a process which needs one
# part of the package does not load the others. Optional provider SDKs
# (anthropic/openai) are imported lazily inside the providers, so every name
# resolves on a base install.
if TYPE_CHECKING:
    from .agents import (
        AnthropicProvider,
        CatalogAgent,
        DynamicAgent,
        FunctionAgent,
        HomeAssistantActuatorAgent,
        HomeAssistantAgent,
        HomeAssistantMapAgent,
        HomeAssistantStateBridgeAgent,
        InstallerAgent,
        LLMAgent,
        MainActor,
        MonitorActor,
        NIMProvider,
        OllamaProvider,
        OneOffActuatorAgent,
        OpenAIProvider,
        PlannerAgent,
        RuleAgent,
        ScheduledAgent,
        agent,
    )
    from .agents.function_agent import spec_of
    from .agents.rule_agent import RuleAction, RuleCondition, RuleConfig
    from .app import ask, run, serve, system
    from .core.actor import DEFAULT_ASK_TIMEOUT_S, Actor, ActorState, Message, MessageType
    from .core.registry import ActorRegistry, ActorSystem
    from .errors import NoSystemError, StartupError
    from .orchestration import DirectOrchestrator, MainOrchestrator, Orchestrator
    from .pipelines import pipeline
else:
    __getattr__, __dir__ = loader(
        __name__,
        {
            ".agents": (
                "AnthropicProvider",
                "CatalogAgent",
                "DynamicAgent",
                "FunctionAgent",
                "HomeAssistantActuatorAgent",
                "HomeAssistantAgent",
                "HomeAssistantMapAgent",
                "HomeAssistantStateBridgeAgent",
                "InstallerAgent",
                "LLMAgent",
                "MainActor",
                "MonitorActor",
                "NIMProvider",
                "OllamaProvider",
                "OneOffActuatorAgent",
                "OpenAIProvider",
                "PlannerAgent",
                "RuleAgent",
                "ScheduledAgent",
                "agent",
            ),
            ".agents.function_agent": ("spec_of",),
            ".agents.rule_agent": (
                "RuleAction",
                "RuleCondition",
                "RuleConfig",
            ),
            ".app": (
                "ask",
                "run",
                "serve",
                "system",
            ),
            ".core.actor": (
                "DEFAULT_ASK_TIMEOUT_S",
                "Actor",
                "ActorState",
                "Message",
                "MessageType",
            ),
            ".core.registry": (
                "ActorRegistry",
                "ActorSystem",
            ),
            ".errors": (
                "NoSystemError",
                "StartupError",
            ),
            ".orchestration": (
                "DirectOrchestrator",
                "MainOrchestrator",
                "Orchestrator",
            ),
            ".pipelines": ("pipeline",),
        },
    )

__all__ = [
    "Actor",
    "ActorRegistry",
    "ActorState",
    "ActorSystem",
    "AnthropicProvider",
    "CatalogAgent",
    "DirectOrchestrator",
    "DynamicAgent",
    "FunctionAgent",
    "HomeAssistantActuatorAgent",
    "HomeAssistantAgent",
    "HomeAssistantMapAgent",
    "HomeAssistantStateBridgeAgent",
    "InstallerAgent",
    "LLMAgent",
    "MainActor",
    "MainOrchestrator",
    "Message",
    "MessageType",
    "MonitorActor",
    "NIMProvider",
    "OllamaProvider",
    "OneOffActuatorAgent",
    "OpenAIProvider",
    "Orchestrator",
    "PlannerAgent",
    "RuleAction",
    "RuleAgent",
    "RuleCondition",
    "RuleConfig",
    "ScheduledAgent",
    "StartupError",
    "__version__",
    "agent",
    "ask",
    "pipeline",
    "run",
    "serve",
    "spec_of",
    "system",
]
