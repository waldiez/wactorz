# SPDX-License-Identifier: Apache-2.0
"""Agents to export, each loaded when it is first used."""

from typing import TYPE_CHECKING

from .._on_first_use import loader

if TYPE_CHECKING:
    from .catalog_agent import CatalogAgent
    from .dynamic import DynamicAgent
    from .function_agent import FunctionAgent, agent
    from .gmail_agent import GmailAgent
    from .google_calendar_agent import GoogleCalendarAgent
    from .home_assistant_actuator_agent import HomeAssistantActuatorAgent
    from .home_assistant_agent import HomeAssistantAgent
    from .home_assistant_map_agent import HomeAssistantMapAgent
    from .home_assistant_state_bridge_agent import HomeAssistantStateBridgeAgent
    from .installer_agent import InstallerAgent
    from .llm_agent import AnthropicProvider, LLMAgent, NIMProvider, OllamaProvider, OpenAIProvider
    from .main import MainActor
    from .monitor_agent import MonitorActor
    from .one_off_actuator_agent import OneOffActuatorAgent
    from .planner import PlannerAgent
    from .rule_agent import RuleAgent
    from .scheduled_agent import ScheduledAgent
else:
    __getattr__, __dir__ = loader(
        __name__,
        {
            ".catalog_agent": ("CatalogAgent",),
            ".dynamic": ("DynamicAgent",),
            ".function_agent": (
                "FunctionAgent",
                "agent",
            ),
            ".gmail_agent": ("GmailAgent",),
            ".google_calendar_agent": ("GoogleCalendarAgent",),
            ".home_assistant_actuator_agent": ("HomeAssistantActuatorAgent",),
            ".home_assistant_agent": ("HomeAssistantAgent",),
            ".home_assistant_map_agent": ("HomeAssistantMapAgent",),
            ".home_assistant_state_bridge_agent": ("HomeAssistantStateBridgeAgent",),
            ".installer_agent": ("InstallerAgent",),
            ".llm_agent": (
                "AnthropicProvider",
                "LLMAgent",
                "NIMProvider",
                "OllamaProvider",
                "OpenAIProvider",
            ),
            ".main": ("MainActor",),
            ".monitor_agent": ("MonitorActor",),
            ".one_off_actuator_agent": ("OneOffActuatorAgent",),
            ".planner": ("PlannerAgent",),
            ".rule_agent": ("RuleAgent",),
            ".scheduled_agent": ("ScheduledAgent",),
        },
    )

__all__ = [
    "AnthropicProvider",
    "CatalogAgent",
    "DynamicAgent",
    "FunctionAgent",
    "GmailAgent",
    "GoogleCalendarAgent",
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
]
