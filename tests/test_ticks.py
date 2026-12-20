"""Tests of the ticks kept at home: what is important ticked done and the things ticked packed,
sent with the child's days and never told to Aula."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.models.module import AulaWeeklyPlanTaskType
from aula_connect.api.models.module import AulaDailyPlan, AulaDailyPlanTask, AulaWeeklyPlan
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN

from .fake_aula import CHILD, SCHOOL, FakeAula
from .test_calendars import at, event, set_up
from .test_pack_changes import BAG, STANDARD
from .targets import targeted

TODO = "todo.aula_alma_school_important"


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client of the admin user, Mock User."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


def _task(task_id: int, content: str, kind: str = "task") -> AulaDailyPlanTask:
    return AulaDailyPlanTask(author="JD", content=content, group="3A", id=task_id, pill="Dansk", type=AulaWeeklyPlanTaskType(kind))


def _plans() -> list[AulaWeeklyPlan]:
    """Homework for Tuesday and a note for Monday."""
    return [
        AulaWeeklyPlan(
            date(2026, 12, 28),
            "Week 53",
            date(2027, 1, 3),
            "alma",
            [
                AulaDailyPlan(date(2026, 12, 28), [_task(3, "Bring a ball", "comment")]),
                AulaDailyPlan(date(2026, 12, 29), [_task(2, "Read page 4")]),
            ],
        )
    ]


async def _set_up(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    """Gym on Monday with its bag to bring, this week and next, and Danish on Tuesday with homework for it."""
    aula.weekly_plans = _plans()
    aula.events[SCHOOL.id] = [
        event(1, "IDR", at(28, 8), at(28, 9), type="lesson"),
        event(2, "Dansk", at(29, 8), at(29, 9), type="lesson"),
        event(3, "IDR", at(4, 8, month=1, year=2027), at(4, 9, month=1, year=2027), type="lesson"),
    ]
    await set_up(hass, freezer, options=STANDARD, minor_version=7)


async def _subscribe(client: MockHAClientWebSocket, entry_id: str) -> dict[str, Any]:
    await client.send_json_auto_id(
        {"type": "aula_connect/week/subscribe", "entry_id": entry_id, "child_id": CHILD.id, "start": "2026-12-28", "end": "2027-01-11"}
    )
    assert (await client.receive_json())["success"]
    return (await client.receive_json())["event"]


def _tick_task(hass: HomeAssistant, done: bool = True, **fields: Any) -> dict[str, Any]:
    return {
        "type": "aula_connect/task/tick",
        "entry_id": _entry_id(hass),
        "child_id": CHILD.id,
        "task_id": "2",
        "date": "2026-12-29",
        "done": done,
        **fields,
    }


def _tick_packed(hass: HomeAssistant, done: bool = True, **fields: Any) -> dict[str, Any]:
    return {
        "type": "aula_connect/pack/tick",
        "entry_id": _entry_id(hass),
        "child_id": CHILD.id,
        "date": "2026-12-28",
        "thing": "Idrætstaske",
        "done": done,
        **fields,
    }


async def _sent_with_result(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    """The days the subscription sends again for `message`, once it is answered with success."""
    await client.send_json_auto_id(message)
    received = [await client.receive_json(), await client.receive_json()]
    [result] = [found for found in received if found["type"] == "result"]
    [days] = [found["event"] for found in received if found["type"] == "event"]
    assert result["success"], result
    assert result["result"] == {}
    return days


async def _result(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    result = await client.receive_json()
    assert result["success"], result
    return result["result"]


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> tuple[str, str]:
    await client.send_json_auto_id(message)
    result = await client.receive_json()
    assert not result["success"]
    return result["error"]["code"], result["error"].get("translation_key", "")


def _open(hass: HomeAssistant) -> str:
    """How many of the list's tasks are not ticked done."""
    state = hass.states.get(TODO)
    assert state is not None
    return state.state


def _done(days: dict[str, Any]) -> dict[str, bool]:
    return {task["id"]: task["done"] for task in days["tasks"]}


def _packed(days: dict[str, Any], day: str) -> dict[str, bool]:
    return {item["name"]: item["packed"] for item in days["pack"][day]}


async def _saved(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]) -> Any:
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    return hass_storage[f"{DOMAIN}.family.{_entry_id(hass)}"]["data"]["children"][str(CHILD.id)]


async def test_homework_ticked_done_is_sent_with_the_days_and_on_the_list_and_never_told_to_aula(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass))
    assert _done(days) == {"3": False, "2": False}

    days = await _sent_with_result(client, _tick_task(hass))

    assert _done(days) == {"3": False, "2": True}
    assert _open(hass) == "0"
    assert (await _saved(hass, freezer, hass_storage))["done"] == {"2": "2026-12-29"}
    assert aula.writes == []

    days = await _sent_with_result(client, _tick_task(hass, done=False))

    assert _done(days) == {"3": False, "2": False}
    assert _open(hass) == "1"


async def test_homework_ticked_on_the_list_is_sent_with_the_days(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass))

    await hass.services.async_call("todo", "update_item", {"entity_id": TODO, "item": "2", "status": "completed"}, blocking=True)

    assert _done((await client.receive_json())["event"]) == {"3": False, "2": True}


async def test_a_tick_that_changes_nothing_is_answered_and_sends_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass))

    assert await _result(client, _tick_task(hass, done=False)) == {}
    assert await _result(client, _tick_packed(hass, done=False)) == {}
    await _sent_with_result(client, _tick_packed(hass))
    assert await _result(client, _tick_packed(hass)) == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"task_id": "3", "date": "2026-12-28"},
        {"task_id": "2", "date": "2026-12-28"},
        {"task_id": "9"},
    ],
    ids=["a note", "another day", "no such task"],
)
async def test_only_what_is_important_that_day_can_be_ticked_done_though_any_tick_can_be_taken_back(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)

    assert await _error(client, _tick_task(hass, **fields)) == ("not_found", "task_not_found")
    assert await _result(client, _tick_task(hass, done=False, **fields)) == {}


async def test_nothing_is_ticked_done_where_the_institution_has_no_weekly_plans(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.widgets = set()
    await _set_up(hass, aula, freezer)

    assert await _error(client, _tick_task(hass)) == ("not_found", "task_not_found")


async def test_a_thing_ticked_packed_is_packed_that_day_alone_and_never_told_to_aula(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass))
    assert _packed(days, "2026-12-28") == {"Idrætstaske": False}

    days = await _sent_with_result(client, _tick_packed(hass, thing=" idrætstaske "))

    assert _packed(days, "2026-12-28") == {"Idrætstaske": True}
    assert _packed(days, "2027-01-04") == {"Idrætstaske": False}
    assert (await _saved(hass, freezer, hass_storage))["packed"] == {"2026-12-28": ["idrætstaske"]}
    assert aula.writes == []

    days = await _sent_with_result(client, _tick_packed(hass, done=False))

    assert _packed(days, "2026-12-28") == {"Idrætstaske": False}
    assert (await _saved(hass, freezer, hass_storage))["packed"] == {}


async def test_the_action_tells_a_day_s_things_with_what_is_packed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _result(client, _tick_packed(hass))

    found = await hass.services.async_call(
        DOMAIN, "get_packing", targeted(hass, "get_packing", {"config_entry_id": _entry_id(hass), "child_id": CHILD.id, "date": "2026-12-28"}), blocking=True, return_response=True
    )

    assert found is not None
    assert found["pack"] == [{**BAG, "packed": True}]


@pytest.mark.parametrize("fields", [{"thing": "Håndklæde"}, {"date": "2026-12-29"}], ids=["what a thing holds", "another day"])
async def test_only_a_thing_brought_that_day_can_be_ticked_packed_though_any_tick_can_be_taken_back(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)

    assert await _error(client, _tick_packed(hass, **fields)) == ("not_found", "thing_not_brought")
    assert await _result(client, _tick_packed(hass, done=False, **fields)) == {}


@pytest.mark.parametrize(("message", "read"), [(_tick_task, "get_weekly_plans"), (_tick_packed, "get_calendar_events")])
async def test_a_tick_on_a_day_aula_cannot_be_read_for_says_so_and_ticks_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, message: Any, read: str
) -> None:
    await _set_up(hass, aula, freezer)

    with patch.object(aula, read, side_effect=ConnectionError("down")):
        assert await _error(client, message(hass, date="2027-03-02")) == ("home_assistant_error", "cannot_connect")


async def test_the_action_tells_a_day_s_things_aula_cannot_be_read_for_could_not_be_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await _set_up(hass, aula, freezer)

    with patch.object(aula, "get_calendar_events", side_effect=ConnectionError("down")), pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            DOMAIN, "get_packing", targeted(hass, "get_packing", {"config_entry_id": _entry_id(hass), "child_id": CHILD.id, "date": "2027-03-02"}), blocking=True, return_response=True
        )
    assert raised.value.translation_key == "cannot_connect"


@pytest.mark.parametrize("message", [_tick_task, _tick_packed])
async def test_a_tick_for_no_such_entry_or_child_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, message: Any
) -> None:
    await _set_up(hass, aula, freezer)

    assert (await _error(client, message(hass, entry_id="none")))[0] == "not_found"
    assert (await _error(client, message(hass, child_id=9)))[0] == "not_found"


async def test_the_ticks_are_kept_across_a_reload_and_forgotten_after_sixty_days(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket) -> None:
    await _set_up(hass, aula, freezer)
    await _result(client, _tick_packed(hass))
    await _result(client, _tick_task(hass))

    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    days = await _subscribe(client, _entry_id(hass))
    assert (_done(days)["2"], _packed(days, "2026-12-28")["Idrætstaske"]) == (True, True)

    freezer.tick(timedelta(days=62))
    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    assert (await client.receive_json())["event"] == {"ended": True}
    days = await _subscribe(client, _entry_id(hass))
    assert (_done(days)["2"], _packed(days, "2026-12-28")["Idrætstaske"]) == (False, False)
