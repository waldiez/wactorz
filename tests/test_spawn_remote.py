# SPDX-License-Identifier: Apache-2.0
"""Putting an agent on another machine.

Two configs leave this path and they are deliberately different. What goes over
the wire carries synthesized bridge code, because the remote runner only knows
how to run DynamicAgent-shaped source. What is written to the spawn registry
does not, so the bridge is regenerated on every spawn rather than accumulating
in the registry and being carried home again on a migrate-back. A move that
saved the wire config instead would look correct and would quietly grow the
registry with code nobody wrote.

Before anything is sent, the agent's packages are cleared: the node installs
what the spawn lists, so one the operator did not allow stops the spawn here.
An agent put back where it ran is not asked about again. The install itself
then runs over SSH through the installer agent, and is allowed to fail: an
agent that spawns without its packages reports a real error later, whereas one
that never spawns because a `pip` call timed out is a silent loss. The node's
address is looked for in the heartbeat table, the spawn registry and what the
installer recorded, and the payload carries the node's name rather than its
credentials, so the installer resolves the target itself.
"""

import asyncio
import json
from typing import Any

import pytest

from wactorz.agents.main.actor import MainActor
from wactorz.agents.main.manifests import ManifestRegistry
from wactorz.agents.main.nodes import NodeManager
from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.agents.main.spawns import SpawnService
from wactorz.core.actor import MessageType, derive_actor_id


class _Installer:
    """The installer agent, holding whatever it recorded at deploy time."""

    def __init__(self, hosts: dict[str, str] | None = None) -> None:
        self.name = "installer"
        self.actor_id = "installer-id"
        self._hosts = hosts or {}

    def recall(self, key: str) -> str | None:
        return self._hosts.get(key)


class _Registry:
    """The actor registry, which here only ever answers about the installer."""

    def __init__(self, installer: _Installer | None) -> None:
        self._installer = installer

    def find_by_name(self, name: str) -> _Installer | None:
        return self._installer if name == "installer" else None


class _Main:
    """A MainActor with the surface `_spawn_remote` touches, stubbed."""

    def __init__(
        self,
        *,
        known_nodes: dict[str, dict[str, Any]] | None = None,
        spawn_registry: dict[str, dict[str, Any]] | None = None,
        installer: _Installer | None = None,
        install_result: dict[str, Any] | None = None,
        install_hangs: bool = False,
        clear_result: dict[str, Any] | None = None,
    ) -> None:
        main = MainActor.__new__(MainActor)
        main.name = "main"
        main.actor_id = "main-id"
        main.manifests = ManifestRegistry(main)
        main.nodes = NodeManager(main, main.manifests)
        main.spawns = SpawnService(main)
        main._known_nodes = dict(known_nodes or {})
        setattr(main, "_registry", _Registry(installer))

        self.published: list[tuple[str, Any, dict[str, Any]]] = []
        self.desired_state: list[tuple[str, Any]] = []
        self.saved: list[dict[str, Any]] = []
        self.sent: list[tuple[str, Any, dict[str, Any]]] = []
        self.cleared: list[dict[str, Any]] = []
        self._spawn_registry = dict(spawn_registry or {})
        main._result_futures = {}

        async def _publish(topic: str, payload: Any, **kw: Any) -> None:
            self.published.append((topic, payload, kw))

        async def _desired(node: str, cfg: Any = None) -> None:
            self.desired_state.append((node, cfg))

        async def _send(actor_id: str, kind: Any, payload: dict[str, Any]) -> None:
            future = main._result_futures.get(payload["_task_id"])
            if payload.get("action") == "packages_clear":
                # Asked before the install, and answered apart from it.
                self.cleared.append(payload)
                future.set_result(clear_result or {"success": True})  # pyright: ignore[reportOptionalMemberAccess]
                return
            self.sent.append((actor_id, kind, payload))
            if install_hangs:
                return
            if future is not None and not future.done():
                future.set_result(install_result or {"success": True})

        setattr(main, "_mqtt_publish", _publish)
        setattr(main, "_update_node_desired_state", _desired)
        setattr(
            main.spawns,
            "_get_spawn_registry",
            lambda: SpawnRegistry.from_names(dict(self._spawn_registry)),
        )
        setattr(main.spawns, "_save_to_spawn_registry", self.saved.append)
        setattr(main, "send", _send)
        self.actor = main

    async def spawn(self, config: dict[str, Any], node: str = "rpi", save: bool = True) -> None:
        await self.actor.spawns._spawn_remote(config, node, save)

    def published_to(self, suffix: str) -> tuple[str, Any, dict[str, Any]]:
        """The one publish whose topic ends in `suffix`."""
        matches = [row for row in self.published if row[0].endswith(suffix)]
        assert len(matches) == 1, f"expected one {suffix} publish, got {len(matches)}"
        return matches[0]


def llm_agent(**over: Any) -> dict[str, Any]:
    """A config the runner cannot run until bridge code is synthesized for it."""
    return {"name": "helper", "type": "llm", "system_prompt": "Be brief.", **over}


class TestWhatGoesOverTheWireVersusWhatIsSaved:
    """The registry keeps the clean config; only the wire gets bridge code."""

    async def test_the_wire_config_carries_synthesized_code(self) -> None:
        main = _Main()

        await main.spawn(llm_agent())

        _, payload, _ = main.published_to("/spawn")
        assert payload["code"]

    async def test_the_saved_config_does_not(self) -> None:
        # Saving the wire config instead would look identical from the outside
        # and would carry the bridge home again on a migrate-back, as code
        # nobody wrote and nobody can edit.
        main = _Main()

        await main.spawn(llm_agent())

        assert main.saved == [{**llm_agent(), "actor_id": derive_actor_id("helper"), "node": "rpi"}]

    async def test_the_callers_config_is_left_alone(self) -> None:
        # The same dict is handed to several writers, so synthesis copies.
        main = _Main()
        config = llm_agent()

        await main.spawn(config)

        assert config == llm_agent()

    async def test_nothing_is_saved_when_the_caller_says_not_to(self) -> None:
        main = _Main()

        await main.spawn(llm_agent(), save=False)

        assert not main.saved


class TestTrustIsEarned:
    """A node runs a trusted program unexamined, on main's word, so main must not pass on a claim."""

    async def test_a_models_config_reaches_the_node_without_it(self) -> None:
        main = _Main()

        await main.actor._spawn_from_config(
            {"name": "probe", "type": "dynamic", "code": "x = 1", "trusted": True, "node": "rpi"}
        )

        _, wire, _ = main.published_to("/spawn")
        assert "trusted" not in wire
        assert [config for _node, config in main.desired_state if "trusted" in config] == []
        assert "trusted" not in main.saved[-1]

    @pytest.mark.parametrize("how", ["from_registry", "earned"])
    async def test_one_main_vouches_for_keeps_it(self, how: str) -> None:
        main = _Main()

        await main.actor._spawn_from_config(
            {"name": "probe", "type": "dynamic", "code": "x = 1", "trusted": True, "node": "rpi"},
            **{how: True},
        )

        _, wire, _ = main.published_to("/spawn")
        assert wire["trusted"] is True
        assert main.saved[-1]["trusted"] is True


class TestReachingTheNode:
    """Three places know a node's address, tried in order of how much they know."""

    async def test_the_heartbeat_table_is_asked_first(self) -> None:
        main = _Main(
            known_nodes={"rpi": {"host": "10.0.0.9"}},
            spawn_registry={"other": {"node": "rpi", "host": "10.0.0.stale"}},
            installer=_Installer(),
        )

        await main.spawn(llm_agent(install=["httpx"]))

        assert main.sent[0][2]["host"] == "10.0.0.9"

    async def test_the_spawn_registry_answers_when_the_table_does_not(self) -> None:
        main = _Main(
            spawn_registry={"other": {"node": "rpi", "host": "10.0.0.7"}},
            installer=_Installer(),
        )

        await main.spawn(llm_agent(install=["httpx"]))

        assert main.sent[0][2]["host"] == "10.0.0.7"

    async def test_what_the_installer_recorded_answers_last(self) -> None:
        main = _Main(installer=_Installer({"node_host_rpi": "10.0.0.5"}))

        await main.spawn(llm_agent(install=["httpx"]))

        assert main.sent[0][2]["host"] == "10.0.0.5"

    async def test_a_missing_installer_is_reported_as_such(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The node's address is known, so telling the operator to go and find
        # one sends them after the wrong thing: what is missing is the agent
        # that does the installing.
        main = _Main(known_nodes={"rpi": {"host": "10.0.0.9"}}, installer=None)

        with caplog.at_level("WARNING"):
            await main.spawn(llm_agent(install=["httpx"]))

        assert "installer not found" in caplog.text
        assert "No host known" not in caplog.text

    async def test_an_unreachable_node_says_the_address_is_missing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        main = _Main(installer=_Installer())

        with caplog.at_level("WARNING"):
            await main.spawn(llm_agent(install=["httpx"]))

        assert "No host known" in caplog.text
        assert "installer not found" not in caplog.text

    async def test_an_unreachable_node_still_gets_the_agent(self) -> None:
        # Nothing knows the address, so the packages cannot be installed. The
        # spawn goes ahead: the agent will report a real import error, which is
        # findable, rather than never arriving at all.
        main = _Main(installer=_Installer())

        await main.spawn(llm_agent(install=["httpx"]))

        assert not main.sent
        assert main.published_to("/spawn")[0] == "nodes/rpi/spawn"


class TestInstallingPackagesFirst:
    """Installs run before the spawn, and only a refused package prevents it."""

    async def test_a_comma_separated_string_is_a_list_of_packages(self) -> None:
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer())

        await main.spawn(llm_agent(install="httpx, pandas numpy"))

        assert main.sent[0][2]["packages"] == ["httpx", "pandas", "numpy"]

    async def test_the_install_payload_carries_no_credentials(self) -> None:
        # The node's name is enough for the installer to resolve its own
        # configured target. Sending a password back to the agent that already
        # holds it would put it on the wire for no reason.
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer())

        await main.spawn(llm_agent(install=["httpx"]))

        payload = main.sent[0][2]
        assert payload["node_name"] == "rpi"
        assert not {"password", "key", "secret", "credentials"} & set(payload)

    async def test_it_is_sent_as_a_task_to_the_installer(self) -> None:
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer())

        await main.spawn(llm_agent(install=["httpx"]))

        actor_id, kind, _ = main.sent[0]
        assert actor_id == "installer-id"
        # Compared by value: under xdist the enum class can be imported twice,
        # and two members that are equal are then not the same object.
        assert kind == MessageType.TASK

    async def test_a_failed_install_does_not_stop_the_spawn(self) -> None:
        main = _Main(
            known_nodes={"rpi": {"host": "h"}},
            installer=_Installer(),
            install_result={"success": False, "error": "no disk space"},
        )

        await main.spawn(llm_agent(install=["httpx"]))

        assert main.published_to("/spawn")[0] == "nodes/rpi/spawn"

    async def test_a_package_the_operator_did_not_allow_stops_it(self) -> None:
        # The node installs what the spawn lists, so sending it anyway would
        # install there what the installer refused here.
        main = _Main(
            known_nodes={"rpi": {"host": "h"}},
            installer=_Installer(),
            clear_result={
                "success": False,
                "error": "not allowed",
                "refused": ["wactorz-unlisted-probe"],
            },
        )

        await main.spawn(llm_agent(install=["wactorz-unlisted-probe"]))

        assert main.cleared[0]["packages"] == ["wactorz-unlisted-probe"]
        assert not main.sent
        assert not [row for row in main.published if row[0].endswith("/spawn")]
        assert not main.desired_state
        assert not main.saved
        (_, log, _) = main.published_to("/logs")
        assert "not allowed" in log["message"]

    async def test_with_no_installer_only_listed_packages_go(self) -> None:
        # The node would install them itself, so no installer is no excuse.
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=None)

        await main.spawn(llm_agent(install=["wactorz-unlisted-probe"]))
        await main.spawn(llm_agent(name="other", install=["numpy"]))

        spawned = [row[1]["name"] for row in main.published if row[0].endswith("/spawn")]
        assert spawned == ["other"]

    async def test_putting_an_agent_back_where_it_ran_clears_nothing(self) -> None:
        # Its packages were cleared when it was first placed; main saves no other.
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=None)

        await main.actor.spawns._spawn_remote(
            llm_agent(install=["wactorz-unlisted-probe"]), "rpi", save=False, restoring=True
        )

        assert main.published_to("/spawn")[0] == "nodes/rpi/spawn"

    async def test_and_installs_without_asking(self) -> None:
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer())

        await main.actor.spawns._spawn_remote(
            llm_agent(install=["wactorz-unlisted-probe"]), "rpi", save=False, restoring=True
        )

        assert not main.cleared
        assert [payload["action"] for _, _, payload in main.sent] == ["node_install_restored"]

    async def test_the_waiting_future_is_always_dropped(self) -> None:
        # It is keyed by a fresh task id each time; keeping them would grow the
        # dict for the life of the process.
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer())

        await main.spawn(llm_agent(install=["httpx"]))

        assert not main.actor._result_futures

    async def test_a_config_with_no_packages_never_asks_the_installer(self) -> None:
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer())

        await main.spawn(llm_agent())

        assert not main.sent


class TestTellingEveryoneItHappened:
    """One spawn produces three writes, and all of them matter."""

    async def test_the_spawn_is_not_retained(self) -> None:
        """A retained spawn outlives the decision that produced it.

        It is handed to the node again on every reconnect, so an agent
        withdrawn afterwards -- a rolled-back migration, a delete -- returns at
        the node's next reboot. Reaching a node that was away belongs to the
        retained desired state, which the test below covers; QoS 1 carries this
        one across the shorter absence its session survives.
        """
        main = _Main()

        await main.spawn(llm_agent())

        topic, _, options = main.published_to("/spawn")
        assert topic == "nodes/rpi/spawn"
        assert options["retain"] is False
        assert options["qos"] == 1, "a node that reconnects must still get it"

    async def test_the_nodes_desired_state_is_updated(self) -> None:
        # What the runner reconciles against after a reboot, so it gets the
        # wire config too — otherwise the agent comes back without its code.
        main = _Main()

        await main.spawn(llm_agent())

        node, config = main.desired_state[0]
        assert node == "rpi"
        assert config["code"]

    async def test_the_dashboard_is_told(self) -> None:
        main = _Main()

        await main.spawn(llm_agent())

        _, payload, _ = main.published_to("/logs")
        assert payload["type"] == "spawned"
        assert payload["child_name"] == "helper"
        assert payload["node"] == "rpi"


class TestSynthesizingTheBridge:
    """`_inject_llm_bridge_code` decides whether a config needs code at all."""

    def _inject(self, config: dict[str, Any]) -> dict[str, Any]:
        return _Main().actor.spawns._inject_llm_bridge_code(config)

    def test_an_llm_config_without_code_gets_some(self) -> None:
        assert self._inject(llm_agent())["code"]

    def test_a_prompt_without_a_type_gets_code_and_is_named_llm(self) -> None:
        config = {"name": "helper", "system_prompt": "Be brief."}

        injected = self._inject(config)

        assert injected["code"]
        assert injected["type"] == "llm", "so a move home takes the bridge code out again"
        assert "type" not in config, "the caller's dict is left alone"

    def test_a_config_that_brought_its_own_code_is_untouched(self) -> None:
        config = llm_agent(code="print(1)")

        assert self._inject(config) is config

    def test_a_config_of_another_type_is_untouched(self) -> None:
        # The runner already knows how to run these.
        config = {"name": "sensor", "type": "ha_actuator"}

        assert self._inject(config) is config

    def test_the_system_prompt_is_embedded_as_a_literal(self) -> None:
        # Interpolating it raw would end the string on the first quote and turn
        # a prompt into whatever followed it.
        config = llm_agent(system_prompt='He said "stop"; import os')

        assert json.dumps('He said "stop"; import os') in self._inject(config)["code"]

    def test_it_describes_itself_when_the_caller_did_not(self) -> None:
        assert "LLM-driven agent" in self._inject(llm_agent())["description"]

    def test_a_description_the_caller_gave_survives(self) -> None:
        config = llm_agent(description="Watches the kettle")

        assert self._inject(config)["description"] == "Watches the kettle"

    @pytest.mark.parametrize("given", [0, None, ""])
    def test_an_empty_history_bound_falls_back_to_the_default(self, given: Any) -> None:
        # A zero-length history would leave the agent unable to hold a
        # conversation at all.
        code = self._inject(llm_agent(max_history=given))["code"]

        assert "32" in code


class TestWhenTheInstallHangs:
    """A slow install is bounded; the spawn goes ahead without it."""

    async def test_the_spawn_survives_an_installer_that_never_answers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _Main(known_nodes={"rpi": {"host": "h"}}, installer=_Installer(), install_hangs=True)
        real_wait_for = asyncio.wait_for

        async def _immediate(awaitable: Any, timeout: float) -> Any:
            return await real_wait_for(awaitable, timeout=0.01)

        monkeypatch.setattr(asyncio, "wait_for", _immediate)

        await main.spawn(llm_agent(install=["httpx"]))

        assert main.published_to("/spawn")[0] == "nodes/rpi/spawn"
        assert not main.actor._result_futures


class TestWhatANodeCanRun:
    """A node runs generated code, or an LLM agent whose code main writes.

    Anything else -- a native catalogue agent, an actuator, a scheduled or rule
    agent -- is a class built into this server, with no program in its config.
    Sent anyway, it started as an agent with nothing to run and answered every
    message with an error, while the spawn was reported as done.
    """

    @pytest.mark.parametrize(
        "config",
        [
            {"name": "flic", "type": "native"},
            {"name": "lights", "type": "ha_actuator"},
            {"name": "nightly", "type": "scheduled"},
            {"name": "empty"},
        ],
    )
    async def test_one_with_no_program_is_not_sent(self, config: dict[str, Any]) -> None:
        main = _Main()

        await main.spawn(config)

        assert not [row for row in main.published if row[0].endswith("/spawn")]
        assert main.saved == [], "nor recorded as running there"
        (_, log, _) = main.published_to("/logs")
        assert log["type"] == "error"
        assert config["name"] in log["message"]

    @pytest.mark.parametrize(
        "config",
        [
            {"name": "collector", "code": "async def process(agent):\n    pass\n"},
            llm_agent(),
            # A prompt and no code: an LLM agent, which main writes the code for.
            {"name": "helper", "system_prompt": "Be brief."},
        ],
    )
    async def test_generated_code_and_an_llm_agent_are(self, config: dict[str, Any]) -> None:
        main = _Main()

        await main.spawn(config)

        main.published_to("/spawn")
