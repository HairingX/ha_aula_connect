"""Tests of what a guardian does in Aula through the websocket API and the actions: report sick,
vacations, vacation requests and replies, and of the day today and what is remembered for it."""

from __future__ import annotations

from aula_connect.api.models.module import AulaMessageType, AulaOpeningHoursType, AulaPresenceStatus, AulaUnknown, NotificationArea, NotificationEventType, NotificationType
import ast
import inspect
import re
from types import ModuleType
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import probatio
import pytest
from aula_connect.api.aula_errors import AulaCredentialError, WriteUnconfirmedError
from aula_connect.api.models.aula_message_thread_models import AulaThreadRecipient
from aula_connect.api.models.aula_message_thread_models import AulaAttachmentKind, AulaMessageAttachment, AulaMessagePreview
from aula_connect.api.models.aula_notification_models import AulaNewMediaNotification, AulaTaggedInMediaNotification
from aula_connect.api.models.module import (
    AulaSickReportCheck,
    AulaMessage,
    AulaMessageText,
    AulaMessageThread,
    AulaThreadRecipient,
    AulaThreadRegardingChild,
    AulaAlbum,
    AulaAlbumMedia,
    AulaClosedDay,
    AulaMedia,
    AulaDailyOverview,
    AulaOpeningDay,
    AulaPresenceActivityType,
    AulaPresencePlan,
    AulaRepeatPattern,
    AulaPost,
    AulaPostAttachment,
    AulaContact,
    AulaContactGuardian,
    AulaGroup,
    AulaMessageNotification,
    AulaPostNotification,
    AulaPosts,
    AulaSickReportRoute,
    AulaVacation,
    AulaVacationDay,
    AulaVacationRequestDetail,
)
from aula_connect.tabulex import TabulexError
from aula_connect.widget_probe import WidgetProbeReport
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import family_actions, unread_items, websocket_api
from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.day_facts import child_days
from custom_components.aula_connect.diagnostics import async_get_config_entry_diagnostics
from custom_components.aula_connect.family import FamilyMemory, school_year_start
from custom_components.aula_connect.unsettled import unsettled_of

from .contract import CONTRACT
from .fake_aula import CHILD, PARENT, SCHOOL, FakeAula
from .test_calendars import without, TZ, at, set_up
from .test_family_entities import message_thread, vacation_request
from .test_init import DATA
from .keys import send_keyed
from .targets import targeted

NONE_ALLOWED: dict[str, Any] = {"shared_rights": ["unread", "news_read", "gallery_read"]}


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await send_keyed(client, message)
    return await client.receive_json()


async def _result(client: MockHAClientWebSocket, message: dict[str, Any]) -> Any:
    answer = await _ask(client, message)
    assert answer["success"], answer
    return answer["result"]


async def _shown(client: MockHAClientWebSocket, message: dict[str, Any]) -> Any:
    """What a subscription sends at once, after which it is ended."""
    subscribed = await _result(client, message)
    assert subscribed is None
    sent = await client.receive_json()
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": sent["id"]})
    assert (await client.receive_json())["success"]
    return sent["event"]


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    answer = await _ask(client, message)
    assert not answer["success"], answer
    return answer["error"]


def _child(hass: HomeAssistant, command: str, **fields: Any) -> dict[str, Any]:
    return {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "child_id": CHILD.id, **fields}


async def _days(client: MockHAClientWebSocket, hass: HomeAssistant, start: str = "2026-12-28", end: str = "2026-12-29") -> tuple[int, dict[str, Any]]:
    answer = await _ask(client, _child(hass, "day/subscribe", start=start, end=end))
    assert answer["success"], answer
    message = await client.receive_json()
    assert (message["id"], message["type"]) == (answer["id"], "event")
    return answer["id"], message["event"]


async def test_the_child_s_day_tells_its_presence_and_plan_and_the_child_its_route_and_requests(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PRESENT, check_in_time=time(7, 55))]
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 28), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17, 0))]
    aula.presence_plans = [
        AulaPresencePlan(5, CHILD.id, date(2026, 12, 28), AulaPresenceActivityType.PICKED_UP_BY, time(8), time(15, 30), "Kim Sample",
                         None, None, None, None, AulaRepeatPattern.NEVER, date(2026, 12, 28), None, False, False, False, False)
    ]
    aula.vacation_requests = [vacation_request(1)]
    aula.routes = {CHILD.id: AulaSickReportRoute.AULA}
    await set_up(hass, freezer)
    _, days = await _days(client, hass)
    [today] = days["days"]
    assert (today["date"], today["kind"], today["attends"]) == ("2026-12-28", "open", True)
    assert today["presence"] == {
        "state": "present", "phase": "in_care", "since": None, "check_in": "07:55", "check_out": None, "location": None, "comment": None,
    }
    assert today["planned"] is not None
    planned = today["planned"]
    assert (planned["entry"], planned["exit"], planned["leaves_by"], planned["exit_type"]) == ("08:00", "15:30", "15:30", "picked_up_by")
    assert planned["exit_with"] == {"text": "Kim Sample", "name": "Kim Sample", "relation": None, "group": None, "kind": "pickup_name", "pickup_id": 31, "key": "kim sample"}


async def test_the_child_s_days_are_sent_again_at_each_read_until_the_entry_is_unloaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.NOT_PRESENT)]
    await set_up(hass, freezer)
    msg_id, days = await _days(client, hass)
    assert days["days"][0]["presence"]["state"] == "not_arrived"

    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.SICK)]
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator
    await coordinator.async_read_everything()
    message = await client.receive_json()
    assert message["id"] == msg_id
    assert message["event"]["days"][0]["presence"]["state"] == "sick"
    assert message["event"]["days"][0]["presence"]["since"] == "2026-12-28"

    with patch.object(aula, "login", AsyncMock(side_effect=ConnectionError("down"))):
        await coordinator.async_read_everything()
    message = await client.receive_json()
    assert message["id"] == msg_id
    assert message["event"]["days"][0]["presence"]["state"] is None

    assert await hass.config_entries.async_unload(_entry_id(hass))
    message = await client.receive_json()
    assert (message["id"], message["event"]) == (msg_id, {"ended": True})


async def test_the_child_s_days_are_sent_no_more_while_the_child_is_gone_and_are_refused_for_an_unknown_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    period = {"start": "2026-12-28", "end": "2026-12-29"}
    assert (await _error(client, _child(hass, "day/subscribe", child_id=99, **period)))["code"] == "not_found"
    assert (await _error(client, {**_child(hass, "day/subscribe", **period), "entry_id": "nope"}))["code"] == "not_found"
    assert (await _error(client, _child(hass, "day/subscribe", start="2026-12-28", end="2027-01-20")))["code"] == "invalid_format"
    msg_id, _ = await _days(client, hass)
    aula.parent.children.clear()
    try:
        await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.async_read_everything()
        await hass.async_block_till_done()
        unsubscribed = await _ask(client, {"type": "unsubscribe_events", "subscription": msg_id})
        assert (unsubscribed["type"], unsubscribed["success"]) == ("result", True)
    finally:
        aula.parent.children.append(CHILD)


async def test_reporting_sick_sends_it_once_remembers_the_day_and_reads_presence_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    configurations = aula.reads.count("get_presence_configurations")
    overviews = aula.reads.count("get_daily_overviews")
    assert await _result(client, _child(hass, "sick/report")) == {"after_error": False, "route": "aula"}
    assert aula.writes == [("report_sick", (CHILD.id,))]
    assert aula.reads.count("get_presence_configurations") == configurations
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads.count("get_daily_overviews") > overviews
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.runtime_data.memory.was_sick(CHILD.id, date(2026, 12, 28))

    assert await _result(client, _child(hass, "sick/undo")) == {"after_error": False, "route": "aula"}
    assert aula.writes[-1] == ("undo_sick", (CHILD.id,))
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert not entry.runtime_data.memory.was_sick(CHILD.id, date(2026, 12, 28))


async def test_a_sick_day_is_not_taken_for_the_next_after_midnight(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.SICK)]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    freezer.move_to(at(28, 17, 10))
    await coordinator.async_refresh()
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.NOT_PRESENT)]

    freezer.move_to(at(29, 0, 5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    [sick, today] = child_days(entry.runtime_data, CHILD, date(2026, 12, 28), date(2026, 12, 30))
    assert (sick["presence"]["state"], sick["presence"]["since"]) == ("sick", "2026-12-28")
    assert today["presence"]["state"] is None
    assert not entry.runtime_data.memory.was_sick(CHILD.id, date(2026, 12, 29))
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "unknown"

    freezer.move_to(at(29, 8))
    await coordinator.async_refresh()
    [today] = child_days(entry.runtime_data, CHILD, date(2026, 12, 29), date(2026, 12, 30))
    assert today["presence"]["state"] == "not_arrived"
    assert not entry.runtime_data.memory.was_sick(CHILD.id, date(2026, 12, 29))


async def test_the_overview_read_before_midnight_is_not_the_new_day_s_record(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.SICK)]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    freezer.move_to(at(29, 0, 1))
    [today] = child_days(entry.runtime_data, CHILD, date(2026, 12, 29), date(2026, 12, 30))
    assert today["presence"]["state"] is None


@pytest.mark.parametrize(
    ("route", "code", "message"),
    [
        (AulaSickReportRoute.NONE, "service_validation_error", "Aula offers no way to report the child sick"),
    ],
)
async def test_a_child_reported_sick_another_way_is_not_reported(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    route: AulaSickReportRoute, code: str, message: str,
) -> None:
    aula.routes = {CHILD.id: route}
    await set_up(hass, freezer)
    [child] = (await _shown(client, {"type": "aula_connect/child/subscribe"}))["children"]
    assert child["sick_route"] == route.value
    error = await _error(client, _child(hass, "sick/report"))
    assert (error["code"], error["message"]) == (code, message)


async def test_a_write_aula_fails_that_cannot_be_read_back_is_unknown_and_logged_without_the_token(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, caplog: pytest.LogCaptureFixture
) -> None:
    await set_up(hass, freezer)
    aula.error = WriteUnconfirmedError("url: /api?access_token=s3cr3t")
    error = await _error(client, _child(hass, "sick/report"))
    [listed] = unsettled_of(hass).changes
    assert error == {
        "code": "outcome_unknown",
        "message": "Aula is not answering now, so whether it was done cannot be seen",
        "translation_key": "outcome_unknown",
        "translation_domain": DOMAIN,
        "translation_placeholders": {"unsettled_id": listed["id"]},
    }
    assert len(aula.writes) == 1
    assert "s3cr3t" not in caplog.text and "access_token=REDACTED" in caplog.text
    aula.error = ConnectionError("url: /api?access_token=s3cr3t")
    error = await _error(client, _child(hass, "child/thread/list"))
    assert error["message"] == "Aula could not be read: url: /api?access_token=REDACTED"
    aula.error = ValueError("The children have no vacation module, s3cr3t")
    error = await _error(client, {"type": "aula_connect/vacation/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "start": "2027-02-01", "end": "2027-02-02"})
    assert (error["code"], error["message"]) == ("service_validation_error", "Not sent: The children have no vacation module, s3cr3t")


async def test_a_write_aula_refuses_the_login_for_asks_to_log_in_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = AulaCredentialError("expired")
    assert (await _error(client, _child(hass, "sick/report")))["code"] == "home_assistant_error"
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow.get("context", {}).get("source") for flow in flows] == ["reauth"]


async def test_nothing_is_done_for_a_child_or_entry_not_there(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    for command in ("sick/report", "sick/undo", "child/thread/list", "vacation/list", "vacation_request/list"):
        assert (await _error(client, _child(hass, command, child_id=99)))["code"] == "not_found"
    assert (await _error(client, {**_child(hass, "sick/report"), "entry_id": "nope"}))["code"] == "not_found"
    assert (await _error(client, _child(hass, "thread/reply", thread_id=1, text="Hej", child_id=99)))["code"] == "not_found"
    assert (await _error(client, {"type": "aula_connect/vacation/delete", "entry_id": "nope", "vacation_id": 1}))["code"] == "not_found"
    assert aula.writes == []


def _employee(name: str) -> AulaThreadRecipient:
    return AulaThreadRecipient(name, name, "Lærer")


async def test_the_threads_about_a_child_come_in_aula_s_order_with_the_teachers_and_the_one_remembered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [
        message_thread(1, "m1", recipients=[_employee("Jane Doe"), _employee(PARENT.name)]),
        message_thread(2, "m2", latest_message=None, started_datetime=at(28, 9, 30)),
        message_thread(3, "m3", is_thread_or_subscription_deleted=True),
        message_thread(4, "m4", regarding_children=[]),
    ]
    await set_up(hass, freezer)
    answer = await _result(client, _child(hass, "child/thread/list"))

    def about(thread_id: int, time: datetime, participants: list[str], can_reply: bool = True) -> dict[str, Any]:
        return {
            "id": thread_id,
            "subject": f"Thread {thread_id}",
            "time": time.isoformat(),
            "text": None,
            "read": False,
            "sensitive": False,
            "child_ids": [CHILD.id],
            "started_by": None,
            "can_reply": can_reply,
            "participants": participants,
        }

    assert answer == {
        "threads": [about(1, at(28, 9), ["Jane Doe"]), about(2, at(28, 9, 30), []), about(3, at(28, 9), [], can_reply=False)],
        "remembered": None,
    }


async def test_the_participants_of_a_thread_are_its_staff_by_their_role_and_others_by_their_name(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    recipients = [
        AulaThreadRecipient("Jane", "Jane Doe", "", "employee"),
        AulaThreadRecipient("Pat", "Pat Other", "", "guardian"),
        AulaThreadRecipient("Kim", "Kim Other", "", "child"),
        AulaThreadRecipient("Lee", "Lee Roe", "", ""),
        AulaThreadRecipient(PARENT.name, PARENT.name, "", ""),
    ]
    aula.threads = [message_thread(1, "m1", recipients=recipients)]
    await set_up(hass, freezer)
    [thread] = (await _result(client, _child(hass, "child/thread/list")))["threads"]
    assert thread["participants"] == ["Jane Doe", "Lee Roe"]


async def test_the_threads_about_a_child_tell_no_text_to_who_may_not_read_the_messages_and_are_read_to_who_may_not_see_what_is_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1", latest_message=AulaMessagePreview("m1", at(28, 9), AulaMessageText("<p>Hej</p>")))]
    await set_up(hass, freezer, options=without("messages_read", "unread"))
    [thread] = (await _result(client, _child(hass, "child/thread/list")))["threads"]
    assert (thread["text"], thread["read"]) == (None, True)


async def test_a_reply_without_a_child_is_sent_in_any_thread_and_remembered_for_none(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [message_thread(4, "m4", regarding_children=[])]
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 4, "text": "Hej", "child_id": None}
    assert await _result(client, reply) == {"after_error": False, "read": True}
    assert aula.writes[0] == ("reply", (4, "Hej"))
    assert (await _result(client, _child(hass, "child/thread/list")))["remembered"] is None


async def test_a_reply_is_sent_in_a_thread_about_the_child_only_and_remembered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1"), message_thread(3, "m3", is_thread_or_subscription_deleted=True), message_thread(4, "m4", regarding_children=[])]
    await set_up(hass, freezer)
    for thread_id in (3, 4, 5):
        error = await _error(client, _child(hass, "thread/reply", thread_id=thread_id, text="Hej"))
        assert error["code"] == "not_found"
    assert aula.writes == []

    assert await _result(client, _child(hass, "thread/reply", thread_id=1, text="Mille er syg")) == {"after_error": False, "read": True}
    assert aula.writes == [("reply", (1, "Mille er syg")), ("mark_read_to", (1, "r1"))]
    answer = await _result(client, _child(hass, "child/thread/list"))
    assert answer["remembered"] == {"thread_id": 1, "stale": False}

    freezer.move_to(at(29, 8))
    _, days = await _days(client, hass, end="2026-12-30")
    assert [day["wrote"] for day in days["days"]] == [True, False]


async def test_a_reply_in_a_sensitive_thread_about_the_child_leaves_it_as_aula_has_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1", sensitive=True)]
    await set_up(hass, freezer)
    assert await _result(client, _child(hass, "thread/reply", thread_id=1, text="Mille er syg")) == {"after_error": False, "read": False}
    assert aula.writes == [("reply", (1, "Mille er syg"))]


@pytest.mark.parametrize(
    "changed",
    [
        {"regarding_children": []},
        {"started_datetime": datetime(2026, 7, 31, 12, tzinfo=TZ)},
        {"is_thread_or_subscription_deleted": True},
    ],
)
async def test_a_remembered_thread_gone_from_before_the_school_year_or_closed_is_asked_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, changed: dict[str, Any]
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    await _result(client, _child(hass, "thread/reply", thread_id=1, text="Hej"))
    aula.threads = [message_thread(1, "m1", **changed)]
    answer = await _result(client, _child(hass, "child/thread/list"))
    assert answer["remembered"] == {"thread_id": 1, "stale": True}


async def test_a_thread_remembered_or_asked_for_is_found_further_back_where_it_is_about_the_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    aula.older_threads = [
        message_thread(7, "m7", started_datetime=at(1, 9)),
        message_thread(8, "m8", regarding_children=[]),
    ]
    await set_up(hass, freezer)
    assert await _result(client, _child(hass, "thread/reply", thread_id=7, text="Hej")) == {"after_error": False, "read": True}
    assert aula.writes == [("reply", (7, "Hej")), ("mark_read_to", (7, "r1"))]
    aula.threads = []
    answer = await _result(client, {**_child(hass, "child/thread/list"), "thread_ids": [8, 9, 1, 7]})
    assert [thread["id"] for thread in answer["threads"]] == [7]
    assert answer["remembered"] == {"thread_id": 7, "stale": False}
    assert (await _error(client, _child(hass, "thread/reply", thread_id=8, text="Hej")))["code"] == "not_found"
    assert len(aula.writes) == 2


async def test_the_threads_wanted_further_back_are_looked_for_in_one_pass_over_the_pages(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.older_per_page = 1
    aula.older_threads = [message_thread(100 + index, f"m{100 + index}") for index in range(12)]
    await set_up(hass, freezer)
    aula.pages.clear()
    answer = await _result(client, {**_child(hass, "child/thread/list"), "thread_ids": [8, 9]})
    assert answer["threads"] == []
    assert aula.pages == list(range(10))
    aula.pages.clear()
    answer = await _result(client, {**_child(hass, "child/thread/list"), "thread_ids": [101, 102]})
    assert {thread["id"] for thread in answer["threads"]} == {101, 102}
    assert aula.pages == [0, 1, 2, 3]


async def test_a_thread_asked_for_on_the_newest_page_about_another_child_reads_no_page_further_back(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1"), message_thread(5, "m5", regarding_children=[])]
    aula.older_per_page = 1
    aula.older_threads = [message_thread(100 + index, f"m{100 + index}") for index in range(12)]
    await set_up(hass, freezer)
    aula.pages.clear()
    answer = await _result(client, {**_child(hass, "child/thread/list"), "thread_ids": [5]})
    assert [thread["id"] for thread in answer["threads"]] == [1]
    assert aula.pages == [0]


@pytest.mark.transcript("vacations listed and added")
async def test_vacations_are_listed_added_and_deleted(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacations = [
        AulaVacation(7, CHILD.id, date(2027, 7, 5), date(2027, 7, 23), "Sommerferie", True),
        AulaVacation(8, 99, date(2027, 7, 5), date(2027, 7, 23), None, False),
    ]
    await set_up(hass, freezer)
    assert await _result(client, _child(hass, "vacation/list")) == {
        "vacations": [
            {
                "source": "registered", "vacation_id": 7, "vacation_request_id": None, "start": "2027-07-05", "end": "2027-07-24",
                "title": None, "comment": "Sommerferie", "editable": True,
            }
        ]
    }
    add = {"type": "aula_connect/vacation/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "start": "2027-07-05", "end": "2027-07-24"}
    assert await _result(client, {**add, "request_key": "vacation-1"}) == {"after_error": False}
    assert await _result(client, {**add, "comment": "Fri", "request_key": "vacation-2"}) == {"after_error": False}
    assert (await _error(client, {**add, "child_ids": [99], "request_key": "vacation-3"}))["code"] == "not_found"
    delete = {"type": "aula_connect/vacation/delete", "entry_id": _entry_id(hass), "vacation_id": 7, "request_key": "vacation-4"}
    assert await _result(client, delete) == {"after_error": False}
    assert aula.writes == [
        ("add_vacation", ([CHILD.id], date(2027, 7, 5), date(2027, 7, 23), "")),
        ("add_vacation", ([CHILD.id], date(2027, 7, 5), date(2027, 7, 23), "Fri")),
        ("delete_vacation", (7,)),
    ]


@pytest.mark.parametrize(
    ("end", "reason"),
    [("2027-07-05", "end_before_start"), ("2027-07-04", "end_before_start"), ("2028-07-07", "end_too_far")],
    ids=["no day", "backward", "over a year and a day"],
)
async def test_a_vacation_whose_end_is_not_after_its_start_or_more_than_a_year_and_a_day_after_it_is_refused_as_such(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, end: str, reason: str
) -> None:
    await set_up(hass, freezer)
    add = {"type": "aula_connect/vacation/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "start": "2027-07-05", "end": end}
    error = await _error(client, add)
    assert (error["code"], error["translation_key"], error["translation_placeholders"]) == ("service_validation_error", "vacation_period", {"reason": reason})
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(
            DOMAIN, "add_vacation", targeted(hass, "add_vacation", {"config_entry_id": _entry_id(hass), "child_ids": [CHILD.id], "start": "2027-07-05", "end": end}), blocking=True
        )
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("vacation_period", {"reason": reason})
    assert (aula.writes, unsettled_of(hass).changes) == ([], [])


async def test_a_vacation_ending_a_year_and_a_day_after_it_starts_is_sent_as_the_contract_s_limit_says(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    start = date(2027, 7, 5)
    end = start.replace(year=start.year + CONTRACT["limits"]["vacation_years"]) + timedelta(days=1)
    add = {"type": "aula_connect/vacation/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "start": start.isoformat(), "end": end.isoformat()}
    assert (await _error(client, {**add, "end": (end + timedelta(days=1)).isoformat()}))["translation_key"] == "vacation_period"
    assert await _result(client, add) == {"after_error": False}
    assert aula.writes == [("add_vacation", ([CHILD.id], date(2027, 7, 5), date(2028, 7, 5), ""))]


async def test_vacation_requests_list_every_weekday_as_answered_and_are_answered_day_by_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacation_requests = [
        vacation_request(1, start_date=date(2027, 2, 12), end_date=date(2027, 2, 16), is_presence_times_required=None),
        vacation_request(2),
        vacation_request(3, child_id=99),
    ]
    aula.vacation_request_details = {
        1: AulaVacationRequestDetail(
            1, CHILD.id, date(2027, 2, 12), date(2027, 2, 16), date(2027, 1, 10), True, False, None,
            [AulaVacationDay(date(2027, 2, 15), True, time(8), time(15, 30)), AulaVacationDay(date(2027, 2, 16), False)],
        ),
        3: AulaVacationRequestDetail(3, 99, date(2027, 2, 15), date(2027, 2, 19), None, False, True, None, []),
    }
    await set_up(hass, freezer)
    answer = await _result(client, _child(hass, "vacation_request/list"))
    first, second = answer["vacation_requests"]
    assert first == {
        "id": 1,
        "title": "Juleferie",
        "start": "2027-02-12",
        "end": "2027-02-17",
        "deadline": "2027-01-10",
        "deadline_passed": False,
        "missing_answer": True,
        "can_answer": True,
        "note": "Svar venligst",
        "times_required": True,
        "days": [
            {"date": "2027-02-12", "is_coming": None, "entry": None, "exit": None, "locked": None, "bounds": {"earliest": "05:00", "latest": "23:59"}},
            {"date": "2027-02-15", "is_coming": True, "entry": "08:00", "exit": "15:30", "locked": None, "bounds": {"earliest": "05:00", "latest": "23:59"}},
            {"date": "2027-02-16", "is_coming": False, "entry": None, "exit": None, "locked": None, "bounds": {"earliest": "05:00", "latest": "23:59"}},
        ],
    }
    assert (second["id"], second["times_required"], len(second["days"])) == (2, False, 5)

    days = [
        {"date": "2027-02-12", "is_coming": False},
        {"date": "2027-02-15", "is_coming": True, "entry": "08:00", "exit": "15:30"},
        {"date": "2027-02-16", "is_coming": False},
    ]
    assert await _result(client, _child(hass, "vacation_request/answer", vacation_request_id=1, days=days, comment="Tak")) == {"after_error": False}
    sent = [AulaVacationDay(date(2027, 2, 12), False), AulaVacationDay(date(2027, 2, 15), True, time(8), time(15, 30)), AulaVacationDay(date(2027, 2, 16), False)]
    assert aula.writes == [("answer_vacation_request", (1, sent, "Tak"))]
    for other in (2, 3):
        error = await _error(client, _child(hass, "vacation_request/answer", vacation_request_id=other, days=days))
        assert error["code"] == "not_found"
    assert len(aula.writes) == 1


def _request_days(answer: dict[str, Any], request_id: int) -> list[tuple[str, str | None]]:
    [request] = [request for request in answer["vacation_requests"] if request["id"] == request_id]
    return [(day["date"], day["locked"]) for day in request["days"]]


async def test_request_day_locks_today_closing_day_and_deadline(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacation_requests = [
        vacation_request(1, start_date=date(2026, 12, 28), end_date=date(2026, 12, 30), response_deadline=date(2026, 12, 28)),
        vacation_request(2, start_date=date(2026, 12, 28), end_date=date(2026, 12, 30), response_deadline=date(2026, 12, 27)),
        vacation_request(3, is_editable=False),
    ]
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 29), AulaOpeningHoursType.CLOSED_DAY, None, None)]
    await set_up(hass, freezer)
    answer = await _result(client, _child(hass, "vacation_request/list"))
    assert [(request["id"], request["can_answer"]) for request in answer["vacation_requests"]] == [(1, True), (2, False), (3, False)]
    assert _request_days(answer, 1) == [("2026-12-28", "today_or_past"), ("2026-12-29", "closed"), ("2026-12-30", None)]
    assert _request_days(answer, 2) == [("2026-12-28", "today_or_past"), ("2026-12-29", "closed"), ("2026-12-30", "deadline")]
    aula.parent = replace(PARENT, children=[replace(CHILD, has_custody_or_extended_access=False)])
    await hass.config_entries.async_reload(_entry_id(hass))
    answer = await _result(client, _child(hass, "vacation_request/list"))
    assert [request["can_answer"] for request in answer["vacation_requests"]] == [False, False, False]


async def test_request_day_in_a_closed_period_is_not_locked(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacation_requests = [vacation_request(1, start_date=date(2026, 12, 29), end_date=date(2026, 12, 30))]
    aula.closed_days = [AulaClosedDay("S1", "Juleferie", date(2026, 12, 29), date(2026, 12, 30))]
    await set_up(hass, freezer)
    answer = await _result(client, _child(hass, "vacation_request/list"))
    assert _request_days(answer, 1) == [("2026-12-29", None), ("2026-12-30", None)]


async def test_request_bounds_fall_back_to_0500_2359(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacation_requests = [vacation_request(1, start_date=date(2026, 12, 29), end_date=date(2027, 1, 1))]
    aula.opening_days = [
        AulaOpeningDay("S1", date(2026, 12, 29), AulaOpeningHoursType.SPECIFIC_OPENING_HOURS, time(7), time(16)),
        AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17)),
        AulaOpeningDay("S1", date(2026, 12, 31), AulaOpeningHoursType.DEFAULT_OPENING_HOURS, None, None),
        AulaOpeningDay("S2", date(2027, 1, 1), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6), time(18)),
    ]
    await set_up(hass, freezer)
    [request] = (await _result(client, _child(hass, "vacation_request/list")))["vacation_requests"]
    assert [(day["date"], day["bounds"]) for day in request["days"]] == [
        ("2026-12-29", {"earliest": "07:00", "latest": "16:00"}),
        ("2026-12-30", {"earliest": "06:30", "latest": "17:00"}),
        ("2026-12-31", {"earliest": "05:00", "latest": "23:59"}),
        ("2027-01-01", {"earliest": "05:00", "latest": "23:59"}),
    ]


async def test_request_hours_are_read_once_and_only_for_the_days_ahead_not_held(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacation_requests = [
        vacation_request(1, start_date=date(2026, 12, 1), end_date=date(2026, 12, 2)),
        vacation_request(2, start_date=date(2026, 12, 29), end_date=date(2026, 12, 30)),
    ]
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 29), AulaOpeningHoursType.CLOSED_DAY, None, None)]
    await set_up(hass, freezer)
    aula.opening_asked.clear()
    answer = await _result(client, _child(hass, "vacation_request/list"))
    assert _request_days(answer, 1) == [("2026-12-01", "today_or_past"), ("2026-12-02", "today_or_past")]
    assert _request_days(answer, 2) == [("2026-12-29", "closed"), ("2026-12-30", None)]
    assert aula.opening_asked == []
    aula.vacation_requests += [
        vacation_request(3, start_date=date(2027, 2, 12), end_date=date(2027, 2, 16)),
        vacation_request(4, start_date=date(2027, 3, 1), end_date=date(2027, 3, 2)),
    ]
    aula.opening_days.append(AulaOpeningDay("S1", date(2027, 3, 2), AulaOpeningHoursType.CLOSED_DAY, None, None))
    await hass.config_entries.async_reload(_entry_id(hass))
    aula.opening_asked.clear()
    answer = await _result(client, _child(hass, "vacation_request/list"))
    assert _request_days(answer, 4) == [("2027-03-01", None), ("2027-03-02", "closed")]
    assert aula.opening_asked == [(date(2027, 2, 12), date(2027, 3, 2))]


async def test_a_comment_of_null_is_sent_as_none_as_one_left_out_and_one_too_long_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.vacation_requests = [vacation_request(1, start_date=date(2027, 2, 12), end_date=date(2027, 2, 12))]
    aula.vacation_request_details = {1: AulaVacationRequestDetail(1, CHILD.id, date(2027, 2, 12), date(2027, 2, 12), None, True, False, None, [])}
    await set_up(hass, freezer)
    add = {"type": "aula_connect/vacation/create", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "start": "2027-07-05", "end": "2027-07-24"}
    assert await _result(client, {**add, "comment": None}) == {"after_error": False}
    days = [{"date": "2027-02-12", "is_coming": False}]
    answer = _child(hass, "vacation_request/answer", vacation_request_id=1, days=days)
    assert await _result(client, {**answer, "comment": None}) == {"after_error": False}
    assert aula.writes == [
        ("add_vacation", ([CHILD.id], date(2027, 7, 5), date(2027, 7, 23), "")),
        ("answer_vacation_request", (1, [AulaVacationDay(date(2027, 2, 12), False)], "")),
    ]
    longest = websocket_api.VACATION_REQUEST_COMMENT_MAX_LENGTH
    assert (await _error(client, {**answer, "comment": "x" * (longest + 1)}))["code"] == "invalid_format"
    with pytest.raises(probatio.Invalid):
        await _call(hass, "answer_vacation_request", {"child_id": CHILD.id, "vacation_request_id": 1, "days": days, "comment": "x" * (longest + 1)})
    assert len(aula.writes) == 2


async def _entry(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> str:
    await set_up(hass, freezer)
    return _entry_id(hass)


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any], context: Context | None = None) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, targeted(hass, service, data), blocking=True, context=context, return_response=service in ("probe_widgets",)
    )


async def test_the_actions_do_what_the_websocket_commands_do(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_read_only_user: MockUser
) -> None:
    aula.threads = [message_thread(1, "m1")]
    aula.vacation_request_details = {
        1: AulaVacationRequestDetail(1, CHILD.id, date(2027, 2, 15), date(2027, 2, 15), None, False, True, None, [])
    }
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 1, 1), date(2027, 1, 1), None, True)]
    entry_id = await _entry(hass, freezer)
    user = Context(user_id=hass_read_only_user.id)
    child = {"config_entry_id": entry_id, "child_id": CHILD.id}
    response = await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", child), blocking=True, context=user, return_response=True)
    assert response == {"after_error": False, "route": "aula"}
    await _call(hass, "undo_sick", child, user)
    await _call(hass, "add_vacation", {"config_entry_id": entry_id, "child_ids": CHILD.id, "start": "2027-07-05", "end": "2027-07-07"}, user)
    await _call(hass, "delete_vacation", {"config_entry_id": entry_id, "vacation_id": 7}, user)
    await _call(hass, "answer_vacation_request", {**child, "vacation_request_id": 1, "days": [{"date": "2027-02-15", "is_coming": False}]}, user)
    await _call(hass, "reply_to_thread", {**child, "thread_id": 1, "text": "Hej"}, user)
    assert [method for method, _ in aula.writes] == [
        "report_sick", "undo_sick", "add_vacation", "delete_vacation", "answer_vacation_request", "reply", "mark_read_to"
    ]
    assert aula.writes[2] == ("add_vacation", ([CHILD.id], date(2027, 7, 5), date(2027, 7, 6), ""))


async def test_an_action_that_cannot_be_done_says_why_in_the_users_language(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    entry_id = await _entry(hass, freezer)
    child = {"config_entry_id": entry_id, "child_id": CHILD.id}
    with pytest.raises(ServiceValidationError) as missing:
        await _call(hass, "report_sick", {**child, "child_id": 99})
    assert (missing.value.translation_domain, missing.value.translation_key) == ("homeassistant", "service_device_not_found")
    with pytest.raises(ServiceValidationError) as unloaded:
        await _call(hass, "delete_vacation", {"config_entry_id": "nope", "vacation_id": 7})
    assert (unloaded.value.translation_domain, unloaded.value.translation_key) == ("homeassistant", "service_config_entry_not_found")
    with pytest.raises(ServiceValidationError) as thread:
        await _call(hass, "reply_to_thread", {**child, "thread_id": 5, "text": "Hej"})
    assert thread.value.translation_key == "thread_not_found"
    aula.routes = {CHILD.id: AulaSickReportRoute.TABULEX}
    assert await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", child), blocking=True, return_response=True) == {"after_error": False, "route": "tabulex"}
    with pytest.raises(ServiceValidationError) as final:
        await _call(hass, "undo_sick", child)
    assert (final.value.translation_key, final.value.translation_placeholders) == ("sick_report_final", {})
    aula.error = TabulexError("Tabulex answered HTTP 500 for the children")
    with pytest.raises(HomeAssistantError) as tabulex:
        await _call(hass, "report_sick", child)
    assert isinstance(tabulex.value, ServiceValidationError)
    assert (tabulex.value.translation_key, tabulex.value.translation_placeholders) == ("sick_report_unprepared", {})
    aula.error = WriteUnconfirmedError("Tabulex gave no answer to the sick report")
    with pytest.raises(HomeAssistantError) as unconfirmed:
        await _call(hass, "report_sick", child)
    assert unconfirmed.value.translation_key == "outcome_unknown"
    placeholders = unconfirmed.value.translation_placeholders or {}
    aula.error = None
    aula.routes = {}
    aula.sick.clear()
    with pytest.raises(ServiceValidationError) as unsettled:
        await _call(hass, "report_sick", child)
    assert (unsettled.value.translation_key, unsettled.value.translation_placeholders) == ("unsettled", {**placeholders, "same": "true"})
    checked = await hass.services.async_call(DOMAIN, "check_change", targeted(hass, "check_change", placeholders), blocking=True, return_response=True)
    assert checked == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    aula.failing = {"report_sick": False}
    with pytest.raises(HomeAssistantError) as failed:
        await _call(hass, "report_sick", child)
    assert not isinstance(failed.value, ServiceValidationError)
    assert (failed.value.translation_key, failed.value.translation_placeholders) == ("not_done", {})
    aula.failing = {"report_sick": True}
    assert await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", child), blocking=True, return_response=True) == {"route": "aula", "after_error": True}


def _report() -> WidgetProbeReport:
    return WidgetProbeReport(widgets=())


async def test_an_administrator_probes_the_widgets_whose_report_is_in_the_diagnostics(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser
) -> None:
    entry_id = await _entry(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(entry.runtime_data.client, "read_everything", AsyncMock(return_value=[]), create=True), patch.object(
        entry.runtime_data.client, "responses", MagicMock(return_value={}), create=True
    ):
        assert (await async_get_config_entry_diagnostics(hass, entry))["widget_probe"] is None
        aula.probe = _report()
        answer = await _call(hass, "probe_widgets", {"config_entry_id": entry_id}, Context(user_id=hass_admin_user.id))
        assert (answer, aula.probe_reads) == (_report().as_dict(), ())
        reads = {"config_entry_id": entry_id, "reads": ["/api/children", "https://foraeldre.tabulex.net/api/fravaer"]}
        await _call(hass, "probe_widgets", reads, Context(user_id=hass_admin_user.id))
        assert aula.probe_reads == ("/api/children", "https://foraeldre.tabulex.net/api/fravaer")
        assert (await async_get_config_entry_diagnostics(hass, entry))["widget_probe"] == _report().as_dict()


@pytest.mark.parametrize(
    "address",
    [
        "/api/children/delete",
        "https://service.example/api/saveAbsence",
        "/api/Fravaer/Opret",
        "/api/log-out",
        "/api/sendMessage?id=1",
        "/api/?method=presence.deleteVacation",
        "https://service.example/api?action=delete&id=1",
        "/api/v1/children?op=save",
        "/Absence.aspx?cmd=Opret",
        "/api/?method=presence%2EdeleteVacation",
    ],
)
async def test_a_probe_reads_no_address_that_names_a_change_and_nothing_at_all(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser, address: str
) -> None:
    entry_id = await _entry(hass, freezer)
    aula.probe = _report()
    reads = {"config_entry_id": entry_id, "reads": ["/api/children", address]}
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "probe_widgets", reads, Context(user_id=hass_admin_user.id))
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("probe_read_changes", {"address": address})
    assert "probe_widgets" not in aula.reads


@pytest.mark.parametrize(
    "address",
    ["/api/children", "/api/posts", "/api/settings", "/api/addresses", "/api/presence/absence", "/api/?method=presence.getVacations&offset=10"],
)
def test_an_address_that_names_no_change_is_one_a_probe_reads(address: str) -> None:
    assert not family_actions.names_change(address)


def test_the_school_year_starts_in_august() -> None:
    assert school_year_start(date(2026, 12, 28)) == date(2026, 8, 1)
    assert school_year_start(date(2027, 3, 1)) == date(2026, 8, 1)
    assert school_year_start(date(2026, 8, 1)) == date(2026, 8, 1)


async def test_the_sick_days_are_kept_sixty_days_and_old_days_are_forgotten(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(at(28, 10))
    memory = FamilyMemory(hass, "entry")
    await memory.async_load()
    for day in (date(2026, 9, 1), date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)):
        memory.note_sick(CHILD.id, day)
    memory.note_sick(CHILD.id, date(2026, 12, 25))
    assert memory.sick_days(CHILD.id) == frozenset({date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)})
    memory.forget_sick(CHILD.id, date(2026, 12, 1))
    memory.tick(CHILD.id, "1", date(2026, 9, 1), True)
    memory.note_wrote(CHILD.id, 5, at(28, 9))
    memory.note_wrote(CHILD.id, 5, at(28, 10))
    await memory.async_save()

    later = FamilyMemory(hass, "entry")
    await later.async_load()
    assert later.was_sick(CHILD.id, date(2026, 12, 23)) and not later.was_sick(CHILD.id, date(2026, 9, 1))
    assert later.ticked(CHILD.id) == set()
    assert later.thread(CHILD.id) == {"id": 5, "at": at(28, 10).isoformat()}
    await later.async_remove()
    assert "aula_connect.family.entry" not in hass_storage


async def test_the_thread_written_in_is_forgotten_sixty_days_after_it_was_written_in(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(at(28, 10, month=10))
    memory = FamilyMemory(hass, "entry")
    await memory.async_load()
    memory.note_wrote(CHILD.id, 5, at(28, 10, month=10))
    await memory.async_save()
    freezer.move_to(at(27, 10))
    kept = FamilyMemory(hass, "entry")
    await kept.async_load()
    assert kept.thread(CHILD.id) == {"id": 5, "at": at(28, 10, month=10).isoformat()}
    freezer.move_to(at(28, 10))
    later = FamilyMemory(hass, "entry")
    await later.async_load()
    assert later.thread(CHILD.id) is None


async def test_a_child_seen_sick_in_the_presence_read_is_kept_in_its_record_and_its_route_read_hourly(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [
        AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.SICK),
        AulaDailyOverview(id=2, institution_profile=replace(SCHOOL, id=99), status=AulaPresenceStatus.SICK),
    ]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    memory = entry.runtime_data.memory
    assert memory.records(CHILD.id)[date(2026, 12, 28)].status == 1 and memory.records(99) == {}
    configurations = aula.reads.count("get_presence_configurations")
    coordinator = entry.runtime_data.data_coordinator
    await coordinator.async_read_everything()
    assert aula.reads.count("get_presence_configurations") == configurations
    freezer.tick(timedelta(hours=1))
    with patch.object(aula, "get_presence_configurations", AsyncMock(side_effect=ConnectionError("down"))):
        await coordinator.async_read_everything()
    assert "presence configurations" in coordinator.data.unreadable
    assert coordinator.data.sick_routes == {CHILD.id: AulaSickReportRoute.AULA}
    await coordinator.async_read_everything()
    assert coordinator.data.unreadable == frozenset()
    with patch.object(aula, "get_presence_configurations", AsyncMock(side_effect=AulaCredentialError("expired"))):
        freezer.tick(timedelta(hours=1))
        await coordinator.async_read_everything()
    assert entry.state is ConfigEntryState.LOADED and not coordinator.last_update_success


async def test_a_second_entry_of_the_same_family_counts_its_guardian_as_family(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1", recipients=[_employee("Jane Doe"), _employee(PARENT.name)])]
    await set_up(hass, freezer)
    second = MockConfigEntry(domain=DOMAIN, unique_id="other", title="Aula 2", data={**DATA, "entity_prefix": "Aula 2"}, version=2, minor_version=2)
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    answer = await _result(client, _child(hass, "child/thread/list"))
    assert answer["threads"][0]["participants"] == ["Jane Doe"]
    assert await hass.config_entries.async_unload(second.entry_id)


@pytest.mark.parametrize(
    ("option", "service", "command", "key"),
    [
        ("sick_reports", "report_sick", {"type": "aula_connect/sick/report"}, "right_missing"),
        ("sick_reports", "undo_sick", {"type": "aula_connect/sick/undo"}, "right_missing"),
        ("messages_reply", "reply_to_thread", {"type": "aula_connect/thread/reply", "thread_id": 1, "text": "Hej"}, "right_missing"),
    ],
)
async def test_a_change_the_options_do_not_allow_is_refused_by_the_action_and_the_websocket_command_alike(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    option: str, service: str, command: dict[str, Any], key: str,
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer, options=without(option))
    child = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    data = {**child, "thread_id": 1, "text": "Hej"} if service == "reply_to_thread" else child
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, service, data)
    assert refused.value.translation_key == key
    await send_keyed(client, {**command, "entry_id": _entry_id(hass), "child_id": CHILD.id})
    answer = await client.receive_json()
    assert (answer["success"], answer["error"]["code"]) == (False, "not_allowed")
    assert aula.writes == []


async def test_vacations_and_answers_to_requests_the_options_do_not_allow_are_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=NONE_ALLOWED)
    entry_id = _entry_id(hass)
    calls: list[tuple[str, dict[str, Any], str]] = [
        ("add_vacation", {"config_entry_id": entry_id, "child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-16"}, "right_missing"),
        ("delete_vacation", {"config_entry_id": entry_id, "vacation_id": 5}, "right_missing"),
        (
            "answer_vacation_request",
            {"config_entry_id": entry_id, "child_id": CHILD.id, "vacation_request_id": 1, "days": [{"date": "2027-02-15", "is_coming": False}]},
            "right_missing",
        ),
    ]
    for service, data, key in calls:
        with pytest.raises(ServiceValidationError) as refused:
            await _call(hass, service, data)
        assert refused.value.translation_key == key
    assert aula.writes == []


@pytest.mark.parametrize(
    ("route", "found"),
    [(AulaSickReportRoute.TABULEX, True), (AulaSickReportRoute.NONE, False)],
)
async def test_checking_a_sick_report_sends_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    route: AulaSickReportRoute, found: bool,
) -> None:
    aula.routes = {CHILD.id: route}
    await set_up(hass, freezer)
    child = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    answer = await hass.services.async_call(DOMAIN, "check_sick_report", targeted(hass, "check_sick_report", child), blocking=True, return_response=True)
    block = None if found else "no_route"
    assert answer == {"route": route.value, "sick_report": {"reported": False, "can_report": found, "cannot_report": block, "can_undo": False}}
    assert aula.writes == []
    await client.send_json_auto_id({"type": "aula_connect/sick/check", "entry_id": _entry_id(hass), "child_id": CHILD.id})
    assert (await client.receive_json())["result"] == answer


async def test_checking_a_sick_report_takes_the_right_to_report_sick(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer, options=NONE_ALLOWED)
    child = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(DOMAIN, "check_sick_report", targeted(hass, "check_sick_report", child), blocking=True, return_response=True)
    assert refused.value.translation_key == "right_missing"
    assert (await _error(client, _child(hass, "sick/check")))["code"] == "not_allowed"


async def test_the_diagnostics_tell_what_reporting_each_child_sick_would_do_as_yes_and_no(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.routes = {CHILD.id: AulaSickReportRoute.TABULEX}
    entry_id = await _entry(hass, freezer)
    entry = hass.config_entries.async_get_entry(entry_id)
    assert entry is not None
    with patch.object(entry.runtime_data.client, "read_everything", AsyncMock(return_value=[]), create=True), patch.object(
        entry.runtime_data.client, "responses", MagicMock(return_value={}), create=True
    ):
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert diagnostics["sick_report_checks"] == [{"route": "tabulex", "reported": False, "can_report": True, "cannot_report": None, "can_undo": False}]
        aula.error = TabulexError("Tabulex answered HTTP 500 for the children")
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert diagnostics["sick_report_checks"] == [{"error": "sick_report_unprepared"}]


async def test_the_news_feed_s_newest_posts_say_which_are_unread_to_the_guardian(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    file = AulaPostAttachment("seddel.pdf", "https://files.example.org/seddel.pdf", None, False)
    aula.posts = AulaPosts(
        [
            AulaPost(2, "Juleklip", "<p>Fredag</p>", at(27, 8), None, None, None, True, date(2026, 12, 27), date(2026, 12, 28), "Kontoret", "School", ["3A"], [file], 1),
            AulaPost(1, "Kor", "<p>Kom og syng</p>", at(20, 8), None, None, None, False, None, None, None, None, [], [], 0, [CHILD.id, 13]),
        ],
        at(25, 8),
        False,
    )
    aula.notifications = [post_note(2)]
    await set_up(hass, freezer)
    answer = await _shown(client, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert "last_seen" not in answer
    assert [(post["id"], post["unread"], post["important"], post["important_start"], post["important_end"]) for post in answer["posts"]] == [
        (2, True, True, "2026-12-27", "2026-12-29"),
        (1, False, False, None, None),
    ]
    assert answer["posts"][0]["attachments"] == [{"name": "seddel.pdf", "url": "https://files.example.org/seddel.pdf", "thumbnail": None, "media": False, "format": "pdf", "file": ANY, "preview": None}]
    assert (answer["posts"][0]["author"], answer["posts"][0]["groups"], answer["posts"][0]["comment_count"]) == ("Kontoret", ["3A"], 1)
    assert answer["posts"][0]["institution_name"] == "School"
    aula.posts = AulaPosts(aula.posts.posts[1:], None, False)
    answer = await _shown(client, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert [post["unread"] for post in answer["posts"]] == [False]
    assert [post["child_ids"] for post in answer["posts"]] == [[CHILD.id, 13]]
    assert aula.writes == []


def post_note(post_id: int, notification_id: str | None = None) -> AulaPostNotification:
    return AulaPostNotification(
        notification_area=NotificationArea.POSTS,
        notification_event_type=NotificationEventType.POST_SHARED_WITH_ME,
        notification_id=notification_id or f"PostSharedWithMe:{post_id}",
        notification_type=NotificationType.BADGE,
        expires=at(31, 8),
        triggered=at(27, 8),
        institution_code="S1",
        institution_profile_id=21,
        title="",
        post_id=post_id,
    )


async def test_a_post_marked_seen_has_its_notifications_deleted_in_aula_once_and_is_unread_no_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = AulaPosts([AulaPost(2, "Juleklip", "", at(27, 8), None, None, None, False, None, None, None, None, [], [], 0)], None, False)
    aula.notifications = [post_note(2), post_note(2, "PostSharedWithMe:2:again"), post_note(3)]
    await set_up(hass, freezer)
    seen = await _result(client, {"type": "aula_connect/post/mark_seen", "entry_id": _entry_id(hass), "post_id": 2})
    assert seen == {"after_error": False, "notifications_deleted": 2}
    assert aula.writes == [("delete_notifications", (["PostSharedWithMe:2", "PostSharedWithMe:2:again"],))]
    await hass.async_block_till_done()
    answer = await _shown(client, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert [post["unread"] for post in answer["posts"]] == [False]
    again = await hass.services.async_call(
        DOMAIN, "mark_post_seen", targeted(hass, "mark_post_seen", {"config_entry_id": _entry_id(hass), "post_id": 2}), blocking=True, return_response=True
    )
    assert again == {"after_error": False, "notifications_deleted": 0}
    assert len(aula.writes) == 1


async def test_marking_a_post_seen_is_refused_where_the_options_do_not_allow_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [post_note(2)]
    await set_up(hass, freezer, options=NONE_ALLOWED)
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "mark_post_seen", {"config_entry_id": _entry_id(hass), "post_id": 2})
    assert refused.value.translation_key == "right_missing"
    await send_keyed(client, {"type": "aula_connect/post/mark_seen", "entry_id": _entry_id(hass), "post_id": 2})
    answer = await client.receive_json()
    assert (answer["success"], answer["error"]["code"]) == (False, "not_allowed")
    assert aula.writes == []


def album_note(album_id: int, media_id: int, notification_type: NotificationType = NotificationType.BADGE) -> AulaNewMediaNotification:
    return AulaNewMediaNotification(
        notification_area=NotificationArea.ALBUM,
        notification_event_type=NotificationEventType.NEW_MEDIA_IN_ALBUM,
        notification_id=f"NewMedia:{media_id}",
        notification_type=notification_type,
        expires=at(31, 8),
        triggered=at(27, 8),
        album_id=album_id,
        institution_code="S1",
        institution_profile_id=21,
        media_id=media_id,
    )


class AtHome:
    """Equal to an address of a picture at Home Assistant, signed for whoever it is given to."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and re.fullmatch(r"/api/aula_connect/picture/\w+/[0-9a-f]{32}\?authSig=[\w.-]+", other) is not None


AT_HOME = AtHome()

TRIP = AulaAlbum(7, "Udflugt", "Turen til skoven", at(24, 9), "Karen Lund", ["https://media.example/7.jpg"])


async def test_the_gallery_s_newest_albums_say_how_many_of_their_pictures_are_unseen(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP, AulaAlbum(8, "Juleklip", "", None, None, [])]
    aula.notifications = [album_note(7, 71), album_note(7, 72), album_note(9, 91), post_note(2)]
    await set_up(hass, freezer)
    answer = await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)})
    assert answer["albums"] == [
        {
            "id": 7,
            "title": "Udflugt",
            "description": "Turen til skoven",
            "time": at(24, 9).isoformat(),
            "creator": {"name": "Karen Lund", "role": None},
            "creator_picture": None,
            "thumbnails": [AT_HOME],
            "unseen_count": 2,
        },
        {"id": 8, "title": "Juleklip", "description": "", "time": None, "creator": None, "creator_picture": None, "thumbnails": [], "unseen_count": 0},
    ]
    assert aula.writes == []


async def test_an_album_s_pictures_are_read_twelve_at_a_time_as_aula_s_web_app_shows_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    """Aula took seconds to answer a page of 60; its web app reads an album 12 at a time."""
    media = [AulaMedia(media_id, False, None, None, None, None, None, None, []) for media_id in range(1, 31)]
    aula.album_media = {7: AulaAlbumMedia(TRIP, media, 30)}
    await set_up(hass, freezer)
    first = await _result(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 7})
    after = await _result(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 7, "page": 1})
    last = await _result(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 7, "page": 2})
    assert [len(first["media"]), first["media_count"], first["more"], len(after["media"]), after["more"]] == [12, 30, True, 12, True]
    assert [each["id"] for each in after["media"]] == list(range(13, 25))
    assert ([each["id"] for each in last["media"]], last["more"]) == (list(range(25, 31)), False)
    for wrong in (-1, "1", True, None):
        assert (await _error(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 7, "page": wrong}))["code"] == "invalid_format"


async def test_an_album_s_pictures_say_which_are_unseen_and_which_of_the_entry_s_children_are_tagged(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    picture = AulaMedia(71, False, None, None, at(24, 9), "https://media.example/71/m.jpg", "https://media.example/71/l.jpg", "https://media.example/71.jpg", [CHILD.id, 99], "Karen Lund", "employee", ["Alma Example", "Bo Sample"])
    video = AulaMedia(72, True, "Sang", "Hele klassen", None, None, None, None, [], "Mor til Bo", "guardian")
    own = AulaMedia(73, False, None, None, None, None, None, None, [], PARENT.name, "guardian")
    earlier = [AulaMedia(media_id, False, None, None, None, None, None, None, []) for media_id in range(1, 61)]
    aula.album_media = {7: AulaAlbumMedia(TRIP, [*earlier, picture, video, own], 140)}
    aula.notifications = [album_note(7, 71)]
    await set_up(hass, freezer)
    answer = await _result(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 7, "page": 5})
    assert (answer["album"]["title"], answer["album"]["unseen_count"], answer["media_count"], answer["more"]) == ("Udflugt", 1, 140, True)
    assert answer["media"][2]["by"] == PARENT.name
    assert answer["media"][:2] == [
        {
            "id": 71,
            "video": False,
            "title": None,
            "description": None,
            "time": at(24, 9).isoformat(),
            "thumbnail": AT_HOME,
            "large": AT_HOME,
            "url": AT_HOME,
            "file": AT_HOME,
            "child_ids": [CHILD.id],
            "unseen": True,
            "by": "Karen Lund",
            "tagged": ["Alma Example", "Bo Sample"],
        },
        {
            "id": 72,
            "video": True,
            "title": "Sang",
            "description": "Hele klassen",
            "time": None,
            "thumbnail": None,
            "large": None,
            "url": None,
            "file": None,
            "child_ids": [],
            "unseen": False,
            "by": "Mor til Bo",
            "tagged": [],
        },
    ]
    gone = await _result(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 9})
    assert gone == {"album": None, "media_count": 0, "more": False, "media": []}


async def test_an_album_marked_seen_has_the_badges_of_its_unseen_pictures_deleted_in_aula_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71), album_note(7, 72), album_note(7, 72, NotificationType.ALERT), album_note(8, 81)]
    await set_up(hass, freezer)
    seen = await _result(client, {"type": "aula_connect/album/mark_seen", "entry_id": _entry_id(hass), "album_id": 7})
    assert seen == {"after_error": False, "notifications_deleted": 2}
    assert aula.writes == [("mark_media_shown", ([71, 72],))]
    assert "get_album_media" not in aula.reads
    await hass.async_block_till_done()
    answer = await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)})
    assert [album["unseen_count"] for album in answer["albums"]] == [0]
    again = await _result(client, {"type": "aula_connect/album/mark_seen", "entry_id": _entry_id(hass), "album_id": 7})
    assert again == {"after_error": False, "notifications_deleted": 0}
    assert len(aula.writes) == 1


def tagged_note(media_id: int) -> AulaTaggedInMediaNotification:
    return AulaTaggedInMediaNotification(
        notification_area=NotificationArea.ALBUM,
        notification_event_type=NotificationEventType.TAGGED_IN_MEDIA,
        notification_id=f"TaggedInMedia:1-{media_id}",
        notification_type=NotificationType.BADGE,
        triggered=at(27, 8),
        institution_profile_id=21,
    )


async def test_an_album_marked_seen_reads_its_pictures_to_find_those_the_guardian_is_tagged_in(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    """A notification of a picture the guardian is tagged in names no album."""
    pictures = [AulaMedia(media_id, False, None, None, None, None, None, None, []) for media_id in range(1, 62)]
    aula.album_media = {7: AulaAlbumMedia(TRIP, pictures, 61)}
    aula.notifications = [tagged_note(61), tagged_note(99)]
    await set_up(hass, freezer)
    seen = await _result(client, {"type": "aula_connect/album/mark_seen", "entry_id": _entry_id(hass), "album_id": 7})
    assert seen == {"after_error": False, "notifications_deleted": 1}
    assert aula.writes == [("mark_media_shown", ([61],))]
    assert aula.reads.count("get_album_media") == 2


async def test_marking_an_album_seen_is_refused_where_the_options_do_not_allow_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71)]
    await set_up(hass, freezer, options=NONE_ALLOWED)
    await send_keyed(client, {"type": "aula_connect/album/mark_seen", "entry_id": _entry_id(hass), "album_id": 7})
    answer = await client.receive_json()
    assert (answer["success"], answer["error"]["code"]) == (False, "not_allowed")
    assert aula.writes == []


def _person(name: str, role: str, profile: int) -> AulaThreadRecipient:
    return AulaThreadRecipient(name, name, "", role, profile)


def _listed(thread_id: int, time: datetime, text: str | None, read: bool, **fields: Any) -> dict[str, Any]:
    return {
        "id": thread_id,
        "subject": f"Tråd {thread_id}",
        "time": time.isoformat(),
        "text": text,
        "read": read,
        "sensitive": False,
        "child_ids": [CHILD.id],
        "started_by": "Karen Lund",
        "can_reply": True,
        "participants": [],
        **fields,
    }


def thread_of(thread_id: int, **fields: Any) -> AulaMessageThread:
    values: dict[str, Any] = {
        "extra_recipients_count": 0,
        "id": thread_id,
        "institution_code": "S1",
        "is_archived": False,
        "is_thread_or_subscription_deleted": False,
        "marked": False,
        "muted": False,
        "read": False,
        "recipients": [],
        "regarding_children": [AulaThreadRegardingChild("Alma", CHILD.profile_id, "AE")],
        "sensitive": False,
        "started_datetime": at(20, 8),
        "subject": f"Tråd {thread_id}",
        "creator": _person("Karen Lund", "employee", 31),
        "latest_message": AulaMessagePreview(f"m{thread_id}", at(27, 8), AulaMessageText("<p>Hej</p>")),
    }
    values.update(fields)
    return AulaMessageThread(**values)


async def test_the_threads_are_listed_in_aula_s_order_a_sensitive_one_without_its_text(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [
        thread_of(3, sensitive=True, latest_message=AulaMessagePreview("m3", at(28, 8), AulaMessageText("<p>Fortroligt</p>"))),
        thread_of(1, read=True, latest_message=None, regarding_children=[AulaThreadRegardingChild("Bo", 999, "BO")]),
        thread_of(2, creator=_person("Mor til Bo", "guardian", 77)),
    ]
    await set_up(hass, freezer)
    answer = await _shown(client, {"type": "aula_connect/thread/subscribe", "entry_id": _entry_id(hass)})
    assert answer["threads"] == [
        {**_listed(3, at(28, 8), None, False, sensitive=True)},
        {**_listed(1, at(20, 8), None, True, child_ids=[])},
        {**_listed(2, at(27, 8), "<p>Hej</p>", False, started_by="Mor til Bo")},
    ]
    assert aula.writes == []


async def test_a_thread_is_about_the_children_aula_names_of_the_login_and_every_one_only_where_it_names_none(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    sibling = replace(CHILD, id=12, profile_id=102, name="Bo Example", first_name="Bo")
    aula.parent = replace(PARENT, children=[CHILD, sibling])
    aula.message_threads = [
        thread_of(1, regarding_children=[AulaThreadRegardingChild("Bo", 102, "BO")]),
        thread_of(2, regarding_children=[]),
        thread_of(3, regarding_children=[AulaThreadRegardingChild("Ida", 999, "ID")]),
    ]
    await set_up(hass, freezer)
    answer = await _shown(client, {"type": "aula_connect/thread/subscribe", "entry_id": _entry_id(hass)})
    assert [(thread["id"], thread["child_ids"]) for thread in answer["threads"]] == [(1, [12]), (2, [CHILD.id, 12]), (3, [])]


async def test_a_thread_s_messages_name_whoever_wrote_and_say_which_the_guardian_wrote(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2, last_read_message_id="m1"), thread_of(3, read=True, last_read_message_id="m9")]
    aula.thread_messages = {
        2: [
            AulaMessage("m3", AulaMessageType.MESSAGE, at(27, 9), sender=_person("Pat Example", "guardian", 21), text=AulaMessageText("<p>Tak</p>")),
            AulaMessage("m2", AulaMessageType.MESSAGE, at(27, 8), sender=_person("Mor til Bo", "guardian", 77), text=AulaMessageText("<p>Også os</p>")),
            AulaMessage("m1", AulaMessageType.MESSAGE, at(26, 8), sender=_person("Karen Lund", "employee", 31), text=None),
            AulaMessage("m0", AulaMessageType.RECIPIENTS_ADDED, at(25, 8)),
        ]
    }
    await set_up(hass, freezer)
    answer = await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 2})
    assert answer["thread"] == {"id": 2, "subject": "Tråd 2", "read": False, "last_read": "m1", "child_ids": [CHILD.id]}
    assert [(message["id"], message["html"], message["from"]) for message in answer["messages"]] == [
        ("m3", "<p>Tak</p>", {"name": "Pat Example", "role": "guardian", "own": True, "picture": None}),
        ("m2", "<p>Også os</p>", {"name": "Mor til Bo", "role": "guardian", "own": False, "picture": None}),
        ("m1", "", {"name": "Karen Lund", "role": "employee", "own": False, "picture": None}),
        ("m0", "", {"name": None, "role": "", "own": False, "picture": None}),
    ]
    assert [message["attachments"] for message in answer["messages"]] == [[], [], [], []]
    assert [message["kind"] for message in answer["messages"]] == ["message", "message", "message", "recipients_added"]
    read = await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 3})
    assert (read["thread"]["read"], read["thread"]["last_read"]) == (True, None)
    assert aula.writes == []


async def test_messages_carry_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2, last_read_message_id="m1"), thread_of(3, read=True), thread_of(4)]
    written = [AulaMessage(f"m{index}", AulaMessageType.MESSAGE, at(20 + index, 8)) for index in range(3, -1, -1)]
    aula.thread_messages = {2: written, 3: written, 4: written}
    await set_up(hass, freezer)

    async def unread(thread_id: int) -> list[tuple[str, bool]]:
        answer = await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": thread_id})
        return [(message["id"], message["unread"]) for message in answer["messages"]]

    assert await unread(2) == [("m3", True), ("m2", True), ("m1", False), ("m0", False)]
    assert await unread(3) == [("m3", False), ("m2", False), ("m1", False), ("m0", False)]
    assert await unread(4) == [("m3", True), ("m2", True), ("m1", True), ("m0", True)]
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options=without("unread"))
    await hass.async_block_till_done()
    assert await unread(2) == [("m3", False), ("m2", False), ("m1", False), ("m0", False)]


async def test_child_ids_are_never_empty_for_all(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = AulaPosts(
        [
            AulaPost(2, "Juleklip", "", at(27, 8), None, None, None, False, None, None, None, None, [], [], 0),
            AulaPost(1, "Kor", "", at(20, 8), None, None, None, False, None, None, None, None, [], [], 0, [CHILD.id]),
        ],
        None,
        False,
    )
    aula.message_threads = [thread_of(2, regarding_children=[]), thread_of(3)]
    await set_up(hass, freezer)
    posts = await _shown(client, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert [post["child_ids"] for post in posts["posts"]] == [[CHILD.id], [CHILD.id]]
    threads = await _shown(client, {"type": "aula_connect/thread/subscribe", "entry_id": _entry_id(hass)})
    assert [thread["child_ids"] for thread in threads["threads"]] == [[CHILD.id], [CHILD.id]]
    opened = await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 2})
    assert opened["thread"]["child_ids"] == [CHILD.id]


async def test_a_message_tells_what_is_attached_and_where_it_opens(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    attached = [
        AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, "https://files.example/brev"),
        AulaMessageAttachment("Tur.jpg", AulaAttachmentKind.MEDIA, "https://files.example/tur", "https://files.example/small"),
        AulaMessageAttachment("Referat", AulaAttachmentKind.DOCUMENT, None),
    ]
    aula.message_threads = [thread_of(2)]
    aula.thread_messages = {2: [AulaMessage("m1", AulaMessageType.MESSAGE, at(26, 8), sender=_person("Karen Lund", "employee", 31), attachments=attached)]}
    await set_up(hass, freezer)
    answer = await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 2})
    assert answer["messages"][0]["attachments"] == [
        {"name": "Brev.pdf", "kind": "file", "url": "https://files.example/brev", "thumbnail": None, "format": "pdf", "file": ANY, "preview": None},
        {"name": "Tur.jpg", "kind": "media", "url": "https://files.example/tur", "thumbnail": "https://files.example/small", "format": "picture", "file": ANY, "preview": ANY},
        {"name": "Referat", "kind": "document", "url": None, "thumbnail": None, "format": "file", "file": None, "preview": None},
    ]
    assert answer["messages"][0]["kind"] == "message"


async def test_a_message_or_attachment_of_a_kind_aula_adds_later_is_told_as_unknown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    unknown: dict[str, Any] = {"name": "Scan", "kind": "scan", "url": "https://files.example/scan"}
    aula.message_threads = [thread_of(2)]
    aula.thread_messages = {2: [AulaMessage("m1", AulaUnknown("messaging.getMessagesForThread messageType", "Forwarded"), at(26, 8), attachments=[AulaMessageAttachment(**unknown)])]}
    await set_up(hass, freezer)
    [message] = (await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 2}))["messages"]
    assert (message["kind"], [attachment["kind"] for attachment in message["attachments"]]) == ("unknown", ["unknown"])


async def test_a_thread_further_back_than_the_newest_is_read_by_its_id(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.older_threads = [thread_of(7), thread_of(8, sensitive=True)]
    aula.thread_messages = {7: [AulaMessage("m7", AulaMessageType.MESSAGE, at(20, 8), text=AulaMessageText("<p>Før</p>"))]}
    await set_up(hass, freezer)
    answer = await _result(client, {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 7})
    assert answer["thread"]["id"] == 7
    assert [message["html"] for message in answer["messages"]] == ["<p>Før</p>"]
    for thread_id, code in ((8, "not_supported"), (9, "not_found")):
        await client.send_json_auto_id({"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": thread_id})
        assert (await client.receive_json())["error"]["code"] == code
    assert aula.reads.count("get_messages") == 1
    assert aula.writes == []


@pytest.mark.transcript("thread pages")
async def test_an_older_page_of_threads_is_read_from_aula_when_asked_in_the_shape_the_newest_are_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.older_per_page = 2
    aula.older_threads = [
        thread_of(6, read=True, sensitive=True, latest_message=AulaMessagePreview("m6", at(12, 8), AulaMessageText("<p>Fortroligt</p>"))),
        thread_of(5, latest_message=AulaMessagePreview("m5", at(10, 8), AulaMessageText("<p>Før</p>"))),
        thread_of(7, latest_message=None, regarding_children=[]),
    ]
    await set_up(hass, freezer)
    newest = await _shown(client, {"type": "aula_connect/thread/subscribe", "entry_id": _entry_id(hass)})
    reads = aula.reads.count("get_message_thread_page")
    page = {"type": "aula_connect/thread/list", "entry_id": _entry_id(hass)}
    assert await _result(client, {**page, "page": 0}) == newest
    first = await _result(client, {**page, "page": 1})
    assert first == {
        "threads": [_listed(6, at(12, 8), None, True, sensitive=True), _listed(5, at(10, 8), "<p>Før</p>", False)],
        "more": True,
    }
    assert newest["more"] is True and set(first["threads"][0]) == set(newest["threads"][0])
    last = await _result(client, {**page, "page": 2})
    assert ([thread["id"] for thread in last["threads"]], last["more"]) == ([7], False)
    assert await _result(client, {**page, "page": 1}) == first
    assert aula.reads.count("get_message_thread_page") == reads + 4
    assert [thread.id for thread in hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.data.message_threads] == [2]
    assert aula.writes == []


async def test_the_newest_threads_say_when_aula_has_none_further_back(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    await set_up(hass, freezer)
    newest = await _shown(client, {"type": "aula_connect/thread/subscribe", "entry_id": _entry_id(hass)})
    assert ([thread["id"] for thread in newest["threads"]], newest["more"]) == ([2], False)


async def test_an_older_page_of_threads_is_read_only_for_who_may_read_the_messages_and_never_tried_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.older_threads = [thread_of(5)]
    await set_up(hass, freezer, options={"shared_rights": ["messages_read"]})
    page = {"type": "aula_connect/thread/list", "entry_id": _entry_id(hass), "page": 1}
    assert [thread["read"] for thread in (await _result(client, page))["threads"]] == [True]
    for wrong in (-1, "1", True):
        assert (await _error(client, {**page, "page": wrong}))["code"] == "invalid_format"
    assert (await _error(client, {**page, "entry_id": "gone"}))["code"] == "not_found"
    reads = aula.reads.count("get_message_thread_page")
    aula.error = ConnectionError("down")
    assert (await _error(client, page))["code"] == "home_assistant_error"
    assert aula.reads.count("get_message_thread_page") == reads + 1
    aula.error = None
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": ["news_read"]})
    await hass.async_block_till_done()
    assert (await _error(client, page))["code"] == "not_allowed"
    assert aula.writes == []


async def test_a_thread_is_marked_read_once_and_a_sensitive_or_unknown_one_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2), thread_of(4), thread_of(3, sensitive=True)]
    aula.thread_messages = {2: [AulaMessage("m2", AulaMessageType.MESSAGE, at(27, 8))]}
    await set_up(hass, freezer)
    marked = await _result(client, {"type": "aula_connect/thread/mark_read", "entry_id": _entry_id(hass), "thread_id": 2})
    assert marked == {"after_error": False, "changed": True}
    nothing = await _result(client, {"type": "aula_connect/thread/mark_read", "entry_id": _entry_id(hass), "thread_id": 4})
    assert nothing == {"after_error": False, "changed": False}
    assert aula.writes == [("mark_thread_read", (2,)), ("mark_thread_read", (4,))]
    for thread_id, code in ((3, "not_supported"), (9, "not_found")):
        await client.send_json_auto_id({"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": thread_id})
        answer = await client.receive_json()
        assert (answer["success"], answer["error"]["code"]) == (False, code)
    assert aula.reads.count("get_messages") == 0


async def test_a_thread_is_marked_unread_once_by_its_subscription_and_a_sensitive_or_unknown_one_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2, read=True, subscription_id=20), thread_of(4, read=True), thread_of(3, sensitive=True)]
    await set_up(hass, freezer)
    unread = {"type": "aula_connect/thread/mark_unread", "entry_id": _entry_id(hass)}
    reads = len(aula.reads)
    assert await _result(client, {**unread, "thread_id": 2}) == {"after_error": False, "changed": True}
    assert await _result(client, {**unread, "thread_id": 4}) == {"after_error": False, "changed": False}
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.writes == [("mark_thread_unread", (2,)), ("mark_thread_unread", (4,))]
    assert {"get_message_thread_page", "get_notifications"} <= set(aula.reads[reads:])
    for thread_id, code in ((3, "not_supported"), (9, "not_found")):
        assert (await _error(client, {**unread, "thread_id": thread_id}))["code"] == code
    assert len(aula.writes) == 2


async def test_a_reply_goes_to_everyone_in_a_thread_once_a_sensitive_one_left_as_aula_has_it_and_never_in_a_closed_one(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [
        thread_of(2, regarding_children=[]),
        thread_of(3, sensitive=True),
        thread_of(4, is_thread_or_subscription_deleted=True),
    ]
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "text": "Tak for info"}
    assert await _result(client, {**reply, "thread_id": 2}) == {"after_error": False, "read": True}
    assert aula.writes == [("reply", (2, "Tak for info")), ("mark_read_to", (2, "r1"))]
    assert await _result(client, {**reply, "thread_id": 3}) == {"after_error": False, "read": False}
    assert aula.writes[2:] == [("reply", (3, "Tak for info"))]
    for thread_id in (4, 9):
        assert (await _error(client, {**reply, "thread_id": thread_id}))["code"] == "not_found"
    assert len(aula.writes) == 3


async def test_a_thread_further_back_than_the_newest_is_marked_read_and_replied_in_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.older_threads = [thread_of(7), thread_of(8, sensitive=True)]
    aula.thread_messages = {7: [AulaMessage("m7", AulaMessageType.MESSAGE, at(20, 8))]}
    await set_up(hass, freezer)
    read = {"type": "aula_connect/thread/mark_read", "entry_id": _entry_id(hass)}
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "text": "Tak"}
    assert await _result(client, {**read, "thread_id": 7}) == {"after_error": False, "changed": True}
    assert await _result(client, {**reply, "thread_id": 7}) == {"after_error": False, "read": True}
    assert aula.writes == [("mark_thread_read", (7,)), ("reply", (7, "Tak")), ("mark_read_to", (7, "r1"))]
    for thread_id, code in ((8, "not_supported"), (9, "not_found")):
        assert (await _error(client, {**read, "thread_id": thread_id}))["code"] == code
    assert (await _error(client, {**reply, "thread_id": 9}))["code"] == "not_found"
    assert await _result(client, {**reply, "thread_id": 8}) == {"after_error": False, "read": False}
    assert aula.writes[3:] == [("reply", (8, "Tak"))]


async def test_a_thread_further_back_than_aula_is_searched_is_found_by_the_page_it_was_listed_on_and_the_pages_beside_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.older_per_page = 1
    aula.older_threads = [*(thread_of(100 + index) for index in range(12)), thread_of(7, subscription_id=70), thread_of(8, sensitive=True)]
    aula.thread_messages = {7: [AulaMessage("m7", AulaMessageType.MESSAGE, at(20, 8))]}
    await set_up(hass, freezer)
    opened = {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 7}
    assert (await _error(client, opened))["code"] == "not_found"
    for listed_on, pages in ((13, [13]), (12, [12, 11, 13]), (14, [14, 13])):
        aula.pages.clear()
        assert (await _result(client, {**opened, "page": listed_on}))["thread"]["id"] == 7
        assert aula.pages == pages
    for thread_id, listed_on, pages, code in ((7, 1, [1, 2, *range(10)], "not_found"), (99, 14, [14, 13, *range(10)], "not_found"), (8, 14, [14], "not_supported")):
        aula.pages.clear()
        assert (await _error(client, {**opened, "thread_id": thread_id, "page": listed_on}))["code"] == code
        assert aula.pages == pages
    aula.pages.clear()
    assert (await _result(client, {**opened, "thread_id": 2, "page": 13}))["thread"]["id"] == 2
    assert aula.pages == []
    page = {"entry_id": _entry_id(hass), "thread_id": 7, "page": 13}
    assert await _result(client, {**page, "type": "aula_connect/thread/mark_read"}) == {"after_error": False, "changed": True}
    assert await _result(client, {**page, "type": "aula_connect/thread/mark_unread"}) == {"after_error": False, "changed": True}
    assert await _result(client, {**page, "type": "aula_connect/thread/reply", "text": "Tak"}) == {"after_error": False, "read": True}
    assert aula.writes == [("mark_thread_read", (7,)), ("mark_thread_unread", (7,)), ("reply", (7, "Tak")), ("mark_read_to", (7, "r1"))]
    for command in ({"type": "aula_connect/thread/get"}, {"type": "aula_connect/thread/mark_read"}, {"type": "aula_connect/thread/mark_unread"}, {"type": "aula_connect/thread/reply", "text": "Tak"}):
        for wrong in (-1, "13", True):
            assert (await _error(client, {**page, **command, "page": wrong}))["code"] == "invalid_format"
    assert len(aula.writes) == 4


async def test_a_reply_about_a_child_in_a_thread_further_back_than_aula_is_searched_is_found_by_its_page(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.older_per_page = 1
    other = [AulaThreadRegardingChild("Bo", 999, "BO")]
    aula.older_threads = [*(thread_of(100 + index) for index in range(12)), thread_of(7), thread_of(8, regarding_children=other)]
    await set_up(hass, freezer)
    reply = _child(hass, "thread/reply", thread_id=8, text="Tak", page=14)
    assert (await _error(client, reply))["code"] == "not_found"
    assert (await _error(client, {**reply, "thread_id": 99}))["code"] == "not_found"
    assert aula.writes == []
    assert await _result(client, {**reply, "thread_id": 7, "page": 13}) == {"after_error": False, "read": True}
    assert aula.writes == [("reply", (7, "Tak")), ("mark_read_to", (7, "r1"))]
    assert (await _result(client, _child(hass, "child/thread/list")))["remembered"]["thread_id"] == 7


def _message_note(thread_id: int, notification_id: str) -> AulaMessageNotification:
    return AulaMessageNotification(
        notification_area=NotificationArea.MESSAGES,
        notification_event_type=NotificationEventType.NEW_MESSAGE_PRIVATE_INBOX,
        notification_id=notification_id,
        notification_type=NotificationType.BADGE,
        expires=at(31, 8),
        triggered=at(27, 8),
        folder_id=None,
        institution_code="S1",
        institution_profile_id=21,
        message_text="",
        related_institution="",
        sender_name="",
        thread_id=thread_id,
    )


async def test_a_thread_replied_in_is_marked_read_to_the_reply_and_its_notifications_deleted(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.notifications = [_message_note(2, "m:2"), _message_note(5, "m:5"), post_note(2)]
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 2, "text": "Tak"}
    assert await _result(client, reply) == {"after_error": False, "read": True}
    assert aula.writes == [("reply", (2, "Tak")), ("mark_read_to", (2, "r1")), ("delete_notifications", (["m:2"],))]
    aula.writes.clear()
    aula.reply_id = None
    assert await _result(client, reply) == {"after_error": False, "read": False}
    assert aula.writes == [("reply", (2, "Tak"))]


async def test_a_reply_that_has_gone_is_told_sent_where_marking_its_thread_read_fails(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, caplog: pytest.LogCaptureFixture
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.read_error = ConnectionError("POST https://www.aula.dk/api/?method=messaging.setLastReadMessage&access_token=secret-token: refused")
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 2, "text": "Tak"}
    assert await _result(client, reply) == {"after_error": False, "read": False}
    assert aula.writes == [("reply", (2, "Tak")), ("mark_read_to", (2, "r1"))]
    assert "could not be marked read" in caplog.text
    assert "secret-token" not in caplog.text


async def test_a_reply_to_everyone_is_refused_where_the_options_do_not_allow_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    await set_up(hass, freezer, options=NONE_ALLOWED)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 2, "text": "Hej"}
    assert (await _error(client, reply))["code"] == "not_allowed"
    assert aula.writes == []


async def test_messages_are_neither_read_nor_marked_where_the_options_do_not_allow_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(2)]
    await set_up(hass, freezer, options=NONE_ALLOWED)
    for message in (
        {"type": "aula_connect/thread/subscribe"},
        {"type": "aula_connect/thread/get", "thread_id": 2},
        {"type": "aula_connect/thread/mark_read", "thread_id": 2},
        {"type": "aula_connect/thread/mark_unread", "thread_id": 2},
    ):
        await send_keyed(client, {**message, "entry_id": _entry_id(hass)})
        answer = await client.receive_json()
        assert (answer["success"], answer["error"]["code"]) == (False, "not_allowed")
    assert aula.writes == []


async def test_the_closed_days_and_the_hours_of_the_child_s_institution_are_read_for_a_period(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.closed_days = [
        AulaClosedDay("S1", "Juleferie", date(2026, 12, 30), date(2027, 1, 1)),
        AulaClosedDay("OTHER", "Andet", date(2026, 12, 21), date(2026, 12, 21)),
    ]
    aula.opening_days = [
        AulaOpeningDay("S1", date(2026, 12, 28), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17)),
        AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17)),
        AulaOpeningDay("S1", date(2026, 12, 29), AulaOpeningHoursType.CLOSED_DAY, None, None),
        AulaOpeningDay("OTHER", date(2026, 12, 28), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(7), time(16)),
    ]
    await set_up(hass, freezer)
    answer = await _result(client, _child(hass, "opening_hours/get", start="2026-12-28", end="2027-01-03"))
    assert answer == {
        "closed_days": [{"name": "Juleferie", "start": "2026-12-30", "end": "2027-01-02"}],
        "days": [
            {"date": "2026-12-28", "institution": {"open": True, "hours": {"open": "06:30", "close": "17:00", "kind": "general"}, "closure": None}},
            {"date": "2026-12-29", "institution": {"open": False, "hours": None, "closure": {"reason": "closed_day", "name": None, "start": None, "end": None}}},
            *(
                {"date": day, "institution": {"open": False, "hours": None, "closure": {"reason": "closed_period", "name": "Juleferie", "start": "2026-12-30", "end": "2027-01-02"}}}
                for day in ("2026-12-30", "2026-12-31", "2027-01-01")
            ),
            {"date": "2027-01-02", "institution": {"open": None, "hours": None, "closure": None}},
        ],
    }
    for start, end in (("2027-01-03", "2026-12-28"), ("2026-12-28", "2026-12-28"), ("2026-12-28", "2027-03-31")):
        assert (await _error(client, _child(hass, "opening_hours/get", start=start, end=end)))["code"] == "invalid_format"


def contact_of(contact_id: int, name: str) -> AulaContact:
    """A child of a contact list, with a guardian who lets Aula show how to reach them."""
    return AulaContact(
        id=contact_id,
        name=name,
        first_name=name.split()[0],
        role="child",
        address=None,
        home_phone=None,
        mobile_phone=None,
        work_phone=None,
        email=None,
        children=[],
        guardians=[AulaContactGuardian(41, "Sam Sample", "Sam", "Far", "Skolevej 1, 1234 Byen", None, "12 34 56 78", None, None)],
    )


async def test_the_contact_lists_are_neither_listed_nor_read_where_the_options_do_not_allow_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer, options=without("contacts"))
    for message in ({"type": "aula_connect/contact_group/subscribe"}, {"type": "aula_connect/contact_group/get", "contact_group_id": 61}):
        assert (await _error(client, {**message, "entry_id": _entry_id(hass)}))["code"] == "not_allowed"
    assert "get_groups" not in aula.reads and "get_contacts" not in aula.reads


async def test_a_group_s_children_are_read_on_asking_with_their_guardians_the_household_s_own_marked(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.groups = {CHILD.id: [AulaGroup(61, "3.B", "S1", True), AulaGroup(62, "SFO", "S1", False)]}
    aula.contacts = {61: [contact_of(52, "Ida Sample"), contact_of(CHILD.id, CHILD.name)]}
    await set_up(hass, freezer)
    groups = await _shown(client, {"type": "aula_connect/contact_group/subscribe", "entry_id": _entry_id(hass)})
    assert groups == {
        "contact_groups": [
            {"id": 61, "name": "3.B", "default": True, "child_ids": [CHILD.id]},
            {"id": 62, "name": "SFO", "default": False, "child_ids": [CHILD.id]},
        ]
    }
    found = await _result(client, {"type": "aula_connect/contact_group/get", "entry_id": _entry_id(hass), "contact_group_id": 61})
    assert found["contact_group"] == {"id": 61, "name": "3.B"}
    assert [(child["id"], child["own"]) for child in found["children"]] == [(52, False), (CHILD.id, True)]
    assert found["children"][:1] == [
            {
                "id": 52,
                "own": False,
                "name": "Ida Sample",
                "first_name": "Ida",
                "picture": None,
                "guardians": [
                    {
                        "id": 41,
                        "name": "Sam Sample",
                        "first_name": "Sam",
                        "relation": "Far",
                        "address": "Skolevej 1, 1234 Byen",
                        "home_phone": None,
                        "mobile_phone": "12 34 56 78",
                        "work_phone": None,
                        "email": None,
                        "picture": None,
                    }
                ],
            }
        ]
    assert aula.contact_roles == ["child"]
    assert aula.writes == []


async def test_the_contact_list_of_a_group_none_of_the_children_is_in_is_not_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.groups = {CHILD.id: [AulaGroup(61, "3.B", "S1", True)], 99: [AulaGroup(63, "Other", "S1", True)]}
    aula.contacts = {63: [contact_of(41, "Sam Sample")]}
    await set_up(hass, freezer)
    error = await _error(client, {"type": "aula_connect/contact_group/get", "entry_id": _entry_id(hass), "contact_group_id": 63})
    assert error["code"] == "not_found"
    assert "get_contacts" not in aula.reads


async def test_a_group_two_children_are_in_is_listed_once_with_both(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    sibling = replace(CHILD, id=12, profile_id=102, name="Bo Example", first_name="Bo")
    aula.parent = replace(PARENT, children=[CHILD, sibling])
    aula.groups = {CHILD.id: [AulaGroup(62, "SFO", "S1", False)], 12: [AulaGroup(62, "SFO", "S1", True), AulaGroup(64, "1.A", "S1", True)]}
    await set_up(hass, freezer)
    groups = await _shown(client, {"type": "aula_connect/contact_group/subscribe", "entry_id": _entry_id(hass)})
    assert groups == {
        "contact_groups": [
            {"id": 62, "name": "SFO", "default": True, "child_ids": [CHILD.id, 12]},
            {"id": 64, "name": "1.A", "default": True, "child_ids": [12]},
        ]
    }


EVERY_RIGHT = list(CONTRACT["$defs"]["right"]["enum"])
SHARED = ["news_read", "gallery_read", "contacts", "pack_changes"]
"""What everyone may do through a login until its options say otherwise."""


async def test_a_login_that_belongs_to_no_one_gives_everyone_what_it_shares_reading_until_chosen(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options={}, minor_version=5)
    [child] = (await _shown(wall, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (child["own"], child["rights"]) == (True, SHARED)
    assert (await _error(wall, _child(hass, "sick/report")))["code"] == "not_allowed"
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": RIGHTS})
    [child] = (await _shown(wall, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (child["own"], child["rights"]) == (True, EVERY_RIGHT)
    await _result(wall, _child(hass, "sick/report"))
    await _call(hass, "undo_sick", {"config_entry_id": _entry_id(hass), "child_id": CHILD.id})
    assert [method for method, _ in aula.writes] == ["report_sick", "undo_sick"]


async def test_a_login_is_its_persons_and_everyone_else_has_what_it_shares(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_admin_user: MockUser,
    hass_read_only_user: MockUser,
    hass_read_only_access_token: str,
) -> None:
    aula.message_threads = [thread_of(2)]
    aula.posts = AulaPosts([AulaPost(2, "Juleklip", "", at(27, 8), None, None, None, False, None, None, None, None, [], [], 0)], None, False)
    aula.notifications = [post_note(2)]
    aula.groups = {CHILD.id: [AulaGroup(61, "3.B", "S1", True)]}
    hass.states.async_set("person.pat", "home", {"user_id": hass_admin_user.id})
    own = await hass_ws_client(hass)
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options={"person": "person.pat", "owner_rights": RIGHTS, "shared_rights": ["news_read"]}, minor_version=8)

    [mine] = (await _shown(own, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (mine["own"], mine["rights"]) == (True, EVERY_RIGHT)
    [shared] = (await _shown(wall, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (shared["own"], shared["rights"]) == (False, ["news_read"])

    posts = await _shown(wall, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert [(post["id"], post["unread"]) for post in posts["posts"]] == [(2, False)]
    assert [post["unread"] for post in (await _shown(own, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)}))["posts"]] == [True]
    for message in (
        {"type": "aula_connect/thread/subscribe", "entry_id": _entry_id(hass)},
        {"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 2},
        {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)},
        {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 1},
        {"type": "aula_connect/contact_group/subscribe", "entry_id": _entry_id(hass)},
        {"type": "aula_connect/contact_group/get", "entry_id": _entry_id(hass), "contact_group_id": 61},
        _child(hass, "sick/report"),
        _child(hass, "sick/check"),
        {"type": "aula_connect/thread/mark_read", "entry_id": _entry_id(hass), "thread_id": 2},
        {"type": "aula_connect/thread/mark_unread", "entry_id": _entry_id(hass), "thread_id": 2},
        {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 2, "text": "Hej"},
        {"type": "aula_connect/post/mark_seen", "entry_id": _entry_id(hass), "post_id": 2},
    ):
        assert (await _error(wall, message))["code"] == "not_allowed", message
    assert aula.writes == []

    child = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    for context in (Context(user_id=hass_read_only_user.id), Context()):
        with pytest.raises(ServiceValidationError) as refused:
            await _call(hass, "report_sick", child, context)
        assert refused.value.translation_key == "right_missing"
    await _call(hass, "report_sick", child, Context(user_id=hass_admin_user.id))
    assert [method for method, _ in aula.writes] == ["report_sick"]


async def test_the_childrens_days_are_everyones_whatever_a_login_shares(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options={"person": "person.pat", "owner_rights": RIGHTS, "shared_rights": []}, minor_version=8)
    [child] = (await _shown(wall, {"type": "aula_connect/child/subscribe"}))["children"]
    assert child["rights"] == []
    assert hass.states.get("calendar.aula_events_alma_school") is not None
    await _days(wall, hass)
    week = await _ask(wall, {"type": "aula_connect/week/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2026-11-30", "end": "2026-12-07"})
    assert week["success"] and (await wall.receive_json())["type"] == "event"
    for message in (
        _child(hass, "opening_hours/get", start="2026-11-30", end="2026-12-04"),
        _child(hass, "vacation/list"),
        _child(hass, "vacation_request/list"),
    ):
        await _result(wall, message)


async def test_everyone_else_may_be_let_do_what_the_owner_may_not(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_admin_user: MockUser,
    hass_read_only_access_token: str,
) -> None:
    hass.states.async_set("person.pat", "home", {"user_id": hass_admin_user.id})
    own = await hass_ws_client(hass)
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options={"person": "person.pat", "owner_rights": [], "shared_rights": ["sick_reports"]}, minor_version=8)
    [mine] = (await _shown(own, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (mine["own"], mine["rights"]) == (True, [])
    assert (await _error(own, _child(hass, "sick/report")))["code"] == "not_allowed"
    await _result(wall, _child(hass, "sick/report"))
    await _call(hass, "undo_sick", {"config_entry_id": _entry_id(hass), "child_id": CHILD.id})
    assert [method for method, _ in aula.writes] == ["report_sick", "undo_sick"]


async def test_what_is_unread_is_shown_only_to_whom_may_see_it(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_admin_user: MockUser,
    hass_read_only_access_token: str,
) -> None:
    picture = AulaMedia(71, False, None, None, at(24, 9), None, None, None, [CHILD.id], "Karen Lund", "employee", ["Alma Example"])
    aula.album_media = {7: AulaAlbumMedia(TRIP, [picture], 1)}
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71)]
    aula.message_threads = [thread_of(2, last_read_message_id="m1")]
    hass.states.async_set("person.pat", "home", {"user_id": hass_admin_user.id})
    own = await hass_ws_client(hass)
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    shared = ["unread", "gallery_read", "messages_read"]
    await set_up(hass, freezer, options={"person": "person.pat", "owner_rights": ["gallery_read", "messages_read"], "shared_rights": shared})
    entry_id = _entry_id(hass)
    for client, unread in ((wall, True), (own, False)):
        albums = await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": entry_id})
        assert [(album["id"], album["unseen_count"]) for album in albums["albums"]] == [(7, 1 if unread else 0)]
        album = await _result(client, {"type": "aula_connect/album/get", "entry_id": entry_id, "album_id": 7})
        assert [(media["id"], media["unseen"]) for media in album["media"]] == [(71, unread)]
        assert album["album"]["unseen_count"] == (1 if unread else 0)
        threads = await _shown(client, {"type": "aula_connect/thread/subscribe", "entry_id": entry_id})
        assert [(thread["id"], thread["read"]) for thread in threads["threads"]] == [(2, not unread)]
        opened = await _result(client, {"type": "aula_connect/thread/get", "entry_id": entry_id, "thread_id": 2})
        assert opened["thread"]["last_read"] == ("m1" if unread else None)


async def test_a_login_shares_the_news_pictures_and_contact_lists_until_chosen(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_admin_user: MockUser,
    hass_read_only_access_token: str,
) -> None:
    hass.states.async_set("person.pat", "home", {"user_id": hass_admin_user.id})
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options={"person": "person.pat"}, minor_version=5)
    [shared] = (await _shown(wall, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (shared["own"], shared["rights"]) == (False, SHARED)


async def test_a_login_whose_person_is_gone_or_no_user_is_no_users_own(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer, options={"person": "person.gone", "owner_rights": RIGHTS, "shared_rights": []}, minor_version=8)
    [child] = (await _shown(client, {"type": "aula_connect/child/subscribe"}))["children"]
    assert (child["own"], child["rights"]) == (False, [])
    hass.states.async_set("person.gone", "home", {"user_id": None})
    [child] = (await _shown(client, {"type": "aula_connect/child/subscribe"}))["children"]
    assert child["own"] is False
    hass.states.async_set("person.gone", "home", {})
    assert (await _error(client, _child(hass, "sick/report")))["code"] == "not_allowed"


async def test_what_no_one_may_do_is_neither_read_from_aula_nor_an_entity(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options={"shared_rights": []})
    assert {"get_notifications", "get_vacation_requests", "get_daily_overviews"} <= set(aula.reads)
    assert not {"get_message_thread_page", "get_presence_configurations"} & set(aula.reads)
    assert hass.states.get("binary_sensor.aula_unread_message") is None
    assert hass.states.get("calendar.aula_events_alma_school") is not None


async def test_what_is_unread_goes_from_the_entities_once_it_is_no_longer_shared(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    registry = er.async_get(hass)
    assert registry.async_get("binary_sensor.aula_unread_message") is not None
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": []})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get("binary_sensor.aula_unread_message") is None
    assert registry.async_get("event.aula_new_message") is None
    assert registry.async_get("calendar.aula_events_alma_school") is not None


async def test_the_options_ask_whose_the_login_is_what_its_owner_may_do_and_what_everyone_else_may(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options={"person": "person.pat", "owner_rights": ["news_read"], "shared_rights": ["contacts"]}, minor_version=8)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    options: Any = hass.config_entries.options
    form = await options.async_init(entry.entry_id)
    assert {str(key): key.description for key in form["data_schema"].schema} == {"person": {"suggested_value": "person.pat"}}
    owner = await options.async_configure(form["flow_id"], {"person": "person.pat"})
    assert owner["step_id"] == "owner_rights"
    assert {str(key): key.default() for key in owner["data_schema"].schema} == {"owner_rights": ["news_read"]}
    refused = await options.async_configure(form["flow_id"], {"owner_rights": ["news_read", "news_seen"]})
    assert refused["errors"] == {"base": "needs_unread"}
    sharing = await options.async_configure(form["flow_id"], {"owner_rights": ["news_read"]})
    assert {str(key): key.default() for key in sharing["data_schema"].schema} == {"shared_rights": ["contacts"]}
    refused = await options.async_configure(form["flow_id"], {"shared_rights": ["gallery_seen"]})
    assert refused["errors"] == {"base": "needs_unread"}
    development = await options.async_configure(form["flow_id"], {"shared_rights": ["contacts"]})
    assert development["step_id"] == "development"
    assert {str(key): key.default() for key in development["data_schema"].schema} == {"report_new": False}
    saved = await options.async_configure(form["flow_id"], {"report_new": True})
    assert saved["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert dict(entry.options) == {
        "person": "person.pat",
        "owner_rights": ["news_read"],
        "shared_rights": ["contacts"],
        "report_new": True,
    }

    form = await options.async_init(entry.entry_id)
    sharing = await options.async_configure(form["flow_id"], {})
    assert sharing["step_id"] == "everyone"
    assert {str(key): key.default() for key in sharing["data_schema"].schema} == {"shared_rights": ["contacts"]}
    development = await options.async_configure(form["flow_id"], {})
    assert {str(key): key.default() for key in development["data_schema"].schema} == {"report_new": True}
    await options.async_configure(form["flow_id"], {"report_new": False})
    await hass.async_block_till_done()
    assert dict(entry.options) == {"shared_rights": ["contacts"]}


@pytest.mark.transcript("own logins first")
async def test_the_users_own_logins_come_first_in_the_children(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_user: MockUser,
    hass_read_only_access_token: str,
) -> None:
    wall = await hass_ws_client(hass, hass_read_only_access_token)
    await set_up(hass, freezer, options={"person": "person.other", "shared_rights": []})
    second = MockConfigEntry(
        domain=DOMAIN, unique_id="other", title="Aula 2", data={**DATA, "entity_prefix": "Aula 2"},
        options={"person": "person.mine"}, version=2, minor_version=2,
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set("person.mine", "home", {"user_id": hass_read_only_user.id})
    children = (await _shown(wall, {"type": "aula_connect/child/subscribe"}))["children"]
    assert [(child["entry_id"], child["own"]) for child in children] == [(second.entry_id, True), (_entry_id(hass), False)]


async def test_a_sick_report_through_tabulex_whose_absence_cannot_be_read_back_is_unknown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.routes = {CHILD.id: AulaSickReportRoute.TABULEX}
    await set_up(hass, freezer)
    aula.failing = {"report_sick": False}
    unread = AulaSickReportCheck(AulaSickReportRoute.TABULEX, True, None, "PUT /x", True)
    with patch.object(aula, "check_sick_report", AsyncMock(return_value=unread)):
        error = await _error(client, _child(hass, "sick/report"))
        assert error["code"] == "outcome_unknown"
        check = {"type": "aula_connect/unsettled/check", **error["translation_placeholders"]}
        assert await _result(client, check) == {"result": "unknown", "found": []}
    assert await _result(client, check) == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert [method for method, _ in aula.writes] == ["report_sick"]


async def test_checking_a_change_takes_its_id_and_sends_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1", latest_message=None)]
    aula.failing = {"reply": False}
    await set_up(hass, freezer)
    check = {"type": "aula_connect/unsettled/check"}
    assert (await _error(client, check))["code"] == "invalid_format"
    assert (await _error(client, {**check, "unsettled_id": "nope", "entry_id": _entry_id(hass)}))["code"] == "invalid_format"
    assert (await _error(client, {**check, "unsettled_id": "nope"}))["code"] == "not_found"
    reply = await _error(client, {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": "Hej"})
    assert await _result(client, {**check, **reply["translation_placeholders"]}) == {"result": "unknown", "found": []}
    aula.error = ConnectionError("down")
    assert await _result(client, {**check, **reply["translation_placeholders"]}) == {"result": "unknown", "found": []}
    assert [method for method, _ in aula.writes] == ["reply"]


async def test_a_reply_into_a_thread_that_tells_no_newest_message_cannot_be_told_done_or_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1", latest_message=None)]
    aula.failing = {"reply": False}
    await set_up(hass, freezer)
    answer = await _error(client, {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": "Hej"})
    assert answer["code"] == "outcome_unknown"
    assert "get_messages" not in aula.reads


async def test_a_change_found_done_with_nothing_to_read_again_reads_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    entry: Any = hass.config_entries.async_entries(DOMAIN)[0]

    async def done() -> bool:
        return True

    async def sent() -> None:
        return None

    async def finish(_: family_actions.Changed[None]) -> dict[str, Any]:
        return {}

    async def prepare() -> family_actions.Prepared[None]:
        return family_actions.Prepared(done, sent, finish)

    reads = list(aula.reads)
    assert await family_actions.run(hass, entry.runtime_data, family_actions.Sending("sent", {}, None), prepare) == {}
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads == reads


async def test_a_change_whose_entry_is_unloaded_while_making_it_ready_fails_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    entry: Any = hass.config_entries.async_entries(DOMAIN)[0]

    async def prepare() -> family_actions.Prepared[None]:
        assert await hass.config_entries.async_unload(entry.entry_id)
        raise AttributeError("runtime_data")

    with pytest.raises(family_actions.NotFoundError):
        await family_actions.run(hass, entry.runtime_data, family_actions.Sending("sent", {}, None), prepare)
    assert aula.writes == []


async def test_a_change_done_is_answered_though_what_it_touched_cannot_be_read_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    await set_up(hass, freezer)
    entry: Any = hass.config_entries.async_entries(DOMAIN)[0]

    async def done() -> bool:
        return True

    async def sent() -> None:
        return None

    async def finish(_: family_actions.Changed[None]) -> dict[str, Any]:
        return {"sent": True}

    def after(_: family_actions.Changed[None]) -> None:
        raise RuntimeError("the coordinator is gone")

    async def prepare() -> family_actions.Prepared[None]:
        return family_actions.Prepared(done, sent, finish, after=after)

    assert await family_actions.run(hass, entry.runtime_data, family_actions.Sending("sent", {}, None), prepare) == {"sent": True}
    assert "could not be read again: the coordinator is gone" in caplog.text


async def test_checking_a_change_by_the_action_takes_the_id_its_unknown_error_gives(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.threads = [message_thread(1, "m1", latest_message=None)]
    aula.failing = {"reply": False}
    entry_id = await _entry(hass, freezer)

    async def check(data: dict[str, Any]) -> Any:
        return await hass.services.async_call(DOMAIN, "check_change", targeted(hass, "check_change", data), blocking=True, return_response=True)

    with pytest.raises(ServiceValidationError) as missing:
        await check({"unsettled_id": "nope"})
    assert missing.value.translation_key == "unsettled_not_found"
    with pytest.raises(HomeAssistantError) as unknown:
        await _call(hass, "reply_to_thread", {"config_entry_id": entry_id, "child_id": CHILD.id, "thread_id": 1, "text": "Hej"})
    assert unknown.value.translation_key == "outcome_unknown"
    assert await check(unknown.value.translation_placeholders or {}) == {"result": "unknown", "found": []}
    assert [method for method, _ in aula.writes] == ["reply"]


def _functions(module: ModuleType) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    tree = ast.parse(inspect.getsource(module))
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}


def test_nothing_a_change_or_its_check_reaches_takes_an_entry_or_reads_its_runtime_data() -> None:
    """A change and its check are given the entry's runtime data, taken once; the entry as it is
    now is found by its id alone (`current_runtime`)."""
    modules = {"family_actions": family_actions, "unread_items": unread_items}
    functions = {(name, function): node for name, module in modules.items() for function, node in _functions(module).items()}
    roots = [key for key in functions if key[1] in ("run", "check_listed", "requested") or key[1].startswith("prepare_")]
    reached = set[tuple[str, str]]()
    todo = list(roots)
    while todo:
        key = todo.pop()
        if key in reached or key == ("family_actions", "current_runtime"):
            continue
        reached.add(key)
        # A name bound in the function, such as a loop's variable, is not the module's function.
        bound = {node.id for node in ast.walk(functions[key]) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        bound |= {node.arg for node in ast.walk(functions[key]) if isinstance(node, ast.arg)}
        for node in ast.walk(functions[key]):
            if isinstance(node, ast.Name) and node.id not in bound and (key[0], node.id) in functions:
                todo.append((key[0], node.id))
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and (node.value.id, node.attr) in functions:
                todo.append((node.value.id, node.attr))
    assert {
        ("family_actions", "vacation_deleted"),
        ("family_actions", "_read_event"),
        ("unread_items", "cleared"),
        ("family_actions", "_check_listed"),
        ("family_actions", "_part"),
        ("family_actions", "readers"),
    } <= reached
    offending = {
        key
        for key in reached
        for node in ast.walk(functions[key])
        if (isinstance(node, ast.Attribute) and node.attr == "runtime_data") or (isinstance(node, ast.arg) and node.arg == "entry")
    }
    assert offending == set()
