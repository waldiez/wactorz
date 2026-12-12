# SPDX-License-Identifier: Apache-2.0
"""The programs a generated agent has run, kept by version, and which one it runs.

A dynamic agent's program can change under it: the model repairs it when it
fails to compile, when its ``setup()`` raises, or when ``process()`` or a
callback keeps crashing, on main or on a node. Each change is kept here as a
numbered version, with where it came from, when, the error that led to it and
how it went, and an ``active`` pointer says which one the agent's saved entry
holds. A version is never edited: going back is moving the pointer.

The shape is the one stored models have (`wactorz.core.artifacts`): versions,
an ``active`` pointer that remembers the version it left, and a rollback that
steps back to it. The pointer is the same `Pointer`, so a code move reads like
a model's. What differs is where it lives: a model's bytes are files any
number of agents load, while a program belongs to one agent, so these are kept
by main beside its spawn registry, one history per agent, and none of it is
sent to a node.

Versions are capped (`VERSIONS_KEPT`); the oldest goes first, never the one the
pointer names. Numbers are never reused, so a version number names the same
program for as long as it is kept.

This module is data and rules only: no storage, no broker. Main's
`wactorz.agents.main.code_versions` keeps the histories and acts on a deploy.
"""

import hashlib
import time
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from ..monitoring.log_redaction import redact
from .artifacts import Pointer

#: How many versions are kept per agent. A repair loop that keeps failing adds
#: one per round, so this is what bounds an agent that never settles.
VERSIONS_KEPT = 20

#: How much of the error that led to a version is kept with it.
ERROR_CHARS = 2000

#: Where a version came from.
SPAWN = "spawn"  #: the program the agent was spawned or spawned again with
REPAIR = "repair"  #: repaired by the model on main
NODE_REPAIR = "node_repair"  #: repaired by the model on the node the agent runs on
SOURCES = (SPAWN, REPAIR, NODE_REPAIR)

#: How a version went. Said of the version, so it stays once the pointer moves on.
RUNNING = "running"  #: the active version, with nothing heard of it yet
RAN_CLEANLY = "ran_cleanly"  #: it ran cleanly after it was put in place
FAILED = "failed"  #: it failed again, and a repair took its place
REPLACED = "replaced"  #: another version was deployed, or the agent spawned again
OUTCOMES = (RUNNING, RAN_CLEANLY, FAILED, REPLACED)

#: The name the pointer carries, as a model's carries ``active``.
ACTIVE = "active"


class CodeVersionError(ValueError):
    """A version that cannot be read, or a move the history does not allow."""

    @classmethod
    def unknown_source(cls, source: str) -> "CodeVersionError":
        """The error for a version said to come from somewhere this does not know."""
        return cls(f"unknown source {source!r}; one of {', '.join(SOURCES)}")

    @classmethod
    def unknown_outcome(cls, outcome: str) -> "CodeVersionError":
        """The error for an outcome this does not know."""
        return cls(f"unknown outcome {outcome!r}; one of {', '.join(OUTCOMES)}")

    @classmethod
    def no_code(cls) -> "CodeVersionError":
        """The error for a version with no program in it."""
        return cls("a version needs a program")


class CodeVersionNotFoundError(CodeVersionError, LookupError):
    """A version that is not kept."""

    def __init__(self, name: str, version: int) -> None:
        super().__init__(f"{name} keeps no version {version}")


class CodeVersionConflictError(CodeVersionError):
    """A move that would change nothing, or has nowhere to go."""

    @classmethod
    def already_active(cls, name: str, version: int) -> "CodeVersionConflictError":
        """The error for deploying the version already deployed."""
        return cls(f"{name} already runs version {version}")

    @classmethod
    def nothing_to_roll_back(cls, name: str) -> "CodeVersionConflictError":
        """The error for a rollback with no earlier version to go to."""
        return cls(f"{name} has no earlier version to roll back to")

    @classmethod
    def rolled_back_too_far(cls, name: str, version: int) -> "CodeVersionConflictError":
        """The error for a rollback to a version no longer kept."""
        return cls(f"{name} would roll back to version {version}, which is no longer kept")


@dataclass(frozen=True)
class CodeVersion:
    """One program an agent has had."""

    version: int
    code: str
    sha256: str
    #: One of `SOURCES`.
    source: str
    at: float
    #: The error that led to this version, redacted and cut, or None for a spawn.
    error: str | None = None
    #: One of `OUTCOMES`.
    outcome: str = RUNNING
    #: Whether the spawn vouched for this program, as a catalogue agent's is:
    #: deployed again, it runs past the safety check, as it did the first time.
    #: Only ever true of a spawn.
    trusted: bool = False

    def summary(self) -> dict[str, Any]:
        """The version without its program, for a listing."""
        described = asdict(self)
        described.pop("code")
        described["lines"] = len(self.code.splitlines())
        return described


@dataclass
class CodeHistory:
    """The versions of one agent's program, and which one is deployed."""

    #: The agent's name, which the pointer carries as a model's carries its own.
    name: str
    versions: list[CodeVersion] = field(default_factory=list)
    active: Pointer | None = None
    #: The number the next version takes. Kept rather than worked out from the
    #: newest, so a version capped away never has its number given to another.
    next_version: int = 1

    # ── Reading ───────────────────────────────────────────────────────────

    def get(self, version: int) -> CodeVersion:
        """The version ``version``. Raises `CodeVersionNotFoundError` when it is not kept."""
        for kept in self.versions:
            if kept.version == version:
                return kept
        raise CodeVersionNotFoundError(self.name, version)

    @property
    def current(self) -> CodeVersion | None:
        """The version the pointer names, or None before there is one."""
        if self.active is None:
            return None
        try:
            return self.get(self.active.version)
        except CodeVersionNotFoundError:
            return None

    # ── Changing ──────────────────────────────────────────────────────────

    def observe(self, code: str, *, trusted: bool = False, at: float | None = None) -> bool:
        """Take ``code`` as the program the agent's saved entry holds now.

        A program the history has not seen in place was spawned: the agent was
        spawned for the first time, or spawned again with other code. It is
        kept as a spawn and deployed. True when the history changed.
        """
        if not code or (self.current is not None and self.current.sha256 == _sha256(code)):
            return False
        self._put(code, SPAWN, error=None, trusted=trusted, by=SPAWN, reason=None, at=at)
        return True

    def record(
        self, code: str, *, source: str, error: str | None = None, at: float | None = None
    ) -> CodeVersion:
        """Keep ``code`` as a repair of the version in place, and deploy it.

        The version it repairs failed: that is why it was repaired, and the
        ``error`` says how. A repair that hands back a program already kept is
        that version deployed again, not a new one.
        """
        if source not in SOURCES:
            raise CodeVersionError.unknown_source(source)
        current = self.current
        if current is not None and current.sha256 == _sha256(code):
            return current
        return self._put(code, source, error=error, trusted=False, by=source, reason=None, at=at)

    def deploy(self, version: int, *, by: str, reason: str | None = None) -> CodeVersion:
        """Point at ``version``, which a person chose. Raises `CodeVersionError` saying why not."""
        target = self.get(version)
        if self.active is not None and self.active.version == version:
            raise CodeVersionConflictError.already_active(self.name, version)
        self._leave(REPLACED)
        self._point(target, by=by, reason=reason)
        return self._set_outcome(version, RUNNING)

    def rollback(self, *, by: str, reason: str | None = None) -> CodeVersion:
        """Point back at the version the pointer left. One step, as a model's rollback."""
        previous = self.active.previous if self.active is not None else None
        if previous is None:
            raise CodeVersionConflictError.nothing_to_roll_back(self.name)
        try:
            self.get(previous)
        except CodeVersionNotFoundError:
            raise CodeVersionConflictError.rolled_back_too_far(self.name, previous) from None
        return self.deploy(previous, by=by, reason=reason)

    def mark(self, outcome: str) -> CodeVersion | None:
        """Say how the version in place went; None when there is none."""
        if outcome not in OUTCOMES:
            raise CodeVersionError.unknown_outcome(outcome)
        current = self.current
        if current is None or current.outcome == outcome:
            return current
        return self._set_outcome(current.version, outcome)

    # ── Inside ────────────────────────────────────────────────────────────

    def _put(
        self,
        code: str,
        source: str,
        *,
        error: str | None,
        trusted: bool,
        by: str,
        reason: str | None,
        at: float | None,
    ) -> CodeVersion:
        """Keep ``code`` (as the version it already is, if kept) and point at it."""
        if not code:
            raise CodeVersionError.no_code()
        sha = _sha256(code)
        kept = next((v for v in self.versions if v.sha256 == sha), None)
        self._leave(REPLACED if source == SPAWN else FAILED)
        if kept is None:
            kept = CodeVersion(
                version=self.next_version,
                code=code,
                sha256=sha,
                source=source,
                at=time.time() if at is None else at,
                error=_kept_error(error),
                trusted=trusted and source == SPAWN,
            )
            self.next_version += 1
            self.versions.append(kept)
        self._point(kept, by=by, reason=reason)
        kept = self._set_outcome(kept.version, RUNNING)
        self._cap()
        return kept

    def _leave(self, outcome: str) -> None:
        """Say of the version in place, as the pointer leaves it, how it went.

        Left for a repair, it failed, whatever was said of it before: a program
        that ran for a while and then broke still broke. Left for a deploy or a
        new spawn, it was replaced -- unless it had already said it ran cleanly
        or failed, which says more.
        """
        current = self.current
        if current is None:
            return
        if outcome == FAILED or current.outcome == RUNNING:
            self._set_outcome(current.version, outcome)

    def _point(self, target: CodeVersion, *, by: str, reason: str | None) -> None:
        previous = self.active.version if self.active is not None else None
        if previous == target.version:
            return
        self.active = Pointer(
            name=self.name,
            pointer=ACTIVE,
            version=target.version,
            sha256=target.sha256,
            previous=previous,
            moved_at=time.time(),
            by=by,
            reason=reason,
        )

    def _set_outcome(self, version: int, outcome: str) -> CodeVersion:
        for i, kept in enumerate(self.versions):
            if kept.version == version:
                self.versions[i] = replace(kept, outcome=outcome)
                return self.versions[i]
        raise CodeVersionNotFoundError(self.name, version)

    def _cap(self) -> None:
        """Drop the oldest versions past `VERSIONS_KEPT`, keeping the one in place."""
        active = self.active.version if self.active is not None else None
        while len(self.versions) > VERSIONS_KEPT:
            oldest = next(v for v in self.versions if v.version != active)
            self.versions.remove(oldest)

    # ── Stored form ───────────────────────────────────────────────────────

    def to_json(self) -> dict[str, Any]:
        """The history as main keeps it."""
        return {
            "name": self.name,
            "versions": [asdict(v) for v in self.versions],
            "active": asdict(self.active) if self.active is not None else None,
            "next_version": self.next_version,
        }

    def describe(self) -> dict[str, Any]:
        """The history for a reader: every version without its program, and the pointer."""
        return {
            "name": self.name,
            "versions": [v.summary() for v in self.versions],
            "active": asdict(self.active) if self.active is not None else None,
        }

    @classmethod
    def from_json(cls, name: str, stored: Any) -> "CodeHistory":
        """A history read back; what does not read is left out rather than refused.

        A version that does not read is dropped, and a pointer that does not is
        dropped with it: the next `observe` puts back what the saved entry runs.
        """
        if not isinstance(stored, dict):
            return cls(name)
        versions = [v for raw in stored.get("versions") or [] if (v := _version(raw)) is not None]
        history = cls(name, versions=versions)
        newest = max((v.version for v in versions), default=0)
        try:
            stored_next = int(stored.get("next_version") or 1)
        except (TypeError, ValueError):
            stored_next = 1
        history.next_version = max(stored_next, newest + 1)
        history.active = _active(name, stored.get("active"), versions)
        return history


def _sha256(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _kept_error(error: str | None) -> str | None:
    """The error as it is kept: redacted, then cut. Errors carry what the agent was handling."""
    if not error:
        return None
    return redact(str(error))[:ERROR_CHARS]


def _version(raw: Any) -> CodeVersion | None:
    """A stored version, or None for one that does not read."""
    if not isinstance(raw, dict):
        return None
    try:
        code = raw["code"]
        if not isinstance(code, str) or not code:
            return None
        source = str(raw.get("source") or SPAWN)
        outcome = str(raw.get("outcome") or RUNNING)
        return CodeVersion(
            version=int(raw["version"]),
            code=code,
            sha256=_sha256(code),
            source=source if source in SOURCES else SPAWN,
            at=float(raw.get("at") or 0.0),
            error=str(raw["error"]) if raw.get("error") else None,
            outcome=outcome if outcome in OUTCOMES else RUNNING,
            trusted=bool(raw.get("trusted")) and source == SPAWN,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _active(name: str, raw: Any, versions: list[CodeVersion]) -> Pointer | None:
    """The stored pointer, when it reads and names a version kept with the bytes it says."""
    if not isinstance(raw, dict):
        return None
    try:
        pointer = Pointer(**{**raw, "name": name, "pointer": ACTIVE})
        version = int(pointer.version)
    except (TypeError, ValueError):
        return None
    if not any(v.version == version and v.sha256 == pointer.sha256 for v in versions):
        return None
    return pointer
