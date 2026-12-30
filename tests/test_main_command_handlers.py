# SPDX-License-Identifier: Apache-2.0
"""What main's slash commands say and do, handler by handler.

The handlers reach main only through `CommandContext.actor`, so a stand-in
that answers the few calls each one makes is enough to pin the reply text and
the effect. Dispatch itself — which spelling reaches which handler — is covered
where the registry is.

The commands that change something check before they act: a remote agent is
told to its node rather than stopped locally, an agent that is not stopped is
not started, and a plan that is not pending cannot be approved twice.
"""

import time
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from wactorz._version import __version__
from wactorz.agents.main.actor import MainActor
from wactorz.agents.main.commands import agents as agent_cmds
from wactorz.agents.main.commands import info, state
from wactorz.agents.main.commands import nodes as node_cmds
from wactorz.agents.main.commands import packages as package_cmds
from wactorz.agents.main.commands.dispatch import CommandContext
from wactorz.agents.main.planning import PENDING_PLANS_KEY
from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.agents.main.stop_start import Outcome
from wactorz.config import CONFIG
from wactorz.core import topic_bus
from wactorz.core.actor import Actor, ActorState, derive_actor_id
from wactorz.core.topic_bus import TopicBus, TopicContract


class _Agent:
    def __init__(self, name: str, state: ActorState = ActorState.RUNNING) -> None:
        self.name = name
        self.actor_id = f"id-{name}"
        self.state = state
        self.commands: list[str] = []
        self.accept = True
        self.error: Exception | None = None

    async def apply_command(self, command: str) -> bool:
        self.commands.append(command)
        if self.error:
            raise self.error
        return self.accept


class _BreaksOnRestart(Actor):
    """A real actor whose own setup raises once `broken` is set."""

    broken = False

    async def on_start(self) -> None:
        if self.broken:
            raise RuntimeError("setup crashed")

    async def handle_message(self, message: Any) -> None:  # pragma: no cover - never delivered
        return None


class _Registry:
    def __init__(self, *agents: _Agent) -> None:
        self._agents = list(agents)
        self.unregistered: list[str] = []

    def all_actors(self) -> list[_Agent]:
        return list(self._agents)

    def find_by_name(self, name: str) -> _Agent | None:
        return next((a for a in self._agents if a.name == name), None)

    async def unregister(self, actor_id: str) -> None:
        self.unregistered.append(actor_id)


class _Nodes:
    def __init__(self, online: list[str]) -> None:
        self._online = online
        self.forgotten: list[str] = []

    def online_names(self) -> list[str]:
        return list(self._online)

    def forget(self, node_name: str) -> None:
        self.forgotten.append(node_name)


class _Main:
    """The parts of MainActor the command handlers call."""

    name = "main"

    def __init__(self) -> None:
        self._registry: _Registry | None = _Registry()
        self._store: dict[str, Any] = {}
        self._history_summary = ""
        self._mqtt_client: Any = None
        self._agent_manifests: dict[str, Any] = {}
        self._known_nodes: dict[str, Any] = {}
        self.nodes = _Nodes([])
        self.spawn_registry: dict[str, dict[str, Any]] = {}
        self.pipeline_rules: dict[str, dict[str, Any]] = {}
        self.node_list: list[dict[str, Any]] = []
        self.topic_list: list[dict[str, Any]] = []
        self.capability_list: list[dict[str, Any]] = []
        self.calls: list[tuple[str, Any]] = []
        self.published: list[tuple[str, Any]] = []
        self.migrate_result: Any = {"success": True, "message": "moved"}
        self.delete_error: Exception | None = None
        #: What main answers a stop, start or restart of an agent on a node.
        self.on_node: Outcome = Outcome(True, "sent")
        self.installer_result: Any = {"success": True, "output": "up 3 days", "exit_code": 0}

    # memory
    def persist(self, key: str, value: Any) -> None:
        self._store[key] = value

    def recall(self, key: str, default: Any = None) -> Any:
        return self._store.get(key, default)

    def get_user_facts(self) -> dict[str, Any]:
        return dict(self._store.get("_user_facts", {}))

    def _rebuild_system_prompt(self) -> None:
        self.calls.append(("rebuild", None))

    def _inject_user_facts_into_prompt(self) -> None:
        self.calls.append(("inject", None))

    # rules and plans
    def get_pipeline_rules(self) -> dict[str, dict[str, Any]]:
        return self.pipeline_rules

    async def delete_pipeline_rule(self, rule_id: str) -> str:
        return f"deleted {rule_id}"

    def get_pending_plans(self) -> dict[str, dict[str, Any]]:
        return self._store.get(PENDING_PLANS_KEY, {})

    async def _execute_pending_plan(self, plan: dict[str, Any]) -> str:
        return f"executed {plan['plan_id']}"

    def _reject_pending_plan(self, plan: dict[str, Any]) -> str:
        return f"rejected {plan['plan_id']}"

    def _format_plan_proposal(self, plan: dict[str, Any]) -> str:
        return f"Proposal {plan['plan_id']}"

    # listings
    def list_nodes(self) -> list[dict[str, Any]]:
        return self.node_list

    def list_topics(self, keyword: str = "") -> list[dict[str, Any]]:
        self.calls.append(("topics", keyword))
        return self.topic_list

    def list_capabilities(self, keyword: str = "") -> list[dict[str, Any]]:
        return self.capability_list

    # agents
    def _get_spawn_registry(self) -> SpawnRegistry:
        return SpawnRegistry.from_names(self.spawn_registry)

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None:
        self.published.append((topic, payload))

    def _remove_from_spawn_registry(
        self, name: str, node: str | None = None, *, actor_id: str | None = None
    ) -> None:
        self.spawn_registry.pop(name)

    async def _clear_agent_manifest(self, name: str, actor_id: str | None = None) -> None:
        self.calls.append(("clear manifest", (name, actor_id)))

    async def settle_withdrawals(self, node: str, running: set[str]) -> None:
        self.calls.append(("settle", (node, running)))

    async def _spawn_from_config(self, config: dict[str, Any], **kwargs: Any) -> None:
        self.calls.append(("spawn", (config, kwargs)))

    async def migrate_agent(self, name: str, node: str, *, force: bool = False) -> Any:
        self.calls.append(("migrate", (name, node, force)))
        if isinstance(self.migrate_result, Exception):
            raise self.migrate_result
        return self.migrate_result

    async def delete_spawned_agent(self, name: str, node: str | None = None) -> None:
        if self.delete_error:
            raise self.delete_error
        self.calls.append(("delete", name))

    def _record_agent_deletion(self, name: str, reason: str = "") -> None:
        self.calls.append(("record", (name, reason)))

    async def stop_agent_on_node(
        self, name: str, node: str, actor_id: str | None = None
    ) -> Outcome:
        self.calls.append(("stop on node", (name, node, actor_id)))
        return self.on_node

    async def start_agent_on_node(
        self, name: str, node: str, actor_id: str | None = None
    ) -> Outcome:
        self.calls.append(("start on node", (name, node, actor_id)))
        return self.on_node

    async def restart_agent_on_node(
        self, name: str, node: str, actor_id: str | None = None
    ) -> Outcome:
        self.calls.append(("restart on node", (name, node, actor_id)))
        return self.on_node

    async def delegate_to_installer(self, payload: dict[str, Any], timeout: float = 0) -> Any:
        self.calls.append(("installer", payload))
        return self.installer_result


@pytest.fixture(name="main")
def main_fixture() -> _Main:
    return _Main()


def _ctx(main: _Main) -> CommandContext:
    return CommandContext(actor=cast(MainActor, main))


class TestMemory:
    async def test_facts_are_shown_grouped_with_the_summary(self, main: _Main) -> None:
        main._store["_user_facts"] = {
            "pref_name": "Ada",
            "device_lamp": "light.hall",
            "policy_quiet": "after 22:00",
            "legacy": "x",
        }
        main._history_summary = "s" * 400

        text = await state.manage_memory(_ctx(main), "")

        assert "User facts (4):" in text
        assert "  [Preferences & identity]\n    name: Ada" in text
        assert "  [Devices & setup]\n    lamp: light.hall" in text
        assert "  [Standing policies]\n    quiet: after 22:00" in text
        assert "  [Other / legacy]\n    legacy: x" in text
        assert "s" * 300 + "..." in text

    async def test_nothing_stored_says_so(self, main: _Main) -> None:
        text = await state.manage_memory(_ctx(main), "")

        assert "No user facts stored yet." in text
        assert "No conversation summary yet." in text

    async def test_clear_wipes_facts_and_summary(self, main: _Main) -> None:
        main._store["_user_facts"] = {"pref_name": "Ada"}
        main._history_summary = "old"

        text = await state.manage_memory(_ctx(main), "clear")

        assert text.startswith("Memory cleared")
        assert main._store["_user_facts"] == {}
        assert main._history_summary == ""
        assert ("rebuild", None) in main.calls

    async def test_forget_removes_one_fact(self, main: _Main) -> None:
        main._store["_user_facts"] = {"pref_name": "Ada", "pref_tz": "UTC"}

        assert await state.manage_memory(_ctx(main), "forget pref_name") == "Forgotten: 'pref_name'"
        assert main._store["_user_facts"] == {"pref_tz": "UTC"}
        assert (
            await state.manage_memory(_ctx(main), "forget nope") == "No fact found with key 'nope'."
        )


class TestRules:
    async def test_no_rules_suggests_how_to_make_one(self, main: _Main) -> None:
        assert (await state.show_rules(_ctx(main), "")).startswith("No pipeline rules active.")

    async def test_rules_are_listed_with_which_agents_are_running(self, main: _Main) -> None:
        main._registry = _Registry(_Agent("door-watcher"))
        main.pipeline_rules = {
            "r2": {"task": "second", "agents": ["gone"], "created_at": 0},
            "r1": {"task": "first", "agents": ["door-watcher", "notifier"], "created_at": 1},
        }

        text = await state.show_rules(_ctx(main), "")

        assert text.index("[r2]") < text.index("[r1]")
        assert "🟢 [r1] — first" in text
        assert "   stopped : notifier" in text
        assert "🔴 [r2] — second" in text
        assert "   created : unknown" in text

    async def test_delete_is_handed_to_main(self, main: _Main) -> None:
        assert await state.delete_rule(_ctx(main), "r1") == "deleted r1"

    async def test_clear_plans_empties_the_cache(self, main: _Main) -> None:
        main._store["_plan_cache"] = {"k": {}}

        assert await state.clear_plans(_ctx(main), "") == "Plan cache cleared."
        assert main._store["_plan_cache"] == {}

    async def test_a_failing_clear_is_reported(
        self, main: _Main, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _refuse(*_args: Any) -> None:
            raise OSError("read-only")

        monkeypatch.setattr(main, "persist", _refuse)

        assert await state.clear_plans(_ctx(main), "") == "Failed to clear plan cache: read-only"


class TestPlans:
    @staticmethod
    def _plans(main: _Main) -> None:
        now = time.time()
        main._store[PENDING_PLANS_KEY] = {
            "p1": {
                "plan_id": "p1",
                "status": "pending",
                "task": "when the door opens",
                "created_at": now,
                "envelope": {
                    "plan": [
                        {"name": "watcher", "spawn_config": {"code": "x" * 2100}},
                        {"name": "native", "spawn_config": {}},
                    ]
                },
            },
            "p2": {"plan_id": "p2", "status": "approved", "task": "old", "created_at": now - 5},
            "p3": {"plan_id": "p3", "status": "weird", "task": "odd", "created_at": now - 9},
        }

    async def test_the_list_shows_pending_and_recent_resolved(self, main: _Main) -> None:
        self._plans(main)

        text = await state.manage_plans(_ctx(main), "")

        assert "**Pending plans (1)**" in text
        assert "`p1` (2 agent(s)," in text
        assert "✅ `p2` (approved) — old" in text
        assert "? `p3` (weird) — odd" in text

    async def test_no_plans_says_so(self, main: _Main) -> None:
        assert await state.manage_plans(_ctx(main), "") == "No pending plans."

    async def test_show_prints_each_agents_code_truncated(self, main: _Main) -> None:
        self._plans(main)

        text = await state.manage_plans(_ctx(main), "show p1")

        assert text.startswith("Proposal p1")
        assert "--- watcher ---" in text
        assert "... (100 more chars truncated)" in text
        assert "(no code — pre-built type)" in text
        assert await state.manage_plans(_ctx(main), "show nope") == "No plan with id `nope`."

    async def test_approve_and_reject_only_a_pending_plan(self, main: _Main) -> None:
        self._plans(main)
        ctx = _ctx(main)

        assert await state.manage_plans(ctx, "approve p1") == "executed p1"
        assert await state.manage_plans(ctx, "reject p1") == "rejected p1"
        assert (
            await state.manage_plans(ctx, "approve p2") == "Plan `p2` is `approved`, not pending."
        )
        assert await state.manage_plans(ctx, "reject nope") == "No plan with id `nope`."

    async def test_clear_keeps_only_pending_plans(self, main: _Main) -> None:
        self._plans(main)

        text = await state.manage_plans(_ctx(main), "clear")

        assert text == "Cleared 2 resolved plan(s). 1 still pending."
        assert list(main._store[PENDING_PLANS_KEY]) == ["p1"]


class TestWebhooks:
    @pytest.fixture(autouse=True)
    def _no_env_webhook(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(state, "CONFIG", replace(CONFIG, discord_webhook_url=""))

    async def test_nothing_stored_explains_how_to_store_one(self, main: _Main) -> None:
        assert (await state.manage_webhooks(_ctx(main), "")).startswith("No notification URLs")

    async def test_a_url_is_stored_and_listed(self, main: _Main) -> None:
        ctx = _ctx(main)

        saved = await state.manage_webhooks(ctx, "Slack https://hooks.slack.com/x")
        listed = await state.manage_webhooks(ctx, "")

        assert saved == "Saved slack webhook URL. Pipelines will use it automatically."
        assert listed == "Stored notification URLs:\n  slack: https://hooks.slack.com/x"

    async def test_a_service_without_a_url_gets_usage(self, main: _Main) -> None:
        assert (await state.manage_webhooks(_ctx(main), "discord")).startswith("Usage:")


class TestHelpAndNodes:
    async def test_help_lists_every_group(self, main: _Main) -> None:
        text = await info.show_help(_ctx(main), "")

        for heading in ("**Agents**", "**Nodes**", "**Memory**", "**Notifications**"):
            assert heading in text

    async def test_nodes_lists_local_then_remote(self, main: _Main) -> None:
        main._registry = _Registry(_Agent("weather"), _Agent("main"))
        main.node_list = [
            {"node": "rpi-b", "online": False, "agents": [], "last_seen": time.time() - 90},
            {"node": "rpi-a", "online": True, "agents": ["cam"], "last_seen": time.time()},
        ]

        text = await info.show_nodes(_ctx(main), "")

        lines = text.splitlines()
        assert "agents: @main, @weather" in lines[1]
        assert lines[2].lstrip().startswith("rpi-a")
        assert "🔴 offline  |  v? (older runtime)  |  agents: (no agents)" in lines[3]
        assert text.endswith("To remove a remote node: /nodes remove <node-name>")

    async def test_nodes_say_their_version_and_whether_it_matches(self, main: _Main) -> None:
        main._registry = None
        main.node_list = [
            {
                "node": "same",
                "online": True,
                "agents": [],
                "last_seen": time.time(),
                "version": __version__,
            },
            {
                "node": "behind",
                "online": True,
                "agents": [],
                "last_seen": time.time(),
                "version": "0.0.1",
            },
        ]

        text = await info.show_nodes(_ctx(main), "")

        rows = {line.split()[0]: line for line in text.splitlines()[1:] if line.strip()}
        assert f"v{__version__}" in rows["local"]
        assert f"|  v{__version__}  |" in rows["same"]
        assert "v0.0.1 ≠ server, redeploy" in rows["behind"]

    async def test_an_online_node_says_how_close_it_is_to_running_out(self, main: _Main) -> None:
        main._registry = None
        main.node_list = [
            {
                "node": "rpi",
                "online": True,
                "agents": [],
                "last_seen": time.time(),
                "cpu_pct": 12.4,
                "load_1m": 0.5,
                "mem_free_mb": 700,
                "disk_free_mb": 3277,
                "temp_c": 61.0,
                "throttled": ["under_voltage"],
            }
        ]

        text = await info.show_nodes(_ctx(main), "")

        assert (
            "cpu 12% · load 0.50 · 700 MB memory free · 3.2 GB disk free · 61°C · ⚠ under voltage"
        ) in text

    async def test_a_reading_the_node_did_not_send_is_left_out(self, main: _Main) -> None:
        # Not shown as zero: "0 MB free" would read as a node about to fall over.
        main._registry = None
        main.node_list = [
            {"node": "old", "online": True, "agents": [], "last_seen": time.time(), "cpu_pct": 3.0}
        ]

        text = await info.show_nodes(_ctx(main), "")

        assert "cpu 3%  |  last heartbeat" in text
        assert "free" not in text

    async def test_an_offline_nodes_last_readings_are_not_shown(self, main: _Main) -> None:
        main._registry = None
        main.node_list = [
            {
                "node": "gone",
                "online": False,
                "agents": [],
                "last_seen": time.time() - 90,
                "mem_free_mb": 700,
            }
        ]

        text = await info.show_nodes(_ctx(main), "")

        assert "memory free" not in text

    async def test_a_node_says_what_its_machine_is_beneath_its_row(self, main: _Main) -> None:
        main._registry = None
        main.node_list = [
            {
                "node": "rpi",
                "online": False,
                "agents": [],
                "last_seen": time.time() - 90,
                "manifest": {
                    "manifest_v": 1,
                    "model": "Raspberry Pi 5 Model B Rev 1.0",
                    "arch": "aarch64",
                    "os_release": "Debian GNU/Linux 12 (bookworm)",
                    "python": "3.12.3",
                    "cpu_count": 4,
                    "ram_total_mb": 8064,
                    "container": False,
                    "gpu": [{"kind": "hailo", "name": "Hailo"}],
                    "devices": ["bluetooth", "gpio"],
                },
            }
        ]

        lines = (await info.show_nodes(_ctx(main), "")).splitlines()

        # Shown offline too: what the machine is does not change while it is away.
        row = next(i for i, line in enumerate(lines) if line.lstrip().startswith("rpi"))
        assert lines[row + 1].strip() == (
            "Raspberry Pi 5 Model B Rev 1.0 · aarch64 · Debian GNU/Linux 12 (bookworm) · "
            "Python 3.12.3 · 4 CPUs · 7.9 GB memory · Hailo · bluetooth, gpio"
        )

    async def test_a_field_that_is_not_a_number_is_left_out(self, main: _Main) -> None:
        main._registry = None
        main.node_list = [
            {
                "node": "odd",
                "online": True,
                "agents": [],
                "last_seen": time.time(),
                "manifest": {"manifest_v": 1, "arch": "aarch64", "cpu_count": True},
            }
        ]

        text = await info.show_nodes(_ctx(main), "")

        assert "aarch64" in text
        assert "CPUs" not in text

    async def test_a_node_without_a_manifest_has_no_machine_line(self, main: _Main) -> None:
        main._registry = None
        main.node_list = [{"node": "old", "online": True, "agents": [], "last_seen": time.time()}]

        lines = (await info.show_nodes(_ctx(main), "")).splitlines()

        row = next(i for i, line in enumerate(lines) if line.lstrip().startswith("old"))
        assert lines[row + 1].startswith("To remove")

    async def test_removing_a_node_clears_its_retained_manifest(self, main: _Main) -> None:
        # Left retained, it would describe a machine that is gone to every main
        # that connects afterwards.
        await node_cmds.remove_node(_ctx(main), "rpi")

        assert ("nodes/rpi/manifest", b"") in main.published
        assert main.nodes.forgotten == ["rpi"]

    async def test_removing_a_node_leaves_no_trace_of_its_agents(self, main: _Main) -> None:
        # The node may be gone for good, so nothing on it will take back the
        # manifests: main does, and the agents leave the dashboard with them.
        main.spawn_registry = {"cam": {"node": "rpi"}, "fan": {"node": "nuc"}}
        (cam,) = main._get_spawn_registry().on_node("rpi")

        reply = await node_cmds.remove_node(_ctx(main), "rpi")

        assert "Cleared 1 agent(s): cam" in reply
        assert list(main.spawn_registry) == ["fan"]
        assert ("clear manifest", ("cam", cam["actor_id"])) in main.calls
        assert ("record", ("cam", "node 'rpi' was removed")) in main.calls
        assert ("settle", ("rpi", set())) in main.calls

    async def test_no_remote_nodes_suggests_deploying_one(self, main: _Main) -> None:
        main._registry = None

        text = await info.show_nodes(_ctx(main), "")

        assert "agents: (none)" in text
        assert "deploy one with /deploy" in text


class TestTopicsAndMqtt:
    async def test_topics_strip_call_syntax_and_list_publishers(self, main: _Main) -> None:
        main.topic_list = [
            {"topic": "sensors/t", "agents": [{"name": "thermo", "node": "rpi"}, {"name": "sim"}]}
        ]

        text = await info.show_topics(_ctx(main), "(temp)")

        assert ("topics", "temp") in main.calls
        assert text.startswith("Known MQTT topics matching 'temp':")
        assert "← thermo (rpi), sim" in text

    @pytest.mark.parametrize(
        ("keyword", "fragment"), [("", "No topics found."), ("x", "matching 'x'")]
    )
    async def test_no_topics_explains_when_they_appear(
        self, main: _Main, keyword: str, fragment: str
    ) -> None:
        assert fragment in await info.show_topics(_ctx(main), keyword)

    async def test_mqtt_without_a_client(self, main: _Main) -> None:
        assert await info.show_mqtt_status(_ctx(main), "") == "MQTT publisher not initialised."

    async def test_mqtt_status_warns_about_a_queue(self, main: _Main) -> None:
        class _Client:
            connected = False
            queue_depth = 3
            _client_id = "wactorz-pub-x"
            _db_path = "/state/outbox.db"

        main._mqtt_client = _Client()

        text = await info.show_mqtt_status(_ctx(main), "")

        assert "🔴 connected   : False" in text
        assert "client_id   : wactorz-pub-x" in text
        assert "⚠️  3 message(s) queued" in text


class TestBus:
    async def test_no_bus(self, main: _Main, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(topic_bus, "_topic_bus", None)

        assert await info.show_bus(_ctx(main), "") == "TopicBus not initialised."

    async def test_contracts_and_wiring_are_listed(
        self, main: _Main, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bus = TopicBus()
        bus.register_contract(
            TopicContract(name="thermo", publishes=["t/1"], node="rpi", triggers_when={"hot": True})
        )
        bus.register_contract(TopicContract(name="fan", subscribes=["t/#"]))
        monkeypatch.setattr(topic_bus, "_topic_bus", bus)

        text = await info.show_bus(_ctx(main), "")

        assert "agents with contracts : 2" in text
        assert "  [thermo] on rpi\n    publishes : t/1\n    triggers  : {'hot': True}" in text
        assert "    subscribes: t/#" in text
        assert "  thermo → fan  via t/1" in text

    async def test_a_broken_bus_is_reported(
        self, main: _Main, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _broken() -> TopicBus:
            raise RuntimeError("corrupt")

        monkeypatch.setattr(topic_bus, "get_topic_bus", _broken)

        assert await info.show_bus(_ctx(main), "") == "TopicBus error: corrupt"


class TestRegistryDiagnostic:
    async def test_agreeing_sources_report_consistency(self, main: _Main) -> None:
        main._registry = _Registry(_Agent("weather"), _Agent("main"))
        main.spawn_registry = {"weather": {"node": ""}}
        main._agent_manifests = {"weather": {}}

        text = await info.show_registry(_ctx(main), "")

        assert "    weather  (RUNNING)" in text
        assert "    weather  on local" in text
        assert "✅ All three sources agree" in text

    async def test_every_kind_of_disagreement_is_named(self, main: _Main) -> None:
        main._registry = _Registry(_Agent("adhoc"))
        main.spawn_registry = {"missing": {"node": ""}, "remote": {"node": "rpi"}}
        main._agent_manifests = {"ghost": {"node": "old"}, "cam": {}}
        main._known_nodes = {"rpi": {"agents": ["cam"]}}

        text = await info.show_registry(_ctx(main), "")

        assert "'adhoc' is RUNNING but NOT in spawn registry" in text
        assert "'missing' is in spawn registry but NOT running locally" in text
        assert "'ghost' is in manifest cache but nowhere else" in text
        assert "'remote' assigned to node 'rpi' which is OFFLINE" in text
        assert "    ghost  on old" in text

    async def test_empty_sources_say_none(self, main: _Main) -> None:
        main._registry = None

        text = await info.show_registry(_ctx(main), "")

        assert text.count("    (none)") == 3


class TestMigrate:
    async def test_too_few_arguments_shows_usage(self, main: _Main) -> None:
        assert (await agent_cmds.migrate_agent_cmd(_ctx(main), "sensor")).startswith("Usage:")

    @pytest.mark.parametrize(
        ("result", "reply"),
        [
            ({"success": True, "message": "moved"}, "[OK] moved"),
            ({"success": False}, "[FAIL] {'success': False}"),
            (RuntimeError("node offline"), "Migrate failed: node offline"),
        ],
    )
    async def test_the_outcome_is_reported(self, main: _Main, result: Any, reply: str) -> None:
        main.migrate_result = result

        assert await agent_cmds.migrate_agent_cmd(_ctx(main), "sensor rpi") == reply

    async def test_an_address_names_the_agent_it_moves(self, main: _Main) -> None:
        main.migrate_result = {"success": True, "message": "moved"}
        main.spawn_registry = {"sensor": {"node": "pc"}}

        await agent_cmds.migrate_agent_cmd(_ctx(main), "sensor@pc rpi")

        # The move takes the address: which agent of the name, it decides there.
        assert ("migrate", ("sensor@pc", "rpi", False)) in main.calls

    @pytest.mark.parametrize(
        ("argument", "force"),
        [("sensor rpi", False), ("sensor rpi --force", True), ("--force sensor rpi", True)],
    )
    async def test_force_is_passed_on_wherever_it_is_written(
        self, main: _Main, argument: str, force: bool
    ) -> None:
        main.migrate_result = {"success": True, "message": "moved"}

        await agent_cmds.migrate_agent_cmd(_ctx(main), argument)

        assert ("migrate", ("sensor", "rpi", force)) in main.calls


class TestRestart:
    async def test_a_name_is_required(self, main: _Main) -> None:
        assert (
            await agent_cmds.restart_agent(_ctx(main), "") == "Usage: /agents restart <agent-name>"
        )

    async def test_an_agent_on_a_node_is_restarted_through_main(self, main: _Main) -> None:
        main.spawn_registry = {"cam": {"node": "rpi"}}
        main.on_node = Outcome(True, "Restart sent to 'cam' on node 'rpi'.")

        text = await agent_cmds.restart_agent(_ctx(main), "cam")

        # By the id main keeps it under, which says which agent of the name is meant.
        assert main.calls == [("restart on node", ("cam", "rpi", derive_actor_id("cam")))]
        assert text == "Restart sent to 'cam' on node 'rpi'."
        assert main.published == []

    async def test_the_full_address_restarts_the_agent_on_that_node(self, main: _Main) -> None:
        main.spawn_registry = {"cam": {"node": "rpi"}}

        await agent_cmds.restart_agent(_ctx(main), "cam@rpi")

        assert main.calls == [("restart on node", ("cam", "rpi", derive_actor_id("cam")))]

    async def test_an_address_naming_another_node_acts_on_nothing(self, main: _Main) -> None:
        # Typed for an agent on the PC, it must not restart the Pi's.
        main.spawn_registry = {"cam": {"node": "rpi"}}

        text = await agent_cmds.restart_agent(_ctx(main), "cam@pc")

        assert text == "'cam' is on 'rpi', not on 'pc'."
        assert main.published == []

    async def test_an_address_on_a_node_that_keeps_no_such_agent_acts_on_nothing(
        self, main: _Main
    ) -> None:
        text = await agent_cmds.stop_agent(_ctx(main), "weather@pc")

        assert text == "No agent 'weather' is kept on node 'pc'."
        assert main.published == []

    async def test_an_agent_on_main_is_named_by_any_of_mains_names(self, main: _Main) -> None:
        running = _Agent("weather")
        main._registry = _Registry(running)
        main.spawn_registry = {"weather": {"type": "native", "node": ""}}

        assert await agent_cmds.restart_agent(_ctx(main), "weather@local") == (
            "Agent 'weather' restarted locally."
        )

    async def test_an_unknown_local_agent_is_refused(self, main: _Main) -> None:
        text = await agent_cmds.restart_agent(_ctx(main), "ghost")

        assert text == "Agent 'ghost' not found locally."
        main._registry = None
        assert (
            await agent_cmds.restart_agent(_ctx(main), "ghost")
            == "Agent 'ghost' not found locally."
        )

    async def test_an_agent_handed_in_by_code_is_stopped_and_started_in_place(
        self, main: _Main
    ) -> None:
        # Running, but kept nowhere: `run(agents=...)` hands it to the system
        # without a spawn config, so there is nothing to build a new one from.
        running = _Agent("detector")
        registry = _Registry(running)
        main._registry = registry

        text = await agent_cmds.restart_agent(_ctx(main), "detector")

        assert text == "Agent 'detector' restarted locally."
        assert running.commands == ["stop", "start"]
        assert registry.unregistered == []
        assert [c for c in main.calls if c[0] == "spawn"] == []

    async def test_a_stopped_one_is_only_started(self, main: _Main) -> None:
        stopped = _Agent("detector", ActorState.STOPPED)
        main._registry = _Registry(stopped)

        assert await agent_cmds.restart_agent(_ctx(main), "detector") == (
            "Agent 'detector' restarted locally."
        )
        assert stopped.commands == ["start"]

    async def test_one_that_refuses_stop_is_left_running(self, main: _Main) -> None:
        essential = _Agent("monitor")
        essential.accept = False
        main._registry = _Registry(essential)

        text = await agent_cmds.restart_agent(_ctx(main), "monitor")

        assert text == "'monitor' refused stop (it may be essential), so it was not restarted."
        assert essential.commands == ["stop"]

    async def test_a_failed_start_says_it_stopped(self, main: _Main) -> None:
        class _FailsToStart(_Agent):
            async def apply_command(self, command: str) -> bool:
                self.commands.append(command)
                if command == "start":
                    raise RuntimeError("setup crashed")
                return True

        flaky = _FailsToStart("detector")
        main._registry = _Registry(flaky)

        text = await agent_cmds.restart_agent(_ctx(main), "detector")

        assert text == "'detector' stopped, but failed to start again: setup crashed"

    async def test_a_real_actor_whose_start_fails_is_left_stopped(
        self, main: _Main, tmp_path: Path
    ) -> None:
        # The fakes above stand in for apply_command; this is a real actor,
        # whose start marks it running before its own setup runs.
        flaky = _BreaksOnRestart(name="detector", persistence_dir=str(tmp_path))
        await flaky.start()
        flaky.broken = True
        main._registry = _Registry(cast(_Agent, flaky))
        try:
            text = await agent_cmds.restart_agent(_ctx(main), "detector")
            state_after, loops_after = flaky.state, list(flaky._tasks)
        finally:
            await flaky.stop()

        assert text == "'detector' stopped, but failed to start again: setup crashed"
        assert state_after == ActorState.STOPPED
        assert loops_after == []

    async def test_a_refused_start_says_it_stopped(self, main: _Main) -> None:
        class _RefusesStart(_Agent):
            async def apply_command(self, command: str) -> bool:
                self.commands.append(command)
                return command != "start"

        main._registry = _Registry(_RefusesStart("detector"))

        text = await agent_cmds.restart_agent(_ctx(main), "detector")

        assert text == "'detector' stopped, but refused start."

    async def test_main_does_not_restart_itself(self, main: _Main) -> None:
        main._registry = _Registry(cast(_Agent, main))

        text = await agent_cmds.restart_agent(_ctx(main), "main")

        assert text == "'main' cannot restart itself: it is running this command."

    async def test_a_local_agent_is_stopped_then_respawned_trusted(self, main: _Main) -> None:
        running = _Agent("weather")
        registry = _Registry(running)
        main._registry = registry
        main.spawn_registry = {"weather": {"type": "native", "node": ""}}

        text = await agent_cmds.restart_agent(_ctx(main), "weather")

        assert text == "Agent 'weather' restarted locally."
        assert running.commands == ["stop"]
        assert registry.unregistered == ["id-weather"]
        ((_kind, (config, kwargs)),) = [c for c in main.calls if c[0] == "spawn"]
        assert config["replace"] is True
        assert kwargs == {"save": True, "from_registry": True}


class TestStart:
    async def test_a_name_is_required(self, main: _Main) -> None:
        assert await agent_cmds.start_agent(_ctx(main), "") == "Usage: /start <agent-name>"

    async def test_an_agent_on_a_node_is_started_through_main(self, main: _Main) -> None:
        main.spawn_registry = {"cam": {"node": "rpi"}}
        main.on_node = Outcome(False, "'cam' was not started: node 'rpi' is not online.")

        text = await agent_cmds.start_agent(_ctx(main), "cam")

        assert main.calls == [("start on node", ("cam", "rpi", derive_actor_id("cam")))]
        # What main answered, a refusal included: nothing is claimed beyond it.
        assert text == "'cam' was not started: node 'rpi' is not online."

    async def test_without_a_registry_or_agent_it_says_so(self, main: _Main) -> None:
        assert await agent_cmds.start_agent(_ctx(main), "x") == "Agent 'x' not found locally."
        main._registry = None
        assert await agent_cmds.start_agent(_ctx(main), "x") == "No actor registry available."

    async def test_a_running_agent_is_not_started_again(self, main: _Main) -> None:
        main._registry = _Registry(_Agent("weather"))

        text = await agent_cmds.start_agent(_ctx(main), "weather")

        assert text == "Agent 'weather' is not stopped (state: RUNNING)."

    async def test_a_stopped_agent_is_started(self, main: _Main) -> None:
        stopped = _Agent("weather", ActorState.STOPPED)
        main._registry = _Registry(stopped)

        assert await agent_cmds.start_agent(_ctx(main), "weather") == "Agent 'weather' started."
        assert stopped.commands == ["start"]

    async def test_a_refused_or_failing_start_is_reported(self, main: _Main) -> None:
        stopped = _Agent("weather", ActorState.STOPPED)
        main._registry = _Registry(stopped)
        stopped.accept = False

        assert await agent_cmds.start_agent(_ctx(main), "weather") == "'weather' refused start."

        stopped.error = RuntimeError("setup crashed")
        text = await agent_cmds.start_agent(_ctx(main), "weather")

        assert text == "Failed to start 'weather': setup crashed"


class TestStopAndDelete:
    async def test_a_name_is_required(self, main: _Main) -> None:
        assert await agent_cmds.stop_agent(_ctx(main), "") == "Usage: /agents stop <agent-name>"

    @pytest.mark.parametrize("handler", [agent_cmds.delete_agent, agent_cmds.remove_agent])
    async def test_delete_goes_through_mains_permanent_delete(
        self, main: _Main, handler: Any
    ) -> None:
        text = await handler(_ctx(main), "weather")

        assert ("delete", "weather") in main.calls
        assert text.startswith("Agent 'weather' permanently deleted")

    async def test_a_failed_delete_is_reported(self, main: _Main) -> None:
        main.delete_error = RuntimeError("locked")

        text = await agent_cmds.delete_agent(_ctx(main), "weather")

        assert text == "Delete of 'weather' failed: locked"

    async def test_an_agent_on_a_node_is_stopped_through_main(self, main: _Main) -> None:
        main.spawn_registry = {"cam": {"node": "rpi"}}
        main.on_node = Outcome(True, "Stop sent to 'cam' on node 'rpi'.")

        text = await agent_cmds.stop_agent(_ctx(main), "cam")

        assert main.calls == [
            ("stop on node", ("cam", "rpi", derive_actor_id("cam"))),
            ("record", ("cam", "manually stopped via /agents on node 'rpi'")),
        ]
        assert text == "Stop sent to 'cam' on node 'rpi'."
        assert main.published == []

    async def test_a_stop_that_was_not_sent_is_not_recorded_as_one(self, main: _Main) -> None:
        main.spawn_registry = {"cam": {"node": "rpi"}}
        main.on_node = Outcome(False, "'cam' on node 'rpi' was not stopped: no broker")

        text = await agent_cmds.stop_agent(_ctx(main), "cam")

        assert [call for call, _ in main.calls] == ["stop on node"]
        assert text == "'cam' on node 'rpi' was not stopped: no broker"

    async def test_a_local_agent_is_stopped_and_recorded(self, main: _Main) -> None:
        running = _Agent("weather")
        main._registry = _Registry(running)

        text = await agent_cmds.stop_agent(_ctx(main), "weather")

        assert running.commands == ["stop"]
        assert text.startswith("Agent 'weather' stopped.")
        assert ("record", ("weather", "manually stopped via /agents")) in main.calls

    async def test_a_protected_agent_refuses(self, main: _Main) -> None:
        running = _Agent("monitor")
        running.accept = False
        main._registry = _Registry(running)

        text = await agent_cmds.stop_agent(_ctx(main), "monitor")

        assert text == "'monitor' refused stop (it may be protected or essential)."

    async def test_an_unknown_local_agent_is_not_found(self, main: _Main) -> None:
        assert (
            await agent_cmds.stop_agent(_ctx(main), "ghost") == "Agent 'ghost' not found locally."
        )


class TestListAgents:
    async def test_nothing_known_explains_when_agents_appear(self, main: _Main) -> None:
        assert "No agents found matching 'x'." in await agent_cmds.list_agents(_ctx(main), "x")

    async def test_each_agent_shows_its_state_and_schemas(self, main: _Main) -> None:
        main.capability_list = [
            {
                "name": "weather",
                "running": True,
                "spawnable": False,
                "node": "rpi",
                "description": "forecasts",
                "capabilities": ["weather"],
                "input_schema": {"city": "str"},
                "output_schema": {"temp": "float"},
            },
            {
                "name": "gmail",
                "running": False,
                "spawnable": True,
                "description": "mail",
                "capabilities": [],
                "input_schema": {},
                "output_schema": {},
            },
            {
                "name": "old",
                "running": False,
                "spawnable": False,
                "description": "stopped",
                "capabilities": [],
                "input_schema": {},
                "output_schema": {},
            },
        ]

        text = await agent_cmds.list_agents(_ctx(main), "")

        assert "🟢 [weather] on rpi" in text
        assert "    input       : {'city': 'str'}" in text
        assert "📦 [gmail]" in text
        assert "    spawnable   : yes — @catalog spawn gmail" in text
        assert "🔴 [old]" in text


class TestRunningACommandOnANode:
    """`/nodes run`: the one way free text reaches a node's shell, typed by the operator."""

    async def test_the_command_goes_to_the_installer_for_that_node(self, main: _Main) -> None:
        await node_cmds.run_on_node(_ctx(main), "rpi-kitchen df -h /home")

        assert main.calls == [
            (
                "installer",
                {"action": "node_run", "node_name": "rpi-kitchen", "command": "df -h /home"},
            )
        ]

    async def test_a_tab_after_the_node_separates_it_too(self, main: _Main) -> None:
        await node_cmds.run_on_node(_ctx(main), "rpi-kitchen\tuptime")

        assert main.calls == [
            ("installer", {"action": "node_run", "node_name": "rpi-kitchen", "command": "uptime"})
        ]

    async def test_its_output_is_the_reply(self, main: _Main) -> None:
        text = await node_cmds.run_on_node(_ctx(main), "rpi-kitchen uptime")

        assert "up 3 days" in text

    async def test_a_failure_says_so(self, main: _Main) -> None:
        main.installer_result = {"success": False, "error": "No deploy target configured"}

        text = await node_cmds.run_on_node(_ctx(main), "ghost uptime")

        assert "No deploy target configured" in text

    @pytest.mark.parametrize("argument", ["", "rpi-kitchen", "rpi-kitchen   "])
    async def test_without_a_node_and_a_command_it_says_how(
        self, main: _Main, argument: str
    ) -> None:
        text = await node_cmds.run_on_node(_ctx(main), argument)

        assert text.startswith("Usage: /nodes run")
        assert main.calls == []


class TestThePackagesInstalledWithoutAsking:
    """`/packages`: the operator's list, which neither the model nor an agent may change."""

    async def test_allowing_names_the_packages(self, main: _Main) -> None:
        main.installer_result = {"allowed": ["wactorz-unlisted-probe"], "refused": []}

        text = await package_cmds.manage_packages(_ctx(main), "allow wactorz-unlisted-probe, other")

        assert main.calls == [
            (
                "installer",
                {"action": "packages_allow", "packages": ["wactorz-unlisted-probe", "other"]},
            )
        ]
        assert "wactorz-unlisted-probe" in text

    async def test_a_name_that_is_not_one_is_said_to_be_refused(self, main: _Main) -> None:
        main.installer_result = {"allowed": [], "refused": ["--index-url=x"]}

        text = await package_cmds.manage_packages(_ctx(main), "allow --index-url=x")

        assert "Not package names: --index-url=x" in text

    async def test_forgetting_takes_them_off(self, main: _Main) -> None:
        main.installer_result = {
            "allowed": [],
            "forgotten": ["wactorz-unlisted-probe"],
            "refused": [],
        }

        text = await package_cmds.manage_packages(_ctx(main), "forget wactorz-unlisted-probe")

        assert main.calls == [
            ("installer", {"action": "packages_forget", "packages": ["wactorz-unlisted-probe"]})
        ]
        assert "Forgotten: wactorz-unlisted-probe." in text

    async def test_forgetting_says_what_was_taken_off_and_what_was_never_on(
        self, main: _Main
    ) -> None:
        # A misspelt name forgets nothing, and saying it was forgotten would hide the typo.
        main.installer_result = {
            "allowed": ["wactorz-unlisted-probe"],
            "forgotten": [],
            "refused": [],
        }

        text = await package_cmds.manage_packages(_ctx(main), "forget wactorz-ulisted-probe")

        assert "Forgotten" not in text
        assert "Not on your list: wactorz-ulisted-probe" in text

    async def test_forgetting_a_built_in_one_says_it_stays(self, main: _Main) -> None:
        main.installer_result = {
            "allowed": [],
            "forgotten": [],
            "refused": [],
            "default": ["numpy"],
        }

        text = await package_cmds.manage_packages(_ctx(main), "forget NumPy")

        assert "Still allowed, built in or named in WACTORZ_PIP_ALLOW: NumPy" in text

    async def test_with_nothing_after_it_the_list_is_shown(self, main: _Main) -> None:
        main.installer_result = {
            "allowed": ["wactorz-unlisted-probe"],
            "from_env": ["internal-lib"],
            "default": ["numpy"],
            "refused": [],
        }

        text = await package_cmds.manage_packages(_ctx(main), "")

        assert main.calls == [("installer", {"action": "packages_list"})]
        assert "wactorz-unlisted-probe" in text and "internal-lib" in text and "numpy" in text

    @pytest.mark.parametrize("argument", ["allow", "forget  ", "remove wactorz-unlisted-probe"])
    async def test_anything_else_says_how(self, main: _Main, argument: str) -> None:
        text = await package_cmds.manage_packages(_ctx(main), argument)

        assert text.startswith("Usage: /packages")
        assert main.calls == []

    def test_a_social_channel_may_not_use_it(self) -> None:
        assert package_cmds.manage_packages.command.restricted_ok is False  # pyright: ignore[reportFunctionMemberAccess]
