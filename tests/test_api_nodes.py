# SPDX-License-Identifier: Apache-2.0
"""``GET /api/nodes``: the nodes main knows, for a page that opens after they said so.

A node's manifest is retained, so it reaches the server once, when it
subscribes; the dashboard's live feed never carries it to a page opened later.
This is where that page reads it.
"""

import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from wactorz.agents.main.nodes import NodeManager
from wactorz.web import api_system, runtime
from wactorz.web.app import build_app


@pytest.fixture(name="client")
async def client_fixture() -> AsyncIterator[TestClient[web.Request, web.Application]]:
    client = TestClient(TestServer(build_app()))
    await client.start_server()
    yield client
    await client.close()


@pytest.mark.parametrize("path", ["/api/nodes", "/nodes"])
async def test_every_known_node_with_its_machine(
    client: TestClient[web.Request, web.Application], monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    listed: list[dict[str, Any]] = [
        {"node": "rpi", "online": True, "manifest": {"manifest_v": 1, "arch": "aarch64"}}
    ]
    monkeypatch.setattr(api_system, "known_nodes", lambda: listed)

    response = await client.get(path)

    assert response.status == 200
    assert await response.json() == {"nodes": listed}


async def test_without_main_there_are_none(
    client: TestClient[web.Request, web.Application], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_system, "known_nodes", list)

    assert await (await client.get("/api/nodes")).json() == {"nodes": []}


class _Main:
    """Main as the handler asks it: which nodes it knows, and to remove one."""

    def __init__(self, **last_seen: float) -> None:
        self.nodes = NodeManager()
        self.nodes.known = {
            name: {"last_seen": seen, "agents": ["cam"]} for name, seen in last_seen.items()
        }
        self.removed: list[str] = []

    async def remove_node(self, node: str) -> list[str]:
        self.removed.append(node)
        return ["cam"]


class TestRemovingANode:
    async def test_an_offline_one_goes_with_its_agents(
        self,
        client: TestClient[web.Request, web.Application],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        main = _Main(attic=0.0)
        monkeypatch.setattr(api_system, "find_main_actor", lambda _registry: main)
        monkeypatch.setitem(runtime.state, "nodes", {"attic": {"node": "attic"}})

        response = await client.delete("/api/nodes/attic")

        assert response.status == 200
        assert await response.json() == {"removed": ["cam"]}
        assert main.removed == ["attic"]
        assert runtime.state["nodes"] == {}

    @pytest.mark.parametrize(("node", "status"), [("rpi", 409), ("nowhere", 404)])
    async def test_an_online_or_unknown_one_is_refused(
        self,
        client: TestClient[web.Request, web.Application],
        monkeypatch: pytest.MonkeyPatch,
        node: str,
        status: int,
    ) -> None:
        main = _Main(rpi=time.time())
        monkeypatch.setattr(api_system, "find_main_actor", lambda _registry: main)

        response = await client.delete(f"/api/nodes/{node}")

        assert response.status == status
        assert node in (await response.json())["error"]
        assert main.removed == []

    async def test_without_main_it_says_so(
        self,
        client: TestClient[web.Request, web.Application],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(api_system, "find_main_actor", lambda _registry: None)

        assert (await client.delete("/api/nodes/rpi")).status == 503
