# SPDX-License-Identifier: Apache-2.0
"""Agent lifecycle: retained-state purges and deletion.

Deleting an agent has to clear every place its state lingers — retained MQTT
topics, a node's desired-state, the spawn registry — or the monitor resurrects
it from stale broker messages on the next heartbeat.
"""

import asyncio
import json
import logging
import time
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any

from ..agents.lookup import find_main_actor
from ..agents.main.spawn_registry import SpawnRegistry, placed_on
from ..core.node_signing import signed_publish_kwargs
from ..core.topics import RETAINED_AGENT_LEAVES, agent_topic, node_topic
from . import events, runtime

logger: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Dispatched:
    """How a lifecycle command went: the way it took, and what to tell whoever asked.

    ``route`` is ``"local"`` for an actor driven in this process, ``"node"`` for
    one main asked its node about, ``"broker"`` for one reached on its own
    commands topic, ``"refused"`` when it was declined, and ``""`` when it could
    not be delivered at all. ``detail`` says why, where there is more to say
    than the route.
    """

    route: str
    detail: str = ""

    @property
    def done(self) -> bool:
        """Whether the command was carried out, or sent to where it is."""
        return self.route not in ("", "refused")


def _on_node(main_actor: Any, agent_id: str) -> tuple[str, str] | None:
    """The name and node of the agent ``agent_id``, when it runs on a node; else None.

    From main's spawn registry by the agent's id, which says which agent of a
    name is meant; for one main did not spawn, from what its heartbeats report.
    """
    entry = main_actor._get_spawn_registry().by_id(agent_id) if main_actor is not None else None
    if entry is not None:
        node = placed_on(entry)
        return (str(entry["name"]), node) if node else None
    record = runtime.state["agents"].get(agent_id) or {}
    node = placed_on({"node": str(record.get("node") or "").strip()})
    name = str(record.get("name") or "")
    return (name, node) if node and name else None


async def _through_main(
    main_actor: Any, agent_id: str, name: str, node: str, command: str
) -> Dispatched:
    """Ask main to stop or start ``name`` on ``node``, which is how an agent there is reached."""
    if main_actor is None:
        return Dispatched(
            "",
            f"'{name}' runs on node '{node}', where it is stopped and started through main, "
            "and main is not running in this process.",
        )
    ask = main_actor.stop_agent_on_node if command == "stop" else main_actor.start_agent_on_node
    outcome = await ask(name, node, agent_id)
    return Dispatched("node" if outcome.sent else "refused", outcome.message)


async def dispatch_command(agent_id: str, command: str, sender: str) -> Dispatched:
    """Run a lifecycle command against an agent, and say how it went.

    An actor in this process is driven directly. One on a node is stopped and
    started by main, which asks the node and remembers the stop: the agent's own
    commands topic is not a way to it, since a node's agents do not listen
    there. Any other agent, one that connects to the broker for itself from
    another process, is sent the command on that topic.
    """
    actor = None
    main_actor = None
    if runtime.registry is not None:
        actor = runtime.registry.get(agent_id) or runtime.registry.find_by_name(agent_id)
        main_actor = find_main_actor(runtime.registry)

    if actor is not None:
        # apply_command, not stop() directly: it releases the actor from
        # supervision first, without which the watchdog restarts it ~35s later.
        return Dispatched("local" if await actor.apply_command(command) else "refused")

    placed = _on_node(main_actor, agent_id)
    if placed is not None and command in ("stop", "start"):
        return await _through_main(main_actor, agent_id, *placed, command)

    if runtime.mqtt_client_ref is None:
        logger.warning("[cmd] %s is not local and no broker is available", agent_id[:8])
        return Dispatched("")
    try:
        await runtime.mqtt_client_ref.publish(
            agent_topic(agent_id, "commands"),
            json.dumps({"command": command, "sender": sender, "timestamp": time.time()}),
            # This is the monitor's own client, which applies none of
            # MQTTPublisher's topic classification, so the QoS has to be said
            # here. A dropped stop leaves the agent running while the dashboard
            # reports it stopped.
            qos=1,
        )
    except Exception as exc:
        logger.warning("[cmd] publish to %s failed: %s", agent_id[:8], exc)
        return Dispatched("")
    return Dispatched("broker")


#: What the dashboard should show once a command has been accepted. `start`
#: ends up running, which is the fallback.
_REPORTED_STATE = {"stop": "stopped"}


async def run_command(agent_id: str, command: str, sender: str) -> Dispatched:
    """Run a lifecycle command *and* tell everyone watching. Returns how it went.

    The bookkeeping around a command used to live only in the WebSocket handler,
    so a command given over REST executed and then said nothing: no feed entry,
    no patch to open dashboards, and — the one that bites — no update to the
    state the API itself reports. With the broker up the agent republishes its
    own status a second or two later and the gap closes by itself; with the
    broker down nothing ever closes it, so `POST /actors/x/stop` answered 200
    and `GET /actors` went on reporting that agent as running indefinitely.

    Both callers go through here now, which is what makes REST and the dashboard
    the same path rather than two that agree only while the broker is up.

    Nothing is recorded when the command was not delivered or was refused:
    reflecting a state the actor never entered is how a browser ends up showing
    an agent as stopped that is still running, with nothing to correct it.
    """
    # Local import: `ws` imports this module, so importing it at module scope is
    # a genuine circular import.
    from .ws import broadcast

    routed = await dispatch_command(agent_id, command, sender)
    if not routed.done:
        return routed

    events.add_log(
        {"type": "command", "agent_id": agent_id, "command": command, "timestamp": time.time()}
    )
    # An absent entry is not an error: the command already succeeded, and the
    # next heartbeat creates the entry. `.get` without a default on purpose —
    # `.get(id, {})` would hand back a throwaway dict and the write below would
    # silently do nothing.
    entry = runtime.state["agents"].get(agent_id)
    if entry is not None:
        entry["state"] = _REPORTED_STATE.get(command, "running")
    await broadcast({"type": "patch", "state": events.snapshot()})
    return routed


#: Work started here and not waited for, held until it ends. The event loop
#: keeps only a weak reference to a task, so one nobody holds can be collected
#: part-way through.
_background: set["asyncio.Task[None]"] = set()


def _in_background(work: Coroutine[Any, Any, None]) -> "asyncio.Task[None]":
    """Run ``work`` without waiting for it, keeping hold of it and reporting a failure."""
    task = asyncio.create_task(work)
    _background.add(task)
    task.add_done_callback(_finished)
    return task


def _finished(task: "asyncio.Task[None]") -> None:
    _background.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("[lifecycle] Background work failed", exc_info=task.exception())


async def purge_agent_retained(agent_id: str) -> None:
    """Clear retained MQTT messages for a deleted agent so the broker stops
    re-delivering them after a monitor reconnect or a fresh subscribe.

    Without this, every reconnect re-fires the agent's retained status /
    heartbeat / metrics, each of which would otherwise crash parse_topic
    with KeyError on an entry that update_agent now refuses to recreate.
    """
    if not runtime.mqtt_client_ref:
        return
    for metric in RETAINED_AGENT_LEAVES:
        topic = agent_topic(agent_id, metric)
        try:
            # QoS 1: a lost purge leaves a stale retained message behind, and a
            # stale retained spawn brings the agent back on the node's next
            # reconcile. One-shot, admin-rate, and exactly what QoS 1 is for.
            await runtime.mqtt_client_ref.publish(topic, b"", retain=True, qos=1)
        except Exception as e:
            logger.debug("[purge] Failed to clear retained %s: %s", topic, e)


async def purge_node_desired_state(node: str) -> None:
    """Clear the retained nodes/{node}/desired_state message.

    The remote runner subscribes to this topic and, on reconnect/reboot,
    reconciles it by spawning any listed agent that isn't already running.
    If a reset doesn't clear it, the runner re-spawns the just-deleted agents.
    """
    if not runtime.mqtt_client_ref or not node:
        return
    topic = node_topic(node, "desired_state")
    try:
        await runtime.mqtt_client_ref.publish(topic, b"", retain=True, qos=1)
    except Exception as e:
        logger.debug("[purge] Failed to clear retained %s: %s", topic, e)


def _withdrawn_on_offline_nodes(
    main_actor: Any, entries: list[dict[str, Any]]
) -> list[tuple[str, str]]:
    """(agent, node) for each of the withdrawn ``entries`` whose node is not online right now."""
    withdrawn: list[tuple[str, str]] = []
    for cfg in entries:
        node = placed_on(cfg)
        if node and not main_actor.nodes.is_online(node):
            withdrawn.append((cfg["name"], node))
    return withdrawn


async def purge_spawn_reconcile(agent: str | None = None, actor_id: str | None = None) -> None:
    """Tear down the agent-respawn state behind a spawn-registry clear.

    Shared by the "spawns" and "all" reset scopes so both behave identically:
      1. clear the kv-backed registry through the live main actor — an uncached
         recall of the registry then returns empty and a later checkpoint
         can't rewrite the cleared set back to disk; and
      2. fix the retained nodes/{node}/desired_state so a reconnecting runner
         can't reconcile cleared agents back.

    For a global clear (agent is None) every affected node's desired_state is
    blanked. For a single-agent clear it is REPUBLISHED from the reduced registry
    so sibling agents still on that node survive. ``actor_id`` says which of the
    agents called ``agent`` it is, where the name is in more than one place.

    Must run BEFORE reset_spawns()/reset_all() wipe the kv on disk — it reads the
    registry to learn which nodes are affected.
    """
    main_actor = find_main_actor(runtime.registry)
    reg = main_actor._get_spawn_registry() if main_actor is not None else SpawnRegistry()
    withdrawn = reg.named(agent) if agent else list(reg)
    if actor_id:
        withdrawn = [cfg for cfg in withdrawn if cfg["actor_id"] == actor_id]

    # Affected nodes: live heartbeats ∪ registry (covers offline nodes).
    node_names: set[str] = set(runtime.state["nodes"].keys())
    node_names |= {n for cfg in withdrawn if (n := placed_on(cfg))}

    # Clear the live registry through the actor's own persistence.
    if main_actor is not None:
        if agent:
            for cfg in withdrawn:
                main_actor._remove_from_spawn_registry(agent, actor_id=cfg["actor_id"])
        else:
            main_actor._clear_spawn_registry()

    if agent and main_actor is not None:
        # Republish from the reduced registry so siblings on the node survive.
        await asyncio.gather(
            *[main_actor._update_node_desired_state(n) for n in node_names],
            return_exceptions=True,
        )
    else:
        await asyncio.gather(
            *[purge_node_desired_state(n) for n in node_names],
            return_exceptions=True,
        )

    # A spawn published to a node that is away waits in its broker session and is
    # delivered on its return, whatever the desired state says by then. A stop
    # published after it waits behind it and undoes it, so each withdrawn agent on
    # an offline node gets one. Online nodes are left alone: nothing is queued for
    # them, and this reset does not stop the agents it forgets anywhere else.
    if main_actor is not None:
        await asyncio.gather(
            *[
                main_actor._mqtt_publish(node_topic(node, "stop"), {"name": name}, qos=1)
                for name, node in _withdrawn_on_offline_nodes(main_actor, withdrawn)
            ],
            return_exceptions=True,
        )


def _node_of(main_actor: Any, agent_id: str, reported: str) -> str | None:
    """Which agent of its name ``agent_id`` is, as `delete_spawned_agent` takes it.

    The node main's spawn registry keeps it on, "" for main; for an agent the
    registry does not keep, the node its heartbeats report, or None.
    """
    entry = main_actor._get_spawn_registry().by_id(agent_id)
    if entry is not None:
        return placed_on(entry)
    return reported or None


#: What `delete_agent` answers for an actor that may not be deleted.
REFUSED_PROTECTED = "refused-protected"


async def delete_agent(agent_id: str) -> str:
    """Delete an agent properly regardless of whether it lives locally on this
    process or on a remote node. Returns a short status string for logs.

    Strategy:
      1. Mark the actor_id deleted and pop the dashboard entry.
      2. Try to route through main.delete_spawned_agent(name) — it owns the
         spawn registry, knows the agent's node, updates desired_state, sends
         the right MQTT stop signal, and clears the manifest. This is the
         canonical path; it handles local + remote uniformly.
      3. Fall back to direct MQTT if the registry isn't available (the monitor
         is running in a separate process / MQTT-only mode):
           - Remote → publish to nodes/<node>/stop using the node we captured
             from heartbeats.
           - Local → publish to agents/<id>/commands {"command": "stop"}.
      4. Clear retained messages so old heartbeats don't come back on reconnect.
    """
    record = runtime.state["agents"].get(agent_id) or {}
    # An agent of this process is listed from the moment it is registered, and
    # has no record here until its first heartbeat: its name is then the live
    # actor's. Main finds an agent by name, so the id in its place deletes
    # nothing and withdraws the manifest of an agent that goes on running.
    here = runtime.registry.get(agent_id) if runtime.registry else None
    name = record.get("name") or (here.name if here is not None else agent_id)
    node = (record.get("node") or "").strip()

    # The check reads the live actor rather than `record`, because the dashboard
    # entry is built from heartbeats and a remote agent can claim whatever it
    # likes.
    actor = here or (runtime.registry.find_by_name(name) if runtime.registry else None)
    # One waiting to be restarted has no actor to ask; its supervisor knows.
    supervisor = getattr(runtime.registry, "_supervisor_ref", None)
    waiting = actor is None and supervisor is not None and supervisor.is_protected(name)
    if waiting or (actor is not None and getattr(actor, "protected", False)):
        logger.warning("[lifecycle] Refusing to delete protected actor '%s'.", name)
        return REFUSED_PROTECTED

    runtime.mark_deleted(agent_id)
    runtime.state["agents"].pop(agent_id, None)

    routed = "unknown"

    if runtime.registry is not None:
        # In-process: delegate to main, which owns the spawn registry and
        # knows exactly how to clean up both local and remote agents.
        main_actor = find_main_actor(runtime.registry)
        if main_actor is not None:
            try:
                await main_actor.delete_spawned_agent(name, _node_of(main_actor, agent_id, node))
                routed = f"via main.delete_spawned_agent({name!r})"
            except Exception as e:
                logger.warning(
                    "[delete] main.delete_spawned_agent(%r) failed: %s; "
                    "falling back to direct MQTT",
                    name,
                    e,
                )
                routed = "main path failed"

        # If main wasn't reachable or the call failed, also try to stop a
        # purely local actor through the registry directly. Useful for agents
        # that exist in the registry but aren't in main's spawn registry yet
        # (race window during startup).
        if routed.startswith("via main") is False:
            actor = runtime.registry.get(agent_id) or runtime.registry.find_by_name(name)
            # apply_command rather than stop(): a raw stop leaves the actor
            # supervised, so the heartbeat watchdog restarts the agent that was
            # just deleted. It also enforces `protected` itself, so this path no
            # longer keeps its own copy of that rule. Awaited, because a delete
            # that quietly failed is what this whole path exists to avoid.
            if actor is not None and await actor.apply_command("delete"):
                routed = "via local registry"

    if routed in ("unknown", "main path failed") and runtime.mqtt_client_ref:
        # MQTT-only mode (or main unavailable). Route by node if we have one.
        if node:
            try:
                # Signed as main signs it: this is the path taken when main is
                # not there to publish it.
                stop_payload = json.dumps({"name": name})
                await runtime.mqtt_client_ref.publish(
                    node_topic(node, "stop"),
                    stop_payload,
                    qos=1,
                    **signed_publish_kwargs(node_topic(node, "stop"), stop_payload),
                )
                routed = f"via {node_topic(node, 'stop')}"
            except Exception as e:
                logger.warning("[delete] %s publish failed: %s", node_topic(node, "stop"), e)
        else:
            try:
                await runtime.mqtt_client_ref.publish(
                    agent_topic(agent_id, "commands"),
                    json.dumps({"command": "stop", "sender": "monitor", "timestamp": time.time()}),
                    qos=1,
                )
                routed = f"via {agent_topic(agent_id, 'commands')}"
            except Exception as e:
                logger.warning("[delete] commands publish failed: %s", e)

    # Always purge retained — even when main handled the delete, we want the
    # dashboard's view to clear immediately rather than wait for tombstones.
    # Not waited for: each clear is acknowledged by the broker, and whoever asked
    # for the delete should not wait on ten acknowledgements for its answer.
    _in_background(purge_agent_retained(agent_id))

    logger.info("[delete] %r (id=%s, node=%s) %s", name, agent_id[:8], node or "local", routed)
    return routed
