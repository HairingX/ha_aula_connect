"""Tests of whether the child's school holds lessons on a date, the child's own vacation or not."""

from __future__ import annotations

from datetime import date, time, timedelta

import pytest
from aula_connect.api.models.module import AulaVacation

from custom_components.aula_connect import child_day as facts

from .test_child_day import EMMA, general, holiday, inputs, lesson, read
from .test_days_off import term

MONDAY = date(2026, 11, 2)
FRIDAY = MONDAY + timedelta(days=4)
SATURDAY = MONDAY + timedelta(days=5)


def vacation(first: date, last: date) -> AulaVacation:
    return AulaVacation(4711, EMMA.id, first, last, None, True)


def test_a_child_on_vacation_on_a_day_the_school_holds_lessons_has_a_school_day() -> None:
    day = facts.child_day(term(MONDAY, 14, vacations=[vacation(MONDAY, FRIDAY)]), MONDAY)
    assert (day["kind"], day["attends"], day["school_day"]) == ("vacation", False, True)


def test_a_child_on_vacation_on_a_day_without_a_timetable_has_no_school_day() -> None:
    day = facts.child_day(term(MONDAY, 14, off=[FRIDAY], vacations=[vacation(MONDAY, FRIDAY)]), FRIDAY)
    assert (day["kind"], day["attends"], day["school_day"]) == ("vacation", False, False)


def test_a_day_without_a_timetable_is_no_school_day_though_the_institution_is_open() -> None:
    day = facts.child_day(term(MONDAY, 14, off=[FRIDAY], hours={FRIDAY: general(FRIDAY)}), FRIDAY)
    assert (day["kind"], day["attends"], day["school_day"]) == ("open", True, False)


def test_a_weekend_and_a_holiday_without_lessons_are_no_school_days_whatever_is_known_of_the_timetable() -> None:
    found = inputs(MONDAY, window=None, held=frozenset(), held_since=None, calendar=[read(MONDAY, 7, holiday(1, FRIDAY, FRIDAY, "Fridag"))])
    assert facts.timetable_of(found) is None
    assert [facts.child_day(found, day)["school_day"] for day in (FRIDAY, SATURDAY)] == [False, False]


@pytest.mark.parametrize("status", ["cancelled", "moved_to_the_moon"])
def test_a_day_whose_lessons_are_all_cancelled_or_of_no_known_status_is_not_known(status: str) -> None:
    found = term(MONDAY, 14, lesson(99, FRIDAY, time(8), time(9), status), off=[FRIDAY])
    assert facts.child_day(found, FRIDAY)["school_day"] is None


def test_a_day_the_timetable_does_not_reach_yet_is_not_known() -> None:
    later = MONDAY + timedelta(days=21)
    found = term(MONDAY, 28, off=[later + timedelta(days=offset) for offset in range(-7, 7)], vacations=[vacation(later, later)])
    assert facts.child_day(found, later)["school_day"] is None


def test_a_day_before_a_later_lesson_is_reached_by_the_timetable() -> None:
    later = MONDAY + timedelta(days=21)
    found = term(MONDAY, 28, off=[later], vacations=[vacation(later, later)])
    assert facts.child_day(found, later)["school_day"] is False


def test_a_day_is_not_known_where_the_calendar_was_not_read_or_the_child_has_no_timetable() -> None:
    assert facts.child_day(inputs(MONDAY, calendar=[]), MONDAY)["school_day"] is None
    assert facts.child_day(inputs(MONDAY, held=frozenset()), MONDAY)["school_day"] is None
