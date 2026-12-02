# SPDX-License-Identifier: Apache-2.0
"""What each node collaborator requires of the actor that owns it.

Typing-only, in the spirit of `mixins/host.py`: nothing here runs, nothing is
inherited, and the collaborators read these attributes rather than being handed
values, because the actor's state and its broker address both change after
construction.

Split rather than combined, for the same reason the mixin protocols are. One
protocol listing everything would be shorter and would hide what is worth
seeing: that the manifest registry needs nothing but a connection, that only
migration reaches for the spawn machinery, and that a collaborator asking for
something surprising is a fact about coupling rather than a detail.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import asyncio

    from ...core.actor import ActorState
    from ...core.addresses import Address, Resolution
    from ...core.manifests import AgentManifest
    from ..llm_agent import LLMProvider
    from ..prompts.assemble import PromptFragment
    from .artifact_service import ArtifactService
    from .migration import Migration
    from .nodes import NodeManager
    from .placement import Placement
    from .spawn_registry import SpawnRegistry

from ..mixins.host import ActorHost, LLMHost


class ListenerHost(Protocol):
    """What anything holding open an MQTT subscription needs.

    The state is read on every pass of the loop rather than captured, so a
    collaborator stops when the actor does.
    """

    name: str
    state: ActorState
    _mqtt_broker: str
    _mqtt_port: int


class SpawnRegistryHost(Protocol):
    """What reading main's spawn registry, and nothing else, needs."""

    def _get_spawn_registry(self) -> SpawnRegistry: ...


class VoiceHost(Protocol):
    """What deciding who may speak for an agent reads: main's own records of where agents are."""

    _registry: Any

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    @property
    def migration(self) -> Migration:
        """Where a move under way is taking an agent, before the registry says so."""
        ...


class AddressHost(VoiceHost, Protocol):
    """What finding an agent by name or address reads: where main knows agents to be.

    Its own process, the node table, and, while nodes have not yet reported
    since main started, the spawn registry -- hence when main started.
    """

    metrics: Any

    @property
    def nodes(self) -> NodeManager:
        """The node table, and who may speak for an agent."""
        ...


class ManifestHost(ListenerHost, VoiceHost, Protocol):
    """The manifest registry needs a connection, somewhere to report a loss, and where agents are.

    It owns its own tables and answers from them. A withdrawn manifest is the
    wire's way of saying an agent is gone, and the registry is the only thing
    listening — but removing an agent belongs to the lifecycle, not to a table
    of capabilities, so it hands the name over rather than growing the reach to
    act on it. Where agents are is read so a manifest is taken only from the
    node main places its agent on. Main's own id names its own manifest, which
    is looked for where it was retained before a namespace was set.
    """

    actor_id: str

    @property
    def _known_nodes(self) -> dict[str, dict[str, Any]]:
        """The heartbeat table: which node lists an agent main placed nowhere."""
        ...

    async def agent_withdrew(self, actor_id: str, name: str = ...) -> bool:
        """An agent took its manifest back; whether that stands."""
        ...

    def _queue_notification(self, notice: dict[str, Any]) -> None:
        """Say something in chat: a topic of a node's agent that its broker account is refused."""
        ...


class LabelHost(ListenerHost, VoiceHost, Protocol):
    """The label recorder needs a connection and where agents are, to take a book from the right node."""

    @property
    def _known_nodes(self) -> dict[str, dict[str, Any]]:
        """The heartbeat table: which node lists an agent main placed nowhere."""
        ...


class SpawnHost(Protocol):
    """What putting an agent somewhere needs from the actor.

    Wider than the others, and that width is the finding rather than an
    accident: spawning reaches persistence, the live registry, the broker, the
    node table, the catalogue and the local spawn machinery, because it is the
    one operation that touches every one of them. Listing them says so.

    No connection is inherited from `ListenerHost` — nothing here holds a
    subscription open. Publishing goes through the actor.
    """

    name: str
    actor_id: str
    _registry: Any
    _result_futures: dict[str, Any]
    #: Pins the artifacts a config names before it goes to a node.
    artifact_service: ArtifactService
    #: Decides where a spawn the model wrote runs.
    placement: Placement

    @property
    def _agent_manifests(self) -> dict[str, AgentManifest]:
        """Read-only here: the actor owns this and hands it out."""
        ...

    @property
    def _known_nodes(self) -> dict[str, dict[str, Any]]:
        """Read-only here: consulted for a node's address before an install."""
        ...

    def _node_version_mismatch(self, node_name: str) -> str | None: ...

    def _node_refuses_tasks(self, node_name: str) -> str | None: ...

    def _node_targets(self, node_name: str) -> list[str]:
        """The library agents a node says it can build, by import path."""
        ...

    def _node_takes_bundles(self, node_name: str) -> bool:
        """Whether a node builds a library agent from code sent with its spawn."""
        ...

    def _node_takes_actor_ids(self, node_name: str) -> bool | None:
        """Whether a node runs an agent under the id its spawn names; None before its manifest."""
        ...

    async def _stop_for_replace(self, existing: Any, name: str) -> None: ...

    def recall(self, key: str) -> Any:
        """What the agent remembers under ``key``, or None."""
        ...

    def persist(self, key: str, value: Any) -> None:
        """Remember ``value`` under ``key``, across restarts."""
        ...

    def _match_catalog_recipe(
        self, name: str, capabilities: list[str] | None = ...
    ) -> str | None: ...

    async def send(self, target_id: str, msg_type: Any, payload: dict[str, Any]) -> bool:
        """Send ``target_id`` a message of ``msg_type`` carrying ``payload``; whether it was
        delivered.
        """
        ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = ..., remove_name: str | None = ...
    ) -> None: ...

    async def _spawn_local_from_config(
        self, config: dict[str, Any], *, register: bool = ..., from_registry: bool = ...
    ) -> Any: ...

    def _get_spawn_registry(self) -> SpawnRegistry:
        """The registry the spawn service keeps, read through the actor like every reader."""
        ...

    def resolve_address(self, wanted: str, *, heard_within: float | None = ...) -> Resolution:
        """Where main knows agents of a name to run."""
        ...


class DelegationHost(Protocol):
    """What handing a task to another agent needs from the actor.

    The broker address is read rather than passed: a reply topic opens its own
    connection each time, and the address can change after construction.

    `_resolve_or_spawn` is the one surprising entry. Delegation resolves a name
    before sending to it, and an unrestricted caller is allowed to have the
    catalogue spawn what it named — so delegation reaches the spawn machinery,
    and the restricted path exists precisely to not.
    """

    name: str
    actor_id: str
    _registry: Any
    _result_futures: dict[str, Any]
    _mqtt_broker: str
    _mqtt_port: int
    #: Which node a task for an agent goes to, and whether it can answer.
    nodes: NodeManager

    @property
    def _known_nodes(self) -> dict[str, dict[str, Any]]:
        """Read-only here: consulted for which node claims an agent."""
        ...

    @property
    def _agent_manifests(self) -> dict[str, AgentManifest]:
        """Read-only here: says whether a name is a catalogue recipe."""
        ...

    async def send(self, target_id: str, msg_type: Any, payload: dict[str, Any]) -> bool:
        """Send ``target_id`` a message of ``msg_type`` carrying ``payload``; whether it was
        delivered.
        """
        ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...

    async def _resolve_or_spawn(self, agent_name: str) -> tuple[Any, bool]: ...

    def resolve_address(self, wanted: str, *, heard_within: float | None = ...) -> Resolution:
        """Which agents ``wanted``, a bare name or ``name@node``, finds, counting only those
        heard from within ``heard_within`` seconds when it is given.
        """
        ...

    def task_refusal(self, address: Address) -> str | None:
        """Why a task for the agent at ``address`` cannot be sent, or None if it can."""
        ...

    def task_topic_for(self, address: Address) -> str:
        """The topic a task for the agent at ``address``, on a node, goes on."""
        ...

    def _current_interface_source(self) -> str: ...

    def _is_interface_source(self, agent_name: str) -> bool: ...


class NodeHost(ManifestHost, Protocol):
    """What the node collaborator needs beyond a connection.

    All of it serves one job: an agent that stops appearing in a node's
    heartbeats has to be cleaned up as thoroughly as a deliberate delete, minus
    the stop signal there is nothing left to send.
    """

    _registry: Any

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    def _remove_from_spawn_registry(
        self, name: str, node: str | None = ..., *, actor_id: str | None = ...
    ) -> None: ...

    def _record_agent_deletion(self, name: str, reason: str = ...) -> None: ...

    def _queue_notification(self, notice: dict[str, Any]) -> None: ...

    def _withdraw_notifications(self, about: str) -> None: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...

    async def _clear_agent_manifest(self, name: str, actor_id: str | None = ...) -> None: ...

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = ..., remove_name: str | None = ...
    ) -> None: ...

    async def settle_withdrawals(self, node: str, running: set[str]) -> None:
        """Decide the withdrawals held for ``node``, now that it reports ``running``."""
        ...

    def node_reported(self, node: str) -> None:
        """A heartbeat from ``node`` arrived."""
        ...


class LifecycleHost(Protocol):
    """What deleting an agent needs from the actor.

    Reads the three places an agent can be known from — the live registry, the
    manifest cache, the spawn registry — because a delete has to clear all of
    them, and a name present in only one is still worth deleting.
    """

    name: str
    _registry: Any

    @property
    def _agent_manifests(self) -> dict[str, AgentManifest]:
        """Read-write here: an entry is dropped when its agent is deleted."""
        ...

    @property
    def _topic_registry(self) -> dict[str, list[AgentManifest]]:
        """Read-write here: the deleted agent stops claiming its topics."""
        ...

    _conversation_history: list[dict[str, Any]]

    def persist(self, key: str, value: Any) -> None:
        """Remember ``value`` under ``key``, across restarts."""
        ...

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    def _remove_from_spawn_registry(
        self, name: str, node: str | None = ..., *, actor_id: str | None = ...
    ) -> None: ...

    def _node_running_agent(self, name: str) -> str: ...

    def _node_last_listing(self, name: str) -> str: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = ..., remove_name: str | None = ...
    ) -> None: ...


class StopStartHost(Protocol):
    """What stopping an agent on a node, and starting it again, needs from the actor.

    The spawn registry, where a stop is remembered; the node's desired state and
    its control topics, which carry it out; and the spawn a start is.
    """

    name: str

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    def _keep_stopped(self, actor_id: str, stopped: bool) -> None:
        """Remember the agent as stopped, or as one that should run again."""
        ...

    def _online_node_names(self) -> list[str]: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = ..., remove_name: str | None = ...
    ) -> None: ...

    async def _spawn_remote(
        self,
        config: dict[str, Any],
        node: str,
        save: bool,
        *,
        restoring: bool = ...,
        kept: bool = ...,
    ) -> bool: ...


class CodeVersionsHost(Protocol):
    """What keeping each agent's program versions, and deploying one, needs from the actor.

    The histories are kept in the actor's own persistence, beside the spawn
    registry whose entries they describe. A deploy rewrites one entry and puts
    its program in place: a spawn that replaces the agent here, or one sent to
    its node, followed by that node's desired state.
    """

    name: str
    #: The agents running in this process: one of them is swapped onto a version in place.
    _registry: Any

    def persist(self, key: str, value: Any) -> None:
        """Keep ``value`` under ``key`` in the actor's own state."""
        ...

    def recall(self, key: str, default: Any = ...) -> Any:
        """What the actor's own state keeps under ``key``."""
        ...

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    def _save_to_spawn_registry(self, config: dict[str, Any]) -> None: ...

    def _online_node_names(self) -> list[str]: ...

    async def _spawn_from_config(
        self, config: dict[str, Any], save: bool = ..., *, from_registry: bool = ...
    ) -> Any: ...

    async def _spawn_remote(
        self,
        config: dict[str, Any],
        node: str,
        save: bool,
        *,
        restoring: bool = ...,
        kept: bool = ...,
    ) -> bool: ...

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = ..., remove_name: str | None = ...
    ) -> None: ...


class CodeRefreshHost(ListenerHost, Protocol):
    """What filing a node's repaired program needs from the actor.

    Narrow on purpose. This writes one field of one registry entry and asks one
    question over the broker, so it reaches the registry, the connection, and
    nothing else — the reach is the trust boundary, and it is worth being able
    to read it in four lines.
    """

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    def _save_to_spawn_registry(self, config: dict[str, Any]) -> None: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...


class SwapHost(ListenerHost, Protocol):
    """What reloading the agents that follow a moved pointer needs from the actor.

    It reads the registry to find them, writes the one entry it re-pins, finds
    an agent running here to swap it, republishes a node's desired state and
    sends that node its command; ``actor_id`` is for the feed.
    """

    actor_id: str
    _registry: Any

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    def _save_to_spawn_registry(self, config: dict[str, Any]) -> None: ...

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = ..., remove_name: str | None = ...
    ) -> None: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...


class ArtifactHost(ListenerHost, Protocol):
    """What sending nodes their agents' artifacts needs from the actor.

    It reads where agents are placed -- the registry and the migrations in
    flight -- to decide what a node may have, and publishes; it changes nothing.
    ``actor_id`` is for the feed, where a pointer's move is one line of main's.
    """

    actor_id: str
    migration: Migration

    def _get_spawn_registry(self) -> SpawnRegistry: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...


class NodeReaders(Protocol):
    """The live node view a migration consults.

    Named separately from the host because it is a different object: the node
    collaborator, not the actor. A migration asks it three things — whether the
    destination is up, which node currently runs an agent, and which library
    agents a node can build — answered from the heartbeat table and the
    manifests it owns.
    """

    known: dict[str, dict[str, Any]]

    def running_agent(self, name: str) -> str:
        """The online node running ``name``, or an empty string when none claims it."""
        ...

    def targets_of(self, node_name: str) -> list[str]:
        """The library agents ``node_name`` says it can build, by import path."""
        ...

    def takes_bundles(self, node_name: str) -> bool:
        """Whether ``node_name`` builds a library agent from code sent with its spawn."""
        ...

    def why_no_words(self, node_name: str) -> str | None:
        """Why a person's answer in words cannot go to ``node_name`` now; None when it can."""
        ...


class MigrationHost(NodeHost, Protocol):
    """What moving an agent between machines needs.

    ``spawns`` is the spawn service, for pinning an agent's models before it
    is stopped, exactly as the spawn that follows will.

    Extends `NodeHost` because a migration reads the same spawn registry and
    reports through the same notifications, and adds the machinery for putting
    an agent somewhere: spawning it here or there, and rewriting what each side
    believes it should be running.

    The four node readers are listed rather than reached through the node
    collaborator. Migration is held by that collaborator, so calling back into
    it would make the two mutually dependent for the sake of four questions the
    owning actor can already answer.
    """

    spawns: Any

    @property
    def _agent_manifests(self) -> dict[str, AgentManifest]:
        """Read-only here: the actor owns this and hands it out."""
        ...

    def _node_is_online(self, node_name: str) -> bool: ...

    def _node_version_mismatch(self, node_name: str) -> str | None: ...

    def _node_refuses_tasks(self, node_name: str) -> str | None: ...

    def _online_node_names(self) -> list[str]: ...

    # The migrations in flight are written down, so a restart does not drop the
    # token and leave both the ack and the rollback with nothing to match.
    def recall(self, key: str) -> Any:
        """What the agent remembers under ``key``, or None."""
        ...

    def persist(self, key: str, value: Any) -> None:
        """Remember ``value`` under ``key``, across restarts."""
        ...

    def _save_to_spawn_registry(self, config: dict[str, Any]) -> None: ...

    def _inject_llm_bridge_code(self, config: dict[str, Any]) -> dict[str, Any]: ...

    def _restore_earned_trust(self, agent_name: str, local_cfg: dict[str, Any]) -> bool: ...

    async def _purge_local_agent_persistence(self, actor: Any, name: str) -> None: ...

    async def _spawn_remote(
        self, config: dict[str, Any], node: str, save: bool, *, restoring: bool = False
    ) -> bool: ...

    async def _spawn_from_config(
        self, config: dict[str, Any], save: bool = ..., *, from_registry: bool = ...
    ) -> Any: ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = ..., qos: int = ...
    ) -> None: ...


class RoutingHost(LLMHost, Protocol):
    """What `RoutingMixin` needs: the LLM surface, in-flight task futures, and
    which integrations' intents to offer and accept.
    """

    _result_futures: dict[str, asyncio.Future[Any]]
    _prompt_fragments: tuple[PromptFragment, ...]


class MemoryHost(LLMHost, Protocol):
    """What `MemoryMixin` needs: the LLM host, and which integrations the
    system prompt and fact extraction speak of.
    """

    _prompt_fragments: tuple[PromptFragment, ...]

    @property
    def _agent_manifests(self) -> dict[str, AgentManifest]:
        """Read-only here: the catalogue's recipes are listed in the prompt from it."""
        ...


class PlanningHost(ActorHost, Protocol):
    """What `PlanningMixin` needs — and it is the widest of the four.

    Two things fall out of this list and neither is incidental:

    - **`get_user_facts` comes from `MemoryMixin`**, not from any base. Planning
      depends on a sibling mixin, so the two cannot be composed independently.
      That coupling was real, undocumented, and only discoverable by running it.
    - **The last four are `MainActor`'s own methods.** This mixin is not merely
      "an LLMAgent host" as its docstring says; it requires `MainActor`
      specifically, which is why it cannot be reused elsewhere as written.
    """

    llm: LLMProvider | None
    _result_futures: dict[str, asyncio.Future[Any]]
    _conversation_history: list[dict[str, Any]]
    #: Handed to every planner main spawns, so it plans for the same integrations.
    _prompt_fragments: tuple[PromptFragment, ...]

    def get_user_facts(self) -> dict[str, Any]:
        """The facts main keeps about the user, by key."""
        ...

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None: ...

    def _remove_from_spawn_registry(
        self, name: str, node: str | None = ..., *, actor_id: str | None = ...
    ) -> None: ...

    async def _clear_agent_manifest(self, name: str, actor_id: str | None = None) -> None: ...

    def _record_agent_deletion(self, name: str, reason: str = "user request") -> None: ...
