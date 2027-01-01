# SPDX-License-Identifier: Apache-2.0
"""What main knows about remote nodes, and the questions it answers about them.

A node reports itself by heartbeat: who it is, which agents it is running, and
some system metrics. Everything here reads that one dict — whether a node counts
as up, which ones do, what to show, and which node is running a given agent.

Freshness is one constant rather than a number written at each call site. The
four readers have to agree: a node that the listing calls online while the
migration check calls it gone is a node nothing can be done with, and the
disagreement would only appear at the boundary.

Deliberately knows nothing about MQTT, the registry or the actor system. It is a
dict of heartbeats with questions attached, so it can be tested as one.
"""

import asyncio
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from ..._version import __version__
from ...config import CONFIG, MODEL_CODE_NODE, NODE_SIGNING
from ...core import topic_bus
from ...core.actor import derive_actor_id
from ...core.compatibility import compatible
from ...core.identity import given_actor_id
from ...core.manifests import NodeManifest
from ...core.mqtt import (
    SERVER_SESSION_EXPIRY_SECONDS,
    client_id,
    install_id,
    mqtt_client,
    reconnect_wait,
    session_kwargs,
    user_properties,
)
from ...core.node_publications import Stamp, admit, signed_stamp
from ...core.topic_bus import TopicContract
from ...core.topics import (
    NAMESPACE,
    NODES,
    every_namespace,
    namespace_of,
    node_topic,
    own_topic_parts,
)
from .hosts import NodeHost
from .installs import HEALTH_TOPIC, OtherInstalls
from .manifests import ManifestRegistry
from .spawn_registry import SpawnRegistry, placed_on
from .voices import speaks_for

logger: logging.Logger = logging.getLogger(__name__)

#: How long to wait before reconnecting after the broker goes away.
RECONNECT_DELAY_S = 5.0

#: What a node is running when its heartbeat does not say. The single-file
#: runner predates the `runtime` field, so silence means that runtime.
DEFAULT_NODE_RUNTIME = "runner"

#: Consecutive heartbeats an agent must be missing from before main sends its
#: node the desired state again.
#:
#: One miss is a gap -- a slow node, a dropped packet, a heartbeat that crossed
#: a restart. Several in a row, from a node that is up, can mean the node never
#: got its list: the broker holds it, and a broker can lose what it holds.
MISSES_BEFORE_ASKING = 3

#: Heartbeats the node is then given to start the agent, before the user is told
#: it is not running there.
MISSES_BEFORE_SAYING = 3

#: How recently a node must have reported to count as online.
#:
#: Short on purpose: this drives the indicator a person is looking at, so a node
#: that has gone away should say so quickly. It is not the window for saying in
#: chat that a node is offline, which waits considerably longer, so a brief
#: network gap costs a grey dot rather than a message.
ONLINE_WINDOW_S = 30.0

#: Told of each heartbeat main takes, with the node and what main took from it.
HeartbeatWatcher = Callable[[str, dict[str, Any]], Awaitable[None]]

#: How many runs of one node's runner to remember the newest heartbeat of. A
#: heartbeat from a run forgotten is taken as a new run's; a node restarts far
#: less often than this many times while main runs.
RUNS_REMEMBERED = 16

#: The least time between two republishes of one node's desired state prompted by
#: what its heartbeats say about signing. A node reporting failures on every
#: heartbeat would otherwise have it republished on every one.
SIGNING_REPUBLISH_INTERVAL_S = 60.0


def _as_count(value: object) -> int:
    """A count a heartbeat reported, or 0 for anything that is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(value, 0)


def _as_names(value: object) -> list[str]:
    """A list of agent names from a heartbeat, or none if it is not one."""
    if not isinstance(value, list):
        return []
    return [name for name in value if isinstance(name, str)]


def _as_number(value: object) -> float | int | None:
    """A reading a heartbeat reported, or None for anything that is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _as_flags(value: object) -> list[str] | None:
    """The throttle flags a heartbeat reported; None when it could not tell."""
    if not isinstance(value, list):
        return None
    return [flag for flag in value if isinstance(flag, str)]


#: What a node says about how close it is to running out, under the names it
#: says it. Copied as they arrive into what main knows and what it lists; a
#: heartbeat from a runner older than a reading leaves it None, which is "not
#: known" -- never zero, which would read as nothing left.
RESOURCE_READINGS = (
    "cpu_pct",
    "mem_used_mb",
    "mem_free_mb",
    "swap_used_mb",
    "load_1m",
    "load_5m",
    "disk_free_mb",
    "temp_c",
)


#: How long a node may stay silent before main says it is offline.
#:
#: Longer than the window above on purpose. That one drives the indicator in the
#: dashboard, where being quick to say "offline" costs nothing; this one writes
#: in the chat and has tasks for the node refused, which a blip should not.
OFFLINE_GRACE_S = 90.0

#: How often the watcher looks for nodes that have gone quiet.
OFFLINE_CHECK_INTERVAL_S = 15.0


def _runner_restarted(record: dict[str, Any], before: dict[str, Any]) -> bool:
    """Whether two heartbeats of one node came from different runs of its runner."""
    if record.get("pid") != before.get("pid"):
        return True
    uptime, was_uptime = record.get("uptime_s"), before.get("uptime_s")
    if isinstance(uptime, (int, float)) and isinstance(was_uptime, (int, float)):
        return uptime < was_uptime
    return False


def _started_since(
    record: dict[str, Any], before: dict[str, Any] | None, stopped_at: float
) -> bool:
    """Whether ``record``, what main last heard from a node, came from a runner started since ``stopped_at``.

    ``stopped_at`` is when the runner before it was told to stop, on this
    machine's clock, and ``before`` what main had heard from that one. The old
    runner can be heard after that: a heartbeat on its way, and its goodbye.

    A runner up for longer than it has been since ``stopped_at`` is the old one,
    which no difference between the two machines' clocks can change. A new
    process id says as much by itself, for a node whose clock is set while it
    starts, as that of a board with no battery is, and so does any id when none
    was heard from the old one. An id that is the same says nothing, since in a
    container it always is.
    """
    seen = record.get("last_seen", 0.0)
    if record.get("away") or seen <= stopped_at:
        return False
    uptime, pid = record.get("uptime_s"), record.get("pid")
    if isinstance(uptime, (int, float)) and uptime <= seen - stopped_at:
        return True
    if pid is not None and pid != (before or {}).get("pid"):
        return True
    if NODE_SIGNING == "enforce" and record.get("signed") is False:
        # A sign of life and no more: what the record says of the process is
        # from an earlier heartbeat (`_take_unsigned`).
        return True
    return uptime is None and pid is None


def _never(_name: str) -> bool:
    return False


def _unsigned_notice(node_name: str) -> str:
    """What the chat notice saying ``node_name`` does not sign is about, to withdraw it by."""
    return f"unsigned-node:{node_name}"


def remote_actor_id(agent_name: str, node: str, spawn_registry: SpawnRegistry) -> str:
    """The actor id the agent ``agent_name`` on ``node`` runs under: the one its spawn registry entry keeps.

    A node's heartbeat names its agents but not their ids. An agent main has no
    entry for was not spawned by main, and runs under its name's derived id, as
    every agent did before ids were kept.
    """
    entry = spawn_registry.at(agent_name, node) or {}
    return given_actor_id(entry.get("actor_id")) or derive_actor_id(agent_name)


class NodeManager:
    """The known remote nodes, keyed by name.

    Each entry is what the node last sent: ``last_seen``, ``agents``, and
    whatever system metrics it included. Entries are written by the heartbeat
    listener and read from here.
    """

    def __init__(
        self, host: NodeHost | None = None, manifests: ManifestRegistry | None = None
    ) -> None:
        self.host = host
        #: The shape of each entry: see `wactorz.core.heartbeats.NodeHeartbeat`'s
        #: docstring for how it differs from the wire heartbeat.
        self.known: dict[str, dict[str, Any]] = {}
        #: Consulted before filling a gap: a manifest, when one has arrived, is
        #: better than anything a spawn config can say.
        self.manifest_registry: ManifestRegistry = (
            manifests if manifests is not None else ManifestRegistry(host)
        )
        #: (node, agent) -> consecutive heartbeats that agent has been missing.
        self.agent_misses: dict[tuple[str, str], int] = {}
        #: (node, agent) -> the misses counted when the desired state was sent
        #: again for it, since the node's runner last started. Once each: an agent
        #: that keeps failing would otherwise be started afresh every time it goes.
        self.asked_again: dict[tuple[str, str], int] = {}
        #: Whether an agent of this name is being moved. `Migration` answers it;
        #: until there is one, none is.
        self.being_moved: Callable[[str], bool] = _never
        #: node -> monotonic time of its last heartbeat. `last_seen` is the wall
        #: clock, for showing; a clock that is set must not make a node silent.
        self.heard_at: dict[str, float] = {}
        #: Monotonic time the heartbeat subscription began, None while there is
        #: none. Silence main could not have heard through is not counted.
        self.listening_since: float | None = None
        #: Nodes said in chat to be offline and not heard from since.
        self.given_up: set[str] = set()
        #: Nodes that had agents when main started, which should report to it.
        self.expected: set[str] = set()
        #: Nodes a deploy is restarting right now. Their silence and their empty
        #: heartbeats are main's own doing, not a crash, and are not acted on.
        self.redeploying: set[str] = set()
        #: For each node being deployed, what was last heard from the runner it
        #: replaces, and when that one was told to stop.
        self._replaced: dict[str, tuple[dict[str, Any] | None, float]] = {}
        #: node -> monotonic time its desired state was last republished because of
        #: what its heartbeat said about signing.
        self.signing_republished_at: dict[str, float] = {}
        #: node -> what its machine is, from its retained manifest. Kept apart
        #: from `known`: a node sends it when it starts, and the broker hands it
        #: over on subscribing, either of which may be before any heartbeat.
        self.node_manifests: dict[str, NodeManifest] = {}
        #: node -> run id -> the count of the newest signed heartbeat from that run,
        #: so each heartbeat is taken once. See `wactorz.core.node_publications`.
        self.heartbeat_counts: dict[str, OrderedDict[str, int]] = {}
        #: Nodes already said in chat to be sending unsigned heartbeats.
        self.unsigned_reported: set[str] = set()
        #: Nodes already said in chat to run agents under ids other than theirs.
        self.ids_reported: set[str] = set()
        #: (namespace, node) pairs already said in chat to be on another namespace.
        self.namespaces_reported: set[tuple[str, str]] = set()
        #: Another install heard on this one's topics, from its health.
        self.installs: OtherInstalls = OtherInstalls(host)
        #: Told of every heartbeat taken, as main took it: the dashboard shows a
        #: node from this, never from the broker, where anyone may publish one.
        self.watchers: list[HeartbeatWatcher] = []

    def list_nodes(self) -> list[dict[str, Any]]:
        """Every node, with its age resolved to an `online` flag.

        That is each one in `known`, and each that had agents when main started
        and has been silent since for too long. The latter is listed
        with the agents it should be running and a `last_seen` of 0. It is not
        in `known`, which holds only what nodes said themselves.

        The key names are a contract beyond this module: the dashboard reads
        them off the wire, so a renamed or dropped key is invisible from here
        and visible there.
        """
        now = time.time()
        registry = self.host._get_spawn_registry() if self.host is not None else SpawnRegistry()
        placed: dict[str, set[str]] = {}
        for entry in registry:
            placed.setdefault(placed_on(entry), set()).add(entry["name"])
        unheard = {
            name: {"agents": [entry["name"] for entry in registry.running_on(name)]}
            for name in sorted(self.given_up - self.known.keys())
        }
        return [
            {
                "node": name,
                "agents": info.get("agents", []),
                # Every agent that belongs to it, running or not: also those
                # starting, stopped, or away with an offline node.
                "kept": sorted(
                    {*info.get("agents", []), *info.get("pending", []), *placed.get(name, ())}
                ),
                "last_seen": info.get("last_seen", 0),
                "online": self._is_fresh(info, now),
                "pid": info.get("pid"),
                "version": info.get("version"),
                "runtime": info.get("runtime", DEFAULT_NODE_RUNTIME),
                "uptime_s": info.get("uptime_s"),
                **{reading: info.get(reading) for reading in RESOURCE_READINGS},
                "throttled": info.get("throttled"),
                # Agents whose restarts the node's supervisor has slowed down.
                "slow_retry": info.get("slow_retry", []),
                # What the machine is; None from a node that has not said.
                "manifest": self.node_manifests.get(name),
            }
            for name, info in {**self.known, **unheard}.items()
        ]

    def is_listed(self, node_name: str) -> bool:
        """Whether :meth:`list_nodes` lists `node_name`."""
        return node_name in self.known or node_name in self.given_up

    def is_online(self, node_name: str) -> bool:
        """Whether `node_name` has reported inside the window.

        A node nobody has heard of is offline rather than an error: callers ask
        about names that came from a user or a stale registry entry.
        """
        info = self.known.get(node_name)
        return bool(info) and self._is_fresh(info, time.time())

    def online_names(self) -> list[str]:
        """The online nodes, sorted — this reaches a person in an error message."""
        return sorted(name for name in self.known if self.is_online(name))

    def begin_redeploy(self, node_name: str) -> None:
        """Say that `node_name` is about to be stopped and started by a deploy.

        Until :meth:`end_redeploy`, nothing is said or asked about agents its
        heartbeats stop listing, or about the heartbeats stopping altogether.
        Both are what a redeploy looks like from here: the old process is
        killed, the new one comes up with no agents and only then reconciles
        against the desired state.
        """
        self.redeploying.add(node_name)
        self._replaced[node_name] = (self.known.get(node_name), time.time())

    def new_runner_heard(self, node_name: str) -> bool:
        """Whether the runner a deploy is starting on `node_name` has been heard from.

        Not the one it replaces, which goes on sending heartbeats until it is stopped.
        """
        heard, replaced = self.known.get(node_name), self._replaced.get(node_name)
        return heard is not None and replaced is not None and _started_since(heard, *replaced)

    def end_redeploy(self, node_name: str) -> None:
        """The deploy is over, one way or the other: judge the node normally again.

        The miss counters are reset rather than kept: whatever was counted during
        the deploy was the deploy, and the new node's first heartbeats -- sent
        before it has reconciled -- must not add to that count.
        """
        self.redeploying.discard(node_name)
        self._replaced.pop(node_name, None)
        self._forget_misses(node_name)

    def _forget_misses(self, node_name: str) -> None:
        """Start counting the node's missing agents afresh, and be ready to ask again."""
        for counts in (self.agent_misses, self.asked_again):
            for key in [k for k in counts if k[0] == node_name]:
                counts.pop(key, None)

    def drop_removed(self, name: str | None = None) -> None:
        """Take agents main no longer places on an offline node off that node's listing.

        An online node's next heartbeat leaves out what was removed from it. An
        offline one's last listing stands until it is back, and would go on
        naming an agent deleted meanwhile. Only the agent ``name``, when given.
        """
        if self.host is None:
            return
        registry = self.host._get_spawn_registry()
        for node, info in self.known.items():
            if self.is_online(node):
                continue
            for listing in ("agents", "pending"):
                info[listing] = [
                    agent
                    for agent in info.get(listing, [])
                    if (name is not None and agent != name) or registry.at(agent, node) is not None
                ]

    def version_mismatch(self, node_name: str) -> str | None:
        """Why an agent must not be sent to `node_name`, or None when it may be.

        A node runs the same package as main, from the same release series: its
        agents are built from the same code and speak the same contract, and a
        spawn config main writes today may name something an older node has
        never heard of. A node on another series is refused, with the command
        that brings it level; one that differs in the patch number alone is
        not, so a fix to the server does not mean deploying every node again.

        A node that reports no version at all is not judged here. That is a
        runtime from before the field existed, and what to do about it is the
        signing and runtime handling's call, made on the same heartbeat. Only
        ever asked about a node main has heard from: whether the node is online
        at all is a separate question with its own answer.
        """
        info = self.known.get(node_name)
        if not info:
            return None
        reported = info.get("version")
        if not reported or compatible(__version__, str(reported)):
            return None
        return (
            f"node '{node_name}' is running version {reported}, which does not work with "
            f"this server's {__version__}. Redeploy it with `/deploy {node_name}` so both "
            "run the same release."
        )

    def running_agent(self, name: str) -> str:
        """The online node running `name`, or "" if none currently claims it.

        Empty string rather than None because callers test it as a string. A
        node outside the window does not claim its agents, which is what lets a
        migration proceed rather than refusing on behalf of a node that is gone.
        """
        now = time.time()
        for node_name, info in self.known.items():
            if self._is_fresh(info, now) and name in info.get("agents", []):
                return node_name
        return ""

    def running_agents(self) -> set[str]:
        """Every agent name an online node claims to be running.

        A node outside the window contributes nothing, so an agent counts as
        remote only while something is still reporting it.
        """
        now = time.time()
        return {
            agent
            for info in self.known.values()
            if self._is_fresh(info, now)
            for agent in info.get("agents", [])
        }

    def last_listed_on(self, name: str) -> str:
        """The node whose latest heartbeat lists ``name``, recent or not, or "".

        Unlike `running_agent`, a quiet node still answers: what it last said
        stands until it says something else. An agent it said it is starting,
        or waiting to restart, counts as listed.
        """
        return next(
            (
                node
                for node, info in self.known.items()
                if name in info.get("agents", []) or name in info.get("pending", [])
            ),
            "",
        )

    @staticmethod
    def _is_fresh(info: dict[str, Any], now: float) -> bool:
        """Whether a heartbeat is recent enough to count.

        Missing `last_seen` reads as 0, which is 1970 and always stale — the
        honest answer for a node that has never reported. One whose last word
        was that it is stopping is away at once.
        """
        return not info.get("away") and (now - info.get("last_seen", 0)) < ONLINE_WINDOW_S

    # ── Heartbeats ─────────────────────────────────────────────────────────

    async def heartbeat_listener(self) -> None:
        """Follow node heartbeats and migration results until the actor stops.

        Reconnects on failure, logging the first occurrence of a fault at
        warning and repeats at debug.
        """
        host = self.host
        if host is None:
            return

        last_error: str | None = None
        while host.state.value not in ("stopped", "failed"):
            try:
                self.listening_since = None
                async with mqtt_client(
                    host._mqtt_broker,
                    host._mqtt_port,
                    identifier=client_id("srv", install_id(), "nodes"),
                    **session_kwargs(SERVER_SESSION_EXPIRY_SECONDS),
                ) as client:
                    # Heartbeats are liveness evidence, and a stale one is
                    # worse than none: it is recorded as "seen just now", so a
                    # replayed batch would mark a dead node online. Nodes send
                    # them at QoS 0 for the same reason; asking for more here
                    # would only be misleading, since delivery is the lower of
                    # the two.
                    # Under every namespace, this one's included, so that a node on
                    # the wrong one is heard of rather than missing in silence.
                    for heartbeats in every_namespace(NODES, "+", "heartbeat"):
                        await client.subscribe(heartbeats, qos=0)
                    # Main's own health, from its monitor: another install's tells it apart.
                    await client.subscribe(HEALTH_TOPIC, qos=0)
                    await client.subscribe(node_topic("+", "migrate_result"), qos=1)
                    await client.subscribe(node_topic("+", "manifest"), qos=1)
                    logger.info("[main] Subscribed to node heartbeats.")
                    self.listening_since = time.monotonic()
                    last_error = None
                    async for message in client.messages:
                        if str(message.topic) == HEALTH_TOPIC:
                            self.installs.receive(message.payload)
                            continue
                        await self.receive_node_message(
                            str(message.topic), message.payload, user_properties(message)
                        )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.listening_since = None
                if host.state.value in ("stopped", "failed"):
                    break
                text = str(exc)
                if text != last_error:
                    logger.warning(
                        "[main] Node heartbeat listener error: %s. Reconnecting in %ss…",
                        exc,
                        int(RECONNECT_DELAY_S),
                    )
                    last_error = text
                else:
                    logger.debug(
                        "[main] Node heartbeat listener still unavailable — retrying in %ss…",
                        int(RECONNECT_DELAY_S),
                    )
                await asyncio.sleep(reconnect_wait(RECONNECT_DELAY_S))

    async def receive_node_message(
        self, topic: str, payload: bytes | None, properties: Mapping[str, str] | None = None
    ) -> None:
        """Route one message from a node to whichever half handles it.

        ``properties`` are the user properties it arrived with, which carry the
        node's signature; None for a message that did not come off the broker,
        which has nothing to check.
        """
        if topic.endswith("/heartbeat"):
            sent_under = namespace_of(topic, NODES)
            if sent_under is not None and sent_under[0] != NAMESPACE:
                # Heard only to say so: never taken as the node's word.
                self._say_other_namespace(*sent_under)
                return
        if topic.endswith("/manifest") and not payload:
            # The retained manifest cleared: the node was removed.
            parts = own_topic_parts(topic)
            if parts is not None and len(parts) == 3 and parts[0] == NODES:
                self.node_manifests.pop(parts[1], None)
            return
        try:
            data = json.loads(payload.decode()) if payload else None
        except Exception:
            return
        if not isinstance(data, dict):
            return
        parts = own_topic_parts(topic)
        if parts is None or len(parts) < 3 or parts[0] != NODES:
            return
        await self._route(parts[1], topic, payload or b"", properties, data)

    async def _route(
        self,
        node_name: str,
        topic: str,
        payload: bytes,
        properties: Mapping[str, str] | None,
        data: dict[str, Any],
    ) -> None:
        """Hand a decoded message to its half, once its signature says it is the node's."""
        if topic.endswith("/heartbeat"):
            signed = self._heartbeat_signed(node_name, topic, payload, properties)
            if signed is not None:
                await self.receive_heartbeat(node_name, data, signed=signed)
            return
        if properties is not None and not admit(
            node_name, topic, payload, properties, "a node report"
        ):
            return
        if topic.endswith("/migrate_result"):
            self.report_migration(data)
        elif topic.endswith("/manifest"):
            self.receive_manifest(node_name, cast("NodeManifest", data))

    def _heartbeat_signed(
        self, node_name: str, topic: str, payload: bytes, properties: Mapping[str, str] | None
    ) -> bool | None:
        """Whether a heartbeat is signed by its node; None for one already taken, to be dropped."""
        if properties is None:
            return True
        stamp = signed_stamp(node_name, topic, payload, properties)
        if stamp is None:
            return False
        if not self._first_sight(node_name, stamp):
            logger.debug("[main] Ignoring a heartbeat from %r seen before", node_name)
            return None
        return True

    def _first_sight(self, node_name: str, stamp: Stamp) -> bool:
        """Whether a signed heartbeat is newer than any seen from its run, remembering it if so.

        A heartbeat from a run not seen before is taken: a node restarting starts
        a run, and main has no clock of the node's to order runs by.
        """
        runs = self.heartbeat_counts.setdefault(node_name, OrderedDict())
        if stamp.count <= runs.get(stamp.run, 0):
            return False
        runs[stamp.run] = stamp.count
        runs.move_to_end(stamp.run)
        while len(runs) > RUNS_REMEMBERED:
            runs.popitem(last=False)
        return True

    def speaks_for(self, node_name: str, agent_name: str) -> bool:
        """Whether a message from ``node_name`` may speak for ``agent_name``: see `voices`."""
        return self.host is None or speaks_for(self.host, node_name, agent_name)

    def nodes_for(self, agent_name: str) -> list[str]:
        """Every node a task for ``agent_name`` could go to; more than one makes the name ambiguous.

        One whose latest heartbeat lists the agent and that may speak for it:
        a node listing an agent main places elsewhere is not sent its tasks.
        """
        return [
            node
            for node, info in self.known.items()
            if agent_name in info.get("agents", []) and self.speaks_for(node, agent_name)
        ]

    def refuses_tasks(self, node_name: str) -> str | None:
        """Why no task should go to ``node_name`` now, or None when one may.

        An agent on an offline node is kept, so it is still found; a task sent
        to it would wait at the broker and run whenever the node is back, long
        after its asker had given up. A node only just gone quiet is not refused.
        """
        if node_name in self.given_up or (self.known.get(node_name) or {}).get("away") == "offline":
            return f"node '{node_name}' is offline; its agents are kept, and start when it is back"
        return self.goes_unheard(node_name)

    def goes_unheard(self, node_name: str) -> str | None:
        """Why main would take nothing an agent on ``node_name`` says, or None when it does.

        A node whose heartbeats are unsigned is one deployed before nodes signed
        what they publish, and under ``enforce`` main takes no reply from it: a
        task sent there could only time out, so it is not sent, and the caller
        says why at once.
        """
        record = self.known.get(node_name) or {}
        if NODE_SIGNING != "enforce" or record.get("signed", True):
            return None
        return (
            f"node '{node_name}' does not sign what it publishes, so main takes no reply "
            f"from it (WACTORZ_NODE_SIGNING=enforce). Deploy it again: /deploy {node_name}"
        )

    def refuses_uploads(self, node_name: str) -> str | None:
        """Why no chat upload should go to ``node_name``, or None when it may.

        A node says in its manifest that it takes the uploads a task names; one
        from a release before that would run the task without them, and the
        agent would look for a file that never came. A node with no manifest
        yet is not refused, as for a task: it says what it takes soon after it
        starts, and a task naming an upload is rare before then.
        """
        manifest = self.node_manifests.get(node_name)
        if manifest is None or manifest.get("takes_uploads") is True:
            return None
        return (
            f"node '{node_name}' runs a Wactorz that cannot receive a chat attachment, so its "
            f"agents cannot read one. Deploy it again: /deploy {node_name}"
        )

    def receive_manifest(self, node_name: str, data: NodeManifest) -> None:
        """Take what a node says its machine is.

        Kept as it arrived, for the readers that know the fields. One without a
        manifest version is not a manifest this server can read, and is ignored
        rather than half-understood.
        """
        version = data.get("manifest_v")
        if isinstance(version, bool) or not isinstance(version, int):
            logger.warning("[main] Ignoring a manifest from node %r with no version.", node_name)
            return
        self.node_manifests[node_name] = data
        self._say_ids_not_honoured(node_name, data)

    def _say_ids_not_honoured(self, node_name: str, manifest: NodeManifest) -> None:
        """Say in chat, once per node, which agents it runs under another id than theirs.

        Main sends an agent with an id of its own only to a node that says it
        honours one, or to a node whose manifest has not arrived yet, as at a
        restart. A node from before ids were kept, sent one in that window, runs
        it under the id derived from its name, so its chat history and retained
        records are not where main keeps them. The manifest is when main can tell.
        """
        host = self.host
        if host is None or manifest.get("actor_ids") is True or node_name in self.ids_reported:
            return
        stranded = sorted(
            cfg["name"]
            for cfg in host._get_spawn_registry().on_node(node_name)
            if cfg.get("actor_id") != derive_actor_id(cfg["name"])
        )
        if not stranded:
            return
        self.ids_reported.add(node_name)
        listed = ", ".join(f"'{name}'" for name in stranded)
        logger.warning("[main] Node %r runs %s under ids other than theirs", node_name, listed)
        host._queue_notification(
            {
                "severity": "warning",
                "about": f"ids-not-honoured:{node_name}",
                "message": (
                    f"Node '{node_name}' runs {listed} under an id derived from the name rather "
                    f"than the one main keeps, so their chat history and records are kept apart. "
                    f"It was deployed before agents kept their ids. Deploy it again: "
                    f"/deploy {node_name}"
                ),
            }
        )

    def targets_of(self, node_name: str) -> list[str]:
        """The library agents `node_name` says it can build, by import path.

        From its manifest; none from a node that has not sent one, or one
        from a release that did not report them. A module agent is placed on
        a node only when this names its target.
        """
        manifest = self.node_manifests.get(node_name) or {}
        agents = manifest.get("agents")
        if not isinstance(agents, list):
            return []
        return [str(target) for target in agents if isinstance(target, str)]

    def takes_resets(self, node_name: str) -> bool:
        """Whether `node_name` clears its own agents' copies when main resets them.

        From its manifest, which says so; a node from a release before resets
        reached nodes does not, and is not asked.
        """
        manifest = self.node_manifests.get(node_name) or {}
        return manifest.get("resets") is True

    def takes_bundles(self, node_name: str) -> bool:
        """Whether `node_name` builds a library agent from code sent with its spawn.

        From its manifest, which says so; a node from a release before bundles
        does not, and is sent none.
        """
        manifest = self.node_manifests.get(node_name) or {}
        return manifest.get("code_bundles") is True

    def why_no_words(self, node_name: str) -> str | None:
        """Why a person's answer in words cannot go to ``node_name`` now; None when it can.

        Asked before every forward and every move, not once at asking: a node's
        release and its signing can change while a question waits. It must say
        in its manifest that it takes them, and enforce main's signature (its
        heartbeat says), or it would take an answer from anything on the broker.
        """
        manifest = self.node_manifests.get(node_name) or {}
        if manifest.get("free_text_answers") is not True:
            return (
                f"node '{node_name}' runs a release that cannot take an answer in words; "
                "deploy it again"
            )
        signing = (self.known.get(node_name) or {}).get("signing", "off")
        if signing != "enforce":
            return (
                f"node '{node_name}' does not enforce main's signature (signing: {signing}), "
                "so it would take an answer in words from anything on the broker; deploy it "
                "with WACTORZ_NODE_SIGNING=enforce"
            )
        return None

    def takes_tasks_by_node(self, node_name: str) -> bool | None:
        """Whether `node_name` takes a task on its own topic, ``agents/at/<node>/<name>/task``.

        From its manifest; a node from a release before that takes tasks only by
        name. None while no manifest has arrived, as for `takes_actor_ids`.
        """
        manifest = self.node_manifests.get(node_name)
        if manifest is None:
            return None
        return manifest.get("tasks_by_node") is True

    def takes_actor_ids(self, node_name: str) -> bool | None:
        """Whether `node_name` runs an agent under the id its spawn names.

        From its manifest, which says so; a node from a release before ids
        derives an id from the agent's name. None while no manifest has
        arrived, which is not the same as no: at a restart, main restores its
        agents before every node's retained manifest has reached it.
        """
        manifest = self.node_manifests.get(node_name)
        if manifest is None:
            return None
        return manifest.get("actor_ids") is True

    def forget(self, node_name: str) -> None:
        """Forget a node altogether, as removing it does: its heartbeat and its machine."""
        self.known.pop(node_name, None)
        self.node_manifests.pop(node_name, None)
        self.heartbeat_counts.pop(node_name, None)
        self.heard_at.pop(node_name, None)
        self.given_up.discard(node_name)
        self.expected.discard(node_name)
        self._forget_misses(node_name)
        self.unsigned_reported.discard(node_name)
        self.ids_reported.discard(node_name)

    async def receive_heartbeat(
        self, node_name: str, data: dict[str, Any], *, signed: bool = True
    ) -> None:
        """Take one heartbeat: record the node, look for missing agents, fill gaps.

        One that is not ``signed`` with the node's key is, under ``enforce``,
        evidence that the node is up and nothing more: see `_take_unsigned`.
        """
        before = self.known.get(node_name)
        if not signed:
            if self.heartbeat_counts.get(node_name):
                # This node has signed its heartbeats since main started, and a
                # runner does not stop signing: something else wrote this one.
                logger.debug("[main] Ignoring an unsigned heartbeat for %r", node_name)
                return
            self._heard(node_name, back=True)
            self._say_unsigned(node_name)
            if NODE_SIGNING == "enforce":
                self._take_unsigned(node_name, data, before)
                await self._tell_watchers(
                    node_name, {**data, "agents": self.known[node_name].get("agents", [])}
                )
                return
        if signed:
            self._now_signed(node_name)
        if data.get("status"):
            await self._take_goodbye(node_name, data, before)
            return
        self._heard(node_name, back=True)
        agents = data.get("agents", [])
        # Being started, or waiting for the supervisor to restart them: not
        # running, and not missing. None from a runner that does not say.
        pending = _as_names(data["pending"]) if "pending" in data else None
        self.known[node_name] = {
            "last_seen": time.time(),
            "agents": agents,
            "node_id": data.get("node_id", ""),
            # What is running there. A heartbeat that names neither comes from
            # a runner older than the fields: the single-file runtime, at a
            # version it could not say.
            "version": data.get("version"),
            "runtime": data.get("runtime") or DEFAULT_NODE_RUNTIME,
            "pid": data.get("pid"),
            "uptime_s": data.get("uptime_s"),
            **{reading: _as_number(data.get(reading)) for reading in RESOURCE_READINGS},
            "throttled": _as_flags(data.get("throttled")),
            # Whether the node checks what main sends it. A heartbeat without it
            # comes from a runner older than signing, which checks nothing.
            "signing": data.get("signing") or "off",
            "signing_failures": _as_count(data.get("signing_failures")),
            # Whether the node reaches the broker over TLS. A heartbeat without it
            # comes from a runner older than TLS, which does not.
            "tls": data.get("tls") is True,
            # The node's agents whose restarts have slowed after repeated
            # crashes. A heartbeat without it comes from a runner older than
            # slow retry, which reports none.
            "slow_retry": _as_names(data.get("slow_retry")),
            "pending": pending or [],
            # Whether the node signs what it publishes; see `refuses_tasks`.
            "signed": signed,
        }
        if host := self.host:
            # After `known` is updated: a held withdrawal is decided by this
            # heartbeat, not by the one that made it wait.
            await host.settle_withdrawals(node_name, {*agents, *(pending or [])})
            host.node_reported(node_name)
        await self._follow_missing(node_name, agents, pending, before)
        self._bootstrap_contracts(node_name, agents)
        self._touch_monitor(node_name, agents)
        await self.follow_signing(node_name, self.known[node_name], before)
        self.follow_restarts(node_name, self.known[node_name], before)
        await self._tell_watchers(node_name, data)

    def _heard(self, node_name: str, *, back: bool) -> None:
        """Note that the node spoke, and with ``back`` say so if it had been given up on."""
        self.heard_at[node_name] = time.monotonic()
        if not back or node_name not in self.given_up:
            return
        self.given_up.discard(node_name)
        self._forget_misses(node_name)
        logger.info("[main] Node %r is back", node_name)
        if self.host is not None:
            self.host._queue_notification(
                {
                    "_monitor_notification": True,
                    "message": f"Node '{node_name}' is back online.",
                    "severity": "info",
                    "timestamp": time.time(),
                }
            )

    async def _take_goodbye(
        self, node_name: str, data: dict[str, Any], before: dict[str, Any] | None
    ) -> None:
        """Take a node's word that it is stopping or restarting.

        It names no agents, which says nothing about them: they stopped with it
        and start with it again. So the node is away from now, and what it last
        listed stands, for the withdrawals weighed against it as well.
        """
        self._heard(node_name, back=False)
        self.known[node_name] = {
            **(before or {"agents": []}),
            "last_seen": time.time(),
            "away": str(data["status"]),
        }
        await self._tell_watchers(node_name, {**data, "agents": self.known[node_name]["agents"]})

    async def _tell_watchers(self, node_name: str, taken: dict[str, Any]) -> None:
        """Hand a heartbeat, as main took it, to whatever watches the node table.

        A watcher that fails is logged and the rest are still told: what shows
        a node must not stop main recording it.
        """
        for watcher in list(self.watchers):
            try:
                await watcher(node_name, taken)
            except Exception:
                logger.exception("[main] A node watcher failed on %r's heartbeat", node_name)

    def _take_unsigned(
        self, node_name: str, data: dict[str, Any], before: dict[str, Any] | None
    ) -> None:
        """Record an unsigned heartbeat as a sign of life, and believe nothing else in it.

        Refusing it outright would read as the node going silent, when it is up
        and needs deploying again. Taken whole, it would let anything that can
        publish there say which agents the node runs, which decides whether a
        withdrawal of one stands. So the node stays online and its agents stay
        as main last knew them, until it is deployed again.
        """
        record = dict(before or {})
        record.pop("away", None)
        record.update(
            {
                "last_seen": time.time(),
                "agents": list(record.get("agents", [])),
                "version": data.get("version"),
                "runtime": data.get("runtime") or DEFAULT_NODE_RUNTIME,
                "signing": data.get("signing") or "off",
                "signed": False,
            }
        )
        self.known[node_name] = record

    def _say_other_namespace(self, namespace: str, node_name: str) -> None:
        """Say in chat, once per node and namespace, that one of this install's nodes is on another.

        Its heartbeats arrive under a namespace that is not this install's, so
        nothing else it says reaches main. Only a node this install deploys or
        places agents on is said: another install's nodes on the same broker are
        what a namespace is for, and are logged at debug. Best effort: a broker's
        access list may keep such a node's heartbeats from main altogether.
        """
        host = self.host
        if host is None or (namespace, node_name) in self.namespaces_reported:
            return
        ours = {target.name for target in CONFIG.deploy_targets} | {MODEL_CODE_NODE}
        ours |= {str(cfg.get("node")) for cfg in host._get_spawn_registry() if cfg.get("node")}
        if node_name not in ours:
            logger.debug(
                "[main] Heard node %r on namespace %r, not this install's", node_name, namespace
            )
            return
        self.namespaces_reported.add((namespace, node_name))
        theirs = f"namespace '{namespace}'" if namespace else "no namespace"
        mine = f"namespace '{NAMESPACE}'" if NAMESPACE else "no namespace"
        logger.warning("[main] Node %r is on %s; this install is on %s", node_name, theirs, mine)
        host._queue_notification(
            {
                "severity": "warning",
                "about": f"other-namespace:{node_name}",
                "message": (
                    f"Node '{node_name}' is on {theirs}, and this install is on {mine}, so "
                    f"main hears nothing else from it. It was deployed before the namespace "
                    f"changed. Deploy it again: /deploy {node_name}"
                ),
            }
        )

    def _say_unsigned(self, node_name: str) -> None:
        """Say in chat, once per node, that its heartbeats are unsigned and what main does about it."""
        host = self.host
        if host is None or node_name in self.unsigned_reported:
            return
        self.unsigned_reported.add(node_name)
        if NODE_SIGNING == "enforce":
            outcome = (
                "so main ignores what it says about its agents and takes no reply, manifest "
                "or report from it (WACTORZ_NODE_SIGNING=enforce)"
            )
        else:
            outcome = "and main takes them anyway because WACTORZ_NODE_SIGNING=warn"
        logger.warning("[main] Node %r sends unsigned heartbeats, %s", node_name, outcome)
        host._queue_notification(
            {
                "severity": "warning",
                "about": _unsigned_notice(node_name),
                "message": (
                    f"Node '{node_name}' does not sign what it publishes, {outcome}. It was "
                    f"deployed before nodes signed their messages. Deploy it again: "
                    f"/deploy {node_name}"
                ),
            }
        )

    def _now_signed(self, node_name: str) -> None:
        """A node said to be unsigned has signed: what was said is no longer so.

        A notice still queued is dropped, since it would reach the chat after
        the deploy that made it untrue. One already shown was true when it was.
        """
        if node_name not in self.unsigned_reported:
            return
        self.unsigned_reported.discard(node_name)
        if self.host is not None:
            self.host._withdraw_notifications(_unsigned_notice(node_name))

    def follow_restarts(
        self, node_name: str, record: dict[str, Any], before: dict[str, Any] | None
    ) -> None:
        """Say in chat when an agent on a node starts or stops crashing repeatedly.

        On main the supervisor tells main itself; a node's supervisor has no main
        to tell, so the node lists these agents in its heartbeat and main tells
        the user what changed. Once each way, not on every heartbeat.
        """
        host = self.host
        if host is None:
            return
        now = set(record.get("slow_retry", []))
        was = set((before or {}).get("slow_retry", []))
        for name in sorted(now - was):
            host._queue_notification(
                {
                    "severity": "critical",
                    "message": (
                        f"🚨 **{name}** on node '{node_name}' keeps crashing. It will keep "
                        "being restarted, but less often, with the wait growing up to an "
                        "hour. Fix its code, or delete it, if it is not going to recover "
                        "on its own."
                    ),
                }
            )
        # Only those still there, on a runner that has not restarted: one
        # deleted is not a recovery, and a runner that restarted starts every
        # agent with a clean slate, recovered or not.
        if before is None or _runner_restarted(record, before):
            return
        for name in sorted((was - now) & set(record.get("agents", []))):
            host._queue_notification(
                {
                    "severity": "info",
                    "message": (
                        f"✅ **{name}** on node '{node_name}' has stayed up since its last "
                        "restart; it is back to normal supervision."
                    ),
                }
            )

    async def follow_signing(
        self, node_name: str, record: dict[str, Any], before: dict[str, Any] | None
    ) -> None:
        """Act on what a heartbeat says about signing.

        Two things need main. A node that received a control message not signed for
        it is being sent something main did not sign, and nobody reads a Pi's log,
        so it is said in chat. And a node that checks signatures needs a signed
        desired state: the one retained at the broker may predate signing, or be
        forged, and a node that refuses it does not bring its agents back. Main
        publishes its own over it -- when the node first says it checks, and again
        after it reports a failure.
        """
        host = self.host
        if host is None:
            return
        mode = record.get("signing", "off")
        failures = record.get("signing_failures", 0)
        was_mode = (before or {}).get("signing", "off")
        was_failures = (before or {}).get("signing_failures", 0)
        # A runner that restarted counts from zero again.
        new_failures = failures - was_failures if failures >= was_failures else failures
        if mode == "invalid":
            if was_mode != "invalid":
                host._queue_notification(
                    {
                        "severity": "critical",
                        "message": (
                            f"Node '{node_name}' cannot read its signing key, so it refuses "
                            f"everything main sends it. Deploy it again: /deploy {node_name}"
                        ),
                    }
                )
            return
        if new_failures:
            outcome = "refused" if mode == "enforce" else "acted on"
            logger.warning(
                "[main] Node %r received %d control message(s) not signed for it, and %s them.",
                node_name,
                new_failures,
                outcome,
            )
            host._queue_notification(
                {
                    "severity": "warning",
                    "message": (
                        f"Node '{node_name}' received {new_failures} command(s) that were not "
                        f"signed for it, and {outcome} them. A desired state published before "
                        "the node was redeployed does this once, and main republishes it "
                        "signed; if it keeps happening, something other than this Wactorz "
                        "is publishing to the node."
                    ),
                }
            )
        checks = mode in ("warn", "enforce")
        if checks and (was_mode != mode or new_failures) and self._signing_republish_due(node_name):
            await host._update_node_desired_state(node_name)

    def _signing_republish_due(self, node_name: str) -> bool:
        now = time.monotonic()
        last = self.signing_republished_at.get(node_name)
        if last is not None and now - last < SIGNING_REPUBLISH_INTERVAL_S:
            return False
        self.signing_republished_at[node_name] = now
        return True

    def count_missing(
        self, node_name: str, accounted: set[str], previous: set[str]
    ) -> dict[str, int]:
        """The agents placed on this node that it does not account for, and for how long.

        In consecutive heartbeats: being accounted for -- running, starting, or
        waiting to be restarted -- resets the count. An agent the node has not
        accounted for yet (``previous``) is never started on: a freshly spawned
        one is absent because its first heartbeat is still coming. An agent the
        registry now places elsewhere is not this node's, one kept stopped is
        absent because it was stopped, and one being moved is stopped on its
        source by the move.
        """
        host = self.host
        if host is None or node_name in self.redeploying:
            return {}
        missing: dict[str, int] = {}
        for cfg in host._get_spawn_registry().running_on(node_name):
            agent_name = cfg["name"]
            key = (node_name, agent_name)
            if agent_name in accounted or self.being_moved(agent_name):
                self.agent_misses.pop(key, None)
            elif key in self.agent_misses or agent_name in previous:
                self.agent_misses[key] = missing[agent_name] = self.agent_misses.get(key, 0) + 1
        return missing

    async def _follow_missing(
        self,
        node_name: str,
        agents: list[str],
        pending: list[str] | None,
        before: dict[str, Any] | None,
    ) -> None:
        """Have the node start agents it should run and does not, and say so if it cannot.

        Nothing is removed for being absent: an agent goes when somebody deletes
        it, or when it ends itself, which it says. A node up without one of its
        agents may never have got its desired state -- the broker lost it --
        so it is published again. If the agent still does not appear, the user
        is told, by a node whose heartbeat says what it is still starting.
        """
        host = self.host
        if host is None:
            return
        placed = [cfg["name"] for cfg in host._get_spawn_registry().on_node(node_name)]
        if before is None or _runner_restarted(self.known[node_name], before):
            # A run main has not heard from before should start all it is to run.
            self._forget_misses(node_name)
            expected = set(placed)
        else:
            # One it was starting and has given up on is missing too.
            expected = {*before.get("agents", []), *before.get("pending", [])}
        missing = self.count_missing(node_name, {*agents, *(pending or [])}, expected)
        for key in [k for k in self.asked_again if k[0] == node_name and k[1] in agents]:
            # It runs again: should it go missing later, it is asked for afresh.
            self.asked_again.pop(key)
        ask = {
            name: misses
            for name, misses in missing.items()
            if misses >= MISSES_BEFORE_ASKING and (node_name, name) not in self.asked_again
        }
        # The list names every agent of the node, and one being moved off it
        # must not be started there again: a later heartbeat asks instead.
        if ask and not any(self.being_moved(name) for name in placed):
            self.asked_again.update({(node_name, name): misses for name, misses in ask.items()})
            logger.warning(
                "[main] Node %r does not run %s; sending its desired state again",
                node_name,
                ", ".join(sorted(ask)),
            )
            await host._update_node_desired_state(node_name)
        if pending is None:
            return
        for name in sorted(missing):
            asked_at = self.asked_again.get((node_name, name))
            if asked_at is None or missing[name] - asked_at != MISSES_BEFORE_SAYING:
                continue
            host._queue_notification(
                {
                    "severity": "warning",
                    "message": (
                        f"**{name}** is not running on node '{node_name}', which is online, and "
                        "did not start when main asked again. The feed and the node's log may "
                        f"say why. It is kept: `/agents restart {name}@{node_name}` tries once "
                        f"more, `/agents delete {name}@{node_name}` removes it."
                    ),
                }
            )

    def _bootstrap_contracts(self, node_name: str, agents: list[str]) -> None:
        """Give the planner something for agents whose manifest has not arrived.

        The manifest is authoritative: it carries the agent's real topics and
        schemas. A spawn config only records what was asked for, which may never
        have been true, so it is used where there is nothing better and never
        over a manifest-derived contract.
        """
        host = self.host
        if host is None:
            return
        try:
            bus = topic_bus.get_topic_bus()
            if not bus:
                return
            spawn_registry = host._get_spawn_registry()
            for name in agents:
                if bus.registry.at(name, node_name) is not None:
                    continue
                if name in self.manifest_registry.manifests:
                    continue
                cfg = spawn_registry.at(name, node_name)
                if not cfg:
                    continue
                if not (cfg.get("publishes") or cfg.get("subscribes")):
                    continue
                contract = TopicContract.from_spawn_config({**cfg, "node": node_name})
                bus.register_contract(contract)
                logger.debug(
                    "[main] Bootstrapped TopicContract for %r from spawn config "
                    "(manifest pending).",
                    name,
                )
        except Exception as exc:
            logger.debug("[main] TopicContract bootstrap failed: %s", exc)

    def _touch_monitor(self, node_name: str, agents: list[str]) -> None:
        """Keep the monitor's heartbeat tracker current for remote agents.

        Without this the monitor raises a silence alert for every remote agent,
        since nothing else tells it they are alive.
        """
        host = self.host
        if host is None or not host._registry:
            return
        monitor = host._registry.find_by_name("monitor")
        if not monitor or not hasattr(monitor, "_last_seen"):
            return
        now = time.time()
        spawn_registry = host._get_spawn_registry()
        for name in agents:
            monitor._last_seen[remote_actor_id(name, node_name, spawn_registry)] = now

    def report_migration(self, data: dict[str, Any]) -> None:
        """Turn a node's failed migration into a notification.

        A success is not announced from here. The node reports one once it has
        handed the agent over, before main has placed it anywhere, and main
        announces the migration itself when the agent is confirmed running --
        so the user hears of each migration once, and only when it is true.
        """
        host = self.host
        if host is None or data.get("success", False):
            return
        host._queue_notification(
            {
                "_monitor_notification": True,
                "message": f"Migration of '{data.get('agent', '?')}' failed: {data.get('error', '?')}",
                "severity": "warning",
                "timestamp": time.time(),
            }
        )

    async def _node_offline_watcher(self) -> None:
        """Look for nodes that have gone silent, on a timer, until the actor stops."""
        host = self.host
        if host is None:
            return

        self.expect_placed()
        while host.state.value not in ("stopped", "failed"):
            try:
                await asyncio.sleep(OFFLINE_CHECK_INTERVAL_S)
                self.say_offline_nodes(time.monotonic())
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("[%s] Node offline watcher error: %s", host.name, e)

    def expect_placed(self) -> None:
        """Expect to hear from every node that has agents now, as main starts.

        One that stays silent is offline, though main has not heard from it
        yet. A node given its first agents later is not expected: it may be
        waiting to be deployed, and takes agents until then.
        """
        host = self.host
        if host is not None:
            self.expected = {placed_on(entry) for entry in host._get_spawn_registry()} - {""}

    def say_offline_nodes(self, now: float) -> None:
        """Say once of every node silent for longer than OFFLINE_GRACE_S that it is offline.

        ``now`` is the monotonic clock's. Nothing else is done about it: a node
        that reboots, or is out of reach for a while, comes back to the agents
        it had, so its place in the table, its agents and its desired state all
        stay until somebody removes them. Only silence main was listening
        through counts, or an outage of its own link would read as every node's.
        """
        host = self.host
        if host is None or self.listening_since is None:
            return
        placed = {placed_on(entry) for entry in host._get_spawn_registry()}
        unheard = (self.expected & placed) - self.known.keys()
        for node_name in [*self.known, *sorted(unheard)]:
            if node_name in self.redeploying or node_name in self.given_up:
                continue
            quiet_since = max(self.listening_since, self.heard_at.get(node_name, 0.0))
            if now - quiet_since <= OFFLINE_GRACE_S:
                continue
            self.given_up.add(node_name)
            logger.warning(
                "[main] Node %r has been silent for >%.0fs: offline", node_name, OFFLINE_GRACE_S
            )
            kept = [cfg["name"] for cfg in host._get_spawn_registry().running_on(node_name)]
            agents = (
                f" Its agents are kept and start again when it is back: {', '.join(kept)}."
                if kept
                else ""
            )
            host._queue_notification(
                {
                    "_monitor_notification": True,
                    "message": (
                        f"Node '{node_name}' is offline.{agents} If it is gone for good: "
                        f"/nodes remove {node_name}"
                    ),
                    "severity": "warning",
                    "timestamp": time.time(),
                }
            )
