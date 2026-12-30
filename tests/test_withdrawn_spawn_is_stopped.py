# SPDX-License-Identifier: Apache-2.0
"""A spawn withdrawn while its node is away does not start when the node returns.

A spawn published to an offline node waits in the node's broker session and is
delivered on its return, whatever main has decided since. A stop published after
it waits behind it and undoes it. Delete and a rolled-back migration send one,
and so does clearing the spawns in a reset, which is pinned here.
"""

from typing import Any

import pytest

from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.web import lifecycle, runtime

# ── A reset clears the spawns ──────────────────────────────────────────────────


class _Nodes:
    def __init__(self, online: set[str]) -> None:
        self.online = online

    def is_online(self, name: str) -> bool:
        return name in self.online


class _Main:
    """The surface `purge_spawn_reconcile` reaches on the main actor."""

    def __init__(self, registry: dict[str, dict[str, Any]], online: set[str]) -> None:
        self.registry = dict(registry)
        self.nodes = _Nodes(online)
        self.published: list[tuple[str, Any, int]] = []

    def _get_spawn_registry(self) -> SpawnRegistry:
        return SpawnRegistry.from_names(self.registry)

    def _remove_from_spawn_registry(
        self, name: str, node: str | None = None, *, actor_id: str | None = None
    ) -> None:
        self.registry.pop(name, None)

    def _clear_spawn_registry(self) -> None:
        self.registry = {}

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = None, remove_name: str | None = None
    ) -> None:
        return None

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None:
        self.published.append((topic, payload, qos))


REGISTRY = {
    "collector": {"node": "rpi"},
    "fan": {"node": "rpi"},
    "lamp": {"node": "nuc"},
    "local": {},
}


@pytest.fixture(autouse=True)
def _no_live_nodes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(runtime.state, "nodes", {})
    monkeypatch.setattr(runtime, "mqtt_client_ref", None)


def _use(monkeypatch: pytest.MonkeyPatch, main: _Main | None) -> None:
    monkeypatch.setattr(lifecycle, "find_main_actor", lambda _registry: main)


class TestClearingSpawns:
    async def test_every_withdrawn_agent_on_an_offline_node_is_stopped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _Main(REGISTRY, online={"nuc"})
        _use(monkeypatch, main)

        await lifecycle.purge_spawn_reconcile(None)

        assert sorted(main.published, key=lambda sent: sent[1]["name"]) == [
            ("nodes/rpi/stop", {"name": "collector"}, 1),
            ("nodes/rpi/stop", {"name": "fan"}, 1),
        ]

    async def test_one_withdrawn_agent_stops_only_itself(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _Main(REGISTRY, online=set())
        _use(monkeypatch, main)

        await lifecycle.purge_spawn_reconcile("collector")

        assert main.published == [("nodes/rpi/stop", {"name": "collector"}, 1)]

    async def test_an_agent_on_an_online_node_is_left_running(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Nothing is queued for a node that is connected, and this reset does not
        # stop the agents it forgets anywhere else.
        main = _Main(REGISTRY, online={"nuc"})
        _use(monkeypatch, main)

        await lifecycle.purge_spawn_reconcile("lamp")

        assert main.published == []

    async def test_without_a_main_actor_nothing_is_sent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, None)

        await lifecycle.purge_spawn_reconcile(None)  # must not raise
