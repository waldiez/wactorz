# SPDX-License-Identifier: Apache-2.0
"""`wactorz.schedules`: checking a spec, its next fire, and ticking to each one."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from tests.waiting import PATIENCE_S
from wactorz import schedules
from wactorz.core.system_zone import SystemZone
from wactorz.errors import ScheduleError
from wactorz.schedules import check_schedule, next_fire, ticks

ATHENS = ZoneInfo("Europe/Athens")
# A Wednesday in summer time: Athens is three hours ahead of UTC.
WED_NOON = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)


async def _all(spec: dict[str, Any], last: datetime | None = None) -> list[datetime]:
    """Every moment ``ticks`` yields, for a schedule that ends."""
    return [moment async for moment in ticks(spec, last)]


class TestCheckSchedule:
    @pytest.mark.parametrize(
        "spec",
        [
            {"type": "daily", "at": "17:00"},
            {"type": "weekly", "at": "08:30", "days": ["mon", "Friday"]},
            {"type": "interval", "seconds": 900},
            {"type": "interval", "every": "15m"},
            {"type": "once", "at": "2000-01-01T00:00:00"},
            {"type": "DAILY", "at": "17:00", "tz": "Europe/Athens"},
        ],
    )
    def test_a_spec_that_can_run_passes(self, spec: dict[str, Any]) -> None:
        check_schedule(spec)

    @pytest.mark.parametrize(
        ("spec", "message"),
        [
            ("daily at five", "must be a dict"),
            ({"type": "hourly"}, "Unknown schedule type"),
            ({"type": "daily"}, "requires 'at'"),
            ({"type": "daily", "at": "25:00"}, "out of range"),
            ({"type": "daily", "at": "ab:cd"}, "Invalid schedule"),
            ({"type": "daily", "at": 1700}, "Invalid schedule"),
            ({"type": "weekly", "at": "08:00", "days": ["funday"]}, "Unknown day"),
            ({"type": "interval", "seconds": -5}, "must be positive"),
            ({"type": "interval", "every": "soon"}, "requires 'seconds'"),
            ({"type": "interval", "seconds": 10**20}, "Invalid schedule"),
            ({"type": "once", "at": "next tuesday"}, "ISO-8601"),
            ({"type": "cron"}, "requires 'expr'"),
        ],
    )
    def test_a_spec_that_cannot_run_is_refused_with_the_reason(
        self, spec: Any, message: str
    ) -> None:
        with pytest.raises(ScheduleError, match=message) as refused:
            check_schedule(spec)

        assert isinstance(refused.value, ValueError)

    def test_an_unknown_zone_is_not_refused_and_the_zone_used_is_named(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="wactorz.schedules"):
            check_schedule(
                {"type": "daily", "at": "17:00", "tz": "Europe/Athen"}, timezone="Europe/Athens"
            )

        assert "Unknown timezone 'Europe/Athen': using Europe/Athens" in caplog.text


class TestNextFire:
    def test_a_daily_fire_is_at_its_hour_in_the_specs_zone(self) -> None:
        fire = next_fire({"type": "daily", "at": "17:00", "tz": "Europe/Athens"}, WED_NOON)

        assert fire == datetime(2026, 8, 19, 17, 0, tzinfo=ATHENS)
        assert fire is not None and fire.utcoffset() == timedelta(hours=3)

    def test_the_zone_given_serves_a_spec_that_names_none(self) -> None:
        fire = next_fire({"type": "daily", "at": "17:00"}, WED_NOON, timezone="Europe/Athens")

        assert fire == datetime(2026, 8, 19, 14, 0, tzinfo=UTC)

    def test_an_interval_counts_from_the_last_fire_even_when_that_is_overdue(self) -> None:
        last = WED_NOON - timedelta(hours=2)

        assert next_fire({"type": "interval", "seconds": 60}, WED_NOON) == WED_NOON + timedelta(
            seconds=60
        )
        assert next_fire({"type": "interval", "seconds": 60}, WED_NOON, last) == last + timedelta(
            seconds=60
        )

    def test_an_hour_across_the_end_of_summer_time_is_an_hour(self) -> None:
        """Added to a zoned time, an hour would move the wall clock and wait two."""
        # 03:30 on the night Athens goes back from 04:00 to 03:00, the first time round.
        last = datetime(2026, 10, 25, 3, 30, tzinfo=ATHENS)
        spec = {"type": "interval", "seconds": 3600, "tz": "Europe/Athens"}

        fire = next_fire(spec, last, last)

        assert fire is not None
        assert fire.astimezone(UTC) - last.astimezone(UTC) == timedelta(hours=1)

    @pytest.mark.parametrize(
        ("missed_by", "expected"),
        [
            (timedelta(seconds=-60), "the moment"),
            (timedelta(seconds=60), "the moment"),
            (timedelta(hours=2), None),
        ],
        ids=["ahead", "missed-a-little", "missed-a-lot"],
    )
    def test_a_once_fires_while_ahead_or_just_missed(
        self, missed_by: timedelta, expected: str | None
    ) -> None:
        at = WED_NOON - missed_by
        spec = {"type": "once", "at": at.isoformat()}

        fire = next_fire(spec, WED_NOON)

        assert fire == (at if expected else None)

    def test_a_once_that_fired_does_not_fire_again(self) -> None:
        spec = {"type": "once", "at": (WED_NOON + timedelta(hours=1)).isoformat()}

        assert next_fire(spec, WED_NOON, last=WED_NOON) is None

    def test_a_time_with_no_zone_is_refused(self) -> None:
        naive = WED_NOON.replace(tzinfo=None)

        with pytest.raises(ScheduleError, match="now must carry a zone"):
            next_fire({"type": "daily", "at": "17:00"}, naive)
        with pytest.raises(ScheduleError, match="last must carry a zone"):
            next_fire({"type": "daily", "at": "17:00"}, WED_NOON, naive)

    def test_a_spec_that_cannot_run_is_refused(self) -> None:
        with pytest.raises(ScheduleError, match="requires 'at'"):
            next_fire({"type": "weekly", "days": ["mon"]}, WED_NOON)
        with pytest.raises(ScheduleError, match="must be a dict"):
            next_fire("daily", WED_NOON)  # pyright: ignore[reportArgumentType]


DAILY = {"type": "daily", "at": "03:30", "tz": "Europe/Athens"}
SUNDAY = {**DAILY, "type": "weekly", "days": ["sun"]}
CRON = {"type": "cron", "expr": "30 3 * * *", "tz": "Europe/Athens"}
CRON_SUNDAY = {**CRON, "expr": "30 3 * * sun"}
EVERY_HOUR = {**CRON, "expr": "30 * * * *"}


def _needs_what_it_uses(spec: dict[str, Any]) -> None:
    if spec["type"] == "cron":
        pytest.importorskip("croniter")


def _fires(spec: dict[str, Any], start: datetime, end: datetime) -> list[str]:
    """Every fire between two moments, in UTC, worked out anew every five minutes as `ticks` does."""
    found: list[str] = []
    now = start
    while now < end:
        due = next_fire(spec, now)
        assert due is not None
        assert due.astimezone(UTC) > now, "a fire already past would be due at once, for ever"
        now += timedelta(minutes=5)
        if due.astimezone(UTC) <= now:
            found.append(due.astimezone(UTC).strftime("%d %H:%M"))
            now = due.astimezone(UTC)
    return found


class TestWhenTheClocksChange:
    @pytest.mark.parametrize(
        ("spec", "expected"),
        [
            (DAILY, ["24 00:30", "25 00:30", "26 01:30"]),
            (SUNDAY, ["25 00:30"]),
            (CRON, ["24 00:30", "25 00:30", "26 01:30"]),
            (CRON_SUNDAY, ["25 00:30"]),
        ],
        ids=["daily", "weekly", "cron", "cron, one day"],
    )
    def test_a_time_that_comes_twice_fires_the_first_time_only(
        self, spec: dict[str, Any], expected: list[str]
    ) -> None:
        # Athens goes back from 04:00 to 03:00 on 25 October, at 01:00 UTC.
        _needs_what_it_uses(spec)
        start = datetime(2026, 10, 23, 12, tzinfo=UTC)

        assert _fires(spec, start, start + timedelta(days=3)) == expected

    @pytest.mark.parametrize("spec", [DAILY, SUNDAY], ids=["daily", "weekly"])
    def test_a_time_that_is_skipped_fires_as_much_later(self, spec: dict[str, Any]) -> None:
        # Athens goes from 03:00 to 04:00 on 28 March, at 01:00 UTC: 03:30 is shown as 04:30.
        start = datetime(2027, 3, 27, 12, tzinfo=UTC)

        assert _fires(spec, start, start + timedelta(days=1)) == ["28 01:30"]
        due = next_fire(spec, start)
        assert due is not None
        assert (due.hour, due.minute) == (4, 30)

    def test_a_cron_for_every_hour_runs_in_both(self) -> None:
        _needs_what_it_uses(EVERY_HOUR)
        start = datetime(2026, 10, 24, 23, 0, tzinfo=UTC)

        assert _fires(EVERY_HOUR, start, start + timedelta(hours=4)) == [
            "24 23:30",
            "25 00:30",
            "25 01:30",
            "25 02:30",
        ]

    def test_a_cron_keeps_to_the_wall_clock_on_the_days_around(self) -> None:
        _needs_what_it_uses(CRON)
        for change in (datetime(2026, 10, 25, 1, tzinfo=UTC), datetime(2027, 3, 28, 1, tzinfo=UTC)):
            now = change - timedelta(hours=30)
            for _ in range(3):
                due = next_fire({**CRON, "expr": "0 17 * * *"}, now)
                assert due is not None
                assert (due.hour, due.minute) == (17, 0)
                now = due.astimezone(UTC)

    async def test_other_work_goes_on_in_the_repeated_hour(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        second_three_o_clock = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)

        class Clock(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:  # pyright: ignore[reportIncompatibleMethodOverride]
                return second_three_o_clock.astimezone(tz)

        waits: list[float] = []

        async def _sleep(seconds: float) -> None:
            waits.append(seconds)
            raise asyncio.CancelledError

        monkeypatch.setattr(schedules, "datetime", Clock)
        monkeypatch.setattr(schedules.asyncio, "sleep", _sleep)

        with pytest.raises(asyncio.CancelledError):
            await anext(aiter(ticks(SUNDAY)))

        assert waits == [300.0]


@pytest.mark.usefixtures("machine_in_athens")
class TestTheMachinesOwnZone:
    @pytest.mark.parametrize("spec", [DAILY, SUNDAY, CRON], ids=["daily", "weekly", "cron"])
    @pytest.mark.parametrize(
        "start", [datetime(2026, 10, 20, tzinfo=UTC), datetime(2027, 3, 24, tzinfo=UTC)]
    )
    def test_a_schedule_that_names_no_zone_follows_the_clocks(
        self, spec: dict[str, Any], start: datetime
    ) -> None:
        _needs_what_it_uses(spec)
        at_five = {**spec, **({"expr": "0 17 * * *"} if "expr" in spec else {"at": "17:00"})}
        unnamed = {key: value for key, value in at_five.items() if key != "tz"}
        end = start + timedelta(days=9)

        assert _fires(unnamed, start, end) == _fires(at_five, start, end)

    def test_the_zone_kept_from_the_start_changes_with_the_season(self) -> None:
        # An agent resolves its zone once, and runs for months.
        zone = SystemZone()

        for moment in (
            datetime(2026, 7, 1, tzinfo=UTC),
            datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
            datetime(2026, 10, 25, 1, 30, tzinfo=UTC),
            datetime(2027, 1, 1, tzinfo=UTC),
        ):
            here, there = moment.astimezone(zone), moment.astimezone(ATHENS)
            assert here.isoformat() == there.isoformat()
            assert here.fold == there.fold
            assert here.tzname() == there.tzname()
            assert here.astimezone(UTC) == moment

        assert str(zone) in ("EET", "EEST")
        assert (zone.utcoffset(None), zone.tzname(None)) == (None, None)


class TestCountFrom:
    STARTED = datetime(2026, 9, 17, 17, 0, tzinfo=UTC)

    def test_an_interval_counts_from_a_last_fire_still_ahead_of_the_start(self) -> None:
        spec = {"type": "interval", "every": "15m"}
        recent = self.STARTED - timedelta(minutes=5)
        stale = self.STARTED - timedelta(minutes=15)

        assert schedules._count_from(spec, recent, self.STARTED) == recent
        assert schedules._count_from(spec, stale, self.STARTED) == self.STARTED
        assert schedules._count_from(spec, None, self.STARTED) == self.STARTED

    def test_a_schedule_on_the_clock_keeps_its_last_fire(self) -> None:
        stale = self.STARTED - timedelta(days=3)

        assert schedules._count_from({"type": "daily", "at": "17:00"}, stale, self.STARTED) == stale


class TestTicks:
    async def test_an_interval_ticks_after_a_whole_interval(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(schedules, "_MAX_SLEEP_S", 0.01)
        before = datetime.now(UTC)
        spec = {"type": "interval", "seconds": 1, "tz": "Europe/Athens"}

        moment = await asyncio.wait_for(anext(ticks(spec)), PATIENCE_S)

        assert moment - before >= timedelta(seconds=1)
        assert moment.tzinfo == ATHENS

    async def test_each_wake_works_out_the_same_deadline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(schedules, "_MAX_SLEEP_S", 0.001)
        deadlines: list[datetime | None] = []
        real_next = schedules._next_fire_in

        def _next(spec: Any, now: datetime, last: datetime | None) -> datetime | None:
            deadlines.append(real_next(spec, now, last))
            return deadlines[-1] if len(deadlines) < 3 else None  # None ends the ticks

        monkeypatch.setattr(schedules, "_next_fire_in", _next)

        assert await _all({"type": "interval", "seconds": 3600}) == []
        assert len(deadlines) == 3
        assert len(set(deadlines)) == 1

    async def test_a_due_once_ticks_once_and_ends(self) -> None:
        at = datetime.now(UTC) - timedelta(seconds=1)

        moments = await asyncio.wait_for(_all({"type": "once", "at": at.isoformat()}), PATIENCE_S)

        assert len(moments) == 1

    async def test_a_once_that_fired_before_ends_without_a_tick(self) -> None:
        at = datetime.now(UTC) + timedelta(hours=1)

        assert await _all({"type": "once", "at": at.isoformat()}, last=datetime.now(UTC)) == []

    async def test_a_spec_that_cannot_run_is_refused_before_any_wait(self) -> None:
        with pytest.raises(ScheduleError, match="requires 'at'"):
            await anext(ticks({"type": "daily"}))

    async def test_a_last_fire_with_no_zone_is_refused(self) -> None:
        with pytest.raises(ScheduleError, match="last must carry a zone"):
            await anext(ticks({"type": "daily", "at": "17:00"}, WED_NOON.replace(tzinfo=None)))
