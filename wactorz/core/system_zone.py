# SPDX-License-Identifier: Apache-2.0
"""The zone this machine is set to, for a time that names no other."""

from datetime import UTC, datetime, timedelta, tzinfo


class SystemZone(tzinfo):
    """This machine's zone, with the rules by which its clocks change.

    ``datetime.now().astimezone().tzinfo`` is only the offset in force at that
    moment: a time worked out in it for the other side of a change is an hour out.
    """

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        """How far the machine's clock is ahead of UTC at ``dt``, a wall-clock time."""
        return None if dt is None else dt.replace(tzinfo=None).astimezone().utcoffset()

    def dst(self, dt: datetime | None) -> timedelta | None:
        """Not known: the platform gives the whole offset, not the part that is summer time."""
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        """What the machine calls its zone at ``dt``."""
        return None if dt is None else dt.replace(tzinfo=None).astimezone().tzname()

    def fromutc(self, dt: datetime) -> datetime:
        """The wall-clock time of ``dt``, whose fields are in UTC, marked when it is a repeated one."""
        there = dt.replace(tzinfo=UTC).astimezone()
        wall = there.replace(tzinfo=self)
        return wall if wall.utcoffset() == there.utcoffset() else wall.replace(fold=1)

    def __str__(self) -> str:
        return datetime.now().astimezone().tzname() or "local"
