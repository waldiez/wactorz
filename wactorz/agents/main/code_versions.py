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
program and the agent is put on it, spawned again here in its place, or sent
to its node to replace the one running there. A stopped agent is only
rewritten, and runs the version when started.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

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
        self, entry: Mapping[str, Any], version: int, *, by: str, reason: str | None = None
    ) -> Outcome:
        """Put ``entry``'s agent on its ``version``. Raises `CodeVersionError` for a refused move."""
        history = self.history(entry)
        target = history.deploy(version, by=by, reason=reason)
        return await self._put_in_place(entry, history, target)

    async def rollback(
        self, entry: Mapping[str, Any], *, by: str, reason: str | None = None
    ) -> Outcome:
        """Put ``entry``'s agent back on the version it last left. Raises as `deploy`."""
        history = self.history(entry)
        target = history.rollback(by=by, reason=reason)
        return await self._put_in_place(entry, history, target)

    async def _put_in_place(
        self, entry: Mapping[str, Any], history: CodeHistory, target: CodeVersion
    ) -> Outcome:
        """Rewrite the entry with ``target``'s program, keep the history, and run it."""
        host = self.host
        if host is None:
            return Outcome(False, f"Nothing can deploy {history.name}'s code here.")
        updated = {k: v for k, v in entry.items() if k != "replace"}
        updated["code"] = target.code
        # The spawn vouched for its own program and for nothing else: a repair,
        # or a version kept from one, meets the safety check wherever it runs.
        if target.trusted:
            updated["trusted"] = True
        else:
            updated.pop("trusted", None)
        host._save_to_spawn_registry(updated)
        self._keep(str(entry["actor_id"]), history)
        name, node = str(entry["name"]), placed_on(entry)
        where = f"'{name}' on node '{node}'" if node else f"'{name}'"
        logger.info("[%s] Deploying version %s of %s", host.name, target.version, where)

        if host._get_spawn_registry().is_stopped(str(entry["actor_id"])):
            return Outcome(
                True,
                f"Version {target.version} is saved for {where}, which is stopped: "
                "it runs that version when started.",
            )
        if not node:
            spawned = await host._spawn_from_config(
                {**updated, "replace": True}, True, from_registry=True
            )
            if spawned is None:
                return Outcome(
                    False,
                    f"Version {target.version} is saved for {where}, but it did not start; "
                    "the log says why.",
                )
            return Outcome(True, f"{where.capitalize()} now runs version {target.version}.")
        if node not in host._online_node_names():
            return Outcome(
                False,
                f"Version {target.version} is saved for {where}, but the node is not online. "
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
                f"Version {target.version} is saved for {where}, but the node did not take it; "
                "the feed says why.",
            )
        return Outcome(True, f"Version {target.version} sent to {where}, to replace what it runs.")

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


__all__ = ["CODE_VERSIONS_KEY", "CodeVersionError", "CodeVersions", "program_of"]
