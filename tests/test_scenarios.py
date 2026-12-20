"""Tests of the scenarios of a child's days, each sent by `day/subscribe` as its transcript holds it,
driven as reads of Aula through the fake client at the times they tell of."""

from __future__ import annotations

from aula_connect.api.models.aula_open_enums import DAILY_OVERVIEW_STATUS
from aula_connect.api.models.module import AulaOpeningHoursType
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from typing import Any

import pytest
from aula_connect.api.models.module import (
    AulaClosedDay,
    AulaDailyOverview,
    AulaLocation,
    AulaOpeningDay,
    AulaPresenceActivityType,
    AulaPresencePlan,
    AulaRepeatPattern,
    AulaSickReportRoute,
    AulaVacation,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import CLIENT_ID, MockConfigEntry, MockUser
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.aula_data_coordinator import DAILY_OVERVIEWS
from custom_components.aula_connect.const import DOMAIN, INSTITUTION_ZONE, account_id

from .fake_aula import CHILD, SCHOOL, FakeAula
from .keys import send_keyed
from .test_calendars import ALL_ALLOWED, DATA
from .test_child_day import holiday, lesson

PAT = {"text": "Pat Example (Mor)", "name": "Pat Example", "relation": "Mor", "group": None, "kind": "guardian", "pickup_id": None, "key": "pat example"}
"""The child's guardian as a way home names them; the name, relation and group are not parsed yet."""

NOTHING = {"lessons": 0, "cancelled": 0, "unknown": 0, "start": None, "end": None}
OFF = {"state": "off", "phase": "none", "since": None, "check_in": None, "check_out": None, "location": None, "comment": None}
JULEFERIE = AulaClosedDay("S1", "Juleferie", date(2026, 12, 19), date(2027, 1, 1))
CLOSED = {"open": False, "hours": None, "closure": {"reason": "closed_period", "name": "Juleferie", "start": "2026-12-19", "end": "2027-01-02"}}
GENERAL = {"open": True, "hours": {"open": "06:30", "close": "17:00", "kind": "general"}, "closure": None}
DAY_SUBSCRIBE = "aula_connect/day/subscribe"


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), INSTITUTION_ZONE)


def general(first: date, last: date) -> list[AulaOpeningDay]:
    """General hours, 06:30 to 17:00, of every weekday from `first` to `last`."""
    days = (first + timedelta(days=offset) for offset in range((last - first).days + 1))
    return [AulaOpeningDay("S1", day, AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17)) for day in days if day.weekday() < 5]


def plan(day: date, plan_id: int, entry: time, exit_time: time, exit_with: str = "Pat Example (Mor)", **fields: Any) -> AulaPresencePlan:
    values: dict[str, Any] = {
        "id": plan_id,
        "child_id": CHILD.id,
        "day": day,
        "activity_type": AulaPresenceActivityType.PICKED_UP_BY,
        "entry_time": entry,
        "exit_time": exit_time,
        "exit_with": exit_with,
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


def seen(status: int, check_in: time | None = None, check_out: time | None = None, **fields: Any) -> AulaDailyOverview:
    return AulaDailyOverview(id=1, institution_profile=SCHOOL, status=DAILY_OVERVIEW_STATUS.read(status), check_in_time=check_in, check_out_time=check_out, **fields)


def presence(state: str, phase: str, **fields: Any) -> dict[str, Any]:
    return {"state": state, "phase": phase, "since": None, "check_in": None, "check_out": None, "location": None, "comment": None, **fields}


def lessons(day: date, count: int, *, cancelled: int = 0) -> list[Any]:
    """`count` lessons of 45 minutes from 08:00, with breaks of a quarter, the last `cancelled` cancelled."""
    found: list[Any] = []
    for number in range(count):
        start = datetime.combine(day, time(8)) + timedelta(hours=number)
        status = "cancelled" if number >= count - cancelled else "normal"
        found.append(lesson(day.toordinal() * 10 + number, day, start.time(), (start + timedelta(minutes=45)).time(), status))
    return found


@pytest.fixture
async def connect(hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_admin_user: MockUser) -> Callable[[], Awaitable[MockHAClientWebSocket]]:
    """Connects a websocket client at the time the clock shows, with a token of that time."""
    assert await async_setup_component(hass, "calendar", {})

    async def connected() -> MockHAClientWebSocket:
        refresh_token = await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
        return await hass_ws_client(hass, hass.auth.async_create_access_token(refresh_token))

    return connected


async def start(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: datetime) -> MockConfigEntry:
    """Set up the made-up account's entry at `when`."""
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(when)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account_id("parent"), title="Aula", data={**DATA, "entity_prefix": "Aula"}, options=ALL_ALLOWED, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def read(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, when: datetime, *overviews: AulaDailyOverview) -> None:
    """Read Aula at `when`, its round and then the daily overviews, which answer `overviews`."""
    aula.daily_overviews = list(overviews)
    freezer.move_to(when)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    await coordinator.async_refresh()
    await coordinator.async_read(DAILY_OVERVIEWS)
    await hass.async_block_till_done()


async def days(connect: Callable[[], Awaitable[MockHAClientWebSocket]], hass: HomeAssistant, first: date, end: date) -> list[dict[str, Any]]:
    """The child's days from `first` to the day before `end`, as `day/subscribe` sends them at once."""
    client = await connect()
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await send_keyed(client, {"type": DAY_SUBSCRIBE, "entry_id": entry.entry_id, "child_id": CHILD.id, "start": first.isoformat(), "end": end.isoformat()})
    answer = await client.receive_json()
    assert answer["success"], answer
    sent = await client.receive_json()
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": answer["id"]})
    assert (await client.receive_json())["success"]
    await client.close()
    return sent["event"]["days"]


@pytest.mark.transcript("S1 a closed Saturday with Friday's times carried", commands={DAY_SUBSCRIBE})
async def test_s1_a_closed_saturday_is_off_and_friday_keeps_its_own_times(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    friday = date(2026, 12, 18)
    aula.opening_days = [AulaOpeningDay("S1", friday, AulaOpeningHoursType.SPECIFIC_OPENING_HOURS, time(6, 30), time(13))]
    aula.closed_days = [JULEFERIE]
    aula.events[SCHOOL.id] = lessons(friday, 4)
    aula.presence_plans = [plan(friday, 5502, time(7, 45), time(13))]
    await start(hass, freezer, at(friday, 7))
    await read(hass, aula, freezer, at(friday, 7, 50), seen(3, time(7, 45)))
    await read(hass, aula, freezer, at(friday, 13, 5), seen(8, time(7, 45), time(12, 53)))
    await read(hass, aula, freezer, at(date(2026, 12, 19), 10), seen(0, time(7, 45), time(12, 53)))

    sent = await days(connect, hass, friday, date(2026, 12, 21))
    assert (sent[0]["kind"], sent[0]["attends"]) == ("school", True)
    assert sent[0]["institution"] == {"open": True, "hours": {"open": "06:30", "close": "13:00", "kind": "specific"}, "closure": None}
    assert sent[0]["school"] == {"lessons": 4, "cancelled": 0, "unknown": 0, "start": "2026-12-18T08:00:00+01:00", "end": "2026-12-18T11:45:00+01:00"}
    assert sent[0]["planned"] is not None and (sent[0]["planned"]["id"], sent[0]["planned"]["exit_with"]) == (5502, PAT)
    assert sent[0]["presence"] == presence("gone", "gone", check_in="07:45", check_out="12:53")
    for weekend in sent[1:]:
        assert (weekend["kind"], weekend["attends"], weekend["institution"], weekend["planned"], weekend["presence"]) == ("closed", False, CLOSED, None, OFF)


@pytest.mark.transcript("S2 to S4 a Monday before check-in, checked in and gone", commands={DAY_SUBSCRIBE})
async def test_s2_to_s4_a_monday_dates_only_the_times_its_status_brings(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    monday = date(2026, 12, 14)
    aula.opening_days = general(monday, date(2026, 12, 18))
    aula.events[SCHOOL.id] = lessons(monday, 6)
    aula.presence_plans = [plan(monday, 5501, time(7, 45), time(15, 30))]
    await start(hass, freezer, at(monday, 6, 55))
    end = monday + timedelta(days=1)

    await read(hass, aula, freezer, at(monday, 7), seen(0, time(7, 41), time(15, 12)))
    [day] = await days(connect, hass, monday, end)
    assert (day["kind"], day["institution"], day["school"]["lessons"]) == ("school", GENERAL, 6)
    assert day["planned"] is not None and (day["planned"]["entry"], day["planned"]["leaves_by"]) == ("07:45", "15:30")
    assert day["presence"] == presence("not_arrived", "expected")

    await read(hass, aula, freezer, at(monday, 9, 5), seen(3, time(7, 52), time(15, 12)))
    [day] = await days(connect, hass, monday, end)
    assert day["presence"] == presence("present", "in_care", check_in="07:52")

    await read(hass, aula, freezer, at(monday, 15, 35), seen(8, time(7, 52), time(15, 31)))
    [day] = await days(connect, hass, monday, end)
    assert day["presence"] == presence("gone", "gone", check_in="07:52", check_out="15:31")

    await read(hass, aula, freezer, at(monday, 21), seen(0, time(7, 52), time(15, 31)))
    [day] = await days(connect, hass, monday, end)
    assert day["presence"] == presence("gone", "gone", check_in="07:52", check_out="15:31")


@pytest.mark.transcript("S5 sick", commands={DAY_SUBSCRIBE})
async def test_s5_a_sick_day_brings_no_times_and_tells_what_was_written(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    tuesday = date(2026, 12, 15)
    aula.opening_days = general(tuesday, date(2026, 12, 18))
    aula.events[SCHOOL.id] = lessons(tuesday, 7)
    aula.presence_plans = [plan(tuesday, 5501, time(7, 45), time(15, 30))]
    entry = await start(hass, freezer, at(tuesday, 7))
    await read(hass, aula, freezer, at(tuesday, 8, 30), seen(1, time(7, 52), time(15, 31)))
    entry.runtime_data.memory.note_wrote(CHILD.id, 1, at(tuesday, 7, 15))
    await hass.async_block_till_done()
    [day] = await days(connect, hass, tuesday, tuesday + timedelta(days=1))
    assert (day["kind"], day["school"]["lessons"], day["wrote"]) == ("school", 7, True)
    assert day["presence"] == presence("sick", "not_coming", since="2026-12-15")

    await read(hass, aula, freezer, at(tuesday + timedelta(days=1), 8, 30), seen(1))
    [_, wednesday] = await days(connect, hass, tuesday, tuesday + timedelta(days=2))
    assert (wednesday["presence"]["state"], wednesday["presence"]["since"], wednesday["wrote"]) == ("sick", "2026-12-15", False)


@pytest.mark.transcript("S6 absent", commands={DAY_SUBSCRIBE})
async def test_s6_a_day_absent_without_a_vacation_is_absent_since_that_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    wednesday = date(2026, 12, 16)
    aula.opening_days = general(wednesday, date(2026, 12, 18))
    aula.presence_plans = [plan(wednesday, 6601, time(8), time(15))]
    await start(hass, freezer, at(wednesday, 7))
    await read(hass, aula, freezer, at(wednesday, 9), seen(2))
    [day] = await days(connect, hass, wednesday, wednesday + timedelta(days=1))
    assert (day["kind"], day["attends"], day["vacation"], day["school"]) == ("open", True, None, NOTHING)
    assert day["presence"] == presence("absent", "not_coming", since="2026-12-16")


@pytest.mark.parametrize(
    "status",
    [
        pytest.param(2, id="absent", marks=pytest.mark.transcript("S7 vacation, absent", commands={DAY_SUBSCRIBE})),
        pytest.param(0, id="not arrived", marks=pytest.mark.transcript("S7 vacation, not arrived", commands={DAY_SUBSCRIBE})),
    ],
)
async def test_s7_a_registered_vacation_wins_over_the_status(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]], status: int
) -> None:
    thursday = date(2026, 12, 17)
    aula.opening_days = general(thursday, date(2026, 12, 18))
    aula.vacations = [AulaVacation(4711, CHILD.id, thursday, date(2026, 12, 18), "Hos bedsteforældre", True)]
    aula.presence_plans = [plan(thursday, 6601, time(8), time(15))]
    await start(hass, freezer, at(thursday, 7))
    await read(hass, aula, freezer, at(thursday, 10), seen(status))
    [day] = await days(connect, hass, thursday, thursday + timedelta(days=1))
    assert (day["kind"], day["attends"], day["planned"]) == ("vacation", False, None)
    assert day["vacation"] == {
        "source": "registered", "vacation_id": 4711, "vacation_request_id": None, "start": "2026-12-17", "end": "2026-12-19",
        "title": None, "comment": "Hos bedsteforældre", "editable": True,
    }
    assert day["presence"] == presence("vacation", "not_coming", since="2026-12-17")


@pytest.mark.transcript("S8 a weekday holiday in a closed period", commands={DAY_SUBSCRIBE})
async def test_s8_a_weekday_in_a_closed_period_is_closed_with_its_holiday(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    tuesday = date(2026, 12, 22)
    aula.closed_days = [JULEFERIE]
    aula.events[SCHOOL.id] = [holiday(90210, date(2026, 12, 19), date(2027, 1, 1))]
    await start(hass, freezer, at(tuesday, 8))
    await read(hass, aula, freezer, at(tuesday, 10), seen(8, time(7, 52), time(15, 31)))
    [day] = await days(connect, hass, tuesday, tuesday + timedelta(days=1))
    assert (day["kind"], day["attends"], day["institution"], day["holiday"]) == ("closed", False, CLOSED, {"event_id": 90210, "title": "Juleferie"})
    assert (day["planned"], day["presence"]) == (None, OFF)


@pytest.mark.transcript("S9 the presence module is off", commands={DAY_SUBSCRIBE, "aula_connect/child/subscribe"})
async def test_s9_a_child_aula_registers_no_presence_of_is_not_registered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    """Aula lists no hours, no daily overview and no plans of the child."""
    monday = date(2026, 12, 14)
    aula.routes = {CHILD.id: AulaSickReportRoute.TABULEX}
    aula.events[SCHOOL.id] = lessons(monday, 6, cancelled=1)
    await start(hass, freezer, at(monday, 9))
    await read(hass, aula, freezer, at(monday, 10))
    [day] = await days(connect, hass, monday, monday + timedelta(days=1))
    assert (day["kind"], day["attends"], day["institution"]) == ("school", True, {"open": None, "hours": None, "closure": None})
    assert day["school"] == {"lessons": 5, "cancelled": 1, "unknown": 0, "start": "2026-12-14T08:00:00+01:00", "end": "2026-12-14T12:45:00+01:00"}
    assert (day["planned"], day["presence"]) == (None, presence("not_registered", "none"))
    client = await connect()
    await send_keyed(client, {"type": "aula_connect/child/subscribe"})
    assert (await client.receive_json())["success"]
    [child] = (await client.receive_json())["event"]["children"]
    assert (child["registers_presence"], child["sick_route"], child["timetable"]) == (False, "tabulex", True)


def _in_care(status: int, state: str, **fields: Any) -> Any:
    name = state.replace("_", " ")
    marks = pytest.mark.transcript(f"S10 in care, {name}", commands={DAY_SUBSCRIBE})
    return pytest.param(status, state, {"check_in": "08:05", "comment": "Tur i skoven, husk gummistøvler", **fields}, id=name, marks=marks)


@pytest.mark.parametrize(
    ("status", "state", "fields"),
    [
        _in_care(4, "field_trip"),
        _in_care(5, "sleeping"),
        _in_care(6, "spare_time_activity"),
        _in_care(7, "physical_placement", location={"name": "Gymnastiksalen", "description": None, "icon": None}),
    ],
)
async def test_s10_a_status_in_care_brings_the_check_in_and_the_comment_of_today(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    connect: Callable[[], Awaitable[MockHAClientWebSocket]],
    status: int,
    state: str,
    fields: dict[str, Any],
) -> None:
    thursday = date(2026, 12, 17)
    aula.opening_days = general(thursday, date(2026, 12, 18))
    await start(hass, freezer, at(thursday, 8))
    place = AulaLocation(description="", id=3, name="Gymnastiksalen", icon="")
    await read(hass, aula, freezer, at(thursday, 10, 30), seen(status, time(8, 5), comment="Tur i skoven, husk gummistøvler", location=place))
    [day] = await days(connect, hass, thursday, thursday + timedelta(days=1))
    assert day["presence"] == presence(state, "in_care", **fields)


@pytest.mark.transcript("S11 a date a week ahead", commands={DAY_SUBSCRIBE})
async def test_s11_a_date_ahead_is_upcoming_with_its_plan_in_a_series_every_other_week(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    monday = date(2026, 12, 7)
    aula.opening_days = [AulaOpeningDay("S1", monday, AulaOpeningHoursType.SPECIFIC_OPENING_HOURS, time(6, 30), time(15))]
    aula.events[SCHOOL.id] = lessons(monday, 6)
    every_other = {"activity_type": AulaPresenceActivityType.GO_HOME_WITH, "repeat_pattern": AulaRepeatPattern.EVERY_2_WEEKS, "repeat_from": date(2026, 11, 23)}
    aula.presence_plans = [plan(day, 7702, time(7, 45), time(14), "Oliver Jensen (3.A)", **every_other) for day in (date(2026, 11, 23), monday)]
    await start(hass, freezer, at(date(2026, 11, 30), 9))
    await read(hass, aula, freezer, at(date(2026, 11, 30), 10), seen(0))
    [day, *_] = await days(connect, hass, monday, date(2026, 12, 14))
    assert (day["kind"], day["attends"], day["school"]["lessons"]) == ("school", True, 6)
    assert day["institution"] == {"open": True, "hours": {"open": "06:30", "close": "15:00", "kind": "specific"}, "closure": None}
    assert day["planned"] == {
        "id": 7702, "entry": "07:45", "exit": "14:00", "leaves_by": "14:00", "exit_type": "go_home_with",
        "exit_with": {"text": "Oliver Jensen (3.A)", "name": "Oliver Jensen", "relation": None, "group": "3.A", "kind": "child", "pickup_id": None, "key": "oliver jensen"},
        "self_decider": None, "spare_time": None, "comment": None, "outside_opening_hours": False,
        "series": {"repeat": "every_2_weeks", "start": "2026-11-23", "end": None, "parity": "even"},
    }
    assert day["presence"] == presence("upcoming", "expected")


@pytest.mark.transcript("S12 past dates", commands={DAY_SUBSCRIBE})
async def test_s12_past_dates_are_settled_from_their_records(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    monday = date(2026, 11, 30)
    week = [monday + timedelta(days=offset) for offset in range(5)]
    aula.opening_days = general(monday, date(2026, 12, 11))
    await start(hass, freezer, at(monday, 7))
    await read(hass, aula, freezer, at(week[0], 15, 25), seen(8, time(7, 50), time(15, 20)))
    await read(hass, aula, freezer, at(week[1], 8, 30), seen(1))
    await read(hass, aula, freezer, at(week[2], 8), seen(3, time(7, 58)))
    await read(hass, aula, freezer, at(week[3], 17, 10), seen(0))
    freezer.move_to(at(date(2026, 12, 5), 10))
    sent = await days(connect, hass, monday, date(2026, 12, 5))
    assert [day["presence"] for day in sent] == [
        presence("gone", "gone", check_in="07:50", check_out="15:20"),
        presence("sick", "not_coming", since="2026-12-01"),
        presence("gone", "gone", check_in="07:58"),
        presence("did_not_come", "not_coming"),
        {"state": None, "phase": None, "since": None, "check_in": None, "check_out": None, "location": None, "comment": None},
    ]


def weekdays_of_lessons(first: date, last: date) -> list[Any]:
    """Four lessons each weekday from `first` to `last`."""
    days = (first + timedelta(days=offset) for offset in range((last - first).days + 1))
    return [found for day in days if day.weekday() < 5 for found in lessons(day, 4)]


@pytest.mark.transcript("S13 a plain weekend", commands={DAY_SUBSCRIBE})
async def test_s13_a_plain_weekend_is_a_run_of_days_off_that_ends_on_monday(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    friday = date(2026, 12, 11)
    aula.opening_days = general(date(2026, 12, 7), date(2026, 12, 18))
    aula.events[SCHOOL.id] = weekdays_of_lessons(date(2026, 12, 7), date(2026, 12, 18))
    await start(hass, freezer, at(friday, 9))
    sent = await days(connect, hass, friday, date(2026, 12, 15))
    weekend = {"start": "2026-12-12", "end": "2026-12-14", "weekend": True, "name": None}
    assert [day["days_off"] for day in sent] == [None, weekend, weekend, None]


@pytest.mark.transcript("S14 a closed period ending ahead of the dates asked for", commands={DAY_SUBSCRIBE})
async def test_s14_a_closed_period_ends_on_its_first_school_day_read_ahead_of_the_dates(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    friday = date(2026, 12, 18)
    aula.opening_days = general(date(2026, 12, 14), friday)
    aula.closed_days = [JULEFERIE]
    aula.events[SCHOOL.id] = [*weekdays_of_lessons(date(2026, 12, 14), friday), *weekdays_of_lessons(date(2027, 1, 5), date(2027, 1, 29))]
    await start(hass, freezer, at(friday, 9))
    sent = await days(connect, hass, friday, date(2026, 12, 23))
    juleferie = {"start": "2026-12-19", "end": "2027-01-05", "weekend": False, "name": "Juleferie"}
    assert [day["days_off"] for day in sent] == [None, juleferie, juleferie, juleferie, juleferie]
