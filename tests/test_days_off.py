"""Tests of the runs of days off: the longest stretch of dates a child does not attend, its bounds,
whether it is a plain weekend, and its name, made from the same inputs as every other fact."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, time, timedelta
from typing import Any, cast
from unittest.mock import patch

import pytest
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import (
    AulaCalendarEvent,
    AulaChildProfile,
    AulaClosedDay,
    AulaInstitutionProfile,
    AulaOpeningDay,
    AulaVacation,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import child_day as facts
from custom_components.aula_connect.child_day import DayInputs, DaysOff
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.day_facts import child_days, day_inputs
from custom_components.aula_connect.family import FamilyMemory
from custom_components.aula_connect.presence_plans import PLANS_INTERVAL, REACH_INTERVAL, Hold

from .fake_aula import CHILD, PARENT, SCHOOL, FakeAula
from .keys import send_keyed
from .targets import entry_id_of, targeted
from .test_child_day import EMMA, JULEFERIE, general, holiday, inputs, lesson, read, request_read
from .test_scenarios import DAY_SUBSCRIBE, JULEFERIE as JULEFERIE_S1, at, general as general_hours, lessons, plan, start
from .test_unsettled import SIBLING

FRIDAY = date(2026, 12, 18)
SATURDAY = date(2026, 12, 19)
SUNDAY = date(2026, 12, 20)
FIRST_DAY = date(2027, 1, 5)
CHRISTMAS = [SATURDAY + timedelta(days=offset) for offset in range((FIRST_DAY - SATURDAY).days)]


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def term(first: date, count: int, *events: AulaCalendarEvent, off: Iterable[date] = (), hours: Mapping[date, AulaOpeningDay | None] | None = None, **fields: Any) -> DayInputs:
    """Everything read for `count` days from `first` of a school child whose institution lists no
    hours: a lesson each weekday but those `off`, and `events` in the calendar."""
    span = [first + timedelta(days=offset) for offset in range(count)]
    skipped = set(off)
    lessons = [lesson(number, day, time(8), time(9)) for number, day in enumerate(span, 1) if day.weekday() < 5 and day not in skipped]
    calendar = read(first, count, *lessons, *events)
    window = read(first, min(count, 14), *lessons, *events)
    return inputs(first, hours={**dict.fromkeys(span), **(hours or {})}, calendar=[calendar], window=window, **fields)


def days_off(found: DayInputs, day: date) -> DaysOff | None:
    return facts.days_off_of(found, [day])[day]


def run(start: str | None, end: str | None, weekend: bool | None, name: str | None = None) -> DaysOff:
    return {"start": start, "end": end, "weekend": weekend, "name": name}


def test_days_off_is_null_where_the_child_attends_or_attends_is_unknown() -> None:
    found = term(date(2026, 12, 14), 14)
    assert facts.child_day(found, FRIDAY)["attends"] is True
    assert days_off(found, FRIDAY) is None
    unread = replace(found, vacations=None)
    assert facts.child_day(unread, SATURDAY)["attends"] is None
    assert days_off(unread, SATURDAY) is None


def test_a_plain_weekend_has_days_off_with_weekend_true_and_the_monday_as_end() -> None:
    found = term(date(2026, 12, 14), 14)
    weekend = run("2026-12-19", "2026-12-21", True)
    assert facts.days_off_of(found, [SATURDAY, SUNDAY]) == {SATURDAY: weekend, SUNDAY: weekend}


def test_a_weekend_registered_as_vacation_or_closed_is_still_weekend_true() -> None:
    vacation = AulaVacation(4711, EMMA.id, SATURDAY, SUNDAY, "Hos bedsteforældre", True)
    closed = AulaClosedDay("SOL", "Weekend", SATURDAY, SUNDAY)
    weekend = run("2026-12-19", "2026-12-21", True)
    assert days_off(term(date(2026, 12, 14), 14, vacations=[vacation]), SUNDAY) == weekend
    assert days_off(term(date(2026, 12, 14), 14, closed=[closed]), SUNDAY) == {**weekend, "name": "Weekend"}


def test_weekend_hours_of_type_closed_day_leave_weekend_true() -> None:
    closed_day = {day: general(day, None, None, "closed_day") for day in (SATURDAY, SUNDAY)}
    found = term(date(2026, 12, 14), 14, hours=closed_day)
    assert facts.child_day(found, SATURDAY)["kind"] == "closed"
    assert days_off(found, SATURDAY) == run("2026-12-19", "2026-12-21", True)


def test_a_friday_closure_and_the_weekend_are_one_run_with_weekend_false() -> None:
    found = term(date(2026, 12, 14), 14, off=[FRIDAY], closed=[AulaClosedDay("SOL", "Planlægningsdag", FRIDAY, FRIDAY)])
    long_weekend = run("2026-12-18", "2026-12-21", False, "Planlægningsdag")
    assert facts.days_off_of(found, [FRIDAY, SATURDAY, SUNDAY]) == dict.fromkeys((FRIDAY, SATURDAY, SUNDAY), long_weekend)


def test_a_saturday_to_whit_monday_run_ends_on_tuesday() -> None:
    whit_monday = date(2027, 5, 17)
    found = term(date(2027, 5, 10), 14, holiday(90, whit_monday, whit_monday, "2. pinsedag"), off=[whit_monday])
    assert facts.child_day(found, whit_monday)["kind"] == "holiday"
    assert days_off(found, date(2027, 5, 15)) == run("2027-05-15", "2027-05-18", False, "2. pinsedag")


def test_a_single_closed_wednesday_is_a_run_ending_on_thursday() -> None:
    wednesday = date(2026, 12, 16)
    found = term(date(2026, 12, 14), 14, off=[wednesday], closed=[AulaClosedDay("SOL", "", wednesday, wednesday)])
    assert days_off(found, wednesday) == run("2026-12-16", "2026-12-17", False)
    assert days_off(found, wednesday - timedelta(days=1)) is None


def christmas() -> DayInputs:
    """Closed for Christmas from Saturday 19 December to Friday 1 January, and no lessons on Monday 4 January."""
    return term(date(2026, 12, 14), 28, holiday(90, SATURDAY, date(2027, 1, 1)), off=CHRISTMAS, closed=[JULEFERIE])


def test_the_christmas_run_gives_every_date_the_same_object_with_end_5_january() -> None:
    found = christmas()
    assert facts.child_day(found, date(2027, 1, 4))["kind"] == "no_school"
    assert facts.days_off_of(found, CHRISTMAS) == dict.fromkeys(CHRISTMAS, run("2026-12-19", "2027-01-05", False, "Juleferie"))
    assert facts.days_off_of(found, [FRIDAY, FIRST_DAY]) == {FRIDAY: None, FIRST_DAY: None}


def test_an_unknown_date_splits_a_run_and_nulls_the_bound_beside_it() -> None:
    saturday = date(2027, 1, 2)
    found = christmas()
    unknown = replace(found, hours={**found.hours, saturday: general(saturday, kind="a kind Aula adds")})
    assert facts.child_day(unknown, saturday)["kind"] == "unknown"
    assert days_off(unknown, saturday) is None
    assert days_off(unknown, SATURDAY) == run("2026-12-19", None, False, "Juleferie")
    assert days_off(unknown, date(2027, 1, 3)) == run(None, "2027-01-05", False)


def test_weekend_is_false_with_a_null_bound_once_a_weekday_is_in_the_run() -> None:
    found = term(date(2026, 12, 14), 7, off=[FRIDAY], closed=[AulaClosedDay("SOL", "Planlægningsdag", FRIDAY, FRIDAY)])
    assert days_off(found, SATURDAY) == run("2026-12-18", None, False, "Planlægningsdag")


def test_weekend_is_null_for_a_known_saturday_and_sunday_with_an_unknown_monday() -> None:
    found = term(date(2026, 12, 14), 7)
    assert facts.days_off_of(found, [SATURDAY, SUNDAY]) == dict.fromkeys((SATURDAY, SUNDAY), run("2026-12-19", None, None))


def test_an_open_holiday_weekday_ends_the_run() -> None:
    whit_monday = date(2027, 5, 17)
    found = term(date(2027, 5, 10), 14, holiday(90, whit_monday, whit_monday, "2. pinsedag"), off=[whit_monday], hours={whit_monday: general(whit_monday)})
    assert facts.child_day(found, whit_monday)["kind"] == "open"
    assert days_off(found, date(2027, 5, 15)) == run("2027-05-15", "2027-05-17", True)
    assert days_off(found, whit_monday) is None


def test_the_name_is_the_closure_or_holiday_covering_most_dates_with_tie_breaks() -> None:
    first = date(2026, 12, 21)
    monday, tuesday, wednesday = first, first + timedelta(days=1), first + timedelta(days=2)
    week = [first + timedelta(days=offset) for offset in range(5)]

    def named(closed: Sequence[AulaClosedDay], *events: AulaCalendarEvent) -> str | None:
        found = term(date(2026, 12, 14), 28, *events, off=week, closed=list(closed))
        off = days_off(found, wednesday)
        assert off is not None
        return off["name"]

    assert named([AulaClosedDay("SOL", "Kort", monday, monday)], holiday(90, monday, tuesday, " Længere ")) == "Længere"
    assert named([AulaClosedDay("SOL", "Senere", wednesday, wednesday)], holiday(90, tuesday, tuesday, "Tidligere")) == "Tidligere"
    assert named([AulaClosedDay("SOL", "Lukket", monday, monday)], holiday(90, monday, monday, "Helligdag")) == "Lukket"
    assert named([AulaClosedDay("SOL", " ", monday, wednesday)]) is None


def test_a_vacation_or_request_title_never_names_a_run() -> None:
    monday, friday = date(2026, 12, 21), date(2026, 12, 25)
    registered = AulaVacation(4711, EMMA.id, monday, friday, "Skiferie", True)
    requested = request_read(812, "Ferie i uge 52", monday, friday, *((monday + timedelta(days=offset), False) for offset in range(5)), comment="Væk")
    for found in (term(date(2026, 12, 14), 28, vacations=[registered]), term(date(2026, 12, 14), 28, requests=[requested])):
        assert days_off(found, monday) == run("2026-12-19", "2026-12-28", False)


def test_days_off_differs_from_presence_off_on_a_holiday_weekday_without_hours() -> None:
    whit_monday = date(2027, 5, 17)
    found = term(date(2027, 5, 10), 14, holiday(90, whit_monday, whit_monday, "2. pinsedag"), off=[whit_monday])
    assert facts.care_day(found, whit_monday) is True
    assert facts.child_day(found, whit_monday)["presence"]["state"] == "upcoming"
    assert days_off(found, whit_monday) == run("2027-05-15", "2027-05-18", False, "2. pinsedag")


def test_the_entities_never_compute_days_off() -> None:
    found = term(date(2026, 12, 14), 14)
    assert "days_off" not in facts.child_day(found, SATURDAY)


# A school's lessons of weeks ahead are not in Aula before its timetable is published.


def test_a_weekday_without_lessons_after_the_last_lesson_read_is_not_known_beyond_the_weeks_around_today() -> None:
    found = term(date(2027, 6, 14), 28, off=[date(2027, 6, 21) + timedelta(days=offset) for offset in range(21)])
    assert facts.child_day(found, date(2027, 6, 18))["kind"] == "school"
    assert facts.child_day(found, date(2027, 6, 28))["kind"] is None
    assert facts.day_kind(replace(found, held=frozenset(), window=None, held_since=date(2027, 1, 1)), date(2027, 6, 28)) == "weekday"


def test_a_weekday_without_lessons_in_the_weeks_around_today_is_no_school_after_the_last_lesson_too() -> None:
    found = term(date(2027, 6, 14), 28, off=[date(2027, 6, 21) + timedelta(days=offset) for offset in range(21)])
    assert facts.child_day(found, date(2027, 6, 21))["kind"] == "no_school"
    assert facts.child_day(found, date(2027, 6, 25))["kind"] == "no_school"


def test_the_summer_run_ends_null_without_the_new_years_lessons_and_at_the_first_lesson_with_them() -> None:
    summer = [date(2027, 6, 19) + timedelta(days=offset) for offset in range(51)]
    sommerferie = holiday(90, summer[0], summer[-1], "Sommerferie")
    found = term(date(2027, 6, 14), 63, sommerferie, off=summer)
    assert facts.child_day(found, date(2027, 8, 9))["kind"] == "school"
    assert days_off(found, date(2027, 7, 1)) == run("2027-06-19", "2027-08-09", False, "Sommerferie")
    not_published = term(date(2027, 6, 14), 63, sommerferie, off=[*summer, *(date(2027, 8, 9) + timedelta(days=offset) for offset in range(7))])
    assert facts.child_day(not_published, date(2027, 8, 9))["kind"] is None
    assert days_off(not_published, date(2027, 7, 1)) == run("2027-06-19", None, False, "Sommerferie")


def test_the_reach_edge_is_the_unread_date_after_a_run_holding_a_weekday() -> None:
    read_to_3_january = term(date(2026, 12, 14), 21, holiday(90, SATURDAY, date(2027, 1, 1)), off=CHRISTMAS, closed=[JULEFERIE])
    assert facts.reach_edge(read_to_3_january, date(2026, 12, 14), date(2026, 12, 21)) == date(2027, 1, 4)
    assert facts.reach_edge(read_to_3_january, date(2026, 12, 14), date(2026, 12, 18)) is None
    assert facts.reach_edge(term(date(2026, 12, 14), 7), date(2026, 12, 14), date(2026, 12, 21)) is None


def test_no_reach_edge_where_reading_ahead_cannot_tell_the_date() -> None:
    found = christmas()
    unknown = replace(found, hours={**found.hours, date(2027, 1, 4): general(date(2027, 1, 4), kind="a kind Aula adds")})
    no_timetable_yet = replace(found, window=None, held=frozenset(), held_since=None)
    monday = date(2027, 1, 4)
    request_unread = replace(found, requests=[replace(request_read(812, "Uge 1", monday, monday), detail=None)])
    away = AulaVacation(4711, EMMA.id, SATURDAY, date(2027, 1, 3), None, True)
    closures_unread = replace(found, closed=None, vacations=[away])
    for unreadable in (unknown, no_timetable_yet, request_unread, closures_unread):
        assert facts.reach_edge(unreadable, date(2026, 12, 14), date(2026, 12, 21)) is None
    hours_unread = replace(found, hours={day: hours for day, hours in found.hours.items() if day != monday})
    assert facts.reach_edge(hours_unread, date(2026, 12, 14), date(2026, 12, 21)) == monday


def test_a_date_after_the_last_lesson_read_is_an_edge_inside_the_dates_but_an_unread_one_is_not() -> None:
    planning = AulaClosedDay("SOL", "Planlægningsdag", date(2027, 6, 18), date(2027, 6, 18))
    off = [date(2027, 6, 18), *(date(2027, 6, 21) + timedelta(days=offset) for offset in range(21))]
    assert facts.reach_edge(term(date(2027, 6, 14), 28, off=off, closed=[planning]), date(2027, 6, 14), date(2027, 7, 5)) == date(2027, 6, 28)
    assert facts.reach_edge(term(date(2027, 6, 14), 14, off=off, closed=[planning]), date(2027, 6, 14), date(2027, 7, 5)) is None


# The reads: one calendar per child, and the weeks ahead a run of days off reaches


def _lessons(first: date, last: date) -> list[AulaCalendarEvent]:
    """Four lessons each weekday from `first` to `last`, of the made-up school."""
    return [
        event
        for offset in range((last - first).days + 1)
        if (day := first + timedelta(days=offset)).weekday() < 5
        for event in lessons(day, 4)
    ]


def _days_request(hass: HomeAssistant, start: date, end: date) -> dict[str, Any]:
    return {"type": DAY_SUBSCRIBE, "entry_id": entry_id_of(hass), "child_id": CHILD.id, "start": start.isoformat(), "end": end.isoformat()}


async def _subscribe(client: MockHAClientWebSocket, hass: HomeAssistant, start: date, end: date) -> tuple[int, list[dict[str, Any]]]:
    await send_keyed(client, _days_request(hass, start, end))
    answer = await client.receive_json()
    assert answer["success"], answer
    sent = await client.receive_json()
    return answer["id"], sent["event"]["days"]


def _off(sent: list[dict[str, Any]], day: date) -> dict[str, Any] | None:
    [found] = [each for each in sent if each["date"] == day.isoformat()]
    return found["days_off"]


async def _christmas(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> MockConfigEntry:
    """The made-up school closed from Saturday 19 December to Friday 1 January, its lessons again
    from Tuesday 5 January, set up on Friday 18 December."""
    aula.closed_days = [JULEFERIE_S1]
    aula.events[SCHOOL.id] = [*_lessons(date(2026, 12, 14), FRIDAY), *_lessons(FIRST_DAY, date(2027, 3, 31))]
    return await start(hass, freezer, at(FRIDAY, 10))


def _reach_asked(aula: FakeAula, after: date) -> list[tuple[date, date]]:
    """The hours asked for that start on or after `after`."""
    return [asked for asked in aula.opening_asked if asked[0] >= after]


CHRISTMAS_OFF = run("2026-12-19", "2027-01-05", False, "Juleferie")


async def test_the_first_answer_waits_for_the_reach_and_a_later_landing_sends_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _christmas(hass, aula, freezer)
    subscription, sent = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    assert _off(sent, SUNDAY) == CHRISTMAS_OFF
    assert _off(sent, FRIDAY) is None
    assert _reach_asked(aula, date(2026, 12, 28)) == [(date(2026, 12, 28), date(2027, 1, 17))]
    aula.events[SCHOOL.id] = [*_lessons(date(2026, 12, 14), FRIDAY), holiday(91, FIRST_DAY, FIRST_DAY, "Ekstra fridag"), *_lessons(date(2027, 1, 6), date(2027, 3, 31))]
    freezer.tick(REACH_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    message = await client.receive_json()
    while _off(message["event"]["days"], SUNDAY) != run("2026-12-19", "2027-01-06", False, "Juleferie"):
        assert message["id"] == subscription
        message = await client.receive_json()
    assert _reach_asked(aula, date(2026, 12, 28)) == [(date(2026, 12, 28), date(2027, 1, 17)), (date(2026, 12, 28), date(2027, 1, 10))]


async def test_a_closure_added_later_that_lengthens_a_run_triggers_the_reach_without_resubscribing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.closed_days = [JULEFERIE_S1]
    aula.opening_days = general_hours(date(2027, 1, 4), date(2027, 3, 31))
    aula.events[SCHOOL.id] = [*_lessons(date(2026, 12, 14), FRIDAY), *_lessons(date(2027, 1, 25), date(2027, 3, 31))]
    await start(hass, freezer, at(FRIDAY, 10))
    subscription, sent = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    assert _off(sent, SUNDAY) == run("2026-12-19", "2027-01-04", False, "Juleferie")
    aula.closed_days = [JULEFERIE_S1, AulaClosedDay("S1", "Ekstra fridage", date(2027, 1, 4), date(2027, 1, 22))]
    freezer.tick(PLANS_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    message = await client.receive_json()
    while _off(message["event"]["days"], SUNDAY) != run("2026-12-19", "2027-01-25", False, "Ekstra fridage"):
        assert message["id"] == subscription
        message = await client.receive_json()
    assert _reach_asked(aula, date(2027, 1, 11)) == [(date(2027, 1, 11), date(2027, 1, 31))]


async def test_two_day_subscriptions_of_different_ranges_send_equal_objects_for_one_run(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _christmas(hass, aula, freezer)
    _, first = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    _, second = await _subscribe(client, hass, SUNDAY, date(2026, 12, 23))
    assert _off(first, SUNDAY) == _off(second, SUNDAY) == _off(first, date(2026, 12, 22)) == _off(second, date(2026, 12, 22)) == CHRISTMAS_OFF


async def test_get_days_answers_days_off_as_day_subscribe_does(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _christmas(hass, aula, freezer)
    answer = await hass.services.async_call(
        DOMAIN, "get_days", targeted(hass, "get_days", {"child_id": CHILD.id, "start": "2026-12-21", "end": "2026-12-28"}), blocking=True, return_response=True
    )
    assert answer is not None
    assert [day["days_off"] for day in cast(list[dict[str, Any]], answer["days"])] == [CHRISTMAS_OFF] * 7
    _, sent = await _subscribe(client, hass, date(2026, 12, 21), date(2026, 12, 28))
    assert sent == answer["days"]


@pytest.mark.parametrize(("closed", "reached"), [(False, []), (True, [(date(2026, 12, 21), date(2027, 1, 10))])])
async def test_a_reach_read_happens_only_for_a_run_holding_a_weekday_that_stops_at_an_unread_date(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, closed: bool, reached: list[tuple[date, date]]
) -> None:
    monday = date(2026, 12, 7)
    aula.events[SCHOOL.id] = [event for event in _lessons(monday, date(2027, 1, 29)) if not closed or event.start_datetime.date() != FRIDAY]
    aula.closed_days = [AulaClosedDay("S1", "Planlægningsdag", FRIDAY, FRIDAY)] if closed else []
    await start(hass, freezer, at(monday, 10))
    _, sent = await _subscribe(client, hass, monday, date(2026, 12, 19))
    assert _reach_asked(aula, date(2026, 12, 19)) == reached
    expected = run("2026-12-18", "2026-12-21", False, "Planlægningsdag") if closed else None
    assert _off(sent, FRIDAY) == expected


async def test_an_ordinary_week_makes_no_extra_aula_call_monday_included(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    monday = date(2026, 12, 7)
    aula.events[SCHOOL.id] = _lessons(monday, date(2027, 1, 29))
    await start(hass, freezer, at(monday, 10))
    hours, calendar = list(aula.opening_asked), list(aula.calendar_asked)
    _, sent = await _subscribe(client, hass, monday, date(2026, 12, 21))
    assert aula.opening_asked[len(hours):] == [(monday, date(2026, 12, 13)), (date(2026, 12, 14), date(2026, 12, 20))]
    assert aula.calendar_asked == calendar
    assert _off(sent, date(2026, 12, 12)) == run("2026-12-12", "2026-12-14", True)
    assert _off(sent, date(2026, 12, 19)) == run("2026-12-19", None, None)


async def test_the_shared_weekly_calendar_is_read_no_more_often_than_the_coordinator_rereads_the_profile(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    monday = date(2026, 12, 7)
    aula.events[SCHOOL.id] = _lessons(date(2026, 11, 30), date(2027, 1, 29))
    entry = await start(hass, freezer, at(FRIDAY, 10))

    def week_read() -> list[tuple[date, date]]:
        return [asked for asked in aula.calendar_asked if asked[0] == monday]

    await _subscribe(client, hass, monday, date(2026, 12, 21))
    await _subscribe(client, hass, monday, date(2026, 12, 14))
    assert week_read() == [(monday, FRIDAY)]
    await entry_refreshed(hass)
    assert week_read() == [(monday, FRIDAY)]
    freezer.tick(timedelta(hours=2, minutes=1))
    await entry.runtime_data.calendar_coordinator.async_refresh()
    await hass.async_block_till_done()
    assert week_read() == [(monday, FRIDAY)] * 2


async def test_calendar_kept_per_child_institution_profile_not_per_institution(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    own = AulaInstitutionProfile(id=13, institution_code="S1", institution_name="School")
    sibling = replace(SIBLING, institution_profile=own)
    fake = FakeAula(replace(PARENT, children=[CHILD, sibling]))
    fake.events = {SCHOOL.id: _lessons(date(2026, 11, 30), FRIDAY), own.id: []}
    with patch("custom_components.aula_connect.AulaClient", return_value=fake):
        entry = await start(hass, freezer, at(FRIDAY, 10))
        for child in (CHILD, sibling):
            await hass.services.async_call(
                DOMAIN, "get_days", targeted(hass, "get_days", {"child_id": child.id, "start": "2026-12-07", "end": "2026-12-14"}), blocking=True, return_response=True
            )
    plans = entry.runtime_data.plans
    kept, apart = plans.kept(CHILD.id), plans.kept(sibling.id)
    assert kept is not None and apart is not None
    assert len(kept.calendar[date(2026, 12, 7)].events) == 20
    assert apart.calendar[date(2026, 12, 7)].events == []


async def test_the_summer_run_reaches_its_end_in_at_most_three_rounds_with_one_hours_and_one_calendar_call_each(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    last_day = date(2027, 6, 18)
    aula.events[SCHOOL.id] = [*_lessons(date(2027, 6, 14), last_day), holiday(90, date(2027, 6, 19), date(2027, 8, 8), "Sommerferie"), *_lessons(date(2027, 8, 9), date(2027, 9, 3))]
    await start(hass, freezer, at(last_day, 10))
    calendar = len(aula.calendar_asked)
    _, sent = await _subscribe(client, hass, date(2027, 6, 14), date(2027, 6, 28))
    assert _off(sent, date(2027, 6, 26)) == run("2027-06-19", "2027-08-09", False, "Sommerferie")
    assert _reach_asked(aula, date(2027, 6, 28)) == [
        (date(2027, 6, 28), date(2027, 7, 18)), (date(2027, 7, 19), date(2027, 8, 8)), (date(2027, 8, 9), date(2027, 8, 29))
    ]
    assert aula.calendar_asked[calendar:] == [
        (date(2027, 6, 14), last_day), (date(2027, 7, 2), date(2027, 7, 19)), (date(2027, 7, 19), date(2027, 8, 9)), (date(2027, 8, 9), date(2027, 8, 30))
    ]


async def test_the_summer_run_s_end_is_null_while_the_new_year_s_lessons_are_not_in_aula(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    last_day = date(2027, 6, 18)
    aula.events[SCHOOL.id] = [*_lessons(date(2027, 6, 14), last_day), holiday(90, date(2027, 6, 19), date(2027, 8, 8), "Sommerferie")]
    await start(hass, freezer, at(last_day, 10))
    _, sent = await _subscribe(client, hass, date(2027, 6, 14), date(2027, 6, 28))
    assert _off(sent, date(2027, 6, 26)) == run("2027-06-19", None, False, "Sommerferie")
    assert len(_reach_asked(aula, date(2027, 6, 28))) == 3


async def test_a_run_longer_than_nine_weeks_beyond_the_dates_has_end_null(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    last_day = date(2027, 6, 18)
    aula.events[SCHOOL.id] = [*_lessons(date(2027, 6, 14), last_day), *_lessons(date(2027, 10, 4), date(2027, 10, 29))]
    aula.closed_days = [AulaClosedDay("S1", "Ombygning", date(2027, 6, 19), date(2027, 10, 3))]
    await start(hass, freezer, at(last_day, 10))
    _, sent = await _subscribe(client, hass, date(2027, 6, 14), date(2027, 6, 28))
    assert _off(sent, date(2027, 6, 26)) == run("2027-06-19", None, False, "Ombygning")
    assert _reach_asked(aula, date(2027, 6, 28))[-1] == (date(2027, 8, 9), date(2027, 8, 29))
    assert _reach_asked(aula, date(2027, 8, 30)) == []


async def test_reach_weeks_never_set_plans_nor_note_planned_and_survive_the_15_minute_rule_and_async_changed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    entry = await _christmas(hass, aula, freezer)
    aula.presence_plans = [plan(date(2027, 1, 5), 5501, time(7, 45), time(15))]
    runtime = entry.runtime_data
    with patch.object(FamilyMemory, "note_planned") as noted:
        await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    reach = [date(2026, 12, 28), date(2027, 1, 4)]
    assert all(call.args[1] < date(2026, 12, 28) for call in noted.call_args_list)
    kept = runtime.plans.kept(CHILD.id)
    assert kept is not None
    assert sorted(kept.reach) == [*reach, date(2027, 1, 11)] and sorted(kept.weeks) == [date(2026, 12, 14), date(2026, 12, 21)]
    assert date(2027, 1, 5) not in day_inputs(runtime, CHILD).plans
    freezer.tick(PLANS_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    runtime.plans.async_changed([CHILD.id])
    await hass.async_block_till_done()
    assert sorted(kept.reach) == reach


async def test_reach_weeks_are_reread_once_a_day_and_dropped_after_the_last_subscription_lingers_out(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    entry = await _christmas(hass, aula, freezer)
    subscription, _ = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    freezer.tick(timedelta(hours=12))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _reach_asked(aula, date(2026, 12, 28)) == [(date(2026, 12, 28), date(2027, 1, 17))]
    freezer.tick(timedelta(hours=12))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _reach_asked(aula, date(2026, 12, 28)) == [(date(2026, 12, 28), date(2027, 1, 17)), (date(2026, 12, 28), date(2027, 1, 10))]
    await _unsubscribe(client, subscription)
    plans = entry.runtime_data.plans
    kept = plans.kept(CHILD.id)
    assert kept is not None and sorted(kept.reach) == [date(2026, 12, 28), date(2027, 1, 4)]
    freezer.tick(PLANS_INTERVAL)
    await hass.services.async_call(
        DOMAIN, "get_days", targeted(hass, "get_days", {"child_id": CHILD.id, "start": "2026-12-14", "end": "2026-12-15"}), blocking=True, return_response=True
    )
    assert kept.reach == {}


async def test_a_failed_reach_read_leaves_the_bound_null_and_is_retried_after_the_interval(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _christmas(hass, aula, freezer)
    read = aula.get_opening_hours

    async def failing_ahead(children: list[AulaChildProfile], first: date, last: date) -> list[AulaOpeningDay]:
        if first >= date(2026, 12, 28):
            raise ConnectionError("Aula answered HTTP 500")
        return await read(children, first, last)

    with patch.object(aula, "get_opening_hours", failing_ahead):
        subscription, sent = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
        assert _off(sent, SUNDAY) == run("2026-12-19", None, False, "Juleferie")
        freezer.tick(PLANS_INTERVAL / 2)
        await entry_refreshed(hass)
    freezer.tick(PLANS_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    message = await client.receive_json()
    while _off(message["event"]["days"], SUNDAY) != CHRISTMAS_OFF:
        assert message["id"] == subscription
        message = await client.receive_json()
    assert _reach_asked(aula, date(2026, 12, 28)) == [(date(2026, 12, 28), date(2027, 1, 17))]


async def entry_refreshed(hass: HomeAssistant) -> None:
    """Read the entry's data again, as its coordinator does at its interval."""
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_weeks_ahead_a_day_old_that_cannot_be_read_again_keep_what_was_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    entry = await _christmas(hass, aula, freezer)
    await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    kept = entry.runtime_data.plans.kept(CHILD.id)
    assert kept is not None
    [read_at] = {hours.read_at for hours in kept.reach.values()}
    read = aula.get_opening_hours
    asked: list[date] = []

    async def failing_ahead(children: list[AulaChildProfile], first: date, last: date) -> list[AulaOpeningDay]:
        if first >= date(2026, 12, 28):
            asked.append(first)
            raise ConnectionError("Aula answered HTTP 500")
        return await read(children, first, last)

    with patch.object(aula, "get_opening_hours", failing_ahead):
        freezer.tick(timedelta(days=1))
        await entry_refreshed(hass)
    assert asked == [date(2026, 12, 28)]
    kept = entry.runtime_data.plans.kept(CHILD.id)
    assert kept is not None and sorted(kept.reach) == [date(2026, 12, 28), date(2027, 1, 4)]
    assert {hours.read_at for hours in kept.reach.values()} == {read_at}


async def test_a_login_expired_while_weeks_ahead_are_read_asks_to_log_in_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _christmas(hass, aula, freezer)
    with (
        patch.object(aula, "get_opening_hours", side_effect=AulaCredentialError("The login has expired")),
        patch.object(entry, "async_start_reauth") as reauth,
    ):
        assert not await entry.runtime_data.plans.async_reach(CHILD, [date(2027, 1, 18)], Hold())
    reauth.assert_called_once_with(hass)
    kept = entry.runtime_data.plans.kept(CHILD.id)
    assert kept is not None and kept.reach == {}


async def test_attends_is_computed_once_per_date_per_payload(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    entry = await _christmas(hass, aula, freezer)
    kind = facts.day_kind
    asked: list[date] = []

    def counted(inputs: DayInputs, day: date) -> str | None:
        asked.append(day)
        return kind(inputs, day)

    with patch.object(facts, "day_kind", counted):
        days = child_days(entry.runtime_data, CHILD, date(2026, 12, 14), date(2027, 1, 11))
    assert [day["days_off"] for day in days if day["date"] == SUNDAY.isoformat()] == [run("2026-12-19", None, False, "Juleferie")]
    assert asked and sorted(asked) == sorted(set(asked))


async def _unsubscribe(client: MockHAClientWebSocket, subscription: int) -> None:
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": subscription})
    while (message := await client.receive_json()).get("id") == subscription:
        pass
    assert message["success"]


async def _passes(hass: HomeAssistant, freezer: FrozenDateTimeFactory, step: timedelta) -> None:
    freezer.tick(step)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _ahead_asked(aula: FakeAula, first: date, after: date) -> tuple[list[tuple[date, date]], list[tuple[date, date]]]:
    """The hours and the calendar asked for that start from `first` to the day before `after`."""
    return (
        [asked for asked in aula.opening_asked if first <= asked[0] < after],
        [asked for asked in aula.calendar_asked if first <= asked[0] < after],
    )


async def test_weeks_ahead_gone_by_are_forgotten_and_not_read_again_while_a_subscription_stays_open(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    entry = await _christmas(hass, aula, freezer)
    await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    hours, calendar = _ahead_asked(aula, date(2026, 12, 28), date(2027, 1, 15))
    assert hours == [(date(2026, 12, 28), date(2027, 1, 17))]
    freezer.move_to(at(date(2027, 1, 15), 10))
    for _ in range(3):
        await _passes(hass, freezer, REACH_INTERVAL)
        await entry.runtime_data.calendar_coordinator.async_refresh()
        await hass.async_block_till_done()
    kept = entry.runtime_data.plans.kept(CHILD.id)
    assert kept is not None and kept.reach == {}
    assert not {date(2026, 12, 28), date(2027, 1, 4)} & set(kept.calendar)
    assert _ahead_asked(aula, date(2026, 12, 28), date(2027, 1, 15)) == (hours, calendar)


async def test_weeks_ahead_let_go_are_kept_a_quarter_of_an_hour_from_when_they_were_let_go(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    entry = await _christmas(hass, aula, freezer)
    subscription, _ = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    read = _ahead_asked(aula, date(2026, 12, 28), date(2027, 3, 1))
    await _passes(hass, freezer, timedelta(hours=2))
    await _unsubscribe(client, subscription)
    freezer.tick(PLANS_INTERVAL - timedelta(minutes=1))
    subscription, sent = await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    assert _off(sent, SUNDAY) == CHRISTMAS_OFF
    assert _ahead_asked(aula, date(2026, 12, 28), date(2027, 3, 1)) == read
    kept = entry.runtime_data.plans.kept(CHILD.id)
    assert kept is not None and sorted(kept.reach) == [date(2026, 12, 28), date(2027, 1, 4)]
    await _unsubscribe(client, subscription)
    freezer.tick(PLANS_INTERVAL)
    await hass.services.async_call(
        DOMAIN, "get_days", targeted(hass, "get_days", {"child_id": CHILD.id, "start": "2026-12-14", "end": "2026-12-15"}), blocking=True, return_response=True
    )
    assert kept.reach == {}


async def test_the_calendar_of_weeks_ahead_is_read_once_a_day_not_at_each_read_of_the_calendar_coordinator(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    entry = await _christmas(hass, aula, freezer)
    await _subscribe(client, hass, date(2026, 12, 14), date(2026, 12, 28))
    calendar = _ahead_asked(aula, date(2026, 12, 28), date(2027, 3, 1))[1]
    assert calendar == [(date(2027, 1, 1), date(2027, 1, 18))]
    for _ in range(3):
        freezer.tick(timedelta(hours=2, minutes=1))
        await entry.runtime_data.calendar_coordinator.async_refresh()
        await hass.async_block_till_done()
    assert _ahead_asked(aula, date(2026, 12, 28), date(2027, 3, 1))[1] == calendar


async def test_the_calendar_of_weeks_outside_the_coordinator_s_window_is_read_in_as_few_calls_as_fit(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _christmas(hass, aula, freezer)
    asked = len(aula.calendar_asked)
    weeks = [date(2026, 12, 14) + timedelta(weeks=offset) for offset in range(5)]
    await entry.runtime_data.plans.async_calendar(CHILD, weeks)
    assert aula.calendar_asked[asked:] == [(date(2026, 12, 14), FRIDAY), (date(2027, 1, 1), date(2027, 1, 18))]
    kept = entry.runtime_data.plans.kept(CHILD.id)
    assert kept is not None and sorted(kept.calendar) == weeks
    assert len(kept.calendar[date(2027, 1, 11)].events) == 20
