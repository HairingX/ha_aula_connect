"""Tests of a child's day as facts: Aula's undated overview dated, the record of each date, and
each fact of a date made by one function from the inputs read."""

from __future__ import annotations

from aula_connect.api.models.aula_open_enums import DAILY_OVERVIEW_STATUS, LESSON_STATUS, OPENING_HOURS_TYPE
from aula_connect.api.models.module import AulaCalendarEventType, AulaOpeningHoursType, AulaPresenceStatus
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime, time, timedelta
import itertools
from typing import Any, cast

import pytest
from aula_connect.api.models.module import (
    AulaCalendarEvent,
    AulaCalendarEventLesson,
    AulaChildProfile,
    AulaClosedDay,
    AulaDailyOverview,
    AulaInstitutionGroup,
    AulaInstitutionProfile,
    AulaLocation,
    AulaOpeningDay,
    AulaPickupResponsibles,
    AulaPickupSuggestion,
    AulaPresenceActivityType,
    AulaPresencePlan,
    AulaRelatedPerson,
    AulaRepeatPattern,
    AulaSickReportRoute,
    AulaSpareTimeActivity,
    AulaVacation,
    AulaVacationDay,
    AulaVacationRequest,
    AulaVacationRequestDetail,
)

from custom_components.aula_connect import child_day as facts
from custom_components.aula_connect.child_day import CalendarRead, DayInputs, Registration, RequestRead
from custom_components.aula_connect.const import INSTITUTION_ZONE

SOLSKOLEN = AulaInstitutionProfile(id=41, institution_code="SOL", institution_name="Solskolen")
EMMA = AulaChildProfile(
    first_name="Emma",
    id=41,
    institution_code="SOL",
    institution_profile=SOLSKOLEN,
    main_group=AulaInstitutionGroup(id=3, name="3.B", short_name="3.B"),
    name="Emma Hansen",
    profile_id=141,
    short_name="EH",
    user_id="emma",
)
MONDAY = date(2026, 12, 14)
METTE: dict[str, Any] = {
    "text": "Mette Hansen (Mor)", "name": "Mette Hansen", "relation": "Mor", "group": None, "kind": "guardian", "pickup_id": None, "key": "mette hansen"
}
PICKUP = AulaPickupResponsibles(41, [AulaRelatedPerson("Mette Hansen", "Mor", 51)], [AulaPickupSuggestion(61, "Kim Nielsen", 41)])
JULEFERIE = AulaClosedDay("SOL", "Juleferie", date(2026, 12, 19), date(2027, 1, 1))


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), INSTITUTION_ZONE)


def general(day: date, opens: time | None = time(6, 30), closes: time | None = time(17, 0), kind: str = "general_opening_hours") -> AulaOpeningDay:
    return AulaOpeningDay("SOL", day, OPENING_HOURS_TYPE.read(kind), opens, closes)


def overview(status: int | None, check_in: time | None = None, check_out: time | None = None, **fields: Any) -> AulaDailyOverview:
    return AulaDailyOverview(id=1, institution_profile=SOLSKOLEN, status=DAILY_OVERVIEW_STATUS.read_nullable(status), check_in_time=check_in, check_out_time=check_out, **fields)


def lesson(event_id: int, day: date, start: time, end: time, status: str | None = "normal", title: str = "Dansk") -> AulaCalendarEvent:
    return AulaCalendarEvent(
        all_day=False,
        belongs_to_profiles=[],
        belongs_to_resources=[],
        created_datetime=at(day, 6),
        end_datetime=datetime.combine(day, end, INSTITUTION_ZONE),
        has_attachments=False,
        id=event_id,
        requires_new_answer=False,
        response_required=False,
        start_datetime=datetime.combine(day, start, INSTITUTION_ZONE),
        title=title,
        type=AulaCalendarEventType.LESSON,
        lesson=AulaCalendarEventLesson(lesson_id=str(event_id), lesson_status=LESSON_STATUS.read(status), participants=[]) if status is not None else None,
    )


def holiday(event_id: int, first: date, last: date, title: str = "Juleferie") -> AulaCalendarEvent:
    return replace(
        lesson(event_id, first, time(0), time(0)),
        type="holiday",
        title=title,
        all_day=True,
        lesson=None,
        start_datetime=datetime.combine(first, time(), INSTITUTION_ZONE),
        end_datetime=datetime.combine(last + timedelta(days=1), time(), INSTITUTION_ZONE),
    )


def plan(day: date, **fields: Any) -> AulaPresencePlan:
    values: dict[str, Any] = {
        "id": 5501,
        "child_id": EMMA.id,
        "day": day,
        "activity_type": AulaPresenceActivityType.PICKED_UP_BY,
        "entry_time": time(7, 45),
        "exit_time": time(15, 30),
        "exit_with": "Mette Hansen (Mor)",
        "self_decider_start": None,
        "self_decider_end": None,
        "comment": None,
        "spare_time_activity": None,
        "repeat_pattern": AulaRepeatPattern.NEVER,
        "repeat_from": day,
        "repeat_to": None,
        "on_vacation": False,
        "default_entry_time": False,
        "default_exit_time": False,
        "outside_opening_hours": False,
    }
    values.update(fields)
    return AulaPresencePlan(**values)


def read(start: date, days: int, *events: AulaCalendarEvent) -> CalendarRead:
    return CalendarRead(start, start + timedelta(days=days), list(events))


def inputs(today: date = MONDAY, **fields: Any) -> DayInputs:
    """Everything read for a fortnight from the Monday before `today`, nothing registered nor planned."""
    first = today - timedelta(days=today.weekday())
    span = [first + timedelta(days=offset) for offset in range(21)]
    values: dict[str, Any] = {
        "child": EMMA,
        "today": today,
        "hours": {day: general(day) if day.weekday() < 5 else None for day in span},
        "closed": [],
        "vacations": [],
        "requests": [],
        "plans": dict.fromkeys(span),
        "pickup": PICKUP,
        "calendar": [read(first, 21)],
        "window": read(first, 21),
        "held": frozenset({first}),
        "held_since": first - timedelta(days=90),
        "route": AulaSickReportRoute.AULA,
        "registers_presence": True,
    }
    values.update(fields)
    return DayInputs(**values)


def registration(day: date, status: int, check_in: time | None = None, check_out: time | None = None, hour: int = 10) -> Registration:
    return Registration(day, DAILY_OVERVIEW_STATUS.read(status), check_in, check_out, None, None, at(day, hour), hour >= 17)


def recorded(*records: Registration) -> Mapping[date, Registration]:
    return {found.day: found for found in records}


# dated_overview


def test_status_zero_dates_no_times() -> None:
    institution = facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY)}, [])
    dated = facts.dated_overview(overview(0, time(7, 41), time(15, 12)), at(MONDAY, 7), institution)
    assert dated == Registration(MONDAY, AulaPresenceStatus.NOT_PRESENT, None, None, None, None, at(MONDAY, 7), False)


def test_a_came_status_dates_the_check_in_only() -> None:
    institution = facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY)}, [])
    dated = facts.dated_overview(overview(3, time(7, 52), time(15, 12), comment="Glad"), at(MONDAY, 9, 5), institution)
    assert dated is not None and (dated.check_in, dated.check_out, dated.comment) == (time(7, 52), None, "Glad")


def test_gone_dates_both_times() -> None:
    institution = facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY)}, [])
    dated = facts.dated_overview(overview(8, time(7, 52), time(15, 31)), at(MONDAY, 15, 35), institution)
    assert dated is not None and (dated.status, dated.check_in, dated.check_out, dated.after_close) == (8, time(7, 52), time(15, 31), False)


def test_only_a_physical_placement_brings_its_location_and_a_read_at_the_close_is_after_it() -> None:
    institution = facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY)}, [])
    gym = AulaLocation(description="", id=7, name="Gymnastiksalen", icon=None)
    placed = facts.dated_overview(overview(7, time(8), location=gym), at(MONDAY, 17), institution)
    trip = facts.dated_overview(overview(4, time(8), location=gym), at(MONDAY, 16, 59), institution)
    assert placed is not None and placed.location == gym and placed.after_close
    assert trip is not None and trip.location is None and not trip.after_close


@pytest.mark.parametrize(
    ("day", "hours", "closed"),
    [
        (date(2026, 12, 19), {}, []),
        (date(2026, 12, 19), {date(2026, 12, 19): None}, []),
        (date(2026, 12, 22), {date(2026, 12, 22): general(date(2026, 12, 22))}, [JULEFERIE]),
        (date(2026, 12, 16), {date(2026, 12, 16): general(date(2026, 12, 16), None, None, "closed_day")}, []),
    ],
    ids=["a weekend not read", "a weekend without hours", "hours inside a closed period", "a closed day"],
)
def test_an_overview_on_a_date_not_open_is_no_dates(day: date, hours: dict[date, AulaOpeningDay | None], closed: list[AulaClosedDay]) -> None:
    institution = facts.institution_on("SOL", day, hours, closed)
    assert facts.dated_overview(overview(3, time(7, 45)), at(day, 10), institution) is None


def test_a_weekday_without_hours_read_dates_the_overview_and_a_weekend_with_hours_does_too() -> None:
    saturday = date(2026, 12, 12)
    weekday = facts.dated_overview(overview(3, time(7, 45)), at(MONDAY, 10), facts.institution_on("SOL", MONDAY, {}, None))
    weekend = facts.dated_overview(
        overview(3, time(9)), at(saturday, 10), facts.institution_on("SOL", saturday, {saturday: general(saturday, kind="specific_opening_hours")}, [])
    )
    assert weekday is not None and weekday.after_close is False
    assert weekend is not None and weekend.check_in == time(9)


def test_overview_without_status_dates_nothing() -> None:
    institution = facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY)}, [])
    assert facts.dated_overview(overview(None, time(7, 45), time(9)), at(MONDAY, 10), institution) is None


def test_an_unknown_status_dates_no_times() -> None:
    institution = facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY)}, [])
    dated = facts.dated_overview(overview(25, time(7, 45), time(9)), at(MONDAY, 10), institution)
    assert dated is not None and (dated.status, dated.check_in, dated.check_out) == (DAILY_OVERVIEW_STATUS.read(25), None, None)


# institution_on


def test_general_hours_inside_a_closed_period_are_closed_and_not_dated() -> None:
    day = date(2026, 12, 22)
    institution = facts.institution_on("SOL", day, {day: general(day)}, [JULEFERIE])
    assert institution == {"open": False, "hours": None, "closure": {"reason": "closed_period", "name": "Juleferie", "start": "2026-12-19", "end": "2027-01-02"}}
    assert facts.dated_overview(overview(3, time(8)), at(day, 10), institution) is None


def test_institution_day_by_each_kind_of_hours() -> None:
    def on(kind: str, opens: time | None = time(6, 30), closes: time | None = time(17)) -> facts.InstitutionDay:
        return facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY, opens, closes, kind)}, [])

    assert on("general_opening_hours")["hours"] == {"open": "06:30", "close": "17:00", "kind": "general"}
    assert on("specific_opening_hours")["open"] is True
    assert on("default_opening_hours", None, None) == {"open": None, "hours": {"open": None, "close": None, "kind": "default"}, "closure": None}
    assert on("closed_day", None, None)["closure"] == {"reason": "closed_day", "name": None, "start": None, "end": None}
    assert on("a kind Aula adds") == {"open": None, "hours": {"open": "06:30", "close": "17:00", "kind": "unknown"}, "closure": None}
    assert facts.institution_on("SOL", MONDAY, {MONDAY: None}, []) == {"open": None, "hours": None, "closure": None}
    assert facts.institution_on("OTHER", MONDAY, {}, [JULEFERIE]) == {"open": None, "hours": None, "closure": None}


# care_day and day_kind


def test_care_day_never_reads_the_calendar() -> None:
    lessons = read(MONDAY, 7, lesson(1, MONDAY, time(8), time(9)), holiday(2, MONDAY, MONDAY))
    with_calendar = inputs(calendar=[lessons], window=lessons)
    without = inputs(calendar=[], window=None)
    for offset in range(7):
        day = MONDAY + timedelta(days=offset)
        assert facts.care_day(with_calendar, day) == facts.care_day(without, day), day
    assert facts.care_day(without, MONDAY) is True
    assert facts.care_day(without, date(2026, 12, 19)) is False
    assert facts.care_day(inputs(vacations=None), MONDAY) is None
    assert facts.care_day(inputs(hours={}), MONDAY) is None
    assert facts.care_day(inputs(closed=[JULEFERIE], hours={}), date(2026, 12, 21)) is False
    assert facts.care_day(inputs(hours={}), date(2026, 12, 19)) is None


KIND_INPUTS: tuple[str, ...] = ("vacation", "lessons", "closure", "hours", "weekday", "holiday", "timetable", "later")
"""Each input of the truth table, with its values, "not read" among them; `later` is whether a read
of the calendar holds a lesson after the date."""
VALUES: dict[str, tuple[Any, ...]] = {
    "vacation": ("not read", None, "registered"),
    "lessons": ("not read", "none", "held", "cancelled", "unknown"),
    "closure": ("not read", None, "closed_period", "closed_day"),
    "hours": ("not read", None, "general_opening_hours", "specific_opening_hours", "default_opening_hours", "a kind Aula adds"),
    "weekday": (MONDAY, date(2026, 12, 12)),
    "holiday": (False, True),
    "timetable": (None, False, True),
    "later": (False, True),
}


def _expected(case: dict[str, Any]) -> str | None:
    """The kind the truth table gives, row by row, null where a row needs what is not read."""
    if case["vacation"] == "not read":
        return None
    if case["vacation"] == "registered":
        return "vacation"
    if case["lessons"] == "not read":
        return None
    if case["lessons"] == "held":
        return "school"
    if case["closure"] is not None and case["closure"] != "not read":
        return "closed"
    if "not read" in (case["closure"], case["hours"]):
        return None
    if case["hours"] == "a kind Aula adds" or case["lessons"] == "unknown":
        return "unknown"
    if case["hours"] in ("general_opening_hours", "specific_opening_hours"):
        return "open"
    if case["weekday"].weekday() >= 5:
        return "weekend"
    if case["holiday"]:
        return "holiday"
    if case["timetable"] is None:
        return None
    if not case["timetable"]:
        return "weekday"
    # A cancelled lesson tells that the date's lessons are in Aula.
    return "no_school" if case["later"] or case["lessons"] == "cancelled" else None


def _kind_inputs(case: dict[str, Any]) -> tuple[DayInputs, date]:
    day: date = case["weekday"]
    events: list[AulaCalendarEvent] = []
    if case["lessons"] in ("held", "cancelled", "unknown"):
        status = {"held": "substitute", "cancelled": "cancelled", "unknown": "a status Aula adds"}[case["lessons"]]
        events.append(lesson(1, day, time(8), time(9), status))
    if case["holiday"]:
        events.append(holiday(2, day, day))
    later = [read(day + timedelta(days=7), 1, lesson(4, day + timedelta(days=7), time(8), time(9)))] if case["later"] else []
    calendar = [] if case["lessons"] == "not read" else [read(day, 1, *events), *later]
    window = None if case["timetable"] is None else read(day - timedelta(days=30), 1, *([lesson(3, day - timedelta(days=30), time(8), time(9))] if case["timetable"] else []))
    hours: dict[date, AulaOpeningDay | None] = {}
    if case["hours"] != "not read":
        hours[day] = None if case["hours"] is None else general(day, kind=case["hours"])
    closed: list[AulaClosedDay] | None = None if case["closure"] == "not read" else []
    if case["closure"] == "closed_period":
        closed = [AulaClosedDay("SOL", "Juleferie", day, day)]
    if case["closure"] == "closed_day":
        hours = {day: general(day, None, None, "closed_day")}
    vacations = None if case["vacation"] == "not read" else [] if case["vacation"] is None else [AulaVacation(4711, EMMA.id, day, day, None, True)]
    held_since = None if case["timetable"] is None else day - timedelta(days=90)
    found = inputs(day, hours=hours, closed=closed, vacations=vacations, calendar=calendar, window=window, held=frozenset(), held_since=held_since)
    return found, day


def test_day_kind_truth_table() -> None:
    cases = [dict(zip(KIND_INPUTS, values, strict=True)) for values in itertools.product(*(VALUES[name] for name in KIND_INPUTS))]
    wrong: list[tuple[dict[str, Any], str | None]] = []
    for case in cases:
        found, day = _kind_inputs(case)
        kind = facts.day_kind(found, day)
        if kind != _expected(case):
            wrong.append((case, kind))
    assert wrong == []
    assert len(cases) == 3 * 5 * 4 * 6 * 2 * 2 * 3 * 2


@pytest.mark.parametrize(
    ("kind", "attends"),
    [("school", True), ("open", True), ("weekday", True), ("vacation", False), ("closed", False), ("weekend", False), ("holiday", False), ("no_school", False), ("unknown", None), (None, None)],
)
def test_attends_by_kind(kind: str | None, attends: bool | None) -> None:
    assert facts.attends_of(kind) is attends


def test_timetable_is_null_when_set_up_in_a_holiday() -> None:
    nothing = inputs(window=read(MONDAY, 14), held=frozenset(), held_since=MONDAY - timedelta(days=10))
    assert facts.timetable_of(nothing) is None
    assert facts.timetable_of(replace(nothing, held_since=MONDAY - timedelta(days=60))) is False
    assert facts.timetable_of(replace(nothing, held=frozenset({MONDAY - timedelta(days=3)}))) is True
    assert facts.timetable_of(replace(nothing, window=read(MONDAY, 14, lesson(1, MONDAY, time(8), time(9))))) is True
    assert facts.timetable_of(replace(nothing, window=None, held_since=None)) is None


def test_cancelled_lessons_are_not_held() -> None:
    lessons = [
        lesson(1, MONDAY, time(8, 10), time(9)),
        lesson(2, MONDAY, time(9), time(10), "cancelled"),
        lesson(3, MONDAY, time(10), time(11), None),
        lesson(4, MONDAY, time(11), time(12), "a status Aula adds"),
        lesson(5, MONDAY, time(12), time(13, 15), "absent"),
        lesson(6, MONDAY, time(13), time(14), "normal", "2 lærere"),
        lesson(7, MONDAY, time(14), time(15), "to_be_deleted"),
        lesson(8, MONDAY, time(15), time(16), "will_be_updated"),
        lesson(9, MONDAY + timedelta(days=1), time(8), time(9)),
    ]
    found = inputs(calendar=[read(MONDAY, 7, *lessons)])
    assert facts.school_on(found, MONDAY) == {
        "lessons": 5, "cancelled": 1, "unknown": 1, "start": "2026-12-14T08:10:00+01:00", "end": "2026-12-14T16:00:00+01:00"
    }
    assert facts.school_on(found, MONDAY + timedelta(days=2)) == {"lessons": 0, "cancelled": 0, "unknown": 0, "start": None, "end": None}
    assert facts.school_on(found, MONDAY + timedelta(days=8)) is None


def test_holiday_is_aulas_holiday_event_not_the_familys_vacation() -> None:
    family = replace(holiday(3, MONDAY, MONDAY, "Ferie"), type="presence_holiday")
    found = inputs(calendar=[read(MONDAY, 7, family, holiday(2, MONDAY, MONDAY + timedelta(days=1)))])
    assert facts.holiday_on(found, MONDAY) == {"event_id": 2, "title": "Juleferie"}
    assert facts.holiday_on(found, MONDAY + timedelta(days=2)) is None
    assert facts.holiday_on(inputs(calendar=[]), MONDAY) is None


# vacations


def request_read(response_id: int, title: str, first: date, last: date, *days: tuple[date, bool | None], comment: str | None = None) -> RequestRead:
    """A vacation request of the made-up child with its days answered as `days` give them."""
    request = AulaVacationRequest(None, response_id, EMMA.id, title, first, last, None, None, False, True, False)
    detail = AulaVacationRequestDetail(response_id, EMMA.id, first, last, None, False, False, comment, [AulaVacationDay(day, coming) for day, coming in days])
    return RequestRead(request, detail)


def test_a_request_run_bridges_weekends_and_breaks_at_coming() -> None:
    friday, monday, tuesday, wednesday, thursday = (date(2026, 12, day) for day in (18, 21, 22, 23, 24))
    run = request_read(812, "Juleferie", friday, thursday, (friday, False), (monday, False), (tuesday, True), (wednesday, False), (thursday, None))
    found = facts.vacations_of(inputs(requests=[run]))
    assert [(vacation["start"], vacation["end"]) for vacation in found] == [("2026-12-18", "2026-12-22"), ("2026-12-23", "2026-12-24")]
    assert facts.vacation_on(inputs(requests=[run]), date(2026, 12, 19)) == found[0]


def test_vacation_request_run_has_its_title_apart_from_its_comment() -> None:
    day = date(2026, 12, 17)
    run = request_read(812, "Ferie i uge 51", day, day, (day, False), comment="Vi er væk")
    assert facts.vacations_of(inputs(requests=[run])) == [
        {"source": "request", "vacation_id": None, "vacation_request_id": 812, "start": "2026-12-17", "end": "2026-12-18",
         "title": "Ferie i uge 51", "comment": "Vi er væk", "editable": False}
    ]


def test_vacation_list_and_vacation_on_agree_on_every_date() -> None:
    registered = AulaVacation(4711, EMMA.id, date(2026, 12, 17), date(2026, 12, 18), "Hos bedsteforældre", True)
    other = AulaVacation(4712, 99, date(2026, 12, 15), date(2026, 12, 15), None, True)
    covered = request_read(812, "Uge 51", date(2026, 12, 17), date(2026, 12, 18), (date(2026, 12, 17), False))
    apart = request_read(813, "Uge 52", date(2026, 12, 21), date(2026, 12, 21), (date(2026, 12, 21), False))
    found = inputs(vacations=[registered, other], requests=[apart, covered])
    listed = facts.vacations_of(found)
    assert [(vacation["source"], vacation["start"]) for vacation in listed] == [("registered", "2026-12-17"), ("request", "2026-12-21")]
    for offset in range(14):
        day = MONDAY + timedelta(days=offset)
        covering = [vacation for vacation in listed if vacation["start"] <= day.isoformat() < vacation["end"]]
        assert facts.vacation_on(found, day) == (covering[0] if covering else None), day


def test_a_failed_request_detail_leaves_only_its_period_unread() -> None:
    failed = RequestRead(AulaVacationRequest(None, 9, EMMA.id, "Uge 51", date(2026, 12, 16), date(2026, 12, 17), None, None, True, True, False), None)
    found = inputs(requests=[failed])
    assert facts.care_day(found, date(2026, 12, 16)) is None
    assert facts.day_kind(found, date(2026, 12, 17)) is None
    assert facts.care_day(found, date(2026, 12, 15)) is True
    assert facts.vacations_of(found) == []


# presence_on and phase_of


def test_each_status_has_its_state() -> None:
    gym = AulaLocation(description="", id=7, name="Gymnastiksalen", icon=None)
    states = {}
    for status in (*range(9), 25):
        record = Registration(MONDAY, DAILY_OVERVIEW_STATUS.read(status), time(8, 5) if 3 <= status <= 8 else None, time(15) if status == 8 else None,
                              gym if status == 7 else None, "Tur i skoven" if 3 <= status <= 8 else None, at(MONDAY, 10, 30), False)
        presence = facts.presence_on(inputs(records=recorded(record)), MONDAY)
        states[status] = (presence["state"], presence["phase"], presence["check_in"], presence["check_out"])
    assert states == {
        0: ("not_arrived", "expected", None, None),
        1: ("sick", "not_coming", None, None),
        2: ("absent", "not_coming", None, None),
        3: ("present", "in_care", "08:05", None),
        4: ("field_trip", "in_care", "08:05", None),
        5: ("sleeping", "in_care", "08:05", None),
        6: ("spare_time_activity", "in_care", "08:05", None),
        7: ("physical_placement", "in_care", "08:05", None),
        8: ("gone", "gone", "08:05", "15:00"),
        25: ("unknown", "unknown", None, None),
    }
    placed = Registration(MONDAY, AulaPresenceStatus.PHYSICAL_PLACEMENT, time(8, 5), None, gym, "Tur i skoven", at(MONDAY, 10), False)
    presence = facts.presence_on(inputs(records=recorded(placed)), MONDAY)
    assert presence["location"] == {"name": "Gymnastiksalen", "description": None, "icon": None}
    assert presence["comment"] == "Tur i skoven"
    tomorrow = facts.presence_on(inputs(MONDAY - timedelta(days=1), records=recorded(placed)), MONDAY)
    assert tomorrow["state"] == "physical_placement" and tomorrow["location"] is None and tomorrow["comment"] is None


def test_past_dates_are_settled_from_their_records() -> None:
    saturday = date(2026, 12, 5)
    week = [date(2026, 11, 30) + timedelta(days=offset) for offset in range(5)]
    records = recorded(
        registration(week[0], 8, time(7, 50), time(15, 20)),
        registration(week[1], 1),
        registration(week[2], 3, time(7, 58)),
        registration(week[3], 0, hour=17),
    )
    found = inputs(saturday, records=records)
    presences = [facts.presence_on(found, day) for day in week]
    assert [(each["state"], each["phase"], each["since"], each["check_in"], each["check_out"]) for each in presences] == [
        ("gone", "gone", None, "07:50", "15:20"),
        ("sick", "not_coming", "2026-12-01", None, None),
        ("gone", "gone", None, "07:58", None),
        ("did_not_come", "not_coming", None, None, None),
        (None, None, None, None, None),
    ]
    assert facts.presence_on(inputs(saturday, records=recorded(registration(week[3], 0, hour=16))), week[3])["state"] is None


def test_sick_and_absent_carry_no_times_and_since_runs_over_unrecorded_dates() -> None:
    friday, monday, tuesday = date(2026, 12, 11), MONDAY, date(2026, 12, 15)
    records = recorded(registration(date(2026, 12, 10), 8, time(8), time(15)), registration(friday, 1), registration(monday, 1))
    found = inputs(tuesday, records={**records, tuesday: registration(tuesday, 1)})
    assert facts.presence_on(found, tuesday) == {
        "state": "sick", "phase": "not_coming", "since": "2026-12-11", "check_in": None, "check_out": None, "location": None, "comment": None
    }
    absent = inputs(date(2026, 12, 16), records=recorded(registration(date(2026, 12, 15), 1), registration(date(2026, 12, 16), 2)))
    assert facts.presence_on(absent, date(2026, 12, 16))["since"] == "2026-12-16"
    tabulex = inputs(tuesday, route=AulaSickReportRoute.TABULEX, registers_presence=False, sick_days=frozenset({monday, tuesday}),
                     records=recorded(registration(friday, 1)))
    assert facts.presence_on(tabulex, tuesday)["since"] == "2026-12-11"
    endless = inputs(tuesday, records={tuesday - timedelta(days=offset): registration(tuesday - timedelta(days=offset), 1) for offset in range(90)})
    assert facts.presence_on(endless, tuesday)["since"] == (tuesday - timedelta(days=60)).isoformat()


def test_vacation_wins_over_status_two() -> None:
    vacation = AulaVacation(4711, EMMA.id, date(2026, 12, 17), date(2026, 12, 18), "Hos bedsteforældre", True)
    thursday = date(2026, 12, 17)
    for status in (0, 2):
        found = inputs(thursday, vacations=[vacation], records=recorded(registration(thursday, status)))
        presence = facts.presence_on(found, thursday)
        assert (presence["state"], presence["since"]) == ("vacation", "2026-12-17"), status


def test_arrival_on_a_vacation_day_is_present() -> None:
    vacation = AulaVacation(4711, EMMA.id, date(2026, 12, 17), date(2026, 12, 18), None, True)
    thursday = date(2026, 12, 17)
    found = inputs(thursday, vacations=[vacation], records=recorded(registration(thursday, 3, time(8))))
    assert facts.presence_on(found, thursday)["state"] == "present"
    assert facts.day_kind(found, thursday) == "vacation"


def test_sick_on_a_closed_day_is_off() -> None:
    saturday = date(2026, 12, 19)
    found = inputs(saturday, closed=[JULEFERIE], records=recorded(registration(saturday, 1)))
    assert facts.presence_on(found, saturday)["state"] == "off"
    assert facts.presence_on(replace(found, closed=None, hours={}), saturday)["state"] == "sick"


def test_presence_module_off_is_not_registered_but_a_tabulex_sick_day_is_sick() -> None:
    found = inputs(registers_presence=False, route=AulaSickReportRoute.TABULEX)
    assert facts.presence_on(found, MONDAY)["state"] == "not_registered"
    assert facts.presence_on(replace(found, sick_days=frozenset({MONDAY})), MONDAY)["since"] == "2026-12-14"
    assert facts.presence_on(replace(found, registers_presence=None, records=recorded(registration(MONDAY, 0))), MONDAY)["state"] == "not_arrived"


def test_tabulex_sick_day_is_sick_where_the_presence_module_registers_the_child() -> None:
    tuesday = date(2026, 12, 15)
    records = recorded(registration(date(2026, 12, 11), 8, time(8), time(15)), registration(MONDAY, 0), registration(tuesday, 0))
    found = inputs(tuesday, route=AulaSickReportRoute.TABULEX, sick_days=frozenset({MONDAY, tuesday}), records=records)
    assert facts.presence_on(found, tuesday) == {
        "state": "sick", "phase": "not_coming", "since": "2026-12-14", "check_in": None, "check_out": None, "location": None, "comment": None
    }
    came = replace(found, records={**records, MONDAY: registration(MONDAY, 3, time(8))})
    assert facts.presence_on(came, tuesday)["since"] == "2026-12-15"


def test_a_failed_overview_read_makes_todays_state_null() -> None:
    found = inputs(overview_failed=True, records=recorded(registration(MONDAY, 3, time(8))))
    assert facts.presence_on(found, MONDAY)["state"] is None
    assert facts.presence_on(found, MONDAY + timedelta(days=1))["state"] == "upcoming"


def test_upcoming_and_off_ahead() -> None:
    assert facts.presence_on(inputs(), MONDAY + timedelta(days=2))["state"] == "upcoming"
    assert facts.presence_on(inputs(), date(2026, 12, 19))["state"] == "off"
    assert facts.presence_on(inputs(), MONDAY)["state"] is None


@pytest.mark.parametrize(
    ("state", "phase"),
    [("upcoming", "expected"), ("not_arrived", "expected"), ("present", "in_care"), ("physical_placement", "in_care"), ("gone", "gone"),
     ("did_not_come", "not_coming"), ("vacation", "not_coming"), ("off", "none"), ("not_registered", "none"), ("unknown", "unknown"), (None, None)],
)
def test_phase_of_each_state(state: str | None, phase: str | None) -> None:
    assert facts.phase_of(state) == phase


# planned, person and series


def test_planned_is_the_days_plan_with_its_person() -> None:
    assert facts.planned_on(inputs(plans={MONDAY: plan(MONDAY)}), MONDAY) == {
        "id": 5501, "entry": "07:45", "exit": "15:30", "leaves_by": "15:30", "exit_type": "picked_up_by", "exit_with": METTE,
        "self_decider": None, "spare_time": None, "comment": None, "outside_opening_hours": False, "series": None,
    }
    nothing = facts.planned_on(inputs(), MONDAY)
    assert nothing is not None and set(nothing.values()) == {None, False} and nothing["outside_opening_hours"] is False
    assert facts.planned_on(inputs(plans={}), MONDAY) is None
    assert facts.planned_on(inputs(plans={date(2026, 12, 19): plan(date(2026, 12, 19))}), date(2026, 12, 19)) is None


def test_a_child_aula_registers_no_presence_of_has_no_plan() -> None:
    found = inputs(registers_presence=False, plans={MONDAY: None})
    assert facts.planned_on(found, MONDAY) is None
    assert facts.planned_on(replace(found, registers_presence=None), MONDAY) is not None
    held = facts.planned_on(replace(found, plans={MONDAY: plan(MONDAY)}), MONDAY)
    assert held is not None and held["id"] == 5501


def test_default_times_are_never_planned() -> None:
    planned = facts.planned_on(inputs(plans={MONDAY: plan(MONDAY, default_entry_time=True, default_exit_time=True)}), MONDAY)
    assert planned is not None and (planned["entry"], planned["exit"], planned["leaves_by"]) == (None, None, None)


def test_leaves_by_is_exit_or_the_self_deciders_end() -> None:
    selfish = plan(MONDAY, activity_type=AulaPresenceActivityType.SELF_DECIDER, exit_time=time(15), exit_with=None,
                   self_decider_start=time(14), self_decider_end=time(15, 30))
    planned = facts.planned_on(inputs(plans={MONDAY: selfish}), MONDAY)
    assert planned is not None
    assert (planned["exit"], planned["leaves_by"], planned["self_decider"], planned["exit_with"]) == (None, "15:30", {"start": "14:00", "end": "15:30"}, None)


def test_a_series_carries_its_end_excluded_and_its_parity() -> None:
    start = date(2026, 11, 23)
    every_other = plan(date(2026, 12, 7), id=7702, repeat_pattern=AulaRepeatPattern.EVERY_2_WEEKS, repeat_from=start, repeat_to=None,
                       activity_type=AulaPresenceActivityType.GO_HOME_WITH, exit_with="Oliver Jensen (3.A)")
    planned = facts.planned_on(inputs(date(2026, 11, 30), plans={date(2026, 12, 7): every_other}), date(2026, 12, 7))
    assert planned is not None and planned["series"] == {"repeat": "every_2_weeks", "start": "2026-11-23", "end": None, "parity": "even"}
    assert planned["exit_with"] == {"text": "Oliver Jensen (3.A)", "name": "Oliver Jensen", "relation": None, "group": "3.A", "kind": "child", "pickup_id": None, "key": "oliver jensen"}
    weekly = replace(every_other, repeat_pattern=AulaRepeatPattern.WEEKLY, repeat_from=date(2026, 11, 30), repeat_to=date(2027, 1, 29))
    assert facts.series_of(weekly) == {"repeat": "weekly", "start": "2026-11-30", "end": "2027-01-30", "parity": None}
    assert facts.series_of(replace(every_other, repeat_from=date(2026, 11, 30))) == {"repeat": "every_2_weeks", "start": "2026-11-30", "end": None, "parity": "odd"}
    assert facts.series_of(replace(every_other, repeat_pattern=None)) is None
    assert facts.series_of(replace(every_other, repeat_pattern=AulaRepeatPattern.NEVER)) is None
    assert facts.series_of(replace(every_other, repeat_from=None)) is None


@pytest.mark.parametrize(
    ("text", "exit_type", "kind", "pickup_id"),
    [
        ("Mette  Hansen (Mor)", "picked_up_by", "guardian", None),
        ("kim nielsen", "picked_up_by", "pickup_name", 61),
        ("Bedstemor", "picked_up_by", None, None),
        ("Oliver Jensen (3.A)", "go_home_with", "child", None),
    ],
)
def test_person_kind_by_name_key(text: str, exit_type: str, kind: str | None, pickup_id: int | None) -> None:
    person = facts.person_of(text, exit_type, PICKUP)
    assert (person["text"], person["kind"], person["pickup_id"]) == (text, kind, pickup_id)
    assert facts.person_of(text, exit_type, None)["kind"] == ("child" if exit_type == "go_home_with" else None)


@pytest.mark.parametrize(
    ("text", "exit_type", "pickup", "parsed"),
    [
        ("Mette Hansen (Mor)", "picked_up_by", PICKUP, ("Mette Hansen", "Mor", None)),
        ("Kim Nielsen (Nabo)", "picked_up_by", PICKUP, ("Kim Nielsen", "Nabo", None)),
        ("Oliver Jensen (3.A)", "go_home_with", None, ("Oliver Jensen", None, "3.A")),
        ("Oliver Jensen", "go_home_with", None, ("Oliver Jensen", None, None)),
        ("Bedstemor (Mormor)", "picked_up_by", PICKUP, ("Bedstemor", None, None)),
        ("Mette Hansen (Mor)", "picked_up_by", None, ("Mette Hansen", None, None)),
    ],
    ids=["a guardian", "a pickup name", "a child", "a child without a group", "no match", "the pickup names not read"],
)
def test_person_relation_and_group_by_kind(
    text: str, exit_type: str, pickup: AulaPickupResponsibles | None, parsed: tuple[str, str | None, str | None]
) -> None:
    person = facts.person_of(text, exit_type, pickup)
    assert (person["name"], person["relation"], person["group"]) == parsed


def test_name_key_casefolds_and_drops_the_relation() -> None:
    assert facts.name_key("  Mette   HANSEN (Mor) ") == "mette hansen"
    assert facts.name_key("Kim") == "kim"


def test_an_unknown_way_home_is_unknown() -> None:
    planned = facts.planned_on(inputs(plans={MONDAY: plan(MONDAY, activity_type=None)}), MONDAY)
    assert planned is not None and planned["exit_type"] is None and planned["exit_with"] == {**METTE, "kind": "guardian"}
    spare = plan(MONDAY, spare_time_activity=AulaSpareTimeActivity(time(14), None, "Fodbold"), comment="Husk madpakke")
    planned = facts.planned_on(inputs(plans={MONDAY: spare}), MONDAY)
    assert planned is not None and planned["spare_time"] == {"start": "14:00", "end": None, "comment": "Fodbold"}


# sick_report_on


def test_sick_report_by_route_and_custody() -> None:
    aula = inputs(status_now=0)

    def report(found: DayInputs, custody: bool) -> facts.SickReport:
        sick = facts.sick_report_on(found, custody)
        assert sick is not None
        return sick

    assert facts.sick_report_on(aula, True) == {"reported": False, "can_report": True, "cannot_report": None, "can_undo": False}
    assert facts.sick_report_on(replace(aula, status_now=1), True) == {"reported": True, "can_report": False, "cannot_report": "already_reported", "can_undo": True}
    assert facts.sick_report_on(aula, False) == {"reported": False, "can_report": False, "cannot_report": "no_custody", "can_undo": False}
    assert report(replace(aula, status_now=1), False)["can_undo"] is False
    assert report(replace(aula, route=AulaSickReportRoute.NONE), True)["cannot_report"] == "no_route"
    assert facts.sick_report_on(replace(aula, route=None), True) is None
    assert facts.sick_report_on(replace(aula, overview_failed=True), True) is None
    tabulex = inputs(route=AulaSickReportRoute.TABULEX, registers_presence=False)
    assert facts.sick_report_on(tabulex, False) == {"reported": False, "can_report": True, "cannot_report": None, "can_undo": False}
    assert report(replace(tabulex, lookup="other_institution"), True)["cannot_report"] == "other_institution"
    assert facts.sick_report_on(replace(tabulex, sick_days=frozenset({MONDAY})), True) == {
        "reported": True, "can_report": False, "cannot_report": "already_reported", "can_undo": False
    }
    assert report(replace(aula, status_now=None), True)["reported"] is False


def test_pending_requests_by_today() -> None:
    open_request = AulaVacationRequest(1, 8, EMMA.id, "Uge 52", date(2026, 12, 21), date(2026, 12, 23), date(2026, 12, 15), None, True, True, False)
    found = inputs(requests=[RequestRead(open_request, None)])
    assert facts.pending_requests(found) == 1
    assert facts.pending_requests(replace(found, today=date(2026, 12, 16))) == 0
    assert facts.pending_requests(replace(found, requests=None)) is None


# child_day


def test_child_day_is_the_facts_together() -> None:
    lessons = read(MONDAY, 7, lesson(1, MONDAY, time(8), time(9)))
    found = inputs(plans={MONDAY: plan(MONDAY)}, calendar=[lessons], wrote=frozenset({MONDAY}),
                   records=recorded(registration(MONDAY, 3, time(7, 52))))
    day = facts.child_day(found, MONDAY)
    assert day["date"] == "2026-12-14" and day["kind"] == "school" and day["attends"] is True and day["school_day"] is True and day["wrote"] is True
    assert day["presence"]["state"] == "present" and day["planned"] is not None and day["school"] is not None
    assert list(day) == ["date", "kind", "attends", "school_day", "institution", "holiday", "vacation", "school", "planned", "presence", "wrote"]


def test_no_field_names_today_or_a_next_day() -> None:
    def keys(value: object) -> set[str]:
        if not isinstance(value, dict):
            return set()
        found = cast(dict[str, object], value)
        return set(found) | {key for inner in found.values() for key in keys(inner)}

    lessons = read(MONDAY, 7, lesson(1, MONDAY, time(8), time(9)))
    day = facts.child_day(inputs(plans={MONDAY: plan(MONDAY)}, calendar=[lessons]), MONDAY)
    assert keys(day).isdisjoint({"today", "next_day", "over", "ends"})


def test_plan_bounds_are_the_general_or_specific_hours() -> None:
    def bounds(kind: str, opens: time | None = time(6, 30)) -> facts.Bounds | None:
        return facts.plan_bounds(facts.institution_on("SOL", MONDAY, {MONDAY: general(MONDAY, opens, time(17), kind)}, []))

    assert bounds("specific_opening_hours") == {"earliest": "06:30", "latest": "17:00"}
    assert bounds("general_opening_hours", None) is None
    assert bounds("a kind Aula adds") is None
    assert facts.plan_bounds(facts.institution_on("SOL", MONDAY, {}, [])) is None


def test_held_on_counts_no_cancelled_or_support_lesson() -> None:
    events = [lesson(1, MONDAY, time(8), time(9), "cancelled"), lesson(2, MONDAY, time(9), time(10), title="2 lærere")]
    assert not facts.held_on(events, MONDAY)
    assert facts.held_on([*events, lesson(3, MONDAY, time(10), time(11))], MONDAY)
    assert not facts.held_on([lesson(3, MONDAY, time(10), time(11))], MONDAY + timedelta(days=1))


def test_hours_and_plans_by_day_hold_only_the_dates_read() -> None:
    tuesday = MONDAY + timedelta(days=1)
    other = AulaOpeningDay("OTHER", tuesday, AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(7), time(16))
    assert facts.hours_by_day([general(MONDAY), other], "SOL", MONDAY, tuesday) == {MONDAY: general(MONDAY), tuesday: None}
    assert facts.hours_by_day([general(MONDAY)], "SOL", None, None) == {}
    assert facts.plans_by_day([plan(MONDAY), plan(tuesday, child_id=99)], EMMA.id, MONDAY, tuesday) == {MONDAY: plan(MONDAY), tuesday: None}
    assert facts.plans_by_day([plan(MONDAY)], EMMA.id, MONDAY, None) == {}


def test_day_locked_by_the_weekday_the_date_the_institution_the_vacation_and_custody() -> None:
    vacation = AulaVacation(4711, EMMA.id, date(2026, 12, 17), date(2026, 12, 17), None, True)
    found = inputs(MONDAY + timedelta(days=1), closed=[JULEFERIE], vacations=[vacation])
    assert [facts.day_locked(found, day) for day in (date(2026, 12, 19), MONDAY, date(2027, 12, 16), date(2026, 12, 22), date(2026, 12, 17))] == [
        "weekend", "past", "too_far", "closed", "vacation"
    ]
    assert facts.day_locked(found, date(2026, 12, 16), on_vacation=True) == "vacation"
    assert facts.day_locked(found, date(2026, 12, 16), custody=False) == "no_custody"
    assert facts.day_locked(found, date(2026, 12, 16)) is None
    assert facts.one_year_after(date(2028, 2, 29)) == date(2029, 2, 28)
