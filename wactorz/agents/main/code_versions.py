# SPDX-License-Identifier: Apache-2.0
"""Main's record of every program each generated agent has run, and the deploy of one.

`wactorz.core.code_versions` says what a history is. This keeps one per agent
in the spawn registry, by actor id, under `CODE_VERSIONS_KEY` in main's own
persistence -- beside the registry, never inside an entry, because an entry is
handed to a node as it is, and twenty programs would travel with every spawn.

A version is recorded where a program changes: a repair on main
(`DynamicAgent._persist_fixed_code`), a repair on a node once main has asked
for it (`CodeRefresh`), and a spawn -- found by comparing the saved entry's
program with the version in place, each time a history is read or written,
so a spawn needs no hook of its own.

A deploy is a person choosing a version: the entry is rewritten with its
program and the agent is put on it. One running here has the version swapped
in where it runs, as a repair is, and goes on with what it holds -- unless the
person asks for it to start afresh, when it is spawned again in its place. One
on a node is sent the version, and the node starts it again: what it persisted
goes on there, what it held only in memory does not. A stopped agent is only
rewritten, and runs the version when started.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ...core.actor import ActorState
from ...core.code_versions import CodeHistory, CodeVersion, CodeVersionError
from .spawn_registry import placed_on
from .stop_start import Outcome

if TYPE_CHECKING:
    from .hosts import CodeVersionsHost

logger: logging.Logger = logging.getLogger(__name__)

#: Persistence key for the histories, by actor id.
CODE_VERSIONS_KEY = "_agent_code_versions"


def program_of(entry: Mapping[str, Any] | None) -> str:
    """The program a registry entry spawns its agent with, or "" for an entry with none."""
    code = (entry or {}).get("code")
    return code if isinstance(code, str) and code.strip() else ""


class CodeVersions:
    """Keeps each agent's program versions and deploys the one a person chooses."""

    def __init__(self, host: CodeVersionsHost | None = None) -> None:
        self.host = host

    # ── Reading ───────────────────────────────────────────────────────────

    def history(self, entry: Mapping[str, Any]) -> CodeHistory:
        """``entry``'s agent's history, with the program its entry holds now in place.

        Saved when that program was not yet the one in place: the agent was
        spawned, or spawned again with other code, since the history last saw it.
        """
        actor_id = str(entry.get("actor_id") or "")
        history = CodeHistory.from_json(str(entry.get("name") or ""), self._stored().get(actor_id))
        if history.observe(program_of(entry), trusted=bool(entry.get("trusted"))):
            self._keep(actor_id, history)
        return history

    def listing(self) -> list[dict[str, Any]]:
        """Every agent in the spawn registry that runs a program, with where its history stands."""
        if self.host is None:
            return []
        registry = self.host._get_spawn_registry()
        rows = []
        for entry in registry:
            if not program_of(entry):
                continue
            history = self.history(entry)
            current = history.current
            rows.append(
                {
                    "actorId": entry["actor_id"],
                    "name": entry["name"],
                    "node": placed_on(entry),
                    "stopped": registry.is_stopped(entry["actor_id"]),
                    "description": str(entry.get("description") or ""),
                    "active": current.summary() if current is not None else None,
                    "versions": len(history.versions),
                }
            )
        return sorted(rows, key=lambda row: (row["name"], row["node"]))

    # ── Recording ─────────────────────────────────────────────────────────

    def record(
        self,
        entry: Mapping[str, Any],
        code: str,
        *,
        source: str,
        error: str | None = None,
    ) -> CodeVersion | None:
        """Keep ``code`` as a repair of what ``entry`` (as it stood before) ran.

        Called before the entry is rewritten, so a spawn's program is in the
        history before the repair that replaces it. Never raises: a history
        that cannot be written must not undo a repair that worked.
        """
        try:
            history = self.history(entry)
            recorded = history.record(code, source=source, error=error)
            self._keep(str(entry.get("actor_id") or ""), history)
        except Exception:
            logger.exception("Could not record a version of %r's program", entry.get("name"))
            return None
        return recorded

    def mark(self, actor_id: str, outcome: str) -> None:
        """Say how the version ``actor_id`` runs went. Never raises, as `record`."""
        if self.host is None:
            return
        entry = self.host._get_spawn_registry().by_id(actor_id)
        if entry is None or not program_of(entry):
            return
        try:
            history = self.history(entry)
            if history.current is not None and history.current.outcome != outcome:
                history.mark(outcome)
                self._keep(actor_id, history)
        except Exception:
            logger.exception("Could not say how %r's program went", entry.get("name"))

    # ── Deploying ─────────────────────────────────────────────────────────

    async def deploy(
        self,
        entry: Mapping[str, Any],
        version: int,
        *,
        by: str,
        reason: str | None = None,
        keep_state: bool = True,
    ) -> Outcome:
        """Put ``entry``'s agent on its ``version``. Raises `CodeVersionError` for a refused move.

        ``keep_state`` is whether the agent goes on with what it holds (see
        `_put_in_place`); without it, it starts again on the version.
        """
        history = self.history(entry)
        target = history.deploy(version, by=by, reason=reason)
        return await self._put_in_place(entry, history, target, keep_state=keep_state)

    async def rollback(
        self,
        entry: Mapping[str, Any],
        *,
        by: str,
        reason: str | None = None,
        keep_state: bool = True,
    ) -> Outcome:
        """Put ``entry``'s agent back on the version it last left. Raises as `deploy`."""
        history = self.history(entry)
        target = history.rollback(by=by, reason=reason)
        return await self._put_in_place(entry, history, target, keep_state=keep_state)

    async def _put_in_place(
        self,
        entry: Mapping[str, Any],
        history: CodeHistory,
        target: CodeVersion,
        *,
        keep_state: bool,
    ) -> Outcome:
        """Rewrite the entry with ``target``'s program, keep the history, and run it.

        An agent running here, with its state kept, has the version swapped in
        where it runs, as a repair is: `agent.state`, its module-level values
        and its persisted keys go on. Anything else starts again on it -- one
        asked to start afresh, one that is not running, one on a node -- and
        keeps only what it persisted. The history and the entry change only
        once the version is in place, or certain to be: a version the running
        agent cannot compile changes nothing.
        """
        host = self.host
        if host is None:
            return Outcome(False, f"Nothing can deploy {history.name}'s code here.")
        actor_id, name, node = str(entry["actor_id"]), str(entry["name"]), placed_on(entry)
        where = f"'{name}' on node '{node}'" if node else f"'{name}'"
        stopped = host._get_spawn_registry().is_stopped(actor_id)
        running = None if node or stopped or not keep_state else self._running_here(name)
        if running is not None:
            problem = await running.deploy_program(target.code, trusted=target.trusted)
            if problem is not None:
                return Outcome(
                    False,
                    f"Version {target.version} was not deployed: it does not compile here "
                    f"({problem}). {where} runs what it ran.",
                )
        updated = {k: v for k, v in entry.items() if k != "replace"}
        updated["code"] = target.code
        # The spawn vouched for its own program and for nothing else: a repair,
        # or a version kept from one, meets the safety check wherever it runs.
        if target.trusted:
            updated["trusted"] = True
        else:
            updated.pop("trusted", None)
        host._save_to_spawn_registry(updated)
        self._keep(actor_id, history)
        logger.info("[%s] Deployed version %s of %s", host.name, target.version, where)

        if running is not None:
            return Outcome(
                True, f"{where} now runs version {target.version}, with what it held kept."
            )
        if stopped:
            return Outcome(
                True,
                f"Version {target.version} is saved for {where}, which is stopped: "
                "it runs that version when started.",
            )
        if not node:
            return await _start_again_here(host, updated, where, target.version, keep_state)
        return await _send_to_node(host, updated, node, where, target.version)

    def _running_here(self, name: str) -> Any:
        """The agent ``name`` running in this process, when its program can be swapped in place."""
        registry = getattr(self.host, "_registry", None)
        actor = registry.find_by_name(name) if registry is not None else None
        if actor is None or getattr(actor, "state", None) != ActorState.RUNNING:
            return None
        return actor if callable(getattr(actor, "deploy_program", None)) else None

    # ── Storage ───────────────────────────────────────────────────────────

    def _stored(self) -> dict[str, Any]:
        if self.host is None:
            return {}
        stored = self.host.recall(CODE_VERSIONS_KEY, {})
        return stored if isinstance(stored, dict) else {}

    def _keep(self, actor_id: str, history: CodeHistory) -> None:
        """Save ``history`` under ``actor_id``, dropping those of agents main no longer keeps."""
        if self.host is None or not actor_id:
            return
        kept = {e["actor_id"] for e in self.host._get_spawn_registry()} | {actor_id}
        stored = {k: v for k, v in self._stored().items() if k in kept}
        stored[actor_id] = history.to_json()
        self.host.persist(CODE_VERSIONS_KEY, stored)


async def _start_again_here(
    host: CodeVersionsHost, updated: dict[str, Any], where: str, version: int, keep_state: bool
) -> Outcome:
    """Spawn the agent again on main, on the version just saved."""
    spawned = await host._spawn_from_config({**updated, "replace": True}, True, from_registry=True)
    if spawned is None:
        return Outcome(
            False,
            f"Version {version} is saved for {where}, but it did not start; the log says why.",
        )
    why = "afresh" if not keep_state else "again, as it was not running"
    return Outcome(
        True,
        f"{where} was started {why} on version {version}: it keeps what it saved with "
        "agent.persist, and what it held only in memory starts empty.",
    )


async def _send_to_node(
    host: CodeVersionsHost, updated: dict[str, Any], node: str, where: str, version: int
) -> Outcome:
    """Send the version to the agent's node, which replaces the agent running there."""
    if node not in host._online_node_names():
        return Outcome(
            False,
            f"Version {version} is saved for {where}, but the node is not online. "
            "Deploy it again once the node is back: until then the node keeps running "
            "what it ran.",
        )
    sent = await host._spawn_remote({**updated, "replace": True}, node, False, kept=True)
    # The spawn left with `replace` in its desired state; published again
    # from the registry so a reconnect does not replace the agent each time.
    await host._update_node_desired_state(node)
    if not sent:
        return Outcome(
            False,
            f"Version {version} is saved for {where}, but the node did not take it; "
            "the feed says why.",
        )
    return Outcome(
        True,
        f"Version {version} sent to {where}, which starts the agent again on it: it keeps "
        "what it saved with agent.persist, and what it held only in memory starts empty.",
    )


__all__ = ["CODE_VERSIONS_KEY", "CodeVersionError", "CodeVersions", "program_of"]
