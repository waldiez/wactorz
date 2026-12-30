# SPDX-License-Identifier: Apache-2.0
"""When a schedule fires: check a spec, work out its next fire, and tick to each one.

A schedule is the dict a scheduled agent and a pipeline take:

    {"type": "daily",    "at": "17:00"}
    {"type": "weekly",   "at": "17:00", "days": ["mon", "wed", "fri"]}
    {"type": "interval", "seconds": 1800}       # or "every_seconds", or "every": "30m"
    {"type": "once",     "at": "2026-05-02T17:00:00"}
    {"type": "cron",     "expr": "0 17 * * *"}  # or "expression"; needs the `cron` extra

Any of them may name a zone, ``"tz": "Europe/Athens"``. Day names are three letters
(``mon`` to ``sun``) or spelled out, in any case.

`check_schedule` says whether a spec can run, `next_fire` when it fires next, and
`ticks` waits for each fire in turn, for an agent that acts on a schedule without a
scheduled agent beside it to tick it::

    async for moment in ticks({"type": "daily", "at": "07:30", "tz": "Europe/Athens"}):
        await start_run(moment)

**Zones.** A spec's ``tz`` comes first, then the ``timezone`` a call is given, then the
system's zone. A zone that is not known is logged as a warning naming the zone used in
its place, and the schedule runs at that zone's hours rather than being refused: a
caller that wants a misspelled zone refused checks the name itself before it gets here.

**When the clocks change.** A time of day keeps to the wall clock on both sides of a change.
On the night the clocks go back, a time that comes twice fires the first time only; on the
night they go forward, one that is skipped fires as much later as the clocks moved, or for
a cron expression as they move. A cron expression for every hour runs in both of the
repeated hours, as an interval does.

**Recurring schedules never catch up.** A fire missed while nothing was running is not
made up for: a daily or weekly schedule, or a cron one, waits for its next time on the
clock, and an interval counts a whole interval from the start. A ``once`` that was
missed by no more than a few minutes still fires, at once; one missed by more never
does.

**Waits are bounded.** `ticks` sleeps a few minutes at most before working the next fire
out again, so a change to or from summer time, a clock that is set, or a laptop that
sleeps cannot strand it. An interval keeps its deadline across those wakes, counted from
the last fire.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from .core.system_zone import SystemZone

__all__ = ["ScheduleError", "check_schedule", "next_fire", "ticks"]

logger: logging.Logger = logging.getLogger(__name__)

#: Python's datetime.weekday(): Monday is 0, Sunday is 6. Full names are taken too,
#: since a model writing a schedule sometimes spells them out.
_DAY_NAMES = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

#: The longest `ticks` sleeps before working the next fire out again. Short enough to
#: notice a clock change soon, long enough that the wakes cost nothing.
_MAX_SLEEP_S = 300.0

#: How late a `once` may still fire: a system that was down at the moment and comes
#: back within this window fires it at once. Beyond it, the moment is gone.
_ONESHOT_CATCHUP_S = 300.0


class ScheduleError(ValueError):
    """A schedule that cannot be run, and why.

    A `ValueError`, because a spawner reports a ValueError as rejected input
    rather than as a failure to start.
    """

    @classmethod
    def not_a_dict(cls, schedule: Any) -> "ScheduleError":
        """The error for a ``schedule`` given as something other than a dict."""
        return cls(f"A schedule must be a dict, got {type(schedule).__name__}")

    @classmethod
    def invalid(cls, name: str, exc: Exception) -> "ScheduleError":
        """The error for agent ``name``'s schedule being refused, with the reason in ``exc``."""
        return cls(f"Invalid schedule for {name}: {exc}")

    @classmethod
    def cannot_run(cls, exc: Exception) -> "ScheduleError":
        """The error for a spec whose parts could not be read, with the reason in ``exc``."""
        return cls(f"Invalid schedule: {exc}")

    @classmethod
    def unknown_type(cls, stype: Any) -> "ScheduleError":
        """The error for a schedule type ``stype`` that is none of the known ones."""
        return cls(
            f"Unknown schedule type: {stype!r}. Use one of: daily, weekly, interval, once, cron."
        )

    @classmethod
    def daily_without_at(cls) -> "ScheduleError":
        """The error for a daily schedule with no time of day."""
        return cls("daily schedule requires 'at' (e.g. '17:00')")

    @classmethod
    def weekly_without_at(cls) -> "ScheduleError":
        """The error for a weekly schedule with no time of day."""
        return cls("weekly schedule requires 'at'")

    @classmethod
    def weekly_without_days(cls) -> "ScheduleError":
        """The error for a weekly schedule with no days."""
        return cls("weekly schedule requires non-empty 'days' list")

    @classmethod
    def once_without_at(cls) -> "ScheduleError":
        """The error for a once schedule with no moment."""
        return cls("once schedule requires 'at' (ISO-8601 datetime)")

    @classmethod
    def cron_without_expr(cls) -> "ScheduleError":
        """The error for a cron schedule with no expression."""
        return cls("cron schedule requires 'expr' (e.g. '0 17 * * *')")

    @classmethod
    def not_hhmm(cls, at: str) -> "ScheduleError":
        """The error for a time of day ``at`` that is not ``HH:MM``."""
        return cls(f"Time string must be HH:MM, got {at!r}")

    @classmethod
    def time_out_of_range(cls, at: str) -> "ScheduleError":
        """The error for a time of day ``at`` with an hour or minute out of range."""
        return cls(f"Time out of range: {at!r}")

    @classmethod
    def unknown_day(cls, day: str) -> "ScheduleError":
        """The error for a ``day`` that is none of the days of the week."""
        return cls(f"Unknown day: {day!r} (use mon|tue|wed|thu|fri|sat|sun)")

    @classmethod
    def interval_not_positive(cls, seconds: int) -> "ScheduleError":
        """The error for an interval of ``seconds`` that is not above zero."""
        return cls(f"interval seconds must be positive, got {seconds}")

    @classmethod
    def interval_not_a_number(cls, seconds: Any) -> "ScheduleError":
        """The error for an interval given ``seconds`` that is not a whole number."""
        return cls(f"interval schedule requires 'seconds' (int), got {seconds!r}")

    @classmethod
    def once_not_iso(cls, at: str) -> "ScheduleError":
        """The error for a once schedule's ``at`` that is not an ISO-8601 moment."""
        return cls(f"once schedule 'at' must be ISO-8601 (YYYY-MM-DDTHH:MM:SS), got {at!r}")

    @classmethod
    def no_croniter(cls) -> "ScheduleError":
        """The error for a cron schedule without the ``croniter`` package, saying how to do
        without it.
        """
        return cls(
            "Cron schedules require the 'croniter' package. Install with "
            "`pip install 'wactorz[cron]'`, OR use a structured schedule "
            "({'type': 'daily', 'at': '17:00'}) instead — the structured "
            "form covers most cases and is preferred."
        )

    @classmethod
    def bad_cron(cls, expr: str, exc: Exception) -> "ScheduleError":
        """The error for a cron expression ``expr`` that ``croniter`` refuses, with the reason in
        ``exc``.
        """
        return cls(f"Invalid cron expression {expr!r}: {exc}")

    @classmethod
    def naive_now(cls, now: datetime) -> "ScheduleError":
        """The error for a ``now`` with no zone, which names no moment."""
        return cls(f"now must carry a zone (datetime.now(UTC), for one), got {now.isoformat()}")

    @classmethod
    def naive_last(cls, last: datetime) -> "ScheduleError":
        """The error for a previous fire ``last`` with no zone, which names no moment."""
        return cls(f"last must carry a zone, got {last.isoformat()}")


# ── The public calls ─────────────────────────────────────────────────────────


def check_schedule(spec: Any, *, timezone: str | None = None) -> None:
    """Refuse a schedule that cannot run, with a `ScheduleError` saying why.

    Everything a fire needs is checked: the type, its fields, a ``once``'s moment, a cron
    expression (and that ``croniter`` is installed for one). ``timezone`` is the zone to
    use when the spec names none. A zone that is not known is not refused: it is logged,
    naming the zone used instead.
    """
    if not isinstance(spec, dict):
        raise ScheduleError.not_a_dict(spec)
    _check(spec, _resolve_timezone(spec.get("tz"), timezone))


def next_fire(
    spec: dict[str, Any],
    now: datetime,
    last: datetime | None = None,
    *,
    timezone: str | None = None,
) -> datetime | None:
    """When ``spec`` fires next after ``now``, in the schedule's zone; None if never again.

    ``now`` and ``last``, the previous fire if there was one, carry a zone. An interval
    counts from ``last``, or from ``now`` without it, so a ``last`` more than an interval
    ago gives a moment already past: overdue, to fire at once. A ``once`` gives its moment
    while it is ahead or missed by no more than a few minutes (so it, too, may be past),
    and None once it has fired (``last`` given) or was missed by more. Raises
    `ScheduleError` as `check_schedule` does.
    """
    if now.tzinfo is None:
        raise ScheduleError.naive_now(now)
    if last is not None and last.tzinfo is None:
        raise ScheduleError.naive_last(last)
    if not isinstance(spec, dict):
        raise ScheduleError.not_a_dict(spec)
    zone = _resolve_timezone(spec.get("tz"), timezone)
    return _guarded(_next_fire_in, spec, now.astimezone(zone), last)


async def ticks(
    spec: dict[str, Any],
    last: datetime | None = None,
    *,
    timezone: str | None = None,
) -> AsyncIterator[datetime]:
    """Sleep to each fire of ``spec`` and yield the moment it fired, in the schedule's zone.

    ``last`` is the previous fire, if there was one (from a run before a restart). The
    spec is checked first, so a schedule that cannot run raises `ScheduleError` before
    any wait. A ``once`` yields at most once and ends; the others never end. What is done
    with each moment happens between ticks: a slow consumer delays the next fire, and an
    interval counts from the moment yielded.
    """
    if last is not None and last.tzinfo is None:
        raise ScheduleError.naive_last(last)
    check_schedule(spec, timezone=timezone)
    zone = _resolve_timezone(spec.get("tz"), timezone, warn=False)
    async for moment in _ticks(spec, zone, last, datetime.now(zone)):
        yield moment


# ── What the calls share with the scheduled agent ───────────────────────────


def _check(spec: dict[str, Any], zone: tzinfo) -> None:
    """Refuse ``spec`` if it cannot run in ``zone``: its next fire is worked out once."""
    _guarded(_next_fire_local, spec, datetime.now(zone), None)


def _guarded(compute: Any, spec: dict[str, Any], *args: Any) -> Any:
    """``compute(spec, *args)``, with a spec's unreadable parts raised as `ScheduleError`.

    A field of the wrong type or size (an ``at`` given as a number, a time ``"ab:cd"``, an
    interval longer than a date can hold) fails deep in the parsing with whatever the
    parser raises; a caller is promised one error.
    """
    try:
        return compute(spec, *args)
    except ScheduleError:
        raise
    except (ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise ScheduleError.cannot_run(exc) from exc


async def _ticks(
    spec: dict[str, Any], zone: tzinfo, last: datetime | None, started: datetime
) -> AsyncIterator[datetime]:
    """`ticks` with the zone resolved and the moment an interval counts from given.

    Each wake works the next fire out again from the same `last` and `started`, so the
    deadline stays put. Comparisons are made against a UTC now: two times in one zone are
    compared by their wall clocks, which an hour of summer time puts out.
    """
    while True:
        now_utc = datetime.now(UTC)
        due = _next_fire_in(spec, now_utc.astimezone(zone), _count_from(spec, last, started))
        if due is None:
            return
        wait_s = (due - now_utc).total_seconds()
        if wait_s > 0:
            await asyncio.sleep(min(wait_s, _MAX_SLEEP_S))
            if datetime.now(UTC) < due:
                continue
        last = datetime.now(zone)
        yield last


def _count_from(spec: dict[str, Any], last: datetime | None, started: datetime) -> datetime | None:
    """The moment an interval counts its next fire from; ``last`` for any other schedule.

    The last fire, while its next one is still ahead of ``started``; otherwise
    ``started`` itself. A fire missed while nothing ran is not caught up: the first one
    comes a whole interval after the start.
    """
    if _stype(spec) != "interval":
        return last
    interval = timedelta(seconds=_interval_seconds(spec))
    if last is not None and last.astimezone(UTC) + interval > started.astimezone(UTC):
        return last
    return started


def _next_fire_in(
    spec: dict[str, Any], now_local: datetime, last: datetime | None
) -> datetime | None:
    """The next fire after ``now_local``, in its zone, or None for a ``once`` that is done.

    ``last`` is what an interval counts from; a ``once`` with one has fired.
    """
    if _stype(spec) == "once":
        if last is not None:
            return None
        at = _next_fire_local(spec, now_local, None)
        if (now_local.astimezone(UTC) - at.astimezone(UTC)).total_seconds() > _ONESHOT_CATCHUP_S:
            return None
        return at
    return _next_fire_local(spec, now_local, last)


def _stype(spec: dict[str, Any]) -> str:
    """The schedule's type, as the spec spells it in any case."""
    return str(spec.get("type") or "").strip().lower()


def _next_fire_local(spec: dict[str, Any], now_local: datetime, last: datetime | None) -> datetime:
    """The next fire by the spec's type, in ``now_local``'s zone. A ``once`` gives its moment
    whether or not it has passed.
    """
    stype = _stype(spec)

    if stype == "daily":
        at = spec.get("at")
        if not at:
            raise ScheduleError.daily_without_at()
        return _next_fire_daily(now_local, at)

    if stype == "weekly":
        at = spec.get("at")
        days = spec.get("days") or []
        if not at:
            raise ScheduleError.weekly_without_at()
        return _next_fire_weekly(now_local, at, days)

    if stype == "interval":
        return _next_fire_interval(now_local, _interval_seconds(spec), last)

    if stype == "once":
        at = spec.get("at")
        if not at:
            raise ScheduleError.once_without_at()
        zone = now_local.tzinfo
        return _next_fire_once(at, zone if zone is not None else UTC)

    if stype == "cron":
        expr = spec.get("expr") or spec.get("expression")
        if not expr:
            raise ScheduleError.cron_without_expr()
        return _next_fire_cron(now_local, expr)

    raise ScheduleError.unknown_type(stype)


def _resolve_timezone(spec_tz: str | None, user_tz: str | None, *, warn: bool = True) -> tzinfo:
    """The schedule's zone: ``spec_tz``, else ``user_tz``, else the system's, else UTC.

    A name that is not a known zone is passed over, and with ``warn`` the warning names
    the zone used in its place.
    """
    unknown: list[str] = []
    zone: tzinfo | None = None
    for candidate in (spec_tz, user_tz):
        if not candidate:
            continue
        try:
            zone = ZoneInfo(candidate)
            break
        except Exception:
            unknown.append(candidate)
    if zone is None:
        zone = SystemZone()
    if unknown and warn:
        logger.warning(
            "[schedules] Unknown timezone %s: using %s",
            ", ".join(repr(name) for name in unknown),
            zone,
        )
    return zone


def _parse_hhmm(at: str) -> tuple[int, int]:
    """Parse 'HH:MM' (or 'HH:MM:SS' — seconds dropped). Raises ValueError."""
    parts = at.strip().split(":")
    if len(parts) < 2:
        raise ScheduleError.not_hhmm(at)
    h = int(parts[0])
    m = int(parts[1])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ScheduleError.time_out_of_range(at)
    return h, m


def _wall_clock(day: date, h: int, m: int, zone: tzinfo | None) -> datetime:
    """The moment the clocks of ``zone`` show ``h:m`` on ``day``.

    The first of the two where they show it twice, and where they skip it, as
    much later as they moved.
    """
    there = datetime.combine(day, time(h, m), tzinfo=zone)
    return there.astimezone(UTC).astimezone(zone)


def _is_after(moment: datetime, now: datetime) -> bool:
    """Whether ``moment`` is later than ``now``, by UTC.

    Two times in one zone are compared by their wall clocks, which show the
    same hour twice on the night they go back.
    """
    return moment.astimezone(UTC) > now.astimezone(UTC)


def _next_fire_daily(now_local: datetime, at: str) -> datetime:
    """Next fire time for a daily schedule, in the same tz as now_local."""
    h, m = _parse_hhmm(at)
    today = now_local.date()
    candidate = _wall_clock(today, h, m, now_local.tzinfo)
    if _is_after(candidate, now_local):
        return candidate
    return _wall_clock(today + timedelta(days=1), h, m, now_local.tzinfo)


def _next_fire_weekly(now_local: datetime, at: str, days: list[str]) -> datetime:
    """Next fire time for a weekly schedule. days is a list of day-name strings.
    Picks the soonest matching weekday at or after `at` time.
    """
    if not days:
        raise ScheduleError.weekly_without_days()
    h, m = _parse_hhmm(at)
    day_nums = set()
    for d in days:
        key = d.strip().lower()
        if key not in _DAY_NAMES:
            raise ScheduleError.unknown_day(d)
        day_nums.add(_DAY_NAMES[key])

    # Each named day's next time after now; the soonest wins.
    return min(
        (_next_on_weekday(now_local, day, h, m) for day in day_nums),
        key=lambda moment: moment.astimezone(UTC),
    )


def _next_on_weekday(now_local: datetime, weekday: int, h: int, m: int) -> datetime:
    """The next ``h:m`` on ``weekday`` after ``now_local``: this week's, or next week's."""
    day = now_local.date() + timedelta(days=(weekday - now_local.weekday()) % 7)
    candidate = _wall_clock(day, h, m, now_local.tzinfo)
    if _is_after(candidate, now_local):
        return candidate
    return _wall_clock(day + timedelta(days=7), h, m, now_local.tzinfo)


def _next_fire_interval(now_local: datetime, seconds: int, since: datetime | None) -> datetime:
    """Next fire time for an interval schedule: `seconds` after `since`, or after now without it.

    The result may be at or before `now_local`: an overdue fire, due at once. Which moment
    to count from (the last fire, or when the agent started) is the caller's choice, and it
    must stay the same across wakes: counting from now on every wake would move the deadline
    ahead of the clock for good.
    """
    if seconds <= 0:
        raise ScheduleError.interval_not_positive(seconds)
    # Added in UTC: added to a zoned time, a timedelta moves its wall clock, and an hour
    # across the change from summer time would be two hours, or none.
    fire = (since or now_local).astimezone(UTC) + timedelta(seconds=seconds)
    return fire.astimezone(now_local.tzinfo)


def _interval_seconds(spec: dict[str, Any]) -> int:
    """The seconds between an interval schedule's fires, from any of the forms it accepts."""
    secs = spec.get("seconds") or spec.get("every_seconds")
    if secs is None:
        # Allow {"every": "30m"} as a convenience
        every = spec.get("every", "")
        secs = _parse_duration(every) if every else None
    if not isinstance(secs, (int, float)):
        raise ScheduleError.interval_not_a_number(secs)
    return int(secs)


def _next_fire_once(at: str, zone: tzinfo) -> datetime:
    """Parse an ISO-8601 datetime as the one-shot fire time.
    The string is interpreted in `zone` if it has no zone info itself.
    """
    try:
        dt = datetime.fromisoformat(at.strip())
    except ValueError as e:
        raise ScheduleError.once_not_iso(at) from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    return dt


def _next_fire_cron(now_local: datetime, expr: str) -> datetime:
    """Cron expression — supported only if `croniter` is installed.
    Falls back to ValueError if not, with a hint to use structured form.
    """
    try:
        from croniter import croniter  # optional dependency: the `cron` extra
    except ImportError as e:
        raise ScheduleError.no_croniter() from e
    try:
        return _first_after(croniter(expr, now_local), now_local)
    except Exception as e:
        raise ScheduleError.bad_cron(expr, e) from e


def _first_after(cron: Any, now_local: datetime) -> datetime:
    """The first fire of ``cron``, a croniter, that is after ``now_local``.

    One in the second of two repeated hours counts only for an expression that
    runs every hour: any other has run in the first.
    """
    every_hour = cron.expanded[1] == ["*"]
    fire = cron.get_next(datetime)
    # `fold` marks the second time the clocks show an hour.
    while not _is_after(fire, now_local) or (fire.fold and not every_hour):
        fire = cron.get_next(datetime)
    return fire


def _parse_duration(s: str) -> int | None:
    """Parse '30s', '5m', '2h', '1d' to seconds. Returns None on failure.
    Used as a convenience input format for interval schedules.
    """
    if not s:
        return None
    s = s.strip().lower()
    try:
        if s.endswith("s"):
            return int(float(s[:-1]))
        if s.endswith("m"):
            return int(float(s[:-1]) * 60)
        if s.endswith("h"):
            return int(float(s[:-1]) * 3600)
        if s.endswith("d"):
            return int(float(s[:-1]) * 86400)
        return int(float(s))
    except ValueError:
        return None
