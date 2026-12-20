"""Tests that a child's daily overview is dated to today only on a day the child attends its
institution, as Aula answers with the last day it registered on any other."""

from __future__ import annotations

from aula_connect.api.models.module import AulaOpeningHoursType
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.models.module import AulaClosedDay, AulaDailyOverview, AulaLocation, AulaOpeningDay, AulaPresenceStatus
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import CLIENT_ID, MockUser
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN

from .contract import CONTRACT
from .fake_aula import CHILD, SCHOOL, FakeAula
from .keys import send_keyed
from .test_calendars import TZ, at, set_up

SATURDAY = at(2, 10, 0, month=1, year=2027)
CLOSED_WEDNESDAY = at(30, 10, 0)
OPEN_TUESDAY = at(29, 10, 0)
HOLIDAY_THURSDAY = at(31, 10, 0)
SATURDAY_BEYOND_THE_HOURS_READ = at(16, 10, 0, month=1, year=2027)
HOLIDAY = [AulaClosedDay("S1", "Holiday", date(2026, 12, 31), date(2027, 1, 1))]
PRESENCE_SENSORS = {
    f"sensor.aula_{key}_alma_school": f"sensor.aula_<child>_<institution>_{key}" for key in ("status", "presence", "present_duration")
}
"""The presence sensors of the made-up child, each with the entity the contract names it by."""


def _last_registered_day() -> AulaDailyOverview:
    """An overview of a day the child was checked out early in the afternoon, as Aula keeps
    answering until the institution opens again."""
    return AulaDailyOverview(
        id=1,
        institution_profile=SCHOOL,
        status=AulaPresenceStatus.CHECKED_OUT,
        check_in_time_expected=time(8, 0),
        check_in_time=time(8, 0),
        check_out_time_expected=time(13, 30),
        check_out_time=time(13, 30),
        exit_with="Grandmother",
        location=AulaLocation(description="Playground", id=1, name="Outside", icon="tree"),
    )


@pytest.fixture
async def client(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_admin_user: MockUser
) -> Callable[[], Awaitable[MockHAClientWebSocket]]:
    """Connects a websocket client at the time the clock shows, with a token of that time."""
    assert await async_setup_component(hass, "calendar", {})

    async def connect() -> MockHAClientWebSocket:
        refresh_token = await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
        return await hass_ws_client(hass, hass.auth.async_create_access_token(refresh_token))

    return connect


async def _on(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, when: datetime) -> None:
    """Set up the entry, then read Aula anew at `when`, the overview of the last registered day given."""
    await set_up(hass, freezer)
    aula.daily_overviews = [_last_registered_day()]
    freezer.move_to(when)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_refresh()
    await hass.async_block_till_done()


async def _days(hass: HomeAssistant, connect: Callable[[], Awaitable[MockHAClientWebSocket]], start: date, end: date) -> list[dict[str, Any]]:
    client = await connect()
    [entry] = hass.config_entries.async_entries(DOMAIN)
    message = {"type": "aula_connect/day/subscribe", "entry_id": entry.entry_id, "child_id": CHILD.id, "start": start.isoformat(), "end": end.isoformat()}
    await send_keyed(client, message)
    answer = await client.receive_json()
    assert answer["success"], answer
    return (await client.receive_json())["event"]["days"]


async def _today(hass: HomeAssistant, connect: Callable[[], Awaitable[MockHAClientWebSocket]]) -> dict[str, Any]:
    today = datetime.now(TZ).date()
    [day] = await _days(hass, connect, today, today + timedelta(days=1))
    return day


def _own_attributes(name: str, attributes: Any) -> dict[str, Any]:
    """The attributes the contract names for the presence sensor `name`, as its state carries them."""
    [entity] = [found for found in CONTRACT["entities"]["list"] if found["entity_id"] == PRESENCE_SENSORS[name]]
    return {key: attributes[key] for key in entity["attributes"]}


def _remembered(hass: HomeAssistant, day: date) -> tuple[Any, bool]:
    [entry] = hass.config_entries.async_entries(DOMAIN)
    memory = entry.runtime_data.memory
    record = memory.records(CHILD.id).get(day)
    return None if record is None else (record.status, record.check_in, record.check_out), memory.was_sick(CHILD.id, day)


OFF: dict[str, Any] = {"state": "off", "phase": "none", "since": None, "check_in": None, "check_out": None, "location": None, "comment": None}
"""The presence of a day the child does not attend."""


@pytest.mark.parametrize(
    ("when", "opening", "closed"),
    [
        (SATURDAY, [], []),
        (CLOSED_WEDNESDAY, [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.CLOSED_DAY, None, None)], []),
        (HOLIDAY_THURSDAY, [], HOLIDAY),
    ],
    ids=["weekend", "closed day by the hours", "weekday of Aula's closed days"],
)
async def test_a_day_the_child_does_not_attend_is_off_without_times_and_nothing_is_remembered_of_it(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: Callable[[], Awaitable[MockHAClientWebSocket]],
    when: datetime,
    opening: list[AulaOpeningDay],
    closed: list[AulaClosedDay],
) -> None:
    aula.opening_days = opening
    aula.closed_days = closed
    await _on(hass, aula, freezer, when)
    assert (await _today(hass, client))["presence"] == OFF
    expected = {"sensor.aula_status_alma_school": "off", "sensor.aula_presence_alma_school": "none", "sensor.aula_present_duration_alma_school": "unknown"}
    for name, value in expected.items():
        state = hass.states.get(name)
        assert state is not None and state.state == value, name
        attributes = _own_attributes(name, state.attributes)
        assert attributes.pop("main_group") is not None, name
        assert all(value is None for key, value in attributes.items() if key.startswith("check_") or key.startswith("location_")), (name, attributes)
    assert _remembered(hass, when.date()) == (None, False)


async def test_the_closed_days_last_read_are_kept_where_they_cannot_be_read_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    aula.closed_days = HOLIDAY
    await set_up(hass, freezer)
    aula.daily_overviews = [_last_registered_day()]
    freezer.move_to(HOLIDAY_THURSDAY)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(aula, "get_closed_days", side_effect=ConnectionError("down")) as failing:
        await entry.runtime_data.data_coordinator.async_refresh()
        await hass.async_block_till_done()
    assert failing.call_count == 2
    assert (await _today(hass, client))["presence"] == OFF
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "off"


async def test_a_sick_status_aula_keeps_from_the_last_registered_day_is_not_remembered_on_a_closed_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.SICK)]
    freezer.move_to(SATURDAY)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_read("daily overviews")
    assert _remembered(hass, SATURDAY.date()) == (None, False)


@pytest.mark.parametrize(
    ("when", "opening", "closed"),
    [
        (OPEN_TUESDAY, [], []),
        (SATURDAY, [AulaOpeningDay("S1", date(2027, 1, 2), AulaOpeningHoursType.SPECIFIC_OPENING_HOURS, time(9), time(13))], []),
        (HOLIDAY_THURSDAY, [], [AulaClosedDay("OTHER", "Holiday", date(2026, 12, 31), date(2027, 1, 1))]),
    ],
    ids=["weekday", "weekend day with hours", "weekday another institution is closed"],
)
async def test_a_day_the_child_attends_dates_the_times_aula_tells(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: Callable[[], Awaitable[MockHAClientWebSocket]],
    when: datetime,
    opening: list[AulaOpeningDay],
    closed: list[AulaClosedDay],
) -> None:
    aula.opening_days = opening
    aula.closed_days = closed
    await _on(hass, aula, freezer, when)
    presence = (await _today(hass, client))["presence"]
    assert (presence["state"], presence["check_in"], presence["check_out"]) == ("gone", "08:00", "13:30")
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "gone"
    assert _remembered(hass, when.date()) == ((AulaPresenceStatus.CHECKED_OUT, time(8), time(13, 30)), False)


async def test_where_the_opening_hours_could_not_be_read_a_weekdays_overview_is_dated_to_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    with patch.object(aula, "get_opening_hours", side_effect=ConnectionError("down")):
        await _on(hass, aula, freezer, OPEN_TUESDAY)
    assert (await _today(hass, client))["presence"]["check_out"] == "13:30"
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "gone"


async def test_where_the_opening_hours_could_not_be_read_a_weekends_overview_is_not_dated(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    aula.daily_overviews = [_last_registered_day()]
    freezer.move_to(SATURDAY_BEYOND_THE_HOURS_READ)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(aula, "get_opening_hours", side_effect=ConnectionError("down")):
        await entry.runtime_data.data_coordinator.async_read("daily overviews")
        await hass.async_block_till_done()
    assert _remembered(hass, SATURDAY_BEYOND_THE_HOURS_READ.date()) == (None, False)


async def test_general_hours_inside_a_closed_period_are_closed_and_not_dated(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 31), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17))]
    aula.closed_days = HOLIDAY
    await _on(hass, aula, freezer, HOLIDAY_THURSDAY)
    day = await _today(hass, client)
    assert (day["kind"], day["attends"], day["presence"]) == ("closed", False, OFF)
    assert day["institution"] == {"open": False, "hours": None, "closure": {"reason": "closed_period", "name": "Holiday", "start": "2026-12-31", "end": "2027-01-02"}}
    assert _remembered(hass, HOLIDAY_THURSDAY.date()) == (None, False)


async def test_closed_saturday_with_fridays_times_is_off_without_times(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    """S1, read through the fake client, with the memory saved and loaded again between the dates."""
    friday, saturday = date(2027, 1, 8), date(2027, 1, 9)
    aula.opening_days = [AulaOpeningDay("S1", friday, AulaOpeningHoursType.SPECIFIC_OPENING_HOURS, time(6, 30), time(13))]
    aula.closed_days = [AulaClosedDay("S1", "Vinterferie", saturday, date(2027, 1, 15))]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    freezer.move_to(at(8, 7, 50, month=1, year=2027))
    await coordinator.async_refresh()
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PRESENT, check_in_time=time(7, 45))]
    await coordinator.async_read("daily overviews")
    freezer.move_to(at(8, 13, 5, month=1, year=2027))
    aula.daily_overviews = [
        AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.CHECKED_OUT, check_in_time=time(7, 45), check_out_time=time(12, 53))
    ]
    await coordinator.async_read("daily overviews")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    freezer.move_to(at(9, 10, month=1, year=2027))
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.NOT_PRESENT, check_in_time=time(7, 45), check_out_time=time(12, 53))]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    days = await _days(hass, client, friday, date(2027, 1, 11))
    assert days[0]["presence"] == {"state": "gone", "phase": "gone", "since": None, "check_in": "07:45", "check_out": "12:53", "location": None, "comment": None}
    assert days[0]["institution"] == {"open": True, "hours": {"open": "06:30", "close": "13:00", "kind": "specific"}, "closure": None}
    closure = {"reason": "closed_period", "name": "Vinterferie", "start": "2027-01-09", "end": "2027-01-16"}
    for day in days[1:]:
        assert (day["kind"], day["attends"], day["planned"], day["presence"]) == ("closed", False, None, OFF)
        assert day["institution"] == {"open": False, "hours": None, "closure": closure}
    assert _remembered(hass, saturday) == (None, False)


def test_the_contract_says_the_presence_of_a_day_the_child_does_not_attend_is_off() -> None:
    assert "off on a day it does not attend" in CONTRACT["$defs"]["presence_state"]["description"]
