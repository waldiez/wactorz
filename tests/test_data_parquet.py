# SPDX-License-Identifier: Apache-2.0
"""Readings are kept as Parquet files, one directory per source and hour, and read back as a frame.

A file is written whole and never appended to; a batch that closes inside the
hour is a further part of it; a reader takes every part of every hour a window
overlaps, unifies their columns, and keeps the rows inside the window, oldest
first. ``docs/design/data-storage.md`` is the decision these pin.
"""

import errno
import math
import os
import threading
import time
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from wactorz.data import (
    FUTURE_ALLOWANCE_S,
    DataError,
    clock_ahead,
    data_root,
    event_time_of,
    files_for,
    hour_dir,
    parquet,
)
from wactorz.data import files as data_files
from wactorz.data.files import (
    FROM_ARRIVAL,
    FROM_PAYLOAD,
    check_source,
    files_written_since,
    hour_start,
)
from wactorz.data.parquet import (
    BATCHES_HELD,
    EMPTY_SCHEMA,
    Writer,
    arrived_in,
    frame,
    normalise,
)

#: 2025-10-09 08:53:20 UTC, inside hour 08.
T0 = 1_760_000_000.0
HOUR = 3600.0


@pytest.fixture(name="root")
def root_fixture(tmp_path: Path) -> Path:
    return data_root(tmp_path / "state")


def reading(ts: float, **fields: object) -> dict[str, object]:
    return {"ts": ts, "arrived": ts + 0.5, "time_source": FROM_PAYLOAD, **fields}


class TestTheLayout:
    def test_an_hour_is_a_directory_under_the_source(self, root: Path) -> None:
        assert hour_dir(root, "sensors/imu/left", T0) == root / "sensors/imu/left/2025/10/09"
        assert hour_start(T0) == T0 - (T0 % HOUR)

    @pytest.mark.parametrize("bad", ["", "a//b", "../x", "a/./b", "/a", "a b", "shadow/..", "-x"])
    def test_a_source_cannot_walk_out_of_the_data_directory(self, bad: str) -> None:
        with pytest.raises(DataError):
            check_source(bad)

    def test_a_source_may_name_a_model_or_a_device(self) -> None:
        for good in ("sensors/imu/left-wrist", "shadow/imu-detector", "serving/m.1", "a@node"):
            assert check_source(good) == good


class TestEventTime:
    def test_the_payloads_time_is_taken_and_said_so(self) -> None:
        assert event_time_of({"ts": T0, "x": 1}, arrived=T0 + 9) == (T0, FROM_PAYLOAD)
        assert event_time_of({"timestamp": "2025-10-09T08:53:20+00:00"}, arrived=T0 + 9) == (
            T0,
            FROM_PAYLOAD,
        )

    def test_without_one_the_arrival_is_taken_and_marked(self) -> None:
        assert event_time_of({"x": 1}, arrived=T0 + 9) == (T0 + 9, FROM_ARRIVAL)
        assert event_time_of("not a mapping", arrived=T0) == (T0, FROM_ARRIVAL)
        assert event_time_of({"ts": "soon"}, arrived=T0) == (T0, FROM_ARRIVAL)


class TestAClockAhead:
    """A payload time far ahead of its arrival is a wrong device clock, filed at the arrival."""

    def test_a_time_ahead_within_the_allowance_is_the_payloads(self) -> None:
        ahead = T0 + FUTURE_ALLOWANCE_S

        assert event_time_of({"ts": ahead}, arrived=T0) == (ahead, FROM_PAYLOAD)
        assert clock_ahead({"ts": ahead}, arrived=T0) == 0.0

    def test_milliseconds_are_filed_at_the_arrival(self) -> None:
        sent = {"ts": T0 * 1000}

        assert event_time_of(sent, arrived=T0) == (T0, FROM_ARRIVAL)
        assert clock_ahead(sent, arrived=T0) == T0 * 1000 - T0

    def test_local_time_sent_as_utc_is_filed_at_the_arrival(self) -> None:
        sent = {"timestamp": "2025-10-09T11:53:20+00:00"}  # three hours past T0

        assert event_time_of(sent, arrived=T0) == (T0, FROM_ARRIVAL)
        assert clock_ahead(sent, arrived=T0) == 3 * HOUR

    def test_the_allowance_can_be_given(self) -> None:
        sent = {"ts": T0 + 60}

        assert event_time_of(sent, arrived=T0, allowance=30) == (T0, FROM_ARRIVAL)
        assert clock_ahead(sent, arrived=T0, allowance=30) == 60

    def test_a_time_behind_its_arrival_is_the_payloads_however_late(self) -> None:
        sent = {"ts": T0 - 30 * 86400}

        assert event_time_of(sent, arrived=T0) == (T0 - 30 * 86400, FROM_PAYLOAD)
        assert clock_ahead(sent, arrived=T0) == 0.0
        assert clock_ahead({"x": 1}, arrived=T0) == 0.0


class TestTheWriter:
    def test_an_hour_is_written_when_a_newer_hour_arrives(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu", batch_rows=100)

        assert writer.append(reading(T0, ax=1)) == []
        assert writer.append(reading(T0 + 60, ax=2)) == []
        made = writer.append(reading(T0 + HOUR, ax=3))

        assert [p.relative_to(root).as_posix() for p in made] == [
            "sensors/imu/2025/10/09/08.parquet"
        ]
        assert pq.read_table(made[0]).column("ax").to_pylist() == [1.0, 2.0]
        assert writer.pending == 1

    def test_a_full_batch_is_a_further_part_of_the_hour(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu", batch_rows=2)

        first = writer.append(reading(T0, ax=1)) + writer.append(reading(T0 + 1, ax=2))
        second = writer.append(reading(T0 + 2, ax=3)) + writer.append(reading(T0 + 3, ax=4))

        assert [p.name for p in first + second] == ["08.parquet", "08-0001.parquet"]
        assert files_for(root, "sensors/imu", T0, T0 + 10) == first + second

    def test_flush_writes_what_is_pending_whatever_hour_it_is_in(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0, ax=1))
        writer.append(reading(T0 + HOUR, ax=2))
        writer.append(reading(T0 + 2 * HOUR, ax=3))
        assert writer.pending == 1

        made = writer.flush()

        assert [p.name for p in made] == ["10.parquet"]
        assert [p.name for p in writer.written] == ["08.parquet", "09.parquet", "10.parquet"]
        assert writer.pending == 0
        assert writer.close() == []

    def test_late_rows_for_an_older_hour_wait_together(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu", batch_rows=100)
        writer.append(reading(T0 + HOUR, ax=1))

        late = [writer.append(reading(T0 + offset, ax=offset)) for offset in (1, 2, 3)]

        assert late == [[], [], []]
        made = writer.flush()
        assert [p.name for p in made] == ["08.parquet", "09.parquet"]
        assert pq.read_table(made[0]).column("ax").to_pylist() == [1.0, 2.0, 3.0]

    def test_late_rows_are_written_with_the_hours_before_a_newer_one(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu", batch_rows=100)
        writer.append(reading(T0 + HOUR, ax=1))
        writer.append(reading(T0, ax=2))

        made = writer.append(reading(T0 + 2 * HOUR, ax=3))

        assert [p.name for p in made] == ["08.parquet", "09.parquet"]
        assert writer.pending == 1

    def test_a_full_batch_across_hours_writes_everything_pending(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu", batch_rows=3)
        writer.append(reading(T0 + HOUR, ax=1))
        writer.append(reading(T0, ax=2))

        made = writer.append(reading(T0 + 1, ax=3))

        assert [p.name for p in made] == ["08.parquet", "09.parquet"]
        assert writer.pending == 0

    def test_a_file_is_whole_or_absent(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0, ax=1))
        (made,) = writer.flush()

        assert not list(made.parent.glob("*.tmp"))

    def test_rows_are_filed_as_the_decision_says(self) -> None:
        kept = normalise({"ts": T0, "n": 3, "f": 2.5, "b": True, "s": "x", "nested": {"a": [1]}})

        assert kept == {"ts": T0, "n": 3.0, "f": 2.5, "b": True, "s": "x", "nested": '{"a":[1]}'}
        with pytest.raises(DataError, match="no event time"):
            normalise({"x": 1})


def late(ts: float, arrived: float, **fields: object) -> dict[str, object]:
    """A reading that happened at ``ts`` and arrived at ``arrived``: sent late, backfilled or replayed."""
    return {"ts": ts, "arrived": arrived, "time_source": FROM_PAYLOAD, **fields}


class TestByArrival:
    def test_rows_are_taken_by_when_they_arrived_oldest_event_first(self, root: Path) -> None:
        now = time.time()
        writer = Writer(root, "shadow/imu")
        writer.append(late(T0 + 3 * HOUR, now - 60, n=0))  # arrived before the window
        writer.append(late(T0 + 2 * HOUR, now + 1, n=1))
        writer.append(late(T0, now + 2, n=2))  # a day's backlog, sent last
        writer.append(late(T0 + HOUR, now + 30, n=3))  # arrived after the window
        writer.flush()

        table = arrived_in(root, "shadow/imu", now, now + 10)

        assert table.column("n").to_pylist() == [2.0, 1.0]

    def test_a_file_whose_time_reads_a_little_before_the_window_is_still_read(
        self, root: Path
    ) -> None:
        now = time.time()
        writer = Writer(root, "shadow/imu")
        writer.append(late(T0, now + 1, n=1))
        writer.flush()
        (path,) = writer.written
        # Written after the window opened, stamped by a coarser clock a moment before it.
        os.utime(path, (now - 1, now - 1))

        assert arrived_in(root, "shadow/imu", now, now + 10).column("n").to_pylist() == [1.0]

    def test_a_file_closed_before_the_window_is_not_read(self, root: Path) -> None:
        now = time.time()
        writer = Writer(root, "shadow/imu")
        writer.append(late(T0, now + 1, n=1))
        writer.flush()
        (path,) = writer.written
        # Closed before the window opened: nothing in it can have arrived since.
        os.utime(path, (now - 3600, now - 3600))

        assert files_written_since(root, "shadow/imu", now) == []
        assert arrived_in(root, "shadow/imu", now, now + 10).num_rows == 0

    def test_a_file_without_arrival_times_is_left_out(self, root: Path) -> None:
        path = hour_dir(root, "shadow/imu", T0) / "09.parquet"
        path.parent.mkdir(parents=True)
        pq.write_table(EMPTY_SCHEMA.empty_table().drop_columns(["arrived"]), path)

        assert arrived_in(root, "shadow/imu", 0, time.time() + 10).num_rows == 0

    def test_nothing_is_an_empty_frame_and_a_backwards_window_reads_nothing(
        self, root: Path
    ) -> None:
        now = time.time()
        writer = Writer(root, "shadow/imu")
        writer.append(late(T0, now + 1, n=1))
        writer.flush()

        assert arrived_in(root, "shadow/none", now, now + 10).schema == EMPTY_SCHEMA
        assert arrived_in(root, "shadow/imu", now + 10, now).num_rows == 0

    @pytest.mark.parametrize(("start", "end"), [(T0, 1e20), (-1.0, T0), (T0, math.inf)])
    def test_a_window_no_date_holds_is_refused(self, root: Path, start: float, end: float) -> None:
        with pytest.raises(DataError, match="Unix seconds"):
            arrived_in(root, "shadow/imu", start, end)

    def test_a_file_that_vanishes_while_looked_at_is_left_out(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = Writer(root, "shadow/imu")
        writer.append(late(T0, time.time(), n=1))
        writer.flush()
        (kept,) = writer.written
        gone = kept.with_name("09.parquet")
        # Listed, then removed before it is looked at (retention pruning beside the read).
        monkeypatch.setattr(data_files, "hours_of", lambda *_: [(hour_start(T0), [gone, kept])])

        assert files_written_since(root, "shadow/imu", 0) == [kept]


class TestTheFrame:
    def test_a_window_takes_the_rows_inside_it_oldest_first(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu")
        for offset in (HOUR, 10, 0, 2 * HOUR):
            writer.append(reading(T0 + offset, ax=offset))
        writer.flush()

        table = frame(root, "sensors/imu", T0 + 5, T0 + 2 * HOUR)

        assert table.column("ax").to_pylist() == [10.0, HOUR]
        assert table.column("time_source").to_pylist() == [FROM_PAYLOAD, FROM_PAYLOAD]

    def test_columns_a_later_file_added_are_null_in_the_earlier_rows(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0, ax=1))
        writer.flush()
        writer.append(reading(T0 + 1, ax=2, ay=9))
        writer.flush()

        table = frame(root, "sensors/imu", T0, T0 + 10)

        assert table.column("ay").to_pylist() == [None, 9.0]
        narrowed = frame(root, "sensors/imu", T0, T0 + 10, columns=["ay"])
        assert narrowed.column_names == ["ts", "ay"]

    def test_a_column_of_different_types_in_different_hours_is_read_as_text(
        self, root: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0, level=0.5, ax=1))
        writer.flush()
        writer.append(reading(T0 + HOUR, level="high", ax=2))
        writer.append(reading(T0 + HOUR + 1, level=None, ax=3))
        writer.flush()

        table = frame(root, "sensors/imu", T0, T0 + 2 * HOUR)

        assert table.column("level").to_pylist() == ["0.5", "high", None]
        assert table.column("ax").to_pylist() == [1.0, 2.0, 3.0]
        assert "level hold different types" in caplog.text

    def test_a_type_clash_is_read_beside_a_field_only_one_hour_has(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0, level=0.5, ax=1))
        writer.flush()
        writer.append(reading(T0 + HOUR, level="high", ay=2))
        writer.flush()

        table = frame(root, "sensors/imu", T0, T0 + 2 * HOUR)

        assert table.column("level").to_pylist() == ["0.5", "high"]
        assert table.column("ax").to_pylist() == [1.0, None]
        assert table.column("ay").to_pylist() == [None, 2.0]

    def test_a_window_with_nothing_is_an_empty_frame_with_the_fixed_columns(
        self, root: Path
    ) -> None:
        table = frame(root, "sensors/none", T0, T0 + 10)

        assert table.num_rows == 0
        assert table.schema == EMPTY_SCHEMA
        assert files_for(root, "sensors/none", T0, T0 + 10) == []

    @pytest.mark.parametrize(("start", "end"), [(T0, 1e20), (-1.0, T0), (T0, math.inf)])
    def test_a_window_no_date_holds_is_refused_rather_than_overflowing(
        self, root: Path, start: float, end: float
    ) -> None:
        with pytest.raises(DataError, match="Unix seconds"):
            files_for(root, "sensors/imu", start, end)

    def test_only_the_hours_the_window_overlaps_are_read(self, root: Path) -> None:
        writer = Writer(root, "sensors/imu")
        for offset in (0, HOUR, 2 * HOUR, 25 * HOUR):
            writer.append(reading(T0 + offset, ax=offset))
        writer.flush()

        names = [p.name for p in files_for(root, "sensors/imu", T0 + HOUR, T0 + 2 * HOUR + 1)]

        assert names == ["09.parquet", "10.parquet"]


class TestReadingsThatDiffer:
    """What a device sends changes from one reading to the next; no reading is lost for it."""

    @pytest.mark.parametrize(
        ("values", "kept"),
        [
            ([21.5, "unavailable", 22], ["21.5", "unavailable", "22.0"]),
            (["on", 1.0], ["on", "1.0"]),
            ([True, 2], ["True", "2.0"]),
            ([2, True, None], ["2.0", "True", None]),
            ([None, 3], [None, 3.0]),
            ([None, None], [None, None]),
        ],
    )
    def test_a_field_of_several_types_is_text(
        self, root: Path, values: list[object], kept: list[object]
    ) -> None:
        writer = Writer(root, "sensors/imu")
        for i, value in enumerate(values):
            writer.append(reading(T0 + i, level=value, ax=i))
        writer.flush()

        table = frame(root, "sensors/imu", T0, T0 + 10)

        assert table.column("level").to_pylist() == kept
        assert table.column("ax").to_pylist() == [float(i) for i in range(len(values))]

    def test_a_field_the_first_reading_lacks_is_kept(self, root: Path) -> None:
        writer = Writer(root, "sensors/room")
        writer.append(reading(T0, temperature=20))
        writer.append(reading(T0 + 1, humidity=40))
        writer.flush()

        table = frame(root, "sensors/room", T0, T0 + 10)

        assert table.column("temperature").to_pylist() == [20.0, None]
        assert table.column("humidity").to_pylist() == [None, 40.0]

    def test_text_no_file_can_hold_does_not_keep_the_others_from_theirs(self, root: Path) -> None:
        writer = Writer(root, "sensors/room")
        writer.append(reading(T0, **{"name": "half \ud83d", "odd \ud83d": 1}))
        writer.append(reading(T0 + 1, name="whole"))
        writer.flush()

        table = frame(root, "sensors/room", T0, T0 + 10)

        assert table.column("name").to_pylist() == ["half ?", "whole"]


class _Disk:
    """Stands in for the disk under `write_rows`: full until it is told otherwise."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.full = True
        self.tries = 0
        self._write = parquet.pq.write_table
        monkeypatch.setattr(parquet.pq, "write_table", self.write)

    def write(self, table: Any, where: Path, **options: Any) -> None:
        self.tries += 1
        if self.full:
            Path(where).write_bytes(b"part of it")
            raise OSError(errno.ENOSPC, "No space left on device")
        self._write(table, where, **options)


class TestAWriteThatFails:
    def test_its_rows_are_written_once_there_is_room(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        disk = _Disk(monkeypatch)
        writer = Writer(root, "sensors/imu")
        for offset in (0, 1, HOUR):
            writer.append(reading(T0 + offset, ax=offset))

        with pytest.raises(OSError, match="No space"):
            writer.flush()
        assert writer.pending == 3
        assert [p for p in root.rglob("*") if p.is_file()] == []

        disk.full = False
        assert len(writer.flush()) == 2
        assert writer.pending == 0
        table = frame(root, "sensors/imu", T0, T0 + 2 * HOUR)
        assert table.column("ax").to_pylist() == [0.0, 1.0, HOUR]

    def test_readings_go_on_being_taken_and_the_batch_is_not_tried_at_each(
        self, root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        disk = _Disk(monkeypatch)
        writer = Writer(root, "sensors/imu", batch_rows=2)

        for i in range(5):
            assert writer.append(reading(T0 + i, ax=i)) == []

        assert (writer.pending, disk.tries) == (5, 1)
        assert "cannot write sensors/imu" in caplog.text
        disk.full = False
        writer.flush()
        writer.append(reading(T0 + 5, ax=5))
        assert len(writer.append(reading(T0 + 6, ax=6))) == 1, "written by the batch again"

    def test_a_disk_that_stays_full_costs_the_oldest_and_says_how_many(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        disk = _Disk(monkeypatch)
        writer = Writer(root, "sensors/imu", batch_rows=2)
        held = 2 * BATCHES_HELD
        for i in range(held + 3):
            writer.append(reading(T0 + i, ax=i))

        assert (writer.pending, writer.dropped) == (held, 3)
        disk.full = False
        writer.flush()
        table = frame(root, "sensors/imu", T0, T0 + HOUR)
        assert table.column("ax").to_pylist() == [float(i) for i in range(3, held + 3)]

    def test_one_hour_that_cannot_be_written_leaves_the_others_written(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write = parquet.write_rows

        def fails_for_one(path: Path, rows: list[dict[str, object]]) -> None:
            if path.name == "08.parquet":
                raise OSError(errno.EIO, "a bad sector")
            write(path, rows)

        monkeypatch.setattr(parquet, "write_rows", fails_for_one)
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0 + HOUR, ax=2))
        writer.append(reading(T0, ax=1))

        with pytest.raises(OSError, match="bad sector"):
            writer.flush()

        assert [p.name for p in writer.written] == ["09.parquet"]
        assert writer.pending == 1

    def test_a_reading_that_arrives_during_a_write_is_kept_once(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write = parquet.write_rows
        writing, go_on = threading.Event(), threading.Event()

        def slow(path: Path, rows: list[dict[str, object]]) -> None:
            writing.set()
            assert go_on.wait(10)
            write(path, rows)

        monkeypatch.setattr(parquet, "write_rows", slow)
        writer = Writer(root, "sensors/imu")
        writer.append(reading(T0, ax=1))
        flush = threading.Thread(target=writer.flush)
        flush.start()
        assert writing.wait(10)
        late = threading.Thread(target=writer.append, args=(reading(T0 + 1, ax=2),))
        late.start()
        go_on.set()
        flush.join(10)
        late.join(10)
        writer.flush()

        table = frame(root, "sensors/imu", T0, T0 + 10)
        assert table.column("ax").to_pylist() == [1.0, 2.0]
