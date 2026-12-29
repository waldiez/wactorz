# SPDX-License-Identifier: Apache-2.0
"""HomeAssistantAgent - Unified Home Assistant agent.

Handles all HA operations in a single agent:
  - recommend_hardware    : advise which devices/entities are needed
  - create_automation     : not written to Home Assistant by design — routes to recommend_hardware
                            (a new rule is a Wactorz pipeline; only the payload path below still
                            reaches `_create_automation`, for a caller that supplies its own entities)
  - delete_automation     : remove an existing automation
  - edit_automation       : update an existing automation
  - list_automations      : enumerate all automations
  - list_areas            : enumerate Home Assistant areas
  - list_devices          : enumerate Home Assistant devices
  - list_entities         : enumerate Home Assistant entities
  - get_entities_state    : fetch current states for explicit entity IDs


Intent is classified with a cheap single-word LLM call, then the
appropriate code path runs.  Complex operations (create, edit) use up
to two additional LLM calls internally; simpler ones (list, delete) use
one.  All HA communication goes through ha_helper.
"""

import json
import logging
import re
import time
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import Any, ClassVar

from wactorz.config import CONFIG

from ..core.actor import Message, MessageType
from ..core.integrations.home_assistant.ha_helper import (
    create_automation_via_rest,
    delete_automation,
    get_areas,
    get_automations,
    get_camera_entities,
    get_camera_snapshot,
    get_camera_snapshot_url,
    get_camera_stream_urls,
    get_devices,
    get_entities,
    get_entity_history,
    get_simplified_ha_data,
    get_states,
    history_to_csv,
    localise_history_timestamps,
    normalize_ha_base_url,
    set_automation_enabled,
    to_utc,
    update_automation,
)
from .llm_agent import LLMAgent, LLMProvider
from .prompts.home_assistant_prompts import (
    AUTOMATION_CREATION_PROMPT,
    HA_ACTION_CLASSIFICATION_PROMPT,
    HA_CAMERA_LIST_TOOL,
    HA_CAMERA_SNAPSHOT_TOOL,
    HA_CAMERA_STREAM_TOOL,
    HA_DELETE_CONFIRM_PROMPT,
    HA_EDIT_AUTOMATION_PROMPT,
    HA_HISTORY_TOOL,
    HA_IDENTIFY_AUTOMATION_PROMPT,
    HA_OTHER_PROMPT,
    HA_OTHER_TOOL,
    HARDWARE_RECOMMENDATION_PROMPT,
    HARDWARE_SELECTION_PROMPT,
)

logger: logging.Logger = logging.getLogger(__name__)


#: The classified actions that write to Home Assistant's automations.
CHANGES_AUTOMATIONS = frozenset(
    {"delete_automation", "disable_automation", "enable_automation", "edit_automation"}
)

_DELETING = re.compile(r"\b(delet|remov|eras|destroy|trash|get(ting)? rid)")
_DISABLING = re.compile(r"\b(disabl|deactivat|paus|suspend|stop)|\b(turn|switch|shut)\b.*\boff\b")


def asks_only_to_disable(text: str) -> bool:
    """Whether ``text`` speaks of switching something off, and nowhere of deleting it."""
    lower = text.lower()
    return bool(_DISABLING.search(lower)) and not _DELETING.search(lower)


def _refused_from_channel() -> dict[str, Any]:
    return {
        "result": "I can't create, change or delete automations from this channel. "
        "Use the dashboard for that.",
        "refused": True,
    }


def _listed_name(automation_id: str, automations: list[dict[str, Any]]) -> str | None:
    """The name listed for ``automation_id``, "" if it has none, None if it is not in the list."""
    for automation in automations:
        if str(automation.get("id") or "") == automation_id:
            return str(automation.get("name") or "")
    return None


def _how_to_restore(automation: dict[str, Any]) -> str:
    """What to say after a delete so it can be undone, or nothing if it could not be read."""
    if not automation:
        return ""
    # JSON is YAML too, so the editor takes it as it is.
    kept = json.dumps(automation, indent=2, ensure_ascii=False)
    return (
        " To have it back, create a new automation in Home Assistant and paste this "
        f"in its YAML editor:\n```yaml\n{kept}\n```"
    )


class AutomationEditError(Exception):
    """Internal error used to map edit helper failures to the public edit response."""

    @classmethod
    def unidentified(cls, exc: Exception) -> "AutomationEditError":
        """The error for an edit whose automation could not be identified, with the reason in
        ``exc``.
        """
        return cls(f"Could not identify automation to edit: {exc}")

    @classmethod
    def which(cls) -> "AutomationEditError":
        """The error for an edit that does not say which automation it is for."""
        return cls("Could not identify which automation to edit.")

    @classmethod
    def not_listed(cls) -> "AutomationEditError":
        """The model named one Home Assistant does not have."""
        return cls("That automation is not one Home Assistant has. Nothing was changed.")

    @classmethod
    def no_id(cls) -> "AutomationEditError":
        """The error for an edit whose automation id could not be worked out."""
        return cls("Could not determine the automation ID to edit.")

    @classmethod
    def not_generated(cls, exc: Exception) -> "AutomationEditError":
        """The error for the model failing to write the edited automation, with the reason in
        ``exc``.
        """
        return cls(f"LLM could not generate updated automation: {exc}")

    @classmethod
    def invalid_config(cls) -> "AutomationEditError":
        """The error for an edited automation that is not a valid configuration."""
        return cls("Invalid generated automation config.")

    @classmethod
    def config_not_an_object(cls) -> "AutomationEditError":
        """The error for an edited automation that is not a JSON object."""
        return cls("Generated automation config must be an object.")


class NotAnObjectError(TypeError):
    """The model answered with JSON that is not the object the prompt asked for."""

    @classmethod
    def automation(cls) -> "NotAnObjectError":
        """The error for an automation that is not a JSON object."""
        return cls("automation must be a JSON object")

    @classmethod
    def reply(cls) -> "NotAnObjectError":
        """The error for a model's reply that is not a JSON object."""
        return cls("LLM response is not a JSON object")


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class HomeAssistantAgent(LLMAgent):
    """Unified Home Assistant agent: hardware recommendations, automation CRUD, and entity history."""

    AVATAR_KIND: ClassVar[str] = "home-assistant"

    #: What this agent's model requests have taken, kept by the base class's
    #: accounting and added to here.
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float

    DESCRIPTION = (
        "Controls Home Assistant: automations, devices, areas, entities, and entity history. "
        "Supports natural language queries (current state, camera snapshots, historical data) "
        "and structured agent-to-agent operations via the 'operation' payload field."
    )
    CAPABILITIES: ClassVar[list[str]] = [
        "home_automation",
        "ha_automations",
        "ha_devices",
        "ha_entities",
        "ha_history",
    ]
    INPUT_SCHEMA: ClassVar[dict[str, Any]] = {
        "text": "str — natural language command or query, e.g. 'turn on living room lights', "
        "'list all automations', 'what was the office temperature yesterday at 17:00?'",
        "operation": (
            "str (optional) — structured agent-to-agent operation, bypasses LLM. "
            "Supported values: "
            "'list_cameras' — list all camera entities; "
            "'get_camera_snapshot' (+ camera_entity_id: str) — capture JPEG snapshot; "
            "'get_camera_stream_url' (+ camera_entity_id: str) — get all stream URLs; "
            "'get_camera_snapshot_url' (+ camera_entity_id: str) — get snapshot URL; "
            "'get_history' (+ entity_ids: list[str], start_time?: str, end_time?: str) — "
            "fetch entity state history; times are ISO-8601, agent stores/returns UTC."
        ),
    }
    OUTPUT_SCHEMA: ClassVar[dict[str, Any]] = {
        "result": "str — human-readable confirmation or summary",
        "data": "list|dict|null — structured HA API response when applicable",
        "csv": "str — CSV of entity history rows (only present for get_history operation)",
        "format": "str — 'csv' when csv field is present",
    }

    def __init__(self, llm_provider: LLMProvider | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("name", "home-assistant-agent")
        kwargs.setdefault("system_prompt", AUTOMATION_CREATION_PROMPT)
        super().__init__(llm_provider=llm_provider, **kwargs)
        self.ha_url: str = (CONFIG.ha_url).rstrip("/")
        self.ha_token: str = (CONFIG.ha_token).strip()
        self._device_cache: dict[str, Any] = {"timestamp": 0.0, "data": None}
        self._device_cache_ttl = 30.0
        self._automation_cache: dict[str, Any] = {"timestamp": 0.0, "data": None}
        self._automation_cache_ttl = 30.0
        self._other_tool_max_rounds = 3

    # ── Cost tracking helper ─────────────────────────────────────────────────

    def _accumulate_usage(self, usage: dict[str, Any]) -> None:
        """Add token counts and cost from one llm.complete() call to running totals."""
        if not isinstance(usage, dict):
            return
        self.total_input_tokens += usage.get("input_tokens", 0)
        self.total_output_tokens += usage.get("output_tokens", 0)
        self.total_cost_usd += usage.get("cost_usd", 0.0)
        self._persist_cost()

    # ── Public entry points ──────────────────────────────────────────────────

    async def chat(self, user_message: str) -> str:
        """Direct entry point used by CLI when addressing this agent."""
        ts_user = time.time()
        self._conversation_history.append({"role": "user", "content": user_message, "ts": ts_user})
        result = await self._process(user_message)
        response = str(result.get("result", ""))
        ts_reply = time.time()
        self._conversation_history.append(
            {"role": "assistant", "content": response, "ts": ts_reply}
        )
        await self._maybe_summarize()
        self.persist("conversation_history", self._conversation_history)
        self._log_chat_turn(user_message, response, ts_user=ts_user, ts_reply=ts_reply)
        return response

    async def chat_stream(self, user_message: str) -> AsyncGenerator[str | dict[str, Any], None]:
        """Override LLMAgent streaming path so direct @home-assistant-agent calls
        still use Home Assistant intent routing instead of generic LLM chat.
        """
        response = await self.chat(user_message)
        yield response
        yield {}

    async def handle_message(self, msg: Message) -> None:
        """Answer a task: a named ``operation`` (cameras, snapshots, streams, history), an
        automation built from the entities or hardware it names, or a request in words,
        classified first.

        The result goes back to the sender, with the task's id echoed so a planner waiting on it
        is answered.
        """
        if msg.type != MessageType.TASK:
            return

        text, entities, hardware = self._extract_payload(msg.payload)

        # Set by main for a turn from a channel that may look but not change.
        restricted = isinstance(msg.payload, dict) and bool(msg.payload.get("restricted"))
        operation = msg.payload.get("operation") if isinstance(msg.payload, dict) else None
        camera_entity_id = (
            str(msg.payload.get("camera_entity_id", "")).strip()
            if isinstance(msg.payload, dict)
            else ""
        )

        if operation:
            logger.debug(
                "[%s] operation=%s camera_entity_id=%r from=%s",
                self.name,
                operation,
                camera_entity_id,
                msg.sender_id,
            )

        if operation == "list_cameras":
            result = await self._list_cameras()
        elif operation == "get_camera_snapshot":
            result = await self._camera_snapshot(camera_entity_id)
        elif operation == "get_camera_stream_url":
            result = await self._camera_stream_url(camera_entity_id)
        elif operation == "get_camera_snapshot_url":
            result = await self._camera_snapshot_url(camera_entity_id)
        elif operation == "get_history":
            result = await self._get_history(msg.payload if isinstance(msg.payload, dict) else {})
        elif entities or hardware:
            # Pre-selected entities/hardware provided (e.g. direct API call) — skip
            # classification and go straight to automation creation.
            if restricted:
                result = _refused_from_channel()
            else:
                result = await self._create_automation(text, entities, hardware)
        else:
            result = await self._process(text, restricted=restricted)

        if isinstance(result, dict):
            result.setdefault("task", self._extract_task_id(msg.payload, text))
            # Echo _task_id so planner futures resolve correctly
            if isinstance(msg.payload, dict) and msg.payload.get("_task_id"):
                result["_task_id"] = msg.payload["_task_id"]

        self.metrics.tasks_completed += 1
        if msg.sender_id:
            await self.send(msg.sender_id, MessageType.RESULT, result)

    # ── Dispatch ─────────────────────────────────────────────────────────────

    async def _process(self, text: str, *, restricted: bool = False) -> dict[str, Any]:
        """Classify intent then route to the appropriate handler.

        ``restricted`` refuses whatever would change an automation: one can hold
        any service call, so writing it is as much as running it.
        """
        action = await self._classify_action(text)
        logger.info("[%s] Classified action: %s", self.name, action)

        if restricted and action in CHANGES_AUTOMATIONS:
            return _refused_from_channel()

        if action == "list_areas":
            return await self._list_areas()

        if action == "list_devices":
            return await self._list_devices()

        if action == "list_entities":
            return await self._list_entities()

        if action == "get_entities_state":
            return await self._handle_entities_state_request(text)

        if action == "list_automations":
            automations = await self._get_automations_brief()
            return self._list_automations(automations)

        if action == "delete_automation":
            automations = await self._get_automations_brief()
            return await self._delete_automation(text, automations)

        if action in ("disable_automation", "enable_automation"):
            automations = await self._get_automations_brief()
            return await self._switch_automation(
                text, automations, enabled=action == "enable_automation"
            )

        if action == "edit_automation":
            automations = await self._get_automations_brief()
            devices = await self._get_devices()
            logger.info("[%s] Got devices from Home Assistant", self.name)
            return await self._edit_automation(text, automations, devices)

        if action == "recommend_hardware":
            devices = await self._get_devices()
            logger.info("[%s] Got devices from Home Assistant", self.name)
            return await self._recommend_hardware(text, devices)

        if action == "create_automation":
            # Deliberately not a create. Wactorz runs reactive rules itself rather
            # than writing Home Assistant automations, so a request to build one is
            # routed to PIPELINE upstream and never normally arrives here. What is
            # left is the answer for one that slips through anyway: report the
            # hardware that could serve the rule, rather than claim a create.
            devices = await self._get_devices()
            logger.info(
                "[%s] Automation creation is a pipeline, not a HA automation; "
                "answering with hardware for: %s",
                self.name,
                text[:80],
            )
            recommendation = await self._recommend_hardware(text, devices)
            details = str(recommendation.get("result") or "").strip()
            notice = (
                "I did not create the automation because automation creation is currently disabled."
            )
            recommendation["created"] = False
            recommendation["result"] = f"{notice}\n{details}".strip()
            return recommendation

        if action == "other":
            return await self._handle_other_request(text)

        return self._unsupported_action_response(text)

    # ── Intent classification ────────────────────────────────────────────────

    async def _classify_action(self, text: str) -> str:
        """Return one action string via a cheap single-word LLM call."""
        valid = {
            "recommend_hardware",
            "create_automation",
            "delete_automation",
            "disable_automation",
            "enable_automation",
            "edit_automation",
            "list_automations",
            "list_areas",
            "list_devices",
            "list_entities",
            "other",
            "unknown",
        }

        heuristic = self._classify_action_heuristic(text)
        if heuristic == "get_entities_state":
            return heuristic

        if self.llm is None:
            logger.warning(
                "[%s] No LLM provider configured; skipping action classification LLM call.",
                self.name,
            )
            return heuristic

        try:
            response, usage = await self.llm.complete(
                messages=[{"role": "user", "content": text}],
                system=HA_ACTION_CLASSIFICATION_PROMPT,
                max_completion_tokens=20,
            )
            self._accumulate_usage(usage)
            word = (response or "").strip().lower().split()[0] if (response or "").strip() else ""
            if word == "delete_automation" and asks_only_to_disable(text):
                # Told apart by the words as well: a small model mixes the two up,
                # and only one of them can be taken back.
                return "disable_automation"
            if word in valid:
                return word
        except Exception as exc:
            logger.warning("[%s] Action classification LLM call failed: %s", self.name, exc)

        return heuristic

    @staticmethod
    def _classify_action_heuristic(text: str) -> str:
        lower = text.lower()
        if any(w in lower for w in ("list areas", "show areas", "show me areas", "what areas")):
            return "list_areas"
        if any(
            w in lower for w in ("list devices", "show devices", "show me devices", "what devices")
        ):
            return "list_devices"
        if any(
            w in lower
            for w in ("list entities", "show entities", "show me entities", "what entities")
        ):
            return "list_entities"
        if "get_entities_state" in lower:
            return "get_entities_state"
        if any(
            w in lower
            for w in (
                "list automations",
                "show automations",
                "show all automations",
                "what automations",
                "what are my automations",
            )
        ):
            return "list_automations"
        if "automation" in lower:
            if asks_only_to_disable(lower):
                return "disable_automation"
            if re.search(r"\benable\b", lower):
                return "enable_automation"
        if any(w in lower for w in ("delete automation", "remove automation")):
            return "delete_automation"
        if any(
            w in lower
            for w in (
                "edit automation",
                "update automation",
                "change automation",
                "modify automation",
                "rename automation",
            )
        ):
            return "edit_automation"
        if "automation" in lower and any(
            w in lower for w in ("create", "add", "new", "build", "make", "set up")
        ):
            return "create_automation"
        if any(
            w in lower
            for w in ("hardware", "what device", "what sensor", "what do i need", "compatible with")
        ):
            return "recommend_hardware"
        if any(
            w in lower
            for w in (
                "create",
                "add automation",
                "new automation",
                "build automation",
                "make automation",
            )
        ):
            return "create_automation"
        ha_context_terms = (
            "home assistant",
            "hass",
            "entity",
            "entities",
            "device",
            "devices",
            "sensor",
            "sensors",
            "light",
            "lights",
            "switch",
            "thermostat",
            "thermometer",
            "thermometers",
            "temperature",
            "humidity",
            "garage",
            "kitchen",
            "bedroom",
            "living room",
            "hallway",
            "bathroom",
            "room",
            "rooms",
            "camera",
            "cameras",
            "snapshot",
            "stream",
        )
        if re.search(r"\bha\b", lower) or any(term in lower for term in ha_context_terms):
            return "other"
        return "unknown"

    @staticmethod
    def _unsupported_action_response(text: str) -> dict[str, Any]:
        return {
            "task": text,
            "result": (
                "I can help with Home Assistant hardware recommendations and automations: "
                "create, edit, delete, list automations, list areas, list devices, and list entities."
            ),
        }

    async def _handle_entities_state_request(self, text: str) -> dict[str, Any]:
        entity_ids = self._extract_entity_ids(text)
        if not entity_ids:
            return {
                "task": text,
                "result": "Please include one or more explicit Home Assistant entity IDs, like sensor.kitchen_temperature.",
                "error": "explicit_entity_id_required",
            }
        if not self.ha_url or not self.ha_token:
            return {
                "task": text,
                "result": "HA_URL or HA_TOKEN not configured.",
                "error": "HA_URL or HA_TOKEN not configured.",
            }

        try:
            states = await get_states(self.ha_url, self.ha_token)
        except Exception as exc:
            return {
                "task": text,
                "result": f"Home Assistant state query failed: {exc}",
                "error": str(exc),
            }

        states_by_id = {s.get("entity_id"): s for s in states or [] if isinstance(s, dict)}
        found = {eid: states_by_id[eid] for eid in entity_ids if eid in states_by_id}
        missing = [eid for eid in entity_ids if eid not in found]

        for entity_id, state_obj in found.items():
            # Publish using the original topic format (entity_id as topic) so
            # existing tests and subscribers are not broken, but include the
            # full state object and entity_id in the payload so that dynamic
            # agents filtering on payload.get('entity_id') work correctly.
            # homeassistant/state_changes/# wildcards match this topic since
            # entity_id is a subtopic path (e.g. sensor.living_room_temp).
            await self._mqtt_publish(
                f"homeassistant/state_changes/{entity_id}",
                {
                    "event_type": "state_changed",
                    "entity_id": entity_id,
                    "new_state": state_obj,
                    "old_state": None,
                },
            )

        parts = [
            f"{entity_id}: {state.get('state', 'unknown')}" for entity_id, state in found.items()
        ]
        if missing:
            parts.append("Missing: " + ", ".join(missing))

        return {
            "task": text,
            "result": "; ".join(parts) if parts else "No requested entity states were found.",
            "data": {"states": found, "missing": missing},
        }

    # ── Camera direct handlers (A2A) ─────────────────────────────────────────

    async def _list_cameras(self) -> dict[str, Any]:
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "cameras": []}
        try:
            cameras = await get_camera_entities(self.ha_url, self.ha_token)
            if not cameras:
                return {"result": "No camera entities found in Home Assistant.", "cameras": []}
            lines = [f"Found {len(cameras)} camera(s):"]
            for c in cameras:
                name = c.get("friendly_name") or c["entity_id"]
                lines.append(f"- {name} ({c['entity_id']}) — {c.get('state', 'unknown')}")
            return {"result": "\n".join(lines), "cameras": cameras}
        except Exception as exc:
            return {"result": f"Camera list failed: {exc}", "error": str(exc), "cameras": []}

    async def _camera_snapshot(self, camera_entity_id: str) -> dict[str, Any]:
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "error": "not_configured"}
        if not camera_entity_id:
            return {"result": "camera_entity_id is required.", "error": "missing_entity_id"}
        rest_base = normalize_ha_base_url(self.ha_url)
        snapshot = await get_camera_snapshot(rest_base, self.ha_token, camera_entity_id)
        if "error" in snapshot:
            logger.warning(
                "[%s] get_camera_snapshot(%s) failed: %s",
                self.name,
                camera_entity_id,
                snapshot["error"],
            )
            return {"result": f"Snapshot failed: {snapshot['error']}", "error": snapshot["error"]}
        logger.debug(
            "[%s] get_camera_snapshot(%s) -> %s b64 chars",
            self.name,
            camera_entity_id,
            len(snapshot.get("image_base64", "")),
        )
        return {
            "result": f"Snapshot captured for {camera_entity_id}.",
            "data": snapshot,
        }

    async def _camera_stream_url(self, camera_entity_id: str) -> dict[str, Any]:
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "error": "not_configured"}
        if not camera_entity_id:
            return {"result": "camera_entity_id is required.", "error": "missing_entity_id"}
        data = await get_camera_stream_urls(self.ha_url, self.ha_token, camera_entity_id)
        streams = data.get("streams", {})
        logger.debug("[%s] get_camera_stream_url(%s) -> %s", self.name, camera_entity_id, streams)
        lines = [f"Stream URLs for {camera_entity_id}:"]
        for kind, url in streams.items():
            lines.append(f"  {kind}: {url}")
        return {"result": "\n".join(lines), "data": data}

    async def _camera_snapshot_url(self, camera_entity_id: str) -> dict[str, Any]:
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "error": "not_configured"}
        if not camera_entity_id:
            return {"result": "camera_entity_id is required.", "error": "missing_entity_id"}
        rest_base = normalize_ha_base_url(self.ha_url)
        url = get_camera_snapshot_url(rest_base, camera_entity_id)
        logger.debug("[%s] get_camera_snapshot_url(%s) -> %s", self.name, camera_entity_id, url)
        return {
            "result": (
                f"Snapshot URL for {camera_entity_id}: {url}\n"
                "Requires header Authorization: Bearer <HA_TOKEN> to fetch."
            ),
            "data": {"entity_id": camera_entity_id, "snapshot_url": url},
        }

    async def _get_history(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Deterministic agent-to-agent path: fetch entity history and return it as CSV.

        No LLM is involved — used when another agent sends a structured
        ``operation: "get_history"`` task instead of a natural-language request.
        """
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "error": "not_configured"}

        entity_ids = payload.get("entity_ids") or payload.get("entity_id") or []
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]
        if not entity_ids:
            return {"result": "entity_ids is required.", "error": "missing_entity_ids"}

        start_time = payload.get("start_time") or payload.get("start")
        end_time = payload.get("end_time") or payload.get("end")

        try:
            history = await get_entity_history(
                self.ha_url,
                self.ha_token,
                entity_ids,
                start_time=start_time,
                end_time=end_time,
            )
        except Exception as exc:
            return {"result": f"Entity history fetch failed: {exc}", "error": str(exc)}

        if "error" in history:
            return {
                "result": f"Entity history fetch failed: {history['error']}",
                "error": history["error"],
            }

        csv_str = history_to_csv(history)
        return {
            "result": f"Fetched history for {len(entity_ids)} entit{'y' if len(entity_ids) == 1 else 'ies'}.",
            "data": history,
            "csv": csv_str,
            "format": "csv",
        }

    async def _handle_other_request(self, text: str) -> dict[str, Any]:
        if not self.ha_url or not self.ha_token:
            return {
                "task": text,
                "result": "HA_URL or HA_TOKEN not configured.",
                "error": "HA_URL or HA_TOKEN not configured.",
            }
        if self.llm is None:
            return {
                "task": text,
                "result": "No LLM provider configured.",
                "error": "No LLM provider configured.",
            }

        now_iso = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
        user_content = f"[Current datetime: {now_iso}]\n{text}"
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_content}]
        tool_cache: dict[str, str] = {}
        snapshots_taken: list[dict[str, Any]] = []
        tools = [
            HA_OTHER_TOOL,
            HA_CAMERA_LIST_TOOL,
            HA_CAMERA_SNAPSHOT_TOOL,
            HA_CAMERA_STREAM_TOOL,
            HA_HISTORY_TOOL,
        ]

        for _round in range(self._other_tool_max_rounds):
            try:
                completion = await self.llm.complete_with_tools(
                    messages=messages,
                    tools=tools,
                    system=HA_OTHER_PROMPT,
                    max_tokens=1200,
                )
            except Exception as exc:
                logger.warning("[%s] Other HA tool loop failed: %s", self.name, exc)
                return {
                    "task": text,
                    "result": f"Home Assistant tool request failed: {exc}",
                    "error": str(exc),
                }

            self._accumulate_usage(getattr(completion, "usage", {}))
            tool_calls = list(getattr(completion, "tool_calls", []) or [])
            if not tool_calls:
                content = str(getattr(completion, "content", "") or "").strip()
                result_text = content or "I could not answer that Home Assistant request."
                for snap in snapshots_taken:
                    b64 = snap.get("image_base64", "")
                    ct = snap.get("content_type", "image/jpeg")
                    eid = snap.get("entity_id", "snapshot")
                    if b64:
                        result_text += f"\n\n![{eid}](data:{ct};base64,{b64})"
                return {"task": text, "result": result_text}

            assistant_message = getattr(completion, "assistant_message", None)
            if assistant_message:
                messages.append(assistant_message)

            for call in tool_calls:
                tool_name = getattr(call, "name", "")
                tool_call_id = getattr(call, "id", "") or tool_name
                is_error = False
                if tool_name == "get_simplified_ha_data":
                    if tool_name not in tool_cache:
                        try:
                            data = await get_simplified_ha_data(self.ha_url, self.ha_token)
                            tool_cache[tool_name] = json.dumps(data, default=str)
                        except Exception as exc:
                            tool_cache[tool_name] = f"Home Assistant data fetch failed: {exc}"
                            is_error = True
                    result_text = tool_cache[tool_name]
                elif tool_name == "list_camera_entities":
                    if tool_name not in tool_cache:
                        try:
                            cameras = await get_camera_entities(self.ha_url, self.ha_token)
                            tool_cache[tool_name] = json.dumps(cameras, default=str)
                        except Exception as exc:
                            tool_cache[tool_name] = f"Camera list failed: {exc}"
                            is_error = True
                    result_text = tool_cache[tool_name]
                elif tool_name == "get_camera_snapshot":
                    args = getattr(call, "arguments", {}) or {}
                    entity_id = str(args.get("camera_entity_id", "")).strip()
                    try:
                        rest_base = normalize_ha_base_url(self.ha_url)
                        snapshot = await get_camera_snapshot(rest_base, self.ha_token, entity_id)
                        if "error" in snapshot:
                            is_error = True
                            result_text = json.dumps(
                                {k: v for k, v in snapshot.items() if k != "image_base64"},
                                default=str,
                            )
                        else:
                            snapshots_taken.append(snapshot)
                            result_text = json.dumps(
                                {
                                    "entity_id": entity_id,
                                    "content_type": snapshot.get("content_type"),
                                },
                                default=str,
                            )
                    except Exception as exc:
                        result_text = f"Snapshot failed: {exc}"
                        is_error = True
                elif tool_name == "get_camera_stream_url":
                    args = getattr(call, "arguments", {}) or {}
                    entity_id = str(args.get("camera_entity_id", "")).strip()
                    try:
                        stream_data = await get_camera_stream_urls(
                            self.ha_url, self.ha_token, entity_id
                        )
                        result_text = json.dumps(stream_data, default=str)
                    except Exception as exc:
                        result_text = f"Stream URL fetch failed: {exc}"
                        is_error = True
                elif tool_name == "get_entity_history":
                    args = getattr(call, "arguments", {}) or {}
                    eids = args.get("entity_ids") or []
                    start = to_utc(args["start_time"]) if args.get("start_time") else None
                    end = to_utc(args["end_time"]) if args.get("end_time") else None
                    try:
                        history = await get_entity_history(
                            self.ha_url,
                            self.ha_token,
                            eids,
                            start_time=start,
                            end_time=end,
                        )
                        if "error" in history:
                            is_error = True
                        else:
                            history = localise_history_timestamps(history)
                        result_text = json.dumps(history, default=str)
                    except Exception as exc:
                        result_text = f"Entity history fetch failed: {exc}"
                        is_error = True
                else:
                    result_text = f"Unsupported tool: {tool_name}"
                    is_error = True
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "name": tool_name,
                        "content": result_text,
                        "is_error": is_error,
                    }
                )

        return {
            "task": text,
            "result": (
                "I could not complete that Home Assistant request within "
                f"{self._other_tool_max_rounds} tool rounds."
            ),
            "error": "tool_round_limit",
        }

    # ── Device discovery ─────────────────────────────────────────────────────

    async def _get_devices(self) -> dict[str, Any]:
        now = time.time()
        cached = self._device_cache.get("data")
        if (
            cached is not None
            and now - float(self._device_cache.get("timestamp", 0.0)) < self._device_cache_ttl
        ):
            return cached

        if not self.ha_url or not self.ha_token:
            data: dict[str, Any] = {
                "connected": False,
                "data": {},
                "reason": "HOME_ASSISTANT_URL or HOME_ASSISTANT_TOKEN is not configured",
            }
            self._device_cache = {"timestamp": now, "data": data}
            return data

        try:
            ha_data = await get_simplified_ha_data(self.ha_url, self.ha_token)
            if not isinstance(ha_data, dict):
                logger.warning(
                    "[%s] get_simplified_ha_data returned unexpected type %s",
                    self.name,
                    type(ha_data),
                )
                ha_data = {}
            data = {"connected": True, "data": ha_data, "reason": ""}
            self._device_cache = {"timestamp": now, "data": data}
        except Exception as exc:
            data = {
                "connected": False,
                "data": {},
                "reason": f"Could not query Home Assistant devices: {exc}",
            }
            self._device_cache = {"timestamp": now, "data": data}
            return data
        else:
            return data

    async def _fetch_registry_items(self, fetcher: Any) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch HA registry data with common config and error handling."""
        if not self.ha_url or not self.ha_token:
            return [], "HA_URL or HA_TOKEN not configured."
        try:
            items = await fetcher(self.ha_url, self.ha_token)
            if not isinstance(items, list):
                items = []
        except Exception as exc:
            logger.warning("[%s] Could not fetch Home Assistant registry data: %s", self.name, exc)
            return [], f"Could not fetch data from Home Assistant: {exc}"
        else:
            return items, None

    async def _list_areas(self) -> dict[str, Any]:
        areas, error = await self._fetch_registry_items(get_areas)
        if error:
            return {"result": error, "areas": []}
        if not areas:
            return {"result": "No areas found in Home Assistant.", "areas": []}

        area_rows = [
            {
                "area_id": str(a.get("area_id", "")),
                "name": str(a.get("name") or "(unnamed)"),
            }
            for a in areas
            if isinstance(a, dict)
        ]
        lines = [f"Found {len(area_rows)} area(s) in Home Assistant:"]
        for idx, row in enumerate(area_rows, 1):
            lines.append(f"{idx}. {row['name']} ({row['area_id']})")
        return {"result": "\n".join(lines), "areas": area_rows}

    async def _list_devices(self) -> dict[str, Any]:
        devices, error = await self._fetch_registry_items(get_devices)
        if error:
            return {"result": error, "devices": []}
        if not devices:
            return {"result": "No devices found in Home Assistant.", "devices": []}

        device_rows = [
            {
                "device_id": str(d.get("id", "")),
                "name": str(d.get("name_by_user") or d.get("name") or "(unnamed)"),
                "manufacturer": str(d.get("manufacturer") or ""),
                "model": str(d.get("model") or ""),
            }
            for d in devices
            if isinstance(d, dict)
        ]
        lines = [f"Found {len(device_rows)} device(s) in Home Assistant:"]
        for idx, row in enumerate(device_rows, 1):
            details = " ".join(p for p in (row["manufacturer"], row["model"]) if p).strip()
            if details:
                lines.append(f"{idx}. {row['name']} ({details})")
            else:
                lines.append(f"{idx}. {row['name']}")
        return {"result": "\n".join(lines), "devices": device_rows}

    async def _list_entities(self) -> dict[str, Any]:
        entities, error = await self._fetch_registry_items(get_entities)
        if error:
            return {"result": error, "entities": []}
        if not entities:
            return {"result": "No entities found in Home Assistant.", "entities": []}

        entity_rows = [
            {
                "entity_id": str(e.get("entity_id", "")),
                "name": str(e.get("name") or e.get("original_name") or "(unnamed)"),
                "platform": str(e.get("platform") or ""),
            }
            for e in entities
            if isinstance(e, dict) and e.get("disabled_by") is None
        ]
        lines = [f"Found {len(entity_rows)} entities in Home Assistant:"]
        for idx, row in enumerate(entity_rows, 1):
            if row["platform"]:
                lines.append(f"{idx}. {row['entity_id']} ({row['platform']})")
            else:
                lines.append(f"{idx}. {row['entity_id']}")
        return {"result": "\n".join(lines), "entities": entity_rows}

    # ── Hardware selection ────────────────────────────────────────────────────
    # NOTE: _select_hardware, _format_hardware_result, and _extract_entity_ids_from_hardware
    # are currently unused — the create_automation flow is temporarily disabled in _process.

    async def _select_hardware(self, text: str, devices: dict[str, Any]) -> dict[str, Any]:
        """LLM-backed hardware selection. Returns a formatted hardware result dict."""
        if self.llm is None:
            return self._format_hardware_result(
                text, devices, [], False, "No LLM provider configured."
            )

        dev_list = devices.get("data", {}).get("devices", []) or []
        payload = {
            "user_request": text,
            "device_discovery": {
                "connected": bool(devices.get("connected")),
                "reason": devices.get("reason", ""),
                "domains": sorted(devices.get("domains", set()) or set()),
                "devices": dev_list,
            },
        }

        user_msg = {"role": "user", "content": json.dumps(payload)}
        try:
            response, usage = await self.llm.complete(
                messages=[user_msg], system=HARDWARE_SELECTION_PROMPT
            )
            self._accumulate_usage(usage)
            data = self._json_object(response)

            selected: list[dict[str, Any]] = data.get("hardware") or []
            if not isinstance(selected, list):
                selected = []
            can_fulfill = bool(data.get("can_fulfill"))
            fallback_text = str(data.get("result", "")).strip()

            # Self-correction: can_fulfill=true but empty hardware list
            if can_fulfill and not selected:
                correction = {
                    "role": "user",
                    "content": (
                        "Your previous JSON is invalid: can_fulfill=true but hardware is empty. "
                        "Return corrected JSON only. Either provide at least one hardware item "
                        "or set can_fulfill=false."
                    ),
                }
                retry, usage = await self.llm.complete(
                    messages=[user_msg, {"role": "assistant", "content": response}, correction],
                    system=HARDWARE_SELECTION_PROMPT,
                )
                self._accumulate_usage(usage)
                retry_data = json.loads(self._strip_fences(retry))
                if isinstance(retry_data, dict):
                    selected = retry_data.get("hardware") or []
                    if not isinstance(selected, list):
                        selected = []
                    can_fulfill = bool(retry_data.get("can_fulfill"))
                    fallback_text = str(retry_data.get("result", "")).strip()

            if can_fulfill and not selected:
                can_fulfill = False
                fallback_text = "LLM response was inconsistent (can_fulfill=true with empty hardware). Please retry."

            return self._format_hardware_result(text, devices, selected, can_fulfill, fallback_text)

        except Exception as exc:
            logger.exception("[%s] Hardware selection failed", self.name)
            return self._format_hardware_result(
                text, devices, [], False, f"Hardware selection error: {exc}"
            )

    async def _recommend_hardware(self, text: str, devices: dict[str, Any]) -> dict[str, Any]:
        """Entry point for pure hardware-recommendation requests."""
        connected = bool(devices.get("connected"))
        available_entities = self._available_entity_ids(devices)

        if not connected:
            reason = str(devices.get("reason", "Device discovery unavailable.")).strip()
            return self._format_available_hardware_result(
                text,
                devices,
                [],
                [],
                False,
                reason or "Device discovery unavailable.",
            )

        if self.llm is None:
            return self._format_available_hardware_result(
                text,
                devices,
                [],
                [],
                False,
                "No LLM provider configured.",
            )

        payload = {
            "user_request": text,
            "device_discovery": {
                "connected": connected,
                "reason": devices.get("reason", ""),
                "devices": devices.get("data", {}).get("devices", []) or [],
                "entities": devices.get("data", {}).get("entities", []) or [],
                "floors": devices.get("data", {}).get("floors", []) or [],
                "areas": devices.get("data", {}).get("areas", []) or [],
            },
        }
        user_msg = {"role": "user", "content": json.dumps(payload)}

        try:
            response, usage = await self.llm.complete(
                messages=[user_msg],
                system=HARDWARE_RECOMMENDATION_PROMPT,
            )
            logger.info("[%s] Received hardware recommendation response from LLM.", self.name)
            self._accumulate_usage(usage)
            data = self._json_object(response)

            primary = self._normalize_available_hardware_items(
                data.get("primary_hardware") or [],
                available_entities,
            )
            alternatives = self._normalize_available_hardware_items(
                data.get("alternatives") or [],
                available_entities,
            )
            alternatives = self._filter_hardware_alternatives(primary, alternatives)
            can_fulfill = bool(data.get("can_fulfill"))
            fallback_text = str(data.get("result", "")).strip()

            if can_fulfill and not primary:
                correction = {
                    "role": "user",
                    "content": (
                        "Your previous JSON is invalid: can_fulfill=true but primary_hardware is empty or not grounded in discovered entities. "
                        "Return corrected JSON only. Either provide at least one valid primary_hardware item with discovered entity_ids or set can_fulfill=false."
                    ),
                }
                retry, usage = await self.llm.complete(
                    messages=[user_msg, {"role": "assistant", "content": response}, correction],
                    system=HARDWARE_RECOMMENDATION_PROMPT,
                )
                self._accumulate_usage(usage)
                retry_data = json.loads(self._strip_fences(retry))
                if isinstance(retry_data, dict):
                    primary = self._normalize_available_hardware_items(
                        retry_data.get("primary_hardware") or [],
                        available_entities,
                    )
                    alternatives = self._normalize_available_hardware_items(
                        retry_data.get("alternatives") or [],
                        available_entities,
                    )
                    alternatives = self._filter_hardware_alternatives(primary, alternatives)
                    can_fulfill = bool(retry_data.get("can_fulfill"))
                    fallback_text = str(retry_data.get("result", "")).strip()

            if can_fulfill and not primary:
                can_fulfill = False
                fallback_text = (
                    fallback_text
                    or "No grounded hardware recommendations could be verified from the discovered entities."
                )

            return self._format_available_hardware_result(
                text,
                devices,
                primary,
                alternatives,
                can_fulfill,
                fallback_text,
            )

        except Exception as exc:
            logger.exception("[%s] Hardware recommendation failed", self.name)
            return self._format_available_hardware_result(
                text,
                devices,
                [],
                [],
                False,
                f"Hardware recommendation error: {exc}",
            )

    def _format_available_hardware_result(
        self,
        text: str,
        devices: dict[str, Any],
        primary_hardware: list[dict[str, Any]],
        alternatives: list[dict[str, Any]],
        can_fulfill: bool,
        fallback_text: str = "",
    ) -> dict[str, Any]:
        connected = bool(devices.get("connected"))
        has_primary = bool(primary_hardware)

        lines = [
            f"Can be done with existing hardware: {'yes' if can_fulfill and has_primary else 'no'}."
        ]
        if has_primary:
            lines.append("Primary hardware:")
            lines.extend(self._hardware_summary_lines(primary_hardware))
            if alternatives:
                lines.append("Alternatives:")
                lines.extend(self._hardware_summary_lines(alternatives))
            if can_fulfill:
                lines.append(
                    "Recommendations are grounded only in currently discovered Home Assistant entities."
                )
            elif fallback_text:
                lines.append(fallback_text)
            else:
                lines.append(
                    "The selected hardware covers only part of the request based on currently discovered Home Assistant entities."
                )
        else:
            lines.append(
                fallback_text
                or (
                    "No combination of the currently discovered hardware can satisfy this request."
                    if connected
                    else "Device discovery unavailable."
                )
            )
            if alternatives:
                lines.append("Other related available hardware:")
                lines.extend(self._hardware_summary_lines(alternatives))

        return {
            "can_fulfill": bool(can_fulfill and has_primary),
            "task": text,
            "request": text,
            "hardware": primary_hardware,
            "primary_hardware": primary_hardware,
            "alternatives": alternatives,
            "based_on_available_hardware": connected,
            "result": "\n".join(lines),
            "device_discovery": {"connected": connected, "reason": devices.get("reason", "")},
        }

    def _format_hardware_result(
        self,
        text: str,
        devices: dict[str, Any],
        hardware: list[dict[str, Any]],
        can_fulfill: bool,
        fallback_text: str = "",
    ) -> dict[str, Any]:
        connected = bool(devices.get("connected"))

        if not can_fulfill or not hardware:
            cannot = fallback_text or (
                "I found Home Assistant devices, but none are relevant to this automation request."
                if connected
                else "HOME_ASSISTANT_URL or HA_TOKEN not configured; cannot discover devices."
            )
            return {
                "can_fulfill": False,
                "task": text,
                "request": text,
                "hardware": [],
                "result": cannot,
                "device_discovery": {"connected": connected, "reason": devices.get("reason", "")},
            }

        lines = ["Best hardware for this automation:"]
        for rec in hardware:
            line = f"- {rec.get('hardware', '?')} ({rec.get('protocol', 'N/A')}) — {rec.get('why', '')}"
            entities_list = rec.get("required_entities") or []
            if connected and isinstance(entities_list, list) and entities_list:
                shown = [str(e) for e in entities_list[:3]]
                line += f"  Available: {', '.join(shown)}"
            lines.append(line)

        if connected:
            lines.append("Based on currently discovered Home Assistant entities.")
        else:
            lines.append(f"Device discovery unavailable: {devices.get('reason', 'N/A')}.")

        return {
            "can_fulfill": True,
            "task": text,
            "request": text,
            "hardware": hardware,
            "result": "\n".join(lines),
            "device_discovery": {"connected": connected, "reason": devices.get("reason", "")},
        }

    # ── Automation creation ───────────────────────────────────────────────────

    async def _create_automation(
        self,
        text: str,
        entities: list[str],
        hardware: list[dict[str, Any]],
    ) -> dict[str, Any]:
        try:
            generated = await self._generate_automation(text, entities, hardware)
            if not generated.get("can_create"):
                return {
                    "can_create": False,
                    "inserted": False,
                    "result": generated.get("result", "Could not create automation."),
                    "automation": {},
                }

            automation = generated["automation"]
            insert_result = await self._insert_automation(automation)
            if not insert_result.get("inserted"):
                return {
                    "can_create": True,
                    "inserted": False,
                    "result": (
                        f"Automation plan created but failed to insert into Home Assistant: "
                        f"{insert_result.get('error', 'unknown error')}"
                    ),
                    "automation": automation,
                }

            return {
                "can_create": True,
                "inserted": True,
                "result": f"Automation '{automation.get('name', 'Generated automation')}' created in Home Assistant.",
                "automation": automation,
                "home_assistant": insert_result.get("response"),
            }

        except Exception as exc:
            logger.exception("[%s] Automation creation failed", self.name)
            return {
                "can_create": False,
                "inserted": False,
                "result": f"Failed to create automation: {exc}",
                "automation": {},
            }

    async def _generate_automation(
        self,
        text: str,
        entities: list[str],
        hardware: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.llm is None:
            return {"can_create": False, "result": "No LLM provider configured.", "automation": {}}

        payload = {
            "user_request": text,
            "selected_entities": entities,
            "hardware_context": hardware,
        }
        response, usage = await self.llm.complete(
            messages=[{"role": "user", "content": json.dumps(payload)}],
            system=AUTOMATION_CREATION_PROMPT,
        )
        self._accumulate_usage(usage)
        data = self._json_object(response)

        can_create = bool(data.get("can_create"))
        automation = data.get("automation") or {}
        result_text = str(data.get("result", "")).strip()

        if not can_create:
            return {
                "can_create": False,
                "result": result_text or "Not enough information to safely create an automation.",
                "automation": {},
            }

        if not isinstance(automation, dict):
            raise NotAnObjectError.automation()

        error = self._validate_automation(automation)
        if error:
            raise ValueError(error)

        return {
            "can_create": True,
            "result": result_text or "Automation ready.",
            "automation": {
                "name": automation.get("name", "Generated automation"),
                "description": automation.get("description", "Generated by home-assistant-agent"),
                "trigger": automation.get("trigger", []),
                "condition": automation.get("condition", []),
                "action": automation.get("action", []),
                "mode": automation.get("mode", "single"),
            },
        }

    async def _insert_automation(self, automation: dict[str, Any]) -> dict[str, Any]:
        if not self.ha_url or not self.ha_token:
            return {"inserted": False, "error": "HA_URL or HA_TOKEN not configured"}
        try:
            response = await create_automation_via_rest(self.ha_url, self.ha_token, automation)
        except Exception as exc:
            return {"inserted": False, "error": str(exc)}
        else:
            return {"inserted": True, "response": response}

    # ── Automation listing ────────────────────────────────────────────────────

    async def _get_automations_brief(self) -> list[dict[str, Any]]:
        """Return a brief list (id, name, description) with caching."""
        now = time.time()
        cached = self._automation_cache.get("data")
        if (
            cached is not None
            and now - float(self._automation_cache.get("timestamp", 0.0))
            < self._automation_cache_ttl
        ):
            return cached

        if not self.ha_url or not self.ha_token:
            self._automation_cache = {"timestamp": now, "data": []}
            return []

        try:
            full = await get_automations(self.ha_url, self.ha_token)
            brief = [
                {
                    "id": a.get("id", "") or a.get("automation_id", ""),
                    "name": a.get("alias", "") or a.get("name", ""),
                    "description": a.get("description", ""),
                }
                for a in (full or [])
                if isinstance(a, dict)
            ]
            self._automation_cache = {"timestamp": now, "data": brief}
        except Exception as exc:
            logger.warning("[%s] Could not fetch automations: %s", self.name, exc)
            self._automation_cache = {"timestamp": now, "data": []}
            return []
        else:
            return brief

    def _list_automations(self, automations: list[dict[str, Any]]) -> dict[str, Any]:
        if not automations:
            suffix = " (or Home Assistant is not configured)." if not self.ha_url else "."
            return {"result": f"No automations found in Home Assistant{suffix}", "automations": []}

        lines = [f"Found {len(automations)} automation(s) in Home Assistant:"]
        for i, a in enumerate(automations, 1):
            name = a.get("name") or "(unnamed)"
            desc = a.get("description") or ""
            line = f"{i}. {name}"
            if desc:
                line += f" — {desc}"
            lines.append(line)

        return {"result": "\n".join(lines), "automations": automations}

    # ── Automation deletion ───────────────────────────────────────────────────

    async def _delete_automation(
        self,
        text: str,
        automations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not automations:
            return {"result": "No automations found in Home Assistant to delete.", "deleted": False}
        if self.llm is None:
            return {"result": "No LLM provider configured.", "deleted": False}

        payload = {"user_request": text, "automations": automations}
        try:
            response, usage = await self.llm.complete(
                messages=[{"role": "user", "content": json.dumps(payload)}],
                system=HA_DELETE_CONFIRM_PROMPT,
            )
            self._accumulate_usage(usage)
            data = json.loads(self._strip_fences(response))
        except Exception as exc:
            return {"result": f"Could not identify automation to delete: {exc}", "deleted": False}

        if not isinstance(data, dict):
            return {"result": "Could not identify which automation to delete.", "deleted": False}
        if not data.get("found"):
            return {
                "result": str(data.get("result", "Could not identify which automation to delete.")),
                "deleted": False,
            }

        automation_id = str(data.get("automation_id", "")).strip()

        if not automation_id:
            return {"result": "Could not determine automation ID to delete.", "deleted": False}
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "deleted": False}
        listed = _listed_name(automation_id, automations)
        if listed is None:
            return {"result": str(AutomationEditError.not_listed()), "deleted": False}
        # The listed name, so the reply cannot name one automation and mean another.
        automation_name = listed or str(data.get("automation_name") or automation_id).strip()

        # Read before it goes: Home Assistant keeps no copy of a deleted one.
        removed = await self._get_automation_config(automation_id, automation_name)
        try:
            success = await delete_automation(self.ha_url, self.ha_token, automation_id)
            if success:
                self._automation_cache = {"timestamp": 0.0, "data": None}  # invalidate
                return {
                    "result": f"Automation '{automation_name}' deleted successfully."
                    + _how_to_restore(removed),
                    "deleted": True,
                    "automation_id": automation_id,
                    "automation_name": automation_name,
                    "automation": removed,
                }
        except Exception as exc:
            return {"result": f"Error deleting automation: {exc}", "deleted": False}
        else:
            return {
                "result": f"Failed to delete automation '{automation_name}'. Home Assistant returned an error.",
                "deleted": False,
            }

    # ── Switching an automation on or off ─────────────────────────────────────

    async def _switch_automation(
        self, text: str, automations: list[dict[str, Any]], *, enabled: bool
    ) -> dict[str, Any]:
        """Enable or disable the automation ``text`` names, which stays in Home Assistant."""
        verb = "enable" if enabled else "disable"
        if not automations:
            return {"result": f"No automations found in Home Assistant to {verb}."}
        if self.llm is None:
            return {"result": "No LLM provider configured."}
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured."}
        try:
            automation_id, name = await self._identify_automation(text, automations)
        except AutomationEditError as exc:
            return {"result": str(exc)}
        try:
            found = await set_automation_enabled(
                self.ha_url, self.ha_token, automation_id, enabled=enabled
            )
        except Exception as exc:
            return {"result": f"Could not {verb} automation '{name}': {exc}"}
        if not found:
            return {"result": str(AutomationEditError.not_listed())}
        kept = "" if enabled else " It is still in Home Assistant, and can be enabled again."
        return {
            "result": f"Automation '{name}' {verb}d.{kept}",
            "enabled": enabled,
            "automation_id": automation_id,
            "automation_name": name,
        }

    # ── Automation editing ────────────────────────────────────────────────────

    async def _identify_automation(
        self,
        text: str,
        automations: list[dict[str, Any]],
    ) -> tuple[str, str]:
        """Identify which automation the user wants to edit based on their request and the list of automations."""
        ident_payload = {"user_request": text, "automations": automations}
        llm = self.llm
        if llm is None:
            return "", "No LLM provider is configured, so the automation cannot be identified."
        try:
            ident_response, usage = await llm.complete(
                messages=[{"role": "user", "content": json.dumps(ident_payload)}],
                system=HA_IDENTIFY_AUTOMATION_PROMPT,
            )
            self._accumulate_usage(usage)
            ident_data = json.loads(self._strip_fences(ident_response))
        except Exception as exc:
            raise AutomationEditError.unidentified(exc) from exc

        if not isinstance(ident_data, dict):
            raise AutomationEditError.which()
        if not ident_data.get("found"):
            raise AutomationEditError(
                str(ident_data.get("result", "Could not identify which automation to edit."))
            )

        automation_id = str(ident_data.get("automation_id", "")).strip()

        if not automation_id:
            raise AutomationEditError.no_id()
        listed = _listed_name(automation_id, automations)
        if listed is None:
            raise AutomationEditError.not_listed()

        return automation_id, listed or str(
            ident_data.get("automation_name") or automation_id
        ).strip()

    async def _get_automation_config(
        self, automation_id: str, automation_name: str
    ) -> dict[str, Any]:
        """Fetch the full automation config for a given automation ID."""
        try:
            full_list = await get_automations(self.ha_url, self.ha_token)
            match = next(
                (
                    a
                    for a in (full_list or [])
                    if isinstance(a, dict)
                    and (a.get("id") == automation_id or a.get("alias") == automation_name)
                ),
                None,
            )
            if isinstance(match, dict):
                return match
        except Exception as exc:
            logger.warning("[%s] Could not fetch full automation config: %s", self.name, exc)
            return {}
        else:
            return {}

    async def _generate_modified_automation_config(
        self,
        text: str,
        existing_config: dict[str, Any],
        entity_ids: list[str],
    ) -> dict[str, Any]:
        """Generate the updated automation config from the user's edit request."""
        edit_payload = {
            "user_request": text,
            "existing_automation": existing_config,
            "available_entities": entity_ids[:100],
        }
        llm = self.llm
        if llm is None:
            return {"error": "No LLM provider is configured, so the edit cannot be generated."}
        try:
            edit_response, usage = await llm.complete(
                messages=[{"role": "user", "content": json.dumps(edit_payload)}],
                system=HA_EDIT_AUTOMATION_PROMPT,
            )
            self._accumulate_usage(usage)
            edit_data = json.loads(self._strip_fences(edit_response))
        except Exception as exc:
            raise AutomationEditError.not_generated(exc) from exc

        if not isinstance(edit_data, dict):
            raise AutomationEditError.invalid_config()
        if not edit_data.get("can_edit"):
            raise AutomationEditError(str(edit_data.get("result", "Automation cannot be edited.")))
        updated_automation = edit_data.get("automation") or {}
        if not isinstance(updated_automation, dict):
            raise AutomationEditError.config_not_an_object()
        return updated_automation

    async def _edit_automation(
        self,
        text: str,
        automations: list[dict[str, Any]],
        devices: dict[str, Any],
    ) -> dict[str, Any]:
        if not automations:
            return {"result": "No automations found in Home Assistant to edit.", "edited": False}
        if self.llm is None:
            return {"result": "No LLM provider configured.", "edited": False}
        if not self.ha_url or not self.ha_token:
            return {"result": "HA_URL or HA_TOKEN not configured.", "edited": False}

        # Step 1 — identify which automation the user wants to edit
        try:
            automation_id, automation_name = await self._identify_automation(text, automations)
        except AutomationEditError as exc:
            return {"result": str(exc), "edited": False}

        # Fetch the full automation config for context
        existing_config: dict[str, Any] = {"id": automation_id, "alias": automation_name}
        fetched_config = await self._get_automation_config(automation_id, automation_name)
        if fetched_config:
            existing_config = fetched_config
        else:
            logger.warning(
                "[%s] Could not fetch full automation config for automation_id: %s, automation_name: %s",
                self.name,
                automation_id,
                automation_name,
            )

        # Build flat entity list for context (cap to avoid huge prompts)
        entity_ids = self._entity_ids_from_devices(devices)

        # Step 2 — LLM generates the updated automation
        try:
            updated_automation = await self._generate_modified_automation_config(
                text, existing_config, entity_ids
            )
        except AutomationEditError as exc:
            logger.warning("[%s] Could not generate updated automation: %s", self.name, exc)
            return {"result": str(exc), "edited": False}

        error = self._validate_automation(updated_automation)
        if error:
            return {"result": f"Updated automation is invalid: {error}", "edited": False}

        try:
            await update_automation(self.ha_url, self.ha_token, automation_id, updated_automation)
            self._automation_cache = {"timestamp": 0.0, "data": None}  # invalidate
        except Exception as exc:
            return {"result": f"Error updating automation: {exc}", "edited": False}
        else:
            return {
                "result": f"Automation '{automation_name}' updated successfully.",
                "edited": True,
                "automation_id": automation_id,
                "automation_name": automation_name,
                "automation": updated_automation,
            }

    # ── Static helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _entity_ids_from_devices(devices: dict[str, Any]) -> list[str]:
        return [
            e.get("entity_id")
            for e in devices.get("data", {}).get("entities", []) or []
            if e.get("entity_id")
        ]

    @staticmethod
    def _extract_payload(payload: Any) -> tuple[str, list[str], list[dict[str, Any]]]:
        if isinstance(payload, dict):
            text = str(payload.get("text") or payload.get("task") or "").strip()
            entities = payload.get("entities") or []
            hardware = payload.get("hardware") or []
            if not isinstance(entities, list):
                entities = []
            if not isinstance(hardware, list):
                hardware = []
            entities = [str(e).strip() for e in entities if str(e).strip()]
            return text, entities, hardware
        return str(payload), [], []

    @staticmethod
    def _extract_task_id(payload: Any, fallback: str) -> str:
        if isinstance(payload, dict) and isinstance(payload.get("task"), str):
            return payload["task"]
        return fallback

    def _json_object(self, response: str) -> dict[str, Any]:
        """The model's reply as the JSON object every prompt here asks it for.

        TypeError when it parses to anything else. Each caller catches Exception
        and reports its step as failed, so the type only names what went wrong.
        """
        data = json.loads(self._strip_fences(response))
        if not isinstance(data, dict):
            raise NotAnObjectError.reply()
        return data

    @staticmethod
    def _strip_fences(text: str) -> str:
        """Remove markdown code fences from an LLM response.

        LLMs often wrap JSON output in triple-backtick fences (e.g. ```json ... ```).
        This strips the opening fence and optional language tag as well as the closing
        fence, returning only the inner content. If no fences are present the text is
        returned unchanged (after stripping surrounding whitespace).
        """
        cleaned = (text or "").strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```[a-zA-Z]*", "", cleaned).strip()
            cleaned = re.sub(r"```$", "", cleaned).strip()
        return cleaned

    @staticmethod
    def _validate_automation(automation: dict[str, Any]) -> str | None:
        if not isinstance(automation.get("name"), str) or not automation["name"].strip():
            return "automation.name is required"
        if not isinstance(automation.get("trigger"), list) or not automation["trigger"]:
            return "automation.trigger must be a non-empty list"
        if not isinstance(automation.get("action"), list) or not automation["action"]:
            return "automation.action must be a non-empty list"
        if not isinstance(automation.get("condition", []), list):
            return "automation.condition must be a list"
        if (
            not isinstance(automation.get("mode", "single"), str)
            or not automation.get("mode", "single").strip()
        ):
            return "automation.mode must be a non-empty string"
        return None

    @staticmethod
    def _available_entity_ids(devices: dict[str, Any]) -> set[str]:
        """Extract the flat set of all entity IDs from a device-discovery result.

        Walks ``devices["data"]["entities"]`` and collects every non-empty
        ``entity_id`` string. The resulting set is used as the ground-truth
        allowlist when normalizing LLM hardware recommendations, so that any
        entity ID the LLM invented but that is not present here gets discarded.
        """
        available: set[str] = set()
        for entity in devices.get("data", {}).get("entities", []) or []:
            if not isinstance(entity, dict):
                continue
            entity_id = str(entity.get("entity_id", "")).strip()
            if entity_id:
                available.add(entity_id)
        return available

    @staticmethod
    def _normalize_available_hardware_items(
        items: list[dict[str, Any]],
        available_entities: set[str],
    ) -> list[dict[str, Any]]:
        """Validate and sanitize raw LLM hardware items against discovered HA entities.

        For each item returned by the LLM:
        - Keeps only ``required_entities`` that exist in ``available_entities``,
          discarding hallucinated entity IDs.
        - Drops the item entirely if no valid entities remain after filtering.
        - Derives ``required_domains`` from entity ID prefixes when the LLM omitted them.
        - Drops items that still lack a hardware name or resolvable domain.
        - Deduplicates by ``(hardware_name, entity_ids)`` to prevent repeated entries.
        - Normalises the output shape to a consistent set of fields.

        The result is a clean, grounded list where every recommendation is backed
        by real, currently-discovered Home Assistant entities.
        """
        normalized: list[dict[str, Any]] = []
        seen: set[tuple[str, tuple[str, ...]]] = set()

        for item in items:
            if not isinstance(item, dict):
                continue

            entity_ids: list[str] = []
            for entity_id in item.get("required_entities", []) or []:
                normalized_entity = str(entity_id).strip()
                if (
                    normalized_entity
                    and normalized_entity in available_entities
                    and normalized_entity not in entity_ids
                ):
                    entity_ids.append(normalized_entity)

            if not entity_ids:
                continue

            hardware_name = str(item.get("hardware", "")).strip()
            why = str(item.get("why", "")).strip()
            protocol = str(item.get("protocol", "")).strip() or "N/A"
            required_domains = [
                str(domain).strip()
                for domain in item.get("required_domains", []) or []
                if str(domain).strip()
            ]
            if not required_domains:
                required_domains = sorted(
                    {entity_id.split(".", 1)[0] for entity_id in entity_ids if "." in entity_id}
                )

            if not hardware_name or not required_domains:
                continue

            identity = (hardware_name.lower(), tuple(entity_ids))
            if identity in seen:
                continue
            seen.add(identity)
            normalized.append(
                {
                    "hardware": hardware_name,
                    "why": why,
                    "protocol": protocol,
                    "required_domains": required_domains,
                    "required_entities": entity_ids,
                    **(
                        {"alternative_to": str(item.get("alternative_to", "")).strip()}
                        if str(item.get("alternative_to", "")).strip()
                        else {}
                    ),
                }
            )

        return normalized

    @staticmethod
    def _filter_hardware_alternatives(
        primary_hardware: list[dict[str, Any]],
        alternatives: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Remove alternatives that are not genuine substitutes for primary hardware.

        An alternative survives only if all four conditions hold:
        - It has at least one ``required_entity``.
        - Its ``alternative_to`` field is non-empty and matches an entity ID that
          appears in ``primary_hardware`` — linking it to a specific primary item.
        - None of its own ``required_entities`` overlap with the primary entity set,
          preventing the LLM from re-listing a primary item as its own alternative.
        - Its ``(hardware_name, entity_ids)`` identity has not been seen before,
          removing duplicates.

        The result is a deduplicated list of alternatives that each offer a distinct,
        non-overlapping swap for one of the recommended primary hardware items.
        """
        primary_entities = {
            str(entity_id).strip()
            for item in primary_hardware
            if isinstance(item, dict)
            for entity_id in item.get("required_entities", []) or []
            if str(entity_id).strip()
        }
        filtered: list[dict[str, Any]] = []
        seen: set[tuple[str, tuple[str, ...]]] = set()

        for item in alternatives:
            if not isinstance(item, dict):
                continue
            alternative_to = str(item.get("alternative_to", "")).strip()
            entity_ids = [
                str(entity_id).strip()
                for entity_id in item.get("required_entities", []) or []
                if str(entity_id).strip()
            ]
            if (
                not entity_ids
                or not alternative_to
                or alternative_to not in primary_entities
                or any(entity_id in primary_entities for entity_id in entity_ids)
            ):
                continue
            identity = (str(item.get("hardware", "")).strip().lower(), tuple(entity_ids))
            if identity in seen:
                continue
            seen.add(identity)
            filtered.append(item)

        return filtered

    @staticmethod
    def _hardware_summary_lines(items: list[dict[str, Any]]) -> list[str]:
        lines: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            entities = [
                str(entity_id)
                for entity_id in item.get("required_entities", []) or []
                if str(entity_id)
            ]
            line = f"- {item.get('hardware', '?')} ({item.get('protocol', 'N/A')})"
            alternative_to = str(item.get("alternative_to", "")).strip()
            if alternative_to:
                line += f" [alternative to {alternative_to}]"
            why = str(item.get("why", "")).strip()
            if why:
                line += f" — {why}"
            if entities:
                line += f" Available: {', '.join(entities[:3])}"
            lines.append(line)
        return lines

    @staticmethod
    def _extract_entity_ids_from_hardware(hardware_result: dict[str, Any]) -> list[str]:
        seen: set[str] = set()
        entities: list[str] = []
        for item in hardware_result.get("hardware", []) or []:
            if not isinstance(item, dict):
                continue
            for eid in item.get("required_entities", []) or []:
                normalized = str(eid).strip()
                if normalized and normalized not in seen:
                    seen.add(normalized)
                    entities.append(normalized)
        return entities

    @staticmethod
    def _extract_entity_ids(text: str) -> list[str]:
        seen: set[str] = set()
        entity_ids: list[str] = []
        for match in re.finditer(r"\b[a-z_][a-z0-9_]*\.[a-z0-9_]+\b", text.lower()):
            entity_id = match.group(0)
            if entity_id not in seen:
                seen.add(entity_id)
                entity_ids.append(entity_id)
        return entity_ids
