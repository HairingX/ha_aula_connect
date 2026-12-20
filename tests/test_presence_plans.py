"""Tests of the children's planned coming and going: read while subscribed to, planned on a user's call."""

from __future__ import annotations

from aula_connect.api.models.module import AulaSickReportRoute
from aula_connect.api.models.module import AulaOpeningHoursType
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aula_connect import AulaUnknown
from aula_connect.api.aula_errors import AulaCredentialError, WriteUnconfirmedError
from aula_connect.api.models.module import (
    AulaChildProfile,
    AulaClosedDay,
    AulaDailyOverview,
    AulaLocation,
    AulaOpeningDay,
    AulaPresenceActivityType,
    AulaPresenceConfiguration,
    AulaPresencePermission,
    AulaPresencePlan,
    AulaPresencePlanChange,
    AulaPresencePlanOverlap,
    AulaPresenceStatus,
    AulaRepeatPattern,
    AulaSpareTimeActivity,
    AulaVacation,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import child_day, day_facts, presence_plans
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.devices import child_identifier
from custom_components.aula_connect.family import FamilyMemory, PlannedDay
from custom_components.aula_connect.child_day import Registration

from .fake_aula import CHILD, PARENT, SCHOOL, FakeAula, failing_once
from .test_child_day import inputs as day_inputs
from .test_calendars import set_up, without
from .keys import send_keyed
from .targets import targeted

STATUS = "presence.getDailyOverview status"
"""The field the library names an unknown status of a daily overview by."""

WEEK = {"start": "2026-12-28", "end": "2027-01-04"}
"""This week, Monday to the Monday after."""

PLAN = AulaPresencePlan(
    5,
    CHILD.id,
    date(2026, 12, 29),
    AulaPresenceActivityType.PICKED_UP_BY,
    time(8),
    time(15, 30),
    "Mor",
    None,
    None,
    "Husk madpakke",
    AulaSpareTimeActivity(time(14), time(15), None),
    AulaRepeatPattern.WEEKLY,
    date(2026, 12, 29),
    None,
    False,
    False,
    True,
    False,
)

MOR: dict[str, Any] = {"text": "Mor", "name": "Mor", "relation": None, "group": None, "kind": None, "pickup_id": None, "key": "mor"}
"""The way home `PLAN` names: Aula's text, which matches no guardian's or pickup name's."""

PLAN_ANSWER: dict[str, Any] = {
    "id": 5,
    "entry": "08:00",
    "exit": None,
    "leaves_by": None,
    "exit_type": "picked_up_by",
    "exit_with": MOR,
    "self_decider": None,
    "spare_time": {"start": "14:00", "end": "15:00", "comment": None},
    "comment": "Husk madpakke",
    "outside_opening_hours": False,
    "series": {"repeat": "weekly", "start": "2026-12-29", "end": None, "parity": None},
}
"""`PLAN` as it is sent: its exit is Aula's default, so none is planned."""

NOTHING_PLANNED: dict[str, Any] = {
    "id": None, "entry": None, "exit": None, "leaves_by": None, "exit_type": None, "exit_with": None,
    "self_decider": None, "spare_time": None, "comment": None, "outside_opening_hours": False, "series": None,
}

SAVE: dict[str, Any] = {"date": "2026-12-30", "exit_type": "picked_up_by", "entry": "08:00", "exit": "15:30", "exit_with": "Kim Sample"}
"""A plan the made-up child's institution takes, for Wednesday."""


@pytest.fixture
def registered(aula: FakeAula) -> None:
    """Aula registers the made-up child's presence, as its institution uses the presence module."""
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.CHECKED_OUT)]


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


def _child(hass: HomeAssistant, command: str, **fields: Any) -> dict[str, Any]:
    return {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "child_id": CHILD.id, **fields}


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await send_keyed(client, message)
    return await client.receive_json()


async def _result(client: MockHAClientWebSocket, message: dict[str, Any]) -> Any:
    answer = await _ask(client, message)
    assert answer["success"], answer
    return answer["result"]


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    answer = await _ask(client, message)
    assert not answer["success"], answer
    return answer["error"]


async def _subscribe(client: MockHAClientWebSocket, hass: HomeAssistant, **days: str) -> tuple[int, dict[str, Any]]:
    """Subscribe to the child's plans of `days`, this week without them, and what is sent at once."""
    answer = await _ask(client, _child(hass, "plan/subscribe", **(days or WEEK)))
    assert answer["success"], answer
    sent = await client.receive_json()
    assert (sent["id"], sent["type"]) == (answer["id"], "event")
    return answer["id"], sent["event"]


async def _unsubscribe(client: MockHAClientWebSocket, subscription: int) -> None:
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": subscription})
    assert (await client.receive_json())["success"]


async def _later(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _round(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int, *clients: MockHAClientWebSocket) -> list[list[dict[str, Any]]]:
    """Move the clock on; what each of `clients` was sent meanwhile.

    Each client answers the heartbeat the clock's jump makes the websocket send, by a ping, so that
    the next jump does not end its connection.
    """
    await _later(hass, freezer, minutes)
    sent = list[list[dict[str, Any]]]()
    for client in clients:
        await client.send_json_auto_id({"type": "ping"})
        sent.append([])
        while (message := await client.receive_json())["type"] != "pong":
            sent[-1].append(message)
    return sent


def _read(aula: FakeAula, method: str) -> int:
    return aula.reads.count(method)


def _values(often: Mapping[str, Sequence[Mapping[str, object]]]) -> dict[str, list[object]]:
    """The times and names used, in the order they are told, without how often or when."""
    return {kind: [used["value"] for used in told] for kind, told in often.items()}


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any], context: Context | None = None) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, targeted(hass, service, {"config_entry_id": _entry_id(hass), **data}), blocking=True, context=context, return_response=True
    )


@pytest.mark.transcript("a week of plans")
@pytest.mark.usefixtures("registered")
async def test_the_plans_are_the_childs_weekdays_with_why_a_day_cannot_be_planned_and_who_may_fetch_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    on_vacation = replace(PLAN, id=None, day=date(2026, 12, 30), activity_type=None, repeat_pattern=None, spare_time_activity=None, on_vacation=True)
    aula.presence_plans = [replace(PLAN, repeat_to=date(2027, 3, 31)), on_vacation]
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 31), AulaOpeningHoursType.CLOSED_DAY, None, None)]
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 1, 1), date(2027, 1, 1), None, True), AulaVacation(8, 99, date(2026, 12, 28), date(2026, 12, 28), None, True)]
    await set_up(hass, freezer)
    _, sent = await _subscribe(client, hass)
    assert sent == {
        "start": "2026-12-28",
        "end": "2027-01-04",
        "days": [
            {"date": "2026-12-28", "plan": NOTHING_PLANNED, "locked": None, "bounds": None, "listed": []},
            {"date": "2026-12-29", "plan": {**PLAN_ANSWER, "series": {**PLAN_ANSWER["series"], "end": "2027-04-01"}}, "locked": None, "bounds": None, "listed": []},
            {
                "date": "2026-12-30",
                "plan": {**PLAN_ANSWER, "id": None, "exit_type": None, "spare_time": None, "series": None},
                "locked": "vacation",
                "bounds": None,
                "listed": [],
            },
            {"date": "2026-12-31", "plan": None, "locked": "closed", "bounds": None, "listed": []},
            {"date": "2027-01-01", "plan": None, "locked": "vacation", "bounds": None, "listed": []},
            {"date": "2027-01-02", "plan": None, "locked": "weekend", "bounds": None, "listed": []},
            {"date": "2027-01-03", "plan": None, "locked": "weekend", "bounds": None, "listed": []},
        ],
        "types": ["picked_up_by", "self_decider", "send_home", "go_home_with"],
        "fields": {"entry": True, "exit": True, "spare_time": False},
        "custody": True,
        "pickup": {"parents": [{"name": "Pat Example", "relation": "Mor", "key": "pat example", "text": "Pat Example (Mor)"}], "others": [{"id": 31, "name": "Kim Sample", "key": "kim sample"}]},
        "often": {
            "entry": [{"value": "08:00", "count": 1, "last_used": "2026-12-29"}],
            "exit": [{"value": "15:30", "count": 1, "last_used": "2026-12-29"}],
            "picked_up_by": [{"value": "Mor", "count": 1, "last_used": "2026-12-29"}],
        },
    }


async def test_a_day_planned_with_a_way_home_the_api_has_no_name_for_is_locked_and_told_unknown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, monkeypatch: pytest.MonkeyPatch
) -> None:
    """So that no client saves over a plan it cannot show."""
    named = {kind: name for kind, name in presence_plans.EXIT_TYPE_OF.items() if name != "picked_up_by"}
    monkeypatch.setattr(presence_plans, "EXIT_TYPE_OF", named)
    monkeypatch.setattr(child_day, "EXIT_TYPE_OF", named)
    monkeypatch.setattr(day_facts, "EXIT_TYPE_OF", named)
    aula.presence_plans = [PLAN]
    await set_up(hass, freezer)
    _, sent = await _subscribe(client, hass)
    [day] = [day for day in sent["days"] if day["date"] == "2026-12-29"]
    assert (day["plan"]["exit_type"], day["locked"]) == ("unknown", "unsupported")
    assert "picked_up_by" not in sent["types"]


async def test_a_day_planned_to_repeat_in_a_way_the_api_has_no_name_for_is_locked_and_told_unknown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = {pattern: name for pattern, name in presence_plans.REPEAT_OF.items() if name != "weekly"}
    monkeypatch.setattr(presence_plans, "REPEAT_OF", named)
    monkeypatch.setattr(child_day, "REPEAT_OF", named)
    aula.presence_plans = [PLAN]
    await set_up(hass, freezer)
    _, sent = await _subscribe(client, hass)
    [day] = [day for day in sent["days"] if day["date"] == "2026-12-29"]
    assert (day["plan"]["series"]["repeat"], day["plan"]["exit_type"], day["locked"]) == ("unknown", "picked_up_by", "unsupported")


async def test_a_day_planned_with_a_way_home_the_api_has_no_name_for_is_not_saved_over(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = {kind: name for kind, name in presence_plans.EXIT_TYPE_OF.items() if name != "picked_up_by"}
    monkeypatch.setattr(presence_plans, "EXIT_TYPE_OF", named)
    aula.presence_plans = [replace(PLAN, day=date(2026, 12, 30))]
    await set_up(hass, freezer)
    error = await _error(client, _child(hass, "plan/save", **{**SAVE, "exit_type": "send_home", "exit_with": None}))
    assert (error["code"], error["translation_key"]) == ("service_validation_error", "plan_day_unsupported")
    assert aula.writes == []


async def test_the_times_and_names_used_most_are_sent_most_used_first_then_last_used_first(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    wednesday = replace(PLAN, id=6, day=date(2026, 12, 30), entry_time=time(7, 30), exit_time=time(16), exit_with="Kim Sample")
    thursday = replace(PLAN, id=7, day=date(2026, 12, 31), activity_type=AulaPresenceActivityType.SEND_HOME, exit_with=None)
    friday = replace(
        PLAN,
        id=8,
        day=date(2027, 1, 1),
        activity_type=AulaPresenceActivityType.SELF_DECIDER,
        exit_time=None,
        exit_with=None,
        self_decider_start=time(14),
        self_decider_end=time(15),
    )
    away = replace(PLAN, id=9, day=date(2027, 1, 4), entry_time=time(9), on_vacation=True)
    aula.presence_plans = [PLAN, wednesday, thursday, friday, away]
    await set_up(hass, freezer)
    _, sent = await _subscribe(client, hass, start="2026-12-28", end="2027-01-11")
    assert sent["often"] == {
        "entry": [{"value": "08:00", "count": 3, "last_used": "2027-01-01"}, {"value": "07:30", "count": 1, "last_used": "2026-12-30"}],
        "exit": [{"value": "15:30", "count": 2, "last_used": "2026-12-31"}, {"value": "16:00", "count": 1, "last_used": "2026-12-30"}],
        "picked_up_by": [{"value": "Kim Sample", "count": 1, "last_used": "2026-12-30"}, {"value": "Mor", "count": 1, "last_used": "2026-12-29"}],
    }


async def test_what_was_planned_is_kept_sixty_days_across_a_restart_as_each_week_read_last_said_it(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(datetime(2026, 12, 28, 10, tzinfo=dt_util.get_default_time_zone()))
    memory = FamilyMemory(hass, "entry")
    await memory.async_load()
    november = date(2026, 11, 2)
    memory.note_planned(CHILD.id, november, november + timedelta(days=6), {november: {"entry": "07:00", "exit": None, "by": None}})
    monday = date(2026, 12, 28)
    week = {monday + timedelta(days=day): PlannedDay(entry="08:00", exit=f"{12 + day}:00", by="Mor") for day in range(6)}
    memory.note_planned(CHILD.id, monday, monday + timedelta(days=6), week)
    assert _values(memory.often(CHILD.id))["exit"] == ["17:00", "16:00", "15:00", "14:00", "13:00", "12:00"]
    memory.note_planned(CHILD.id, monday, monday + timedelta(days=6), {monday: week[monday]})
    assert _values(memory.often(CHILD.id)) == {"entry": ["08:00", "07:00"], "exit": ["12:00"], "picked_up_by": ["Mor"]}
    await memory.async_save()

    freezer.move_to(datetime(2027, 1, 1, 10, tzinfo=dt_util.get_default_time_zone()))
    kept = FamilyMemory(hass, "entry")
    await kept.async_load()
    assert _values(kept.often(CHILD.id))["entry"] == ["08:00", "07:00"]
    freezer.move_to(datetime(2027, 1, 2, 10, tzinfo=dt_util.get_default_time_zone()))
    later = FamilyMemory(hass, "entry")
    await later.async_load()
    assert _values(later.often(CHILD.id)) == {"entry": ["08:00"], "exit": ["12:00"], "picked_up_by": ["Mor"]}
    assert later.often(99) == {"entry": [], "exit": [], "picked_up_by": []}


async def test_each_read_of_a_childs_day_is_kept_as_the_record_of_its_date_and_no_other_childs(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    other = replace(SCHOOL, id=99)
    aula.daily_overviews = [
        AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PRESENT, check_in_time=time(7, 32)),
        AulaDailyOverview(id=2, institution_profile=other, status=AulaPresenceStatus.SICK, check_in_time=time(8)),
    ]
    await set_up(hass, freezer)
    memory = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.memory
    monday = date(2026, 12, 28)
    assert (memory.records(CHILD.id)[monday].status, memory.records(CHILD.id)[monday].check_in) == (AulaPresenceStatus.PRESENT, time(7, 32))
    assert memory.records(other.id) == {} and not memory.was_sick(other.id, monday)

    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.CHECKED_OUT, check_in_time=time(7, 32), check_out_time=time(9, 5))]
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.async_read("daily overviews")
    record = memory.records(CHILD.id)[monday]
    assert (record.status, record.check_in, record.check_out) == (AulaPresenceStatus.CHECKED_OUT, time(7, 32), time(9, 5))


async def test_the_records_are_kept_sixty_days_across_a_restart_without_their_comment_or_location(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(datetime(2026, 12, 28, 10, tzinfo=dt_util.get_default_time_zone()))
    memory = FamilyMemory(hass, "entry")
    await memory.async_load()
    october, monday = date(2026, 10, 30), date(2026, 12, 28)
    read = datetime(2026, 12, 28, 10, tzinfo=dt_util.get_default_time_zone())
    location = AulaLocation("", 1, "Gymnastiksalen")
    memory.note_registration(CHILD.id, Registration(october, AulaPresenceStatus.CHECKED_OUT, time(8), time(14), None, None, read.replace(month=10, day=30), False))
    memory.note_registration(CHILD.id, Registration(monday, AulaPresenceStatus.PHYSICAL_PLACEMENT, time(7, 32), None, location, "Tur i skoven", read, False))
    assert memory.records(CHILD.id)[monday].comment == "Tur i skoven" and memory.records(CHILD.id)[monday].location == location
    await memory.async_save()
    assert "Tur i skoven" not in json.dumps(hass_storage) and "Gymnastiksalen" not in json.dumps(hass_storage)

    kept = FamilyMemory(hass, "entry")
    await kept.async_load()
    assert (kept.records(CHILD.id)[monday].check_in, kept.records(CHILD.id)[monday].comment) == (time(7, 32), None)
    assert kept.records(CHILD.id)[october].check_out == time(14)
    freezer.move_to(datetime(2026, 12, 30, 10, tzinfo=dt_util.get_default_time_zone()))
    kept.note_registration(CHILD.id, Registration(date(2026, 12, 30), AulaPresenceStatus.PRESENT, time(8), None, None, None, read.replace(day=30), False))
    assert october not in kept.records(CHILD.id)
    assert kept.records(99) == {}


async def test_an_unknown_status_is_kept_as_aula_sent_it_and_read_unknown_across_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(datetime(2026, 12, 28, 10, tzinfo=dt_util.get_default_time_zone()))
    memory = FamilyMemory(hass, "entry")
    await memory.async_load()
    read = datetime(2026, 12, 28, 10, tzinfo=dt_util.get_default_time_zone())
    sent: dict[date, str | int | float] = {date(2026, 12, 21): 25, date(2026, 12, 22): "x", date(2026, 12, 23): 2.0}
    for day, value in sent.items():
        memory.note_registration(CHILD.id, Registration(day, AulaUnknown(STATUS, value), None, None, None, None, read.replace(day=day.day), True))
    await memory.async_save()

    kept = FamilyMemory(hass, "entry")
    await kept.async_load()
    records = kept.records(CHILD.id)
    assert {day: records[day].status for day in sent} == {day: AulaUnknown(STATUS, value) for day, value in sent.items()}
    found = day_inputs(date(2026, 12, 28), records=records)
    assert [child_day.presence_on(found, day)["state"] for day in sent] == ["unknown"] * 3


async def test_a_day_passed_a_closed_day_and_a_day_more_than_a_year_ahead_cannot_be_planned(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.closed_days = [AulaClosedDay("S1", "Juleferie", date(2027, 12, 27), date(2027, 12, 27)), AulaClosedDay("OTHER", "Andet", date(2027, 12, 28), date(2027, 12, 28))]
    await set_up(hass, freezer)
    _, passed = await _subscribe(client, hass, start="2026-12-24", end="2026-12-29")
    assert [(day["date"], day["locked"]) for day in passed["days"]] == [
        ("2026-12-24", "past"), ("2026-12-25", "past"), ("2026-12-26", "weekend"), ("2026-12-27", "weekend"), ("2026-12-28", None)
    ]
    _, ahead = await _subscribe(client, hass, start="2027-12-27", end="2027-12-30")
    assert [day["locked"] for day in ahead["days"]] == ["closed", None, "too_far"]


async def test_a_child_without_a_presence_configuration_offers_nothing_to_set(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.presence_configurations = []
    aula.routes[CHILD.id] = AulaSickReportRoute.NONE
    aula.pickup = []
    await set_up(hass, freezer)
    _, sent = await _subscribe(client, hass)
    assert (sent["types"], sent["fields"], sent["pickup"]) == (
        [],
        {"entry": False, "exit": False, "spare_time": False},
        {"parents": [], "others": []},
    )


async def test_a_guardian_without_custody_is_told_so_and_may_not_plan(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.parent = replace(PARENT, children=[replace(CHILD, has_custody_or_extended_access=False)])
    await set_up(hass, freezer)
    _, sent = await _subscribe(client, hass)
    assert sent["custody"] is False
    for message in (
        _child(hass, "plan/save", **SAVE),
        _child(hass, "plan/repeat/delete", plan_id=5, date="2026-12-29"),
        {"type": "aula_connect/pickup/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "name": "Farmor"},
        {"type": "aula_connect/pickup/delete", "entry_id": _entry_id(hass), "pickup_id": 31},
    ):
        assert (await _error(client, message))["code"] == "service_validation_error"
    assert aula.writes == []


async def test_the_plans_are_read_once_a_quarter_of_an_hour_while_subscribed_to_and_shared_by_every_subscriber(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    phone = await hass_ws_client(hass)
    wall = await hass_ws_client(hass)
    await set_up(hass, freezer)
    daily = _read(aula, "get_presence_plans")
    configured = _read(aula, "get_presence_configurations")
    shown, first = await _subscribe(phone, hass)
    on_wall, same = await _subscribe(wall, hass)
    assert same == first
    assert ((_read(aula, "get_presence_plans") - daily), _read(aula, "get_presence_configurations") - configured) == (1, 1)
    assert await _round(hass, freezer, 14, phone, wall) == [[], []]
    aula.presence_plans = [PLAN]
    [[on_phone], [on_screen]] = await _round(hass, freezer, 1, phone, wall)
    assert ((_read(aula, "get_presence_plans") - daily), _read(aula, "get_pickup_responsibles")) == (2, 2)
    assert (on_phone["id"], on_phone["event"]["days"][1]["plan"]) == (shown, PLAN_ANSWER)
    assert (on_screen["id"], on_screen["event"]) == (on_wall, on_phone["event"])
    assert await _round(hass, freezer, 15, phone, wall) == [[], []]
    assert (_read(aula, "get_presence_plans") - daily) == 3
    await _unsubscribe(phone, shown)
    await _unsubscribe(wall, on_wall)
    await _later(hass, freezer, 60)
    assert (_read(aula, "get_presence_plans") - daily) == 3


async def test_a_week_no_longer_subscribed_to_is_read_again_when_subscribed_to_after_a_quarter_of_an_hour(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    daily = _read(aula, "get_presence_plans")
    shown, _ = await _subscribe(client, hass)
    await _unsubscribe(client, shown)
    await _subscribe(client, hass)
    assert (_read(aula, "get_presence_plans") - daily) == 1
    next_week, _ = await _subscribe(client, hass, start="2027-01-04", end="2027-01-11")
    await _unsubscribe(client, next_week)
    await _later(hass, freezer, 16)
    assert (_read(aula, "get_presence_plans") - daily) == 3
    await _subscribe(client, hass, start="2027-01-04", end="2027-01-11")
    assert (_read(aula, "get_presence_plans") - daily) == 4


async def test_plans_that_cannot_be_read_at_the_start_are_an_error(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_presence_configurations", failing_once(aula.get_presence_configurations)):
        assert (await _error(client, _child(hass, "plan/subscribe", **WEEK)))["code"] == "home_assistant_error"
        await _subscribe(client, hass)


async def test_plans_that_cannot_be_read_later_keep_what_was_read_and_are_tried_again_a_quarter_of_an_hour_after(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, caplog: pytest.LogCaptureFixture
) -> None:
    await set_up(hass, freezer)
    configured = _read(aula, "get_presence_configurations")
    shown, _ = await _subscribe(client, hass)
    with patch.object(aula, "get_presence_plans", failing_once(aula.get_presence_plans)):
        assert await _round(hass, freezer, 15, client) == [[]]
        assert "could not be read for a child's coming and going: down" in caplog.text
        aula.presence_plans = [PLAN]
        assert await _round(hass, freezer, 14, client) == [[]]
        assert _read(aula, "get_presence_configurations") - configured == 2
        [[changed]] = await _round(hass, freezer, 1, client)
    assert (changed["id"], changed["event"]["days"][1]["plan"]) == (shown, PLAN_ANSWER)


async def test_an_expired_login_asks_for_a_login_and_ends_no_subscription(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_presence_configurations", side_effect=AulaCredentialError("expired")):
        error = await _error(client, _child(hass, "plan/subscribe", **WEEK))
    assert error["code"] == "home_assistant_error"
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow.get("context", {}).get("source") for flow in flows] == ["reauth"]


async def test_a_subscription_to_plans_asks_for_a_child_of_a_loaded_entry_and_at_most_21_days(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    daily = _read(aula, "get_presence_plans")
    assert (await _error(client, _child(hass, "plan/subscribe", start="2026-12-28", end="2027-01-19")))["code"] == "invalid_format"
    assert (await _error(client, _child(hass, "plan/subscribe", start="2026-12-28", end="2026-12-28")))["code"] == "invalid_format"
    assert (await _error(client, {**_child(hass, "plan/subscribe", **WEEK), "child_id": 99}))["code"] == "not_found"
    assert (aula.reads.count("get_presence_plans") - daily) == 0


async def test_a_subscription_to_plans_ends_when_the_entry_is_unloaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    daily = _read(aula, "get_presence_plans")
    shown, _ = await _subscribe(client, hass)
    assert await hass.config_entries.async_unload(_entry_id(hass))
    ended = await client.receive_json()
    assert (ended["id"], ended["event"]) == (shown, {"ended": True})
    await _later(hass, freezer, 30)
    assert (_read(aula, "get_presence_plans") - daily) == 1


async def test_an_entry_unloaded_while_the_plans_are_read_answers_that_the_entry_is_not_loaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    read = aula.get_presence_configurations

    async def unloading(*args: Any) -> Any:
        assert await hass.config_entries.async_unload(_entry_id(hass))
        return await read(*args)

    with patch.object(aula, "get_presence_configurations", unloading):
        error = await _error(client, _child(hass, "plan/subscribe", **WEEK))
    assert (error["code"], error["translation_key"]) == ("not_found", "entry_not_loaded")
    assert hass.config_entries.async_entries(DOMAIN)[0].state is ConfigEntryState.NOT_LOADED


async def test_an_entry_reloaded_while_the_plans_are_read_answers_that_the_entry_is_not_loaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    read = aula.get_presence_configurations
    reloads: list[bool] = []

    async def reloading(*args: Any) -> Any:
        # The entry set up again reads the configurations too: it is reloaded once.
        if not reloads:
            reloads.append(True)
            assert await hass.config_entries.async_reload(_entry_id(hass))
        return await read(*args)

    with patch.object(aula, "get_presence_configurations", reloading):
        error = await _error(client, _child(hass, "plan/subscribe", **WEEK))
    assert (error["code"], error["translation_key"]) == ("not_found", "entry_not_loaded")
    assert hass.config_entries.async_entries(DOMAIN)[0].state is ConfigEntryState.LOADED


async def test_a_childs_device_disabled_while_the_plans_are_read_answers_that_the_child_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    read = aula.get_presence_configurations

    async def disabling(*args: Any) -> Any:
        registry = dr.async_get(hass)
        device = registry.async_get_child_device_by_identifier(child_identifier(_entry_id(hass), CHILD), _entry_id(hass))
        assert device is not None
        registry.async_update_child_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
        await hass.async_block_till_done()
        return await read(*args)

    with patch.object(aula, "get_presence_configurations", disabling):
        error = await _error(client, _child(hass, "plan/subscribe", **WEEK))
    assert (error["code"], error["translation_key"], error["translation_placeholders"]) == ("not_found", "child_not_found", {"child_id": str(CHILD.id)})


async def test_a_subscription_to_plans_ends_when_the_childs_device_is_disabled(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    shown, _ = await _subscribe(client, hass)
    registry = dr.async_get(hass)
    device = registry.async_get_child_device_by_identifier(child_identifier(_entry_id(hass), CHILD), _entry_id(hass))
    assert device is not None
    registry.async_update_child_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done(wait_background_tasks=True)
    ended = await client.receive_json()
    assert (ended["id"], ended["event"]) == (shown, {"ended": True})


async def test_the_plans_are_sent_again_only_when_they_change_as_the_entrys_data_is_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    shown, _ = await _subscribe(client, hass)
    aula.parent = replace(PARENT, children=[replace(CHILD, has_custody_or_extended_access=False)])
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    changed = await client.receive_json()
    assert (changed["id"], changed["event"]["custody"]) == (shown, False)


async def test_a_plan_is_saved_once_and_the_plans_are_read_again_after(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_ws_client: WebSocketGenerator
) -> None:
    watcher = await hass_ws_client(hass)
    aula.presence_configurations[0].modules["spare_time_activity"] = AulaPresencePermission.EDITABLE
    await set_up(hass, freezer)
    shown, _ = await _subscribe(watcher, hass)
    saved = await _result(
        client,
        _child(hass, "plan/save", **SAVE, comment="Bedstemor henter", spare_time={"start": "14:00", "end": "15:00"}, repeat="every_2_weeks", repeat_end="2027-07-01"),
    )
    assert saved == {"after_error": False}
    assert aula.writes == [
        (
            "save_presence_plan",
            (
                CHILD.id,
                AulaPresencePlanChange(
                    date(2026, 12, 30),
                    AulaPresenceActivityType.PICKED_UP_BY,
                    time(8),
                    time(15, 30),
                    "Kim Sample",
                    None,
                    None,
                    "Bedstemor henter",
                    AulaSpareTimeActivity(time(14), time(15), None),
                    AulaRepeatPattern.EVERY_2_WEEKS,
                    date(2027, 6, 30),
                ),
            ),
        )
    ]
    sent = await _sent_meanwhile(hass, watcher)
    assert {changed["id"] for changed in sent} == {shown}
    assert any(changed["event"]["days"][2]["listed"] for changed in sent)
    assert sent[-1]["event"]["days"][2]["plan"]["comment"] == "Bedstemor henter"
    assert all(day["listed"] == [] for day in sent[-1]["event"]["days"])


async def test_a_plan_sent_again_with_null_or_the_default_for_a_field_left_out_answers_as_it_did_and_sends_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = await _result(client, _child(hass, "plan/save", **SAVE, request_key="plan-1"))
    for again in ({"comment": None}, {"repeat": "never"}, {"repeat": "never", "repeat_end": None, "spare_time": None}):
        assert await _result(client, _child(hass, "plan/save", **SAVE, **again, request_key="plan-1")) == first, again
    assert len(aula.writes) == 1
    conflict = await _error(client, _child(hass, "plan/save", **SAVE, repeat="weekly", request_key="plan-1"))
    assert conflict["translation_key"] == "request_conflict"


async def test_a_plan_with_no_way_home_where_none_is_offered_is_sent_as_none(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    editable = AulaPresencePermission.EDITABLE
    aula.presence_configurations = [AulaPresenceConfiguration(CHILD.id, {"drop_off_time": editable, "pickup_times": editable})]
    await set_up(hass, freezer)
    await _result(client, _child(hass, "plan/save", date="2026-12-30", exit_type=None, entry="08:00"))
    [(_, (_, change))] = aula.writes
    assert (change.activity_type, change.exit_time, change.repeat_pattern) == (None, None, AulaRepeatPattern.NEVER)


async def test_a_plan_for_a_child_aula_tells_nothing_of_how_it_comes_and_goes_is_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.presence_configurations = []
    aula.routes[CHILD.id] = AulaSickReportRoute.NONE
    await set_up(hass, freezer)
    error = await _error(client, _child(hass, "plan/save", **SAVE))
    assert error["code"] == "service_validation_error"
    assert aula.writes == []


@pytest.mark.parametrize(
    ("day", "reason"),
    [("2026-12-24", "past"), ("2027-01-02", "weekend"), ("2027-12-29", "too_far"), ("2026-12-31", "closed"), ("2027-01-01", "vacation")],
)
async def test_a_day_that_cannot_be_planned_is_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, day: str, reason: str
) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 31), AulaOpeningHoursType.CLOSED_DAY, None, None)]
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 1, 1), date(2027, 1, 1), None, True)]
    await set_up(hass, freezer)
    error = await _error(client, _child(hass, "plan/save", **{**SAVE, "date": day}))
    assert error["code"] == "service_validation_error"
    assert reason in error["message"]
    assert aula.writes == []


@pytest.mark.parametrize(
    "plan",
    [
        {"entry": "06:00"},
        {"exit": "17:30"},
        {"exit_type": "self_decider", "self_decider_start": "14:00", "self_decider_end": "17:30"},
        {"exit_type": "self_decider", "entry": "06:00", "self_decider_start": "06:00", "self_decider_end": "15:00"},
    ],
)
async def test_a_time_outside_the_institutions_hours_is_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, plan: dict[str, Any]
) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17))]
    await set_up(hass, freezer)
    error = await _error(client, _child(hass, "plan/save", **{**SAVE, **plan}))
    assert error["code"] == "service_validation_error"
    assert "06:30 to 17:00" in error["message"]
    assert aula.writes == []


@pytest.mark.parametrize(
    "plan",
    [
        {"entry": "06:30", "exit": "17:00"},
        {"exit_type": "self_decider", "self_decider_start": "14:00", "self_decider_end": "17:00"},
    ],
)
async def test_a_time_at_the_edge_of_the_institutions_hours_is_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, plan: dict[str, Any]
) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.SPECIFIC_OPENING_HOURS, time(6, 30), time(17))]
    await set_up(hass, freezer)
    await _result(client, _child(hass, "plan/save", **{**SAVE, **plan}))
    assert len(aula.writes) == 1


async def test_a_time_the_guardian_may_not_set_is_not_held_to_the_institutions_hours(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.opening_days = [
        AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17)),
        AulaOpeningDay("OTHER", date(2026, 12, 30), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(9), time(10)),
    ]
    aula.presence_configurations = [AulaPresenceConfiguration(CHILD.id, {"drop_off_time": AulaPresencePermission.READABLE}, pickup=True)]
    await set_up(hass, freezer)
    await _result(client, _child(hass, "plan/save", **{**SAVE, "entry": "05:00", "exit": "18:00"}))
    assert len(aula.writes) == 1


async def test_a_day_whose_hours_aula_does_not_tell_holds_no_time(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.DEFAULT_OPENING_HOURS, time(6, 30), time(17))]
    await set_up(hass, freezer)
    await _result(client, _child(hass, "plan/save", **{**SAVE, "entry": "05:00"}))
    assert len(aula.writes) == 1


async def test_a_plan_the_library_refuses_is_not_sent_and_one_aula_answers_with_an_error_is_read_back(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "save_presence_plan", side_effect=ValueError("The plan needs its exit time")):
        refused = await _error(client, _child(hass, "plan/save", **SAVE))
    assert (refused["code"], refused["message"]) == ("service_validation_error", "Not sent: The plan needs its exit time")
    aula.failing = {"save_presence_plan": False}
    assert (await _error(client, _child(hass, "plan/save", **SAVE)))["code"] == "not_done"
    aula.failing = {"save_presence_plan": True}
    assert await _result(client, _child(hass, "plan/save", **SAVE)) == {"after_error": True}
    assert [method for method, _ in aula.writes] == ["save_presence_plan", "save_presence_plan"]


async def test_planning_takes_the_right_to_plan_coming_and_going(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer, options=without("presence_plans"), minor_version=7)
    await _subscribe(client, hass)
    for message in (
        _child(hass, "plan/save", **SAVE),
        _child(hass, "plan/overlap/get", date="2026-12-30", repeat="weekly"),
        _child(hass, "plan/repeat/delete", plan_id=5, date="2026-12-29"),
        _child(hass, "go_home_with/list"),
        {"type": "aula_connect/pickup/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "name": "Farmor"},
        {"type": "aula_connect/pickup/delete", "entry_id": _entry_id(hass), "pickup_id": 31},
    ):
        assert (await _error(client, message))["code"] == "not_allowed"
    assert (aula.writes, _read(aula, "get_go_home_with"), _read(aula, "get_presence_plan_overlap")) == ([], 0, 0)


async def test_the_overlap_of_a_repeat_is_asked_and_a_plan_that_does_not_repeat_overlaps_none(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    assert await _result(client, _child(hass, "plan/overlap/get", date="2026-12-30")) == {"overlap": None}
    assert _read(aula, "get_presence_plan_overlap") == 0
    assert await _result(client, _child(hass, "plan/overlap/get", date="2026-12-30", repeat="weekly")) == {"overlap": None}
    aula.overlap = AulaPresencePlanOverlap(date(2027, 1, 6), None)
    answer = await _result(client, _child(hass, "plan/overlap/get", date="2026-12-30", repeat="weekly", repeat_end=None))
    assert answer == {"overlap": {"start": "2027-01-06", "end": None}}
    aula.overlap = AulaPresencePlanOverlap(date(2027, 1, 6), date(2027, 3, 31))
    answer = await _result(client, _child(hass, "plan/overlap/get", date="2026-12-30", repeat="every_2_weeks", repeat_end="2027-04-01"))
    assert answer == {"overlap": {"start": "2027-01-06", "end": "2027-04-01"}}
    assert aula.writes == []


@pytest.mark.usefixtures("registered")
async def test_a_repeat_is_deleted_from_a_day_once_and_the_plans_are_read_again_after(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_ws_client: WebSocketGenerator
) -> None:
    aula.presence_plans = [PLAN, replace(PLAN, day=date(2026, 12, 30))]
    watcher = await hass_ws_client(hass)
    await set_up(hass, freezer)
    shown, _ = await _subscribe(watcher, hass)
    assert await _result(client, _child(hass, "plan/repeat/delete", plan_id=5, date="2026-12-30")) == {"after_error": False}
    assert aula.writes == [("delete_presence_plan_repeat", (CHILD.id, 5, date(2026, 12, 30)))]
    sent = await _sent_meanwhile(hass, watcher)
    assert {changed["id"] for changed in sent} == {shown}
    assert sent[-1]["event"]["days"][2]["plan"] == NOTHING_PLANNED


async def test_a_name_to_fetch_the_children_is_added_and_deleted_once_each(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    shown, _ = await _subscribe(client, hass)
    entry_id = _entry_id(hass)
    added = await _result(client, {"type": "aula_connect/pickup/create", "entry_id": entry_id, "child_ids": [CHILD.id], "name": "Farmor"})
    assert added == {"after_error": False}
    await hass.async_block_till_done(wait_background_tasks=True)
    changed = await client.receive_json()
    assert (changed["id"], changed["event"]["pickup"]["others"]) == (shown, [{"id": 31, "name": "Kim Sample", "key": "kim sample"}, {"id": 32, "name": "Farmor", "key": "farmor"}])
    reads = _read(aula, "get_pickup_responsibles")
    deleted = await _result(client, {"type": "aula_connect/pickup/delete", "entry_id": entry_id, "pickup_id": 32})
    assert deleted == {"after_error": False}
    await hass.async_block_till_done(wait_background_tasks=True)
    # Read again after, but not to find the child, which is kept.
    assert _read(aula, "get_pickup_responsibles") == reads + 1
    assert aula.writes == [("add_pickup_name", ([CHILD.id], "Farmor")), ("delete_pickup_suggestion", (32,))]


async def test_a_name_found_saved_after_an_error_is_held_to_its_words_not_its_spacing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    add = aula.add_pickup_name

    async def trimmed(children: list[AulaChildProfile], name: str) -> None:
        await add(children, " ".join(name.split()))
        raise WriteUnconfirmedError("Aula answered HTTP 500")

    with patch.object(aula, "add_pickup_name", trimmed):
        added = await _result(client, {"type": "aula_connect/pickup/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "name": " Farmor  Hansen "})
    assert added == {"after_error": True}


async def _sent_meanwhile(hass: HomeAssistant, client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    """What `client` was sent once the background tasks are done, up to the answer to a ping."""
    await hass.async_block_till_done(wait_background_tasks=True)
    await client.send_json_auto_id({"type": "ping"})
    sent = list[dict[str, Any]]()
    while (message := await client.receive_json())["type"] != "pong":
        sent.append(message)
    return sent


def _delete_kim(hass: HomeAssistant) -> dict[str, Any]:
    return {"entry_id": _entry_id(hass), "pickup_id": 31}


async def test_a_name_found_deleted_after_an_error_is_gone_from_the_plans_shown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    shown, _ = await _subscribe(client, hass)
    aula.failing = {"delete_pickup_suggestion": True}
    assert await _result(client, {"type": "aula_connect/pickup/delete", **_delete_kim(hass)}) == {"after_error": True}
    [changed] = await _sent_meanwhile(hass, client)
    assert (changed["id"], changed["event"]["pickup"]["others"]) == (shown, [])


async def test_a_name_whose_delete_a_check_finds_done_is_gone_from_the_plans_shown_without_sending_it_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    shown, _ = await _subscribe(client, hass)
    aula.failing = {"delete_pickup_suggestion": True}
    with patch.object(aula, "get_pickup_responsibles", failing_once(aula.get_pickup_responsibles)):
        error = await _error(client, {"type": "aula_connect/pickup/delete", **_delete_kim(hass)})
    assert error["code"] == "outcome_unknown"
    assert await _sent_meanwhile(hass, client) == []
    checked = await _result(client, {"type": "aula_connect/unsettled/check", "unsettled_id": error["translation_placeholders"]["unsettled_id"]})
    assert checked["result"] == "done"
    [changed] = await _sent_meanwhile(hass, client)
    assert (changed["id"], changed["event"]["pickup"]["others"]) == (shown, [])
    assert aula.writes == [("delete_pickup_suggestion", (31,))]


@pytest.mark.parametrize("readable", [True, False], ids=["not_done", "unknown"])
async def test_a_check_that_does_not_find_a_change_done_reads_nothing_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, readable: bool
) -> None:
    await set_up(hass, freezer)
    await _subscribe(client, hass)
    aula.failing = {"delete_pickup_suggestion": False}
    with patch.object(aula, "get_pickup_responsibles", failing_once(aula.get_pickup_responsibles)):
        error = await _error(client, {"type": "aula_connect/pickup/delete", **_delete_kim(hass)})
    assert await _sent_meanwhile(hass, client) == []
    reads = _read(aula, "get_presence_plans")
    unreadable = AsyncMock(side_effect=ConnectionError("down"))
    with patch.object(aula, "get_pickup_responsibles", aula.get_pickup_responsibles if readable else unreadable):
        checked = await _result(client, {"type": "aula_connect/unsettled/check", "unsettled_id": error["translation_placeholders"]["unsettled_id"]})
        assert checked["result"] == ("not_done" if readable else "unknown")
        assert await _sent_meanwhile(hass, client) == []
    assert (_read(aula, "get_presence_plans"), aula.writes) == (reads, [("delete_pickup_suggestion", (31,))])


async def test_a_name_to_fetch_a_child_not_shown_is_found_in_aula_before_it_is_deleted(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    assert await _result(client, {"type": "aula_connect/pickup/delete", "entry_id": entry_id, "pickup_id": 31}) == {"after_error": False}
    assert _read(aula, "get_pickup_responsibles") == 1
    missing = await _error(client, {"type": "aula_connect/pickup/delete", "entry_id": entry_id, "pickup_id": 77})
    assert missing["code"] == "not_found"
    assert aula.writes == [("delete_pickup_suggestion", (31,))]


async def test_the_children_to_go_home_with_are_read_when_asked(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    answer = await _result(client, _child(hass, "go_home_with/list"))
    assert answer == {"children": [{"name": "Bo Sample", "group": "3A"}, {"name": "Cy Sample", "group": None}]}
    assert _read(aula, "get_go_home_with") == 1


async def test_a_vacation_registered_or_deleted_reads_the_plans_shown_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    shown, _ = await _subscribe(client, hass)
    aula.vacations = [AulaVacation(7, CHILD.id, date(2026, 12, 28), date(2026, 12, 28), None, True)]
    entry_id = _entry_id(hass)
    await _result(client, {"type": "aula_connect/vacation/create", "entry_id": entry_id, "child_ids": [CHILD.id], "start": "2026-12-28", "end": "2026-12-29"})
    await hass.async_block_till_done(wait_background_tasks=True)
    changed = await client.receive_json()
    assert (changed["id"], changed["event"]["days"][0]["locked"]) == (shown, "vacation")
    await _unsubscribe(client, shown)
    await _result(client, {"type": "aula_connect/vacation/delete", "entry_id": entry_id, "vacation_id": 7})
    await hass.async_block_till_done(wait_background_tasks=True)
    reads = _read(aula, "get_vacations")
    await _subscribe(client, hass)
    assert _read(aula, "get_vacations") == reads + 1


async def test_a_change_for_a_child_whose_plans_were_never_read_reads_only_the_day_it_changes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    read = aula.get_presence_plans
    asked = list[tuple[date, date]]()

    async def reading(children: list[Any], start: date, end: date) -> Any:
        asked.append((start, end))
        return await read(children, start, end)

    with patch.object(aula, "get_presence_plans", reading):
        await _result(client, _child(hass, "plan/save", **SAVE))
        await hass.async_block_till_done(wait_background_tasks=True)
    today_and_tomorrow = (date(2026, 12, 28), date(2026, 12, 29))
    assert sorted(asked) == sorted([(date(2026, 12, 30), date(2026, 12, 30)), today_and_tomorrow])


async def test_the_plans_of_a_child_gone_from_aula_are_not_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    daily = _read(aula, "get_presence_plans")
    await _subscribe(client, hass)
    aula.parent = replace(PARENT, children=[])
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    store = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.plans
    store.async_changed([CHILD.id])
    await _later(hass, freezer, 30)
    assert (_read(aula, "get_presence_plans") - daily) == 1


async def test_a_child_gone_from_aula_keeps_no_other_shown_child_from_being_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    other = replace(CHILD, id=12, first_name="Bo", name="Bo Example", profile_id=102, short_name="BE", user_id="bo")
    aula.parent = replace(PARENT, children=[CHILD, other])
    await set_up(hass, freezer)
    await _subscribe(client, hass)
    assert (await _ask(client, {**_child(hass, "plan/subscribe", **WEEK), "child_id": other.id}))["success"]
    await client.receive_json()
    aula.parent = replace(PARENT, children=[CHILD])
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.async_refresh()
    reads = _read(aula, "get_presence_plans")
    await _round(hass, freezer, 15, client)
    await _round(hass, freezer, 0, client)
    await _round(hass, freezer, 15, client)
    assert _read(aula, "get_presence_plans") == reads + 2


async def test_a_child_back_in_aula_has_what_is_shown_of_it_read_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    other = replace(CHILD, id=12, first_name="Bo", name="Bo Example", profile_id=102, short_name="BE", user_id="bo")
    aula.parent = replace(PARENT, children=[CHILD, other])
    await set_up(hass, freezer)
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator
    assert (await _ask(client, {**_child(hass, "plan/subscribe", **WEEK), "child_id": other.id}))["success"]
    await client.receive_json()
    aula.parent = replace(PARENT, children=[CHILD])
    await coordinator.async_refresh()
    await _round(hass, freezer, 15, client)
    reads = _read(aula, "get_presence_plans")
    aula.parent = replace(PARENT, children=[CHILD, other])
    await coordinator.async_refresh()
    await _round(hass, freezer, 0, client)
    assert _read(aula, "get_presence_plans") == reads + 1


async def test_a_timer_that_fires_before_anything_is_due_is_set_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    """The data coordinator's rounds are moved a minute on, so that none comes between the timer
    firing early and the plans being due."""
    await set_up(hass, freezer)
    await _subscribe(client, hass)
    await _round(hass, freezer, 1, client)
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.async_refresh()
    await _round(hass, freezer, 10, client)
    reads = _read(aula, "get_presence_plans")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=4))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _read(aula, "get_presence_plans") == reads
    await _round(hass, freezer, 4, client)
    assert _read(aula, "get_presence_plans") == reads + 1


@pytest.mark.parametrize("meanwhile", ["get_presence_configurations", "get_presence_plans"])
async def test_the_plans_action_answers_after_one_read_and_reads_again_what_a_change_made_meanwhile_outdated(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, meanwhile: str
) -> None:
    aula.presence_plans = [PLAN]
    await set_up(hass, freezer)
    daily = _read(aula, "get_presence_plans")
    configured = _read(aula, "get_presence_configurations")
    store = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.plans
    read = getattr(aula, meanwhile)

    async def changed_meanwhile(*args: Any) -> Any:
        store.async_changed([CHILD.id])
        return await read(*args)

    with patch.object(aula, meanwhile, changed_meanwhile):
        plans = await _call(hass, "get_plans", {"child_id": CHILD.id, **WEEK})
    assert plans["days"][1]["plan"] == PLAN_ANSWER
    assert (_read(aula, "get_presence_configurations") - configured, (_read(aula, "get_presence_plans") - daily)) == (1, 1)
    await _call(hass, "get_plans", {"child_id": CHILD.id, **WEEK})
    assert (_read(aula, "get_presence_configurations") - configured, (_read(aula, "get_presence_plans") - daily)) == (2, 2)


async def test_the_actions_do_what_the_websocket_commands_do(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_read_only_user: MockUser
) -> None:
    aula.presence_plans = [PLAN]
    aula.overlap = AulaPresencePlanOverlap(date(2027, 1, 6), None)
    await set_up(hass, freezer)
    user = Context(user_id=hass_read_only_user.id)
    plans = await _call(hass, "get_plans", {"child_id": CHILD.id, **WEEK}, user)
    assert (plans["days"][1]["plan"], plans["custody"]) == (PLAN_ANSWER, True)
    overlap = await _call(hass, "get_plan_overlap", {"child_id": CHILD.id, "date": "2026-12-30", "repeat": "weekly"}, user)
    assert overlap == {"overlap": {"start": "2027-01-06", "end": None}}
    assert await _call(hass, "save_plan", {"child_id": CHILD.id, **SAVE}, user) == {"after_error": False}
    deleted = await _call(hass, "delete_plan_repeat", {"child_id": CHILD.id, "plan_id": 5, "date": "2027-01-05"}, user)
    assert deleted == {"after_error": False}
    assert await _call(hass, "add_pickup", {"child_ids": [CHILD.id], "name": "Farmor"}, user) == {"after_error": False}
    assert await _call(hass, "delete_pickup", {"pickup_id": 31}, user) == {"after_error": False}
    go_home_with = await _call(hass, "get_go_home_with", {"child_id": CHILD.id}, user)
    assert go_home_with["children"][0] == {"name": "Bo Sample", "group": "3A"}
    assert [method for method, _ in aula.writes] == ["save_presence_plan", "delete_presence_plan_repeat", "add_pickup_name", "delete_pickup_suggestion"]


async def test_the_plans_action_asks_for_at_most_21_days_and_tells_when_they_cannot_be_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    with pytest.raises(ServiceValidationError) as long:
        await _call(hass, "get_plans", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2027-01-28"})
    assert long.value.translation_key == "invalid_period"
    with patch.object(aula, "get_presence_plans", AsyncMock(side_effect=ConnectionError("down"))):
        with pytest.raises(HomeAssistantError) as failed:
            await _call(hass, "get_plans", {"child_id": CHILD.id, **WEEK})
    assert (failed.value.translation_key, failed.value.translation_placeholders) == ("cannot_connect", {"error": "down"})


async def test_the_changing_actions_take_the_right_to_plan_coming_and_going(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=without("presence_plans"), minor_version=7)
    plans = await _call(hass, "get_plans", {"child_id": CHILD.id, **WEEK})
    assert len(plans["days"]) == 7
    for service, data in (
        ("save_plan", {"child_id": CHILD.id, **SAVE}),
        ("delete_plan_repeat", {"child_id": CHILD.id, "plan_id": 5, "date": "2027-01-05"}),
        ("add_pickup", {"child_ids": [CHILD.id], "name": "Farmor"}),
        ("delete_pickup", {"pickup_id": 31}),
        ("get_plan_overlap", {"child_id": CHILD.id, "date": "2026-12-30", "repeat": "weekly"}),
        ("get_go_home_with", {"child_id": CHILD.id}),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            await _call(hass, service, data)
        assert refused.value.translation_key == "right_missing"
    assert aula.writes == []
