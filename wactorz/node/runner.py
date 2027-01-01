# SPDX-License-Identifier: Apache-2.0
"""The long-running process on an edge node.

It holds one connection for control messages from main, one for publishing, a
registry of the agents running here and a supervisor over them. Everything it
does is in answer to something on ``nodes/<name>/…`` — spawn an agent, stop one,
reconcile against a desired state after a reboot, hand an agent's state back so
main can move it somewhere else.

The agents themselves are ordinary :class:`~wactorz.agents.DynamicAgent`
instances (see :mod:`.agent`), or library agents built from a package installed
here, each with :class:`~.hosted.NodeHosted` in front of its own class, registered in an ordinary
:class:`~wactorz.core.registry.ActorRegistry` and watched by the ordinary
:class:`~wactorz.core.registry.Supervisor`. So a node gets the same OTP
restart semantics as main, agents on one node reach each other in process
through the registry, and there is no second supervisor to keep in step.
"""

import asyncio
import contextlib
import json
import logging
import os
import sys
import tarfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from .. import __version__, plugins, shipped_uploads
from ..config import (
    ARTIFACT_MAX_BYTES,
    CONFIG,
    MIGRATION_MAX_BLOB_BYTES,
    NODE_ARTIFACT_CACHE_BYTES,
    UPLOAD_MAX_BYTES,
)
from ..core import bundles
from ..core.actor import Actor, ActorState, SupervisorStrategy, derive_actor_id
from ..core.agent_directory import MANIFESTS, AgentDirectory
from ..core.agent_reset import LIVE_SCOPES
from ..core.artifacts import ArtifactError, check_pinned, pinned_in
from ..core.blob_transfer import (
    INBOX_DIRNAME,
    BlobsUnusable,
    Inbox,
    blob_bytes,
    cannot_travel,
    json_part,
    pack,
    references,
    send,
    sha256_of_topic,
    unpack,
    wait_for,
)
from ..core.cancellation import cancel_all_until_done
from ..core.heartbeats import NodeHeartbeat
from ..core.identity import given_actor_id
from ..core.manifests import NodeManifest
from ..core.mqtt import (
    SERVER_SESSION_EXPIRY_SECONDS,
    client_id,
    mqtt_client,
    reconnect_wait,
    session_kwargs,
    user_properties,
)
from ..core.mqtt_tls import tls_enabled
from ..core.node_signing import CONTROL_LEAVES
from ..core.outbound import Answer
from ..core.paths import agent_state_dir
from ..core.pip import install_command, install_destination, is_installable_name
from ..core.redelivery import remove_tries
from ..core.registry import ActorRegistry, Supervisor
from ..core.sd_notify import watchdog_loop
from ..core.state_lock import StateLock
from ..core.state_snapshot import why_it_cannot_travel
from ..core.topics import (
    AGENTS,
    NAMESPACE,
    NODES,
    RETAINED_AGENT_LEAVES,
    agent_topic,
    node_task_subscription,
    node_topic,
    own_topic_parts,
    root_prefix,
    task_by_name_topic,
    task_target,
)
from ..core.turns import turn_of, working_on
from ..monitoring.log_redaction import redact
from ..monitoring.loop_lag import LoopLagMonitor
from . import machine, resources
from .agent import NodeAgent
from .artifact_cache import CACHE_DIRNAME, ArtifactCache
from .data_shipping import DataShipper
from .hosted import NodeHosted
from .publishing import NodePublisher
from .signing import (
    CLEARABLE_LEAVES,
    ControlGuard,
    message_bytes,
    server_mismatch,
)
from .state import JsonState, agent_state, flush_states, state_path

logger: logging.Logger = logging.getLogger(__name__)

#: How long a node waits for a pip install an agent asked for. Long enough to
#: build a wheel from source on a slow board over a slow link.
INSTALL_TIMEOUT_S = 900.0

#: How long a shutdown waits for the node's own loops to unwind before it
#: reports them and exits regardless. Generous next to the work they do on the
#: way out, short next to a service manager's own patience.
SHUTDOWN_TIMEOUT_S = 5.0

#: What kind of process is speaking on the node topics. A heartbeat names it so
#: main can tell a node running the package from one still running the old
#: single-file runner, which said ``runner``.
NODE_RUNTIME = "node"


class NotHostableError(TypeError):
    """A plugin whose target built something other than an agent."""

    def __init__(self, target: str) -> None:
        super().__init__(f"{target} did not build an agent this node can host")


class NodeRunner:
    """Connects to the broker, listens for control messages, manages agents."""

    def __init__(
        self, broker: str, port: int, node_name: str, state_dir: str | None = None
    ) -> None:
        self.broker = broker
        self.port = port
        self.node_name = node_name
        self.publisher: NodePublisher = NodePublisher(broker, port, node_name)
        self._running = False
        self._start_time: float = time.time()
        #: Control commands running off the subscriber loop, held so none is
        #: collected mid-flight.
        self._commands: set[asyncio.Task[Any]] = set()
        #: The long-running loops `run` owns, so a shutdown can end them.
        self._loops: list[asyncio.Task[Any]] = []
        self._loop_lag = LoopLagMonitor()
        self.registry: ActorRegistry = ActorRegistry()
        #: Where the other agents are, from their retained manifests, so an agent
        #: here can send to one by its address (see `wactorz.core.agent_directory`).
        self.directory: AgentDirectory = AgentDirectory()
        self.supervisor: Supervisor = Supervisor(self.registry, self._inject)
        # The back-reference `ActorSystem` gives the registry on main. Without
        # it an agent here cannot reach its own supervisor, and two things go
        # quiet rather than wrong: a repaired program never reaches the factory,
        # so a restart rebuilds the broken one and repairs it again; and a
        # deliberate stop never releases supervision.
        self.registry._supervisor_ref = self.supervisor
        #: name → the config it was spawned from, so a restart can use it again.
        self._configs: dict[str, dict[str, Any]] = {}
        #: The agents being started now: installing, fetching, not yet running.
        self._starting: set[str] = set()
        state_path = self._resolve_state_dir(state_dir)
        self.state_dir: str = str(state_path)
        #: Where the blobs of an agent main is placing here arrive, before the
        #: spawn that names them uses them.
        #: Held from `run` until it returns, so nothing else runs on this state.
        self._state_lock = StateLock(self.state_dir)
        # Large enough for any of what arrives the same way: an agent's own blobs
        # on a migration, the artifacts it names, and the chat uploads a task names.
        self.inbox: Inbox = Inbox(
            Path(self.state_dir) / INBOX_DIRNAME,
            _largest(MIGRATION_MAX_BLOB_BYTES, ARTIFACT_MAX_BYTES, UPLOAD_MAX_BYTES),
        )
        #: Where the code library agents' spawns carry is written, one
        #: directory per bundle, and imported from.
        self._bundles_dir = Path(self.state_dir) / bundles.BUNDLES_DIRNAME
        #: name -> the plugin built from the bundle its spawn carried, and the
        #: directory that bundle is in, from the moment it is written.
        self._bundled: dict[str, tuple[plugins.AgentPlugin, Path]] = {}
        #: Sends main the readings a recorder here files, one closed file at a time.
        self.shipper: DataShipper = DataShipper(self.node_name, self.state_dir, self.publish)
        #: One bundle written and imported at a time: each changes `sys.path`
        #: and `sys.modules`, and clears away the bundles no agent here uses.
        self._bundle_lock = asyncio.Lock()
        #: The models agents here have named, kept across restarts.
        self.artifacts: ArtifactCache = ArtifactCache(
            Path(self.state_dir) / CACHE_DIRNAME, NODE_ARTIFACT_CACHE_BYTES
        )
        # Read from the environment rather than a flag, like the broker
        # credentials, so the key appears in no process listing. Left in the
        # environment: a restart re-executes this process and needs it again.
        self._control = ControlGuard(
            os.environ.get("WACTORZ_NODE_KEY", ""),
            os.environ.get("WACTORZ_CONTROL_SINCE", ""),
            os.environ.get("WACTORZ_NODE_SIGNING", ""),
            self.state_dir,
        )
        self.publisher.signer = self._control.publication_signer()

    @staticmethod
    def _resolve_state_dir(state_dir: str | None) -> Path:
        """Where this node keeps what must survive a reboot.

        Under the node's own directory rather than the working one, because a
        runner started by systemd and one started by hand must find the same
        agents' memory.

        Named, not created: a runner is built in a test without wanting a
        directory anywhere. Whoever writes there makes it -- see `JsonState`
        and the control guard.
        """
        return Path(state_dir) if state_dir else Path.home() / "wactorz" / "state"

    def _inject(self, actor: Actor) -> None:
        """Give a supervised actor this node's broker connection and identity."""
        actor._mqtt_client = self.publisher
        actor._mqtt_broker = self.broker
        actor._mqtt_port = self.port
        actor._node = self.node_name
        # Whether an agent here may ask a person for words: their answer reaches
        # it from main over a signed control topic, and a node that does not
        # enforce the signature would take one from anything on the broker.
        actor._takes_words = self.takes_words

    # ── Publishing ────────────────────────────────────────────────────────────

    async def publish(self, topic: str, data: Any, retain: bool = False) -> None:
        """Queue a message for the publisher loop. Never waits for room."""
        await self.publisher.publish(topic, data, retain=retain)

    def sign_request(self, request: dict[str, Any]) -> dict[str, Any]:
        """``request`` signed with this node's key, if it has one."""
        return self._control.sign_request(request)

    # ── The agents running here ───────────────────────────────────────────────

    @property
    def agents(self) -> dict[str, NodeHosted]:
        """The node's agents by name, as the control plane thinks of them."""
        return {
            actor.name: actor
            for actor in self.registry.all_actors()
            if isinstance(actor, NodeHosted)
        }

    def hosted(self, name: str) -> NodeHosted | None:
        """The agent this node runs under ``name``: generated code or a library agent."""
        actor = self.registry.find_by_name(name)
        return actor if isinstance(actor, NodeHosted) else None

    def get(self, name: str) -> NodeAgent | None:
        """The agent running generated code here under ``name``; see `hosted` for any."""
        actor = self.registry.find_by_name(name)
        return actor if isinstance(actor, NodeAgent) else None

    def remember_code(self, name: str, code: str) -> None:
        """Record that an agent's program has changed under it.

        An agent can repair its own code, and the node keeps the config it
        would rebuild that agent from — which a restart reads, and which a
        migration hands to main. Both would otherwise pass on the program that
        failed, so the repair would be undone by the next thing that touched
        the agent, and paid for again.

        The stored config is the one the supervisor's factory closed over, so
        updating it here is also what a supervisor-driven restart sees.
        """
        config = self._configs.get(name)
        if config is None or not code or config.get("code") == code:
            return
        config["code"] = code
        # Main is told that something changed, and nothing more. The program
        # itself travels only when main asks for it, because code a node
        # volunteered would end up in the spawn registry and from there on
        # another machine. A forged notice costs one question and one answer.
        self._background(
            self.publish(
                node_topic(self.node_name, "code_changed"),
                {"agent": name, "node": self.node_name, "timestamp": time.time()},
            ),
            "code_changed",
        )

    def forget(self, name: str) -> None:
        """Drop an agent that has ended itself, without stopping it again."""
        self._configs.pop(name, None)
        self._bundled.pop(name, None)
        self.supervisor.drop_supervised(name)

    async def spawn_agent(self, config: Any) -> None:
        """Start the agent ``config`` describes here, unless it is being started already.

        Main sends a spawn and, at the same moment, the desired state that lists
        the agent, and both arrive here. A start that installs packages or
        fetches models takes a while, and the agent is not running until it
        ends: without this, the second message starts it again beside the
        first, and the two wait on the same model, which only one receives.
        """
        if not isinstance(config, dict):
            logger.warning("[runner] spawn_agent: invalid config type %s, ignoring.", type(config))
            return
        name = config.get("name", f"agent-{uuid.uuid4().hex[:6]}")
        if name in self._starting:
            logger.info("[runner] '%s' is already being started; not starting it twice", name)
            return
        self._starting.add(name)
        try:
            await self._spawn_now(name, config)
        finally:
            self._starting.discard(name)

    async def _spawn_now(self, name: str, config: dict[str, Any]) -> None:
        logger.info("[runner] Spawning agent '%s'...", name)
        if self.hosted(name) is not None:
            if config.get("replace", False):
                logger.info("[runner] Replacing agent '%s'", name)
                await self.stop_agent(name)
            else:
                logger.info("[runner] Agent '%s' already running (use replace=true)", name)
                return

        packages = config.get("install", [])
        if packages:
            refused = await self._install_packages(packages)
            if not refused:
                # Whatever pip did, the installed packages may have changed.
                self._background(self._publish_manifest(), "Publishing this node's manifest")
            if refused:
                # Abort, unlike the pip-failure path below it, which warns and
                # carries on. A pip failure can be transient and may still leave
                # a usable environment; a refusal means we read the request and
                # rejected it, so starting the agent only moves the failure to an
                # import somewhere else — with the reason left in this node's log
                # and nothing on the dashboard saying why.
                logger.error("[runner] Not spawning '%s' — install list refused.", name)
                await self._log_to_dashboard(
                    "error",
                    f"Refused to spawn '{name}': these are not package names: {refused}",
                )
                await self._refuse_migration(
                    name, config, f"these are not package names: {refused}"
                )
                return

        if not await self._receive_blobs(name, config):
            await self._refuse_migration(name, config, "its models and other blobs did not arrive")
            return

        missing = await self._fetch_artifacts(name, config)
        if missing:
            logger.warning("[runner] Not starting '%s': %s", name, missing)
            await self._log_to_dashboard(
                "error", f"Did not start '{name}' on {self.node_name}: {missing}"
            )
            await self._refuse_migration(name, config, missing)
            return

        unloaded = await self._take_bundle(str(name), config)
        if unloaded:
            logger.error("[runner] Not starting '%s': %s", name, unloaded)
            await self._log_to_dashboard(
                "error", f"Did not start '{name}' on {self.node_name}: {unloaded}"
            )
            await self._refuse_migration(name, config, unloaded)
            return

        factory = self._factory(config)
        if factory is None:
            target = config.get("target") or "a target it does not name"
            reason = (
                f"this node cannot build {target}: install its package here and name it in "
                "WACTORZ_AGENTS, or list it as a wactorz.agents entry point of a package named in "
                "this node's WACTORZ_EXTENSIONS"
            )
            logger.error("[runner] Not starting '%s': %s", name, reason)
            await self._log_to_dashboard(
                "error", f"Did not start '{name}' on {self.node_name}: {reason}"
            )
            await self._refuse_migration(name, config, reason)
            return

        try:
            self._configs[name] = config
            agent = await self.supervisor.start_supervised(
                name,
                factory,
                strategy=SupervisorStrategy.ONE_FOR_ONE,
                max_restarts=int(config.get("max_restarts", 5)),
                restart_delay=float(config.get("restart_delay", 3.0)),
            )
            logger.info("[runner] Agent '%s' started.", name)
        except Exception as e:
            logger.exception("[runner] Failed to start agent '%s'", name)
            self.forget(name)
            await self._log_to_dashboard("error", f"Failed to start '{name}': {e}")
            await self._refuse_migration(name, config, f"it failed to start: {e}")
            return

        # The start returns once `on_start` has, and a program that did not
        # compile -- after any repair -- or whose state could not be upgraded is
        # FAILED by then. It never ran, so it is not an arrival: a migration is
        # refused and the agent stopped here, rather than left to a supervisor
        # that would compile it again on every restart. Outside a migration it
        # stays supervised, as an agent main spawned here always has.
        if config.get("_migration_token") and agent.state is ActorState.FAILED:
            phase = getattr(agent, "_error_phase", "") or "start"
            await self.stop_agent(name)
            await self._refuse_migration(name, config, f"its program did not start ({phase})")
            return

        await self.publish(
            agent_topic(self.node_name, "logs"),
            {
                "type": "spawned",
                "message": f"Remote agent '{name}' started on {self.node_name}",
                "child_name": name,
                "node": self.node_name,
                "timestamp": time.time(),
            },
        )

        # A migration is waiting on this. The ack says the *process started*,
        # nothing more: a heartbeat or a manifest would conflate arrival with
        # health, and roll back a migration that worked because the agent's own
        # code crashed a moment later -- which is a supervision matter.
        token = config.get("_migration_token")
        if token:
            await self.publish(
                node_topic(self.node_name, "spawn_ack"),
                {
                    "agent": name,
                    "migration_token": token,
                    "node": self.node_name,
                    "timestamp": time.time(),
                },
                retain=False,
            )

    def _factory(self, config: dict[str, Any]) -> Callable[[], Actor] | None:
        """What builds the agent ``config`` describes here, or None when this node cannot.

        Generated code becomes a `NodeAgent`. A library agent (`type: module`)
        is built from the plugin installed here under its target, with
        `NodeHosted` in front of its own class and the models its spawn names
        already in place, so it does not look for them in a store this node
        does not have.
        """
        if not plugins.is_module_config(config):
            return lambda: NodeAgent(config, self, state_dir=self.state_dir)
        if isinstance(config.get("bundle"), dict):
            taken = self._bundled.get(str(config.get("name")))
            plugin = taken[0] if taken else None
        else:
            plugin = plugins.for_target(str(config.get("target") or ""))
        if plugin is None:
            return None
        return lambda: self._build_hosted(plugin, config)

    async def _take_bundle(self, name: str, config: dict[str, Any]) -> str | None:
        """Write and import the code a library agent's spawn carries; why it could not, or None.

        A spawn with no bundle is left to `_factory`, which builds from what is
        installed here. Writing and importing read and write files and run the
        module's own code: off the loop.
        """
        if not plugins.is_module_config(config) or not isinstance(config.get("bundle"), dict):
            return None
        try:
            async with self._bundle_lock:
                in_use = {d for n, (_p, d) in self._bundled.items() if n != name}
                self._bundled[name] = await asyncio.to_thread(self._import_bundle, config, in_use)
        except bundles.BundleError as exc:
            return str(exc)
        except Exception as exc:
            # The module's own code ran, and raised: what it raised is the reason.
            logger.exception("[runner] The code '%s' was sent with did not load", name)
            return f"its code did not load: {exc}"
        return None

    def _import_bundle(
        self, config: dict[str, Any], in_use: set[Path]
    ) -> tuple[plugins.AgentPlugin, Path]:
        """The plugin built from the bundle in ``config``, written here and imported.

        ``in_use`` is the bundle directories the other agents here run from.
        """
        directory = bundles.write(config["bundle"], self._bundles_dir).resolve()
        bundles.prepare_import(directory, self._bundles_dir, in_use)
        target = str(config.get("target") or "")
        obj = plugins.resolve_target(target)
        module = sys.modules.get(target.partition(":")[0])
        file = getattr(module, "__file__", None)
        if not file or not Path(file).resolve().is_relative_to(directory):
            raise bundles.BundleError.not_from_spawn(target)
        bundles.trim(self._bundles_dir, in_use | {directory})
        return plugins.plugin_from(obj, target), directory

    def _build_hosted(self, plugin: plugins.AgentPlugin, config: dict[str, Any]) -> Actor:
        """The library agent ``plugin`` builds, made this node's before it starts."""
        options = config.get("options")
        actor = plugin.build(
            actor_id=given_actor_id(config.get("actor_id")),
            name=str(config["name"]),
            persistence_dir=self.state_dir,
            options=dict(options) if isinstance(options, dict) else None,
            mixin=NodeHosted,
        )
        if not isinstance(actor, NodeHosted):
            raise NotHostableError(plugin.target)
        actor.host_on(self, config, self.state_dir)
        readable = self.readable_artifacts(config)
        if readable:
            actor._artifacts = readable
        return actor

    async def _refuse_migration(self, name: str, config: dict[str, Any], reason: str) -> None:
        """Tell main an agent it is moving here did not start, so it is put back at once.

        Without this main learns only from silence, and the agent is down until
        its migration's token runs out. A spawn that is not a migration has no
        one waiting, and is not answered.
        """
        token = config.get("_migration_token")
        if not token:
            return
        await self.publish(
            node_topic(self.node_name, "spawn_ack"),
            {
                "agent": name,
                "migration_token": token,
                "node": self.node_name,
                "refused": reason,
                "timestamp": time.time(),
            },
            retain=False,
        )

    async def _receive_blobs(self, name: str, config: dict[str, Any]) -> bool:
        """Put the blobs an arriving agent's state refers to in its state. False if they never came.

        Main sends them beside the spawn, and the spawn -- signed by main -- is
        what names their hashes, so what arrives is used only if it matches.
        An agent that would start without them is not started: main is told it
        was refused and puts the agent back where it came from.
        """
        initial = config.get("_initial_state")
        if not isinstance(initial, dict):
            return True
        refs = references(initial)
        if not refs:
            return True
        await self.inbox.sweep(older_than_s=INBOX_KEEP_S)
        shas = {ref["sha256"] for ref in refs.values()}
        try:
            received = await self.inbox.wait_for(shas, wait_for(blob_bytes(initial)))
            # Main may send what runs code: this node runs what main sends.
            values, _ = await asyncio.to_thread(unpack, initial, received, code_allowed=True)
        except BlobsUnusable as exc:
            logger.warning("[runner] Not starting '%s': its state is incomplete: %s", name, exc)
            await self._log_to_dashboard(
                "error", f"Did not start '{name}' on {self.node_name}: {exc}"
            )
            return False
        config["_initial_state"] = values
        await self.inbox.release(shas)
        return True

    async def _fetch_artifacts(self, name: str, config: dict[str, Any]) -> str | None:
        """Have every artifact ``config`` names here and checked; why not, or None.

        Those already cached and still matching their hash are used as they
        are. The rest are asked of main, which sends only what an agent placed
        here names, and are used only if they hash to what the spawn -- signed
        by main -- names.
        """
        try:
            wanted = {entry["sha256"]: entry for entry in pinned_in(config).values()}
        except ArtifactError as exc:
            return f"its artifacts are not named properly: {exc}"
        if not wanted:
            return None
        too_large = [
            f"{e['name']}:{e['version']}"
            for e in wanted.values()
            if ARTIFACT_MAX_BYTES and e["size"] > ARTIFACT_MAX_BYTES
        ]
        if too_large:
            return f"{', '.join(too_large)} is over this node's limit (WACTORZ_ARTIFACT_MAX_BYTES)"
        missing = set(wanted) - await asyncio.to_thread(self.artifacts.usable, wanted)
        if missing:
            logger.info("[runner] Fetching %s artifact(s) for '%s'", len(missing), name)
            await self.inbox.sweep(older_than_s=INBOX_KEEP_S)
            await self.publish(
                node_topic(self.node_name, "artifact_request"),
                {"agent": name, "sha256": sorted(missing)},
            )
            try:
                received = await self.inbox.wait_for(
                    missing, wait_for(sum(wanted[sha]["size"] for sha in missing))
                )
            except BlobsUnusable as exc:
                return f"its artifacts did not arrive: {exc}"
            for sha, path in received.items():
                await asyncio.to_thread(self.artifacts.take, sha, path)
        try:
            for entry in wanted.values():
                await asyncio.to_thread(self.artifacts.readable_path, entry)
        except (ArtifactError, OSError, tarfile.TarError) as exc:
            return f"its artifacts could not be unpacked: {exc}"
        await asyncio.to_thread(self.artifacts.used, wanted)
        named = self._named_artifacts() | set(wanted)
        trimmed = await asyncio.to_thread(self.artifacts.trim, named)
        if trimmed:
            logger.info("[runner] Dropped %s artifact(s) no agent here names", len(trimmed))
        return None

    def readable_artifacts(self, config: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Each artifact ``config`` names, with the path an agent here reads it at.

        For an agent being built: by then the spawn has fetched and unpacked
        every one, so this only works out where they are.
        """
        try:
            named = pinned_in(config)
        except ArtifactError:
            return {}
        return {
            key: {**entry, "path": str(self.artifacts.readable_path(entry))}
            for key, entry in named.items()
        }

    def _named_artifacts(self) -> set[str]:
        """Every hash an agent on this node names."""
        named: set[str] = set()
        for config in self._configs.values():
            try:
                named.update(entry["sha256"] for entry in pinned_in(config).values())
            except ArtifactError:
                continue
        return named

    async def stop_agent(self, name: str, delete: bool = False, keep_topics: bool = False) -> None:
        """Stop an agent, and with ``delete`` erase everything it leaves behind.

        ``keep_topics`` keeps its retained topics through a delete, for an agent
        that lives on elsewhere: its actor id comes from its name, so those
        topics are the other copy's too, and clearing them reads as it
        withdrawing. A rolled-back migration sends it.

        A plain stop flushes the agent's state to disk and leaves it there, so
        the next spawn or runner restart picks it back up. A delete also removes
        the state file and clears the agent's retained MQTT topics, without
        which the broker re-delivers its last heartbeat and manifest to every
        subscriber that connects afterwards -- which is what made a deleted
        agent come back on the next restart.
        """
        agent = self.hosted(name)
        if agent is None:
            # Crashed and waiting to be restarted: no agent to stop, but left with
            # the supervisor it would come back. One still being spawned is not.
            waiting = name not in self._starting and self.supervisor.supervises(name)
            if waiting:
                await self.supervisor.forget_supervised(name)
                self._configs.pop(name, None)
                self._bundled.pop(name, None)
            if delete:
                await self._delete_leftovers(name)
                if waiting and not keep_topics:
                    await self._purge_agent_retained(derive_actor_id(name))
            return
        # Remembered before the stop, in case the agent clears attributes.
        actor_id = agent.actor_id

        await self.supervisor.stop_supervised(name)
        self._configs.pop(name, None)
        self._bundled.pop(name, None)

        if delete:
            # After the agent is fully stopped: its own shutdown writes the
            # state file, and a supervisor restart could recreate it.
            agent.delete_state()
            if not keep_topics:
                await self._purge_agent_retained(actor_id)
            logger.info("[runner] Agent '%s' permanently deleted from this node.", name)

    async def _delete_leftovers(self, name: str) -> None:
        """Erase the files an agent that is no longer running left here.

        The delete that ends a migration always meets one: the agent was stopped
        when it was handed back, and kept its state file so a failed migration
        had something to return to. The file and the agent's empty directory go.

        Its retained topics stay. An actor id comes from the name, so they are
        the topics of the copy now running elsewhere too: cleared from here, its
        manifest reads as that copy withdrawing, and main forgets it.
        """
        try:
            removed = agent_state(self.state_dir, name).delete()
        except ValueError:
            # A name that cannot be a directory: it never had blobs either.
            removed = JsonState(state_path(self.state_dir, name), name).delete()
        with contextlib.suppress(OSError, ValueError):
            # Empty only, as `NodeAgent.delete_state` does: anything unexpected
            # inside survives to be looked at. ValueError: a name that cannot be
            # a directory never had one.
            agent_dir = agent_state_dir(self.state_dir, name)
            remove_tries(agent_dir)
            agent_dir.rmdir()
        logger.info(
            "[runner] '%s' was not running; deleted what it left here%s.",
            name,
            "" if removed else " (no state file)",
        )

    async def _purge_agent_retained(self, actor_id: str) -> None:
        """Clear the retained topics of an agent that has just been deleted.

        Empty-payload-with-retain is the MQTT idiom for removing a retained
        topic. The runner does it because it has the connection open and knows
        the actor id, so the purge works even when main is unreachable.
        """
        for leaf in RETAINED_AGENT_LEAVES:
            try:
                await self.publish(agent_topic(actor_id, leaf), b"", retain=True)
            except Exception as e:
                logger.debug(
                    "[runner] Failed to clear retained agents/%s/%s: %s", actor_id, leaf, e
                )

    async def stop_all(self) -> None:
        """Stop every agent on this node, one after another."""
        for name in list(self.agents):
            await self.stop_agent(name)

    async def _install_packages(self, packages: list[str]) -> list[str]:
        """Install pip packages on this node. Returns the names it refused.

        The names arrive in a spawn payload off the broker, so they are treated
        as input: refused unless they look like package names, and passed as
        argv rather than through a shell. A non-empty return means nothing was
        installed and the caller should not start the agent.
        """
        refused = [p for p in packages if not is_installable_name(p)]
        if refused:
            # Refused as a whole, not filtered down to the acceptable ones:
            # installing a subset would report success for a request that was
            # not carried out, and the agent would then fail on a missing import
            # somewhere far from here.
            logger.error(
                "[runner] Refusing install — not package names: %s. Names may contain "
                "letters, digits, '.', '-', '_', extras and version specifiers; anything "
                "else (options, URLs, paths) is rejected.",
                refused,
            )
            return refused

        cmd, extra_env = install_command(packages)
        logger.info("[runner] Installing %s into %s.", " ".join(packages), install_destination())
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            env={**os.environ, **extra_env} if extra_env else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=INSTALL_TIMEOUT_S)
        except TimeoutError:
            # A pip that never returns would otherwise hold this spawn for ever,
            # and with it the control command that asked for it. Generous rather
            # than tight: these run on a Raspberry Pi building a wheel from
            # source over a slow link, and cutting off a slow-but-healthy
            # install only trades one failure for another.
            proc.kill()
            await proc.wait()
            logger.warning(
                "[runner] pip install of %s gave up after %gs.",
                " ".join(packages),
                INSTALL_TIMEOUT_S,
            )
            return []
        if proc.returncode != 0:
            logger.warning("[runner] pip install warning: %s", stderr.decode()[:200])
        return []

    async def _log_to_dashboard(self, kind: str, message: str) -> None:
        """Say ``message`` on the node's own logs topic, redacted as an agent's is."""
        await self.publish(
            agent_topic(self.node_name, "logs"),
            {
                "type": kind,
                "message": redact(message),
                "node": self.node_name,
                "timestamp": time.time(),
            },
        )

    # ── The node's own heartbeat ──────────────────────────────────────────────

    def _node_identity(self) -> dict[str, Any]:
        """The fields every node heartbeat carries, whatever else it says.

        `version` and `runtime` are how main tells what is running here. A
        heartbeat without them comes from a runner too old to send them, and
        main reads it as the single-file runtime at an unknown version.
        """
        return {"node": self.node_name, "version": __version__, "runtime": NODE_RUNTIME}

    async def _publish_manifest(self) -> None:
        """Say what this machine is, retained, for whatever decides where agents go.

        Sent when the node starts and after an install, the two times it can
        change. Retained, so main learns it on connecting however long ago it
        was sent; the heartbeat carries what changes from moment to moment.
        """
        described = await asyncio.to_thread(machine.describe, Path(self.state_dir))
        # `describe()` and `_node_identity()` are typed loosely, so the merge
        # itself is the one trusted point: the keys below are what makes it
        # an honest `NodeManifest`.
        manifest = cast(
            "NodeManifest",
            {
                **self._node_identity(),
                **described,
                # The library agents this node can build, by import path: main
                # places one here only when its target is among them, or when
                # it sends the agent's code with the spawn, which this node takes.
                "agents": plugins.targets(),
                "code_bundles": True,
                # That it takes a person's answer in words for its agents, on
                # nodes/<node>/answer from main; main forwards one only while
                # this node also enforces main's signature (its heartbeat says).
                "free_text_answers": True,
                # That an agent sent here runs under the id its spawn names,
                # rather than one derived from its name.
                "actor_ids": True,
                # That a task for an agent here may come on this node's own
                # topic, agents/at/<node>/<name>/task, rather than only by name.
                "tasks_by_node": True,
                # That it waits for the chat uploads a task names, sent beside
                # it, and puts them where the agent reads them by id.
                "takes_uploads": True,
                # Whether this node clears its agents' chat, state or counters
                # when main resets its own; main asks only a node that says so.
                "resets": True,
                "timestamp": time.time(),
            },
        )
        await self.publish(node_topic(self.node_name, "manifest"), manifest, retain=True)

    async def _sweep_loop(self) -> None:
        """Remove what arrived for a task and is no longer wanted: at start, then every hour.

        The copies of chat uploads no task has named for a day, and blobs left
        in the inbox, such as the bytes main sends for an upload already here.
        Neither waits for the next task to be cleared, which may never come.
        """
        while self._running:
            try:
                await asyncio.to_thread(shipped_uploads.sweep, ())
                await self.inbox.sweep(older_than_s=INBOX_KEEP_S)
            except Exception as exc:
                logger.warning("[runner] Sweeping what arrived for tasks failed: %s", exc)
            await asyncio.sleep(SWEEP_EVERY_S)

    async def _node_heartbeat_loop(self, interval: float = 10.0) -> None:
        """Publish a heartbeat for the runner process itself, so the node appears.

        A heartbeat that cannot be built or sent is retried on the next
        interval, and the reason is logged once per distinct failure: a node
        that never appears on the dashboard is otherwise a silence with
        nothing to read.
        """
        node_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"wactorz.node.{self.node_name}"))
        last_error: str | None = None
        while self._running:
            try:
                agent_names = list(self.agents)
                # How close this machine is to running out, read off the loop:
                # some of it is files, and on a Pi a firmware command.
                readings = await asyncio.to_thread(resources.read, Path(self.state_dir))
                # `resources.read()` and `_node_identity()` are typed loosely,
                # so the merge itself is the one trusted point: the keys below
                # are what makes it an honest `NodeHeartbeat`.
                heartbeat = cast(
                    "NodeHeartbeat",
                    {
                        **self._node_identity(),
                        "node_id": node_id,
                        "timestamp": time.time(),
                        "agents": agent_names,
                        "agent_count": len(agent_names),
                        "broker": self.broker,
                        "pid": os.getpid(),
                        "uptime_s": round(time.time() - self._start_time, 1),
                        **readings,
                        # Whether this node checks what main sends it, and how
                        # often something arrived that was not signed for it.
                        "signing": self._control.mode,
                        "signing_failures": self._control.failures,
                        # Whether this node reaches the broker over TLS.
                        "tls": tls_enabled(CONFIG.mqtt_tls),
                        # Agents here that keep crashing, now restarted slowly.
                        # Main says so in chat: the supervisor's own notices
                        # reach only a main in the same process.
                        "slow_retry": self.supervisor.slow_retrying(),
                        # Not running, and not gone either: being started, which
                        # an install can make long, or waiting to be restarted.
                        "pending": sorted(
                            {*self._starting, *self.supervisor.expected()} - set(agent_names)
                        ),
                        # Which install's topics this node is on; see `NodeHeartbeat`.
                        "namespace": NAMESPACE,
                    },
                )
                await self.publish(node_topic(self.node_name, "heartbeat"), heartbeat)
                last_error = None
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                text = f"{type(exc).__name__}: {exc}"
                if text != last_error:
                    logger.warning("[%s] heartbeat not sent: %s", self.node_name, text)
                    last_error = text
                await asyncio.sleep(interval)

    # ── Control plane ─────────────────────────────────────────────────────────

    def _admit_control(self, topic_str: str, msg: Any) -> bool:
        """Whether a message may be acted on.

        Checked once here, for every command alike: a spawn runs code, a desired
        state starts agents and a stop can delete an agent's state, so none is
        cheaper to forge than another. The signature travels in the message's MQTT
        v5 user properties, over the payload bytes as they arrived, so a handler
        sees the payload untouched either way.
        """
        parts = own_topic_parts(topic_str)
        if parts is None or len(parts) != 3 or parts[:2] != [NODES, self.node_name]:
            return True
        leaf = parts[2]
        if leaf not in CONTROL_LEAVES:
            return True
        payload = message_bytes(msg.payload)
        if not payload and leaf in CLEARABLE_LEAVES:
            return True
        return self._control.admit(leaf, topic_str, payload, user_properties(msg))

    async def _dispatch_control(self, topic_str: str, data: Any, msg: Any) -> None:
        """Route one control message to the command it names.

        Exact topics are looked up; the two families that carry a variable
        segment — a reply's correlation key and an agent's name — are matched
        after, because a table cannot express them.
        """
        exact = {
            node_topic(self.node_name, "desired_state"): self._on_desired_state,
            node_topic(self.node_name, "spawn"): self._on_spawn,
            node_topic(self.node_name, "stop"): self._on_stop,
            node_topic(self.node_name, "migrate"): self._on_migrate,
            node_topic(self.node_name, "stop_all"): self._on_stop_all,
            node_topic(self.node_name, "restart"): self._on_restart,
            node_topic(self.node_name, "restart_agent"): self._on_restart_agent,
            node_topic(self.node_name, "list"): self._on_list,
            node_topic(self.node_name, "code_request"): self._on_code_request,
            node_topic(self.node_name, "reset"): self._on_reset,
            node_topic(self.node_name, "swap_model"): self._on_swap_model,
            node_topic(self.node_name, "data_ack"): self._on_data_ack,
            node_topic(self.node_name, "answer"): self._on_answer,
        }
        handler = exact.get(topic_str)
        if handler is not None:
            await handler(topic_str, data, msg)
        elif topic_str.startswith(node_topic(self.node_name, "reply", "")):
            await self._on_reply(topic_str, data, msg)
        elif "/task" in topic_str:
            await self._on_task(topic_str, data, msg)

    async def _on_desired_state(self, topic_str: str, data: Any, msg: Any) -> None:
        """Make what runs here what the desired state lists.

        The copy the broker retained, handed over when this node subscribes, is
        what brings a node's agents back after a reboot: those ran here before,
        and are started whatever server last wrote the list. One that arrives
        while the node is up is the server changing the list now, and an agent
        it adds is a spawn by another route, refused from a server on another
        release as a spawn is.

        An agent running here that the list leaves out is stopped, its state
        kept: the server moved it elsewhere or let it go, and a copy left running
        answers beside the real one. The exception is an agent a migration placed
        here that the server has not yet confirmed, which the list may leave out
        until it does; see `_confirm_migrations`.
        """
        if not msg.payload or not isinstance(data, dict):
            return
        listed = data.get("agents")
        if not isinstance(listed, list):
            # Malformed: nothing to act on, and nothing to stop on its say-so.
            logger.warning("[runner] Ignoring a desired state with no list of agents.")
            return
        desired = [c for c in listed if isinstance(c, dict)]
        self._confirm_migrations(desired)
        await self._stop_unlisted({str(c["name"]) for c in desired if c.get("name")})
        if not desired:
            return
        logger.info("[runner] Reconciling desired state: %s", [a.get("name") for a in desired])

        if not getattr(msg, "retain", False):
            server = server_mismatch(user_properties(msg), __version__)
            missing = [
                str(config.get("name"))
                for config in desired
                if config.get("name") and self.hosted(config["name"]) is None
            ]
            if server is not None and missing:
                await self._refuse_agents_from(server, missing)
                return

        for agent_config in desired:
            aname = agent_config.get("name")
            if not aname:
                continue
            if self.hosted(aname) is not None:
                logger.info("[runner] '%s' already running, skipping.", aname)
            else:
                logger.info("[runner] Reconcile: starting missing agent '%s'", aname)
                self._background(self.spawn_agent(agent_config), "reconcile")

    def _confirm_migrations(self, desired: list[dict[str, Any]]) -> None:
        """Forget the migration token of each agent the server now lists without one.

        An agent a migration placed here is spawned with a token, and the server
        lists it with that token too until this node confirms it started; then it
        lists the committed config, without. Until that point the agent is the
        server's to roll back, so `_stop_unlisted` leaves it alone; from it, the
        agent is an ordinary one, stopped like any other when it is left out.
        """
        for config in desired:
            name = config.get("name")
            held = self._configs.get(str(name)) if name else None
            if held is not None and not config.get("_migration_token"):
                held.pop("_migration_token", None)

    async def _stop_unlisted(self, listed: set[str]) -> None:
        """Stop every agent running here that ``listed`` leaves out, keeping its state."""
        for name, config in list(self._configs.items()):
            if name in listed or config.get("_migration_token") or self.hosted(name) is None:
                continue
            logger.info("[runner] '%s' is no longer in the desired state; stopping it.", name)
            await self.stop_agent(name)

    async def _on_spawn(self, topic_str: str, data: Any, msg: Any) -> None:
        if not msg.payload:  # empty = retain-clear message, ignore
            return
        server = server_mismatch(user_properties(msg), __version__)
        if server is not None:
            name = data.get("name") if isinstance(data, dict) else None
            await self._refuse_agents_from(server, [str(name or "an agent")])
            return
        self._background(self.spawn_agent(data), "spawn_agent")

    async def _refuse_agents_from(self, server: str, names: list[str]) -> None:
        """Say why agents sent by a server on another release are not started.

        The server makes the same check from this node's heartbeat before it
        sends one. This is for when it could not: it has not heard this node's
        version, or holds one from before the node was last installed. Only a
        new agent is refused. Those already here keep running, and a stop is
        obeyed whoever sends it, since that is how a node is brought level.
        """
        listed = ", ".join(f"'{name}'" for name in names)
        logger.error(
            "[runner] Not starting %s: the server runs version %s and this node %s.",
            listed,
            server,
            __version__,
        )
        await self._log_to_dashboard(
            "error",
            f"Refused to start {listed}: the server runs version {server}, which does not work "
            f"with this node's {__version__}. Redeploy it with `/deploy {self.node_name}` so "
            "both run the same release.",
        )

    async def _on_stop(self, topic_str: str, data: Any, msg: Any) -> None:
        """Stop a named agent.

        Payload formats accepted:
          {"name": "foo"}                 plain stop, state preserved
          {"name": "foo", "delete": true} permanent delete: wipes the state file
                                          and the retained MQTT topics
          {"name": "foo", "delete": true, "keep_topics": true}
                                          wipes the state file only: the agent
                                          lives on elsewhere, and shares them
          "foo"                           legacy bare name, plain stop
        """
        if isinstance(data, dict):
            name = data.get("name")
            do_delete = bool(data.get("delete", False))
            keep_topics = bool(data.get("keep_topics", False))
        else:
            name = str(data)
            do_delete = keep_topics = False
        if name:
            self._background(
                self.stop_agent(name, delete=do_delete, keep_topics=keep_topics), "stop_agent"
            )

    async def _on_migrate(self, topic_str: str, data: Any, msg: Any) -> None:
        """Move a running agent to another node.

        Payload: {"name": "agent-name", "target_node": "rpi-bedroom"}
        """
        if isinstance(data, dict):
            self._background(self._migrate_agent(data), "migrate")

    async def _on_stop_all(self, topic_str: str, data: Any, msg: Any) -> None:
        logger.info("[runner] stop_all received — shutting down.")
        self._background(self.shutdown(), "shutdown")

    async def _on_restart(self, topic_str: str, data: Any, msg: Any) -> None:
        """Restart the runner in place: stop the agents, re-exec, same PID."""
        logger.info("[runner] Restart command received.")
        self._background(self._restart(), "restart")

    async def _on_restart_agent(self, topic_str: str, data: Any, msg: Any) -> None:
        """Restart one agent without losing its config — stop plus spawn."""
        name = data.get("name") if isinstance(data, dict) else str(data)
        self._background(self._restart_agent(str(name)), "restart_agent")

    async def _on_reset(self, topic_str: str, data: Any, msg: Any) -> None:
        """Clear what main asked of one agent here, or of all of them, then say so.

        Main has cleared its own records already; these are the copies only this
        node holds. The answer quotes main's request, so main can tell it from an
        answer to an earlier one, and names the agents that were cleared. A scope
        this node does not reach into is answered with none, rather than ignored:
        main is waiting on the answer to report the reset whole.
        """
        if not isinstance(data, dict):
            return
        # Off the subscriber loop, as every command is: a state reset respawns
        # the agent, and a respawn may wait on blobs this same loop delivers.
        self._background(self._reset_and_answer(data), "reset")

    async def _reset_and_answer(self, data: dict[str, Any]) -> None:
        """Carry out one reset, then answer it with the agents it actually cleared."""
        scope = str(data.get("scope") or "")
        name = data.get("agent")
        hosted = self.agents
        if isinstance(name, str) and name:
            hosted = {name: hosted[name]} if name in hosted else {}
        cleared: list[str] = []
        if scope in LIVE_SCOPES:
            for agent in hosted.values():
                try:
                    if scope == "state":
                        await self._start_afresh(agent)
                    else:
                        agent.reset(scope)
                except Exception:
                    logger.exception("[runner] Could not reset %s of '%s'", scope, agent.name)
                    continue
                # Not cleared unless it is running again: an agent whose respawn
                # failed is gone, and main must not be told it was reset.
                if self.hosted(agent.name) is not None:
                    cleared.append(agent.name)
        logger.info("[runner] Reset %s for %s", scope or "nothing", cleared or "no agent")
        await self.publish(
            node_topic(self.node_name, "reset_done"),
            {
                "node": self.node_name,
                "request": data.get("request"),
                "scope": scope,
                "cleared": sorted(cleared),
                "timestamp": time.time(),
            },
        )

    async def _on_list(self, topic_str: str, data: Any, msg: Any) -> None:
        await self.publish(
            node_topic(self.node_name, "agents"),
            {
                "node": self.node_name,
                "agents": [{"name": a.name, "actor_id": a.actor_id} for a in self.agents.values()],
                "timestamp": time.time(),
            },
        )

    async def _on_swap_model(self, topic_str: str, data: Any, msg: Any) -> None:
        """Have an agent here serve another version of a model it names, and say how it went.

        Main sends this when a pointer the agent's pin follows has moved,
        with the new pin -- name, version, hash, format, size -- since the
        pointer topic alone does not carry enough to fetch and check a
        version. Signed like every other command, and answered on
        ``nodes/<node>/swap_ack`` quoting main's token, so main records the
        swap that landed and says on the feed what did not.
        """
        if not isinstance(data, dict):
            return
        # Off the subscriber loop, as every command is: the fetch waits on
        # blobs this same loop delivers.
        self._background(self._swap_and_answer(data), "swap_model")

    async def _swap_and_answer(self, data: dict[str, Any]) -> None:
        """Carry out one swap, then answer with what the agent serves now, or why not."""
        name = str(data.get("agent") or "")
        key = str(data.get("key") or "")
        answer: dict[str, Any] = {
            "token": data.get("token", ""),
            "agent": name,
            "key": key,
            "node": self.node_name,
            "timestamp": time.time(),
        }
        hosted = self.hosted(name)
        config = self._configs.get(name)
        if hosted is None or config is None:
            await self._answer_swap({**answer, "ok": False, "reason": "not running here"})
            return
        try:
            entry = check_pinned(data.get("entry"))
        except ArtifactError as exc:
            await self._answer_swap(
                {**answer, "ok": False, "reason": f"not a pinned artifact: {exc}"}
            )
            return
        try:
            named = pinned_in(config)
        except ArtifactError as exc:
            await self._answer_swap({**answer, "ok": False, "reason": f"its artifacts: {exc}"})
            return
        held = named.get(key)
        answer["from"] = None if held is None else held.get("version")
        answer["to"] = entry["version"]
        # The config with the new pin, fetched against while the old one is
        # still what the agent names: the cache keeps what any config here
        # names, so the old version stays until the swap has landed.
        wanted = {**config, "artifacts": {**named, key: entry}}
        problem = await self._fetch_artifacts(name, wanted)
        if problem:
            await self._answer_swap({**answer, "ok": False, "reason": problem})
            return
        try:
            path = await asyncio.to_thread(self.artifacts.readable_path, entry)
            await hosted.swap_model(key, {**entry, "path": str(path)})
        except Exception as exc:
            logger.warning("[runner] '%s' keeps its %s: %s", name, key, exc)
            await self._answer_swap({**answer, "ok": False, "reason": str(exc)})
            return
        # The stored config is the one the supervisor's factory closed over,
        # so changing it here is what a restart rebuilds the agent from.
        config["artifacts"] = wanted["artifacts"]
        logger.info(
            "[runner] '%s' now serves %s:%s as %s", name, entry["name"], entry["version"], key
        )
        await self._answer_swap({**answer, "ok": True, "reason": ""})

    async def _answer_swap(self, answer: dict[str, Any]) -> None:
        await self.publish(node_topic(self.node_name, "swap_ack"), answer)

    @property
    def takes_words(self) -> bool:
        """Whether a person's answer in words may reach an agent here: only when signed by main."""
        return self._control.mode == "enforce"

    async def _on_answer(self, topic_str: str, data: Any, msg: Any) -> None:
        """Hand an agent here a person's answer in words, which main forwarded.

        Its signature was checked with every control message's, and is checked
        again here: a node that enforces none would act on one from anything on
        the broker, so it takes none, whatever was checked when it was asked.
        """
        if not self.takes_words:
            logger.warning(
                "[runner] Refused an answer in words: this node does not enforce main's "
                "signature (WACTORZ_NODE_SIGNING=%s).",
                self._control.mode,
            )
            return
        if not isinstance(data, dict):
            return
        agent = self.hosted(str(data.get("agent") or ""))
        actor_id = str(data.get("actor_id") or "")
        if agent is None or agent.actor_id != actor_id:
            logger.warning(
                "[runner] An answer in words for an agent not here: %r", data.get("agent")
            )
            return
        answer = Answer.from_payload(actor_id, data.get("answer"))
        if answer is None:
            return
        refused = await agent.take_free_text(answer)
        if refused is not None:
            logger.warning("[runner] %s did not take an answer in words: %s", agent.name, refused)

    async def _on_data_ack(self, topic_str: str, data: Any, msg: Any) -> None:
        """Main says whether it kept a recorded file this node sent; see `DataShipper`."""
        if not isinstance(data, dict) or not isinstance(data.get("sha256"), str):
            return
        key = await asyncio.to_thread(
            self.shipper.acknowledge,
            str(data["sha256"]),
            data.get("ok") is True,
            str(data.get("reason") or ""),
        )
        if key is not None and data.get("ok") is not True:
            logger.warning("[runner] main did not keep %s: %s", key, data.get("reason"))

    async def _on_code_request(self, topic_str: str, data: Any, msg: Any) -> None:
        """Answer with the program an agent here is actually running.

        Main asks when it has been told the program changed, quoting a token it
        minted; the answer quotes it back. That exchange is what lets main act
        on code a node sent it -- the same rule a migration follows. Nothing is
        volunteered: a node that published code main had not asked for could
        write into the spawn registry, and from there onto another machine.

        A node holding a signing key answers only a request main signed, which
        the control guard has already checked by the time this runs. One with no
        key answers anyone -- as it acts on every other command from anyone --
        and that costs it nothing here: the program is in the spawn that placed
        the agent and in every heartbeat it sends, both of which the same
        listener can already read. The answer is not the disclosure; being able
        to make main *file* it would be, and that needs main's token.
        """
        if not isinstance(data, dict):
            return
        name = str(data.get("agent") or "")
        agent = self.get(name)
        if agent is None:
            # Not here, or a library agent, whose program is its package.
            logger.info("[runner] code_request for '%s', which runs no code here", name)
            return
        await self.publish(
            node_topic(self.node_name, "code_return"),
            {
                "agent": name,
                "token": data.get("token", ""),
                "code": agent._code,
                "node": self.node_name,
                "timestamp": time.time(),
            },
        )

    async def _on_reply(self, topic_str: str, data: Any, msg: Any) -> None:
        """Hand a reply to whichever agent is waiting on its topic."""
        agents = list(self.agents.values())
        for agent in agents:
            if agent.deliver_reply(topic_str, data):
                return
        # Every key actually waiting, so the mismatch is visible now rather
        # than as a timeout a minute later.
        waiting: list[str] = []
        for agent in agents:
            waiting.extend(agent._result_futures)
        logger.warning(
            "[runner] Reply arrived on %s but no agent had a matching pending future. "
            "Waiting keys: %r",
            topic_str,
            waiting,
        )

    async def _on_task(self, topic_str: str, data: Any, msg: Any) -> None:
        """Run a task addressed to a named agent, off the consuming loop.

        The subscriber is a sequential consumer, so awaiting the task here would
        stop every other message being dispatched. An agent whose task makes a
        round trip — publishing to main and awaiting the reply on this same
        client — could then never receive it: the loop holding the only consumer
        is the loop waiting for the call to finish. It deadlocks and times out a
        minute later although main answered in milliseconds.
        """
        agent_name = task_target(topic_str)
        if agent_name is None:
            return
        agent = self.hosted(agent_name)
        if agent is None or not isinstance(data, dict):
            return

        # handle_task receives the full envelope, as an agent on main does.
        # Unwrapping data['payload'] here instead would hand agent code a bare
        # string where it expects a dict, so the same agent would work on main
        # and break on a node. Transport metadata is stripped so it does not
        # leak into what the agent sees.
        reply_topic = data.get("_reply_topic")
        payload: Any = {k: v for k, v in data.items() if k not in ("_reply_topic", "_remote_task")}
        shipped = payload.pop(shipped_uploads.TASK_KEY, None)
        # A scalar wrapped in 'payload' and nothing else passes through as the
        # scalar, which is what callers sending {'payload': 42} expect.
        if set(payload) == {"payload"} and not isinstance(payload["payload"], dict):
            payload = payload["payload"]

        task = asyncio.create_task(self._run_task(agent, payload, reply_topic, shipped))
        # Held so the task is not collected mid-flight, and so a shutdown can
        # cancel it with the rest of the agent's work.
        agent._tasks.append(task)
        task.add_done_callback(lambda t, _ts=agent._tasks: _ts.remove(t) if t in _ts else None)

    async def _run_task(
        self, agent: NodeHosted, payload: Any, reply_topic: str | None, shipped: Any = None
    ) -> None:
        """Run one task and publish the answer where the caller asked for it.

        Inside the turn the task was sent in, so what the agent does about it,
        and logs, belongs to that turn here as it would on the server. The chat
        uploads the task was sent with, ``shipped``, are on this disk before the
        agent sees it; when they cannot be, the agent does not run and the
        caller is told why.
        """
        try:
            missing = await self._receive_uploads(shipped) if shipped is not None else None
            if missing:
                result: Any = {
                    "error": f"{agent.name} was not asked: {missing}",
                    "agent": agent.name,
                }
            else:
                with working_on(turn_of(payload), agent.name):
                    result = await agent.run_task(payload)
        except Exception as e:
            logger.exception("[runner] handle_task error for '%s'", agent.name)
            result = {"error": str(e), "agent": agent.name}
        if not reply_topic:
            return
        if not isinstance(result, dict):
            result = {"result": str(result) if result is not None else ""}
        try:
            await self.publish(reply_topic, result)
        except Exception as e:
            logger.warning(
                "[runner] Reply publish failed for '%s' → %s: %s", agent.name, reply_topic, e
            )

    async def _receive_uploads(self, shipped: Any) -> str | None:
        """Have every chat upload a task names where an agent here reads it; why not, or None.

        A copy kept from an earlier task is used when its bytes still match;
        the rest are waited for in the blob inbox, where main sends them after
        the task. They go where `wactorz.documents` looks an upload up, which
        is this process's state directory.
        """
        try:
            named = shipped_uploads.entries(shipped)
        except shipped_uploads.UploadsMisnamed as exc:
            return str(exc)
        # Main sends the bytes even when a copy is already here, which it cannot
        # know; those wait in the inbox unused until a sweep takes them.
        await self.inbox.sweep(older_than_s=INBOX_KEEP_S)
        await asyncio.to_thread(shipped_uploads.sweep, named)
        here = await asyncio.to_thread(shipped_uploads.already_here, named)
        missing = {file_id: entry for file_id, entry in named.items() if file_id not in here}
        if not missing:
            return None
        shas = {entry["sha256"] for entry in missing.values()}
        try:
            arrived = await self.inbox.wait_for(
                shas, wait_for(sum(entry["size"] for entry in missing.values()))
            )
            await asyncio.to_thread(shipped_uploads.place, missing, arrived)
        except BlobsUnusable as exc:
            return f"the attachments it names did not arrive: {exc}"
        except OSError as exc:
            return str(exc)
        finally:
            await self.inbox.release(shas)
        return None

    def _background(self, coro: Any, what: str) -> None:
        """Run a command off the subscriber loop, and say so if it fails.

        Every control handler goes through here rather than calling
        `create_task` itself: a bare task drops its exception on the floor, so a
        spawn that raised looked from the outside exactly like one that was
        never sent.
        """
        task = asyncio.create_task(coro)
        self._commands.add(task)
        task.add_done_callback(self._commands.discard)
        task.add_done_callback(
            lambda t: (
                None
                if t.cancelled() or t.exception() is None
                else logger.error("[runner] %s failed: %s", what, t.exception())
            )
        )

    async def _subscriber_loop(self) -> None:
        """Hold the control connection open, for as long as this node is up.

        Subscribes to the node's own control topics and to tasks addressed to an
        agent by name.
        """
        topics = [
            node_topic(self.node_name, "spawn"),
            node_topic(self.node_name, "desired_state"),  # reconciliation on reboot
            node_topic(self.node_name, "stop"),
            node_topic(self.node_name, "stop_all"),
            node_topic(self.node_name, "restart"),  # restart the runner process in-place
            node_topic(self.node_name, "restart_agent"),  # restart a single named agent
            node_topic(self.node_name, "migrate"),
            node_topic(self.node_name, "list"),
            node_topic(self.node_name, "code_request"),
            node_topic(self.node_name, "reset"),
            node_topic(self.node_name, "swap_model"),  # serve another version of a model
            node_topic(self.node_name, "data_ack"),  # main took a recorded file
            node_topic(self.node_name, "answer"),  # a person's words for an agent here
            node_topic(self.node_name, "reply", "#"),
            node_topic(self.node_name, "blob", "+"),  # an agent's blobs, as main places it here
            # Tasks for the agents here: on this node's own topic, and by name
            # from a sender on a release that addresses no node.
            node_task_subscription(self.node_name),
            task_by_name_topic("+"),
            # Every agent's manifest, retained: where the others are.
            MANIFESTS,
        ]

        while self._running:
            try:
                async with mqtt_client(
                    self.broker,
                    self.port,
                    identifier=client_id("node", self.node_name),
                    # Durable: the broker holds control messages sent while this
                    # node was away, instead of dropping them on the floor.
                    **session_kwargs(SERVER_SESSION_EXPIRY_SECONDS),
                ) as client:
                    for topic in topics:
                        await client.subscribe(topic, qos=1)
                    logger.info(
                        "[runner] Subscribed to control topics on node '%s'", self.node_name
                    )

                    async for msg in client.messages:
                        await self._receive(msg)

            except asyncio.CancelledError:
                break
            except Exception as e:
                if self._running:
                    logger.warning(
                        "[runner] Subscriber disconnected: %s. Reconnecting in about 3s...", e
                    )
                    await asyncio.sleep(reconnect_wait(3.0))

    async def _receive(self, msg: Any) -> None:
        """Take one message off the control connection: where agents are, a blob, or a command."""
        topic_str = str(msg.topic)
        if topic_str.endswith("/manifest") and topic_str.startswith(root_prefix(AGENTS)):
            # Read, never acted on: the directory only says where.
            self.directory.take(topic_str, message_bytes(msg.payload))
            return
        if topic_str.startswith(self._blob_prefix):
            # Binary, and never a command: before any decoding.
            await self._accept_blob(topic_str, msg.payload)
            return
        try:
            data = json.loads(msg.payload.decode())
        except Exception:
            data = msg.payload.decode()
        if self._admit_control(topic_str, msg):
            await self._dispatch_control(topic_str, data, msg)

    @property
    def _blob_prefix(self) -> str:
        return node_topic(self.node_name, "blob", "")

    def _blob_return_topic(self, sha256: str) -> str:
        """Where this node sends main the blob ``sha256``."""
        return node_topic(self.node_name, "blob_return", sha256)

    async def _accept_blob(self, topic: str, payload: Any) -> None:
        sha = sha256_of_topic(topic)
        if sha is None or not isinstance(payload, (bytes, bytearray)):
            return
        try:
            await self.inbox.accept(sha, bytes(payload))
        except OSError as exc:
            logger.warning("[runner] Could not keep a blob that arrived: %s", exc)

    # ── Main run loop ─────────────────────────────────────────────────────────

    async def run(self) -> None:
        """Run the node until it is cancelled: take the state directory, start publishing, the
        heartbeat, the data shipping and the supervisor, then listen to the broker.

        On the way out the supervisor stops the agents and the state directory is released.
        Raises :class:`StateInUseError` when another process holds the state directory.
        """
        # Before anything reads the state directory: a second node on it would
        # write back over the first, and an import into it would be undone.
        # Raises `StateInUseError` when another process holds it.
        self._state_lock.acquire()
        self._running = True
        logger.info(
            "[runner] Starting node '%s' → broker %s:%s", self.node_name, self.broker, self.port
        )
        publisher_ready = asyncio.Event()
        # Says in this node's log where the event loop is when an agent's code
        # holds it, which nothing running on the loop could.
        self._loop_lag.start()
        tasks = self._loops = [
            asyncio.create_task(self.publisher.run(publisher_ready)),
            asyncio.create_task(self._node_heartbeat_loop()),
            # Readings a recorder files here go to main, where the record is.
            asyncio.create_task(self.shipper.run()),
            # Returns at once unless this node's service has a watchdog set.
            asyncio.create_task(watchdog_loop()),
            asyncio.create_task(self._sweep_loop()),
        ]
        # The queue has to exist before anything publishes into it, and it is
        # created inside the publisher's own task so it belongs to this loop.
        await publisher_ready.wait()
        self._background(self._publish_manifest(), "Publishing this node's manifest")
        await self.supervisor.start()
        tasks.append(asyncio.create_task(self._subscriber_loop()))
        logger.info("[runner] Node '%s' online.", self.node_name)

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            # Deliberately swallowed, unlike the other places that cancel a task
            # they own. This is the top of the node — nothing awaits run(), it is
            # driven by run_until_complete — and consuming the cancellation is
            # what lets the cleanup below finish. Left pending, the first await
            # in stop_all() would re-raise and the node would exit without
            # stopping its agents.
            pass
        finally:
            # Through the supervisor, not `stop_all`: it stops its watch loop
            # first and waits for it, so a restart already in flight cannot
            # register a fresh agent into a node that is shutting down -- and
            # the loop is not left pending at exit.
            await self.supervisor.stop()
            self._loop_lag.stop()
            self._configs.clear()
            self.publisher.stop()
            self._state_lock.release()
            for t in tasks:
                t.cancel()
            self._loops = []

    async def _start_afresh(self, agent: NodeHosted) -> None:
        """Restart `agent` with no memory, for a reset of its state.

        Deleting the file is not enough while the agent runs: what it read from
        the file at start is in memory, and its next persist writes it back.
        Stopped first, since a stop writes out what it holds; started again from
        its config without the state a migration brought, which would otherwise
        be the memory it comes back with.
        """
        config = self._configs.get(agent.name, agent._config)
        fresh = {key: value for key, value in config.items() if key != "_initial_state"}
        await self.stop_agent(agent.name)
        agent.delete_state()
        await self.spawn_agent(fresh)

    async def _restart_agent(self, name: str) -> None:
        """Restart one agent without losing its config or its memory.

        The state file is left on disk, so the fresh instance reads it back on
        the way up.
        """
        config = self._configs.get(name)
        if config is None:
            logger.warning("[runner] restart_agent: '%s' not running here", name)
            await self._log_to_dashboard("error", f"restart_agent: '{name}' not found")
            return
        config = {**config, "replace": True}
        logger.info("[runner] Restarting agent '%s'", name)
        await self.spawn_agent(config)

    async def _restart(self) -> None:
        """Restart this process in place with ``os.execv`` — same PID, clean loop.

        Under systemd this is a graceful reload; without a process manager the
        process simply comes back by itself.
        """
        logger.info("[runner] Restarting runner process via os.execv …")
        await self.stop_all()
        await self.publish(
            node_topic(self.node_name, "heartbeat"),
            {**self._node_identity(), "status": "restarting", "timestamp": time.time()},
        )
        # Let the queue drain before the process image is replaced.
        await asyncio.sleep(0.5)
        # Agent state is written a moment after it changes, and replacing the
        # process image would take what is still waiting with it.
        flush_states()
        os.execv(sys.executable, [sys.executable, *sys.argv])

    async def shutdown(self) -> None:
        """Stop the agents, say the node is going, and let :meth:`run` return.

        No ``sys.exit`` here, although that is what this did: shutdown is driven
        from a signal handler and from a `stop_all` off the broker, and both run
        it as a task. ``SystemExit`` raised in a task does not end the process —
        it is stored on the task, reported at exit as "Task exception was never
        retrieved", and the loops carry on until something else stops them. The
        loops are cancelled instead, which unwinds `run` and returns from `main`
        with status 0. That status matters: `Restart=on-failure` is what lets
        `/nodes shutdown` actually stop a node rather than restart it.
        """
        self._running = False
        await self.stop_all()
        # Agent state is written a moment after it changes; what is still
        # waiting goes out now, since nothing will write it later.
        flush_states()
        await self.publish(
            node_topic(self.node_name, "heartbeat"),
            {**self._node_identity(), "status": "offline", "timestamp": time.time()},
        )
        # Let the queue drain, so the heartbeat reaches the broker before the
        # publisher is taken down with everything else.
        await asyncio.sleep(0.3)
        # Asked again while they keep running, rather than cancelled once: on
        # Python 3.11 a cancellation that lands inside a `wait_for` is
        # discarded, and the broker client waits that way. A lost request here
        # would leave `run` waiting on a gather that never completes -- a node
        # that was told to stop and simply does not.
        still_running = await cancel_all_until_done(self._loops, timeout=SHUTDOWN_TIMEOUT_S)
        if still_running:
            logger.warning(
                "[runner] %d loop(s) did not stop within %gs; exiting anyway.",
                len(still_running),
                SHUTDOWN_TIMEOUT_S,
            )

    # ── Migration ─────────────────────────────────────────────────────────────

    async def _migrate_agent(self, payload: dict[str, Any]) -> None:
        """Hand an agent's state back to main so it can be placed elsewhere.

        Only values that survive JSON travel — counters, calibration values,
        thresholds, timestamps, everything a typical agent stores. A numpy array
        or a cv2 capture cannot, and neither would survive a process restart
        either; see `_return_to_main` for what happens to an agent holding one.

        payload: {"name": "agent-name", "target_node": "@main",
                  "return_token": "...", "force": false, "max_state_bytes": 8388608}
        """
        name = payload.get("name")
        target_node = payload.get("target_node")
        if not name or not target_node:
            logger.warning("[runner] migrate: missing 'name' or 'target_node' in payload")
            return

        agent = self.hosted(str(name))
        if agent is None:
            logger.warning("[runner] migrate: agent '%s' not running here", name)
            await self.publish(
                node_topic(self.node_name, "migrate_result"),
                {
                    "success": False,
                    "error": f"Agent '{name}' not found on {self.node_name}",
                    "agent": name,
                    "timestamp": time.time(),
                },
            )
            return

        # `@main` is the sentinel from MainActor: do not spawn anywhere, stop
        # the agent and return its state, and main will place it itself.
        if target_node == "@main":
            await self._return_to_main(agent, payload)
            return

        # Node-to-node migration used to happen here: this runner published
        # `nodes/{target}/spawn` directly. That is a lateral-RCE path -- generated
        # code on one node could spawn code on another. A node holds only its own
        # signing key, so a node holding one would refuse such a spawn anyway.
        # Migration is routed through main instead, the one party that can sign
        # for every node.
        logger.warning(
            "[runner] migrate '%s' to '%s': node-to-node migration is not "
            "supported; main routes migrations. Ignoring.",
            name,
            target_node,
        )
        await self.publish(
            node_topic(self.node_name, "migrate_result"),
            {
                "success": False,
                "error": "node-to-node migration is routed through main",
                "agent": name,
                "from_node": self.node_name,
                "to_node": target_node,
                "timestamp": time.time(),
            },
        )

    async def _return_to_main(self, agent: NodeHosted, payload: dict[str, Any]) -> None:
        """Stop an agent and publish its config and state for main to re-place.

        Whether the state can travel is asked before the stop, so a refusal
        leaves the agent running here. The snapshot itself is taken after the
        stop: the agent's ``on_stop`` and the save that follows it are its last
        writes, and a snapshot taken earlier would leave them behind in a file
        that is deleted once the agent is confirmed elsewhere.
        """
        name = agent.name
        force = bool(payload.get("force", False))
        max_bytes = _positive_int(payload.get("max_state_bytes"))
        max_blob_bytes = _positive_int(payload.get("max_blob_bytes"))
        values = dict(agent._persistent_state)
        # Main does not load from a node what runs code when it loads.
        left = cannot_travel(values, code_allowed=False)
        refusal = why_it_cannot_travel(json_part(values), left, force=force, max_bytes=max_bytes)
        if refusal:
            await self._refuse_return(agent, payload, refusal)
            return
        # The config is taken before the stop, and says where it came from so
        # main can see the origin and strip it.
        return_config = dict(self._configs.get(name, agent._config))
        return_config["node"] = self.node_name
        return_config.pop("_initial_state", None)
        return_config.pop("replace", None)
        restart_config = dict(self._configs.get(name, agent._config))
        # Stopped, but the state file is kept. Main deletes it with an explicit
        # `stop {"delete": true}` once the agent is confirmed running somewhere
        # else. Deleting here would mean a migration that fails after this point
        # has nothing to roll back to -- the snapshot in flight would be the only
        # copy, and a dropped message would lose the agent outright.
        await self.stop_agent(name)
        await asyncio.sleep(0.3)
        packed = await asyncio.to_thread(pack, dict(agent._persistent_state), code_allowed=False)
        too_large = why_it_cannot_travel(
            packed.state,
            [],
            force=True,
            max_bytes=max_bytes,
            blob_bytes=packed.blob_bytes,
            max_blob_bytes=max_blob_bytes,
        )
        if too_large:
            # Known only once its blobs are encoded, after the stop: started
            # again here, from the state file the stop kept.
            await self.spawn_agent(restart_config)
            await self._refuse_return(agent, payload, too_large)
            return
        safe_state, dropped = packed.state, packed.left_behind
        if dropped:
            # Only what the agent wrote while stopping can land here: anything
            # earlier was refused above unless the caller forced the move.
            logger.warning(
                "[runner] migrate '%s': %s cannot go with it and is left behind",
                name,
                ", ".join(dropped),
            )
        # Ahead of the state return, on the same queue: main has them, or
        # most of them, by the time it reads the references.
        await send(packed.blobs, self._blob_return_topic, self.publish)
        logger.info(
            "[runner] Migrating '%s' from %s → local (main); returning %s state key(s)",
            name,
            self.node_name,
            len(safe_state),
        )
        await self.publish(
            node_topic(self.node_name, "state_return"),
            {
                "agent": name,
                "return_token": payload.get("return_token", ""),
                "config": return_config,
                "state": safe_state,
                "state_keys_dropped": dropped,
                "from_node": self.node_name,
                "timestamp": time.time(),
            },
        )
        await self.publish(
            node_topic(self.node_name, "migrate_result"),
            {
                "success": True,
                "agent": name,
                "from_node": self.node_name,
                "to_node": "local",
                "state_keys_transferred": list(safe_state),
                "state_keys_dropped": dropped,
                "timestamp": time.time(),
            },
        )
        logger.info("[runner] Migration of '%s' to local (main) dispatched.", name)

    async def _refuse_return(self, agent: NodeHosted, payload: dict[str, Any], reason: str) -> None:
        """Tell main the agent is staying, and why, without stopping it.

        Answered on `state_return` as well as `migrate_result`, so main can let
        go of the migration it is waiting on rather than keep it until it times
        out and restart an agent that never stopped.
        """
        name = agent.name
        dropped = cannot_travel(dict(agent._persistent_state), code_allowed=False)
        logger.warning("[runner] Not migrating '%s': %s", name, reason)
        await self.publish(
            node_topic(self.node_name, "state_return"),
            {
                "agent": name,
                "return_token": payload.get("return_token", ""),
                "config": {},
                "state": {},
                "state_keys_dropped": dropped,
                "refused": reason,
                "from_node": self.node_name,
                "timestamp": time.time(),
            },
        )
        await self.publish(
            node_topic(self.node_name, "migrate_result"),
            {
                "success": False,
                "error": f"'{name}' stays on {self.node_name}: {reason}",
                "agent": name,
                "from_node": self.node_name,
                "timestamp": time.time(),
            },
        )


#: How long a blob that arrived and was never used is kept.
INBOX_KEEP_S = 3600.0

#: How often a node clears what arrived for tasks and is no longer wanted.
SWEEP_EVERY_S = 3600.0


def _largest(*limits: int) -> int:
    """The largest of byte limits where 0 means none: no limit if any is none."""
    return sys.maxsize if not all(limits) else max(limits)


def _positive_int(value: Any) -> int | None:
    """``value`` when it is a positive whole number, else None."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None
