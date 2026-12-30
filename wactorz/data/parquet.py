# SPDX-License-Identifier: Apache-2.0
"""Writing readings as Parquet files, and reading a window of them back as a frame.

`Writer` takes rows one at a time, keeps them in memory by the hour of their
event time, and writes each hour's rows as one file when the hour turns, when
the batch has grown, or when asked; a file is written beside its final name and
renamed into place, so it is whole or absent. Rows leave the memory once they
are in a file: a write that fails keeps them for the next. `frame` reads every file whose
hour overlaps a window and gives the rows inside it, oldest first, as an Arrow
table with every column any of the files had. The layout is `files`; the
decision is ``docs/design/data-storage.md``.

Both block on the disk: from the event loop, go through ``asyncio.to_thread``.
pyarrow is the ``data`` extra; this module imports it, so import the module
where it is used, not at the top of something that must load without it.
"""

import contextlib
import json
import logging
import os
import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .files import (
    LAST_SECOND,
    DataError,
    files_for,
    files_written_since,
    hour_dir,
    hour_of,
    hour_start,
)

logger: logging.Logger = logging.getLogger(__name__)

#: How many rows a writer keeps before it writes a part of the hour out.
DEFAULT_BATCH_ROWS = 5000

#: How many batches of rows a writer holds while its writes fail. Past that the
#: oldest rows go, so a disk that stays full does not take the memory as well.
BATCHES_HELD = 4

#: What a write fails with: the disk's errors, and Arrow's.
WRITE_ERRORS = (OSError, pa.ArrowException)

#: The columns every file has, whatever the payloads carried.
TS = "ts"
ARRIVED = "arrived"
TIME_SOURCE = "time_source"

#: The schema a window with no files answers with.
EMPTY_SCHEMA = pa.schema([(TS, pa.float64()), (ARRIVED, pa.float64()), (TIME_SOURCE, pa.string())])


def normalise(row: Mapping[str, Any]) -> dict[str, Any]:
    """``row`` as a file holds it: numbers as floats, bools as bools, text as text, the rest as JSON.

    Every number is a float so that the same column is the same type in every
    file, whether a reading came as ``1`` or ``1.0``; a nested object or a list
    is kept as its JSON text, which a reader parses when it wants it. Text that
    no file can hold, half of a character that JSON can spell and UTF-8 cannot,
    has ``?`` in its place: one such value must not keep a batch from being
    written. Raises `DataError` for a row without an event time.
    """
    if TS not in row:
        raise DataError.no_event_time(row)
    kept: dict[str, Any] = {}
    for name, value in row.items():
        key = _writable(str(name))
        if value is None or isinstance(value, bool):
            kept[key] = value
        elif isinstance(value, str):
            kept[key] = _writable(value)
        elif isinstance(value, (int, float)):
            kept[key] = float(value)
        elif isinstance(value, bytes):
            kept[key] = value
        else:
            kept[key] = json.dumps(value, default=str, separators=(",", ":"))
    kept[TS] = float(row[TS])
    return kept


def _writable(text: str) -> str:
    """``text`` with what UTF-8 cannot encode replaced."""
    return text.encode("utf-8", errors="replace").decode("utf-8")


class Writer:
    """Files the rows of one source under ``root``, an hour of event time per file.

    Its methods may be called from several threads: a reading arrives while a
    flush is under way.
    """

    def __init__(self, root: Path, source: str, *, batch_rows: int = DEFAULT_BATCH_ROWS) -> None:
        self.root = root
        self.source = source
        self.batch_rows = batch_rows
        #: Rows waiting to be written, by the start of the hour they fall in.
        self._pending: dict[float, list[dict[str, Any]]] = defaultdict(list)
        self._count = 0
        #: Whether the last write failed. `append` then leaves writing to `flush`,
        #: rather than trying the whole batch again at every reading.
        self._failing = False
        self._lock = threading.Lock()
        #: How many rows were let go because writes went on failing.
        self.dropped: int = 0
        #: Where each row was written, for whoever asks what the last flush did.
        self.written: list[Path] = []

    @property
    def pending(self) -> int:
        """How many rows are waiting to be written."""
        return self._count

    def append(self, row: Mapping[str, Any]) -> list[Path]:
        """Keep ``row`` for its hour; write what is due, and say which files that made.

        When a row opens an hour newer than any pending, every older pending
        hour is due: nothing more of it is expected. A row for an older hour
        (late, backfilled or replayed) waits with the others instead of being
        written alone, so a run of late readings is not a file each. An hour is
        also due once it holds ``batch_rows`` rows, and everything pending once
        that many are waiting in all; `flush` writes the rest.

        The row is kept whatever becomes of the write: one that fails is logged
        and left to the next `flush`, which raises if it fails too.
        """
        kept = normalise(row)
        with self._lock:
            due = self._due_with(kept)
            if self._failing:
                self._let_go_of_the_oldest()
                return []
            made, error = self._write(due)
            if error is not None:
                logger.warning(
                    "[data] cannot write %s, %d rows wait: %s", self.source, self._count, error
                )
            return made

    def _due_with(self, kept: dict[str, Any]) -> list[float]:
        """Take ``kept`` in, and say which hours are due for writing with it."""
        hour = hour_start(kept[TS])
        newest = max(self._pending, default=None)
        self._pending[hour].append(kept)
        self._count += 1
        if self._count >= self.batch_rows and len(self._pending) > 1:
            return list(self._pending)
        due = [h for h in self._pending if h < hour] if newest is None or hour > newest else []
        if len(self._pending[hour]) >= self.batch_rows:
            due.append(hour)
        return due

    def flush(self) -> list[Path]:
        """Write every pending row out, whatever hour it is in; the files that made.

        Every hour is tried. If one cannot be written its rows are kept for the
        next flush, and the error is raised once the others are done.
        """
        with self._lock:
            made, error = self._write(list(self._pending))
        if error is not None:
            raise error
        return made

    def close(self) -> list[Path]:
        """`flush`, for a writer that is done."""
        return self.flush()

    def _write(self, hours: Iterable[float]) -> tuple[list[Path], Exception | None]:
        """Write ``hours`` out: the files made, and the first error if any could not be."""
        made: list[Path] = []
        failed: Exception | None = None
        for hour in sorted(hours):
            rows = self._pending.get(hour)
            if not rows:
                continue
            path = self._next_part(hour)
            try:
                write_rows(path, rows)
            except WRITE_ERRORS as exc:
                failed = failed or exc
                continue
            del self._pending[hour]
            self._count -= len(rows)
            made.append(path)
        self._failing = failed is not None
        self.written.extend(made)
        return made, failed

    def _let_go_of_the_oldest(self) -> None:
        """Drop the oldest rows past `BATCHES_HELD` batches, and count them."""
        while (over := self._count - BATCHES_HELD * self.batch_rows) > 0:
            hour = min(self._pending)
            rows = self._pending[hour]
            gone = min(over, len(rows))
            del rows[:gone]
            if not rows:
                del self._pending[hour]
            self._count -= gone
            self.dropped += gone

    def _next_part(self, hour: float) -> Path:
        """The path the next file of ``hour`` is written to: the hour's own, else its next part."""
        directory = hour_dir(self.root, self.source, hour)
        _, _, _, hh = hour_of(hour)
        own = directory / f"{hh:02d}.parquet"
        if not own.exists():
            return own
        part = 1
        while (directory / f"{hh:02d}-{part:04d}.parquet").exists():
            part += 1
        return directory / f"{hh:02d}-{part:04d}.parquet"


def write_rows(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """Write ``rows``, as `normalise` gives them, as one Parquet file at ``path``, whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    table = table_of(rows)
    temp = path.with_name(path.name + ".tmp")
    try:
        pq.write_table(table, temp, compression="zstd")
        temp.replace(path)
    except WRITE_ERRORS:
        # On a full disk, what was written of it is space the next try needs.
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
        raise


def table_of(rows: Sequence[Mapping[str, Any]]) -> pa.Table:
    """``rows`` as a table with every column any of them has, null where a row lacks it.

    A column whose values are of more than one kind, a number in one row and
    text in the next, is text, as `frame` reads one that differs between files.
    """
    names = dict.fromkeys(name for row in rows for name in row)
    return pa.table({name: _column([row.get(name) for row in rows]) for name in names})


def _column(values: list[Any]) -> pa.Array:
    if len({type(value) for value in values if value is not None}) > 1:
        return _text_array(values)
    return pa.array(values)


def _text_array(values: list[Any]) -> pa.Array:
    """``values`` as text, nulls kept."""
    return pa.array([None if value is None else _text(value) for value in values], type=pa.string())


def frame(
    root: Path,
    source: str,
    start: float,
    end: float,
    *,
    columns: Sequence[str] | None = None,
) -> pa.Table:
    """The rows of ``source`` with event time in ``[start, end)``, oldest first.

    Every column any file in the window had is a column of the table, null
    where a file lacked it. ``columns`` keeps only those named, ``ts`` always
    among them. An empty table, with the three columns every file has, when
    the window holds nothing.
    """
    paths = files_for(root, source, start, end)
    return _read(paths, columns, column=TS, start=start, end=end)


def arrived_in(
    root: Path,
    source: str,
    start: float,
    end: float,
    *,
    columns: Sequence[str] | None = None,
) -> pa.Table:
    """The rows of ``source`` that arrived in ``[start, end)``, oldest event time first.

    For what happened while something ran -- a shadow trial -- rather than what
    happened in a stretch of the world's time: a reading sent late, backfilled
    or replayed arrives in the window with an event time from before it, and is
    here. Only the files written since ``start`` are read. ``columns`` as for
    `frame`.
    """
    if not (0 <= start <= LAST_SECOND and 0 <= end <= LAST_SECOND):
        raise DataError.out_of_range(start, end)
    paths = files_written_since(root, source, start) if end > start else []
    return _read(paths, columns, column=ARRIVED, start=start, end=end)


def rows_arrived_in(root: Path, source: str, start: float, end: float) -> list[dict[str, Any]]:
    """`arrived_in` as a list of rows, each a dict: for a caller that works on rows, off the event loop."""
    return arrived_in(root, source, start, end).to_pylist()


class ArrivedReader:
    """The rows of ``source`` that arrived from ``start`` on, for a reader that comes back.

    `rows_arrived_in` reads every file of the window each time it is asked. A
    shadow trial is asked at every check for as long as it runs, so this keeps
    what it has read: a file is never written again once it is closed, so each
    is read once, and a later `read` opens only the files written since. When a
    file it read is gone (retention let it go), it starts over, so that it
    answers as a fresh read would.
    """

    def __init__(self, root: Path, source: str, start: float) -> None:
        self.root = root
        self.source = source
        self.start = start
        self._seen: set[Path] = set()
        self._rows: list[dict[str, Any]] = []
        self._version = 0
        self._lock = threading.Lock()

    def read(self, end: float) -> tuple[int, list[dict[str, Any]]]:
        """The rows that arrived in ``[start, end)``, oldest event time first, and what they are a read of.

        The number changes whenever the rows kept do, so the same number and
        the same count of rows are the same rows: what was worked out from
        them still holds.
        """
        with self._lock:
            paths = files_written_since(self.root, self.source, self.start)
            if not self._seen.issubset(paths):
                self._seen.clear()
                self._rows = []
                self._version += 1
            new = [path for path in paths if path not in self._seen]
            if new:
                table = _read(new, None, column=ARRIVED, start=self.start, end=LAST_SECOND)
                self._seen.update(new)
                if table.num_rows:
                    self._rows.extend(table.to_pylist())
                    self._rows.sort(key=_event_time)
                    self._version += 1
            return self._version, [row for row in self._rows if row[ARRIVED] < end]


def _event_time(row: Mapping[str, Any]) -> float:
    return float(row[TS])


def _read(
    paths: Sequence[Path],
    columns: Sequence[str] | None,
    *,
    column: str,
    start: float,
    end: float,
) -> pa.Table:
    """The rows of ``paths`` whose ``column`` is in ``[start, end)``, oldest event time first."""
    wanted = None if columns is None else list(dict.fromkeys([TS, *columns]))
    tables = []
    for path in paths:
        try:
            names = set(pq.read_schema(path).names)
            if column not in names:
                continue
            table = pq.read_table(
                path,
                columns=None if wanted is None else [name for name in wanted if name in names],
                filters=[(column, ">=", float(start)), (column, "<", float(end))],
            )
        except (OSError, pa.ArrowException) as exc:
            logger.warning("[data] cannot read %s: %s", path, exc)
            continue
        tables.append(table)
    if not tables:
        return EMPTY_SCHEMA.empty_table()
    try:
        merged = pa.concat_tables(tables, promote_options="permissive")
    except pa.ArrowException:
        merged = pa.concat_tables(
            _as_text_where_types_differ(tables, paths), promote_options="permissive"
        )
    return merged.sort_by(TS)


def _as_text_where_types_differ(tables: list[pa.Table], paths: Sequence[Path]) -> list[pa.Table]:
    """``tables`` with every column their files hold as different types turned to text in each.

    A payload field can be a number in one hour and text in another. Arrow has
    no column that is both, and without this the whole window would fail to
    read. As text, every row is kept, and a reader that wants numbers takes
    the values that read as one. Said once per read, naming the column.
    """
    kinds: dict[str, set[pa.DataType]] = defaultdict(set)
    for table in tables:
        for field in table.schema:
            if field.type != pa.null():
                kinds[field.name].add(field.type)
    clashing = sorted(name for name, types in kinds.items() if len(types) > 1)
    logger.warning(
        "[data] %s hold different types in %s; read as text", ", ".join(clashing), _named(paths)
    )
    return [_to_text(table, clashing) for table in tables]


def _named(paths: Sequence[Path]) -> str:
    """The folder every one of ``paths`` is under, for a log line."""
    return os.path.commonpath([str(path) for path in paths]) if paths else "no file"


def _to_text(table: pa.Table, names: Iterable[str]) -> pa.Table:
    """``table`` with each column of ``names`` it has turned to text, nulls kept."""
    for name in names:
        index = table.schema.get_field_index(name)
        if index < 0:
            continue
        table = table.set_column(index, name, _text_array(table.column(index).to_pylist()))
    return table


def _text(value: Any) -> str:
    """One value as text: a float as Python writes it, bytes as UTF-8 where they are."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)
