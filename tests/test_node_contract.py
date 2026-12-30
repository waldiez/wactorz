# SPDX-License-Identifier: Apache-2.0
"""The contract between main and a node, pinned.

A node is whatever answers on `nodes/<name>/...`. Main never sees what that is;
it sees topics, payload fields and, on the node's own disk, a state file. Those
three are the contract, and this file is where they are written down, so every
runtime that has answered on those topics is held to the same one.

That has already happened once: nodes ran a single deployed file, and they now
run the package under `wactorz/node/`. A node still in the field runs the old
one, which is why the fields main fills in for a heartbeat that omits them are
part of the contract too.

Each constant below is the contract as it stands. A change to one is a change
both sides have to make together, which is the point of failing here first.
"""

import ast
import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest

import wactorz
from wactorz.agents.main.nodes import DEFAULT_NODE_RUNTIME, NodeManager
from wactorz.core.actor import Actor, Message
from wactorz.node import runner as node_runner
from wactorz.node.agent import NodeAgent
from wactorz.node.runner import NodeRunner

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "wactorz"
NODE_PACKAGE = PACKAGE / "node"

# ── Topics ─────────────────────────────────────────────────────────────────────

#: Main publishes, the node subscribes. Named by the segment after `nodes/<name>/`.
CONTROL_TOPICS = frozenset(
    {
        "spawn",
        "desired_state",
        "stop",
        "stop_all",
        "restart",
        "restart_agent",
        "migrate",
        # Asks the node for the program an agent is actually running. Signed
        # like the rest: it commands nothing, but main acting on the answer
        # rests on main having asked.
        "code_request",
        # Clear one agent's chat, state or counters here, or every agent's, as
        # main has cleared its own records of them.
        "reset",
        # Have an agent here serve another version of a model it names, with
        # the new pin: a pointer the agent's pin follows has moved.
        "swap_model",
        # Main kept, or could not keep, a recorded file the node sent.
        "data_ack",
        # A person's answer in words for an agent here, from main, signed.
        "answer",
        # An agent's blob, in chunks, as main places it here, and an artifact an
        # agent here names, as main answers `artifact_request`. Not signed: the
        # signed spawn names its hash, and only a match is used.
        "blob",
    }
)

#: The node publishes, main subscribes.
REPORT_TOPICS = frozenset(
    {
        "heartbeat",
        "spawn_ack",
        "state_return",
        "migrate_result",
        # A repair happened here. Carries no code by design -- the program
        # travels only on `code_return`, in answer to a request.
        "code_changed",
        # The program itself, quoting the token main asked with.
        "code_return",
        # What the machine is. Retained; sent at start and after an install.
        "manifest",
        # An agent's blob, in chunks, as the node hands it back. Its hash is
        # named by the state return that follows it.
        "blob_return",
        # The artifacts an agent spawned here names and the node does not hold,
        # by hash. Main answers on `blob` for those an agent placed here names.
        "artifact_request",
        # A reset done, quoting main's request and naming the agents it cleared.
        "reset_done",
        # How a swap went, quoting main's token: the version served now, or why not.
        "swap_ack",
        # A recorded file is on its way on `blob_return`: its source, path, hash and size.
        "data_file",
    }
)

#: The node's reply channel. A node addresses a request to main with a
#: `_reply_topic` of its own choosing under here, and main answers on it. Main
#: never spells the topic out, so it is not in the sets above.
REPLY_TOPIC = "reply"

#: Published by the node and read by nobody on the server. `list` asks the
#: node to publish `agents`, and nothing on the server asks. A runtime
#: replacing the one here need not carry them, and a change that puts them to
#: use moves them into REPORT_TOPICS.
#:
#: `logs` used to be here as well, because a node said some things under
#: `nodes/<name>/logs` where nothing was listening. Everything it says now goes
#: to `agents/<name>/logs`, which the dashboard does relay.
UNUSED_TOPICS = frozenset({"list", "agents"})

NODE_TOPICS = CONTROL_TOPICS | REPORT_TOPICS | {REPLY_TOPIC} | UNUSED_TOPICS

# ── Payloads ───────────────────────────────────────────────────────────────────

#: Fields main reads off a node heartbeat. `version`, `runtime`, `signing`,
#: `signing_failures` and `namespace` are the ones a node may omit -- an older
#: runner does -- and main fills in for it.
HEARTBEAT_FIELDS = frozenset(
    {
        "node",
        "node_id",
        "timestamp",
        "agents",
        "agent_count",
        "pid",
        "uptime_s",
        "cpu_pct",
        "mem_used_mb",
        "mem_free_mb",
        "swap_used_mb",
        "load_1m",
        "load_5m",
        "disk_free_mb",
        "temp_c",
        "throttled",
        "version",
        "runtime",
        "signing",
        "signing_failures",
        "tls",
        "slow_retry",
        "pending",
        "namespace",
    }
)

#: Fields of a node's manifest. Whether an agent can run on a node is judged
#: from them, so a renamed one is a placement made on nothing.
MANIFEST_FIELDS = frozenset(
    {
        "node",
        "version",
        "runtime",
        "timestamp",
        "manifest_v",
        "arch",
        "os",
        "os_release",
        "python",
        "model",
        "container",
        "cpu_count",
        "ram_total_mb",
        "swap_total_mb",
        "disk",
        "gpu",
        "devices",
        "packages",
        # The library agents the node can build, by import path.
        "agents",
        # That it builds a library agent from code sent with its spawn.
        "code_bundles",
        # That it clears its own agents' copies when main resets them.
        "resets",
        # That it takes a person's answer in words for its agents, from main.
        "free_text_answers",
        # That an agent runs under the id its spawn names.
        "actor_ids",
        "tasks_by_node",
        # That it waits for the chat uploads a task names before the agent runs.
        "takes_uploads",
    }
)

#: Spawn config fields the node acts on. Anything else rides along untouched
#: and comes back on a migrate.
#:
#: A node reads more of the config than it once did, because it now builds the
#: same `DynamicAgent` main does: the description, the schemas, the declared
#: capabilities and the `trusted` flag all reach the agent rather than being
#: carried and ignored.
SPAWN_CONFIG_FIELDS = frozenset(
    {
        "name",
        # The id main's spawn registry keeps; a node too old for it derives
        # one from the name.
        "actor_id",
        "code",
        "poll_interval",
        "task_timeout_s",
        "description",
        "input_schema",
        "output_schema",
        "capabilities",
        "trusted",
        "max_restarts",
        "restart_delay",
        "install",
        "replace",
        "_initial_state",
        "_migration_token",
        # A library agent, built from a package on the node: what to build,
        # and what its constructor or `agent.options` is given.
        "target",
        "options",
        # Its code, when the node does not have it installed: see core/bundles.py.
        "bundle",
    }
)

SPAWN_ACK_FIELDS = frozenset({"agent", "migration_token", "node", "timestamp"})
STATE_RETURN_FIELDS = frozenset(
    {"agent", "return_token", "config", "state", "state_keys_dropped", "from_node", "timestamp"}
)
MIGRATE_RESULT_FIELDS = frozenset({"success", "agent", "timestamp"})

# ── On-disk state ──────────────────────────────────────────────────────────────

#: Where a node keeps an agent's persisted keys, relative to its state
#: directory, and in what form. A runtime that replaces the runner reads and
#: writes this same file, so an upgraded node keeps every agent's memory.
STATE_FILE_SUFFIX = "_state.json"

# ── Helpers ────────────────────────────────────────────────────────────────────

_LEAF = re.compile(r"[a-z_]+")
_NODE_TOPIC = re.compile(r"nodes/(?:\{[^}]+\}|\+)/([a-z_]+)")


def _helper_leaves(source: str) -> set[str]:
    """The leaves named in ``node_topic(<node>, "<leaf>", ...)`` calls; a wildcard is no leaf."""
    leaves: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and len(node.args) >= 2):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        leaf = node.args[1]
        if name != "node_topic" or not isinstance(leaf, ast.Constant):
            continue
        if isinstance(leaf.value, str) and _LEAF.fullmatch(leaf.value):
            leaves.add(leaf.value)
    return leaves


def _topic_segments(source: str) -> set[str]:
    """The node topic leaves ``source`` names, spelled out or through `node_topic`."""
    return set(_NODE_TOPIC.findall(source)) | _helper_leaves(source)


def _node_source() -> str:
    """Every line the node runtime is made of, as one string to scan."""
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(NODE_PACKAGE.rglob("*.py")))


def _server_sources() -> list[Path]:
    return [p for p in PACKAGE.rglob("*.py") if NODE_PACKAGE not in p.parents]


def _runner(tmp_path: Path) -> NodeRunner:
    return NodeRunner("localhost", 1883, "rpi", state_dir=str(tmp_path))


def _runner_with_capture(tmp_path: Path) -> tuple[NodeRunner, list[tuple[str, Any]]]:
    """A runner whose publishes are captured, and whose loops stop after one."""
    runner = _runner(tmp_path)
    runner._running = True
    published: list[tuple[str, Any]] = []

    async def publish(topic: str, data: Any, retain: bool = False) -> None:
        published.append((topic, data))
        runner._running = False

    runner.publish = publish  # type: ignore[method-assign]
    return runner, published


# ── Topics: both sides name the same set ───────────────────────────────────────


class TestTopics:
    def test_the_runner_speaks_exactly_the_contract_topics(self) -> None:
        found: set[str] = set()
        for path in sorted(NODE_PACKAGE.rglob("*.py")):
            found |= _topic_segments(path.read_text(encoding="utf-8"))
        assert found == NODE_TOPICS

    def test_main_speaks_only_contract_topics(self) -> None:
        found: set[str] = set()
        for path in _server_sources():
            found |= _topic_segments(path.read_text(encoding="utf-8"))
        assert found <= NODE_TOPICS, found - NODE_TOPICS

    def test_every_control_topic_is_published_by_main(self) -> None:
        found: set[str] = set()
        for path in _server_sources():
            found |= _topic_segments(path.read_text(encoding="utf-8"))
        assert found >= CONTROL_TOPICS, CONTROL_TOPICS - found

    def test_every_report_topic_is_read_by_main(self) -> None:
        found: set[str] = set()
        for path in _server_sources():
            found |= _topic_segments(path.read_text(encoding="utf-8"))
        assert found >= REPORT_TOPICS, REPORT_TOPICS - found

    def test_main_answers_on_the_reply_topic_the_node_chose(self) -> None:
        # The runner mints reply topics under its own name; main publishes to
        # whatever `_reply_topic` the request carried. Neither side may spell
        # the other's half.
        assert f'node_topic(agent.node, "{REPLY_TOPIC}", ' in _node_source()
        bridge = (PACKAGE / "agents" / "main" / "llm_bridge.py").read_text(encoding="utf-8")
        assert 'data.get("_reply_topic")' in bridge

    def test_the_unused_topics_stay_unused_until_someone_reads_them(self) -> None:
        found: set[str] = set()
        for path in _server_sources():
            found |= _topic_segments(path.read_text(encoding="utf-8"))
        assert not (UNUSED_TOPICS & found), UNUSED_TOPICS & found


# ── Manifest ───────────────────────────────────────────────────────────────────


class TestManifest:
    async def test_the_runner_sends_every_field_retained(self, tmp_path: Path) -> None:
        runner = _runner(tmp_path)
        published: list[tuple[str, Any, bool]] = []

        async def publish(topic: str, data: Any, retain: bool = False) -> None:
            published.append((topic, data, retain))

        runner.publish = publish  # type: ignore[method-assign]

        await asyncio.wait_for(runner._publish_manifest(), timeout=5.0)

        ((topic, payload, retain),) = published
        assert (topic, retain) == ("nodes/rpi/manifest", True)
        assert set(payload) == MANIFEST_FIELDS, set(payload) ^ MANIFEST_FIELDS
        assert payload["version"] == wactorz.__version__

    async def test_main_keeps_what_the_runner_sends(self, tmp_path: Path) -> None:
        runner = _runner(tmp_path)
        published: list[Any] = []

        async def publish(_topic: str, data: Any, retain: bool = False) -> None:
            published.append(json.loads(json.dumps(data)))

        runner.publish = publish  # type: ignore[method-assign]
        await asyncio.wait_for(runner._publish_manifest(), timeout=5.0)
        nodes = NodeManager()

        await nodes.receive_node_message("nodes/rpi/manifest", json.dumps(published[0]).encode())

        assert nodes.node_manifests["rpi"] == published[0]


# ── Heartbeat ──────────────────────────────────────────────────────────────────


class _Idle(Actor):
    async def handle_message(self, msg: Message) -> None:
        return None


class TestHeartbeat:
    async def test_the_runner_sends_every_contract_field(self, tmp_path: Path) -> None:
        runner, published = _runner_with_capture(tmp_path)

        await asyncio.wait_for(runner._node_heartbeat_loop(interval=0), timeout=2.0)

        assert len(published) == 1
        topic, payload = published[0]
        assert topic == "nodes/rpi/heartbeat"
        assert set(payload) >= HEARTBEAT_FIELDS, HEARTBEAT_FIELDS - set(payload)

    async def test_agents_starting_or_waiting_to_be_restarted_are_named_as_pending(
        self, tmp_path: Path
    ) -> None:
        # Not running, so not among the agents; left out altogether, main would
        # take them for missing.
        runner, published = _runner_with_capture(tmp_path)
        runner._starting.add("installing")
        runner.supervisor.supervise("crashed", lambda: _Idle(name="crashed"))
        runner.supervisor.supervise("ended", lambda: _Idle(name="ended"))
        runner.supervisor._specs["ended"].retired = True

        await asyncio.wait_for(runner._node_heartbeat_loop(interval=0), timeout=2.0)

        _, payload = published[0]
        assert payload["agents"] == []
        assert payload["pending"] == ["crashed", "installing"]

    async def test_the_runner_names_its_version_and_runtime(self, tmp_path: Path) -> None:
        runner, published = _runner_with_capture(tmp_path)

        await asyncio.wait_for(runner._node_heartbeat_loop(interval=0), timeout=2.0)

        _, payload = published[0]
        assert payload["version"] == wactorz.__version__
        assert payload["runtime"] == node_runner.NODE_RUNTIME == "node"

    def test_the_version_is_the_package_version_because_it_is_the_package(self) -> None:
        # A node runs the installed package, so there is no second version to
        # keep in step -- it reports the one it is running.
        runner = NodeRunner.__new__(NodeRunner)
        runner.node_name = "rpi"

        assert runner._node_identity()["version"] == wactorz.__version__

    def test_transitional_heartbeats_carry_the_identity_too(self, tmp_path: Path) -> None:
        runner, _ = _runner_with_capture(tmp_path)

        identity = runner._node_identity()

        assert identity == {
            "node": "rpi",
            "version": wactorz.__version__,
            "runtime": "node",
        }

    async def test_main_records_version_and_runtime(self) -> None:
        nodes = NodeManager()

        await nodes.receive_heartbeat("rpi", {"agents": [], "version": "9.9.9", "runtime": "node"})

        (entry,) = nodes.list_nodes()
        assert entry["version"] == "9.9.9"
        assert entry["runtime"] == "node"

    async def test_main_tolerates_a_heartbeat_without_them(self) -> None:
        # A node still running the single deployed file says nothing; main must
        # not treat that as an error, and must not mistake it for the package.
        nodes = NodeManager()

        await nodes.receive_heartbeat("rpi", {"agents": ["a"]})

        (entry,) = nodes.list_nodes()
        assert entry["version"] is None
        assert entry["runtime"] == DEFAULT_NODE_RUNTIME == "runner"
        assert entry["agents"] == ["a"]


# ── Spawn config and the replies a node sends ──────────────────────────────────


class TestPayloadShapes:
    def test_the_runner_reads_only_contract_spawn_fields(self) -> None:
        found = set(re.findall(r'config\.(?:get|pop)\("([a-z_]+)"', _node_source()))
        assert found == SPAWN_CONFIG_FIELDS, found ^ SPAWN_CONFIG_FIELDS

    @pytest.mark.parametrize(
        ("topic", "fields"),
        [
            ("spawn_ack", SPAWN_ACK_FIELDS),
            ("state_return", STATE_RETURN_FIELDS),
            ("migrate_result", MIGRATE_RESULT_FIELDS),
        ],
    )
    def test_the_runner_publishes_the_contract_fields(
        self, topic: str, fields: frozenset[Any]
    ) -> None:
        # Every literal payload published on the topic names at least these
        # keys. Read from source: the paths that publish them need a broker
        # and a running agent, and the shape is what is being pinned.
        source = _node_source()
        pattern = re.compile(
            r'node_topic\(self\.node_name, "' + topic + r'"\),\s*\{(.*?)\n\s*\}', re.DOTALL
        )
        bodies = pattern.findall(source)
        assert bodies, f"no literal payload published on {topic}"
        for body in bodies:
            keys = set(re.findall(r'"([a-z_]+)":', body))
            assert fields <= keys, (topic, fields - keys)


# ── State file ─────────────────────────────────────────────────────────────────


class TestStateFile:
    def test_the_file_lives_under_the_agent_name_as_json(self, tmp_path: Path) -> None:
        agent = NodeAgent({"name": "temp-sensor", "code": ""}, _runner(tmp_path))

        agent._persistent_state = {"readings": [1, 2], "note": "δοκιμή"}
        agent._state_file.save(agent._persistent_state)

        path = tmp_path / f"temp-sensor{STATE_FILE_SUFFIX}"
        assert agent._state_file.path == path
        assert json.loads(path.read_text(encoding="utf-8")) == agent._persistent_state

    def test_a_name_with_path_separators_stays_in_the_directory(self, tmp_path: Path) -> None:
        agent = NodeAgent({"name": "a/b\\c", "code": ""}, _runner(tmp_path))

        assert agent._state_file.path.parent == tmp_path
        assert agent._state_file.path.name == f"a_b_c{STATE_FILE_SUFFIX}"

    def test_a_fresh_agent_reads_what_the_last_one_wrote(self, tmp_path: Path) -> None:
        # The upgrade path in one test: whatever runtime wrote the file, the
        # next one to start on this node finds the agent's memory intact.
        runner = _runner(tmp_path)
        first = NodeAgent({"name": "temp-sensor", "code": ""}, runner)
        first.persist("count", 3)

        second = NodeAgent({"name": "temp-sensor", "code": ""}, runner)

        assert second._persistent_state == {"count": 3}
        assert second.recall("count") == 3

    def test_a_file_written_by_the_deployed_runner_is_read_by_the_package(
        self, tmp_path: Path
    ) -> None:
        # What an upgraded node depends on: the file the single deployed file
        # wrote is the file the package reads, under the same name.
        (tmp_path / f"temp-sensor{STATE_FILE_SUFFIX}").write_text(
            json.dumps({"calibration": 1.5}), encoding="utf-8"
        )

        agent = NodeAgent({"name": "temp-sensor", "code": ""}, _runner(tmp_path))

        assert agent.recall("calibration") == 1.5

    def test_a_migration_snapshot_wins_over_a_stale_file(self, tmp_path: Path) -> None:
        # The agent lived here before, moved away, and is coming back: the file
        # on disk is the older incarnation and the snapshot is authoritative.
        (tmp_path / f"temp-sensor{STATE_FILE_SUFFIX}").write_text(
            json.dumps({"count": 1, "ghost": True}), encoding="utf-8"
        )

        agent = NodeAgent(
            {"name": "temp-sensor", "code": "", "_initial_state": {"count": 9}},
            _runner(tmp_path),
        )

        assert agent._persistent_state == {"count": 9}

    def test_deleting_an_agent_removes_its_memory(self, tmp_path: Path) -> None:
        agent = NodeAgent({"name": "temp-sensor", "code": ""}, _runner(tmp_path))
        agent.persist("count", 3)

        assert agent.delete_state() is True
        assert not agent._state_file.path.exists()
        assert not agent._persistent_state
