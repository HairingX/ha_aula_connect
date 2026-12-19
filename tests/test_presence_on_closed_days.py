"""Tests that a child's daily overview counts as today's only on a day its institution is open,
as Aula answers with the last day it registered on any other."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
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
from .test_calendars import at, set_up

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


async def _today(hass: HomeAssistant, connect: Callable[[], Awaitable[MockHAClientWebSocket]]) -> dict[str, Any]:
    client = await connect()
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await send_keyed(client, {"type": "aula_connect/today/subscribe", "entry_id": entry.entry_id, "child_id": CHILD.id})
    answer = await client.receive_json()
    assert answer["success"], answer
    return (await client.receive_json())["event"]


def _own_attributes(name: str, attributes: Any) -> dict[str, Any]:
    """The attributes the contract names for the presence sensor `name`, as its state carries them."""
    [entity] = [found for found in CONTRACT["entities"]["list"] if found["entity_id"] == PRESENCE_SENSORS[name]]
    return {key: attributes[key] for key in entity["attributes"]}


def _remembered(hass: HomeAssistant, day: date) -> tuple[Any, bool]:
    [entry] = hass.config_entries.async_entries(DOMAIN)
    memory = entry.runtime_data.memory
    return memory.presence(CHILD.id, day), memory.was_sick(CHILD.id, day)


@pytest.mark.parametrize(
    ("when", "opening", "closed"),
    [
        (SATURDAY, [], []),
        (CLOSED_WEDNESDAY, [AulaOpeningDay("S1", date(2026, 12, 30), "closed_day", None, None)], []),
        (HOLIDAY_THURSDAY, [], HOLIDAY),
    ],
    ids=["weekend", "closed day by the hours", "weekday of Aula's closed days"],
)
async def test_a_day_the_institution_is_not_open_has_no_presence_today(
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
    assert (await _today(hass, client))["presence"] is None
    for name in PRESENCE_SENSORS:
        state = hass.states.get(name)
        assert state is not None and state.state == "unknown", name
        attributes = _own_attributes(name, state.attributes)
        assert attributes.pop("main_group") is not None, name
        assert all(value is None for value in attributes.values()), (name, attributes)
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
    assert (await _today(hass, client))["presence"] is None
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "unknown"


async def test_a_day_remembered_before_is_forgotten_once_its_institution_is_found_not_open(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    entry.runtime_data.memory.note_presence(CHILD.id, SATURDAY.date(), time(8, 0), time(13, 30))
    aula.daily_overviews = [_last_registered_day()]
    freezer.move_to(SATURDAY)
    await entry.runtime_data.data_coordinator.async_refresh()
    assert _remembered(hass, SATURDAY.date()) == (None, False)


async def test_a_sick_status_aula_keeps_from_the_last_registered_day_is_not_remembered_on_a_closed_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.SICK)]
    freezer.move_to(SATURDAY)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_refresh()
    assert _remembered(hass, SATURDAY.date()) == (None, False)


@pytest.mark.parametrize(
    ("when", "opening", "closed"),
    [
        (OPEN_TUESDAY, [], []),
        (SATURDAY, [AulaOpeningDay("S1", date(2027, 1, 2), "specific_opening_hours", time(9), time(13))], []),
        (HOLIDAY_THURSDAY, [], [AulaClosedDay("OTHER", "Holiday", date(2026, 12, 31), date(2027, 1, 1))]),
    ],
    ids=["weekday", "weekend day with hours", "weekday another institution is closed"],
)
async def test_a_day_the_institution_is_open_shows_the_presence_aula_tells(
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
    assert (await _today(hass, client))["presence"] == {
        "status": "checked_out",
        "check_in": "08:00",
        "check_out": "13:30",
        "planned_entry": "08:00",
        "planned_exit": "13:30",
        "exit_with": "Grandmother",
    }
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "checked_out"
    assert _remembered(hass, when.date()) == ({"check_in": "08:00", "check_out": "13:30"}, False)


async def test_where_the_opening_hours_could_not_be_read_the_overview_is_taken_as_today_s(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    with patch.object(aula, "get_opening_hours", side_effect=ConnectionError("down")):
        await _on(hass, aula, freezer, SATURDAY)
    assert (await _today(hass, client))["presence"]["check_out"] == "13:30"
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "checked_out"


async def test_where_the_last_hours_read_do_not_reach_today_the_overview_is_taken_as_today_s(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    await set_up(hass, freezer)
    aula.daily_overviews = [_last_registered_day()]
    freezer.move_to(SATURDAY_BEYOND_THE_HOURS_READ)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(aula, "get_opening_hours", side_effect=ConnectionError("down")):
        await entry.runtime_data.data_coordinator.async_refresh()
        await hass.async_block_till_done()
    presence = (await _today(hass, client))["presence"]
    assert presence is not None and presence["check_out"] == "13:30"
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "checked_out"


def test_the_contract_says_a_child_has_no_presence_on_a_day_its_institution_is_not_open() -> None:
    presence = CONTRACT["commands"]["aula_connect/today/subscribe"]["event"]["properties"]["presence"]
    named = {f"sensor.aula_<child>_<institution>_{key}" for key in ("status", "presence", "present_duration")}
    entities = [entity["description"] for entity in CONTRACT["entities"]["list"] if entity["entity_id"] in named]
    assert len(entities) == len(named)
    assert all("institution is not open" in text for text in [presence["description"], *entities])
