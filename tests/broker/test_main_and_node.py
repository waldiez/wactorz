# SPDX-License-Identifier: Apache-2.0
"""What main and a node agree on, exercised over a real broker.

Each test is one thing a deployment depends on: the node is seen, a signed
command is obeyed, an unsigned one is not, a task comes back answered, a stop
is carried out, and a node takes no new agent from a server on another release.
"""

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import aiomqtt
import pytest

import wactorz
from wactorz.agents.main.actor import MainActor
from wactorz.agents.main.nodes import OFFLINE_GRACE_S
from wactorz.core import compatibility, node_signing
from wactorz.core.actor import ActorState
from wactorz.core.cancellation import cancel_until_done
from wactorz.core.topics import agent_topic, node_topic
from wactorz.web import node_reset

from .conftest import WAIT_S, FastNode, until

pytestmark = [pytest.mark.real_mqtt_client, pytest.mark.timeout(180)]

#: An agent that answers a task with what it was sent.
ECHO = """
async def setup(agent):
    pass


async def handle_task(agent, payload):
    return {"result": "echo:" + str(payload.get("text", ""))}
"""


def _echo(name: str = "echo") -> dict[str, Any]:
    return {"name": name, "type": "dynamic", "code": ECHO}


def _agents_main_sees(main: MainActor, node: FastNode) -> list[str]:
    return list(main._known_nodes.get(node.node_name, {}).get("agents", []))


async def _spawned(main: MainActor, node: FastNode, name: str = "echo") -> None:
    await main._spawn_remote(_echo(name), node.node_name, save=False)
    await until(lambda: name in _agents_main_sees(main, node), f"main seeing '{name}' on the node")


class TestTheNodeIsSeen:
    async def test_main_learns_the_node_and_its_version(
        self, main: MainActor, node: FastNode
    ) -> None:
        known = main._known_nodes[node.node_name]

        assert known["version"] == wactorz.__version__
        assert known["runtime"] == "node"


class TestASignedCommandIsObeyed:
    async def test_main_spawns_an_agent_on_the_node(self, main: MainActor, node: FastNode) -> None:
        await _spawned(main, node)

        assert node.get("echo") is not None

    async def test_main_stops_it_again(self, main: MainActor, node: FastNode) -> None:
        await _spawned(main, node)

        await main._mqtt_publish(node_topic(node.node_name, "stop"), {"name": "echo"}, qos=1)

        await until(lambda: node.get("echo") is None, "the node stopping 'echo'")
        await until(lambda: "echo" not in _agents_main_sees(main, node), "main seeing 'echo' gone")


class TestDeletingARule:
    async def test_its_agents_stop_on_the_node_and_the_users_goes_on(
        self, main: MainActor, node: FastNode
    ) -> None:
        name = node.node_name
        await main._spawn_remote({**_echo("by-rule"), "_rule": True}, name, save=True)
        await main._spawn_remote(_echo("by-user"), name, save=True)
        await until(
            lambda: {"by-rule", "by-user"} <= set(_agents_main_sees(main, node)),
            "main seeing both agents on the node",
        )
        main.save_pipeline_rule(
            {"rule_id": "r1", "task": "when it rings", "agents": ["by-rule", "by-user"]}
        )

        reply = await main.delete_pipeline_rule("r1")

        assert f"Deleted agents: by-rule@{name}." in reply
        assert "Kept: by-user (not created by a rule)." in reply
        await until(lambda: node.get("by-rule") is None, "the node stopping 'by-rule'")
        await until(
            lambda: "by-rule" not in _agents_main_sees(main, node), "main seeing 'by-rule' gone"
        )
        assert node.get("by-user") is not None
        assert [entry["name"] for entry in main._get_spawn_registry().on_node(name)] == ["by-user"]


class TestAnUnsignedCommandIsRefused:
    async def test_a_spawn_from_another_client_starts_nothing(
        self, broker: tuple[str, int], main: MainActor, node: FastNode
    ) -> None:
        # Anything on the broker can publish to the node's spawn topic. Only main
        # holds the key, so a spawn from elsewhere carries no signature the node
        # accepts, and the code in it is never run.
        host, port = broker
        async with aiomqtt.Client(host, port) as client:
            await client.publish(
                node_topic(node.node_name, "spawn"), json.dumps(_echo("intruder")), qos=1
            )
        # A signed spawn sent after it, so there is something to wait for: once
        # the node has acted on this one, it has also read the one before it.
        await _spawned(main, node, "echo")

        assert node.get("intruder") is None
        assert "intruder" not in _agents_main_sees(main, node)


class TestATaskComesBackAnswered:
    async def test_main_asks_an_agent_on_the_node_and_gets_its_reply(
        self, main: MainActor, node: FastNode
    ) -> None:
        await _spawned(main, node)

        reply = await asyncio.wait_for(
            main.delegation.delegate_task("echo", "ping", timeout=30), timeout=60
        )

        assert reply is not None
        assert reply.get("result") == "echo:ping"


class TestAResetReachesTheNode:
    async def test_the_node_forgets_an_agents_conversation_and_says_so(
        self, main: MainActor, node: FastNode
    ) -> None:
        # Main clears its own records; the conversation an agent here holds is
        # the node's to clear, over a signed command, answered under the node's key.
        await _spawned(main, node)
        hosted = node.get("echo")
        assert hosted is not None
        hosted.persist("conversation_history", [{"role": "user", "content": "hello"}])
        await until(
            lambda: main.nodes.takes_resets(node.node_name), "main reading that the node resets"
        )

        outcome = await node_reset.reset_on_nodes(main, "chat", "echo", {node.node_name: {"echo"}})

        assert outcome == {node.node_name: "cleared"}
        assert hosted.recall("conversation_history") is None


class TestANodeThatRestarts:
    async def test_it_brings_its_agents_back_from_what_main_retained(
        self,
        broker: tuple[str, int],
        main: MainActor,
        node: FastNode,
        tmp_path: Path,
    ) -> None:
        # Main keeps each node's desired state retained on the broker, so a node
        # that reboots runs what it should without main saying it again. The
        # restarted node gets an empty state directory, so the retained message
        # is the one place it can learn that from.
        await main._spawn_remote(_echo(), node.node_name, save=True)
        await until(lambda: node.get("echo") is not None, "the node running 'echo'")
        await node.shutdown()
        await until(lambda: not node._running, "the first node process stopping")

        host, port = broker
        again = FastNode(host, port, node.node_name, state_dir=str(tmp_path / "node-again"))
        running = asyncio.create_task(again.run())
        try:
            await until(lambda: again.get("echo") is not None, "the restarted node running 'echo'")
        finally:
            await again.shutdown()
            await cancel_until_done(running, timeout=WAIT_S)

    async def test_silent_past_the_grace_it_keeps_its_agents_and_comes_back_to_them(
        self,
        broker: tuple[str, int],
        main: MainActor,
        node: FastNode,
        tmp_path: Path,
    ) -> None:
        name = node.node_name
        await main._spawn_remote(_echo(), name, save=True)
        await until(lambda: "echo" in _agents_main_sees(main, node), "main seeing 'echo'")
        await node.shutdown()
        await until(lambda: not main.nodes.is_online(name), "main hearing that the node stopped")

        main.nodes.say_offline_nodes(time.monotonic() + OFFLINE_GRACE_S * 2)

        assert name in main.nodes.given_up
        assert main._get_spawn_registry().at("echo", name) is not None
        async with _restarted(broker, name, tmp_path) as again:
            await until(lambda: again.get("echo") is not None, "the node running 'echo' again")
            await until(lambda: main.nodes.is_online(name), "main hearing from the node again")
            assert name not in main.nodes.given_up

    async def test_its_list_lost_by_the_broker_is_sent_to_it_again(
        self,
        broker: tuple[str, int],
        main: MainActor,
        node: FastNode,
        tmp_path: Path,
    ) -> None:
        name = node.node_name
        await main._spawn_remote(_echo(), name, save=True)
        await until(lambda: "echo" in _agents_main_sees(main, node), "main seeing 'echo'")
        await node.shutdown()
        host, port = broker
        async with aiomqtt.Client(host, port) as client:
            await client.publish(node_topic(name, "desired_state"), b"", retain=True, qos=1)

        async with _restarted(broker, name, tmp_path) as again:
            await until(lambda: again.get("echo") is not None, "the node running 'echo' again")

        assert main._get_spawn_registry().at("echo", name) is not None

    async def test_removed_while_away_it_stops_on_its_return_and_then_runs_nothing(
        self,
        broker: tuple[str, int],
        main: MainActor,
        node: FastNode,
        tmp_path: Path,
    ) -> None:
        name = node.node_name
        await main._spawn_remote(_echo(), name, save=True)
        await until(lambda: "echo" in _agents_main_sees(main, node), "main seeing 'echo'")
        await node.shutdown()
        await until(lambda: not main.nodes.is_online(name), "main hearing that the node stopped")

        assert await main.remove_node(name) == ["echo"]
        assert name not in main._known_nodes

        async with _restarted(broker, name, tmp_path) as again:
            # The stop waited for it at the broker.
            await until(lambda: not again._running, "the node taking the stop")
            assert again.get("echo") is None
        async with _restarted(broker, name, tmp_path) as later:
            await until(lambda: main.nodes.is_online(name), "main hearing from the node")
            assert later.get("echo") is None
            assert _agents_main_sees(main, node) == []

    async def test_an_agent_that_keeps_crashing_is_kept(
        self, main: MainActor, node: FastNode
    ) -> None:
        # Between restarts it is not running, for longer than several heartbeats.
        name = node.node_name
        await main._spawn_remote({**_echo(), "restart_delay": 3.0}, name, save=True)
        await until(lambda: "echo" in _agents_main_sees(main, node), "main seeing 'echo'")
        crashed = node.supervisor._specs["echo"].actor
        assert crashed is not None
        crashed.state = ActorState.FAILED

        await until(
            lambda: "echo" in main._known_nodes[name].get("pending", []),
            "the node saying that it will restart 'echo'",
            WAIT_S * 2,
        )
        await until(
            lambda: "echo" in _agents_main_sees(main, node), "'echo' running again", WAIT_S * 2
        )

        assert main._get_spawn_registry().at("echo", name) is not None
        assert main.nodes.asked_again == {}


@contextlib.asynccontextmanager
async def _restarted(broker: tuple[str, int], name: str, tmp_path: Path) -> AsyncIterator[FastNode]:
    """The node ``name`` started again, with nothing of its own on disk."""
    host, port = broker
    again = FastNode(host, port, name, state_dir=str(tmp_path / "node-again"))
    running = asyncio.create_task(again.run())
    try:
        yield again
    finally:
        await again.shutdown()
        await cancel_until_done(running, timeout=WAIT_S)


def _another_series() -> str:
    series = compatibility.series(wactorz.__version__)
    assert series is not None
    return f"{series[0]}.{series[1] + 1}.0"


class TestAServerOnAnotherRelease:
    """Main states another version on its commands, as an upgraded server would.

    Main's own check passes here, as it does when it has not heard the node's
    version, so what is left is the node's.
    """

    async def test_the_node_starts_nothing_it_sends_and_says_why(
        self,
        broker: tuple[str, int],
        main: MainActor,
        node: FastNode,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        server = _another_series()
        monkeypatch.setattr(node_signing, "__version__", server)
        host, port = broker
        refusals: list[str] = []

        async def _listen(client: aiomqtt.Client) -> None:
            async for message in client.messages:
                said = json.loads(message.payload)  # pyright: ignore[reportArgumentType]
                if said.get("type") == "error":
                    refusals.append(said["message"])

        async with aiomqtt.Client(host, port) as client:
            await client.subscribe(agent_topic(node.node_name, "logs"), qos=1)
            listening = asyncio.create_task(_listen(client))
            try:
                # A spawn, and the desired state main writes after it: the node
                # is told about the agent twice, and refuses it twice.
                await main._spawn_remote(_echo("stranger"), node.node_name, save=True)
                await until(lambda: len(refusals) >= 2, "the node refusing both")
            finally:
                await cancel_until_done(listening, timeout=WAIT_S)

        assert node.get("stranger") is None
        assert all("stranger" in said and server in said for said in refusals)

    async def test_a_restarted_node_still_brings_back_what_it_ran(
        self,
        broker: tuple[str, int],
        main: MainActor,
        node: FastNode,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # The server is upgraded after the agent was started, and writes the
        # node's desired state again. The broker hands that copy to the node
        # when it comes back, and the agent in it ran there before.
        await main._spawn_remote(_echo(), node.node_name, save=True)
        await until(lambda: node.get("echo") is not None, "the node running 'echo'")
        monkeypatch.setattr(node_signing, "__version__", _another_series())
        await main._update_node_desired_state(node.node_name, _echo())
        await node.shutdown()
        await until(lambda: not node._running, "the first node process stopping")

        host, port = broker
        again = FastNode(host, port, node.node_name, state_dir=str(tmp_path / "node-again"))
        running = asyncio.create_task(again.run())
        try:
            await until(lambda: again.get("echo") is not None, "the restarted node running 'echo'")
        finally:
            await again.shutdown()
            await cancel_until_done(running, timeout=WAIT_S)
