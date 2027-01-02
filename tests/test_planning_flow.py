# SPDX-License-Identifier: Apache-2.0
"""The dry-run flow end to end: plan, propose, approve, revise, reject, run.

`tests/test_planning.py` covers the predicates and the persistence. This drives
the orchestration around them with a planner that answers at once, so what is
pinned is the conversation: a pipeline request is proposed rather than built,
"yes" builds exactly the plan that was shown, a correction replaces the plan
rather than stacking a second one beside it, and a bypass marker skips the
approval step without leaking into the task the planner sees.

`_run_planner` waits for the planner's reply no longer than the planner can
live, and a vague follow-up is given the recent conversation while a pipeline
declaration deliberately is not.
"""

import asyncio
import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from wactorz.agents.main import planning
from wactorz.agents.main.lifecycle import ProtectedAgentError
from wactorz.agents.main.planning import (
    BYPASS_MARKERS,
    PENDING_PLANS_KEY,
    PIPELINE_RULES_KEY,
    PlanningMixin,
)
from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.agents.planner import PlannerAgent
from wactorz.agents.planner.detection import addresses_planner, is_pipeline_request

ENVELOPE = {
    "_plan_proposal": True,
    "task": "when the door opens notify me",
    "plan": [{"name": "door-watcher", "spawn_config": {"type": "dynamic", "code": "pass"}}],
}

#: A whole rule, as main's model writes it out for a user who only said "re-add it".
RE_ADDED = "when the front door opens, send a Discord message"


class _Actor:
    def __init__(self, name: str) -> None:
        self.name = name
        self.actor_id = f"id-{name}"
        self.stopped = False

    async def stop(self) -> None:
        self.stopped = True


class _Registry:
    def __init__(self, *actors: _Actor) -> None:
        self._actors = list(actors)
        self.unregistered: list[str] = []

    def find_by_name(self, name: str) -> _Actor | None:
        return next((a for a in self._actors if a.name == name), None)

    def all_actors(self) -> list[_Actor]:
        return list(self._actors)

    async def unregister(self, actor_id: str) -> None:
        self.unregistered.append(actor_id)


class _Host(PlanningMixin):
    """Main, as far as planning reaches into it, with a planner that answers at once."""

    def __init__(self, registry: _Registry | None = None) -> None:
        self.name = "main"
        self.actor_id = "main-id"
        self.llm = object()  # pyright: ignore[reportAttributeAccessIssue]
        self._store: dict[str, Any] = {}
        self._registry = registry  # pyright: ignore[reportAttributeAccessIssue]
        self._facts: dict[str, Any] = {}
        # Only its parent is read, as the directory a planner persists under.
        self._persistence_dir = Path("state") / "main"
        self._result_futures: dict[str, asyncio.Future[Any]] = {}
        self._conversation_history: list[dict[str, Any]] = []
        self._rule_deletion = asyncio.Lock()
        self.published: list[Any] = []
        self.spawned: list[dict[str, Any]] = []
        #: The spawn registry's entries, and the agents only a heartbeat tells of.
        self.entries: list[dict[str, Any]] = []
        self.on_nodes: dict[str, str] = {}
        self.protected: set[str] = set()
        self.deleted: list[tuple[str, str | None, str]] = []
        #: What the next planner replies with: a payload, None for "never", or
        #: an exception raised from spawn.
        self.replies: list[Any] = []
        #: What the intent classifier answers, and what it was asked about.
        self.intent = "OTHER"
        self.classified: list[str] = []

    async def _classify_intent(self, text: str) -> str:
        self.classified.append(text)
        return self.intent

    def recall(self, key: str, default: Any = None) -> Any:
        return self._store.get(key, default)

    def persist(self, key: str, value: Any) -> None:
        self._store[key] = value

    def get_user_facts(self) -> dict[str, Any]:
        return self._facts

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None:
        self.published.append((topic, payload))

    async def spawn(self, actor_class: type, **kwargs: Any) -> Any:
        self.spawned.append(kwargs)
        reply = self.replies.pop(0) if self.replies else {"result": "done"}
        if isinstance(reply, Exception):
            raise reply
        if reply == "no planner":
            return None
        if reply is not None:
            self._result_futures[kwargs["reply_task_id"]].set_result(reply)
        return object()

    def _get_spawn_registry(self) -> SpawnRegistry:
        return SpawnRegistry({entry["actor_id"]: entry for entry in self.entries})

    def _node_running_agent(self, name: str) -> str:
        return self.on_nodes.get(name, "")

    async def delete_spawned_agent(
        self, name: str, node: str | None = None, *, reason: str = ""
    ) -> None:
        if name in self.protected:
            raise ProtectedAgentError(name)
        self.deleted.append((name, node, reason))
        self.entries = [
            e for e in self.entries if (e["name"], e.get("node", "")) != (name, node or "")
        ]


def _host(registry: _Registry | None = None) -> _Host:
    # Partial on purpose: the members planning reaches, not the whole MainActor.
    return _Host(registry)  # pyright: ignore[reportAbstractUsage]


def _proposal(result: str = "") -> dict[str, Any]:
    return {"result": result or json.dumps(ENVELOPE)}


def _pending(host: _Host) -> list[dict[str, Any]]:
    return [p for p in host._store.get(PENDING_PLANS_KEY, {}).values() if p["status"] == "pending"]


class TestRunPlanner:
    async def test_the_planner_is_spawned_with_the_task_and_its_answer_returned(self) -> None:
        host = _host()
        host.replies = [{"result": "done", "spawned": ["door-watcher"]}]

        answer = await host._run_planner("when the door opens notify me", is_pipeline_intent=True)

        assert answer == (
            "done\n\n[System: Planner created new agents: door-watcher — saved for future use]"
        )
        (kwargs,) = host.spawned
        assert kwargs["task"] == "when the door opens notify me"
        assert kwargs["name"].startswith("planner-")
        assert kwargs["max_lifetime_s"] == PlannerAgent.DEFAULT_MAX_LIFETIME_S
        assert kwargs["plan_only"] is False
        assert host._result_futures == {}
        assert "plan-and-execute" in host.published[0][1]["message"]

    async def test_a_short_follow_up_is_given_the_recent_conversation(self) -> None:
        host = _host()
        host._conversation_history = [
            {"role": "user", "content": "find the living room sensor"},
            {"role": "assistant", "content": "sensor.living_temp"},
        ]

        await host._run_planner("use it")

        task = host.spawned[0]["task"]
        assert task.startswith("use it\n\n[Context from recent conversation:]")
        assert "User: find the living room sensor" in task
        assert "Assistant: sensor.living_temp" in task

    @pytest.mark.parametrize("kwargs", [{"is_pipeline_intent": True}, {"approved_plan": ENVELOPE}])
    async def test_pipelines_and_approved_plans_get_no_conversation(
        self, kwargs: dict[str, Any]
    ) -> None:
        host = _host()
        host._conversation_history = [{"role": "user", "content": "door stuff"}]

        await host._run_planner("use it", **kwargs)

        assert host.spawned[0]["task"] == "use it"

    async def test_the_text_field_is_accepted_as_the_answer(self) -> None:
        host = _host()
        host.replies = [{"text": "from text"}]

        assert await host._run_planner("t") == "from text"

    async def test_a_planner_that_never_starts_gives_no_answer(self) -> None:
        host = _host()
        host.replies = ["no planner"]

        assert await host._run_planner("t") is None

    async def test_a_spawn_error_gives_no_answer(self) -> None:
        host = _host()
        host.replies = [RuntimeError("registry full")]

        assert await host._run_planner("t") is None
        assert host._result_futures == {}

    async def test_a_planner_that_outlives_its_cap_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(PlannerAgent, "DEFAULT_MAX_LIFETIME_S", 0.0)
        monkeypatch.setattr(planning, "PLANNER_REPLY_GRACE_S", 0.01)
        host = _host()
        host.replies = [None]

        answer = await host._run_planner("t")

        assert answer is not None and answer.startswith("The pipeline is taking longer")
        assert host._result_futures == {}


class TestProposeOrExecute:
    async def test_a_pipeline_request_is_proposed_not_built(self) -> None:
        host = _host()
        host.replies = [_proposal()]

        reply = await host._propose_or_execute_pipeline("when the door opens notify me")

        assert host.spawned[0]["plan_only"] is True
        (plan,) = _pending(host)
        assert plan["envelope"] == ENVELOPE
        assert reply.startswith(f"**Proposed pipeline** (id `{plan['plan_id']}`)")

    async def test_a_bypass_marker_builds_at_once_without_the_marker(self) -> None:
        host = _host()

        reply = await host._propose_or_execute_pipeline("pipeline! when the door opens notify me")

        assert reply == "done"
        assert host.spawned[0]["task"] == "when the door opens notify me"
        assert host.spawned[0]["plan_only"] is False

    async def test_a_bypass_with_no_answer_asks_for_a_retry(self) -> None:
        host = _host()
        host.replies = [RuntimeError("down")]

        reply = await host._propose_or_execute_pipeline("pipeline! when x")

        assert reply == "Planner did not return a result. Please retry."

    async def test_no_answer_asks_for_a_retry(self) -> None:
        host = _host()
        host.replies = [RuntimeError("down")]

        assert (
            await host._propose_or_execute_pipeline("when x")
            == "Planner did not return a result. Please retry."
        )

    async def test_an_answer_that_is_not_a_proposal_is_passed_through(self) -> None:
        host = _host()
        host.replies = [{"result": "Cannot set up this pipeline: no door sensor"}]

        reply = await host._propose_or_execute_pipeline("when the door opens notify me")

        assert reply == "Cannot set up this pipeline: no door sensor"
        assert _pending(host) == []


class TestRespondingToAProposal:
    @staticmethod
    async def _proposed() -> tuple[_Host, dict[str, Any]]:
        host = _host()
        host.replies = [_proposal()]
        await host._propose_or_execute_pipeline("when the door opens notify me")
        (plan,) = _pending(host)
        return host, plan

    async def test_nothing_pending_is_not_a_response(self) -> None:
        assert await _host()._handle_pending_plan_response("yes") is None

    async def test_yes_builds_exactly_the_plan_that_was_shown(self) -> None:
        host, plan = await self._proposed()

        reply = await host._handle_pending_plan_response("Yes please!")

        assert reply == f"✅ Approved plan `{plan['plan_id']}`. done"
        assert host.spawned[-1]["approved_plan"] == ENVELOPE
        assert _pending(host) == []

    async def test_an_approval_with_no_answer_still_confirms(self) -> None:
        host, plan = await self._proposed()
        host.replies = [RuntimeError("down")]

        reply = await host._handle_pending_plan_response("ok")

        assert reply == f"✅ Approved plan `{plan['plan_id']}`. Spawn complete."

    async def test_no_discards_the_plan(self) -> None:
        host, plan = await self._proposed()

        reply = await host._handle_pending_plan_response("no thanks")

        assert reply is not None and reply.startswith(f"❌ Discarded plan `{plan['plan_id']}`")
        assert host._store[PENDING_PLANS_KEY][plan["plan_id"]]["status"] == "rejected"

    async def test_a_correction_replaces_the_plan(self) -> None:
        host, plan = await self._proposed()
        host.replies = [_proposal()]

        reply = await host._handle_pending_plan_response("actually make the threshold 55%")

        (revised,) = _pending(host)
        assert revised["supersedes"] == plan["plan_id"]
        assert revised["task"] == host.spawned[-1]["task"]
        assert revised["task"] == (
            "when the door opens notify me "
            "[User correction to the previous plan: actually make the threshold 55%]"
        )
        assert reply is not None
        assert reply.startswith(f"📝 Got it — revising plan `{plan['plan_id']}`")
        assert host._store[PENDING_PLANS_KEY][plan["plan_id"]]["status"] == "superseded"

    async def test_a_second_correction_builds_on_the_first_and_the_rule_keeps_both(self) -> None:
        host, _ = await self._proposed()
        host.replies = [_proposal(), _proposal()]

        await host._handle_pending_plan_response("make the threshold 55%")
        await host._handle_pending_plan_response("use 30 seconds instead")
        await host._handle_pending_plan_response("yes")

        for task in (host.spawned[-2]["task"], host.spawned[-1]["task"]):
            assert "make the threshold 55%" in task
            assert "use 30 seconds instead" in task

    async def test_a_correction_the_planner_cannot_answer_is_reported(self) -> None:
        host, plan = await self._proposed()
        host.replies = [RuntimeError("down")]

        reply = await host._handle_pending_plan_response("use 30 seconds instead")

        assert reply == (
            f"Could not revise plan `{plan['plan_id']}`. The planner did not respond — please retry."
        )

    async def test_a_correction_answered_in_prose_is_passed_through(self) -> None:
        host, _ = await self._proposed()
        host.replies = [{"result": "That sensor does not exist."}]

        assert (
            await host._handle_pending_plan_response("use the bedroom sensor instead")
            == "That sensor does not exist."
        )

    @pytest.mark.parametrize("text", ["what time is it", "   "])
    async def test_anything_else_leaves_the_plan_pending(self, text: str) -> None:
        host, _ = await self._proposed()

        assert await host._handle_pending_plan_response(text) is None
        assert len(_pending(host)) == 1


class TestFormatting:
    def test_a_scheduled_agent_shows_when_it_fires_and_where_it_publishes(self) -> None:
        host = _host()
        host._facts = {"pref_timezone": "Europe/Athens"}
        plan = {
            "plan_id": "p1",
            "task": "lights at five",
            "envelope": {
                "agents": [
                    {
                        "name": "five-pm",
                        "spawn_config": {
                            "type": "scheduled",
                            "schedule": {"type": "daily", "at": "17:00"},
                        },
                    },
                    {
                        "name": "notifier",
                        "publishes": ["alerts/out"],
                        "spawn_config": {
                            "type": "dynamic",
                            "mqtt_topics": ["schedule/five-pm/fired"],
                            "install": "httpx",
                            "code": "post to https://discord.com/api/webhooks/1 and api.telegram.org "
                            "homeassistant call_service",
                        },
                    },
                ],
                "warnings": "May contradict rule [r1]",
            },
        }

        text = host._format_plan_proposal(plan)

        assert "     fires: every day at 17:00 (Europe/Athens)" in text
        assert "     publishes: schedule/five-pm/fired" in text
        assert "     listens on: schedule/five-pm/fired" in text
        assert "     publishes: alerts/out" in text
        assert "posts to Discord" in text and "posts to Telegram" in text
        assert "controls Home Assistant device" in text
        assert "     installs: httpx" in text
        assert "⚠️ **Heads up — possible overlap with existing rules**" in text

    def test_an_unrenderable_schedule_is_shown_raw(self, monkeypatch: pytest.MonkeyPatch) -> None:
        host = _host()

        def _broken() -> dict[str, Any]:
            raise RuntimeError("facts unavailable")

        monkeypatch.setattr(host, "get_user_facts", _broken)
        plan = {
            "plan_id": "p1",
            "envelope": {
                "plan": [
                    {
                        "name": "tick",
                        "spawn_config": {
                            "type": "scheduled",
                            "schedule": {"type": "interval", "seconds": 5},
                            "publish_topic": "tick/out",
                        },
                    }
                ]
            },
        }

        text = host._format_plan_proposal(plan)

        assert "     fires: {'type': 'interval', 'seconds': 5}" in text
        assert "     publishes: tick/out" in text

    def test_ha_actions_and_guards_are_described(self) -> None:
        lines = planning._describe_ha_actions(
            [
                "not a dict",
                {"service": "turn_on"},
                {
                    "domain": "light",
                    "service": "turn_on",
                    "entity_id": "light.hall",
                    "service_data": {"brightness": 40},
                },
            ]
        )
        guard = planning._describe_ha_guards(
            {
                "detection_filter": {"person": True},
                "conditions": ["junk", {"entity_id": "sun.sun", "operator": "weird", "value": 1}],
            }
        )

        assert lines == [
            "calls a Home Assistant service (malformed action — check the full plan)",
            "calls Home Assistant turn_on",
            "calls Home Assistant light.turn_on on light.hall with brightness=40",
        ]
        assert guard == "the trigger has person=True and sun.sun state weird 1"


def _entry(name: str, node: str = "", *, by_rule: bool = True) -> dict[str, Any]:
    """A spawn registry entry, marked as the planner marks what it creates for a rule."""
    entry = {"name": name, "node": node, "actor_id": str(uuid.uuid4())}
    return {**entry, "_rule": True} if by_rule else entry


def _rule_host(*rules: dict[str, Any], entries: list[dict[str, Any]], **kw: Any) -> _Host:
    host = _host(_Registry(*[_Actor(name) for name in kw.get("running", ())]))
    host.entries = entries
    for rule in rules:
        host.save_pipeline_rule({"task": "when the door opens notify me", **rule})
    return host


def _deleted(host: _Host) -> list[tuple[str, str | None]]:
    return [(name, node) for name, node, _reason in host.deleted]


#: A task to do once whose plan starts an agent.
ONCE = {
    "_plan_proposal": True,
    "once": True,
    "task": "plan: chart the sales",
    "plan": [
        {"step": 1, "agent": "main", "task": "find the sales"},
        {
            "step": 2,
            "agent": "chart-maker",
            "task": "draw them",
            "spawn_config": {"name": "chart-maker", "type": "dynamic", "code": "pass"},
        },
    ],
}


class TestAMessageForThePlanner:
    """One that opens with its name, a prefix or a bypass marker reaches it whatever it is."""

    @pytest.mark.parametrize(
        ("text", "intent"),
        [
            ("pipeline: when the door opens notify me", "OTHER"),
            ("pipeline when the door opens notify me", "OTHER"),
            ("Coordinate: whenever it rains close the blinds", "OTHER"),
            # Rules no pattern knows, which the classifier does.
            ("plan: when the doorbell rings, play a chime", "PIPELINE"),
            ("coordinate: at midnight, lock all doors", "PIPELINE"),
            ("@planner if nobody is home, lock the front door", "PIPELINE"),
            ("  @Planner: hourly, record the humidity", "PIPELINE"),
        ],
    )
    async def test_a_rule_is_proposed(self, text: str, intent: str) -> None:
        host = _host()
        host.intent = intent
        host.replies = [_proposal()]

        reply = await host._answer_planner_prefix(text)

        assert host.spawned[0]["plan_only"] is True
        assert len(_pending(host)) == 1
        assert reply is not None and "Proposed pipeline" in reply

    async def test_the_classifier_is_asked_without_the_prefix(self) -> None:
        host = _host()

        await host._answer_planner_prefix("@planner, count the beans")

        assert host.classified == ["count the beans"]

    @pytest.mark.parametrize(
        "text", ["plan: count the beans", "coordinate: add up the bills", "@planner count beans"]
    )
    async def test_a_task_to_do_once_is_answered(self, text: str) -> None:
        host = _host()
        host.replies = [{"result": "seven"}]

        assert await host._answer_planner_prefix(text) == "seven"
        assert host.spawned[0]["plan_only"] is False
        assert host.spawned[0]["ask_before_starting"] is True

    async def test_a_task_that_needs_a_new_agent_is_proposed_then_done(self) -> None:
        host = _host()
        host.replies = [_proposal(json.dumps(ONCE)), {"result": "Here is the chart."}]

        reply = await host._answer_planner_prefix("plan: chart the sales")

        assert reply is not None
        assert "**Proposed plan**" in reply
        assert "1 agent(s), then do the task" in reply
        assert "chart-maker" in reply
        done = await host._handle_pending_plan_response("yes")
        assert done is not None and "Here is the chart." in done
        assert host.spawned[1]["approved_plan"] == ONCE

    async def test_a_correction_to_such_a_plan_stays_a_task_to_do_once(self) -> None:
        host = _host()
        host.replies = [_proposal(json.dumps(ONCE)), _proposal(json.dumps(ONCE))]
        await host._answer_planner_prefix("plan: chart the sales")

        await host._handle_pending_plan_response("use the last 30 days instead")

        assert host.spawned[1]["plan_only"] is False
        assert host.spawned[1]["ask_before_starting"] is True
        assert len(_pending(host)) == 1

    async def test_with_approval_off_it_does_not_ask(self) -> None:
        host = _host()
        host._facts["policy_dryrun"] = "off"

        await host._answer_planner_prefix("plan: chart the sales")

        assert host.spawned[0]["ask_before_starting"] is False

    @pytest.mark.parametrize(
        ("text", "answer", "planned"),
        [
            ("@planner when b opens notify me", ENVELOPE, 1),
            ("plan: chart the sales", ONCE, 2),
        ],
    )
    async def test_a_second_plan_is_not_stacked_on_one_that_waits(
        self, text: str, answer: dict[str, Any], planned: int
    ) -> None:
        host = _host()
        host.replies = [_proposal(), _proposal(json.dumps(answer))]
        await host._answer_planner_prefix("@planner when a opens notify me")

        reply = await host._answer_planner_prefix(text)

        assert reply is not None and "You have a pending plan" in reply
        assert len(_pending(host)) == 1
        assert len(host.spawned) == planned

    @pytest.mark.parametrize("marker", BYPASS_MARKERS)
    async def test_a_bypass_marker_builds_at_once(self, marker: str) -> None:
        host = _host()

        assert await host._answer_planner_prefix(f"{marker} when a, do b") == "done"

        assert host.spawned[0]["plan_only"] is False
        assert host.spawned[0]["ask_before_starting"] is False
        assert host.spawned[0]["task"] == "when a, do b"
        assert host.classified == []

    @pytest.mark.parametrize("text", ["@planner", "plan:", "pipeline:", "@planner!", "pipeline! "])
    async def test_nothing_to_plan_is_asked_for(self, text: str) -> None:
        host = _host()

        reply = await host._answer_planner_prefix(text)

        assert reply is not None and "Say what to plan" in reply
        assert host.spawned == []

    @pytest.mark.parametrize(
        "text",
        [
            "create a rule like the one I deleted",
            "set up a rule: when a, do b",
            "@planner-abc123 hello",
            "planning a trip",
        ],
    )
    async def test_any_other_is_left_to_the_rest_of_the_turn(self, text: str) -> None:
        host = _host()

        assert await host._answer_planner_prefix(text) is None
        assert host.spawned == []

    def test_the_planners_name_is_not_an_agents(self) -> None:
        for text in ("@planner", "@planner do it", "@Planner! do it", "@planner, do it"):
            assert addresses_planner(text)
        for text in ("@planner-abc123 hi", "@planners hi", "ask @planner"):
            assert not addresses_planner(text)

    @pytest.mark.parametrize("text", ["plan: count the beans", "pipeline: the same for the door"])
    async def test_a_short_one_goes_with_the_conversation(self, text: str) -> None:
        host = _host()
        host._conversation_history = [{"role": "user", "content": "when it rains notify me"}]

        await host._answer_planner_prefix(text)

        assert "when it rains notify me" in host.spawned[0]["task"]

    async def test_the_conversation_does_not_make_a_rule_of_a_task(self) -> None:
        host = _host()
        host._conversation_history = [{"role": "user", "content": "when it rains notify me"}]

        await host._answer_planner_prefix("plan: count the beans")

        assert not is_pipeline_request(host.spawned[0]["task"])


class TestARuleMainsModelWroteOut:
    """A ``<plan>`` block: the request is the model's wording, the approval the user's."""

    async def test_it_is_proposed_and_waits_for_approval(self) -> None:
        host = _host()
        host.replies = [_proposal()]

        (reply,) = await host._propose_plan_requests([RE_ADDED], asked="re-add it")

        (plan,) = _pending(host)
        assert plan["task"] == RE_ADDED
        assert f"For: _{RE_ADDED}_" in reply
        assert host.spawned[0]["task"] == RE_ADDED
        assert host.spawned[0]["plan_only"] is True

    @pytest.mark.parametrize("marker", BYPASS_MARKERS)
    async def test_a_bypass_marker_the_model_wrote_does_not_skip_approval(
        self, marker: str
    ) -> None:
        host = _host()
        host.replies = [_proposal()]

        await host._propose_plan_requests(
            [f"{marker} {marker.upper()} {RE_ADDED}"], asked="re-add it"
        )

        assert host.spawned[0]["plan_only"] is True
        assert host.spawned[0]["task"] == RE_ADDED
        assert len(_pending(host)) == 1

    async def test_the_users_own_marker_does_and_the_reply_says_what_was_built(self) -> None:
        host = _host()

        (reply,) = await host._propose_plan_requests([RE_ADDED], asked="pipeline! re-add it")

        assert host.spawned[0]["plan_only"] is False
        assert _pending(host) == []
        assert reply == f"Rule: _{RE_ADDED}_\n\ndone"

    async def test_with_approval_off_the_reply_says_what_was_built(self) -> None:
        host = _host()
        host._facts = {"policy_dryrun": "off"}

        (reply,) = await host._propose_plan_requests([RE_ADDED], asked="re-add it")

        assert reply == f"Rule: _{RE_ADDED}_\n\ndone"

    async def test_it_is_held_back_while_another_plan_waits(self) -> None:
        host = _host()
        host.replies = [_proposal()]

        first, second = await host._propose_plan_requests(["when a, do b", RE_ADDED], asked="both")

        (plan,) = _pending(host)
        assert plan["task"] == "when a, do b"
        assert "Proposed pipeline" in first
        assert f"Not proposed yet: _{RE_ADDED}_" in second
        assert f"Plan `{plan['plan_id']}` is waiting" in second
        assert len(host.spawned) == 1

    async def test_a_marker_and_nothing_else_is_no_request(self) -> None:
        host = _host()

        assert await host._propose_plan_requests(["pipeline! "], asked="re-add it") == []
        assert host.spawned == []


class TestDeletingARule:
    async def test_the_conversation_is_told_what_the_rule_was(self) -> None:
        host = _rule_host({"rule_id": "r1", "agents": []}, entries=[])

        await host.delete_pipeline_rule("r1")

        note, acknowledged = host._conversation_history
        assert note["role"] == "user"
        assert note["content"].startswith("[SYSTEM] The rule 'r1' was deleted")
        assert '"when the door opens notify me"' in note["content"]
        assert acknowledged["role"] == "assistant"
        assert host._store["conversation_history"] == host._conversation_history

    async def _note_about(self, **rule: Any) -> str:
        host = _rule_host({"rule_id": "r1", "agents": [], **rule}, entries=[])
        await host.delete_pipeline_rule("r1")
        return host._conversation_history[0]["content"]

    async def test_the_note_quotes_the_request_on_one_line(self) -> None:
        note = await self._note_about(task='say "hi"\nwhen the door opens')

        assert "\"say 'hi' when the door opens\"" in note
        assert "\n" not in note
        assert "shortened" not in note

    async def test_the_note_says_that_a_long_request_is_shortened(self) -> None:
        task = "the door opens " * 200

        note = await self._note_about(task=task)

        assert ' ..." (shortened here: ask the user for the rest)' in note
        assert len(note) < len(task)

    @pytest.mark.parametrize(
        "added",
        [
            " [DATA SOURCE: subscribe to MQTT topic 'a/b' published by x.]",
            " [MULTIPLE DATA SOURCES FOUND: 'a/b' (x).]",
            "\n\n[Context from recent conversation:]\nUser: hello",
        ],
    )
    async def test_the_note_leaves_out_what_the_planner_added(self, added: str) -> None:
        correction = "[User correction to the previous plan: at 30]"

        note = await self._note_about(task=f"when a, do b {correction}{added}")

        assert f'asked for as: "when a, do b {correction}".' in note

    @pytest.mark.parametrize(
        "url",
        [
            "https://discord.com/api/webhooks/1/s3cret",
            "https://hooks.slack.com/services/T/B/s3cret",
            "https://api.telegram.org/bots3cret/sendMessage",
        ],
    )
    async def test_the_note_holds_no_webhook_address(self, url: str) -> None:
        note = await self._note_about(task=f"when a, post to {url} at once")

        assert "s3cret" not in note
        assert '"when a, post to the stored webhook at once"' in note

    async def test_a_pipeline_declared_in_code_has_no_request_to_hand_on(self) -> None:
        note = await self._note_about(task="pipeline fraud", source="pipeline")

        assert "<plan>" not in note
        assert "declared in code" in note

    async def test_the_note_is_no_context_for_the_next_rule(self) -> None:
        host = _rule_host({"rule_id": "r1", "agents": []}, entries=[])
        host._conversation_history = [{"role": "user", "content": "the lamp is light.desk"}]
        await host.delete_pipeline_rule("r1")

        await host._run_planner("coordinate: use it")

        assert "light.desk" in host.spawned[-1]["task"]
        assert "door opens" not in host.spawned[-1]["task"]

    async def test_a_rule_with_no_request_is_noted_without_one(self) -> None:
        host = _rule_host({"rule_id": "r1", "agents": [], "task": ""}, entries=[])

        await host.delete_pipeline_rule("r1")

        assert "asked for" not in host._conversation_history[0]["content"]

    async def test_an_unknown_rule_leaves_no_note(self) -> None:
        host = _host()

        await host.delete_pipeline_rule("nope")

        assert host._conversation_history == []

    async def test_an_unknown_rule_is_reported(self) -> None:
        assert await _host().delete_pipeline_rule("nope") == "No rule found with id 'nope'."

    async def test_its_agents_are_deleted_here_and_on_a_node(self) -> None:
        host = _rule_host(
            {"rule_id": "r1", "agents": ["door-watcher", "cam"]},
            entries=[_entry("door-watcher"), _entry("cam", "pi")],
        )

        reply = await host.delete_pipeline_rule("r1")

        why = "pipeline rule 'r1' deleted"
        assert host.deleted == [("door-watcher", "", why), ("cam", "pi", why)]
        assert host.get_pipeline_rules() == {}
        assert reply == (
            "Rule 'r1' deleted. Deleted agents: door-watcher, cam@pi.\n"
            "Rule was: when the door opens notify me"
        )

    async def test_an_agent_no_rule_created_is_kept(self) -> None:
        host = _rule_host(
            {"rule_id": "r1", "agents": ["thermometer", "collector", "far"]},
            entries=[_entry("thermometer", "pi", by_rule=False)],
            running=["collector"],
        )
        host.on_nodes["far"] = "pi"

        reply = await host.delete_pipeline_rule("r1")

        assert host.deleted == []
        assert "Deleted agents: none." in reply
        for name in ("thermometer", "collector", "far"):
            assert f"{name} (not created by a rule)" in reply

    async def test_of_a_shared_name_only_the_rules_own_is_deleted(self) -> None:
        host = _rule_host(
            {"rule_id": "r1", "agents": ["counter"]},
            entries=[_entry("counter", by_rule=False), _entry("counter", "pi")],
            running=["counter"],
        )

        await host.delete_pipeline_rule("r1")

        assert _deleted(host) == [("counter", "pi")]

    async def test_a_shared_agent_goes_with_the_last_rule_using_it(self) -> None:
        host = _rule_host(
            {"rule_id": "r1", "agents": ["filter"]},
            {"rule_id": "r2", "agents": ["filter"]},
            entries=[_entry("filter")],
        )

        first = await host.delete_pipeline_rule("r1")
        assert host.deleted == []
        assert "Kept: filter (rule 'r2' uses it)." in first

        await host.delete_pipeline_rule("r2")
        assert _deleted(host) == [("filter", "")]

    async def test_a_shared_agent_goes_when_both_rules_are_deleted_at_once(self) -> None:
        host = _rule_host(
            {"rule_id": "r1", "agents": ["filter", "one"]},
            {"rule_id": "r2", "agents": ["filter", "two"]},
            entries=[_entry("filter"), _entry("one"), _entry("two")],
        )
        delete = host.delete_spawned_agent

        async def _slowly(name: str, node: str | None = None, *, reason: str = "") -> None:
            await asyncio.sleep(0)
            await delete(name, node, reason=reason)

        host.delete_spawned_agent = _slowly

        await asyncio.gather(host.delete_pipeline_rule("r1"), host.delete_pipeline_rule("r2"))

        assert sorted(name for name, _node in _deleted(host)) == ["filter", "one", "two"]
        assert host.get_pipeline_rules() == {}

    @pytest.mark.parametrize("source", [None, "pipeline"])
    async def test_an_agent_found_nowhere_is_said_to_be_gone(self, source: str | None) -> None:
        host = _rule_host({"rule_id": "r1", "agents": ["ghost"], "source": source}, entries=[])

        reply = await host.delete_pipeline_rule("r1")

        assert host.deleted == []
        assert "Already gone: ghost." in reply

    async def test_a_rule_saved_meanwhile_is_not_lost(self) -> None:
        host = _rule_host({"rule_id": "r1", "agents": ["a"]}, entries=[_entry("a")])
        delete = host.delete_spawned_agent

        async def _while_saving(name: str, node: str | None = None, *, reason: str = "") -> None:
            host._store[PIPELINE_RULES_KEY] = {
                **host.get_pipeline_rules(),
                "r2": {"rule_id": "r2", "agents": []},
            }
            await delete(name, node, reason=reason)

        host.delete_spawned_agent = _while_saving

        await host.delete_pipeline_rule("r1")

        assert list(host.get_pipeline_rules()) == ["r2"]


class TestDeletingAPipelineDeclaredInCode:
    """Its agents are its own though nothing marks them, and it has no entries for them."""

    async def test_its_agents_are_deleted_wherever_they_are(self) -> None:
        host = _rule_host(
            {"rule_id": "imu", "agents": ["detect", "moved", "heard"], "source": "pipeline"},
            entries=[_entry("moved", "pi", by_rule=False)],
            running=["detect"],
        )
        host.on_nodes["heard"] = "opi"

        reply = await host.delete_pipeline_rule("imu")

        assert _deleted(host) == [("detect", ""), ("moved", "pi"), ("heard", "opi")]
        assert "Deleted agents: detect, moved@pi, heard@opi." in reply

    async def test_one_waiting_to_be_restarted_is_deleted(self) -> None:
        host = _rule_host(
            {"rule_id": "imu", "agents": ["detect"], "source": "pipeline"}, entries=[]
        )
        supervisor = SimpleNamespace(supervises=lambda name: name == "detect")
        setattr(host._registry, "_supervisor_ref", supervisor)

        await host.delete_pipeline_rule("imu")

        assert _deleted(host) == [("detect", "")]

    async def test_one_other_rules_use_goes_with_the_last_of_them(self) -> None:
        host = _rule_host(
            {"rule_id": "imu", "agents": ["detect"], "source": "pipeline"},
            {"rule_id": "r1", "agents": ["detect"]},
            {"rule_id": "r2", "agents": ["detect"]},
            entries=[],
            running=["detect"],
        )

        await host.delete_pipeline_rule("imu")
        await host.delete_pipeline_rule("r1")
        assert host.deleted == []

        await host.delete_pipeline_rule("r2")
        assert _deleted(host) == [("detect", "")]

    async def test_a_protected_one_is_kept_and_the_rest_go(self) -> None:
        host = _rule_host(
            {"rule_id": "imu", "agents": ["guard", "detect"], "source": "pipeline"},
            entries=[],
            running=["guard", "detect"],
        )
        host.protected.add("guard")

        reply = await host.delete_pipeline_rule("imu")

        assert _deleted(host) == [("detect", "")]
        assert "Kept: guard (protected)." in reply


class TestPlanExpiry:
    def test_a_pending_plan_older_than_a_day_expires_on_read(self) -> None:
        host = _host()
        host.save_pending_plan(
            {"plan_id": "old", "status": "pending", "created_at": time.time() - 2 * 86400}
        )
        host.update_plan_status("missing", "approved")

        assert host.get_pending_plans()["old"]["status"] == "expired"
