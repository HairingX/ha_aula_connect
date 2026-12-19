"""Tests that a child's daily overview counts as today's only on a day its institution is open,
as Aula answers with the last day it registered on any other."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.models.module import AulaDailyOverview, AulaOpeningDay, AulaPresenceStatus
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
PRESENCE_SENSORS = ("sensor.aula_status_alma_school", "sensor.aula_presence_alma_school", "sensor.aula_present_duration_alma_school")


def _last_registered_day() -> AulaDailyOverview:
    """An overview of a day the child was checked out early in the afternoon, as Aula keeps
    answering until the institution opens again."""
    return AulaDailyOverview(
        id=1,
        institution_profile=SCHOOL,
        status=AulaPresenceStatus.CHECKED_OUT,
        check_in_time=time(7, 50),
        check_out_time=time(12, 53),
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


def _remembered(hass: HomeAssistant, day: date) -> tuple[Any, bool]:
    [entry] = hass.config_entries.async_entries(DOMAIN)
    memory = entry.runtime_data.memory
    return memory.presence(CHILD.id, day), memory.was_sick(CHILD.id, day)


@pytest.mark.parametrize(
    ("when", "opening"),
    [
        (SATURDAY, []),
        (CLOSED_WEDNESDAY, [AulaOpeningDay("S1", date(2026, 12, 30), "closed_day", None, None)]),
    ],
    ids=["weekend", "closed day"],
)
async def test_a_day_the_institution_is_not_open_has_no_presence_today(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: Callable[[], Awaitable[MockHAClientWebSocket]],
    when: datetime,
    opening: list[AulaOpeningDay],
) -> None:
    aula.opening_days = opening
    await _on(hass, aula, freezer, when)
    assert (await _today(hass, client))["presence"] is None
    for name in PRESENCE_SENSORS:
        state = hass.states.get(name)
        assert state is not None and state.state == "unknown", name
        assert state.attributes["check_in_time"] is None and state.attributes["check_out_time"] is None, name
    assert _remembered(hass, when.date()) == (None, False)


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
    ("when", "opening"),
    [
        (OPEN_TUESDAY, []),
        (SATURDAY, [AulaOpeningDay("S1", date(2027, 1, 2), "specific_opening_hours", time(9), time(13))]),
    ],
    ids=["weekday", "weekend day with hours"],
)
async def test_a_day_the_institution_is_open_shows_the_presence_aula_tells(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: Callable[[], Awaitable[MockHAClientWebSocket]],
    when: datetime,
    opening: list[AulaOpeningDay],
) -> None:
    aula.opening_days = opening
    await _on(hass, aula, freezer, when)
    assert (await _today(hass, client))["presence"] == {
        "status": "checked_out",
        "check_in": "07:50",
        "check_out": "12:53",
        "planned_entry": None,
        "planned_exit": None,
        "exit_with": None,
    }
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "checked_out"
    assert _remembered(hass, when.date()) == ({"check_in": "07:50", "check_out": "12:53"}, False)


async def test_where_the_opening_hours_could_not_be_read_the_overview_is_taken_as_today_s(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    with patch.object(aula, "get_opening_hours", side_effect=ConnectionError("down")):
        await _on(hass, aula, freezer, SATURDAY)
    assert (await _today(hass, client))["presence"]["check_out"] == "12:53"
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "checked_out"


def test_the_contract_says_a_child_has_no_presence_on_a_day_its_institution_is_not_open() -> None:
    presence = CONTRACT["commands"]["aula_connect/today/subscribe"]["event"]["properties"]["presence"]
    named = {f"sensor.aula_<child>_<institution>_{key}" for key in ("status", "presence", "present_duration")}
    entities = [entity["description"] for entity in CONTRACT["entities"]["list"] if entity["entity_id"] in named]
    assert len(entities) == len(named)
    assert all("institution is not open" in text for text in [presence["description"], *entities])
