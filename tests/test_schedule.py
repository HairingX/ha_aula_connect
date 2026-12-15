"""Tests of when a child's presence is next worth reading."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

import pytest
from aula_connect.api.models.module import AulaDailyOverview, AulaOpeningDay, AulaPresenceStatus

from custom_components.aula_connect.schedule import hours_on, next_opening, presence_due

from .fake_aula import CHILD, SCHOOL
from .test_calendars import TZ, at

# Monday 28 December 2026; the school opens 7:00 and closes 17:00 every weekday it is told of.
HOURS = [
    AulaOpeningDay("S1", date(2026, 12, day), "general_opening_hours", time(7, 0), time(17, 0)) for day in range(28, 32)
]


def _overview(status: AulaPresenceStatus, **fields: Any) -> AulaDailyOverview:
    return AulaDailyOverview(id=1, institution_profile=SCHOOL, status=status, **fields)


def _due(now: datetime, overview: AulaDailyOverview | None, opening: list[AulaOpeningDay] | None = None) -> datetime:
    return presence_due(now, CHILD, overview, HOURS if opening is None else opening)


@pytest.mark.parametrize(
    ("now", "overview", "due"),
    [
        (at(28, 6, 0), None, at(28, 7, 0)),
        (at(28, 7, 30), _overview(AulaPresenceStatus.NOT_PRESENT, check_in_time_expected=time(8, 0)), at(28, 7, 35)),
        (at(28, 8, 40), _overview(AulaPresenceStatus.NOT_PRESENT, check_in_time_expected=time(8, 0)), at(28, 9, 40)),
        (at(28, 8, 0), _overview(AulaPresenceStatus.NOT_PRESENT), at(28, 8, 15)),
        (at(28, 17, 30), _overview(AulaPresenceStatus.NOT_PRESENT), at(29, 7, 0)),
        (at(28, 10, 0), _overview(AulaPresenceStatus.PRESENT), at(28, 10, 15)),
        (at(28, 10, 0), _overview(AulaPresenceStatus.PRESENT, check_out_time_expected=time(14, 0)), at(28, 10, 15)),
        (at(28, 13, 20), _overview(AulaPresenceStatus.PRESENT, check_out_time_expected=time(14, 0)), at(28, 13, 30)),
        (at(28, 13, 40), _overview(AulaPresenceStatus.PRESENT, check_out_time_expected=time(14, 0)), at(28, 13, 45)),
        (at(28, 14, 40), _overview(AulaPresenceStatus.PRESENT, check_out_time_expected=time(14, 0)), at(28, 14, 55)),
        (at(28, 18, 0), _overview(AulaPresenceStatus.SLEEPING), at(28, 19, 0)),
        (at(28, 23, 30), _overview(AulaPresenceStatus.PRESENT), at(29, 0, 30)),
        (at(29, 6, 30), _overview(AulaPresenceStatus.PRESENT), at(29, 7, 0)),
        (at(29, 5, 0), _overview(AulaPresenceStatus.PRESENT), at(29, 6, 0)),
        (at(28, 12, 0), _overview(AulaPresenceStatus.CHECKED_OUT), at(29, 7, 0)),
        (at(28, 12, 0), _overview(AulaPresenceStatus.REPORTED_ABSENT), at(29, 7, 0)),
        (at(28, 12, 0), _overview(AulaPresenceStatus.SICK), at(28, 13, 0)),
        (at(28, 16, 30), _overview(AulaPresenceStatus.SICK), at(29, 7, 0)),
    ],
)
def test_presence_is_read_often_around_arriving_and_leaving_and_not_at_all_after_going_home(
    now: datetime, overview: AulaDailyOverview | None, due: datetime
) -> None:
    assert _due(now, overview) == due


@pytest.mark.parametrize(
    ("now", "overview", "due"),
    [
        (at(28, 7, 30), _overview(AulaPresenceStatus.NOT_PRESENT, check_in_time_expected=time(8, 0), is_default_check_in_time_expected=True), at(28, 7, 45)),
        (at(28, 13, 40), _overview(AulaPresenceStatus.PRESENT, check_out_time_expected=time(14, 0), is_default_check_out_time_expected=True), at(28, 13, 55)),
        (at(28, 7, 30), _overview(AulaPresenceStatus.NOT_PRESENT, check_in_time_expected=time(8, 0), is_default_check_out_time_expected=True), at(28, 7, 35)),
        (at(28, 13, 40), _overview(AulaPresenceStatus.PRESENT, check_out_time_expected=time(14, 0), is_default_check_in_time_expected=True), at(28, 13, 45)),
    ],
    ids=["default_entry", "default_exit", "planned_entry_default_exit", "default_entry_planned_exit"],
)
def test_presence_is_read_often_only_around_the_times_the_family_planned_never_aula_s_defaults(
    now: datetime, overview: AulaDailyOverview, due: datetime
) -> None:
    assert _due(now, overview) == due


def test_a_closed_day_waits_for_the_next_opening() -> None:
    closed = [AulaOpeningDay("S1", date(2026, 12, 28), "closed_day", None, None), *HOURS[1:]]
    assert _due(at(28, 9, 0), None, closed) == at(29, 7, 0)


def test_a_child_still_checked_in_on_a_closed_day_is_read_every_hour_until_checked_out() -> None:
    closed = [AulaOpeningDay("S1", date(2026, 12, 28), "closed_day", None, None), *HOURS[1:]]
    assert _due(at(28, 9, 0), _overview(AulaPresenceStatus.PRESENT), closed) == at(28, 10, 0)
    assert _due(at(2, 3, 0, month=1, year=2027), _overview(AulaPresenceStatus.SLEEPING), []) == at(2, 4, 0, month=1, year=2027)
    assert _due(at(2, 3, 0, month=1, year=2027), _overview(AulaPresenceStatus.CHECKED_OUT), []) == at(4, 6, 0, month=1, year=2027)


def test_hours_aula_tells_none_of_are_six_to_six_on_weekdays_and_closed_at_weekends() -> None:
    assert hours_on(date(2026, 12, 28), "S1", [], TZ) == (at(28, 6, 0), at(28, 18, 0))
    no_times = [AulaOpeningDay("S1", date(2026, 12, 28), "default_opening_hours", None, None)]
    assert hours_on(date(2026, 12, 28), "S1", no_times, TZ) == (at(28, 6, 0), at(28, 18, 0))
    assert hours_on(date(2027, 1, 2), "S1", [], TZ) is None
    assert next_opening(at(1, 12, 0, month=1, year=2027), "S1", []) == at(4, 6, 0, month=1, year=2027)


def test_an_institution_closed_for_weeks_is_looked_at_again_a_day_later() -> None:
    closed = [AulaOpeningDay("S1", date(2026, 12, 28 + day), "closed_day", None, None) for day in range(4)]
    closed += [AulaOpeningDay("S1", date(2027, 1, day), "closed_day", None, None) for day in range(1, 15)]
    assert next_opening(at(28, 12, 0), "S1", closed) == at(29, 12, 0)
