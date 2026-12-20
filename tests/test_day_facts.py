"""Tests of a child's facts as every reader gets them: the entities and the API alike, at
Copenhagen's midnight, with no calendar entity enabled, and from what each reads of Aula."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aula_connect.api.models.aula_open_enums import DAILY_OVERVIEW_STATUS
from aula_connect.api.models.module import AulaClosedDay, AulaDailyOverview, AulaSickReportRoute, AulaVacation
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import CLIENT_ID, MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN

from .fake_aula import CHILD, SCHOOL, FakeAula
from .keys import send_keyed
from .targets import entry_id_of, targeted
from .test_calendars import set_up, without
from .test_child_day import lesson
from .test_family_entities import vacation_request
from .test_init import INTEGRATION
from .test_scenarios import general, plan

MONDAY = date(2026, 12, 28)


@pytest.fixture
async def connect(hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_admin_user: MockUser) -> Callable[[], Awaitable[MockHAClientWebSocket]]:
    """Connects a websocket client at the time the clock shows, with a token of that time."""
    assert await async_setup_component(hass, "calendar", {})

    async def connected() -> MockHAClientWebSocket:
        refresh_token = await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
        return await hass_ws_client(hass, hass.auth.async_create_access_token(refresh_token))

    return connected


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    return await hass.services.async_call(DOMAIN, service, targeted(hass, service, data), blocking=True, return_response=True)


async def _today(hass: HomeAssistant) -> dict[str, Any]:
    [day] = (await _act(hass, "get_days", {"child_id": CHILD.id, "start": MONDAY.isoformat(), "end": (MONDAY + timedelta(days=1)).isoformat()}))["days"]
    return day


def _state(hass: HomeAssistant, entity_id: str) -> Any:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


def _seen(status: int, check_in: time | None = None, check_out: time | None = None) -> AulaDailyOverview:
    return AulaDailyOverview(id=1, institution_profile=SCHOOL, status=DAILY_OVERVIEW_STATUS.read(status), check_in_time=check_in, check_out_time=check_out)


def _closed(aula: FakeAula) -> None:
    aula.closed_days = [AulaClosedDay(SCHOOL.institution_code, "Juleferie", MONDAY, MONDAY + timedelta(days=4))]


def _vacation(aula: FakeAula) -> None:
    aula.vacations = [AulaVacation(4711, CHILD.id, MONDAY, MONDAY, None, True)]


def _lessons(aula: FakeAula) -> None:
    aula.events[SCHOOL.id] = [lesson(1, MONDAY, time(8), time(8, 45))]


def _tabulex_sick(aula: FakeAula) -> None:
    aula.routes = {CHILD.id: AulaSickReportRoute.TABULEX}


SCENARIOS: dict[str, tuple[list[AulaDailyOverview], Callable[[FakeAula], None] | None]] = {
    "not arrived": ([_seen(0)], None),
    "present at school": ([_seen(3, time(8, 5))], _lessons),
    "gone": ([_seen(8, time(7, 52), time(15, 31))], None),
    "sick": ([_seen(1)], None),
    "absent": ([_seen(2)], None),
    "field trip": ([_seen(4, time(8, 5))], None),
    "closed": ([_seen(8, time(7, 52), time(15, 31))], _closed),
    "vacation": ([_seen(2)], _vacation),
    "not registered": ([], _tabulex_sick),
    "unknown status": ([_seen(25)], None),
}


@pytest.mark.parametrize("scenario", list(SCENARIOS))
async def test_entities_agree_with_day_subscribe(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, scenario: str) -> None:
    overviews, more = SCENARIOS[scenario]
    aula.daily_overviews = overviews
    if more is not None:
        more(aula)
    await set_up(hass, freezer)
    day = await _today(hass)
    presence = day["presence"]
    status = _state(hass, "sensor.aula_status_alma_school")
    assert status.state == (presence["state"] or "unknown")
    assert status.attributes["phase"] == (None if presence["phase"] == "unknown" else presence["phase"])
    assert status.attributes["since"] == (None if presence["since"] is None else date.fromisoformat(presence["since"]))
    assert status.attributes["check_in_time"] == (None if presence["check_in"] is None else time.fromisoformat(presence["check_in"]))
    assert status.attributes["check_out_time"] == (None if presence["check_out"] is None else time.fromisoformat(presence["check_out"]))
    phase = _state(hass, "sensor.aula_presence_alma_school")
    assert phase.state == (presence["phase"] if presence["phase"] not in (None, "unknown") else "unknown")
    school = _state(hass, "binary_sensor.aula_school_today_alma_school")
    assert school.state == ("unknown" if day["kind"] is None else "on" if day["kind"] == "school" else "off")


async def test_day_subscribe_sends_at_copenhagens_midnight_only_what_changed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    aula.daily_overviews = [_seen(8, time(7, 52), time(15, 31))]
    await set_up(hass, freezer, time_zone="America/New_York")
    freezer.move_to(MONDAY.isoformat() + " 23:55:00+01:00")
    client = await connect()
    message = {"type": "aula_connect/day/subscribe", "entry_id": entry_id_of(hass), "child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-31"}
    await send_keyed(client, message)
    assert (await client.receive_json())["success"]
    before = (await client.receive_json())["event"]["days"]
    assert [day["presence"]["state"] for day in before] == ["gone", "upcoming", "upcoming"]

    freezer.move_to(MONDAY.isoformat() + " 23:59:59+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"

    freezer.move_to("2026-12-29 00:00:01+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    after = (await client.receive_json())["event"]["days"]
    assert [day["presence"]["state"] for day in after] == ["gone", None, "upcoming"]
    assert after[0] == before[0] and after[2] == before[2]


async def test_child_subscribe_and_vacation_request_entity_agree_after_midnight(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.vacation_requests = [vacation_request(1, response_deadline=MONDAY), vacation_request(2, response_deadline=MONDAY + timedelta(days=1))]
    await set_up(hass, freezer, time_zone="America/New_York")
    counted = list[int | None]()
    for when in ("2026-12-28 23:59:00+01:00", "2026-12-29 00:00:01+01:00", "2026-12-30 00:00:01+01:00"):
        freezer.move_to(when)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        pending = (await _act(hass, "get_child", {"child_id": CHILD.id}))["vacation_requests_pending"]
        entity = _state(hass, "binary_sensor.aula_vacation_request_alma_school")
        assert entity.attributes["count"] == pending
        counted.append(pending)
    assert counted == [2, 1, 0]


async def test_day_subscribe_survives_a_failed_range_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, connect: Callable[[], Awaitable[MockHAClientWebSocket]]
) -> None:
    aula.daily_overviews = [_seen(0)]
    await set_up(hass, freezer)
    client = await connect()
    message = {"type": "aula_connect/day/subscribe", "entry_id": entry_id_of(hass), "child_id": CHILD.id, "start": "2027-03-01", "end": "2027-03-02"}
    with patch.object(aula, "get_presence_plans", AsyncMock(side_effect=ConnectionError("Aula answered HTTP 500"))):
        await send_keyed(client, message)
        assert (await client.receive_json())["success"]
        [day] = (await client.receive_json())["event"]["days"]
    assert (day["date"], day["planned"], day["presence"]["state"]) == ("2027-03-01", None, "upcoming")


async def test_kind_is_known_with_every_calendar_entity_disabled(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    _lessons(aula)
    await set_up(hass, freezer)
    registry = er.async_get(hass)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    for found in er.async_entries_for_config_entry(registry, entry.entry_id):
        if found.domain == "calendar":
            registry.async_update_entity(found.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("calendar.aula_events_alma_school") is None
    assert _state(hass, "binary_sensor.aula_school_today_alma_school").state == "on"
    child = await _act(hass, "get_child", {"child_id": CHILD.id})
    assert child["timetable"] is True


async def test_registers_presence_is_read_without_the_sick_report_right(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    aula.daily_overviews = [_seen(0)]
    await set_up(hass, freezer, options=without("sick_reports"))
    child = await _act(hass, "get_child", {"child_id": CHILD.id})
    assert (child["registers_presence"], child["sick_route"]) == (True, None)


async def test_day_subscribe_reads_plans_hours_and_vacations_of_its_range(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    aula.daily_overviews = [_seen(0)]
    await set_up(hass, freezer)
    first = date(2027, 3, 1)
    aula.presence_plans = [plan(first, 5501, time(8), time(15))]
    aula.opening_days = general(first, first + timedelta(days=6))
    aula.vacations = [AulaVacation(4711, CHILD.id, first + timedelta(days=1), first + timedelta(days=1), None, True)]
    with (
        patch.object(aula, "get_presence_plans", wraps=aula.get_presence_plans) as plans,
        patch.object(aula, "get_opening_hours", wraps=aula.get_opening_hours) as hours,
    ):
        answer = await _act(hass, "get_days", {"child_id": CHILD.id, "start": first.isoformat(), "end": (first + timedelta(days=3)).isoformat()})
    assert [call.args[1:] for call in plans.call_args_list] == [(first, first + timedelta(days=6))]
    assert [call.args[1:] for call in hours.call_args_list] == [(first, first + timedelta(days=6))]
    monday, tuesday, _ = answer["days"]
    assert monday["planned"] is not None and monday["planned"]["entry"] == "08:00"
    assert (tuesday["kind"], tuesday["vacation"]["vacation_id"]) == ("vacation", 4711)


def test_no_overview_is_read_but_through_dated_overview() -> None:
    """Only the data coordinator reads Aula's undated overviews, and dates them; the diagnostics count them."""
    found = [
        f"{path.name}:{number}"
        for path in sorted(INTEGRATION.glob("*.py"))
        if path.name != "aula_data_coordinator.py"
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if "daily_overviews" in line and "len(data.daily_overviews)" not in line
    ]
    assert found == []
