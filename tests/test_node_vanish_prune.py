# SPDX-License-Identifier: Apache-2.0
"""An agent missing from its node's heartbeats is kept, asked for again, and reported.

A node leaves an agent out of its heartbeat for many reasons: it is installing
its packages, the supervisor waits before restarting it, a move stopped it, the
node itself is stopping, or the broker lost the list the node starts from. None
of them is somebody deleting the agent, so main never does. A node that is up
without one of its agents is sent its desired state again, once per run of the
node, and the user is told if that did not help.
"""

import time
from typing import Any, cast

import pytest

from wactorz.agents.main.hosts import NodeHost
from wactorz.agents.main.manifests import ManifestRegistry
from wactorz.agents.main.nodes import (
    MISSES_BEFORE_ASKING,
    MISSES_BEFORE_SAYING,
    OFFLINE_GRACE_S,
    NodeManager,
)
from wactorz.agents.main.spawn_registry import SpawnRegistry

ENOUGH = MISSES_BEFORE_ASKING + MISSES_BEFORE_SAYING


class _Host:
    """Where agents are placed, and what was sent and said. It has no way to delete one."""

    name = "main"
    _registry = None

    def __init__(self, **placed: str) -> None:
        self.placed = placed
        self.stopped: set[str] = set()
        self.republished: list[str] = []
        self.notices: list[str] = []
        self.settled: list[set[str]] = []

    def _get_spawn_registry(self) -> SpawnRegistry:
        kept = SpawnRegistry.from_names({name: {"node": n} for name, n in self.placed.items()})
        for entry in kept:
            if entry["name"] in self.stopped:
                kept = kept.with_stopped(entry["actor_id"], True)
        return kept

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = None, remove_name: str | None = None
    ) -> None:
        assert new_config is None
        assert remove_name is None
        self.republished.append(node)

    def _queue_notification(self, notice: dict[str, Any]) -> None:
        self.notices.append(notice["message"])

    def _withdraw_notifications(self, about: str) -> None:
        return None

    def node_reported(self, node: str) -> None:
        return None

    async def settle_withdrawals(self, node: str, running: set[str]) -> None:
        self.settled.append(running)


def _nodes(host: _Host) -> NodeManager:
    nodes = NodeManager(cast("NodeHost", host), ManifestRegistry(cast("Any", host)))
    nodes.listening_since = time.monotonic()
    return nodes


async def _beat(nodes: NodeManager, *agents: str, times: int = 1, **said: Any) -> None:
    body = {"agents": list(agents), "pending": [], "pid": 1, "uptime_s": 10, **said}
    for _ in range(times):
        await nodes.receive_heartbeat("rpi", dict(body))


class TestAnAgentMissingFromANodeThatIsUp:
    async def test_a_short_gap_does_nothing(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        for _ in range(3):
            await _beat(nodes, "cam")
            await _beat(nodes, times=MISSES_BEFORE_ASKING - 1)

        assert (host.republished, host.notices) == ([], [])

    async def test_its_node_is_sent_its_list_again_once_and_then_the_user_is_told_once(
        self,
    ) -> None:
        host = _Host(cam="rpi", mic="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam", "mic")

        await _beat(nodes, "mic", times=MISSES_BEFORE_ASKING)
        assert host.republished == ["rpi"]
        assert host.notices == []

        await _beat(nodes, "mic", times=ENOUGH * 2)
        assert host.republished == ["rpi"]
        (notice,) = host.notices
        assert "**cam**" in notice
        assert "/agents delete cam@rpi" in notice

    async def test_one_that_came_back_and_went_again_is_asked_for_again(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        for _ in range(2):
            await _beat(nodes, "cam")
            await _beat(nodes, times=MISSES_BEFORE_ASKING)

        assert host.republished == ["rpi", "rpi"]

    async def test_one_starting_or_waiting_to_be_restarted_is_not_missing(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")

        await _beat(nodes, times=ENOUGH + 1, pending=["cam"])

        assert (host.republished, host.notices) == ([], [])
        assert nodes.last_listed_on("cam") == "rpi"
        assert host.settled[-1] == {"cam"}

    async def test_one_its_node_gave_up_starting_is_missing(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, pending=["cam"])

        await _beat(nodes, times=ENOUGH)

        assert host.republished == ["rpi"]
        assert len(host.notices) == 1

    async def test_a_runner_that_does_not_say_what_it_is_starting_is_asked_and_not_reported(
        self,
    ) -> None:
        # The agent may be installing its packages; nothing in the heartbeat tells.
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        for agents in (["cam"], *([[]] * (ENOUGH + 1))):
            await nodes.receive_heartbeat("rpi", {"agents": agents, "pid": 1})

        assert host.republished == ["rpi"]
        assert host.notices == []

    async def test_one_just_spawned_is_not_missing_yet(self) -> None:
        host = _Host()
        nodes = _nodes(host)
        await _beat(nodes)
        host.placed["cam"] = "rpi"

        await _beat(nodes, times=ENOUGH + 1)

        assert host.republished == []

    @pytest.mark.parametrize("node", ["nuc", ""])
    async def test_one_placed_elsewhere_is_not_this_nodes(self, node: str) -> None:
        host = _Host(cam=node)
        nodes = _nodes(host)
        await _beat(nodes, "cam")

        await _beat(nodes, times=ENOUGH + 1)

        assert host.republished == []

    async def test_counts_are_kept_per_node(self) -> None:
        host = _Host(cam="rpi", mic="nuc")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        await nodes.receive_heartbeat("nuc", {"agents": ["mic"]})
        await _beat(nodes, times=MISSES_BEFORE_ASKING - 1)

        await nodes.receive_heartbeat("nuc", {"agents": []})

        assert host.republished == []


class TestAMoveUnderWay:
    async def test_the_agent_being_moved_is_not_missing(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        nodes.being_moved = lambda name: name == "cam"

        await _beat(nodes, times=ENOUGH + 1)
        # Nor does the time the move took count once it is over: the agent is
        # put back on its source, which has yet to report it.
        nodes.being_moved = lambda _name: False
        await _beat(nodes, times=MISSES_BEFORE_ASKING - 1)

        assert (host.republished, host.notices) == ([], [])

    async def test_the_list_waits_since_it_names_the_agent_being_moved_too(self) -> None:
        host = _Host(cam="rpi", mic="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam", "mic")
        nodes.being_moved = lambda name: name == "cam"
        await _beat(nodes, times=ENOUGH + 1)
        assert host.republished == []

        nodes.being_moved = lambda _name: False
        await _beat(nodes)
        assert host.republished == ["rpi"]


class TestANodeThatStartedAgain:
    @pytest.mark.parametrize("heard_before", [True, False])
    async def test_what_it_should_run_and_does_not_is_asked_for(self, heard_before: bool) -> None:
        # The broker lost the list: the new run starts nothing. Whether main heard
        # the agent run before makes no difference.
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        if heard_before:
            await _beat(nodes, "cam")

        await _beat(nodes, times=MISSES_BEFORE_ASKING, pid=2)

        assert host.republished == ["rpi"]

    async def test_a_new_run_is_asked_again_for_one_still_missing(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        await _beat(nodes, times=ENOUGH)

        await _beat(nodes, times=MISSES_BEFORE_ASKING, pid=2)

        assert host.republished == ["rpi", "rpi"]


class TestANodesLastWord:
    @pytest.mark.parametrize("status", ["offline", "restarting"])
    async def test_it_is_away_at_once_and_its_agents_stand(self, status: str) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")

        await nodes.receive_heartbeat("rpi", {"status": status, "timestamp": 1.0})

        assert not nodes.is_online("rpi")
        assert nodes.last_listed_on("cam") == "rpi"
        assert nodes.agent_misses == {}
        # A withdrawal waiting for the node's word is not decided by silence.
        assert len(host.settled) == 1

    async def test_only_one_that_stopped_has_tasks_refused(self) -> None:
        nodes = _nodes(_Host(cam="rpi"))
        await _beat(nodes, "cam")

        await nodes.receive_heartbeat("rpi", {"status": "restarting"})
        assert nodes.refuses_tasks("rpi") is None
        await nodes.receive_heartbeat("rpi", {"status": "offline"})
        assert "offline" in str(nodes.refuses_tasks("rpi"))

        await _beat(nodes, "cam", pid=2)
        assert nodes.is_online("rpi")
        assert nodes.refuses_tasks("rpi") is None

    async def test_one_never_heard_from_is_taken(self) -> None:
        nodes = _nodes(_Host())

        await nodes.receive_heartbeat("rpi", {"status": "offline"})

        assert nodes.known["rpi"]["agents"] == []


class TestANodeThatWentSilent:
    async def test_it_and_its_agents_are_kept_and_the_user_told_once(self) -> None:
        host = _Host(cam="rpi", mic="rpi", fan="")
        host.stopped = {"mic"}
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        later = time.monotonic() + OFFLINE_GRACE_S + 1

        nodes.say_offline_nodes(later)
        nodes.say_offline_nodes(later + 100)

        (notice,) = host.notices
        assert "'rpi' is offline" in notice
        assert "back: cam." in notice
        assert "/nodes remove rpi" in notice
        assert nodes.known["rpi"]["agents"] == ["cam"]
        assert host.republished == []
        assert nodes.refuses_tasks("rpi")
        assert nodes.goes_unheard("rpi") is None

    async def test_its_return_is_said_and_it_takes_tasks_again(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        nodes.say_offline_nodes(time.monotonic() + OFFLINE_GRACE_S + 1)

        await _beat(nodes, "cam", times=2)

        assert host.notices[1:] == ["Node 'rpi' is back online."]
        assert nodes.refuses_tasks("rpi") is None

    async def test_a_short_silence_is_not_said(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")

        nodes.say_offline_nodes(nodes.heard_at["rpi"] + OFFLINE_GRACE_S - 1)

        assert host.notices == []

    async def test_a_clock_that_was_set_is_not_silence(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        nodes.known["rpi"]["last_seen"] -= OFFLINE_GRACE_S * 100

        nodes.say_offline_nodes(time.monotonic())

        assert host.notices == []

    async def test_silence_main_could_not_have_heard_does_not_count(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        much_later = time.monotonic() + OFFLINE_GRACE_S * 10

        nodes.listening_since = None
        nodes.say_offline_nodes(much_later)
        nodes.listening_since = much_later - 1
        nodes.say_offline_nodes(much_later)

        assert host.notices == []

    async def test_a_node_being_redeployed_is_not_said_to_be_offline(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        nodes.begin_redeploy("rpi")

        nodes.say_offline_nodes(time.monotonic() + OFFLINE_GRACE_S * 2)

        assert host.notices == []


class TestAnAgentRemovedWhileItsNodeIsAway:
    async def test_it_leaves_the_nodes_last_listing(self) -> None:
        host = _Host(cam="rpi", mic="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam", "mic", "own")
        await nodes.receive_heartbeat("rpi", {"status": "offline"})

        del host.placed["cam"]
        nodes.drop_removed("cam")

        assert nodes.known["rpi"]["agents"] == ["mic", "own"]

    async def test_one_that_was_waiting_to_be_restarted_leaves_it_too(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, pending=["cam"])
        await nodes.receive_heartbeat("rpi", {"status": "offline"})
        assert nodes.last_listed_on("cam") == "rpi"

        host.placed.clear()
        nodes.drop_removed("cam")

        assert nodes.last_listed_on("cam") == ""
        assert nodes.list_nodes()[0]["kept"] == []

    async def test_a_node_is_listed_with_every_agent_that_belongs_to_it(self) -> None:
        # The dashboard drops the card of a silent agent this leaves out.
        host = _Host(cam="rpi", mic="rpi", fan="nuc")
        host.stopped = {"mic"}
        nodes = _nodes(host)
        await _beat(nodes, "own", pending=["cam"])

        (listed,) = nodes.list_nodes()

        assert listed["agents"] == ["own"]
        assert listed["kept"] == ["cam", "mic", "own"]

    async def test_clearing_every_spawn_leaves_none(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        await _beat(nodes, "cam")
        await nodes.receive_heartbeat("rpi", {"status": "offline"})
        host.placed.clear()

        nodes.drop_removed()

        assert nodes.known["rpi"]["agents"] == []

    async def test_an_online_nodes_listing_is_its_own_to_say(self) -> None:
        host = _Host()
        nodes = _nodes(host)
        await _beat(nodes, "cam")

        nodes.drop_removed("cam")

        assert nodes.known["rpi"]["agents"] == ["cam"]


class TestANodeAwaySinceBeforeMainStarted:
    async def test_it_is_listed_with_its_agents_once_it_has_had_time_to_report(self) -> None:
        host = _Host(cam="attic", mic="attic", fan="")
        host.stopped = {"mic"}
        nodes = _nodes(host)
        nodes.expect_placed()
        assert nodes.listening_since is not None

        nodes.say_offline_nodes(nodes.listening_since + OFFLINE_GRACE_S - 1)
        assert nodes.list_nodes() == []
        nodes.say_offline_nodes(nodes.listening_since + OFFLINE_GRACE_S + 1)

        (listed,) = nodes.list_nodes()
        assert (listed["node"], listed["online"], listed["agents"]) == ("attic", False, ["cam"])
        assert listed["kept"] == ["cam", "mic"]
        assert "offline" in str(nodes.refuses_tasks("attic"))
        (notice,) = host.notices
        assert "/nodes remove attic" in notice
        # Listed on main's word. What the node itself says is still unknown.
        assert nodes.known == {}
        assert nodes.last_listed_on("cam") == ""

        nodes.forget("attic")
        assert nodes.list_nodes() == []

    async def test_its_first_heartbeat_makes_it_a_node_like_any_other(self) -> None:
        host = _Host(cam="rpi")
        nodes = _nodes(host)
        nodes.expect_placed()
        nodes.say_offline_nodes(time.monotonic() + OFFLINE_GRACE_S + 1)

        await _beat(nodes, times=MISSES_BEFORE_ASKING)

        assert nodes.is_online("rpi")
        assert host.notices[1:] == ["Node 'rpi' is back online."]
        assert host.republished == ["rpi"]
