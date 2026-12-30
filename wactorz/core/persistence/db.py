# SPDX-License-Identifier: Apache-2.0
"""SQLite connection management and typed accessors."""

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from types import TracebackType
from typing import Any, NamedTuple

from .json_value import encode
from .migrations import stamp_new_database
from .schema import ADDED_COLUMN_INDEXES, SCHEMA_SQL, SCHEMA_VERSION

logger: logging.Logger = logging.getLogger(__name__)

#: Set for the duration of a chat turn whose ``chat_log`` rows the transport
#: that carried it has already written.
#:
#: The dashboard's WebSocket stores both halves of every turn it routes, and
#: some agents also store their own turns — the only record when they are
#: reached any other way. This is how the second writer learns the first has
#: already run. A context variable rather than a parameter, because the turn
#: reaches the agent through whatever generator the agent exposes, and a new
#: keyword would break every agent that does not accept one; and because it is
#: scoped to the task that sets it, one turn marking itself never affects
#: another running alongside.
chat_turn_recorded: ContextVar[bool] = ContextVar("chat_turn_recorded", default=False)

# ── SQLite Connection Manager ──────────────────────────────────────────────


def _serialised(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run a read method holding the connection lock.

    Reads need the lock as much as writes do: with one shared connection, a read
    taken while another caller is mid-transaction sees that caller's uncommitted
    rows. They do not need the commit, which is why they use this rather than
    :meth:`WactorzDB.transaction`.
    """

    @wraps(fn)
    def wrapper(db: "WactorzDB", *args: Any, **kwargs: Any) -> Any:
        with db._lock:
            return fn(db, *args, **kwargs)

    return wrapper


def _with_attachments(row: dict[str, Any]) -> dict[str, Any]:
    """Decode a chat_log row's attachment references.

    Absent, empty and unreadable all mean the same thing to a caller: the turn
    had no files. A row predating the column reads as NULL, and one history
    request must not fail wholesale over a single malformed value — that would
    lose every other turn with it.
    """
    raw = row.get("attachments")
    if not raw:
        row["attachments"] = []
        return row
    try:
        decoded = json.loads(raw)
        row["attachments"] = decoded if isinstance(decoded, list) else []
    except Exception:
        row["attachments"] = []
    return row


#: The tables of readings and events, whose rows go once they are older than the retention.
TIME_SERIES_TABLES = ("sensor_readings", "detections", "ha_state_changes", "actuations")

#: The columns of one agent's metrics sample, as `write_metrics_history` takes them.
AGENT_HISTORY_COLUMNS = (
    "ts",
    "agent",
    "node",
    "state",
    "memory_mb",
    "messages_processed",
    "errors",
    "tasks_completed",
    "tasks_failed",
    "cost_usd",
    "queue_wait_p95_s",
    "message_p95_s",
    "task_p95_s",
)

#: The columns of one node's metrics sample.
NODE_HISTORY_COLUMNS = (
    "ts",
    "node",
    "online",
    "cpu_pct",
    "mem_used_mb",
    "mem_free_mb",
    "agents",
    "swap_used_mb",
    "load_1m",
    "disk_free_mb",
    "temp_c",
    "throttled",
)


def _node_sample(row: sqlite3.Row) -> dict[str, Any]:
    """One stored node sample, its throttle flags a list again (None where not known)."""
    sample = dict(row)
    flags = sample.get("throttled")
    if isinstance(flags, str):
        try:
            sample["throttled"] = json.loads(flags)
        except ValueError:
            sample["throttled"] = None
    return sample


def _insert_sql(table: str, columns: tuple[str, ...]) -> str:
    """An INSERT for ``columns`` of ``table``; both are constants of this module."""
    return (
        f"INSERT INTO {table} ({', '.join(columns)}) "  # noqa: S608  # constants, never input
        f"VALUES ({', '.join('?' for _ in columns)})"
    )


class ClosedError(RuntimeError):
    """The database was used after it was closed."""

    def __init__(self) -> None:
        super().__init__("WactorzDB connection is closed")


class ChatRow(NamedTuple):
    """One chat turn to keep, as `WactorzDB.write_chat_logs` takes it."""

    ts: float
    agent_name: str
    agent_id: str
    role: str
    content: str
    attachments: list[dict[str, Any]] | None = None
    session_id: str = ""


class WactorzDB:
    """SQLite connection manager. One instance per process, created at startup.

    A single connection shared by every caller, reached two ways:

    - **writes** go through :meth:`transaction`, which takes the lock, commits
      at the outermost block and rolls back on failure;
    - **reads** carry the :func:`_serialised` decorator — the same lock, without
      the commit.

    **Why every write and not only the multi-statement ones.** One connection
    means ``BEGIN``/``COMMIT`` are global, so a helper that committed on its own
    would commit *across* an open transaction and publish half-finished work.
    Partial coverage is worse than none because it reads as safe. Uniform also
    means a helper that later grows a second statement is correct without anyone
    noticing it needed to be.

    Blocks nest: a helper called inside a caller's transaction leaves the commit
    to that caller, so composing them is safe.

    Not decoration — agent code runs ``exec``'d in this process and is told to
    push blocking work onto executor threads, so concurrency arrives from the
    code least able to be reviewed.
    """

    #: See the pragma of the same name in :meth:`_connect`.
    WAL_AUTOCHECKPOINT_PAGES = 4000

    #: Rows deleted per transaction when pruning. Each batch releases the lock,
    #: and every writer on the event loop waits on that lock — so the first
    #: prune after an upgrade, which may be years of rows, is many short holds
    #: rather than one long stall.
    PRUNE_BATCH_ROWS = 1000

    def __init__(self, db_path: str | os.PathLike[str] = "./state/wactorz.db") -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        self._depth = 0  # open transaction() blocks; only the outermost commits
        self._connect()
        self._init_schema()

    def _connect(self) -> None:
        self._conn = sqlite3.connect(
            str(self._path),
            check_same_thread=False,  # access is serialised by self._lock
            timeout=10.0,
        )
        self._conn.execute("PRAGMA journal_mode=WAL")  # concurrent reads
        self._conn.execute("PRAGMA synchronous=NORMAL")  # fast + safe enough
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA cache_size=-8000")  # 8MB cache
        # How large the WAL may get before SQLite folds it back *inline*, on
        # whichever commit crosses the threshold — on the calling thread, which
        # for `persist()` and the chat log is the event loop. On an SD card that
        # fold measures ~69ms with every actor in the process stopped for it.
        # Raised well above the 1000-page default so the scheduled checkpoint in
        # `maintenance` normally gets there first.
        #
        # Deliberately not 0: with the inline checkpoint disabled entirely, a
        # maintenance task that dies leaves the WAL growing until the disk fills,
        # which is a worse failure than the pause it avoids. A high threshold
        # degrades to rare-and-spiky, which is what the default already was.
        self._conn.execute(f"PRAGMA wal_autocheckpoint={self.WAL_AUTOCHECKPOINT_PAGES}")
        self._conn.row_factory = sqlite3.Row
        logger.info("[Persistence] SQLite opened: %s", self._path)

    def _init_schema(self) -> None:
        # Told apart before the schema creates anything: a file with tables in
        # it is an existing database, whatever its version row says.
        new = not self.conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'").fetchone()
        self.conn.executescript(SCHEMA_SQL)
        if new:
            for statement in ADDED_COLUMN_INDEXES:
                self.conn.execute(statement)
            stamp_new_database(self.conn)
        elif not self.conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone():
            self.conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
        # Direct, not via transaction(): this runs from __init__, before the
        # instance is reachable by anything that could contend for the lock.
        self.conn.commit()
        logger.info("[Persistence] Schema v%s ready", SCHEMA_VERSION)

    @property
    def conn(self) -> sqlite3.Connection:
        """The live connection. Raises if the database has been closed.

        Reads and single statements may use this directly; anything writing more
        than one statement wants :meth:`transaction` instead, so the whole unit
        is serialised rather than each statement on its own.
        """
        if self._conn is None:
            raise ClosedError()
        return self._conn

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, Any, None]:
        """Exclusive use of the connection for the duration of a transaction.

        Commits on success, rolls back on failure. Reentrant, so a method that
        already holds it may call another that takes it.
        """
        with self._lock:
            self._depth += 1
            try:
                yield self.conn
            except Exception:
                if self._depth == 1:
                    self.conn.rollback()
                raise
            else:
                if self._depth == 1:
                    # The one place that commits. Every write helper reaches it
                    # through this block, so the outermost one commits and any
                    # nested block leaves the decision to it.
                    self.conn.commit()
            finally:
                self._depth -= 1

    def close(self) -> None:
        """Close the connection. Idempotent, and safe to call from any thread.

        Closing checkpoints the write-ahead log, so the ``-wal``/``-shm`` files
        do not survive; skipping it also leaves the database file locked on
        Windows.
        """
        with self._lock:
            if self._conn:
                self._conn.close()
                self._conn = None

    def ping(self, timeout: float) -> bool:
        """Whether the connection answers a trivial query. **Blocks; run it on a thread.**

        Waits at most ``timeout`` for the connection lock rather than for as long
        as a writer holds it, so a caller asking whether the database is usable
        is not held up by the very stall it is asking about.
        """
        if not self._lock.acquire(timeout=timeout):
            return False
        try:
            if self._conn is None:
                return False
            self._conn.execute("SELECT 1").fetchone()
        except sqlite3.Error:
            return False
        else:
            return True
        finally:
            self._lock.release()

    def __enter__(self) -> "WactorzDB":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection on the way out.

        Returns ``None`` rather than a bool: a failure inside the block
        propagates. Closing a database is not grounds for swallowing whatever
        went wrong while using it.
        """
        self.close()

    # ── KV store (general purpose) ─────────────────────────────────────────

    def kv_set(self, agent: str, key: str, value: Any) -> None:
        """Insert or replace one key for one agent, and commit.

        ``value`` is stored as JSON, and one JSON cannot represent raises
        `NotJsonError` before anything is written.
        """
        encoded = encode(agent, key, value)
        with self.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO kv_store (agent, key, value, updated) VALUES (?, ?, ?, ?)",
                (agent, key, encoded, time.time()),
            )

    @_serialised
    def kv_sizes(self) -> dict[str, int]:
        """How many bytes each agent keeps in `kv_store`, largest first.

        `kv_store` is not pruned by the retention job: what is there is what
        agents chose to keep, and it grows only as far as they let it. This is
        how to see who has let it grow.
        """
        rows = self.conn.execute(
            "SELECT agent, SUM(LENGTH(value)) AS size FROM kv_store "
            "GROUP BY agent ORDER BY size DESC"
        ).fetchall()
        return {str(agent): int(size or 0) for agent, size in rows}

    @_serialised
    def kv_get(self, agent: str, key: str, default: Any = None) -> Any:
        """Retrieve a value. Returns default if not found."""
        row = self.conn.execute(
            "SELECT value FROM kv_store WHERE agent=? AND key=?",
            (agent, key),
        ).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except (json.JSONDecodeError, TypeError):
                return row[0]
        return default

    @_serialised
    def kv_values(self, key: str) -> list[tuple[str, Any]]:
        """Every agent's value for ``key``, as ``(agent, value)``; a value that is not JSON as stored."""
        rows = self.conn.execute(
            "SELECT agent, value FROM kv_store WHERE key=?",
            (key,),
        ).fetchall()
        found: list[tuple[str, Any]] = []
        for agent, raw in rows:
            try:
                found.append((str(agent), json.loads(raw)))
            except (json.JSONDecodeError, TypeError):
                found.append((str(agent), raw))
        return found

    def kv_delete(self, agent: str, key: str) -> None:
        """Remove one key for one agent. Missing keys are not an error."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM kv_store WHERE agent=? AND key=?", (agent, key))

    def kv_purge_agent(self, agent: str) -> int:
        """Hard-delete EVERY kv_store row for a given agent. Used when an agent
        is permanently deleted (not just stopped) so its persisted state does
        not survive into the next process lifetime.

        Returns the number of rows removed.
        """
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM kv_store WHERE agent=?", (agent,))
        return cur.rowcount or 0

    @_serialised
    def kv_agents(self) -> list[str]:
        """Every agent that has at least one key in the store."""
        rows = self.conn.execute("SELECT DISTINCT agent FROM kv_store").fetchall()
        return [row[0] for row in rows]

    @_serialised
    def kv_all(self, agent: str) -> dict[str, Any]:
        """Return all key-value pairs for an agent."""
        rows = self.conn.execute(
            "SELECT key, value FROM kv_store WHERE agent=?", (agent,)
        ).fetchall()
        result = {}
        for row in rows:
            try:
                result[row[0]] = json.loads(row[1])
            except (json.JSONDecodeError, TypeError):
                result[row[0]] = row[1]
        return result

    # ── Time-series writes ─────────────────────────────────────────────────

    def write_sensor(
        self,
        ts: float,
        topic: str,
        entity_id: str,
        field: str,
        value: float | None,
        value_str: str = "",
        unit: str = "",
        agent: str = "",
        node: str = "",
        arrived: float | None = None,
        time_source: str = "",
    ) -> None:
        """One reading: ``ts`` is its event time, ``arrived`` when it was received, ``time_source`` which ``ts`` is."""
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO sensor_readings "
                "(ts, topic, entity_id, field, value, value_str, unit, agent, node, arrived, time_source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    topic,
                    entity_id,
                    field,
                    value,
                    value_str,
                    unit,
                    agent,
                    node,
                    arrived,
                    time_source,
                ),
            )

    def write_sensor_batch(self, rows: list[tuple[Any, ...]]) -> None:
        """Batch insert sensor readings. Each tuple matches write_sensor args.

        A tuple of nine, as rows were before readings kept their arrival apart
        from their event time, is written with the two time columns empty.
        """
        with self.transaction() as conn:
            conn.executemany(
                "INSERT INTO sensor_readings "
                "(ts, topic, entity_id, field, value, value_str, unit, agent, node, arrived, time_source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [tuple(row) if len(row) == 11 else (*row, None, "") for row in rows],
            )

    def write_detection(
        self,
        ts: float,
        agent: str,
        class_name: str,
        confidence: float,
        bbox: str = "",
        frame_id: int = 0,
        metadata: str = "{}",
        node: str = "",
    ) -> None:
        """Record one detection: what ``agent`` saw, how sure it was, and where in which frame."""
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO detections "
                "(ts, agent, class_name, confidence, bbox, frame_id, metadata, node) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, agent, class_name, confidence, bbox, frame_id, metadata, node),
            )

    def write_ha_state(
        self,
        ts: float,
        entity_id: str,
        old_state: str,
        new_state: str,
        domain: str = "",
        attributes: str = "{}",
        context: str = "",
    ) -> None:
        """Record one Home Assistant state change of ``entity_id``."""
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO ha_state_changes "
                "(ts, entity_id, old_state, new_state, domain, attributes, context) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ts, entity_id, old_state, new_state, domain, attributes, context),
            )

    def write_actuation(
        self,
        ts: float,
        agent: str,
        domain: str,
        service: str,
        entity_id: str,
        payload: str = "{}",
        trigger: str = "{}",
        rule_id: str = "",
    ) -> None:
        """Record one service call ``agent`` made to Home Assistant, and what triggered it."""
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO actuations "
                "(ts, agent, domain, service, entity_id, payload, trigger, rule_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, agent, domain, service, entity_id, payload, trigger, rule_id),
            )

    # ── Chat log (persistent feed for the UI) ──────────────────────────────

    def write_chat_log(
        self,
        ts: float,
        agent_name: str,
        role: str,
        content: str,
        session_id: str = "",
        attachments: list[dict[str, Any]] | None = None,
        *,
        agent_id: str,
    ) -> None:
        """Persist a single chat turn so the UI feed can be rebuilt with real
        timestamps after a restart. The schema lives in :mod:`.schema`.

        ``agent_id`` is the id of the agent whose thread the turn is in, which
        the history is kept by; ``agent_name`` is how the turn names it. Required:
        a writer that knows only a name must look the id up, since two agents
        may share a name.

        ``attachments`` are stored on the row rather than resolved from disk on
        read: the files are immutable, so there is nothing to keep in step, and a
        chip should still say what was attached even once the file behind it is
        gone.
        """
        self.write_chat_logs(
            [ChatRow(ts, agent_name, agent_id, role, content, attachments, session_id)]
        )

    def write_chat_logs(self, rows: Sequence[ChatRow]) -> None:
        """Persist several chat turns in one transaction: all of them, or none."""
        with self.transaction() as conn:
            conn.executemany(
                "INSERT INTO chat_log "
                "(ts, agent_name, agent_id, role, content, session_id, attachments) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        row.ts,
                        row.agent_name,
                        row.agent_id,
                        row.role,
                        row.content,
                        row.session_id,
                        json.dumps(row.attachments) if row.attachments else "",
                    )
                    for row in rows
                ],
            )

    def clear_chat_log(self, agent_name: str | None = None, agent_id: str | None = None) -> int:
        """Delete chat_log rows: ``agent_id``'s, every agent's called ``agent_name``, or all."""
        with self.transaction() as conn:
            if agent_id:
                cur = conn.execute("DELETE FROM chat_log WHERE agent_id=?", (agent_id,))
            elif agent_name:
                cur = conn.execute("DELETE FROM chat_log WHERE agent_name=?", (agent_name,))
            else:
                cur = conn.execute("DELETE FROM chat_log")
        return cur.rowcount

    @_serialised
    def chat_attachment_ids(
        self, agent_name: str | None = None, agent_id: str | None = None
    ) -> set[str]:
        """Every upload id a kept chat turn refers to: what the upload sweep must keep.

        With `agent_name`, or `agent_id` where two share it, only the turns in
        that agent's thread: what a reset of that thread may take with it, less
        whatever another thread still names.
        A row whose attachments cannot be read counts as naming none, as it does
        everywhere else a row is read.
        """
        ids: set[str] = set()
        query = (
            "SELECT attachments FROM chat_log WHERE attachments IS NOT NULL AND attachments != ''"
        )
        if agent_id:
            rows = self.conn.execute(f"{query} AND agent_id=?", (agent_id,))
        elif agent_name:
            rows = self.conn.execute(f"{query} AND agent_name=?", (agent_name,))
        else:
            rows = self.conn.execute(query)
        for (raw,) in rows:
            for item in _with_attachments({"attachments": raw})["attachments"]:
                if isinstance(item, dict) and item.get("id"):
                    ids.add(str(item["id"]))
        return ids

    @_serialised
    def query_chat_log(
        self,
        agent_name: str | None = None,
        role: str | None = None,
        since: float | None = None,
        limit: int = 200,
        *,
        agent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return chat_log rows newest-first as plain dicts. Used by the
        /api/chats endpoint and by feed_handler to seed the UI feed.

        ``agent_id`` gives one agent's history; ``agent_name`` every agent's
        that went by that name.
        """
        sql = (
            "SELECT id, ts, agent_name, agent_id, role, content, session_id, attachments "
            "FROM chat_log"
        )
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if agent_name:
            clauses.append("agent_name = ?")
            params.append(agent_name)
        if role:
            clauses.append("role = ?")
            params.append(role)
        if since is not None:
            clauses.append("ts > ?")
            params.append(float(since))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        # Then by id: two turns kept with one time keep the order they were written in.
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params.append(int(limit))
        rows = self.conn.execute(sql, params).fetchall()
        # rows are sqlite3.Row because connect() set row_factory; coerce to dict
        return [_with_attachments(dict(r)) for r in rows]

    # ── Time-series queries (for ML agents) ────────────────────────────────

    @_serialised
    def query_sensor(
        self,
        hours: float = 24,
        topic: str | None = None,
        entity_id: str | None = None,
        field: str | None = None,
        limit: int = 100_000,
        *,
        since: float | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Query sensor readings by time range, topic, entity, or field.
        Returns list of dicts suitable for pandas DataFrame conversion.

        ``since`` (a timestamp) replaces ``hours`` and ``offset`` skips that many
        rows, so a reader taking the rows a page at a time keeps one window and
        one order across its pages -- see :mod:`wactorz.agents.main.history`.
        The other history queries take both for the same reason.
        """
        if since is None:
            since = time.time() - (hours * 3600)
        conditions = ["ts >= ?"]
        params: list[Any] = [since]

        if topic:
            conditions.append("topic = ?")
            params.append(topic)
        if entity_id:
            conditions.append("entity_id = ?")
            params.append(entity_id)
        if field:
            conditions.append("field = ?")
            params.append(field)

        where = " AND ".join(conditions)
        rows = self.conn.execute(
            # `where` is joined from literal fragments; every value is a bound `?`.
            f"SELECT ts, topic, entity_id, field, value, value_str, unit, agent, node "  # noqa: S608  # the fragment is literal; every value is bound
            f"FROM sensor_readings WHERE {where} ORDER BY ts ASC, rowid ASC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

        return [dict(r) for r in rows]

    @_serialised
    def query_detections(
        self,
        hours: float = 24,
        agent: str | None = None,
        class_name: str | None = None,
        min_confidence: float = 0.0,
        limit: int = 50_000,
        *,
        since: float | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """The detections since ``since`` (the last ``hours`` when None), oldest first, narrowed
        by agent, class and confidence, a page of ``limit`` from ``offset``.
        """
        if since is None:
            since = time.time() - (hours * 3600)
        conditions = ["ts >= ?", "confidence >= ?"]
        params: list[Any] = [since, min_confidence]

        if agent:
            conditions.append("agent = ?")
            params.append(agent)
        if class_name:
            conditions.append("class_name = ?")
            params.append(class_name)

        where = " AND ".join(conditions)
        rows = self.conn.execute(
            # `where` is joined from literal fragments; every value is a bound `?`.
            f"SELECT ts, agent, class_name, confidence, bbox, metadata, node "  # noqa: S608  # the fragment is literal; every value is bound
            f"FROM detections WHERE {where} ORDER BY ts ASC, rowid ASC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

        return [dict(r) for r in rows]

    @_serialised
    def query_ha_states(
        self,
        hours: float = 24,
        entity_id: str | None = None,
        domain: str | None = None,
        limit: int = 50_000,
        *,
        since: float | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """The Home Assistant state changes since ``since`` (the last ``hours`` when None),
        oldest first, narrowed by entity and domain, a page of ``limit`` from ``offset``.
        """
        if since is None:
            since = time.time() - (hours * 3600)
        conditions = ["ts >= ?"]
        params: list[Any] = [since]

        if entity_id:
            conditions.append("entity_id = ?")
            params.append(entity_id)
        if domain:
            conditions.append("domain = ?")
            params.append(domain)

        where = " AND ".join(conditions)
        rows = self.conn.execute(
            # `where` is joined from literal fragments; every value is a bound `?`.
            f"SELECT ts, entity_id, old_state, new_state, domain, attributes "  # noqa: S608  # the fragment is literal; every value is bound
            f"FROM ha_state_changes WHERE {where} ORDER BY ts ASC, rowid ASC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

        return [dict(r) for r in rows]

    @_serialised
    def query_actuations(
        self,
        hours: float = 24,
        entity_id: str | None = None,
        limit: int = 10_000,
    ) -> list[dict[str, Any]]:
        """The service calls made to Home Assistant in the last ``hours``, oldest first, narrowed
        by entity, at most ``limit``; each payload and trigger parsed from JSON.
        """
        since = time.time() - (hours * 3600)
        conditions = ["ts >= ?"]
        params: list[Any] = [since]

        if entity_id:
            conditions.append("entity_id = ?")
            params.append(entity_id)

        where = " AND ".join(conditions)
        rows = self.conn.execute(
            # `where` is joined from literal fragments; every value is a bound `?`.
            f"SELECT ts, agent, domain, service, entity_id, payload, trigger, rule_id "  # noqa: S608  # the fragment is literal; every value is bound
            f"FROM actuations WHERE {where} ORDER BY ts ASC LIMIT ?",
            [*params, limit],
        ).fetchall()

        return [dict(r) for r in rows]

    # ── Retention / cleanup ────────────────────────────────────────────────

    @_serialised
    def checkpoint(self) -> int:
        """Fold the WAL back into the database. Returns the WAL size before, in bytes.

        **Call this from a worker thread, never from the event loop.** It is the
        expensive half of running in WAL mode: writes stop paying an fsync each,
        and the cost collects here instead — ~69ms on a Raspberry Pi's SD card,
        with everything in the process stopped for however long it takes. Left to
        SQLite it happens inline on whichever `persist()` crosses the page
        threshold, which is exactly the stall this is moved off the loop to avoid.

        TRUNCATE rather than PASSIVE: it resets the WAL file to nothing, which is
        what keeps it bounded. PASSIVE recycles the pages in place and leaves the
        file at its high-water mark, so a run of writes would hold that space for
        the life of the process.

        Serialised like every other method here, so it cannot land in the middle
        of another caller's transaction.
        """
        wal = self._path.with_name(f"{self._path.name}-wal")
        before = wal.stat().st_size if wal.exists() else 0
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return before

    @_serialised
    def count_old_data(self, days: float) -> int:
        """How many rows `prune_old_data` would remove with the same ``days``."""
        cutoff = time.time() - (days * 86400)
        return sum(
            self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE ts < ?", (cutoff,)).fetchone()[0]  # noqa: S608  # the fragment is literal; every value is bound
            for table in TIME_SERIES_TABLES
        )

    def prune_old_data(self, days: float = 30) -> int:
        """Delete time-series rows older than N days, in batches. Returns rows removed.

        Called by the retention job and, with its own window, by the time-series
        collector agent.
        """
        cutoff = time.time() - (days * 86400)
        total = 0
        for table in TIME_SERIES_TABLES:
            total += self._delete_before(table, cutoff)
        if total:
            logger.info("[Persistence] Pruned %s rows older than %sd", total, days)
        return total

    # ── Metrics history ─────────────────────────────────────────────────────

    def write_metrics_history(
        self, agents: list[dict[str, Any]], nodes: list[dict[str, Any]]
    ) -> None:
        """Store one sample of every agent and node, in one transaction.

        Each dict holds the columns named in `AGENT_HISTORY_COLUMNS` or
        `NODE_HISTORY_COLUMNS`; a missing one is stored as NULL.
        """
        with self.transaction() as conn:
            if agents:
                conn.executemany(
                    _insert_sql("agent_metrics_history", AGENT_HISTORY_COLUMNS),
                    [tuple(row.get(c) for c in AGENT_HISTORY_COLUMNS) for row in agents],
                )
            if nodes:
                conn.executemany(
                    _insert_sql("node_metrics_history", NODE_HISTORY_COLUMNS),
                    [tuple(row.get(c) for c in NODE_HISTORY_COLUMNS) for row in nodes],
                )

    @_serialised
    def query_agents_field(
        self, column: str, since: float, limit: int = 50_000
    ) -> dict[str, list[list[float | None]]]:
        """One column of every agent's samples since ``since``: ``{agent: [[ts, value], ...]}``.

        What a row of agent cards draws from, in one query rather than one per
        agent. ``column`` is checked against `AGENT_HISTORY_COLUMNS` before it
        reaches the query, and one that is not there finds nothing.
        """
        if column not in AGENT_HISTORY_COLUMNS:
            return {}
        rows = self.conn.execute(
            f"SELECT ts, agent, {column} FROM agent_metrics_history "  # noqa: S608  # checked against the constant column list above
            "WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
            (float(since), int(limit)),
        ).fetchall()
        found: dict[str, list[list[float | None]]] = {}
        for ts, agent, value in reversed(rows):
            found.setdefault(agent, []).append([ts, value])
        return found

    @_serialised
    def query_agent_history(
        self, agent: str, since: float, limit: int = 10_000
    ) -> list[dict[str, Any]]:
        """``agent``'s samples since ``since``, oldest first."""
        rows = self.conn.execute(
            f"SELECT {', '.join(AGENT_HISTORY_COLUMNS)} FROM agent_metrics_history "  # noqa: S608  # the column list is a constant
            "WHERE agent = ? AND ts >= ? ORDER BY ts DESC LIMIT ?",
            (agent, float(since), int(limit)),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    @_serialised
    def query_node_history(
        self, node: str, since: float, limit: int = 10_000
    ) -> list[dict[str, Any]]:
        """``node``'s samples since ``since``, oldest first."""
        rows = self.conn.execute(
            f"SELECT {', '.join(NODE_HISTORY_COLUMNS)} FROM node_metrics_history "  # noqa: S608  # the column list is a constant
            "WHERE node = ? AND ts >= ? ORDER BY ts DESC LIMIT ?",
            (node, float(since), int(limit)),
        ).fetchall()
        return [_node_sample(r) for r in reversed(rows)]

    def clear_metrics_history(self, agent: str | None = None, node: str | None = None) -> int:
        """Delete ``agent``'s samples, or with none every agent's and node's. Returns rows removed.

        ``node`` limits it to the agent of that name on that node, "" for main's.
        """
        with self.transaction() as conn:
            if agent and node is not None:
                cur = conn.execute(
                    "DELETE FROM agent_metrics_history WHERE agent = ? AND node = ?", (agent, node)
                )
                return cur.rowcount
            if agent:
                cur = conn.execute("DELETE FROM agent_metrics_history WHERE agent = ?", (agent,))
                return cur.rowcount
            removed = conn.execute("DELETE FROM agent_metrics_history").rowcount
            removed += conn.execute("DELETE FROM node_metrics_history").rowcount
            return removed

    def prune_metrics_history(self, days: float) -> int:
        """Delete metrics samples older than ``days``. Returns rows removed."""
        cutoff = time.time() - (days * 86400)
        removed = self._delete_before("agent_metrics_history", cutoff)
        removed += self._delete_before("node_metrics_history", cutoff)
        if removed:
            logger.info("[Persistence] Pruned %s metrics samples older than %sd", removed, days)
        return removed

    def prune_chat_log(self, days: float) -> int:
        """Delete chat turns older than N days, in batches. Returns rows removed."""
        removed = self._delete_before("chat_log", time.time() - (days * 86400))
        if removed:
            logger.info("[Persistence] Pruned %s chat turns older than %sd", removed, days)
        return removed

    def _delete_before(self, table: str, cutoff: float) -> int:
        """Delete `table`'s rows stamped before `cutoff`, one batch per transaction.

        `table` is always a literal from this class, never input.
        """
        total = 0
        while True:
            with self.transaction() as conn:
                cur = conn.execute(
                    f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE ts < ? LIMIT ?)",  # noqa: S608  # the fragment is literal; every value is bound
                    (cutoff, self.PRUNE_BATCH_ROWS),
                )
            total += cur.rowcount
            if cur.rowcount < self.PRUNE_BATCH_ROWS:
                return total

    @_serialised
    def stats(self) -> dict[str, Any]:
        """Return row counts for all time-series tables."""
        result = {}
        for table in TIME_SERIES_TABLES:
            # `table` is one of the constant's literals, never input.
            row = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()  # noqa: S608  # the fragment is literal; every value is bound
            result[table] = row[0] if row else 0
        return result
