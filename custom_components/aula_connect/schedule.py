"""When a child's presence is next worth reading from Aula, by its institution's hours and its day."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, tzinfo

from aula_connect.api.models.module import AulaChildProfile, AulaOpeningDay

from .child_day import Plan

FALLBACK_OPEN = time(6, 0)
FALLBACK_CLOSE = time(18, 0)
"""The hours of an institution on a weekday where Aula tells none."""

ARRIVING = timedelta(minutes=5)
"""How often presence is read while a child is expected to arrive or to leave."""
PRESENT = timedelta(minutes=15)
"""How often presence is read while a child is there, away from its times."""
SELDOM = timedelta(hours=1)
"""How often presence is read while little is expected to change."""
AROUND = timedelta(minutes=30)
"""How long before and after an expected time a child is expected to arrive or leave."""
LOOK_AHEAD = 14
"""How many days ahead the next opening is looked for."""

AT_INSTITUTION = frozenset({"present", "field_trip", "sleeping", "spare_time_activity", "physical_placement"})
"""The states of a child the institution has checked in and not yet out."""
AWAY_ALL_DAY = frozenset({"gone", "absent"})
"""The states of a child that does not come back before the institution opens again."""


def hours_on(day: date, code: str, opening: Iterable[AulaOpeningDay], zone: tzinfo | None) -> tuple[datetime, datetime] | None:
    """When the institution `code` opens and closes on `day`, in `zone`; None where it is closed.
    A day Aula tells nothing of has the fallback hours on a weekday, and is closed otherwise."""
    found = next((known for known in opening if known.institution_code == code and known.day == day), None)
    if found is not None and found.closed:
        return None
    if found is not None and found.open_time is not None and found.close_time is not None:
        opens, closes = found.open_time, found.close_time
    elif day.weekday() < 5:
        opens, closes = FALLBACK_OPEN, FALLBACK_CLOSE
    else:
        return None
    return datetime.combine(day, opens, zone), datetime.combine(day, closes, zone)


def next_opening(now: datetime, code: str, opening: Iterable[AulaOpeningDay]) -> datetime:
    """When the institution `code` opens next after today; a day later where it opens on none of
    the next LOOK_AHEAD days, to look again."""
    known = list(opening)
    for ahead in range(1, LOOK_AHEAD + 1):
        hours = hours_on(now.date() + timedelta(days=ahead), code, known, now.tzinfo)
        if hours is not None:
            return hours[0]
    return now + timedelta(days=1)


def presence_due(now: datetime, child: AulaChildProfile, state: str | None, planned: Plan | None, opening: Iterable[AulaOpeningDay]) -> datetime:
    """When the child's presence is next worth reading, after it was read at `now`, its state and
    plan of today being `state` and `planned`.

    Often while it is expected to arrive or leave, less often while it is there, and not at all
    once it has gone home, until its institution opens again. A child still checked in while the
    institution is closed is read every hour until it is checked out, at night, on a weekend or a
    closed day too.
    """
    known = list(opening)
    code = child.institution_profile.institution_code
    hours = hours_on(now.date(), code, known, now.tzinfo)
    if state in AT_INSTITUTION and (hours is None or not hours[0] <= now < hours[1]):
        # Aula checks a child out by itself, late at night or early in the morning.
        return now + SELDOM if hours is None or now >= hours[1] else min(now + SELDOM, hours[0])
    if hours is None:
        return next_opening(now, code, known)
    opens, closes = hours
    if now < opens:
        return opens
    if state in AWAY_ALL_DAY:
        return next_opening(now, code, known)
    if state == "sick":
        # A sick report can be taken back in Aula's own app, and the child come after all.
        return now + SELDOM if now + SELDOM < closes else next_opening(now, code, known)
    if state in AT_INSTITUTION:
        leaves = _at(now, None if planned is None else planned["leaves_by"])
        if leaves is None:
            return now + PRESENT
        if leaves - AROUND <= now <= leaves + AROUND:
            return now + ARRIVING
        if now < leaves - AROUND:
            return min(now + PRESENT, leaves - AROUND)
        return now + PRESENT
    if now >= closes:
        return next_opening(now, code, known)
    arrives = _at(now, None if planned is None else planned["entry"])
    if arrives is None:
        return now + PRESENT
    return now + ARRIVING if now <= arrives + AROUND else now + SELDOM


def _at(now: datetime, at: str | None) -> datetime | None:
    return None if at is None else datetime.combine(now.date(), time.fromisoformat(at), now.tzinfo)
