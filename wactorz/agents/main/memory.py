# SPDX-License-Identifier: Apache-2.0
"""Memory and system-prompt construction for MainActor.

Holds user-fact persistence/extraction and the dynamic system-prompt rebuild
that injects the live running-agent list and known facts on every turn.
Mixed into MainActor; assumes an LLMAgent-derived host (uses self.llm,
self.total_*_tokens, self._persist_cost, self.system_prompt) plus the Actor
base (self.persist, self.recall, self._registry).
"""

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

from ... import plugins
from ...core.artifacts import ArtifactError, ArtifactStore, summary
from ...core.paths import resolve_state_dir
from ..prompts.assemble import PromptFragment
from ..prompts.fragments import DEFAULT_FRAGMENTS
from ..prompts.main_actor_prompts import facts_extract_prompt, orchestrator_prompt

logger: logging.Logger = logging.getLogger(__name__)

#: Beside every message that has a conversation before it. A model told this in
#: the system prompt alone tends to answer as if the rule had been built.
_REFERS_BACK_NOTE = (
    "If the user asks you to create a rule (when X happens, do Y) that the message does not\n"
    "state in full, such as an earlier one again, or the same for another device, write the\n"
    "full request in a <plan> block: the earlier rule with the change they ask for. If there\n"
    "is no earlier rule, ask. A question about a rule is answered in words, with no block.\n"
)


if TYPE_CHECKING:
    from .hosts import MemoryHost

    # Typing-only base: states what the host must provide, and is
    # gone at runtime so the real MRO is exactly what it was.
    _Host = MemoryHost
else:
    _Host = object


class MemoryMixin(_Host):
    """User facts + live system-prompt assembly. Mix into an LLMAgent host."""

    #: What this agent's model requests have taken, kept by the base class's
    #: accounting and added to here.
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float

    #: The integrations the system prompt and fact extraction speak of. Every
    #: one unless the host says otherwise.
    _prompt_fragments: tuple[PromptFragment, ...] = DEFAULT_FRAGMENTS
    #: One line per model kept on main, for the prompt's STORED MODELS block.
    #: Read before each turn by `_refresh_stored_models`.
    _stored_models: tuple[str, ...] = ()

    def get_user_facts(self) -> dict[str, Any]:
        """The facts main keeps about the user, by key; empty before any is saved."""
        return self.recall("_user_facts") or {}

    def _preferred_timezone_name(self) -> str | None:
        """Main knows the user's timezone from facts — use it so the live
        date/time block matches what the scheduler actually fires against.
        """
        return self.get_user_facts().get("pref_timezone")

    def _get_running_agents_summary(self) -> str:
        """Build a short, authoritative description of currently running agents
        by reading the live registry (same source the planner uses).
        Returns empty string if registry is unavailable or only main is running.
        """
        if not self._registry:
            return ""
        skip = {"main", "monitor", "installer"}
        source = getattr(self, "_current_interface_source", lambda: "")()
        if source:
            skip.add(source)
        lines = []
        for actor in self._registry.all_actors():
            if actor.name in skip:
                continue
            # Skip transient planner instances — they're supervisors of their
            # spawned pipeline agents and not user-facing capabilities.
            if actor.name.startswith("planner-"):
                continue
            desc = (
                getattr(actor, "DESCRIPTION", None)
                or getattr(actor, "description", "")
                or (getattr(actor, "system_prompt", "") or "")[:80]
                or type(actor).__name__
            )
            # Single-line summary, trimmed
            desc = " ".join(str(desc).split())[:120]
            lines.append(f"  {actor.name} — {desc}" if desc else f"  {actor.name}")
        if not lines:
            return ""
        return "\n".join(lines)

    def _get_registered_agents_summary(self) -> str:
        """The deployment's own agents that are not running, one line each, or "".

        A registered agent that is not running is still something main can
        start on demand, the way it starts a catalogue recipe, and the only way
        to start it is the spawn config named here. Nothing is listed without a
        registry, since "not running" cannot be judged then.
        """
        if not self._registry:
            return ""
        running = {actor.name for actor in self._registry.all_actors()}
        lines = []
        for name, plugin in sorted(plugins.discover().items()):
            if name in running:
                continue
            desc = " ".join(str(plugin.description or "").split())[:120]
            line = f"  {name} — {desc}" if desc else f"  {name}"
            if plugin.target:
                spawn_config = {"name": name, "type": "module", "target": plugin.target}
                line += f"\n      spawn with: {json.dumps(spawn_config)}"
            lines.append(line)
        return "\n".join(lines)

    def _get_catalogue_recipes_summary(self) -> str:
        """The catalogue's ready-made agents that are not running, one line each, or "".

        The catalog writes a manifest for each recipe into main's manifests,
        marked spawnable and naming the catalog. Without this block the model
        sees only what runs, and reads a request to start a recipe as a request
        to write a new agent.
        """
        running = {actor.name for actor in self._registry.all_actors()} if self._registry else set()
        lines = []
        for name, manifest in sorted(self._agent_manifests.items()):
            if name in running or not (manifest.get("spawnable") and manifest.get("catalog")):
                continue
            desc = " ".join(str(manifest.get("description") or "").split())[:120]
            beta = " (beta)" if manifest.get("experimental") else ""
            lines.append(f"  {name}{beta} — {desc}" if desc else f"  {name}{beta}")
        return "\n".join(lines)

    def _prefix_with_live_context(self, user_text: str) -> str:
        """Wrap the user's message with a `[CURRENT SYSTEM STATE]` block so the LLM
        sees the live agent list INSIDE the user message — not just the system
        prompt.

        Why both? Models weight in-message content more heavily than system prompts
        for "what is true right now" questions. Having the same list in both places
        is belt-and-braces: the system prompt sets the rule ("trust this list"),
        the per-message prefix supplies fresh evidence the rule applies to.

        The prefix is wrapped in clear delimiters so it's visually obvious to the
        model that it's context, not the user's actual question.
        """
        source = getattr(self, "_current_interface_source", lambda: "")()
        live_names = []
        if self._registry:
            skip = {"main", "monitor", "installer"}
            if source:
                skip.add(source)
            for actor in self._registry.all_actors():
                if actor.name in skip:
                    continue
                if actor.name.startswith("planner-"):
                    continue
                live_names.append(actor.name)
        live_names.sort()
        interface_note = ""
        if source:
            context = getattr(self, "_current_interface_context", dict)()
            capabilities = context.get("capabilities") or {}
            display_name = context.get("display_name") or source
            if context.get("kind") == "embodied_robot" and capabilities:
                rendered = ", ".join(
                    f"{command}({', '.join(options)})" for command, options in capabilities.items()
                )
                example_command, example_options = next(iter(capabilities.items()))
                example = (
                    f'<interface_action>{{"cmd":"{example_command}",'
                    f'"name":"{example_options[0]}"}}</interface_action>'
                )
                # Anything specific to one robot — its name, how speech
                # recognition tends to mangle it — belongs to that agent, not
                # here. It travels as `prompt_note` on the interface context and
                # is sanitized before it reaches this string.
                note = context.get("prompt_note") or ""
                interface_note = (
                    f"[EMBODIED INTERFACE: the user is speaking to the physical robot "
                    f"{display_name} through {source}. You are its conversational brain: "
                    "speak naturally in first person and never claim that you have no body. "
                    f"Supported interface actions: {rendered}. For a requested supported "
                    "action, include one exact block such as "
                    f"{example}. "
                    "The interface executes validated blocks and removes them from speech/chat. "
                    "Address the user by name only when a clear current naming statement or "
                    "durable USER FACTS provides it. Keep ordinary voice replies to one or two "
                    "short, natural sentences; do not recite capability menus unless the user "
                    f"asks for one. {note}"
                    f"Do not delegate back to {source}; return interface actions instead.]\n"
                )
            else:
                interface_note = (
                    f"[INTERFACE ROUTING: request arrived through {source}. "
                    f"Treat {source} only as the response transport; never delegate back to it.]\n"
                )

        # Beside the message for the reason the agent list is. Only with a
        # conversation to refer to: without one there is no rule to write out.
        refers_back = _REFERS_BACK_NOTE if self._conversation_history else ""
        if live_names:
            ctx = (
                "[CURRENT SYSTEM STATE — auto-injected, NOT from the user]\n"
                f"Currently running agents (live, just queried): {', '.join(live_names)}\n"
                "If the user asks what agents exist or are running, answer using EXACTLY\n"
                "this list. Do not add agents from your memory of earlier turns.\n"
                f"{refers_back}{interface_note}"
                "[END SYSTEM STATE]\n\n"
            )
        else:
            ctx = (
                "[CURRENT SYSTEM STATE — auto-injected, NOT from the user]\n"
                "Currently running agents (live, just queried): NONE\n"
                "No user-spawned agents exist right now. If the user asks what's running,\n"
                "say so plainly. Do not invent agents from earlier in the conversation.\n"
                f"{refers_back}{interface_note}"
                "[END SYSTEM STATE]\n\n"
            )
        return ctx + user_text

    def _rebuild_system_prompt(self) -> None:
        """Reconstruct the system prompt from ORCHESTRATOR_PROMPT plus dynamic blocks:
          1. Currently running agents (live registry — authoritative, refreshed each call)
          2. Known user facts (persisted)

        This is the single source of truth for the system prompt. It MUST be called
        before every LLM turn so main never answers from a stale view of the world.
        Both blocks are appended in a fixed order so the prompt is deterministic.

        IMPORTANT: ORCHESTRATOR_PROMPT references agent.capabilities() — that's
        documentation aimed at spawned DynamicAgents which have an _AgentAPI.
        Main itself has NO such method. Without an explicit override, the LLM
        reads the documentation, "calls" the function (it can't), and confabulates
        the result based on conversation history. We prepend an OVERRIDE block that
        tells main directly: the running-agents list below IS the result of that
        lookup, do not pretend to call anything.
        """
        # ── Override block for main specifically ──
        override = (
            "== MAIN-SPECIFIC OVERRIDE (read this FIRST) ==\n"
            "You are 'main'. You are NOT a DynamicAgent. You do NOT have an `agent` object.\n"
            "You CANNOT call agent.capabilities(), agent.send_to(), agent.topics(), "
            "agent.subscribe(), agent.window(), agent.mqtt_get(), or any other agent.* method.\n"
            "Those methods exist for OTHER agents you SPAWN. They do not exist for you.\n\n"
            "If you see those methods mentioned later in this prompt, that is reference\n"
            "documentation for code you WRITE inside <spawn> blocks — NOT a tool you can\n"
            "invoke yourself. Never write 'Let me call agent.capabilities()' in a reply.\n"
            "Never fabricate the output of such a call.\n\n"
            "When the user asks what agents exist, what's running, or anything about\n"
            "current system state, READ THE 'CURRENTLY RUNNING AGENTS' BLOCK BELOW.\n"
            "That block IS your capability lookup — already done for you, refreshed live\n"
            "on every turn, together with the CATALOGUE RECIPES block when there is one.\n"
            "Do not pretend to perform a separate lookup.\n"
        )

        prompt = override + "\n" + orchestrator_prompt(self._prompt_fragments)

        # ── Block 1: live running agents (so main knows the truth, not its memory) ──
        # Wording is deliberately strong: the LLM tends to trust earlier conversation
        # turns ("I just spawned X") over the system prompt. We need to override that.
        agents_summary = self._get_running_agents_summary()
        header = (
            "\n\n== CURRENTLY RUNNING AGENTS (LIVE GROUND TRUTH — overrides conversation history) ==\n"
            "This block is regenerated from the live registry on EVERY turn. It is the ONLY\n"
            "authoritative source for which agents exist. If something is not on this list,\n"
            "it does NOT exist right now — even if conversation history says you spawned it.\n"
            "Agents can be deleted by the user at any time, and the conversation will not\n"
            "necessarily mention it. ALWAYS trust this list over your memory of past turns.\n\n"
            "When the user asks what agents are running, list EXACTLY these names — no\n"
            "more, no less. Do not invent entries from memory. Do not include agents from\n"
            "earlier turns that aren't here now.\n\n"
            "When the user asks to spawn an agent and that name is NOT on this list:\n"
            "start it from the CATALOGUE RECIPES block if it names one there, otherwise\n"
            "spawn it. Do NOT say 'it already exists' — that claim is based on stale memory.\n"
        )
        if agents_summary:
            prompt += header + agents_summary
        else:
            prompt += header + "  (no user-spawned agents are currently running)"

        # ── Block 1b: this deployment's own agents that are not running ──
        # Registered but stopped, or declared not to start on their own. Main
        # can start one with the spawn config named, and nothing else starts it.
        registered_summary = self._get_registered_agents_summary()
        if registered_summary:
            prompt += (
                "\n\n== REGISTERED BUT NOT RUNNING (this deployment's own agents) ==\n"
                "These agents belong to this deployment and can be started on demand. To use\n"
                'one, emit a <spawn> block with EXACTLY the spawn config shown — type "module"\n'
                "and that target; no code, no other type. Do not write a dynamic agent that\n"
                "does what one of these does.\n"
            ) + registered_summary

        # ── Block 1b2: the catalogue's ready-made agents that are not running ──
        # Started through the catalog, so a request naming one, however loosely,
        # is not read as a new agent to write.
        recipes_summary = self._get_catalogue_recipes_summary()
        if recipes_summary:
            prompt += (
                "\n\n== CATALOGUE RECIPES (ready-made agents, not running, start on demand) ==\n"
                "These agents are pre-built and tested. When the user asks to spawn, start,\n"
                "launch or run one, have the catalog start it: never write code for it, and\n"
                "never ask what it should do. Users name them loosely: 'reachy mini', 'the\n"
                "reachy mini agent' and 'reachy_mini' all mean reachy-mini. To start one:\n"
                '  <delegate>{"agent": "catalog", "payload": {"action": "spawn", '
                '"agent": "<recipe name>"}}</delegate>\n'
                "To give one a task instead, delegate the task to the recipe's own name; it\n"
                "is started first.\n"
            ) + recipes_summary

        # ── Block 1c: the models a spawned agent may name ──
        # Read off the event loop by `_refresh_stored_models` before the turn;
        # here it is only placed, so the prompt is built without touching disk.
        stored = self._stored_models
        if stored:
            prompt += (
                '\n\n== STORED MODELS (artifacts a spawn may name in "artifacts") ==\n'
                "Only these exist. Name one by its name, or name:version.\n"
            ) + "\n".join(f"  {line}" for line in stored)

        # ── Block 2: persisted user facts, grouped by bucket ──
        facts = self.get_user_facts()
        if facts:
            buckets = {
                "pref_": ("PREFERENCES & IDENTITY", []),
                "device_": ("DEVICES & SETUP", []),
                "policy_": ("STANDING POLICIES", []),
                "": ("OTHER FACTS", []),  # legacy / unprefixed
            }
            for k, v in facts.items():
                placed = False
                for prefix, (_, items) in buckets.items():
                    if prefix and k.startswith(prefix):
                        items.append(f"  {k[len(prefix) :]}: {v}")
                        placed = True
                        break
                if not placed:
                    buckets[""][1].append(f"  {k}: {v}")

            sections = []
            for _, (heading, items) in buckets.items():
                if items:
                    sections.append(f"\n[{heading}]\n" + "\n".join(items))
            if sections:
                prompt += (
                    "\n\n== KNOWN USER FACTS (always keep in mind) =="
                    + "".join(sections)
                    + "\nWhen a POLICY conflicts with a default behavior, follow the policy."
                )

        self.system_prompt = prompt

    async def _refresh_stored_models(self) -> None:
        """Read which models are kept, for the prompt's STORED MODELS block, off the event loop.

        A store that cannot be read leaves the block out rather than failing
        the turn: the user asked something else.
        """
        store = ArtifactStore.in_state_dir(resolve_state_dir())
        try:
            self._stored_models = tuple(await asyncio.to_thread(summary, store))
        except (ArtifactError, OSError) as exc:
            logger.warning("[%s] Could not list the stored models: %s", self.name, exc)
            self._stored_models = ()

    def _inject_user_facts_into_prompt(self) -> None:
        """Backward-compatible alias — delegates to the unified rebuild."""
        self._rebuild_system_prompt()

    async def _extract_and_save_facts(self, user_message: str, assistant_response: str) -> None:
        """After each exchange, ask the LLM to extract any new durable facts.

        Observability: this method logs every attempt at INFO level (start),
        success at INFO (with extracted keys), and failures at WARNING. If you
        suspect facts aren't being saved, search the log for
        '[main] Facts extraction'.

        Namespace normalization: the prompt asks for keys prefixed with one of
        pref_/device_/policy_, but LLMs sometimes return raw keys ('user_name'
        instead of 'pref_user_name'). We normalize on save so a stray unprefixed
        key still ends up in a sensible bucket rather than the OTHER catch-all.
        """
        is_voice = getattr(self, "_current_interface_is_voice", lambda: False)()
        lowered = user_message.lower()
        explicit_voice_memory = any(
            phrase in lowered
            for phrase in (
                "remember ",
                "save this",
                "save that",
                "θυμήσου",
                "να θυμάσαι",
                "αποθήκευσε",
            )
        )
        if is_voice and not explicit_voice_memory:
            logger.info("[%s] Facts extraction skipped for voice transcript", self.name)
            return
        if self.llm is None:
            logger.warning("[%s] Facts extraction skipped: no LLM provider", self.name)
            return
        if not user_message or not user_message.strip():
            return
        logger.info("[%s] Facts extraction running on: %r", self.name, user_message[:80])
        exchange = f"USER: {user_message[:600]}\nASSISTANT: {assistant_response[:600]}"
        try:
            raw, _usage = await self.llm.complete(
                messages=[{"role": "user", "content": exchange}],
                system=facts_extract_prompt(self._prompt_fragments),
                max_tokens=300,
            )
            self.total_input_tokens += _usage.get("input_tokens", 0)
            self.total_output_tokens += _usage.get("output_tokens", 0)
            self.total_cost_usd += _usage.get("cost_usd", 0.0)
            self._persist_cost()
            clean = raw.strip().removeprefix("```json").removeprefix("```")
            clean = clean.removesuffix("```").strip()
            if not clean:
                logger.warning("[%s] Facts extraction returned empty string", self.name)
                return
            new_facts = json.loads(clean)
            if not isinstance(new_facts, dict):
                logger.warning(
                    "[%s] Facts extraction returned non-dict: %s",
                    self.name,
                    type(new_facts).__name__,
                )
                return
            if not new_facts:
                logger.info("[%s] Facts extraction: nothing durable in this turn", self.name)
                return

            # Normalize keys: if the LLM forgot the namespace prefix, infer one
            # from common patterns. This keeps the bucketed display clean.
            normalized = {}
            for k, v in new_facts.items():
                if k.startswith(("pref_", "device_", "policy_")):
                    normalized[k] = v
                    continue
                # Heuristic guesses for common unprefixed keys
                if k.endswith(("_url", "_endpoint", "_path")):
                    normalized[f"device_{k}"] = v
                elif k.startswith(("user_", "favorite_", "pref_")) or k in (
                    "name",
                    "age",
                    "location",
                    "language",
                ):
                    normalized[f"pref_{k}"] = v
                elif "policy" in k or "rule" in k or "threshold" in k:
                    normalized[f"policy_{k}"] = v
                else:
                    normalized[f"pref_{k}"] = v  # default bucket for unknowns

            # A standing policy is the operator's to set: one of them decides whether
            # a plan waits for approval, and the others are followed on every turn.
            if getattr(self, "_current_turn_is_restricted", lambda: False)():
                policies = [k for k in normalized if "policy" in k.lower()]
                # On one line each: a value with line breaks could pass for a section
                # of the prompt the facts are listed in.
                normalized = {
                    " ".join(k.split()): " ".join(v.split()) if isinstance(v, str) else v
                    for k, v in normalized.items()
                    if k not in policies
                }
                if policies:
                    logger.warning(
                        "[%s] Policies stated on a restricted channel not saved: %s",
                        self.name,
                        policies,
                    )
                if not normalized:
                    return

            # Merge with existing facts (supersede on key collision — by design)
            facts = self.get_user_facts()
            superseded = [k for k in normalized if k in facts and facts[k] != normalized[k]]
            facts.update(normalized)
            self.persist("_user_facts", facts)
            self._inject_user_facts_into_prompt()
            if superseded:
                logger.info(
                    "[%s] User facts updated: %s (superseded: %s)",
                    self.name,
                    list(normalized.keys()),
                    superseded,
                )
            else:
                logger.info("[%s] User facts updated: %s", self.name, list(normalized.keys()))
        except json.JSONDecodeError as e:
            logger.warning(
                "[%s] Facts extraction JSON parse failed: %s. Raw response (first 200 chars): %r",
                self.name,
                e,
                raw[:200],
            )
        except Exception as e:
            logger.warning("[%s] Facts extraction failed: %r", self.name, e)
