"""Tests of how the websocket commands, their subscriptions and the actions refuse: each error's
code, translation key and placeholders, the ids and limits the schemas hold, and a request key
bound to the change it was first sent with."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import probatio
import pytest
from aula_connect.api.aula_proxy_client import MESSAGE_MAX_LENGTH, PICKUP_NAME_MAX_LENGTH, PLAN_COMMENT_MAX_LENGTH, VACATION_COMMENT_MAX_LENGTH
from aula_connect.api.models.module import AulaSickReportRoute
from aula_connect.tabulex import TabulexError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import family_actions
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.websocket_api import AULA_ID, MAX_ANSWERED_DAYS, MAX_CHILDREN, MAX_THREADS, not_boolean

from .fake_aula import CHILD, PARENT, FakeAula
from .test_calendars import set_up
from .test_family_entities import message_thread

NOTHING_SHARED: dict[str, Any] = {"shared_rights": ["unread"]}


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client of the administrator, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


def _command(hass: HomeAssistant, command: str, **fields: Any) -> dict[str, Any]:
    return {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), **fields}


def _child(hass: HomeAssistant, command: str, **fields: Any) -> dict[str, Any]:
    return _command(hass, command, child_id=CHILD.id, **fields)


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    answer = await _ask(client, message)
    assert not answer["success"], answer
    return answer["error"]


def _told(error: dict[str, Any]) -> tuple[str, str, dict[str, str]]:
    return error["code"], error["translation_key"], error["translation_placeholders"]


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> None:
    await hass.services.async_call(DOMAIN, service, {"config_entry_id": _entry_id(hass), **data}, blocking=True)


VACATION = {"child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-16"}


async def test_a_change_the_library_refuses_by_aulas_rules_is_a_service_validation_error_on_the_websocket_and_through_the_action(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = ValueError("The vacation starts before today")
    reason = {"reason": "The vacation starts before today"}
    assert _told(await _error(client, _command(hass, "vacation/add", **VACATION))) == ("service_validation_error", "invalid_request", reason)
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "add_vacation", VACATION)
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("invalid_request", reason)


async def test_a_sick_report_aula_offers_no_way_for_is_a_service_validation_error(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.routes = {CHILD.id: AulaSickReportRoute.NONE}
    await set_up(hass, freezer)
    assert _told(await _error(client, _child(hass, "sick/report"))) == ("service_validation_error", "no_sick_route", {})


async def test_a_sick_check_tabulex_cannot_be_read_for_is_a_service_validation_error(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.routes = {CHILD.id: AulaSickReportRoute.TABULEX}
    await set_up(hass, freezer)
    aula.error = TabulexError("Tabulex answered HTTP 500 for the children")
    assert _told(await _error(client, _child(hass, "sick/check"))) == ("service_validation_error", "sick_report_unprepared", {})


async def test_a_name_who_fetches_deleted_without_custody_is_a_service_validation_error(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.parent = replace(PARENT, children=[replace(CHILD, has_custody_or_extended_access=False)])
    await set_up(hass, freezer)
    assert _told(await _error(client, _command(hass, "pickup/delete", pickup_id=31))) == ("service_validation_error", "no_custody", {})
    assert aula.writes == []


async def test_an_answer_to_an_invitation_aula_would_not_take_says_the_invitation_cannot_be_answered_so(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = ValueError("The deadline of the event has passed")
    refused = await _error(client, _command(hass, "event/answer", event_id=5, answer="accepted"))
    assert _told(refused) == ("service_validation_error", "event_not_answerable", {"reason": "The deadline of the event has passed"})


async def test_a_reply_longer_than_aula_takes_once_escaped_says_so(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    too_long = ValueError(f"The message is longer than Aula takes: {MESSAGE_MAX_LENGTH} characters")
    with patch.object(aula, "reply", AsyncMock(side_effect=too_long)):
        refused = await _error(client, _command(hass, "thread/reply", thread_id=1, text="<" * MESSAGE_MAX_LENGTH))
    assert refused["code"] == "service_validation_error" and refused["translation_key"] == "message_too_long"


async def test_a_change_aula_could_not_be_reached_for_is_not_sent_and_through_the_action_is_aulas_side(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = ConnectionError("down")
    assert _told(await _error(client, _child(hass, "sick/report"))) == ("not_sent", "not_sent", {"error": "down"})
    with pytest.raises(HomeAssistantError) as unreached:
        await _call(hass, "report_sick", {"child_id": CHILD.id})
    assert not isinstance(unreached.value, ServiceValidationError)
    assert unreached.value.translation_key == "not_sent"


async def test_a_missing_right_is_not_allowed_naming_the_right_on_a_command_a_subscription_and_an_action(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator, hass_read_only_access_token: str
) -> None:
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options=NOTHING_SHARED)
    assert _told(await _error(wall, _child(hass, "sick/report"))) == ("not_allowed", "right_missing", {"right": "sick_reports"})
    assert _told(await _error(wall, _command(hass, "posts/subscribe"))) == ("not_allowed", "right_missing", {"right": "news_read"})
    assert _told(await _error(wall, _command(hass, "album", album_id=1))) == ("not_allowed", "right_missing", {"right": "gallery_read"})


async def test_an_action_refused_for_a_missing_right_names_the_right(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer, options={"shared_rights": ["unread"]})
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "report_sick", {"child_id": CHILD.id})
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("right_missing", {"right": "sick_reports"})


NOTHING: dict[str, str] = {}

SUBSCRIPTIONS_REFUSED: list[tuple[str, dict[str, Any], tuple[str, str, dict[str, str]]]] = [
    ("posts/subscribe", {"entry_id": "nope"}, ("not_found", "entry_not_loaded", NOTHING)),
    ("today/subscribe", {"entry_id": "nope", "child_id": CHILD.id}, ("not_found", "entry_not_loaded", NOTHING)),
    ("today/subscribe", {"child_id": 99}, ("not_found", "child_not_found", {"child_id": "99"})),
    ("week/subscribe", {"entry_id": "nope", "child_id": CHILD.id, "start": "2026-12-28", "end": "2027-01-04"}, ("not_found", "entry_not_loaded", NOTHING)),
    ("week/subscribe", {"child_id": 99, "start": "2026-12-28", "end": "2027-01-04"}, ("not_found", "child_not_found", {"child_id": "99"})),
    ("week/subscribe", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-28"}, ("invalid_format", "invalid_period", {"days": "21"})),
    ("plans/subscribe", {"child_id": 99, "start": "2026-12-28", "end": "2027-01-04"}, ("not_found", "child_not_found", {"child_id": "99"})),
    ("plans/subscribe", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2027-01-19"}, ("invalid_format", "invalid_period", {"days": "21"})),
]


@pytest.mark.parametrize(("command", "fields", "told"), SUBSCRIPTIONS_REFUSED)
async def test_a_subscription_refused_before_it_starts_is_told_with_its_translation(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, command: str, fields: dict[str, Any], told: tuple[str, str, dict[str, str]]
) -> None:
    await set_up(hass, freezer)
    assert _told(await _error(client, _command(hass, command, **fields))) == told


async def test_a_subscription_whose_first_read_fails_says_why_with_its_translation(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    failed = UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": "down"})
    with patch.object(entry.runtime_data.plans, "async_fresh", AsyncMock(side_effect=failed)):
        error = await _error(client, _child(hass, "plans/subscribe", start="2026-12-28", end="2027-01-04"))
    assert _told(error) == ("home_assistant_error", "cannot_connect", {"error": "down"})


def test_a_failed_read_is_told_as_a_login_aula_no_longer_takes_or_as_aula_not_read() -> None:
    assert family_actions.read_error(ConfigEntryAuthFailed()).translation_key == "login_expired"
    unread = family_actions.read_error(UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": "down"}))
    assert (unread.translation_key, unread.placeholders) == ("cannot_connect", {"error": "down"})
    assert family_actions.read_error(None).placeholders == {"error": ""}


@pytest.mark.parametrize("child_id", [True, False, 0, -1, "11", 1.5])
async def test_an_id_of_aulas_is_an_integer_of_at_least_one_never_a_boolean(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, child_id: Any
) -> None:
    await set_up(hass, freezer)
    error = await _error(client, _command(hass, "sick/report", child_id=child_id))
    assert error["code"] == "invalid_format" and "translation_key" not in error
    assert aula.writes == []


def test_the_id_validator_takes_an_integer_and_refuses_a_boolean() -> None:
    assert AULA_ID(7) == 7
    with pytest.raises(probatio.Invalid):
        not_boolean(True)


@pytest.mark.parametrize(
    ("command", "fields"),
    [
        ("vacation/add", {**VACATION, "comment": "x" * (VACATION_COMMENT_MAX_LENGTH + 1)}),
        ("vacation/add", {**VACATION, "child_ids": list(range(1, MAX_CHILDREN + 2))}),
        ("plan/save", {"child_id": CHILD.id, "date": "2027-01-06", "comment": "x" * (PLAN_COMMENT_MAX_LENGTH + 1)}),
        ("pickup/add", {"child_ids": [CHILD.id], "name": " L "}),
        ("pickup/add", {"child_ids": [CHILD.id], "name": "x" * (PICKUP_NAME_MAX_LENGTH + 1)}),
        ("thread/reply", {"thread_id": 1, "text": " \n "}),
        ("thread/reply", {"thread_id": 1, "text": "x" * (MESSAGE_MAX_LENGTH + 1)}),
        ("threads", {"child_id": CHILD.id, "thread_ids": list(range(1, MAX_THREADS + 2))}),
        ("vacation_request/answer", {"child_id": CHILD.id, "request_id": 1, "days": []}),
        (
            "vacation_request/answer",
            {"child_id": CHILD.id, "request_id": 1, "days": [{"date": "2027-02-15", "is_coming": False}] * (MAX_ANSWERED_DAYS + 1)},
        ),
        ("meeting/book", {"child_id": CHILD.id, "event_id": 3, "slot_id": 4, "index": -1}),
        ("meeting/book", {"child_id": CHILD.id, "event_id": 3, "slot_id": 4, "index": True}),
        ("album", {"album_id": 7, "index": True}),
        ("thread", {"thread_id": 1, "page": True}),
        ("event/answer", {"event_id": 5, "answer": "accepted", "adults": True}),
    ],
)
async def test_a_request_beyond_the_librarys_limits_is_refused_by_the_schema_before_anything_is_listed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, command: str, fields: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    error = await _error(client, _command(hass, command, **fields))
    assert error["code"] == "invalid_format" and "translation_key" not in error
    assert aula.writes == []


async def test_a_name_to_fetch_is_saved_without_the_spaces_around_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    answer = await _ask(client, _command(hass, "pickup/add", child_ids=[CHILD.id], name="  Liv Sample "))
    assert answer["success"], answer
    assert [args[1] for method, args in aula.writes if method == "add_pickup_name"] == ["Liv Sample"]


async def test_a_request_key_sent_again_with_another_change_is_a_conflict_and_sends_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = await _ask(client, _child(hass, "sick/report", request="key-1"))
    assert first["success"], first
    writes = len(aula.writes)
    conflict = await _error(client, _child(hass, "sick/undo", request="key-1"))
    assert _told(conflict) == ("request_conflict", "request_conflict", {})
    assert _told(await _error(client, _command(hass, "sick/report", child_id=12, request="key-1"))) == ("request_conflict", "request_conflict", {})
    again = await _ask(client, _child(hass, "sick/report", request="key-1"))
    assert again["result"] == first["result"]
    assert len(aula.writes) == writes


async def test_a_request_key_that_failed_is_bound_to_its_change_as_well(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = ConnectionError("down")
    failed = await _error(client, _child(hass, "sick/report", request="key-1"))
    aula.error = None
    assert await _error(client, _child(hass, "sick/report", request="key-1")) == failed
    assert _told(await _error(client, _child(hass, "sick/undo", request="key-1")))[0] == "request_conflict"
