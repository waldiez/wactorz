# SPDX-License-Identifier: Apache-2.0
"""Planning, dry-run, and pipeline execution for MainActor.

Pipeline-rule and pending-plan persistence, plan-proposal formatting, the
dry-run approve / revise / reject flow, planner invocation, and pipeline
execution. Mixed into MainActor; assumes an LLMAgent-derived host plus the
Actor base (self.persist/recall, self.spawn, self.send, self._registry,
self._result_futures).
"""

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from textwrap import shorten
from typing import TYPE_CHECKING, Any, ClassVar

from wactorz.llm_factory import provider_for

from ...core.topics import agent_topic
from ..mixins import agent_type
from ..planner import PlannerAgent
from ..planner.detection import CONVERSATION_CONTEXT, PLANNER_MENTION, is_pipeline_request
from ..prompts.assemble import PromptFragment
from ..prompts.fragments import DEFAULT_FRAGMENTS
from .lifecycle import RULE_NOTE_OPENINGS, ProtectedAgentError, without_rule_notes
from .spawn_registry import placed_on

logger: logging.Logger = logging.getLogger(__name__)

#: Persistence key for the rules that shape how a pipeline is planned.
PIPELINE_RULES_KEY = "_pipeline_rules"

#: Persistence key for dry-run proposals awaiting user approval.
#:
#: Public because the `/plans` command reads the same store: a plan proposed
#: here is listed and cleared from there, so the two must name one key.
PENDING_PLANS_KEY = "_pending_plans"

#: How much of a deleted rule's request the conversation keeps.
RULE_NOTE_CHARS = 1000

#: Where what the planner adds to a request begins: nobody asked for that part.
_PLANNER_ADDITIONS = re.compile(
    rf"\s*(?:\[DATA SOURCE:|\[MULTIPLE DATA SOURCES FOUND:|{re.escape(CONVERSATION_CONTEXT)})"
)

#: An address that lets whoever reads it post to the user's channel.
_WEBHOOK_URL = re.compile(
    r"https?://(?:discord(?:app)?\.com/api/webhooks|hooks\.slack\.com|api\.telegram\.org)/\S+"
)

#: Prefixes that skip dry-run and approval for PIPELINE intent.
#:
#: One tuple because three places act on them — the gate below deciding whether
#: to hold a request for approval, the stripper that keeps the marker out of the
#: task text, and the restricted channel refusing the admin surface. A marker
#: added to one of those and missed by another is a guard that catches some
#: spellings of the same thing. Add a marker here, not at a call site.
BYPASS_MARKERS = ("pipeline!", "coordinate!", "@planner!")


#: Openings that mean the planner, whatever the intent classifier would say: it is
#: asked only whether what follows is a rule or a task to do once.
PLANNER_PREFIXES = ("coordinate:", "coordinate ", "plan:", "pipeline:", "pipeline ")

_PLANNER_USAGE = (
    "Say what to plan after it, for example `plan: when the front door opens, tell me`."
)


def _without_planner_prefix(text: str) -> str | None:
    """What ``text`` asks the planner for, or None when it is not addressed to the planner."""
    asked = text.strip()
    mention = PLANNER_MENTION.match(asked)
    if mention is not None:
        return asked[mention.end() :].lstrip(" \t\r\n:,")
    for prefix in PLANNER_PREFIXES:
        if asked.lower().startswith(prefix):
            return asked[len(prefix) :].strip()
    return None


def starts_with_bypass(text: str) -> bool:
    """Whether `text` opens with a bypass marker, whatever its case or spacing."""
    return text.lower().lstrip().startswith(BYPASS_MARKERS)


def _strip_dryrun_bypass(text: str) -> str:
    """Strip the bypass marker from the user's text so the planner does not see
    it as part of the task.
    """
    if not text:
        return text
    lowered = text.lower().lstrip()
    for bypass in BYPASS_MARKERS:
        if lowered.startswith(bypass):
            # Find the bypass in the original (case-insensitive) and skip it
            idx = text.lower().find(bypass)
            if idx != -1:
                return text[idx + len(bypass) :].lstrip(" :,-")
    return text


def _strip_every_bypass(text: str) -> str:
    """``text`` without the bypass markers it opens with, however many."""
    while starts_with_bypass(text):
        text = _strip_dryrun_bypass(text)
    return text.strip()


def _quoted_request(task: str) -> str:
    """What a user asked a rule for as, quoted on one line, without webhook addresses."""
    asked = _PLANNER_ADDITIONS.split(task, maxsplit=1)[0].replace('"', "'")
    asked = " ".join(_WEBHOOK_URL.sub("the stored webhook", asked).split())
    if len(asked) <= RULE_NOTE_CHARS:
        return f'"{asked}"'
    cut = shorten(asked, RULE_NOTE_CHARS, placeholder=" ...")
    return f'"{cut}" (shortened here: ask the user for the rest)'


def _parse_plan_envelope(planner_result: str) -> dict[str, Any] | None:
    """Try to parse a planner result string as a plan envelope (the JSON dict
    returned by plan_only mode). Returns the envelope dict if it's a valid
    proposal, or None if the result is a regular answer (e.g. error message,
    feasibility failure, or fallback prose).
    """
    if not planner_result or not planner_result.strip().startswith("{"):
        return None
    try:
        envelope = json.loads(planner_result)
    except (json.JSONDecodeError, ValueError):
        return None
    if isinstance(envelope, dict) and envelope.get("_plan_proposal") is True:
        return envelope
    return None


#: Head-room over the planner's lifetime cap for a reply produced just before it
#: to reach us. Not time for the planner to keep working — it has already gone.
PLANNER_REPLY_GRACE_S = 15.0


if TYPE_CHECKING:
    from .hosts import PlanningHost

    # Typing-only base: states what the host must provide, and is
    # gone at runtime so the real MRO is exactly what it was.
    _Host = PlanningHost
else:
    _Host = object


def _describe_ha_actions(actions: object) -> list[str]:
    """Plain-English lines for an ha_actuator's ``actions`` list.

    Each action is ``{"domain", "service", "entity_id", "service_data"}`` (see
    ``ActuatorAction``). A malformed or missing list still yields one line, so
    the user is told the plan will touch Home Assistant rather than shown "?".
    """
    if not isinstance(actions, list) or not actions:
        return ["calls a Home Assistant service (no action listed — check the full plan)"]
    out: list[str] = []
    for action in actions:
        if not isinstance(action, dict):
            out.append("calls a Home Assistant service (malformed action — check the full plan)")
            continue
        domain = action.get("domain") or ""
        service = action.get("service") or ""
        entity = action.get("entity_id") or ""
        call = f"{domain}.{service}" if domain and service else (service or domain or "a service")
        line = f"calls Home Assistant {call}"
        if entity:
            line += f" on {entity}"
        data = action.get("service_data")
        if isinstance(data, dict) and data:
            args = ", ".join(f"{k}={v}" for k, v in data.items())
            line += f" with {args}"
        out.append(line)
    return out


def _describe_ha_guards(spawn_cfg: dict[str, Any]) -> str:
    """One line for the filters that gate an ha_actuator, or "" if it has none.

    Covers the payload ``detection_filter`` and the live-entity ``conditions``;
    both decide whether a trigger actually reaches the service call, so the
    user should see them next to the side effect they guard.
    """
    parts: list[str] = []
    detection = spawn_cfg.get("detection_filter")
    if isinstance(detection, dict) and detection:
        parts.append("the trigger has " + ", ".join(f"{k}={v}" for k, v in detection.items()))
    conditions = spawn_cfg.get("conditions")
    if isinstance(conditions, list):
        for cond in conditions:
            if not isinstance(cond, dict):
                continue
            entity = cond.get("entity_id") or "?"
            attr = cond.get("attribute") or "state"
            op = _CONDITION_WORDS.get(str(cond.get("operator")), cond.get("operator") or "?")
            parts.append(f"{entity} {attr} {op} {cond.get('value')!r}")
    return " and ".join(parts)


_CONDITION_WORDS = {
    "eq": "is",
    "ne": "is not",
    "gt": "is above",
    "lt": "is below",
    "gte": "is at least",
    "lte": "is at most",
}


@dataclass
class RuleDeletion:
    """What became of each agent of a rule that is being deleted."""

    deleted: list[str] = field(default_factory=list)
    #: Each with the reason it was kept.
    kept: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)

    def summary(self) -> str:
        """The part of the reply that names the agents."""
        lines = [f"Deleted agents: {', '.join(self.deleted) or 'none'}."]
        if self.kept:
            lines.append(f"Kept: {', '.join(self.kept)}.")
        if self.gone:
            lines.append(f"Already gone: {', '.join(self.gone)}.")
        return "\n".join(lines)


class PlanningMixin(_Host):
    """Plans, dry-run flow, and pipeline execution. Mix into an LLMAgent host."""

    #: What every planner this host spawns plans for. Every integration unless
    #: the host says otherwise.
    _prompt_fragments: tuple[PromptFragment, ...] = DEFAULT_FRAGMENTS

    def get_pipeline_rules(self) -> dict[str, Any]:
        """The pipeline rules main keeps, by rule id."""
        return self.recall(PIPELINE_RULES_KEY) or {}

    def save_pipeline_rule(self, rule: dict[str, Any]) -> None:
        """Keep ``rule``, by its ``rule_id``, replacing one kept under that id."""
        rules = self.get_pipeline_rules()
        rules[rule["rule_id"]] = rule
        self.persist(PIPELINE_RULES_KEY, rules)
        logger.info(
            "[%s] Pipeline rule saved: %s agents=%s",
            self.name,
            rule["rule_id"],
            rule.get("agents", []),
        )

    # ── Pending-plan registry (dry-run / approval flow) ────────────────────
    # When PIPELINE intent fires, the planner runs in plan_only mode and returns
    # a proposal instead of spawning. We store the proposal here, show it to the
    # user, and wait for approval before executing. Persisted so a restart in
    # the middle of an approval flow doesn't lose the user's pending plans.
    #
    # Schema: { plan_id: {
    #     "plan_id":    str,
    #     "task":       str,            # original user request
    #     "created_at": float,
    #     "status":     "pending"|"approved"|"rejected"|"superseded"|"expired",
    #     "envelope":   dict,           # the full plan envelope from the planner
    # } }
    PLAN_TTL_S = 24 * 3600  # auto-expire pending plans after 24h

    def get_pending_plans(self) -> dict[str, Any]:
        """The plans main keeps, by plan id; a pending plan older than :attr:`PLAN_TTL_S` is
        marked expired as it is read.
        """
        plans = self.recall(PENDING_PLANS_KEY) or {}
        # Expire stale entries on every read so we don't have to gc separately
        now = time.time()
        expired_ids = [
            pid
            for pid, p in plans.items()
            if p.get("status") == "pending" and (now - p.get("created_at", now)) > self.PLAN_TTL_S
        ]
        if expired_ids:
            for pid in expired_ids:
                plans[pid]["status"] = "expired"
            self.persist(PENDING_PLANS_KEY, plans)
        return plans

    def save_pending_plan(self, plan: dict[str, Any]) -> None:
        """Keep ``plan``, by its ``plan_id``, replacing one kept under that id."""
        plans = self.recall(PENDING_PLANS_KEY) or {}
        plans[plan["plan_id"]] = plan
        self.persist(PENDING_PLANS_KEY, plans)

    def update_plan_status(self, plan_id: str, status: str) -> None:
        """Mark the plan ``plan_id`` as ``status``; nothing happens when there is no such plan."""
        plans = self.recall(PENDING_PLANS_KEY) or {}
        if plan_id in plans:
            plans[plan_id]["status"] = status
            self.persist(PENDING_PLANS_KEY, plans)

    def _most_recent_pending_plan(self) -> dict[str, Any] | None:
        """Returns the most-recently-created plan still in 'pending' status, or None."""
        plans = self.get_pending_plans()
        pending = [p for p in plans.values() if p.get("status") == "pending"]
        if not pending:
            return None
        return max(pending, key=lambda p: p.get("created_at", 0))

    def _format_plan_proposal(self, plan: dict[str, Any]) -> str:
        """Render a pending plan as a human-readable summary for the user.

        Goals (in priority order):
          1. Show what the rule WILL DO in plain English (most important).
          2. Show which inputs / topics it listens to (so user can spot
             "did you really mean THIS sensor?").
          3. Show side effects: notifications sent, devices controlled, files
             written. Anything that affects the world.
          4. Hide raw code by default — link to expansion via /plans show <id>.
          5. Make the approval actions obvious.
        """
        envelope = plan.get("envelope", {})
        agents = envelope.get("plan", []) or envelope.get("agents", [])
        task = plan.get("task", envelope.get("task", "?"))
        plan_id = plan.get("plan_id", "?")

        lines = []
        once = bool(envelope.get("once"))
        if once:
            agents = [step for step in agents if step.get("spawn_config")]
        lines.append(f"**Proposed {'plan' if once else 'pipeline'}** (id `{plan_id}`)")
        lines.append(f"For: _{task}_")
        lines.append("")
        then = ", then do the task" if once else ""
        lines.append(f"This will create {len(agents)} agent(s){then}:")

        # Per-agent summary
        for i, step in enumerate(agents, 1):
            spawn_cfg = step.get("spawn_config", {})
            name = step.get("name") or spawn_cfg.get("name") or step.get("agent") or "?"
            desc = step.get("description") or spawn_cfg.get("description", "")
            kind = agent_type(spawn_cfg)
            install = spawn_cfg.get("install", []) or []

            # The number lives inside the bold span on purpose: a bare "1."
            # is Markdown list syntax, and the "purpose:" line that follows
            # ends the list, so every renderer restarted the count at 1.
            lines.append(f"\n  **{i}. {name}** ({kind})")
            if desc:
                lines.append(f"     purpose: {desc}")

            # For scheduled agents: render the schedule prominently — this is
            # the field the user most needs to verify (did the LLM correctly
            # interpret "5pm every weekday"?).
            if kind == "scheduled":
                schedule_spec = spawn_cfg.get("schedule") or {}
                if isinstance(schedule_spec, dict) and schedule_spec:
                    try:
                        from ..scheduled_agent import describe_schedule

                        tz_name = schedule_spec.get("tz") or self.get_user_facts().get(
                            "pref_timezone"
                        )
                        lines.append(f"     fires: {describe_schedule(schedule_spec, tz_name)}")
                    except Exception:
                        lines.append(f"     fires: {schedule_spec}")
                topic = spawn_cfg.get("publish_topic") or f"schedule/{name}/fired"
                lines.append(f"     publishes: {topic}")

            # Inputs — what it listens to
            subs = (
                step.get("subscribes", [])
                or spawn_cfg.get("subscribe", [])
                or spawn_cfg.get("mqtt_topics", [])  # ha_actuator's name for it
                or []
            )
            if subs:
                lines.append(f"     listens on: {', '.join(subs)}")

            # Outputs — what it publishes
            pubs = step.get("publishes", []) or spawn_cfg.get("publish", []) or []
            if pubs and kind != "scheduled":  # already shown above for scheduled
                lines.append(f"     publishes: {', '.join(pubs)}")

            # External side effects — webhooks/notifications/HA actions
            # Best-effort heuristic from the code or spawn_cfg fields
            side_effects = []
            code = spawn_cfg.get("code", "") or ""
            if "webhook" in code.lower() or "notification" in code.lower():
                side_effects.append("sends notification")
            if "discord.com/api/webhooks" in code:
                side_effects.append("posts to Discord")
            if "api.telegram.org" in code:
                side_effects.append("posts to Telegram")
            if "homeassistant" in code.lower() and (
                "turn_on" in code or "turn_off" in code or "call_service" in code
            ):
                side_effects.append("controls Home Assistant device")
            if kind == "ha_actuator":
                side_effects.extend(_describe_ha_actions(spawn_cfg.get("actions")))
            if side_effects:
                lines.append(f"     side effects: {'; '.join(side_effects)}")
            if kind == "ha_actuator":
                guard = _describe_ha_guards(spawn_cfg)
                if guard:
                    lines.append(f"     only when: {guard}")

            # Install requirements — surfaced because user pays the cost
            if install:
                pkgs = ", ".join(install if isinstance(install, list) else [install])
                lines.append(f"     installs: {pkgs}")

        lines.append("")

        # Advisory: duplicate / contradicting active rules (from the planner's
        # semantic check). Shown prominently just above the approval actions so
        # the user sees it before deciding. Advisory only — never blocks.
        warnings = envelope.get("warnings") or ""
        if warnings.strip():
            lines.append("⚠️ **Heads up — possible overlap with existing rules**")
            lines.append(warnings)
            lines.append("")

        lines.append("**To proceed:**")
        lines.append("  Reply **yes** (or **approve**) to spawn the agents above.")
        lines.append("  Reply **no** (or **reject**) to discard this plan.")
        lines.append(
            "  Reply with a correction (e.g. _'use the bedroom sensor instead'_) to revise."
        )
        lines.append(f"  Or run `/plans show {plan_id}` to see the full code.")

        return "\n".join(lines)

    async def delete_pipeline_rule(self, rule_id: str) -> str:
        """Delete a rule and the agents that go with it, here or on a node; the reply for the user.

        Only its own agents go. One that was already running when the rule was
        made belongs to whoever made it, and one another rule lists stays until
        the last of those rules is deleted.
        """
        async with self._rule_deletion:
            return await self._delete_rule(rule_id)

    async def _delete_rule(self, rule_id: str) -> str:
        """Delete the rule ``rule_id`` while no other is being deleted; the reply for the user."""
        rule = self.get_pipeline_rules().get(rule_id)
        if not rule:
            return f"No rule found with id '{rule_id}'."
        outcome = RuleDeletion()
        for name in dict.fromkeys(rule.get("agents", [])):
            await self._delete_rule_agent(name, rule_id, rule, outcome)
        # Read again: another rule may have been saved while the agents stopped.
        rules = self.get_pipeline_rules()
        rules.pop(rule_id, None)
        self.persist(PIPELINE_RULES_KEY, rules)
        self._note_deleted_rule(rule_id, rule)
        return "\n".join(
            (
                f"Rule '{rule_id}' deleted. {outcome.summary()}",
                f"Rule was: {rule.get('task', '')[:60]}",
            )
        )

    def _note_deleted_rule(self, rule_id: str, rule: dict[str, Any]) -> None:
        """Tell the conversation that a rule is gone, and what the user had asked for.

        ``/rules delete`` is a command, and a command's exchange is not in the
        history main's model reads. Without the note "add it back" points at
        nothing the model knows of. A pipeline declared in code was not asked
        for in words, so there is no request to hand on.
        """
        task = str(rule.get("task") or "").strip()
        about = ""
        if rule.get("source") == "pipeline":
            about = " It is declared in code, and is there again when Wactorz next starts."
        elif task:
            about = (
                f" It was asked for as: {_quoted_request(task)}. If the user asks for it again, "
                f"hand that request to the planner in a <plan> block."
            )
        note, acknowledged = RULE_NOTE_OPENINGS
        self._conversation_history += [
            {"role": "user", "content": f"{note}{rule_id}' was deleted and no longer runs.{about}"},
            {"role": "assistant", "content": f"{acknowledged}{rule_id}' is gone."},
        ]
        self.persist("conversation_history", self._conversation_history)

    async def _delete_rule_agent(
        self, name: str, rule_id: str, rule: dict[str, Any], outcome: RuleDeletion
    ) -> None:
        """Delete the agent ``name`` of a rule being deleted, or not, noting which in ``outcome``."""
        user = self._other_rule_using(name, rule_id)
        if user:
            if self._brought(name, rule):
                self._hand_over(name, user)
            outcome.kept.append(f"{name} (rule '{user}' uses it)")
            return
        nodes = self._nodes_of_rule_agent(name, rule)
        if not nodes:
            if self._is_known_agent(name):
                outcome.kept.append(f"{name} (not created by a rule)")
            else:
                outcome.gone.append(name)
        for node in nodes:
            try:
                await self.delete_spawned_agent(
                    name, node, reason=f"pipeline rule '{rule_id}' deleted"
                )
            except ProtectedAgentError:
                outcome.kept.append(f"{name} (protected)")
            else:
                outcome.deleted.append(f"{name}@{node}" if node else name)

    def _other_rule_using(self, name: str, rule_id: str) -> str:
        """The id of a rule other than ``rule_id`` that lists the agent ``name``, or ""."""
        return next(
            (
                other_id
                for other_id, other in self.get_pipeline_rules().items()
                if other_id != rule_id and name in other.get("agents", [])
            ),
            "",
        )

    def _nodes_of_rule_agent(self, name: str, rule: dict[str, Any]) -> list[str]:
        """Where the agent ``name`` that came with ``rule`` is placed, "" for main; empty for none.

        The planner marks the entry of every agent it creates for a rule, so an
        unmarked one is somebody else's. One a pipeline declared in code brought
        has no entry unless it was moved.
        """
        entries = self._get_spawn_registry()
        if not self._brought(name, rule):
            return [placed_on(entry) for entry in entries.named(name) if entry.get("_rule")]
        if self._registry and self._registry.find_by_name(name):
            return [""]
        if not self._is_known_agent(name):
            return []
        entry = entries.only(name)
        return [placed_on(entry) if entry is not None else self._node_running_agent(name)]

    @staticmethod
    def _brought(name: str, rule: dict[str, Any]) -> bool:
        """Whether ``name`` came with a pipeline declared in code: ``rule``, or one deleted before it."""
        return rule.get("source") == "pipeline" or name in rule.get("handed_over", [])

    def _hand_over(self, name: str, rule_id: str) -> None:
        """Have the rule ``rule_id`` answer for a pipeline's agent, which nothing else marks.

        The pipeline it came with is being deleted, and the agent is to go with
        the last rule that uses it.
        """
        rule = self.get_pipeline_rules()[rule_id]
        handed_over = [*rule.get("handed_over", []), name]
        self.save_pipeline_rule({**rule, "handed_over": handed_over})

    def _is_known_agent(self, name: str) -> bool:
        """Whether an agent ``name`` is kept by main, runs here or on a node, or is to be restarted."""
        supervisor = getattr(self._registry, "_supervisor_ref", None)
        return bool(
            self._get_spawn_registry().named(name)
            or (self._registry and self._registry.find_by_name(name))
            or (supervisor is not None and supervisor.supervises(name))
            or self._node_running_agent(name)
        )

    _PLANNING_KEYWORDS: ClassVar[list[str]] = [
        # Coordination signals
        "and then",
        "after that",
        "also",
        "combine",
        "compare",
        "coordinate",
        "plan",
        "pipeline",
        "orchestrate",
        "summarize both",
        "using multiple",
        "all agents",
        "several agents",
        # Multi-step / multi-domain signals
        "first.*then",
        "step by step",
        "in order",
        "weather.*news",
        "news.*weather",
        "manual.*code",
        "search.*analyze",
        # Reactive pipeline signals
        "if.*then",
        "when.*send",
        "when.*turn",
        "when.*open",
        "when.*close",
        "whenever",
        "monitor.*and",
        "watch.*and",
        "detect.*and",
        "notify me",
        "alert me",
        "automatically",
    ]

    async def _needs_planning(self, text: str) -> bool:
        """Heuristic: does this task benefit from multi-agent coordination?
        Keeps main fast — only escalates genuinely complex requests.
        """
        lowered = text.lower()

        # Explicit user request for coordination
        if any(
            w in lowered
            for w in (
                "coordinate:",
                "plan:",
                "pipeline:",
                "@planner",
                "ask the planner",
                "use the planner",
                "create a pipeline",
                "set up a pipeline",
                "create a rule",
                "set up a rule",
            )
        ):
            return True

        # Keyword heuristic — multiple signals needed to avoid false positives
        hits = sum(1 for kw in self._PLANNING_KEYWORDS if re.search(kw, lowered))
        if hits >= 2:
            return True

        # References two or more known agent names
        if self._registry:
            agent_names = [
                a.name
                for a in self._registry.all_actors()
                if a.name not in {"main", "monitor", "installer"}
            ]
            mentioned = sum(1 for name in agent_names if name in lowered)
            if mentioned >= 2:
                return True

        return False

    async def _run_planner(
        self,
        task: str,
        is_pipeline_intent: bool = False,
        plan_only: bool = False,
        approved_plan: dict[str, Any] | None = None,
        ask_before_starting: bool = False,
    ) -> str | None:
        """Spawn a PlannerAgent, hand it the task, wait for the result.

        is_pipeline_intent: when True, the caller has classified this as a
        reactive-rule task ("if X then Y", "wherever Z happens..."). For these,
        we DELIBERATELY skip the conversation-history enrichment because:
          - Pipelines are imperative declarations, not follow-ups.
          - Including unrelated prior turns has been observed to bleed irrelevant
            context into the planner's LLM (e.g. a prior "door open" pipeline
            poisoning a fresh "camera person detection" pipeline, causing the
            planner to generate a door-themed agent name and code).
          - Pronoun resolution — the main reason enrichment exists — rarely
            applies to pipeline declarations.

        plan_only: when True, the planner builds a plan but does NOT spawn.
        Returns a JSON string containing the plan envelope (use _parse_plan_envelope
        to extract). Used by the dry-run flow.

        ask_before_starting: when True, a task to do once is done only if every agent
        it needs is running. Otherwise a plan envelope comes back, as in plan_only.

        approved_plan: when provided, the planner skips planning entirely and
        executes the supplied plan directly. Used after the user approves a
        previously-generated plan.
        """
        # Enrich vague follow-up tasks with recent conversation context
        # so the planner has the full picture (e.g. which entity was found).
        # PIPELINE intent skips this — see docstring.
        # approved_plan also skips: the plan was already built with the right context.
        enriched_task = task
        if (
            not is_pipeline_intent
            and not approved_plan
            and self._conversation_history
            and len(task.split()) < 15
        ):
            # Short/vague task — inject last 3 exchanges as context
            # 3 user+assistant pairs. A deleted rule's request is no context for another.
            recent = without_rule_notes(self._conversation_history)[-6:]
            ctx_lines = []
            for m in recent:
                role = "User" if m["role"] == "user" else "Assistant"
                content = str(m["content"])[:300]
                ctx_lines.append(f"{role}: {content}")
            if ctx_lines:
                enriched_task = f"{task}\n\n{CONVERSATION_CONTEXT}\n" + "\n".join(ctx_lines)

        planner_name = f"planner-{uuid.uuid4().hex[:6]}"
        mode = (
            "approved-execute"
            if approved_plan
            else ("plan-only" if plan_only else "plan-and-execute")
        )
        logger.info(
            "[%s] Spawning planner '%s' (mode=%s) for: %s",
            self.name,
            planner_name,
            mode,
            enriched_task[:60],
        )

        await self._mqtt_publish(
            agent_topic(self.actor_id, "logs"),
            {
                "type": "log",
                "message": f"Complex task detected — spawning planner ({mode})...",
                "timestamp": time.time(),
            },
        )

        task_id = f"plan_{uuid.uuid4().hex[:8]}"
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._result_futures[task_id] = future

        try:
            # One value feeds both the planner's cap and our wait, so the two
            # cannot drift apart. The planner self-terminates at the cap without
            # answering, so waiting past it is waiting for a reply that can no
            # longer be sent; the grace only covers delivery of one produced
            # just before the cap.
            lifetime_s = PlannerAgent.DEFAULT_MAX_LIFETIME_S
            planner = await self.spawn(
                PlannerAgent,
                name=planner_name,
                llm_provider=provider_for("planner", self.llm),
                task=enriched_task,
                reply_to_id=self.actor_id,
                reply_task_id=task_id,
                auto_terminate=True,
                plan_only=plan_only,
                approved_plan=approved_plan,
                ask_before_starting=ask_before_starting,
                max_lifetime_s=lifetime_s,
                prompt_fragments=self._prompt_fragments,
                persistence_dir=str(self._persistence_dir.parent),
            )
            if not planner:
                return None

            result_payload = await asyncio.wait_for(
                future, timeout=lifetime_s + PLANNER_REPLY_GRACE_S
            )
            answer = result_payload.get("result") or result_payload.get("text") or ""
            spawned_names = result_payload.get("spawned", [])
            if spawned_names:
                answer += f"\n\n[System: Planner created new agents: {', '.join(spawned_names)} — saved for future use]"

        except TimeoutError:
            logger.warning("[%s] Planner timed out for: %s", self.name, task[:60])
            return "The pipeline is taking longer than expected to set up. Check `/rules` in a moment to see if agents were spawned, or try again."
        except Exception:
            logger.exception("[%s] Planner error", self.name)
            return None
        else:
            return answer
        finally:
            self._result_futures.pop(task_id, None)

    def _dryrun_enabled(self, text: str) -> bool:
        """Decide whether dry-run / approval should gate this PIPELINE request.

        Bypass conditions (always skip approval):
          - Text opens with one of the bypass markers
          - User policy `policy_dryrun` is set to "off" / "false" / "disabled"

        Otherwise dry-run is on by default for PIPELINE intent.
        """
        if not text:
            return True
        if starts_with_bypass(text):
            return False
        # Check user-set policy
        facts = self.get_user_facts()
        for key in ("policy_dryrun", "policy_dry_run", "policy_approval"):
            v = str(facts.get(key, "")).strip().lower()
            if v in ("off", "false", "disabled", "no", "skip"):
                return False
        return True

    async def _answer_planner_prefix(self, text: str) -> str | None:
        """Answer a message that opens with the planner's name, a prefix or a bypass marker;
        None for any other.

        A rule is proposed like any other rule. The rest is a task to do once: its
        answer is the reply, unless it needs an agent that is not running, which
        is proposed first.
        """
        if starts_with_bypass(text):
            if not _strip_every_bypass(text):
                return _PLANNER_USAGE
            return await self._propose_or_execute_pipeline(text)
        task = _without_planner_prefix(text)
        if task is None:
            return None
        if not task:
            return _PLANNER_USAGE
        approval = self._dryrun_enabled(text)
        if is_pipeline_request(text) or await self._classify_intent(task) == "PIPELINE":
            pending = self._most_recent_pending_plan() if approval else None
            if pending:
                return self._pending_plan_warning(pending, text)
            return await self._propose_or_execute_pipeline(text, in_conversation=True)

        result = await self._run_planner(text, ask_before_starting=approval)
        if not result:
            return "Planner did not return a result. Please retry."
        envelope = _parse_plan_envelope(result)
        if envelope is None:
            return result
        pending = self._most_recent_pending_plan()
        if pending:
            return self._pending_plan_warning(pending, text)
        return self._propose(text, envelope)

    async def _propose_plan_requests(self, requests: list[str], *, asked: str) -> list[str]:
        """Hand the rules main's model wrote out in full to the planner; a reply for each.

        ``asked`` is the user's own message. Whether a plan waits for approval
        is read from it and never from the request, which the model wrote: a
        bypass marker there would be the model approving its own plan.
        """
        replies: list[str] = []
        for request in map(_strip_every_bypass, requests):
            if not request:
                continue
            approval = self._dryrun_enabled(asked)
            pending = self._most_recent_pending_plan() if approval else None
            if pending:
                replies.append(
                    f"⚠️ Not proposed yet: _{request}_\n\n"
                    f"Plan `{pending['plan_id']}` is waiting for your answer. "
                    f"Reply **yes** or **no** to it, then ask for this one again."
                )
                continue
            reply = await self._propose_or_execute_pipeline(request, asked=asked)
            # A proposal names its request; what is built at once has to say it here.
            replies.append(reply if approval else f"Rule: _{request}_\n\n{reply}")
        return replies

    async def _propose_or_execute_pipeline(
        self, text: str, *, asked: str | None = None, in_conversation: bool = False
    ) -> str:
        """Top-level entry for PIPELINE intent. Decides between dry-run (build
        plan, ask for approval, store proposal) and immediate execution
        (bypass marker or policy-disabled). Returns the user-facing response.

        ``asked`` is the user's message when ``text`` is not it, and decides in its place.
        ``in_conversation`` sends the recent conversation along with a short request,
        for one that nobody has checked states the whole rule.
        """
        if not self._dryrun_enabled(text if asked is None else asked):
            # Bypass — execute immediately as before
            cleaned = _strip_dryrun_bypass(text)
            result = await self._run_planner(cleaned, is_pipeline_intent=not in_conversation)
            return result or "Planner did not return a result. Please retry."

        # Dry-run path: get a plan, don't execute
        planner_result = await self._run_planner(
            text, is_pipeline_intent=not in_conversation, plan_only=True
        )
        if not planner_result:
            return "Planner did not return a result. Please retry."

        envelope = _parse_plan_envelope(planner_result)
        if not envelope:
            # Planner returned a regular answer (error, feasibility failure,
            # or fallback prose). Pass it through unchanged.
            return planner_result

        return self._propose(text, envelope)

    def _propose(self, task: str, envelope: dict[str, Any]) -> str:
        """Store ``envelope`` as the plan that waits for approval, and show it."""
        plan_id = uuid.uuid4().hex[:8]
        proposal = {
            "plan_id": plan_id,
            "task": task,
            "created_at": time.time(),
            "status": "pending",
            "envelope": envelope,
        }
        self.save_pending_plan(proposal)
        return self._format_plan_proposal(proposal)

    # Approval/rejection vocabulary — exact-match-only after my v2 fix.
    # The previous version used `cleaned.startswith(w + " ")` which silently
    # treated any sentence beginning with "ok " as approval — including
    # corrections like "ok lets go for 55 as a threshold". The new logic
    # requires the message to be SHORT enough that it can only be approval
    # or rejection. See _looks_like_approval / _looks_like_rejection.
    _APPROVE_PHRASES: ClassVar[set[str]] = {
        "yes",
        "y",
        "yep",
        "yeah",
        "yup",
        "ya",
        "ok",
        "okay",
        "k",
        "kk",
        "sure",
        "fine",
        "alright",
        "go",
        "go ahead",
        "do it",
        "send it",
        "ship it",
        "approve",
        "approved",
        "approved!",
        "proceed",
        "confirm",
        "confirmed",
        "spawn it",
        "create it",
        "make it",
    }
    _APPROVE_EMPHASIS: ClassVar[set[str]] = {
        "please",
        "now",
        "go",
        "do it",
        "thanks",
        "thx",
        "ahead",
        "confirm",
        "confirmed",
        "approved",
        "ok",
        "yes",
        "good",
    }
    _REJECT_PHRASES: ClassVar[set[str]] = {
        "no",
        "n",
        "nope",
        "nah",
        "reject",
        "rejected",
        "cancel",
        "skip",
        "discard",
        "drop it",
        "abort",
        "stop",
        "stop it",
        "nevermind",
        "never mind",
        "forget it",
    }

    @classmethod
    def _looks_like_approval(cls, cleaned: str) -> bool:
        """Strict approval detection. Only fires when the message is short
        enough that it cannot also be a correction or a new request.
        """
        if cleaned in cls._APPROVE_PHRASES:
            return True
        # Allow up to a 3-token expansion where every extra token is itself
        # approval-flavored, so "yes please" / "ok do it" / "go ahead now" all
        # match — but "ok lets go for 55 as a threshold" does NOT.
        tokens = cleaned.split()
        if len(tokens) <= 3 and tokens and tokens[0] in cls._APPROVE_PHRASES:
            tail = " ".join(tokens[1:])
            if not tail:
                return True
            # Tail must be entirely emphasis/approval words (or a recognized
            # multi-word approval phrase joined back together).
            if tail in cls._APPROVE_PHRASES or tail in cls._APPROVE_EMPHASIS:
                return True
            if all(t in cls._APPROVE_EMPHASIS or t in cls._APPROVE_PHRASES for t in tokens[1:]):
                return True
        return False

    @classmethod
    def _looks_like_rejection(cls, cleaned: str) -> bool:
        """Strict rejection detection — same shape as approval."""
        if cleaned in cls._REJECT_PHRASES:
            return True
        tokens = cleaned.split()
        # "no thanks", "cancel that", "stop please" — all clearly negative
        return len(tokens) <= 3 and bool(tokens) and tokens[0] in cls._REJECT_PHRASES

    # Correction-intent signals: words that suggest the user is adjusting
    # the pending plan rather than confirming or starting fresh. Used only
    # when a plan is pending — outside that context these words are noise.
    _CORRECTION_HINTS = (
        "actually",
        "instead",
        "rather",
        "let's",
        "lets",
        "make it",
        "change",
        "change it",
        "use ",
        "set it to",
        "set the",
        "should be",
        "needs to be",
        "make that",
        "but ",
        " threshold",
        " interval",
        " every ",
        " seconds",
        " minutes",
        " hours",
        " minutes",
        " degrees",
        "%",
        "celsius",
        "fahrenheit",
        "increase",
        "decrease",
        "raise",
        "lower",
        "higher",
        "lower",
    )

    @classmethod
    def _looks_like_correction(cls, text: str) -> bool:
        """Heuristic: does this message look like an adjustment to a pending
        plan rather than a fresh request? Pure heuristic — false positives
        get a confirm-or-new prompt, false negatives fall through to OTHER
        intent (mildly annoying but not destructive).
        """
        lowered = text.lower()
        # Numbers + units strongly suggest correction ("change to 55%", "every 30s")
        if re.search(
            r"\b\d+(\.\d+)?\s*(%|c|°|sec|secs|seconds|min|mins|minutes|hour|hours|hr|hrs)\b",
            lowered,
        ):
            return True
        if re.search(r"\b(threshold|interval|frequency|rate|delay)\b", lowered):
            return True
        return any(h in lowered for h in cls._CORRECTION_HINTS)

    async def _handle_pending_plan_response(self, text: str) -> str | None:
        """If there is a pending plan and the user's message looks like a
        response to it (yes/no/correction), handle it and return the result.
        Returns None if there's no pending plan or the message clearly
        isn't a response — the message then flows through normal processing.

        Decision tree (in priority order):
          1. Strict approval match → execute the plan.
          2. Strict rejection match → reject and discard.
          3. Looks-like-correction (numbers/units, "let's", "instead", etc.)
             → revise the pending plan with this feedback.
          4. Anything else → return None, message processed normally
             (collision guard catches spawn-intent later).
        """
        pending = self._most_recent_pending_plan()
        if not pending:
            return None

        cleaned = text.strip().lower().rstrip(".,!?")
        if not cleaned:
            return None

        if self._looks_like_approval(cleaned):
            return await self._execute_pending_plan(pending)
        if self._looks_like_rejection(cleaned):
            return self._reject_pending_plan(pending)
        if self._looks_like_correction(text):
            return await self._revise_pending_plan(pending, text)

        # Not approval, rejection, or correction — leave the plan pending,
        # let the message flow through normal handling. The collision guard
        # downstream will catch spawn-intent messages and ask the user to
        # resolve the pending plan first.
        return None

    async def _revise_pending_plan(self, proposal: dict[str, Any], correction: str) -> str:
        """The user typed something that looks like an adjustment to a pending
        plan ("let's use 55 instead", "change the interval to 30 seconds").
        Mark the old plan superseded, re-run the planner with the original
        task plus the correction as feedback, and present the new proposal.
        """
        old_id = proposal["plan_id"]
        revised_task = (
            f"{proposal['task']} [User correction to the previous plan: {correction.strip()}]"
        )
        logger.info("[%s] Revising plan %s with correction: %r", self.name, old_id, correction[:80])
        self.update_plan_status(old_id, "superseded")

        # Plan again with the enriched task: as a rule, or as the task to do once it was
        once = bool(proposal["envelope"].get("once"))
        planner_result = await self._run_planner(
            revised_task, is_pipeline_intent=True, plan_only=not once, ask_before_starting=once
        )
        if not planner_result:
            return f"Could not revise plan `{old_id}`. The planner did not respond — please retry."

        envelope = _parse_plan_envelope(planner_result)
        if not envelope:
            # Planner returned a regular answer — pass it through
            return planner_result

        new_id = uuid.uuid4().hex[:8]
        new_proposal = {
            "plan_id": new_id,
            # With the correction: the next one builds on it, and the rule is kept
            # as what was asked for in the end.
            "task": revised_task,
            "created_at": time.time(),
            "status": "pending",
            "envelope": envelope,
            "supersedes": old_id,
        }
        self.save_pending_plan(new_proposal)
        formatted = self._format_plan_proposal(new_proposal)
        return (
            f"📝 Got it — revising plan `{old_id}` based on your feedback.\n"
            f"Plan `{old_id}` is now superseded by `{new_id}`:\n\n"
            f"{formatted}"
        )

    async def _execute_pending_plan(self, proposal: dict[str, Any]) -> str:
        """Execute an approved plan by calling the planner with approved_plan set."""
        plan_id = proposal["plan_id"]
        envelope = proposal["envelope"]
        original_task = proposal["task"]
        logger.info("[%s] Executing approved plan %s", self.name, plan_id)
        self.update_plan_status(plan_id, "approved")

        result = await self._run_planner(
            original_task,
            is_pipeline_intent=True,
            approved_plan=envelope,
        )
        return f"✅ Approved plan `{plan_id}`. {result or 'Spawn complete.'}"

    def _reject_pending_plan(self, proposal: dict[str, Any]) -> str:
        plan_id = proposal["plan_id"]
        self.update_plan_status(plan_id, "rejected")
        logger.info("[%s] Rejected plan %s", self.name, plan_id)
        return (
            f"❌ Discarded plan `{plan_id}`. No agents were spawned.\n"
            f"If you'd like to try again with different wording, just ask."
        )

    # Heuristic words that suggest the user wants to spawn / create / build
    # something. Cheap pre-LLM check used by the collision guard. False
    # positives are tolerable because the worst case is an unnecessary
    # warning (one extra message); false NEGATIVES are what we're avoiding
    # because they cause silent duplicate spawns.
    _SPAWN_INTENT_WORDS = (
        "spawn",
        "create",
        "build",
        "make a",
        "add a",
        "set up a",
        "set up an",
        "start a",
        "start an",
        "deploy",
        "launch",
        "i want a",
        "i need a",
        "generate",
        "produce",
        "watch for",
        "monitor",
        "alert me",
        "if ",
        "when ",
        "whenever ",
        "trigger ",
        "schedule",
        "every ",
        "each ",
    )

    def _warn_if_pending_plan_collision(self, text: str) -> str | None:
        """If a plan is already pending and the user types something that looks
        like another spawn / pipeline request, return a warning message and
        do NOT process the request. This stops the silent-duplicate scenario:
          1. user types pipeline request → plan A pending
          2. user types ANOTHER pipeline request → would spawn agents X, Y
          3. user later approves plan A → spawns plan A's agents too
          4. user is now stuck with both, didn't intend either configuration

        The user must resolve the pending plan first (yes/no/cancel) or
        explicitly mark this new request to bypass.

        Returns None if there's no collision and processing should continue.
        """
        pending = self._most_recent_pending_plan()
        if not pending:
            return None
        # Bypass marker means "I know what I'm doing, just do it"
        if not self._dryrun_enabled(text):
            return None
        lowered = text.lower().strip()
        if not any(w in lowered for w in self._SPAWN_INTENT_WORDS):
            return None
        # Spawn-like request while a plan is pending — warn
        return self._pending_plan_warning(pending, text)

    @staticmethod
    def _pending_plan_warning(pending: dict[str, Any], text: str) -> str:
        """Why ``text`` is not planned while ``pending`` waits, and how to go on."""
        pid = pending["plan_id"]
        ptask = pending.get("task", "?")[:80]
        return (
            f"⚠️  You have a pending plan `{pid}` for: _{ptask}_\n\n"
            f"Your new message looks like another spawn or rule request, which would\n"
            f"create separate agents that may conflict with the pending plan once approved.\n\n"
            f"Please resolve the pending plan first:\n"
            f"  • Reply **yes** to approve and spawn it, then send your new request.\n"
            f"  • Reply **no** to discard it, then send your new request.\n"
            f"  • Or send `/plans show {pid}` to inspect, then `/plans approve {pid}` "
            f"or `/plans reject {pid}`.\n\n"
            f"To bypass this check for one-off requests, prefix with `pipeline!` "
            f"(e.g. `pipeline! {text[:40]}...`)."
        )
