# SPDX-License-Identifier: Apache-2.0
"""Deleting an agent, and everything that has to go with it.

Delete is not a stronger stop. A stop keeps the agent's state so it can resume;
delete removes every trace, so a later spawn under the same name starts clean
rather than inheriting a stranger's memory.

Three routes. A remote agent's own node does the work, told over MQTT with a
flag that distinguishes deletion from a stop. A local one is unregistered,
stopped and purged here. An agent in neither place still has its broker side
cleared, because a retained message outlives whatever published it.

Order matters inside each route: the node is found before the registry entry is
removed, and the actor id is derived before the actor is gone. Otherwise a
remote agent takes the local branch and keeps running, or its retained topics
can no longer be addressed.

The broker is cleared from every side at once — main here, the runner on the
node, and the monitor. That is deliberate duplication, so a delete still
completes when one of them is offline.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ...core.actor import derive_actor_id
from ...core.persistence import PersistenceAPI
from ...core.topics import RETAINED_AGENT_LEAVES, agent_topic, node_topic
from .addresses import registered_agent
from .manifests import is_agent
from .spawn_registry import placed_on

if TYPE_CHECKING:
    from .hosts import LifecycleHost

logger: logging.Logger = logging.getLogger(__name__)


class ProtectedAgentError(ValueError):
    """A delete of an agent that may not be deleted."""

    def __init__(self, name: str) -> None:
        super().__init__(f"'{name}' is protected and cannot be deleted")


#: How the two halves of the note that a rule was deleted begin.
RULE_NOTE_OPENINGS = ("[SYSTEM] The rule '", "Acknowledged — the rule '")

#: How the notes main adds to the conversation begin, and their acknowledgements.
_NOTE_OPENINGS = ("[SYSTEM]", "Acknowledged —")


def _notes_at_the_end(history: list[dict[str, Any]]) -> Iterator[str]:
    """The notes the conversation ends with, newest first, up to the last thing anybody said.

    A removal several paths notice is noted again in the same breath. Once
    somebody has spoken since, the same name removed is another removal.
    """
    for entry in reversed(history):
        content = str(entry.get("content") or "")
        if not content.startswith(_NOTE_OPENINGS):
            return
        yield content


def without_rule_notes(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conversation without the notes that a rule was deleted."""
    return [e for e in history if not str(e.get("content") or "").startswith(RULE_NOTE_OPENINGS)]


#: Agents main never deletes, whoever asks.
#:
#: Housekeeping the system needs to keep working: without the catalogue or the
#: installer, a running system can no longer spawn or deploy anything, and the
#: request to remove one arrives as ordinary model output.
PROTECTED_AGENTS = frozenset(
    {
        "main",
        "monitor",
        "installer",
        "home-assistant-agent",
        "anomaly-detector",
        "code-agent",
        "catalog",
    }
)


#: What a withdrawal comes to: it stands, it is refused, it waits on a node's
#: next heartbeat, or it is that of an agent kept stopped on its node, which
#: goes quiet and is not gone.
STANDS, REFUSED, HELD, KEPT = "stands", "refused", "held", "kept"

#: Told the id of every agent whose withdrawal stands, once it does.
WithdrawalWatcher = Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class WithdrawalDecision:
    """Whether a withdrawal stands, and what main's records say of the agent it is for.

    ``name`` and ``node`` are the spawn registry's, when it keeps the agent;
    ``spawned`` says whether it does, and with it whether a standing withdrawal
    has a registry entry to remove.
    """

    verdict: str
    name: str = ""
    node: str = ""
    spawned: bool = False


class LifecycleService:
    """Removes an agent and every trace it left behind."""

    def __init__(self, host: LifecycleHost) -> None:
        self.host = host
        #: Set while a reset is clearing state. A reset withdraws the manifest of
        #: every agent it wipes, and each of those withdrawals would otherwise be
        #: read as that agent removing itself — recording a deletion note for a
        #: removal the reset is already performing. Only the window matters: once
        #: the reset has emptied the spawn registry, a late tombstone finds
        #: nothing to remove and stops there by itself.
        self._withdrawals_suppressed = False
        #: (agent name, its node) -> its actor id, for a withdrawal that node's
        #: last heartbeat contradicts, until its next one decides it.
        self._held: dict[tuple[str, str], str] = {}
        #: Told of every withdrawal that stands, by whichever path it comes to:
        #: at once, or when a node's heartbeat settles it. The dashboard is one.
        self.watchers: list[WithdrawalWatcher] = []

    @contextmanager
    def withdrawals_suppressed(self) -> Iterator[None]:
        """Ignore manifest withdrawals for the duration — see the flag above."""
        self._withdrawals_suppressed = True
        try:
            yield
        finally:
            self._withdrawals_suppressed = False

    def _record_agent_deletion(self, name: str, reason: str = "user request") -> None:
        """Inject a system-style note into conversation history that an agent was
        deleted. This is critical because the LLM otherwise sees its own earlier
        turn ("Spawned 'chat-agent'") and assumes the agent still exists when
        the user later asks to spawn one with the same name.

        Strengthens the running-agents system prompt block with explicit textual
        evidence inside the message stream — which models weight more heavily
        than system-prompt assertions.
        """
        marker = f"[SYSTEM] Agent '{name}' was deleted"
        # One note per removal, not per path that notices it. Several paths
        # remove the same agent — the delete route, removing its node, and
        # main reacting to the manifest withdrawal either publishes — and each appends its own pair into
        # history that is persisted and prompted with, so duplicates last.
        #
        # Only the notes at the end: an agent deleted, spawned again and
        # deleted again must be recorded both times, and the second removal is
        # the one the model most needs told. A duplicate arrives in the same
        # breath as the original, with nothing else appended in between.
        if any(
            note.startswith(marker) for note in _notes_at_the_end(self.host._conversation_history)
        ):
            return
        try:
            note = (
                f"{marker} ({reason}). "
                f"It is no longer running. If the user asks to spawn an agent "
                f"with this name again, treat it as a fresh spawn — do NOT claim "
                f"it already exists."
            )
            self.host._conversation_history.append({"role": "user", "content": note})
            self.host._conversation_history.append(
                {
                    "role": "assistant",
                    "content": f"Acknowledged — '{name}' has been removed from my view.",
                }
            )
            self.host.persist("conversation_history", self.host._conversation_history)
            logger.info("[%s] Recorded deletion note for %r in history", self.host.name, name)
        except Exception as e:
            logger.warning("[%s] Failed to record deletion note: %s", self.host.name, e)

    async def agent_withdrew(self, actor_id: str, name: str = "") -> bool:
        """Finish removing an agent that took its own manifest back.

        The withdrawal is the one removal signal every ending publishes — an
        agent that ends itself, a delete, its node removed — and it
        arrives whether the agent ran here or on a node, which an in-process
        call could never cover. What is left after the manifest tables are
        cleared is the spawn registry and, for an agent that lived on a node,
        the desired state that node reconciles against.

        Idempotent by construction: dropping a name the registry does not hold
        is a no-op, and the deletion note is recorded once. So the delete path
        publishing a withdrawal and this reacting to it settle on the same
        result as either alone.

        Returns whether the withdrawal stands, and with it whether the agent's
        manifest is to be forgotten. Any node may publish one, and it carries
        nothing that says who did, so it is weighed against where the agent
        runs (`withdrawal_decision`): one for an agent running here is refused,
        since an agent leaves main's registry before it withdraws, and the
        manifest the empty payload took off the broker is put back; one for an
        agent its node's latest heartbeat still lists -- recent or not, while
        main still knows that node -- is held for that node's next heartbeat,
        or for the node being removed, which removes its agents anyway
        (`settle_withdrawals`). Each that stands, now or then, is told to the
        `watchers`.
        """
        decision = self.withdrawal_decision(actor_id, name)
        if decision.verdict == REFUSED:
            logger.warning(
                "[%s] Ignored a withdrawal of %r, which is running here.",
                self.host.name,
                decision.name or actor_id[:8],
            )
            await self._restore_manifest(actor_id)
            return False
        if decision.verdict == HELD:
            self._held[(decision.name, decision.node)] = actor_id
            logger.info(
                "[%s] A withdrawal of %r waits for %r's next heartbeat, which last listed it.",
                self.host.name,
                decision.name,
                decision.node,
            )
            return False
        if decision.verdict == KEPT:
            # Its manifest is forgotten, as that of any agent not running; its
            # entry stays and no watcher is told, so whatever shows the agent
            # goes on showing it, stopped, with a way to start it.
            logger.info(
                "[%s] %r withdrew its manifest: it is stopped on %r and kept.",
                self.host.name,
                decision.name,
                decision.node,
            )
            return True
        if decision.spawned and not self._withdrawals_suppressed:
            await self._withdraw(decision.name, decision.node)
        await self._tell_watchers(actor_id)
        return True

    def withdrawal_decision(self, actor_id: str, name: str = "") -> WithdrawalDecision:
        """What a withdrawal of the agent ``actor_id`` comes to, without acting on it.

        In order: a reset that is clearing state lets every withdrawal stand; an
        agent running in this process -- main itself and every supervised agent
        included, which the spawn registry does not keep -- is refused; one the
        spawn registry does not keep stands, as there is nothing of it to
        protect; one running here under the registry's name is refused; one
        kept stopped on its node is kept, whatever that node last listed, since
        stopping is what made it withdraw; one whose node's latest heartbeat
        still lists it is held; the rest stand.
        """
        if self._withdrawals_suppressed:
            return WithdrawalDecision(STANDS, name)
        live = self.host._registry
        if live is not None and live.get(actor_id) is not None:
            return WithdrawalDecision(REFUSED, name)
        registry = self.host._get_spawn_registry()
        # Every entry keeps its id, so the registry is asked whose it is: the
        # name alone may be kept in more than one place, and with no manifest
        # cached -- a withdrawal can arrive before this process ever saw what
        # it withdraws -- there is no name at all.
        config = registry.by_id(actor_id)
        if config is None and name:
            config = registry.only(name)
        if config is None:
            return WithdrawalDecision(STANDS, name)
        name = config["name"]
        node = placed_on(config)
        if not node and live is not None and live.find_by_name(name):
            return WithdrawalDecision(REFUSED, name, node, spawned=True)
        if node and registry.is_stopped(config["actor_id"]):
            return WithdrawalDecision(KEPT, name, node, spawned=True)
        if node and self.host._node_last_listing(name) == node:
            return WithdrawalDecision(HELD, name, node, spawned=True)
        return WithdrawalDecision(STANDS, name, node, spawned=True)

    async def _restore_manifest(self, actor_id: str) -> None:
        """Publish again the manifest of the agent ``actor_id`` running here, retained.

        A withdrawal is an empty retained payload, so even one refused has
        taken the broker's copy away; the agent puts back the one it last sent.
        """
        live = self.host._registry
        agent = live.get(actor_id) if live is not None else None
        manifest = getattr(agent, "_published_manifest", None)
        send: Any = getattr(agent, "_send_manifest", None)
        if isinstance(manifest, dict) and send is not None:
            try:
                await send(manifest)
            except Exception as exc:
                logger.warning(
                    "[%s] Could not put back %s's manifest: %s", self.host.name, actor_id[:8], exc
                )

    async def _tell_watchers(self, actor_id: str) -> None:
        """Tell every watcher that the withdrawal of ``actor_id`` stands.

        A watcher that fails is logged and the rest are still told: what shows
        an agent must not stop main removing it.
        """
        for watcher in list(self.watchers):
            try:
                await watcher(actor_id)
            except Exception:
                logger.exception(
                    "[%s] A withdrawal watcher failed on %s", self.host.name, actor_id[:8]
                )

    async def settle_withdrawals(self, node: str, running: set[str]) -> None:
        """Decide the withdrawals held for ``node``, now that it reports ``running``."""
        for (name, held_on), actor_id in list(self._held.items()):
            if held_on != node:
                continue
            self._held.pop((name, held_on))
            if name in running:
                logger.warning(
                    "[%s] Ignored a withdrawal of %r: %r still runs it.", self.host.name, name, node
                )
                continue
            await self._clear_agent_manifest(name, actor_id)
            registry = self.host._get_spawn_registry()
            entry = registry.at(name, node)
            if entry is not None and registry.is_stopped(entry["actor_id"]):
                # Stopped while its withdrawal waited: kept, and shown as it is.
                continue
            if entry is not None:
                await self._withdraw(name, node)
            await self._tell_watchers(actor_id)

    async def _withdraw(self, name: str, node: str) -> None:
        """Take a withdrawn agent out of the spawn registry and its node's desired state.

        One kept stopped is left where it is: an agent that was stopped is
        expected to go quiet, and its entry is what starts it again.
        """
        registry = self.host._get_spawn_registry()
        entry = registry.at(name, node)
        if entry is not None and registry.is_stopped(entry["actor_id"]):
            logger.info(
                "[%s] %r withdrew its manifest; it is stopped on %r and kept.",
                self.host.name,
                name,
                node,
            )
            return
        self.host._remove_from_spawn_registry(name, node)
        if node:
            await self.host._update_node_desired_state(node, remove_name=name)
        self._record_agent_deletion(name, reason="it withdrew its manifest")
        logger.info(
            "[%s] %r withdrew its manifest — removed from the spawn registry.", self.host.name, name
        )

    async def _clear_agent_manifest(self, name: str, actor_id: str | None = None) -> None:
        """Clear an agent's manifest from main's in-memory caches AND from the
        retained MQTT manifest topic. Without this, list_capabilities() will
        keep reporting the agent (with running=false but never disappearing),
        and on next restart it would be re-loaded from the retained message.

        Call this whenever an agent is stopped/deleted/replaced.
        """
        # The id first, so another agent of the same name keeps its manifest:
        # the given one, else the running agent's (best-effort: only while it is
        # still alive).
        if not actor_id and self.host._registry:
            target = self.host._registry.find_by_name(name)
            if target:
                actor_id = target.actor_id
        # Drop from in-memory caches immediately
        manifests = self.host._agent_manifests
        key = next(
            (k for k, m in manifests.items() if actor_id and m.get("actor_id") == actor_id), name
        )
        manifests.pop(key, None)
        for topic, entries in list(self.host._topic_registry.items()):
            self.host._topic_registry[topic] = [
                m for m in entries if not is_agent(m, name, actor_id)
            ]
            if not self.host._topic_registry[topic]:
                self.host._topic_registry.pop(topic, None)
        # Publish empty retained payload to clear the broker-side retained manifest.
        if actor_id:
            await self.host._mqtt_publish(agent_topic(actor_id, "manifest"), b"", retain=True)
            logger.debug("[%s] Cleared retained manifest for %r", self.host.name, name)

    async def _purge_agent_retained_topics(self, actor_id: str | None) -> None:
        """Publish empty retained payloads on every per-agent MQTT topic so the
        broker stops re-delivering them on later reconnects.

        Mirrors the same purge done by the remote runner on delete and by the
        monitor process — running it from all three sides is intentional, so
        deletion succeeds even when one side is offline.
        """
        if not actor_id:
            return
        for metric in RETAINED_AGENT_LEAVES:
            try:
                await self.host._mqtt_publish(agent_topic(actor_id, metric), b"", retain=True)
            except Exception as e:
                logger.debug(
                    "[%s] Failed to clear retained agents/%s/%s: %s",
                    self.host.name,
                    actor_id,
                    metric,
                    e,
                )

    async def _purge_local_agent_persistence(
        self,
        actor: Any,
        name: str,
    ) -> None:
        """For a local actor: hard-delete its persisted state across all
        backends (SQLite kv_store rows, in-memory ephemeral keys, pickle file).

        Uses the actor's own PersistenceAPI when available so the right
        databases are touched. Falls back to a best-effort filesystem cleanup
        if the new API isn't wired up (legacy pickle-only mode).
        """
        # Preferred path: actor has the unified PersistenceAPI.
        api = getattr(actor, "_persistence_api", None) or getattr(actor, "_persistence", None)
        if api is not None and hasattr(api, "purge"):
            try:
                api.purge()
            except Exception as e:
                logger.warning(
                    "[%s] PersistenceAPI.purge() failed for %r: %s — falling back to filesystem cleanup",
                    self.host.name,
                    name,
                    e,
                )
            else:
                return

        # Legacy fallback: nuke the agent's pickle directory directly.
        pdir = getattr(actor, "_persistence_dir", None)
        if pdir is not None:
            try:
                pdir_path = str(pdir)
                shutil.rmtree(pdir_path, ignore_errors=True)
                logger.info(
                    "[%s] Removed local persistence dir for %r: %s", self.host.name, name, pdir_path
                )
            except Exception as e:
                logger.warning(
                    "[%s] Could not remove persistence dir for %r: %s", self.host.name, name, e
                )

    def _purge_stored_state(self, name: str) -> None:
        """Delete what an agent with no actor to ask has stored, from main's own stores."""
        api = getattr(self.host, "_persistence_api", None)
        if api is None:
            return
        try:
            PersistenceAPI(api.db, api.pickle, name).purge()
        except Exception as e:
            logger.warning("[%s] Could not purge the state of %r: %s", self.host.name, name, e)

    def _doomed(self, name: str, node: str | None) -> tuple[dict[str, Any] | None, str, str]:
        """The agent a delete of ``name`` (``node``) acts on: its entry, its node, and its id.

        Found before anything is torn down. The node first: with no registry
        record of the agent (e.g. already removed), the live heartbeats, or a
        remote agent would take the local-only path and keep running on its
        node. Then the id, so its retained topics can be purged once it is
        gone: the running agent's, then the one its entry keeps, then -- for
        an agent main never spawned -- the one derived from its name. An agent
        of the name here is another agent when this one is on a node.
        """
        reg = self.host._get_spawn_registry()
        entry = reg.only(name) if node is None else reg.at(name, node)
        if entry is not None:
            node = placed_on(entry)
        elif node is None:
            node = self.host._node_running_agent(name)
        here = self.host._registry.find_by_name(name) if self.host._registry and not node else None
        actor_id = (
            (here.actor_id if here else None)
            or (entry or {}).get("actor_id")
            or derive_actor_id(name)
        )
        return entry, node, actor_id

    def _refuse_protected(self, name: str) -> None:
        """Raise if main's own agent ``name`` may not be deleted, running or not."""
        registry = self.host._registry
        if not registry:
            return
        live = registry.find_by_name(name)
        # One waiting to be restarted has no actor to ask; its supervisor knows.
        supervisor = getattr(registry, "_supervisor_ref", None)
        if getattr(live, "protected", False) or (
            supervisor is not None and supervisor.is_protected(name)
        ):
            raise ProtectedAgentError(name)

    async def delete_spawned_agent(
        self, name: str, node: str | None = None, *, reason: str = ""
    ) -> None:
        """Permanently delete an agent.

        Unlike a stop (which preserves state so the agent can resume later),
        delete removes EVERY trace so a future spawn with the same name
        starts truly clean:

          - Spawn registry entry removed (so no auto-respawn on restart).
          - For remote agents: the `nodes/<node>/stop` message carries
            ``delete=True`` so the runner unlinks <name>_state.json on disk
            and purges this agent's retained MQTT topics from the broker.
          - For local agents: the underlying PersistenceAPI.purge() wipes
            SQLite kv_store rows, in-memory ephemeral keys, and the agent's
            state.pkl directory.
          - Either way, main also publishes empty retained payloads on the
            per-agent MQTT topics as a defensive second pass — if the runner
            is offline or main is acting alone, the broker is still cleared.

        ``node`` says which agent of the name, "" for main's own; None for the
        only one main keeps, or else wherever the heartbeats say it runs.
        ``reason`` is what the conversation's note gives as the cause.

        Raises ProtectedAgentError, with nothing changed, for one of main's own
        that may not be deleted.
        """
        entry, node, actor_id = self._doomed(name, node)
        if not node:
            self._refuse_protected(name)
        if entry is not None:
            self.host._remove_from_spawn_registry(name, actor_id=entry["actor_id"])

        # Remote path — let the runner do the heavy work on the edge node.
        if node:
            await self.host._update_node_desired_state(node, remove_name=name)
            await self.host._mqtt_publish(
                node_topic(node, "stop"),
                {"name": name, "delete": True},
                qos=1,
            )
            await self._clear_agent_manifest(name, actor_id)
            await self._purge_agent_retained_topics(actor_id)
            self._record_agent_deletion(name, reason=reason or f"deleted from node '{node}'")
            return

        # Local path — stop the actor and wipe its persistence directly.
        if self.host._registry:
            target = self.host._registry.find_by_name(name)
            sv = getattr(self.host._registry, "_supervisor_ref", None)
            supervised = sv is not None and sv.supervises(name)
            if sv is not None:
                # Forgotten, not released: a deleted agent does not come back,
                # and a spawn under the same name starts afresh. Also with no
                # actor to stop: one waiting to be restarted would come back.
                await sv.forget_supervised(name)
            if target:
                actor_id = target.actor_id
                await self.host._registry.unregister(actor_id)
                # Before the stop: an agent's own traces are its to remove, and
                # stopping is what would otherwise have the last word on them.
                await target.delete_own_traces()
                await target.stop()
                await self._purge_local_agent_persistence(target, name)
                await self._clear_agent_manifest(name, actor_id)
                await self._purge_agent_retained_topics(actor_id)
                self._record_agent_deletion(name, reason=reason or "deleted")
                return

            if supervised:
                self._purge_stored_state(name)

        # Agent wasn't in the registry — still purge the broker side so any
        # stale retained messages from a previous incarnation are cleared.
        await self._clear_agent_manifest(name, actor_id)
        await self._purge_agent_retained_topics(actor_id)
        self._record_agent_deletion(name, reason=reason or "deleted (no live actor found)")

    async def remove_node(self, node: str) -> list[str]:
        """Remove ``node`` and every agent on it from main and the broker; the agents' names.

        Works the same whether or not the node can be reached. One that is up
        stops; for one that is away the broker keeps the stop for as long as it
        keeps the node's session. After that it may start again, but finds
        nothing to run. What is on the machine's disk stays there.
        """
        # Clear the retained desired state, which is what would otherwise bring the
        # node's agents back when it next reconciles. The spawn message is not
        # retained, so there is nothing of it left to clear.
        await self.host._mqtt_publish(node_topic(node, "desired_state"), b"", retain=True)
        # And the retained manifest, which would otherwise describe the machine to
        # every main that connects, for a node no longer there.
        await self.host._mqtt_publish(node_topic(node, "manifest"), b"", retain=True)
        await self.host._mqtt_publish(node_topic(node, "stop_all"), {"reason": "removed"}, qos=1)
        placed = self.host._get_spawn_registry().on_node(node)
        for entry in placed:
            self.host._remove_from_spawn_registry(entry["name"], actor_id=entry["actor_id"])
            # The node may be gone for good, so main takes the manifest back for
            # it: that is what has the agent leave the dashboard too.
            await self._clear_agent_manifest(entry["name"], entry["actor_id"])
            self._record_agent_deletion(entry["name"], reason=f"node '{node}' was removed")
        self.host._forget_node(node)
        # A withdrawal held for the node's word is decided: main no longer listens for it.
        await self.settle_withdrawals(node, set())
        return [entry["name"] for entry in placed]

    async def _process_delete_commands(
        self, response: str
    ) -> tuple[str, list[str], list[str], list[str]]:
        """Scan the LLM response for <delete>{"name": "agent-name"}</delete> blocks
        and execute them. Mirrors _process_spawn_commands so deletion has the same
        UX as spawn: the LLM emits a tagged block, we parse and execute, and the
        block is stripped from the user-visible response.

        Returns (cleaned_response, [deleted_names], [missing_names], [refusals]):
          - cleaned_response: response with <delete> blocks removed
          - deleted_names:    names that were actually running and got removed
          - missing_names:    names the LLM asked to delete that didn't exist
          - refusals:         why a name was not acted on: one kept in more
                              than one place, or an address naming no agent

        We track the missing list separately so the response footer can tell the
        user "you asked me to delete X but it wasn't running" instead of silently
        dropping the request.
        """
        pattern = r"<delete>(.*?)</delete>"
        deleted: list[str] = []
        missing: list[str] = []

        # Build the set of currently-known agent names ONCE up front, so a delete
        # block that lists a name we then delete doesn't accidentally appear as
        # "missing" if a later block references the same name.
        known_names = set(self.host._agent_manifests.keys())
        if self.host._registry:
            known_names |= {a.name for a in self.host._registry.all_actors()}
        # Spawn registry is the strongest signal — if it's persisted there, deletion
        # is meaningful even if the live actor isn't currently up.
        known_names |= self.host._get_spawn_registry().names()
        refused: list[str] = []

        for match in re.findall(pattern, response, re.DOTALL):
            block = match.strip()
            try:
                name = _named_in(block)
                if not name:
                    logger.warning(
                        "[%s] Empty or malformed <delete> block: %s", self.host.name, block[:200]
                    )
                    continue
                named, refusal = registered_agent(self.host, name)
                # On the name the block names, address or not: `main@main` is main.
                if named.name in PROTECTED_AGENTS:
                    logger.warning(
                        "[%s] Refused to delete protected agent %r", self.host.name, name
                    )
                    continue
                if refusal:
                    refused.append(refusal)
                    continue
                if named.name not in known_names:
                    logger.info(
                        "[%s] LLM requested deletion of unknown agent %r", self.host.name, name
                    )
                    missing.append(name)
                    continue

                logger.info("[%s] LLM-requested deletion of %r", self.host.name, name)
                # Reuse the existing helper — it handles spawn registry, stop,
                # manifest cleanup, history note, and remote-vs-local routing.
                await self.delete_spawned_agent(named.name, named.node if named.entry else None)
                deleted.append(name)
            except ProtectedAgentError as exc:
                refused.append(str(exc))
            except json.JSONDecodeError:
                logger.exception(
                    "[%s] Invalid <delete> JSON\nRaw block: %s", self.host.name, block[:200]
                )
            except Exception:
                logger.exception("[%s] Delete failed\nRaw block:\n%s", self.host.name, block[:500])

        clean = re.sub(pattern, "", response, flags=re.DOTALL).strip()
        return clean, deleted, missing, refused


def _named_in(block: str) -> str | None:
    """The agent a `<delete>` block names, or None for an empty or malformed one.

    Either a JSON object, ``{"name": "x"}`` (or ``"agent"``), or a bare name,
    so the model has a forgiving format. A block that is not JSON raises.
    """
    stripped = block.strip()
    if not stripped.startswith("{"):
        # Bare token form: <delete>math-agent</delete>
        return stripped.strip("\"'").split()[0] if stripped else None
    payload = json.loads(stripped)
    name = (payload.get("name") or payload.get("agent")) if isinstance(payload, dict) else None
    return name.strip() or None if isinstance(name, str) else None
