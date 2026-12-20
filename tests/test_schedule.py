"""Tests of when a child's presence is next worth reading."""

from __future__ import annotations

from aula_connect.api.models.module import AulaOpeningHoursType
from datetime import date, datetime, time
from typing import Any, cast

import pytest
from aula_connect.api.models.module import AulaOpeningDay

from custom_components.aula_connect.child_day import Plan
from custom_components.aula_connect.schedule import hours_on, next_opening, presence_due

from .fake_aula import CHILD
from .test_calendars import TZ, at

# Monday 28 December 2026; the school opens 7:00 and closes 17:00 every weekday it is told of.
HOURS = [
    AulaOpeningDay("S1", date(2026, 12, day), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(7, 0), time(17, 0)) for day in range(28, 32)
]


def _plan(entry: str | None = None, leaves_by: str | None = None) -> Plan:
    """A plan of the day with only its entry and the time the child leaves by."""
    fields: dict[str, Any] = {
        "id": 1, "entry": entry, "exit": leaves_by, "leaves_by": leaves_by, "exit_type": None, "exit_with": None,
        "self_decider": None, "spare_time": None, "comment": None, "outside_opening_hours": False, "series": None,
    }
    return cast(Plan, fields)


def _due(now: datetime, state: str | None, planned: Plan | None = None, opening: list[AulaOpeningDay] | None = None) -> datetime:
    return presence_due(now, CHILD, state, planned, HOURS if opening is None else opening)


@pytest.mark.parametrize(
    ("now", "state", "planned", "due"),
    [
        (at(28, 6, 0), None, None, at(28, 7, 0)),
        (at(28, 7, 30), "not_arrived", _plan(entry="08:00"), at(28, 7, 35)),
        (at(28, 8, 40), "not_arrived", _plan(entry="08:00"), at(28, 9, 40)),
        (at(28, 8, 0), "not_arrived", None, at(28, 8, 15)),
        (at(28, 17, 30), "not_arrived", None, at(29, 7, 0)),
        (at(28, 10, 0), "present", None, at(28, 10, 15)),
        (at(28, 10, 0), "present", _plan(leaves_by="14:00"), at(28, 10, 15)),
        (at(28, 13, 20), "present", _plan(leaves_by="14:00"), at(28, 13, 30)),
        (at(28, 13, 40), "present", _plan(leaves_by="14:00"), at(28, 13, 45)),
        (at(28, 14, 40), "present", _plan(leaves_by="14:00"), at(28, 14, 55)),
        (at(28, 18, 0), "sleeping", None, at(28, 19, 0)),
        (at(28, 23, 30), "present", None, at(29, 0, 30)),
        (at(29, 6, 30), "present", None, at(29, 7, 0)),
        (at(29, 5, 0), "present", None, at(29, 6, 0)),
        (at(28, 12, 0), "gone", None, at(29, 7, 0)),
        (at(28, 12, 0), "absent", None, at(29, 7, 0)),
        (at(28, 12, 0), "sick", None, at(28, 13, 0)),
        (at(28, 16, 30), "sick", None, at(29, 7, 0)),
    ],
)
def test_presence_is_read_often_around_arriving_and_leaving_and_not_at_all_after_going_home(
    now: datetime, state: str | None, planned: Plan | None, due: datetime
) -> None:
    assert _due(now, state, planned) == due


@pytest.mark.parametrize(
    ("now", "state", "planned", "due"),
    [
        (at(28, 7, 30), "not_arrived", _plan(), at(28, 7, 45)),
        (at(28, 13, 40), "present", _plan(), at(28, 13, 55)),
        (at(28, 7, 30), "not_arrived", _plan(entry="08:00"), at(28, 7, 35)),
        (at(28, 13, 40), "present", _plan(leaves_by="14:00"), at(28, 13, 45)),
    ],
    ids=["default_entry", "default_exit", "planned_entry_default_exit", "default_entry_planned_exit"],
)
def test_presence_is_read_often_only_around_the_times_the_family_planned_never_aula_s_defaults(
    now: datetime, state: str, planned: Plan, due: datetime
) -> None:
    assert _due(now, state, planned) == due


def test_a_closed_day_waits_for_the_next_opening() -> None:
    closed = [AulaOpeningDay("S1", date(2026, 12, 28), AulaOpeningHoursType.CLOSED_DAY, None, None), *HOURS[1:]]
    assert _due(at(28, 9, 0), None, None, closed) == at(29, 7, 0)


def test_a_child_still_checked_in_on_a_closed_day_is_read_every_hour_until_checked_out() -> None:
    closed = [AulaOpeningDay("S1", date(2026, 12, 28), AulaOpeningHoursType.CLOSED_DAY, None, None), *HOURS[1:]]
    assert _due(at(28, 9, 0), "present", None, closed) == at(28, 10, 0)
    assert _due(at(2, 3, 0, month=1, year=2027), "sleeping", None, []) == at(2, 4, 0, month=1, year=2027)
    assert _due(at(2, 3, 0, month=1, year=2027), "gone", None, []) == at(4, 6, 0, month=1, year=2027)


def test_hours_aula_tells_none_of_are_six_to_six_on_weekdays_and_closed_at_weekends() -> None:
    assert hours_on(date(2026, 12, 28), "S1", [], TZ) == (at(28, 6, 0), at(28, 18, 0))
    no_times = [AulaOpeningDay("S1", date(2026, 12, 28), AulaOpeningHoursType.DEFAULT_OPENING_HOURS, None, None)]
    assert hours_on(date(2026, 12, 28), "S1", no_times, TZ) == (at(28, 6, 0), at(28, 18, 0))
    assert hours_on(date(2027, 1, 2), "S1", [], TZ) is None
    assert next_opening(at(1, 12, 0, month=1, year=2027), "S1", []) == at(4, 6, 0, month=1, year=2027)


def test_an_institution_closed_for_weeks_is_looked_at_again_a_day_later() -> None:
    closed = [AulaOpeningDay("S1", date(2026, 12, 28 + day), AulaOpeningHoursType.CLOSED_DAY, None, None) for day in range(4)]
    closed += [AulaOpeningDay("S1", date(2027, 1, day), AulaOpeningHoursType.CLOSED_DAY, None, None) for day in range(1, 15)]
    assert next_opening(at(28, 12, 0), "S1", closed) == at(29, 12, 0)
