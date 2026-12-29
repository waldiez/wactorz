# SPDX-License-Identifier: Apache-2.0
import asyncio
import json
import logging
import re
import shutil
import time
from collections.abc import Iterator
from typing import Any, ClassVar

from wactorz.config import CONFIG

from ..core.actor import Actor, Message, MessageType
from ..core.integrations.home_assistant.ha_helper import (
    compact_devices_for_prompt,
    fetch_devices_entities_with_location,
    normalize_ha_ws_url,
)
from ..core.integrations.home_assistant.ha_web_socket_client import HAWebSocketClient
from ..core.topics import agent_topic
from .home_assistant_actuator_agent import ActuatorAction
from .llm_agent import LLMProvider, accumulate_global_cost

logger: logging.Logger = logging.getLogger(__name__)

# Import-time marker: appears once at startup so it is unambiguous which
# version of this module the running process loaded.
logger.info("one_off_actuator_agent loaded — resolver guard v2 active")

_COLOR_RGB = {
    "cyan": [0, 255, 255],
    "blue": [0, 0, 255],
    "yellow": [255, 255, 0],
    "orange": [255, 165, 0],
    "pink": [255, 105, 180],
    "red": [255, 0, 0],
    "green": [0, 255, 0],
    "purple": [128, 0, 128],
    "white": [255, 255, 255],
}
_COLOR_SERVICE_KEYS = {
    "rgb_color",
    "hs_color",
    "xy_color",
    "rgbw_color",
    "rgbww_color",
    "color_name",
}
_COLOR_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}
# When a generic "the light" has to be resolved to ONE bulb, prefer the room's
# main/overhead light over an accent/strip. These are tiebreak hints only — an
# explicit name the user said still wins via the token-overlap score.
_PRIMARY_LIGHT_HINTS = ("main", "ceiling", "overhead", "primary", "central")
_ACCENT_LIGHT_HINTS = (
    "strip",
    "accent",
    "ambient",
    "bias",
    "backlight",
    "undercabinet",
    "under cabinet",
    "nightlight",
    "night light",
)

# Home Assistant domains an untrusted caller (Discord/Telegram/WhatsApp) may
# actuate. Deliberately an allow-list: `domain`/`service` come out of the LLM's
# JSON and are executed verbatim, so a deny-list would have to enumerate every
# escape. `shell_command` and `python_script` run arbitrary code on the HA host;
# `script`/`automation` run whatever the user wired into them, which can include
# both; `hassio`/`homeassistant` can stop or restart the stack. None of those
# belong on a social channel — they stay available on the dashboard.
SOCIAL_ACTUATE_DOMAINS = frozenset(
    {
        "light",
        "switch",
        "fan",
        "cover",
        "climate",
        "media_player",
        "vacuum",
        "humidifier",
        "water_heater",
        "input_boolean",
        "scene",
    }
)

#: The words an ordinary light command is made of. The shortcut that answers one
#: without the model acts only when every other word names the light, so a word
#: left out of here costs a model call, and one wrongly put in could cost a wrong
#: device: "is" and "not" stay out, or a question or a "don't" would switch it.
_LIGHT_COMMAND_WORDS = frozenset(
    {
        "turn",
        "switch",
        "shut",
        "then",
        "make",
        "set",
        "put",
        "change",
        "give",
        "want",
        "like",
        "need",
        "please",
        "now",
        "hey",
        "just",
        "can",
        "could",
        "would",
        "will",
        "you",
        "i",
        "we",
        "me",
        "to",
        "of",
        "in",
        "at",
        "for",
        "with",
        "and",
        "a",
        "an",
        "the",
        "my",
        "our",
        "your",
        "this",
        "that",
        "it",
        "on",
        "off",
        "light",
        "lights",
        "color",
        "colour",
        "all",
        "every",
        "each",
        "both",
        "brightness",
        "bright",
        "brighter",
        "brightly",
        "brightest",
        "dim",
        "dimmer",
        "max",
        "maximum",
        "full",
        "lower",
        "raise",
        "increase",
        "decrease",
        "reduce",
        "up",
        "down",
        "little",
        "slightly",
        "bit",
        "some",
        "normal",
        "regular",
        "default",
        *_COLOR_RGB,
    }
)

#: What makes a request one about a light. "Lower" or "turn up" alone does not:
#: blinds, heating and a television are lowered and turned up as well.
_LIGHT_WORD = re.compile(r"\b(lights?|brightness|dim|dimmer|brighter)\b")

#: "Switch" as a thing rather than the verb: another device than the light.
_A_SWITCH = re.compile(r"\b(the|a|my|our|your|that|this|lights?)\s+switch\b")


#: What a light is called when it is not called by its name.
_LIGHT_NOUNS = frozenset({"light", "lights", "lamp", "lamps", "bulb", "bulbs"})


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("_", " "))


#: What separates one command, or one of the lights it lists, from the next.
_BETWEEN_COMMANDS = re.compile(r"\b(?:and|then|but)\b|[,;.]")

#: Words that say what is to become of a light. A colour is one as well.
_OUTCOME_WORDS = frozenset(
    {
        "on",
        "off",
        "up",
        "down",
        "bright",
        "brighter",
        "brightest",
        "dim",
        "dimmer",
        "lower",
        "raise",
        "increase",
        "decrease",
        "reduce",
        "normal",
        "regular",
        "default",
    }
)


def _has_outcome(words: list[str]) -> bool:
    """Whether ``words`` say what is to happen, and are not only part of a list of lights."""
    return any(
        word in _OUTCOME_WORDS
        or word.isdigit()
        or (word in _COLOR_RGB and following not in _LIGHT_NOUNS)
        for word, following in zip(words, [*words[1:], ""], strict=True)
    )


def _commands(request: str) -> list[list[str]]:
    """The commands in ``request``, each as its words.

    "The shelf red and the lamp blue" is two. "The shelf and the lamp blue" is
    one, as the shelf is given nothing of its own; so is "turn on the lamp and
    make it blue", whose second half names no other light.
    """
    commands: list[list[str]] = []
    unfinished: list[str] = []
    for part in _BETWEEN_COMMANDS.split(request):
        words = unfinished + _words(part)
        unfinished = []
        if not words:
            continue
        if commands and not set(words) - _LIGHT_COMMAND_WORDS:
            commands[-1] += words
        elif _has_outcome(words):
            commands.append(words)
        else:
            unfinished = words
    if unfinished and commands:
        commands[-1] += unfinished
    elif unfinished:
        commands.append(unfinished)
    return commands


def _command_for(haystack: str, commands: list[list[str]]) -> list[str] | None:
    """The one of ``commands`` that is for the light going by ``haystack``; None if unclear.

    The one with most of its names, or else the one that names no light.
    """
    if len(commands) == 1:
        return commands[0]
    name = set(haystack.split())
    shared = [len((set(words) - _LIGHT_COMMAND_WORDS) & name) for words in commands]
    if any(shared):
        best = [words for words, n in zip(commands, shared, strict=True) if n == max(shared)]
    else:
        best = [words for words in commands if not set(words) - _LIGHT_COMMAND_WORDS]
    return best[0] if len(best) == 1 else None


def _rgb_asked_of(haystack: str, words: list[str]) -> list[int] | None:
    """The colour ``words`` ask of the light going by ``haystack``, if they ask for one.

    In "the red light" the word is that light's name if it is called red, and
    the colour to give it otherwise; in "the lamp red" it is always the colour.
    """
    name = set(haystack.split())
    asked = {
        word
        for word, following in zip(words, [*words[1:], ""], strict=True)
        if word in _COLOR_RGB
        and not (word in name and (following in name or following in _LIGHT_NOUNS))
    }
    return next((list(rgb) for color, rgb in _COLOR_RGB.items() if color in asked), None)


def _has_color(action: ActuatorAction) -> bool:
    return any(key in _COLOR_SERVICE_KEYS for key in action.service_data or {})


def _drop_color(action: ActuatorAction) -> None:
    action.service_data = {
        key: value
        for key, value in (action.service_data or {}).items()
        if key not in _COLOR_SERVICE_KEYS
    }


_RESOLVER_PROMPT = """You are a Home Assistant service-call resolver.

Your task:
- Convert the user's natural-language device control request into one or more Home Assistant service calls.
- Use only entities that exist in the provided Home Assistant device discovery payload.
- Return strict JSON only: an array of action objects.

Action schema:
[
  {
    "domain": "light",
    "service": "turn_on",
    "entity_id": "light.living_room_lamp",
    "service_data": {"brightness_pct": 50}
  }
]

Worked examples:

Request: "dim the living room lamp to 50%" with light.living_room_lamp in the payload:
[
  {
    "domain": "light",
    "service": "turn_on",
    "entity_id": "light.living_room_lamp",
    "service_data": {"brightness_pct": 50}
  }
]

Request: "turn off the TV" with media_player.living_room_tv in the payload:
[
  {
    "domain": "media_player",
    "service": "turn_off",
    "entity_id": "media_player.living_room_tv"
  }
]

Request: "turn off the TV" when NO tv/media_player entity exists in the payload
(only lights, switches, etc.):
[]

Rules:
- Return an array, never an object.
- ``user_request`` is the only command to execute. ``conversation_context`` is
  reference context only; never repeat or execute an older request from it.
- Use the most specific matching entity_id available.
- The chosen entity MUST be the device the user named. NEVER substitute a
  different device: if the user says "TV" and no TV-like entity exists in the
  payload, return [] — do NOT act on a light, switch, or any other device
  instead. Acting on the wrong device is far worse than doing nothing.
- Return ONLY actions for the devices the user asked about in THIS request.
  Do NOT add extra actions for other devices the user did not mention.
  The worked examples above illustrate the output FORMAT only — never copy
  their actions into your answer.
- If the request is ambiguous or no device matches, return [].
- For multiple commands in one request, return multiple actions.
- Only include service_data keys that are needed.
- Common examples:
  - turn on/off light or switch -> light.turn_on / light.turn_off or switch.turn_on / switch.turn_off
  - set a light color -> light.turn_on with service_data containing rgb_color
  - set heating/thermostat temperature -> climate.set_temperature with {"temperature": number}
  - lock/unlock door -> lock.lock / lock.unlock
  - open/close cover/blinds -> cover.open_cover / cover.close_cover
  - brightness percent -> use {"brightness_pct": number}
- Color requests:
  - For "blue", use {"rgb_color": [0, 0, 255]}.
  - For "pink", use {"rgb_color": [255, 105, 180]}.
  - For "red", use {"rgb_color": [255, 0, 0]}; "green" -> [0, 255, 0]; "purple" -> [128, 0, 128]; "white" -> [255, 255, 255].
  - If the user says just "my light" / "the light" and a color is requested, prefer a color-capable light entity over a color-temperature-only light. Color-capable entities usually have state attributes such as supported_color_modes containing hs, rgb, rgbw, rgbww, or xy, or current color_mode hs/rgb/xy.
  - Do not send color service_data to a light that only supports color_temp.
- Do not invent entity IDs.
- Do not return markdown or explanation.
"""


# ── Post-resolution guard ────────────────────────────────────────────────────
# Small local models sometimes ignore the resolver rules: they substitute a
# device the user never named, or append "bonus" actions copied from the
# prompt's worked examples. Wrong actuation is strictly worse than none, so
# every resolved action is checked against the request before execution.

# Words that name a *kind* of device rather than a specific one. They justify
# an action in the mapped domain but cannot single out one entity.
_DEVICE_WORD_DOMAINS = {
    "light": "light",
    "lights": "light",
    "lamp": "light",
    "lamps": "light",
    "bulb": "light",
    "bulbs": "light",
    "brightness": "light",
    "dim": "light",
    "tv": "media_player",
    "television": "media_player",
    "telly": "media_player",
    "speaker": "media_player",
    "speakers": "media_player",
    "music": "media_player",
    "volume": "media_player",
    "radio": "media_player",
    "thermostat": "climate",
    "heating": "climate",
    "heater": "climate",
    "temperature": "climate",
    "degrees": "climate",
    "warmer": "climate",
    "cooler": "climate",
    "ac": "climate",
    "aircon": "climate",
    "lock": "lock",
    "locks": "lock",
    "unlock": "lock",
    "blinds": "cover",
    "curtain": "cover",
    "curtains": "cover",
    "cover": "cover",
    "covers": "cover",
    "shutter": "cover",
    "shutters": "cover",
    "garage": "cover",
    "switch": "switch",
    "plug": "switch",
    "socket": "switch",
    "outlet": "switch",
    "kettle": "switch",
    "fan": "fan",
    "fans": "fan",
    "vacuum": "vacuum",
    "hoover": "vacuum",
    "camera": "camera",
    "cameras": "camera",
}

_REQUEST_STOPWORDS = {
    "the",
    "a",
    "an",
    "my",
    "our",
    "your",
    "and",
    "or",
    "to",
    "in",
    "at",
    "of",
    "for",
    "on",
    "off",
    "turn",
    "set",
    "put",
    "make",
    "please",
    "now",
    "then",
    "it",
    "is",
    "with",
    "all",
    "some",
    "me",
    "can",
    "you",
    "could",
    "open",
    "close",
    "start",
    "stop",
}


def _request_tokens(request: str) -> tuple[set[str], set[str]]:
    """Split a request into (specific_tokens, domain_hints).

    Specific tokens are words that could name a particular device ("hue",
    "office", "samsung"); domain hints are the domains implied by generic
    device words ("lights" → light). Colors, digits, and stopwords carry no
    device information and are excluded.
    """
    tokens: set[str] = set()
    for raw in request.lower().replace("_", " ").replace("-", " ").split():
        tok = raw.strip(".,!?()[]{}'\":;%")
        if len(tok) < 2 or tok.isdigit() or tok in _REQUEST_STOPWORDS or tok in _COLOR_RGB:
            continue
        tokens.add(tok)
    hints = {_DEVICE_WORD_DOMAINS[t] for t in tokens if t in _DEVICE_WORD_DOMAINS}
    specific = {t for t in tokens if t not in _DEVICE_WORD_DOMAINS}
    return specific, hints


def _entity_haystacks(devices: Any) -> dict[str, str]:
    """entity_id → searchable text (id suffix + names + area), lowercased."""
    haystacks: dict[str, str] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            entity_id = str(node.get("entity_id") or "")
            if entity_id:
                attrs = node.get("attributes")
                if not isinstance(attrs, dict):
                    attrs = {}
                state = node.get("state")
                # Bound once: looked up twice, the check and the value were
                # two separate calls, so nothing tied them together.
                nested = state.get("attributes") if isinstance(state, dict) else None
                state_attrs = nested if isinstance(nested, dict) else {}
                parts = [
                    entity_id.split(".", 1)[-1],
                    node.get("name"),
                    node.get("friendly_name"),
                    attrs.get("friendly_name"),
                    state_attrs.get("friendly_name"),
                    node.get("area"),
                    node.get("location"),
                ]
                text = " ".join(str(p) for p in parts if p)
                haystacks[entity_id] = (
                    haystacks.get(entity_id, "")
                    + " "
                    + text.lower().replace("_", " ").replace("-", " ")
                )
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(devices)
    return haystacks


def _unnamed_allowance(request: str) -> dict[str, int | None]:
    """How many devices of each domain a command of its own asks for without naming one.

    "Turn on the light and make the bedroom lamp blue" asks for one light
    besides the lamp. None is any number, for a plural. A single command asks
    for nothing besides what it names.
    """
    allowance: dict[str, int | None] = {}
    commands = _commands(request.lower())
    for words in commands if len(commands) > 1 else []:
        specific, hints = _request_tokens(" ".join(words))
        if not specific:
            several = bool({"all", "every", "each", "both", "lights", "lamps"} & set(words))
            allowance.update(dict.fromkeys(hints, None if several else 1))
    return allowance


def _within(allowance: dict[str, int | None], action: ActuatorAction, taken: set[str]) -> bool:
    """Whether ``allowance`` has room for this device beside those ``taken``, and take it."""
    if action.domain not in allowance:
        return False
    limit = allowance[action.domain]
    if limit is not None and len(taken | {action.entity_id}) > limit:
        return False
    taken.add(action.entity_id)
    return True


def filter_unrequested_actions(
    request: str,
    actions: list[ActuatorAction],
    devices: Any,
) -> tuple[list[ActuatorAction], list[ActuatorAction]]:
    """Split resolved actions into (kept, dropped) based on the request.

    An action is kept when its entity matches a specific token of the request
    (e.g. "hue" → light.philips_hue_lct015), or when its domain is implied by a
    generic device word ("lights" → light) and no other action already matched
    that domain specifically, or a command of its own asks for one unnamed (see
    ``_unnamed_allowance``). Everything else — actions on devices the user
    never mentioned — is dropped.

    If nothing survives: return ([], actions) when the request clearly named
    a device kind or a specific device that none of the actions touch (the
    substitution case), else pass everything through unchanged — a request
    with no recognizable device reference cannot be adjudicated here.
    """
    if not actions:
        return [], []
    # Routing appends the discovered entity list to the request text before
    # spawning the actuator. Only the user's own words may vouch for an action
    # — tokenizing the injected list would make every entity "mentioned" and
    # let any action through.
    request = request.split("[AVAILABLE HA ENTITIES", 1)[0]
    specific, hints = _request_tokens(request)
    haystacks = _entity_haystacks(devices)

    def entity_match(action: ActuatorAction) -> bool:
        suffix = action.entity_id.split(".", 1)[-1].replace("_", " ").replace("-", " ").lower()
        hay = f"{haystacks.get(action.entity_id, '')} {suffix}"
        return any(tok in hay or tok.rstrip("s") in hay for tok in specific)

    matched_ids = {id(a) for a in actions if entity_match(a)}
    matched_domains = {a.domain for a in actions if id(a) in matched_ids}

    kept: list[ActuatorAction] = []
    dropped: list[ActuatorAction] = []
    allowance = _unnamed_allowance(request)
    unnamed: dict[str, set[str]] = {}
    for action in actions:
        if (
            id(action) in matched_ids
            or (action.domain in hints and action.domain not in matched_domains)
            or _within(allowance, action, unnamed.setdefault(action.domain, set()))
        ):
            kept.append(action)
        else:
            dropped.append(action)

    if kept:
        return kept, dropped
    # Nothing survived. Veto everything only when the request named a device
    # (kind or specific) that none of the actions correspond to.
    if hints or specific:
        return [], actions
    return actions, []


class OneOffActuatorAgent(Actor):
    """Ephemeral actor that resolves and executes one-shot HA service calls."""

    AVATAR_KIND: ClassVar[str] = "ha-actuator"

    DESCRIPTION = "Ephemeral Home Assistant actuator for one-shot natural-language device control"
    CAPABILITIES: ClassVar[list[str]] = [
        "home_automation",
        "ha_actuation",
        "device_control",
        "one_shot_actuation",
    ]

    def __init__(
        self,
        request: str,
        llm_provider: LLMProvider | None,
        task_id: str,
        reply_to_id: str,
        conversation_context: list[dict[str, Any]] | None = None,
        allowed_domains: frozenset[str] | set[str] | None = None,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("name", f"one-off-actuator-{task_id[-8:]}")
        super().__init__(**kwargs)
        self.request = request
        self.conversation_context: list[dict[str, Any]] = list(conversation_context or [])[-4:]
        self.llm = llm_provider
        self.task_id = task_id
        self.reply_to_id = reply_to_id
        # None = trusted caller (dashboard/CLI), every domain allowed. A set
        # restricts execution to those domains; see SOCIAL_ACTUATE_DOMAINS.
        self.allowed_domains: frozenset[str] | None = (
            frozenset(allowed_domains) if allowed_domains is not None else None
        )
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_cost_usd: float = 0.0
        self._last_period_cost_usd = 0.0
        #: Lights asked for a colour that they cannot show, to be named in the reply.
        self._cannot_color: list[str] = []

    def _current_task_description(self) -> str:
        return self.request[:60] if self.request else "one-shot actuation"

    async def on_start(self) -> None:
        """Publish the manifest and carry out the one request the agent was spawned with, in the
        background.
        """
        await self.publish_manifest(
            description=self.DESCRIPTION,
            capabilities=self.CAPABILITIES,
            input_schema={
                "request": "str — natural-language Home Assistant device control request",
                "task_id": "str — correlation id for the parent future",
                "reply_to_id": "str — actor id that should receive the RESULT message",
            },
            output_schema={
                "result": "str — human-readable summary of executed Home Assistant service calls",
                "_task_id": "str — correlation id echoed back to the parent actor",
            },
        )
        self.run_detached(self._run(), name="actuation")

    async def handle_message(self, msg: Message) -> None:
        """Ignore every message: the agent's one request came with its spawn."""
        if msg.type == MessageType.TASK:
            return

    async def _run(self) -> None:
        try:
            result = await self._execute_request()
            self.metrics.tasks_completed += 1
            await self._mqtt_publish(
                agent_topic(self.actor_id, "metrics"),
                self._build_metrics(),
            )
            await self._send_result(result)
        except Exception as exc:
            self.metrics.tasks_failed += 1
            await self._mqtt_publish(
                agent_topic(self.actor_id, "metrics"),
                self._build_metrics(),
            )
            logger.exception("[%s] One-shot actuation failed", self.name)
            await self._send_result(f"Actuation failed: {exc}")
        finally:
            self.run_detached(self._deferred_stop(), name="self-stop")

    async def _execute_request(self) -> str:
        if not CONFIG.ha_url or not CONFIG.ha_token:
            return (
                "Home Assistant is not configured. Set `HA_URL` and `HA_TOKEN` in your .env file."
            )
        if self.llm is None:
            return "Actuation failed: no LLM provider is available."

        devices = await fetch_devices_entities_with_location(
            CONFIG.ha_url,
            CONFIG.ha_token,
            include_states=True,
        )
        actions = await self._resolve_actions(devices)
        colorless = ", ".join(dict.fromkeys(self._cannot_color))
        if not actions:
            if colorless:
                return f"Nothing was changed: {colorless} can't show that colour."
            return "I couldn't identify a matching device for that request."

        result = await self._execute_actions(actions)
        return (
            f"{result} Left alone, as it can't show that colour: {colorless}."
            if colorless
            else result
        )

    async def _resolve_actions(self, devices: list[dict[str, Any]]) -> list[ActuatorAction]:
        common = self._resolve_simple_light_actions(devices)
        if common is not None:
            return common
        # Send the model only the fields it can act on. The dashboard payload is
        # ~3x larger, and the bulk of it (unique_id, platform, icons, feature
        # bitmasks) is never mentioned by the resolver prompt. Post-processing
        # below still reads the FULL payload, so colour repair keeps working.
        prompt_input = {
            "user_request": self.request,
            "conversation_context": self.conversation_context,
            "devices": compact_devices_for_prompt(devices),
        }
        llm = self.llm
        if llm is None:
            # _execute_request checks before calling, but that guard does not
            # carry into here; no provider means no actions to take.
            return []
        raw, usage = await asyncio.wait_for(
            llm.complete(
                messages=[{"role": "user", "content": json.dumps(prompt_input)}],
                system=_RESOLVER_PROMPT,
                max_tokens=1200,
            ),
            timeout=120.0,
        )
        self._accumulate_usage(usage)
        try:
            parsed = self._parse_actions_json(raw)
        except json.JSONDecodeError:
            # Output with no array in it at all. Letting this propagate would
            # surface a raw JSONDecodeError as the reply, which the voice path
            # then reads aloud; a no-match is the same outcome said properly.
            # Logged rather than swallowed so the bad output is still traceable.
            logger.warning(
                "[%s] Actuator resolver returned unparseable output: %r", self.name, raw[:200]
            )
            return []
        actions = [ActuatorAction.from_dict(item) for item in parsed]
        actions = self._repair_color_actions(actions, devices)
        kept, dropped = filter_unrequested_actions(self.request, actions, devices)
        # Always log the verdict — an actuation with no "Guard:" line means the
        # running process is not executing this module.
        await self._log(
            f"Guard: resolver returned {len(actions)} action(s), "
            f"kept {len(kept)}, dropped {len(dropped)}"
            + (
                " — dropped: " + ", ".join(self._format_action(a) for a in dropped)
                if dropped
                else ""
            )
        )
        return kept

    def _parse_actions_json(self, raw: str) -> list[dict[str, Any]]:
        cleaned = (raw or "").strip()
        if not cleaned:
            return []
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            cleaned = cleaned.removeprefix("json")
            cleaned = cleaned.strip()
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            # Models occasionally wrap the array in prose despite the
            # JSON-only instruction. Salvage the first [...] span rather than
            # failing the whole actuation.
            start, end = cleaned.find("["), cleaned.rfind("]")
            if start == -1 or end <= start:
                raise
            data = json.loads(cleaned[start : end + 1])
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    def _clean_request(self) -> str:
        """The user's own words, lowercased, with any injected entity-context
        block stripped.

        Main enriches the request with an ``[AVAILABLE HA ENTITIES ...]`` list
        before spawning this agent. The keyword heuristics below (colour,
        brightness, plurality) must read the user's actual phrasing, not entity
        names in that block — otherwise a ``Living Room Lights`` entity makes a
        singular "turn the light red" look plural, or a ``Red Lamp`` entity
        looks like a colour request.
        """
        text = self.request or ""
        idx = text.find("\n\n[AVAILABLE HA ENTITIES")
        if idx != -1:
            text = text[:idx]
        text = re.sub(r"\bman light\b", "main light", text, flags=re.IGNORECASE)
        return text.lower()

    def _resolve_simple_light_actions(
        self,
        devices: list[dict[str, Any]],
    ) -> list[ActuatorAction] | None:
        """Resolve an ordinary light command without the model; None leaves it to the model.

        Only a request understood to its last word is answered here. A word that
        is neither part of a light command nor a name of the light chosen means
        something else was asked for as well, or instead.
        """
        request = self._clean_request()
        if not _LIGHT_WORD.search(request) or _A_SWITCH.search(request):
            return None
        if len(_commands(request)) > 1:
            return None
        step = self._requested_brightness_step_pct()
        brightest = self._requests_max_brightness()
        normal = self._requests_normal_light()
        rgb = [255, 255, 255] if normal else self._requested_rgb()
        changes = step is not None or brightest or normal or rgb is not None

        words = _words(re.sub(r"\b100\s*(%|percent)", "", request) if brightest else request)
        if "off" in words:
            # A colour with "off" is part of a name, and an "on" is a second command.
            if "on" in words or changes:
                return None
            service = "turn_off"
        elif "on" in words or changes:
            service = "turn_on"
        else:
            return None

        entity_ids = self._lights_meant(devices, words, in_color=rgb is not None and not normal)
        if not entity_ids:
            return None

        service_data: dict[str, Any] = {}
        if step is not None:
            service_data["brightness_step_pct"] = step
        elif brightest or normal:
            service_data["brightness_pct"] = 100
        return [
            ActuatorAction(
                domain="light",
                service=service,
                entity_id=entity_id,
                service_data={"rgb_color": rgb, **service_data}
                if rgb is not None and self._entity_id_supports_color(entity_id, devices)
                else dict(service_data),
            )
            for entity_id in entity_ids
        ]

    def _lights_meant(
        self, devices: list[dict[str, Any]], words: list[str], *, in_color: bool
    ) -> list[str]:
        """The lights a command is for: those carrying each word that is not part of the command.

        Several for a plural, else the one that fits best; none when that leaves
        a choice, which is the model's to make.
        """
        lights = self._lights_by_id(devices)
        named = {word for word in words if word not in _LIGHT_COMMAND_WORDS}
        several = self._request_targets_multiple_lights()
        if any(
            color in words and color in haystack.split()
            for color in _COLOR_RGB
            for haystack in lights.values()
        ):
            # A light called "red lamp": the word may be its name or the colour.
            return []
        if not named and not in_color and not several:
            recent = self._recent_context_light(set(lights))
            if recent:
                return [recent]
        meant = self._lights_named(lights, named)
        if "both" in words and len(meant) != 2:
            return []
        if in_color:
            colorless = [i for i in meant if not self._entity_id_supports_color(i, devices)]
            meant = {i: haystack for i, haystack in meant.items() if i not in colorless}
            if several and meant:
                self._cannot_color.extend(sorted(colorless))
        if several:
            return sorted(meant)
        ranked = sorted(
            (
                (self._primary_light_preference(haystack), entity_id)
                for entity_id, haystack in meant.items()
            ),
            reverse=True,
        )
        if not ranked or (len(ranked) > 1 and ranked[0][0] == ranked[1][0]):
            return []
        return [ranked[0][1]]

    @staticmethod
    def _lights_named(lights: dict[str, str], named: set[str]) -> dict[str, str]:
        """The lights whose id, names or room carry every word in ``named``, or its singular."""
        return {
            entity_id: haystack
            for entity_id, haystack in lights.items()
            if all(
                word in haystack.split() or word.removesuffix("s") in haystack.split()
                for word in named
            )
        }

    def _lights_by_id(self, devices: list[dict[str, Any]]) -> dict[str, str]:
        """Each light's id with the words it goes by: its id, its names and its room."""
        haystacks = _entity_haystacks(devices)
        return {
            entity_id: " ".join(_words(haystack))
            for entity_id, haystack in haystacks.items()
            if entity_id.startswith("light.")
        }

    def _requested_rgb(self) -> list[int] | None:
        text = self._clean_request()
        for color, rgb in _COLOR_RGB.items():
            # Whole-word match only: "infrared" must not count as "red",
            # "bluetooth" must not count as "blue".
            if re.search(rf"\b{color}\b", text):
                return list(rgb)
        return None

    def _requests_max_brightness(self) -> bool:
        request = self._clean_request()
        explicit = any(
            phrase in request
            for phrase in (
                "max brightness",
                "maximum brightness",
                "full brightness",
                "brightest",
                "100% brightness",
                "100 percent brightness",
            )
        )
        return explicit or bool(re.search(r"\b(bright|brighter|brightly)\b", request))

    def _requests_normal_light(self) -> bool:
        """Return whether the user wants a neutral, fully lit default state."""
        request = self._clean_request()
        return bool(
            re.search(
                r"\b(?:(?:normal|regular|default)(?:\s+(?:white\s+)?)?light|"
                r"light\s+(?:normal|regular|default))\b",
                request,
            )
        )

    def _requested_brightness_step_pct(self) -> int | None:
        """Return a conservative relative brightness change, when requested."""
        request = self._clean_request()
        down = bool(re.search(r"\b(dim|dimmer|lower|decrease|reduce|turn\s+down)\b", request))
        up = bool(re.search(r"\b(brighter|raise|increase|turn\s+up)\b", request))
        if down == up:
            return None
        small = bool(re.search(r"\b(a\s+little|little\s+bit|a\s+bit|slightly)\b", request))
        amount = 15 if small else 25
        return -amount if down else amount

    def _recent_context_light(self, available: set[str]) -> str | None:
        """Resolve generic follow-ups to the most recently controlled light."""
        for item in reversed(self.conversation_context):
            if not isinstance(item, dict):
                continue
            context = " ".join(
                str(item.get(key) or "") for key in ("response", "raw_response", "transcript")
            )
            matches = re.findall(r"\blight\.[a-z0-9_]+\b", context.lower())
            for entity_id in reversed(matches):
                if entity_id in available:
                    return entity_id
        return None

    def _repair_color_actions(
        self,
        actions: list[ActuatorAction],
        devices: list[dict[str, Any]],
    ) -> list[ActuatorAction]:
        """Give the lights the colour the request asks for, where the model left it out.

        Only a light that does colour is given one, and only when the colour word
        is not simply what the light is called.
        """
        if self._requested_rgb() is None:
            return actions

        lights = self._lights_by_id(devices)
        color_entity = self._find_color_light(devices)
        # Once the colour has its light, one that no command is clearly for was
        # not asked to take it as well.
        commands = _commands(self._clean_request())
        placed = any(
            _has_color(a)
            or _rgb_asked_of(
                lights.get(a.entity_id, ""),
                _command_for(lights.get(a.entity_id, ""), commands) or [],
            )
            for a in actions
            if a.domain == "light"
        )
        taken = {action.entity_id for action in actions}
        repaired: list[ActuatorAction] = []
        for action in actions:
            if (
                action.domain != "light"
                or action.service != "turn_on"
                or self._color_light_action(
                    action, devices, lights, color_entity, placed=placed, taken=taken
                )
            ):
                repaired.append(action)
            else:
                self._cannot_color.append(action.entity_id)

        if (
            color_entity
            and not any(action.domain == "light" for action in actions)
            and (rgb := _rgb_asked_of(lights.get(color_entity, ""), _words(self._clean_request())))
            is not None
        ):
            service_data: dict[str, Any] = {"rgb_color": rgb}
            if self._requests_max_brightness():
                service_data["brightness_pct"] = 100
            repaired.append(
                ActuatorAction(
                    domain="light",
                    service="turn_on",
                    entity_id=color_entity,
                    service_data=service_data,
                )
            )
        return self._collapse_generic_color_lights(repaired, color_entity, lights)

    def _color_light_action(
        self,
        action: ActuatorAction,
        devices: list[dict[str, Any]],
        lights: dict[str, str],
        color_entity: str | None,
        *,
        placed: bool,
        taken: set[str],
    ) -> bool:
        """Set the colour on a ``turn_on``; False if its light cannot do what was asked."""
        action.service_data = dict(action.service_data or {})
        haystack = lights.get(action.entity_id, "")
        commands = _commands(self._clean_request())
        everything = [word for words in commands for word in words]
        command = _command_for(haystack, commands)
        if _rgb_asked_of(haystack, everything) is None:
            _drop_color(action)
            return True
        if command is None and placed and not _has_color(action):
            return True
        command = command or everything
        rgb = _rgb_asked_of(haystack, command)
        if rgb is None:
            # Its own command has no colour. One the model gave it stays, unless
            # the light could not show it.
            if not self._entity_id_supports_color(action.entity_id, devices):
                _drop_color(action)
            return True
        if not self._entity_id_supports_color(action.entity_id, devices):
            if rgb != _COLOR_RGB["white"] and not self._may_move(haystack, color_entity):
                return False
            if rgb == _COLOR_RGB["white"] or color_entity is None or color_entity in taken:
                # White is what it gives anyway; and with the light meant there
                # already, this one is an extra for the guard to judge.
                _drop_color(action)
                return True
            action.entity_id = color_entity
        if not _has_color(action):
            action.service_data["rgb_color"] = rgb
        if {"bright", "brighter", "brightly", "brightest"} & set(command) or (
            len(commands) == 1 and self._requests_max_brightness()
        ):
            action.service_data.setdefault("brightness_pct", 100)
        return True

    def _may_move(self, haystack: str, color_entity: str | None) -> bool:
        """Whether a colour for a light without any may go to ``color_entity`` instead: only
        when the request is for one light and does not say which.
        """
        return (
            color_entity is not None
            and not self._request_names(haystack)
            and not self._request_targets_multiple_lights()
        )

    def _request_names(self, haystack: str) -> bool:
        """Whether the request has a word of its own for the light going by ``haystack``."""
        words = set(_words(self._clean_request())) - _LIGHT_COMMAND_WORDS - _LIGHT_NOUNS
        return bool(words & set(haystack.split()))

    def _request_targets_multiple_lights(self) -> bool:
        r"""True when the user clearly means more than one light, so a generic
        single-light collapse must NOT apply.

        Scope/plural words ("all", "every", "each", "both", plural "lights"/
        "lamps") mean keep them all; a singular "the light" / "my lamp" is
        False. ``\\b`` boundaries keep "hallway" from matching "all".
        """
        return bool(re.search(r"\b(all|every|each|both|lights|lamps)\b", self._clean_request()))

    def _collapse_generic_color_lights(
        self,
        actions: list[ActuatorAction],
        preferred_entity: str | None,
        lights: dict[str, str],
    ) -> list[ActuatorAction]:
        """Collapse a generic colour request that fanned out across several
        colour lights down to the single best one.

        The resolver is handed every entity, so "change the light colour" in a
        home with two colour-capable lights can come back as a ``turn_on`` for
        BOTH — lighting the whole room instead of the one light the user meant.
        When the request names no specific light and isn't explicitly plural
        ("all/every/both lights"), keep only the best colour light (the one the
        colour repair already prefers) and drop the rest. Non-light actions and
        explicitly-plural requests pass through untouched.
        """
        if self._request_targets_multiple_lights():
            return actions
        light_ons = [a for a in actions if a.domain == "light" and a.service == "turn_on"]
        distinct = {a.entity_id for a in light_ons}
        if len(distinct) <= 1:
            return actions
        if any(self._request_names(lights.get(entity_id, "")) for entity_id in distinct):
            return actions
        keep_id = preferred_entity if preferred_entity in distinct else min(distinct)
        collapsed: list[ActuatorAction] = []
        kept = False
        for action in actions:
            if action.domain == "light" and action.service == "turn_on":
                if action.entity_id == keep_id and not kept:
                    collapsed.append(action)
                    kept = True
                continue
            collapsed.append(action)
        return collapsed

    def _find_color_light(self, devices: list[dict[str, Any]]) -> str | None:
        request = self._clean_request()
        words = {word for word in _words(request) if word not in _LIGHT_COMMAND_WORDS}
        # A light named in the request is the one meant, whether or not it does
        # colour: another one that does is not a substitute for it.
        named = self._lights_named(self._lights_by_id(devices), words) if words else {}
        lights = [
            entity
            for entity in self._iter_entities(devices)
            if self._entity_supports_color(entity)
            and (not named or str(entity.get("entity_id")) in named)
        ]
        if not lights:
            return None

        ranked: list[tuple[int, int, str]] = []
        for entity in lights:
            entity_id = str(entity.get("entity_id") or "")
            attrs = self._entity_attrs(entity)
            haystack = " ".join(
                str(value).lower()
                for value in (
                    entity_id,
                    entity.get("name"),
                    entity.get("friendly_name"),
                    attrs.get("friendly_name"),
                    entity.get("area"),
                    entity.get("location"),
                )
                if value
            )
            score = 0
            for token in request.replace("_", " ").replace("-", " ").split():
                token = token.strip(".,!?()[]{}'\"")
                if len(token) > 2 and token in haystack:
                    score += 1
            # Tiebreak: when the user named no specific light, favour the main/
            # overhead bulb over an accent strip so "change the light to blue"
            # lands on the light they mean. Entity-id sort keeps it deterministic.
            ranked.append((score, self._primary_light_preference(haystack), entity_id))
        ranked.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return ranked[0][2] if ranked else None

    def _primary_light_preference(self, haystack: str) -> int:
        """Tiebreak score: +1 per main/overhead hint, -1 per accent/strip hint.

        Only breaks ties between equally-matching colour lights; it never
        overrides a name the user actually said (that lifts the token score).
        """
        score = 0
        for hint in _PRIMARY_LIGHT_HINTS:
            if hint in haystack:
                score += 1
        for hint in _ACCENT_LIGHT_HINTS:
            if hint in haystack:
                score -= 1
        return score

    def _entity_id_supports_color(self, entity_id: str, devices: list[dict[str, Any]]) -> bool:
        for entity in self._iter_entities(devices):
            if str(entity.get("entity_id") or "") == entity_id:
                return self._entity_supports_color(entity)
        return False

    def _iter_entities(self, node: Any) -> Iterator[dict[str, Any]]:
        if isinstance(node, dict):
            entity_id = str(node.get("entity_id") or "")
            if entity_id.startswith("light."):
                yield node
            for value in node.values():
                yield from self._iter_entities(value)
        elif isinstance(node, list):
            for item in node:
                yield from self._iter_entities(item)

    def _entity_supports_color(self, entity: dict[str, Any]) -> bool:
        attrs = self._entity_attrs(entity)
        modes = attrs.get("supported_color_modes") or []
        if isinstance(modes, str):
            modes = [modes]
        mode_set = {str(mode).lower() for mode in modes}
        color_mode = str(attrs.get("color_mode") or "").lower()
        return bool(mode_set & _COLOR_MODES) or color_mode in _COLOR_MODES

    def _entity_attrs(self, entity: dict[str, Any]) -> dict[str, Any]:
        attrs: dict[str, Any] = {}
        state = entity.get("state")
        if isinstance(state, dict) and isinstance(state.get("attributes"), dict):
            attrs.update(state["attributes"])
        for key in ("attributes", "state_attributes"):
            if isinstance(entity.get(key), dict):
                attrs.update(entity[key])
        return attrs

    def _is_allowed(self, action: ActuatorAction) -> bool:
        """Whether this caller may execute ``action``. Trusted callers pass None."""
        if self.allowed_domains is None:
            return True
        return str(action.domain or "").lower() in self.allowed_domains

    async def _execute_actions(self, actions: list[ActuatorAction]) -> str:
        ws_url = normalize_ha_ws_url(CONFIG.ha_url)
        successes: list[str] = []
        failures: list[str] = []

        # Enforced here rather than in the resolver prompt: the prompt is a
        # request, this is the gate. Blocked actions never reach call_service.
        blocked = [a for a in actions if not self._is_allowed(a)]
        actions = [a for a in actions if self._is_allowed(a)]
        for action in blocked:
            logger.warning(
                "[%s] blocked out-of-policy service call %s.%s (allowed domains: %s)",
                self.name,
                action.domain,
                action.service,
                ", ".join(sorted(self.allowed_domains or [])),
            )
        if blocked and not actions:
            names = ", ".join(sorted({str(a.domain) for a in blocked}))
            return (
                f"I can't control {names} from this channel — only everyday devices "
                "(lights, switches, climate, media, covers) are available here. "
                "Use the dashboard for anything else."
            )

        async with HAWebSocketClient(ws_url, CONFIG.ha_token) as ha:
            for action in actions:
                try:
                    await ha.call_service(
                        action.domain,
                        action.service,
                        action.entity_id,
                        **(action.service_data or {}),
                    )
                    successes.append(self._format_action(action))
                except Exception as exc:
                    failures.append(f"{self._format_action(action)} ({exc})")

        # Say what was refused, so a partly-blocked request doesn't read as if
        # everything the user asked for went through.
        note = ""
        if blocked:
            note = " Skipped (not available on this channel): " + ", ".join(
                sorted({f"{a.domain}.{a.service}" for a in blocked})
            )

        if successes and not failures:
            return f"Done: {', '.join(successes)}.{note}"
        if failures and not successes:
            return "Nothing was executed successfully: " + "; ".join(failures) + note
        return (
            "Partial success. Completed: "
            + ", ".join(successes)
            + ". Failed: "
            + "; ".join(failures)
            + note
        )

    def _format_action(self, action: ActuatorAction) -> str:
        return f"{action.domain}.{action.service} -> {action.entity_id}"

    async def _send_result(self, result: str) -> None:
        if not self.reply_to_id:
            return
        await self.send(
            self.reply_to_id,
            MessageType.RESULT,
            {"result": result, "_task_id": self.task_id},
        )

    def _accumulate_usage(self, usage: dict[str, Any]) -> None:
        if not isinstance(usage, dict):
            return
        self.total_input_tokens += usage.get("input_tokens", 0)
        self.total_output_tokens += usage.get("output_tokens", 0)
        self.total_cost_usd += usage.get("cost_usd", 0.0)
        delta = self.total_cost_usd - self._last_period_cost_usd
        if delta > 0:
            accumulate_global_cost(delta)
            self._last_period_cost_usd = self.total_cost_usd

    async def _deferred_stop(self) -> None:
        await asyncio.sleep(2.0)
        await self._log("Self-terminating.")
        await self.stop()

    async def stop(self) -> None:
        """Stop, then leave no trace: a one-shot actuator is finished however it stops.

        Whether it ends itself after its request or is stopped from outside
        first, it will not run again, so the registry entry, the retained
        manifest and the state directory all go. Each step is safe to repeat,
        since a self-stop can meet one from outside.
        """
        try:
            await super().stop()
        finally:
            if self._registry:
                await self._registry.unregister(self.actor_id)
            # After stopping, so the final status it publishes cannot be
            # mistaken for an actuator that is still here. This is what tells
            # the dashboard the card is gone; without it the entry outlives the
            # agent.
            await self.withdraw_manifest()
            self._delete_persistence_dir()

    async def _log(self, msg: str) -> None:
        logger.info("[%s] %s", self.name, msg)
        await self._mqtt_publish(
            agent_topic(self.actor_id, "logs"),
            {"type": "log", "message": msg, "timestamp": time.time()},
        )

    def _delete_persistence_dir(self) -> None:
        try:
            shutil.rmtree(self._persistence_dir, ignore_errors=False)
        except FileNotFoundError:
            return
        except Exception as exc:
            logger.warning(
                "[%s] Failed to delete persistence dir %s: %s",
                self.name,
                self._persistence_dir,
                exc,
            )

    def _build_metrics(self) -> dict[str, Any]:
        metrics = super()._build_metrics()
        metrics["input_tokens"] = self.total_input_tokens
        metrics["output_tokens"] = self.total_output_tokens
        metrics["cost_usd"] = round(self.total_cost_usd, 6)
        return metrics
