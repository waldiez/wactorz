# SPDX-License-Identifier: Apache-2.0
"""ScheduledAgent — first-class scheduled trigger primitive.

Fires an MQTT event at a configured schedule. Designed to be paired with a
downstream consumer (ha_actuator, dynamic agent, etc.) that subscribes to
the fire topic and performs the actual action.

This exists because LLM-generated dynamic agents kept producing broken
time-based patterns:

  # broken — checks once at startup
  async def setup(agent):
      if datetime.now().hour == 17:
          await trigger()

  # broken — busy-loop, hits framework's 120s timeout
  async def process(agent):
      while True:
          if datetime.now().hour == 17:
              await trigger()
          await asyncio.sleep(60)

  # mostly works but wasteful — polls clock 60+ times per fire
  async def process(agent):
      if datetime.now().hour == 17 and datetime.now().minute == 0:
          await trigger()

ScheduledAgent replaces all of these with a single, correct primitive that
sleeps until the next fire time, fires once, recomputes, and repeats.

Schedule spec (canonical form is a dict — easier for the LLM to emit
correctly than a cron string and easier for users to read in /rules):

  Daily:    {"type": "daily",    "at": "17:00"}
  Weekly:   {"type": "weekly",   "at": "17:00", "days": ["mon", "wed", "fri"]}
  Interval: {"type": "interval", "seconds": 1800}
  Once:     {"type": "once",     "at": "2026-05-02T17:00:00"}    # ISO-8601 local time
  Cron:     {"type": "cron",     "expr": "0 17 * * *"}            # escape hatch

Day names accepted: mon|tue|wed|thu|fri|sat|sun (lowercase, three letters).

When the agent fires, it publishes to:
    schedule/<agent-name>/fired

with payload:
    {"fired_at": "<ISO-8601 UTC>", "schedule_type": "<type>", "agent": "<name>"}

Timezone resolution:
    1. Schedule spec's optional "tz" field (e.g. "Europe/Athens")
    2. User fact "pref_timezone" if available (read from a 'timezone' kwarg
       passed at spawn time — main injects this)
    3. System local timezone

Catch-up behavior on restart:
    - "once" schedules: fire if missed within the last 5 minutes; otherwise
      the agent self-deletes silently (the moment passed long ago).
    - Recurring schedules: never catch up. Resume from the next fire time.

When it fires is worked out by `wactorz.schedules` (`ticks`), which an agent of
your own can use the same way without a scheduled agent beside it.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any, ClassVar

from ..core.actor import Actor, Message, MessageType
from ..core.topics import agent_topic
from ..schedules import (
    ScheduleError,
    _check,
    _count_from,
    _next_fire_in,
    _resolve_timezone,
    _stype,
    _ticks,
)
from .lookup import find_main_actor

__all__ = ["ScheduleError", "ScheduledAgent", "describe_schedule"]

logger: logging.Logger = logging.getLogger(__name__)

#: How long the scheduling loop waits before starting over after an error.
_ERROR_BACKOFF_S = 30


@dataclass
class _ScheduleState:
    """Mutable per-agent schedule state, persisted across restarts."""

    last_fire_iso: str | None = None  # ISO-8601 UTC, any fire, a manual one included
    last_tick_iso: str | None = None  # ISO-8601 UTC, the schedule's own fires only
    fire_count: int = 0


def _read_moment(iso: Any, zone: tzinfo | None) -> datetime | None:
    """A saved ISO-8601 moment in ``zone``; a moment saved without a zone is read as UTC.

    None for anything that is not one, so a damaged save is forgotten rather than
    stopping the schedule.
    """
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(zone)


class ScheduledAgent(Actor):
    """First-class scheduled trigger agent. See module docstring for spec format.

    Spawn-time kwargs:
        name:        actor name (e.g. "evening-lights-trigger")
        schedule:    dict — one of the schedule specs documented above
        timezone:    optional str — overrides system tz; main injects user's
                     pref_timezone here
        publish_topic: optional str — defaults to "schedule/<name>/fired"
        description: optional str — for /rules display
    """

    AVATAR_KIND: ClassVar[str] = "scheduled"

    def __init__(
        self,
        schedule: dict[str, Any] | None = None,
        timezone: str | None = None,
        publish_topic: str | None = None,
        description: str = "",
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("name", "scheduled")
        super().__init__(**kwargs)
        if not isinstance(schedule, dict):
            raise ScheduleError.not_a_dict(schedule)
        self._schedule: dict[str, Any] = dict(schedule)  # defensive copy
        self._user_tz: str | None = timezone
        self._tz: tzinfo = _resolve_timezone(self._schedule.get("tz"), timezone)
        self._publish_topic: str = publish_topic or f"schedule/{self.name}/fired"
        self.description: str = (
            description or f"Scheduled trigger ({self._schedule.get('type', '?')})"
        )

        # Checked here, so a malformed spec fails at spawn rather than at its first fire.
        try:
            _check(self._schedule, self._tz)
        except ScheduleError as e:
            raise ScheduleError.invalid(self.name, e) from e

        self._state: _ScheduleState = _ScheduleState()
        # Saved state from before manual fires were kept apart, with fires and no moment:
        # a once in that state has fired.
        self._ticked_unrecorded: bool = False
        self._loop_task: asyncio.Task[Any] | None = None
        # When the scheduling loop began: what an interval with no usable last fire counts
        # from, in the loop and in the status reply alike.
        self._loop_started: datetime | None = None

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def on_start(self) -> None:
        """Restore when the schedule last fired, and start the scheduling loop.

        A once schedule that has fired already, or whose moment is past, deletes the agent
        instead; a moment missed by no more than the catch-up window is fired first.
        """
        state = self.recall("_schedule_state") or {}
        if isinstance(state, dict):
            fields = ("last_fire_iso", "last_tick_iso", "fire_count")
            self._state = _ScheduleState(**{k: v for k, v in state.items() if k in fields})
            if state and "last_tick_iso" not in state:
                # Saved before the schedule's own fires were kept apart from manual ones:
                # every fire counted as the schedule's, and is taken as such once, here.
                self._state.last_tick_iso = self._state.last_fire_iso
                self._ticked_unrecorded = self._state.fire_count > 0
        else:
            self._state = _ScheduleState()

        if _stype(self._schedule) == "once" and await self._once_is_done():
            self.run_detached(self._self_delete(), name="self-delete")
            return

        await self._log(
            f"Scheduled agent ready. type={self._schedule.get('type')} "
            f"tz={self._tz} publishes={self._publish_topic}"
        )
        self._loop_task = asyncio.create_task(self._run_loop())

    async def _once_is_done(self) -> bool:
        """Whether a once schedule has nothing left to wait for, firing it first if it is due.

        It has fired in an earlier run, or its moment has passed: within the catch-up
        window it fires now, beyond it never. A check that fails leaves it to the loop.
        """
        try:
            now = datetime.now(self._tz)
            last = self._last_tick_local()
            if last is None and self._ticked_unrecorded:
                last = now  # fired in an earlier run that saved no moment
            due = _next_fire_in(self._schedule, now, last)
        except Exception:
            logger.exception("[%s] Once-schedule on_start error", self.name)
            return False
        if due is None:
            logger.info("[%s] One-shot fired already, or missed for good — exiting", self.name)
            return True
        if due > now:
            return False
        logger.info(
            "[%s] One-shot fire missed by %.0fs — firing now",
            self.name,
            (now - due).total_seconds(),
        )
        await self._fire(now_utc=datetime.now(UTC))
        return True

    async def on_stop(self) -> None:
        """Cancel the scheduling loop and wait for it, logging an error it ended with."""
        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            # gather rather than a bare await: the scheduling loop's own
            # CancelledError comes back as a value, so ignoring it cannot also
            # swallow a cancellation aimed at whoever called stop(). `except
            # (CancelledError, Exception)` could not tell the two apart, and
            # eating the caller's is what left a supervisor's watch loop
            # believing it had never been cancelled — a shutdown that hangs.
            (outcome,) = await asyncio.gather(self._loop_task, return_exceptions=True)
            # Reported, not dropped: gather *retrieves* the exception, so a loop
            # that died of something real would otherwise vanish at shutdown.
            # CancelledError is a BaseException, so this is a real crash only.
            if isinstance(outcome, Exception):
                logger.error("[%s] scheduling loop ended in error: %s", self.name, outcome)

    # ── Scheduling loop ────────────────────────────────────────────────────

    async def _run_loop(self) -> None:
        """Fire at each of the schedule's ticks (`wactorz.schedules`), until a once is done.

        An error starts the ticks over after a back-off, from the last fire saved and the
        same start, so an interval keeps its deadline.
        """
        self._loop_started = started = datetime.now(self._tz)
        while self.state.value not in ("stopped", "failed"):
            try:
                async for moment in _ticks(
                    self._schedule, self._tz, self._last_tick_local(), started
                ):
                    await self._fire(now_utc=moment.astimezone(UTC))
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("[%s] Loop error — backing off %ss", self.name, _ERROR_BACKOFF_S)
                await asyncio.sleep(_ERROR_BACKOFF_S)
            else:
                # Only a once ends its ticks.
                logger.info("[%s] One-shot done — self-deleting", self.name)
                self.run_detached(self._self_delete(), name="self-delete")
                return

    def _last_fire_local(self, zone: tzinfo | None) -> datetime | None:
        """The last fire of any kind, a manual one included, in ``zone``."""
        return _read_moment(self._state.last_fire_iso, zone)

    def _last_tick_local(self) -> datetime | None:
        """The schedule's own last fire, in its zone, which an interval counts from.

        A manual fire is not one: it does not move the schedule, nor end a once.
        """
        return _read_moment(self._state.last_tick_iso, self._tz)

    def _upcoming(self) -> datetime | None:
        """When the loop fires next, in the schedule's zone; None for a once that is done."""
        now = datetime.now(self._tz)
        since = _count_from(self._schedule, self._last_tick_local(), self._loop_started or now)
        return _next_fire_in(self._schedule, now, since)

    # ── Firing ─────────────────────────────────────────────────────────────

    async def _fire(self, now_utc: datetime, manual: bool = False) -> None:
        """Publish the fire event and update persisted state."""
        payload = {
            "fired_at": now_utc.isoformat(),
            "schedule_type": self._schedule.get("type", "?"),
            "agent": self.name,
            "manual": manual,
        }
        try:
            await self._mqtt_publish(self._publish_topic, payload)
            self._state.last_fire_iso = now_utc.isoformat()
            if not manual:
                self._state.last_tick_iso = now_utc.isoformat()
            self._state.fire_count += 1
            self.persist(
                "_schedule_state",
                {
                    "last_fire_iso": self._state.last_fire_iso,
                    "last_tick_iso": self._state.last_tick_iso,
                    "fire_count": self._state.fire_count,
                },
            )
            await self._log(
                f"Fired{' (manual)' if manual else ''} → {self._publish_topic} "
                f"[count={self._state.fire_count}]"
            )
        except Exception:
            logger.exception("[%s] Fire failed", self.name)

    async def _self_delete(self) -> None:
        """Remove from registry and stop. Used for completed once-schedules."""
        await asyncio.sleep(0.5)
        if self._registry:
            try:
                await self._registry.unregister(self.actor_id)
            except Exception:  # noqa: S110  # teardown; the agent is going away regardless
                pass
        # Best-effort: ask main to drop us from the spawn registry too
        if self._registry:
            main = find_main_actor(self._registry)
            if main:
                try:
                    main._remove_from_spawn_registry(self.name, actor_id=self.actor_id)
                except Exception:  # noqa: S110  # teardown; the agent is going away regardless
                    pass
        await self.stop()
        # After stop(), so the final status it publishes cannot be mistaken for
        # a schedule that is still here. This is what tells the dashboard the
        # card is gone; without it the entry outlives the agent.
        await self.withdraw_manifest()

    # ── Message handling ───────────────────────────────────────────────────

    # ── Message handling ───────────────────────────────────────────────────

    async def handle_message(self, msg: Message) -> None:
        """Supports two task types for inspection / testing:

        {"action": "trigger"} — fire NOW without advancing the schedule
        {"action": "info"}    — return current schedule + next fire info
        """
        if msg.type != MessageType.TASK:
            return
        payload = msg.payload if isinstance(msg.payload, dict) else {}
        action = (payload.get("action") or payload.get("text") or "").strip().lower()
        reply_to = msg.reply_to or msg.sender_id
        task_id = payload.get("_task_id")

        async def _reply(body: dict[str, Any]) -> None:
            if not reply_to:
                return
            r = dict(body)
            if task_id:
                r["_task_id"] = task_id
            await self.send(reply_to, MessageType.RESULT, r)

        if action in ("trigger", "fire", "fire now"):
            await self._fire(now_utc=datetime.now(UTC), manual=True)
            await _reply({"result": f"Manual trigger fired for {self.name}"})
            return

        if action in ("info", "next", "status"):
            try:
                due = self._upcoming()
                info = {
                    "name": self.name,
                    "schedule": self._schedule,
                    "tz": str(self._tz),
                    "publish_topic": self._publish_topic,
                    "next_fire": due.isoformat() if due is not None else None,
                    "last_fire": self._state.last_fire_iso,
                    "fire_count": self._state.fire_count,
                }
                await _reply({"result": info, "info": info})
            except Exception as e:
                await _reply({"error": str(e)})
            return

        await _reply({"error": f"Unknown action: {action!r}"})

    # ── Helpers ────────────────────────────────────────────────────────────

    async def _log(self, msg: str) -> None:
        logger.info("[%s] %s", self.name, msg)
        await self._mqtt_publish(
            agent_topic(self.actor_id, "logs"),
            {"type": "log", "message": msg, "timestamp": time.time()},
        )


# ── Public helpers ──────────────────────────────────────────────────────────


# ── Public helpers ──────────────────────────────────────────────────────────


def describe_schedule(schedule: dict[str, Any], tz_name: str | None = None) -> str:
    """Render a schedule dict as a short human-readable string for /rules
    and the /plans dry-run preview. Pure function — no I/O.
    """
    stype = (schedule.get("type") or "?").lower()
    tz_suffix = f" ({tz_name})" if tz_name else ""
    if stype == "daily":
        return f"every day at {schedule.get('at', '?')}{tz_suffix}"
    if stype == "weekly":
        days = schedule.get("days", [])
        days_str = ", ".join(days) if isinstance(days, list) else str(days)
        return f"every {days_str} at {schedule.get('at', '?')}{tz_suffix}"
    if stype == "interval":
        secs = schedule.get("seconds") or schedule.get("every_seconds") or "?"
        return f"every {secs} seconds"
    if stype == "once":
        return f"once at {schedule.get('at', '?')}{tz_suffix}"
    if stype == "cron":
        return f"cron {schedule.get('expr', '?')}{tz_suffix}"
    return f"<unknown schedule: {schedule!r}>"
