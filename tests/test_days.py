"""Tests of a child's days and facts as the actions answer them, the reads they are made from,
and the family's memory they are kept in."""

from __future__ import annotations

from aula_connect.api.models.module import AulaPresenceStatus
from datetime import date, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import AulaVacation, AulaVacationDay, AulaVacationRequestDetail
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.aula_data_coordinator import REQUEST_DAYS, VACATION_REQUESTS, VACATIONS
from custom_components.aula_connect.child_day import Registration, presence_on, vacation_on
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.day_facts import day_inputs, plans_answer
from custom_components.aula_connect.family import FamilyMemory

from .fake_aula import CHILD, SCHOOL, FakeAula
from .keys import send_keyed
from .targets import entry_id_of, targeted
from .test_calendars import TZ, set_up
from .test_child_day import inputs, lesson
from .test_family_entities import vacation_request
from .test_scenarios import plan


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    return await hass.services.async_call(DOMAIN, service, targeted(hass, service, data), blocking=True, return_response=True)


async def _subscribed(client: MockHAClientWebSocket, message: dict[str, Any]) -> tuple[int, Any]:
    await send_keyed(client, message)
    answer = await client.receive_json()
    assert answer["success"], answer
    sent = await client.receive_json()
    return answer["id"], sent["event"]


def _days(hass: HomeAssistant, start: str, end: str) -> dict[str, Any]:
    return {"type": "aula_connect/day/subscribe", "entry_id": entry_id_of(hass), "child_id": CHILD.id, "start": start, "end": end}


async def test_get_days_answers_with_the_days_the_subscription_sends(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    _, sent = await _subscribed(client, _days(hass, "2026-12-28", "2027-01-18"))
    answer = await _act(hass, "get_days", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2027-01-18"})
    assert answer == sent
    assert len(answer["days"]) == 21


async def test_get_days_answers_where_the_plans_cannot_be_read_with_no_plan(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_presence_plans", AsyncMock(side_effect=ConnectionError("Aula answered HTTP 500"))):
        answer = await _act(hass, "get_days", {"child_id": CHILD.id, "start": "2027-03-01", "end": "2027-03-02"})
    [day] = answer["days"]
    assert day["planned"] is None


async def test_get_child_answers_as_the_children_subscribed_to_send_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    _, sent = await _subscribed(client, {"type": "aula_connect/child/subscribe"})
    [child] = sent["children"]
    assert await _act(hass, "get_child", {"child_id": CHILD.id}) == child


async def test_a_day_whose_calendar_cannot_be_read_tells_no_kind(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.calendar_coordinator
    with patch.object(coordinator, "get_events_for_interval", AsyncMock(return_value=None)):
        _, sent = await _subscribed(client, _days(hass, "2027-03-01", "2027-03-02"))
    [day] = sent["days"]
    assert (day["kind"], day["attends"], day["school"]) == (None, None, None)


async def test_a_day_subscribed_to_is_sent_with_its_institution_s_events_as_soon_as_they_are_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    _, sent = await _subscribed(client, _days(hass, "2026-12-28", "2026-12-29"))
    assert sent["days"][0]["school"]["lessons"] == 0
    aula.events[SCHOOL.id] = [lesson(1, date(2026, 12, 28), time(11), time(11, 45))]
    [entry] = hass.config_entries.async_entries(DOMAIN)
    freezer.tick(timedelta(hours=3))
    await entry.runtime_data.calendar_coordinator.async_refresh()
    await hass.async_block_till_done()
    again = await client.receive_json()
    assert again["event"]["days"][0]["school"]["lessons"] == 1


async def test_inputs_prefer_the_subscriptions_read_then_the_daily_one(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    runtime = entry.runtime_data
    tuesday, wednesday, thursday = date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 31)
    aula.vacations = [AulaVacation(4711, CHILD.id, wednesday, wednesday, None, True)]
    aula.presence_plans = [plan(tuesday, 5501, time(8), time(15))]
    freezer.tick(timedelta(minutes=1))
    await _act(hass, "get_days", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2027-01-04"})
    read = day_inputs(runtime, CHILD)
    assert vacation_on(read, wednesday) is not None
    assert (plans := read.plans.get(tuesday)) is not None and plans.entry_time == time(8)

    aula.vacations = [AulaVacation(4712, CHILD.id, thursday, thursday, None, True)]
    aula.presence_plans = [plan(tuesday, 5501, time(9), time(15))]
    freezer.move_to("2026-12-29 10:00:00+01:00")
    await runtime.data_coordinator.async_refresh()
    await hass.async_block_till_done()
    daily = day_inputs(runtime, CHILD)
    assert (vacation_on(daily, wednesday), vacation_on(daily, thursday) is not None) == (None, True)
    assert (plans := daily.plans.get(tuesday)) is not None and plans.entry_time == time(9)

    weeks = [date(2026, 12, 28)]
    stop = runtime.plans.async_subscribe(CHILD.id, weeks, lambda: None)
    await runtime.plans.async_fresh(CHILD, weeks)
    aula.vacations = []
    freezer.tick(timedelta(minutes=20))
    await runtime.plans.async_fresh(CHILD, weeks)
    assert vacation_on(day_inputs(runtime, CHILD), thursday) is None
    stop()


async def test_a_request_day_locked_as_vacation_is_refused_by_plan_save(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    first, tuesday, last = date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 8)
    aula.vacation_requests = [vacation_request(7, start_date=first, end_date=last, missing_answer=False)]
    days = [AulaVacationDay(first + timedelta(days=offset), offset != 1) for offset in range(5)]
    aula.vacation_request_details = {7: AulaVacationRequestDetail(7, CHILD.id, first, last, None, False, False, None, days)}
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.plans.async_fresh(CHILD, [first])
    answer = plans_answer(entry.runtime_data, CHILD, first, first + timedelta(days=7), lambda _: [])
    assert [day["locked"] for day in answer["days"][:3]] == [None, "vacation", None]
    with pytest.raises(ServiceValidationError) as refused:
        await _act(hass, "save_plan", {"child_id": CHILD.id, "date": tuesday.isoformat()})
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("plan_day_vacation", {"date": "2027-01-05"})


async def test_a_change_to_a_child_whose_plans_are_not_kept_reads_nothing(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    reads = list(aula.reads)
    entry.runtime_data.plans.async_changed([CHILD.id + 1000])
    await hass.async_block_till_done()
    assert aula.reads == reads


async def test_a_request_is_read_again_only_when_its_answer_changes_or_an_hour_after_it_failed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    ended = vacation_request(1, start_date=date(2026, 10, 1), end_date=date(2026, 10, 2))
    aula.vacation_requests = [ended, vacation_request(2), vacation_request(3)]
    read = AulaVacationRequestDetail(3, CHILD.id, date(2027, 2, 15), date(2027, 2, 19), None, False, True, None, [])

    async def detail(response_id: int) -> AulaVacationRequestDetail:
        if response_id == 2:
            raise ConnectionError("Aula answered HTTP 500")
        return read

    with patch.object(aula, "get_vacation_request", side_effect=detail) as asked:
        await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert sorted(call.args[0] for call in asked.call_args_list) == [2, 3]
    assert entry.runtime_data.data_coordinator.data.request_days == {2: None, 3: read}
    assert "Aula could not be read for vacation request days" in caplog.text

    coordinator = entry.runtime_data.data_coordinator
    with patch.object(aula, "get_vacation_request", side_effect=detail) as soon:
        freezer.tick(timedelta(minutes=59))
        await coordinator.async_read(VACATION_REQUESTS)
    assert soon.call_args_list == []
    assert coordinator.failures.error(REQUEST_DAYS, 2) is not None
    with patch.object(aula, "get_vacation_request", side_effect=detail) as again:
        freezer.tick(timedelta(minutes=1))
        await coordinator.async_read(VACATION_REQUESTS)
    assert [call.args[0] for call in again.call_args_list] == [2]
    aula.vacation_requests = [vacation_request(2, missing_answer=False), vacation_request(3, missing_answer=False)]
    with patch.object(aula, "get_vacation_request", side_effect=detail) as answered:
        await coordinator.async_read(VACATION_REQUESTS)
    assert [call.args[0] for call in answered.call_args_list] == [2, 3]


async def test_a_login_expired_while_a_request_s_days_are_read_asks_to_log_in_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.vacation_requests = [vacation_request(2)]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(aula, "get_vacation_request", side_effect=AulaCredentialError("expired")):
        await entry.runtime_data.data_coordinator.async_read(VACATION_REQUESTS, REQUEST_DAYS)
        await hass.async_block_till_done()
    assert len(list(entry.async_get_active_flows(hass, {"reauth"}))) == 1


async def test_memory_v1_presence_is_dropped_and_the_rest_kept(hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-28 10:00:00+01:00")
    kept = {"sick": ["2026-12-21"], "wrote": ["2026-12-21"], "thread": {"id": 4, "at": "2026-12-21T08:00:00+01:00"}}
    hass_storage[f"{DOMAIN}.family.old"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.family.old",
        "data": {str(CHILD.id): {**kept, "presence": {"2026-12-21": {"check_in": "07:45", "check_out": "12:53"}}}},
    }
    memory = FamilyMemory(hass, "old")
    await memory.async_load()
    assert (memory.records(CHILD.id), memory.held_since) == ({}, date(2026, 12, 28))
    assert (memory.was_sick(CHILD.id, date(2026, 12, 21)), memory.wrote_on(CHILD.id, date(2026, 12, 21))) == (True, True)
    await memory.async_save()
    assert hass_storage[f"{DOMAIN}.family.old"]["data"] == {"held_since": "2026-12-28", "children": {str(CHILD.id): kept}}


async def test_memory_of_another_minor_version_is_kept_as_it_is(hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-28 10:00:00+01:00")
    data = {"held_since": "2026-11-01", "children": {str(CHILD.id): {"sick": ["2026-12-21"]}}}
    hass_storage[f"{DOMAIN}.family.newer"] = {"version": 2, "minor_version": 2, "key": f"{DOMAIN}.family.newer", "data": data}
    memory = FamilyMemory(hass, "newer")
    await memory.async_load()
    assert (memory.was_sick(CHILD.id, date(2026, 12, 21)), memory.held_since) == (True, date(2026, 11, 1))


@pytest.mark.parametrize(("after_close", "state"), [(False, "not_arrived"), (True, "present")], ids=["before the close", "after the close"])
async def test_status_zero_replaces_the_days_record_only_before_the_close(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, after_close: bool, state: str
) -> None:
    freezer.move_to("2026-12-28 09:00:00+01:00")
    monday = date(2026, 12, 28)
    memory = FamilyMemory(hass, "records")
    await memory.async_load()
    memory.note_registration(CHILD.id, Registration(monday, AulaPresenceStatus.PRESENT, time(8, 5), None, None, None, datetime(2026, 12, 28, 9, tzinfo=TZ), False))
    reset = datetime(2026, 12, 28, 21 if after_close else 10, tzinfo=TZ)
    memory.note_registration(CHILD.id, Registration(monday, AulaPresenceStatus.NOT_PRESENT, None, None, None, None, reset, after_close))
    presence = presence_on(inputs(monday, records=memory.records(CHILD.id)), monday)
    assert (presence["state"], presence["check_in"]) == (state, "08:05" if after_close else None)


async def test_a_vacations_read_asked_for_that_fails_is_logged(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(aula, "get_vacations", AsyncMock(side_effect=ConnectionError("Aula answered HTTP 500"))):
        await entry.runtime_data.data_coordinator.async_read(VACATIONS)
    assert "Aula could not be read for vacations: " in caplog.text
