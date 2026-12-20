"""Tests of each child's school day, picture, what is important and vacation requests, and of the events of
what Aula notifies of."""

from __future__ import annotations

import logging

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aula_connect.api.models.aula_open_enums import NOTIFICATION_AREA, NOTIFICATION_EVENT_TYPE
from aula_connect.api.models.aula_message_thread_models import AulaMessagePreview
from aula_connect.api.models.aula_notification_models import (
    AulaInvitedToEventResponseRequiredNotification,
    AulaMediaAddedToAlbumNotification,
    AulaNewMediaNotification,
    AulaNewMessagePrivateInboxNotification,
    AulaNotification,
    AulaPostSharedWithMeNotification,
    AulaVacationResponseRequiredNotification,
)
from aula_connect import AulaUnknown
from aula_connect.api.models.module import (
    AulaDailyPlan,
    AulaDailyPlanTask,
    AulaGalleryNotification,
    AulaMessageThread,
    AulaProfilePicture,
    AulaThreadRegardingChild,
    AulaVacationRequest,
    AulaWeeklyPlan,
    NotificationArea,
    NotificationEventType,
    NotificationType,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.image import async_get_image
from homeassistant.components.todo import TodoItem, TodoItemStatus
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import CoreState, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.todo import AulaImportantList

from . import contract
from .contract import CONTRACT
from .fake_aula import CHILD, SCHOOL, FakeAula
from .test_calendars import at, event, set_up

AREA = "notifications.getNotificationsForActiveProfile notificationArea"
EVENT_TYPE = "notifications.getNotificationsForActiveProfile notificationEventType"


def _logged(caplog: pytest.LogCaptureFixture, text: str) -> int:
    """How many times `text` was logged at info or above."""
    return sum(1 for record in caplog.records if record.levelno >= logging.INFO and text in record.getMessage())


def _state(hass: HomeAssistant, entity_id: str) -> Any:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory, moment: datetime) -> None:
    freezer.move_to(moment)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _read_again(hass: HomeAssistant) -> None:
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_read_everything()
    await hass.async_block_till_done()


def _lesson(event_id: int, start: datetime, end: datetime) -> Any:
    return event(event_id, "Math", start, end, type="lesson")


async def test_a_school_day_has_its_first_lessons_start_and_its_last_lessons_end(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.events[SCHOOL.id] = [
        _lesson(1, at(28, 8), at(28, 9)),
        _lesson(2, at(28, 13), at(28, 14, 30)),
        event(4, "Juleferie", at(29, 0), at(30, 0), type="holiday", all_day=True),
        _lesson(5, at(30, 10), at(30, 11)),
    ]
    await set_up(hass, freezer)
    today = _state(hass, "binary_sensor.aula_school_today_alma_school")
    assert today.state == "on"
    assert (today.attributes["start"], today.attributes["end"]) == (at(28, 8), at(28, 14, 30))
    assert _state(hass, "sensor.aula_school_start_alma_school").state == "2026-12-28T07:00:00+00:00"
    assert _state(hass, "sensor.aula_school_end_alma_school").state == "2026-12-28T13:30:00+00:00"
    tomorrow = _state(hass, "binary_sensor.aula_school_tomorrow_alma_school")
    assert tomorrow.state == "off" and tomorrow.attributes["start"] is None

    await _poll(hass, freezer, at(29, 0, 5))
    assert _state(hass, "binary_sensor.aula_school_today_alma_school").state == "off"
    assert _state(hass, "sensor.aula_school_start_alma_school").state == "unknown"
    assert _state(hass, "binary_sensor.aula_school_tomorrow_alma_school").state == "on"


async def test_a_school_day_is_unknown_while_the_events_cannot_be_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    with patch.object(aula, "get_calendar_events", AsyncMock(side_effect=ConnectionError("down"))):
        await set_up(hass, freezer)
    assert _state(hass, "binary_sensor.aula_school_today_alma_school").state == "unknown"
    assert _state(hass, "sensor.aula_school_end_alma_school").state == "unknown"


async def test_a_school_day_entity_asks_the_calendar_to_be_read_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    assert await async_setup_component(hass, "homeassistant", {})
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(entry.runtime_data.calendar_coordinator, "async_request_refresh", AsyncMock()) as refresh:
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": "binary_sensor.aula_school_today_alma_school"}, blocking=True
        )
    refresh.assert_awaited_once()


def vacation_request(response_id: int, **fields: Any) -> AulaVacationRequest:
    values: dict[str, Any] = {
        "id": response_id,
        "response_id": response_id,
        "child_id": CHILD.id,
        "title": "Juleferie",
        "start_date": date(2027, 2, 15),
        "end_date": date(2027, 2, 19),
        "response_deadline": date(2027, 1, 10),
        "note_to_guardian": "Svar venligst",
        "missing_answer": True,
        "is_editable": True,
        "is_presence_times_required": False,
    }
    values.update(fields)
    return AulaVacationRequest(**values)


async def test_a_vacation_request_awaiting_an_answer_is_counted_with_its_first_deadline(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.vacation_requests = [
        vacation_request(1),
        vacation_request(2, response_deadline=date(2027, 1, 5)),
        vacation_request(3, response_deadline=None),
        vacation_request(4, missing_answer=False),
        vacation_request(5, response_deadline=date(2026, 12, 1)),
        vacation_request(6, child_id=99),
    ]
    await set_up(hass, freezer)
    state = _state(hass, "binary_sensor.aula_vacation_request_alma_school")
    assert state.state == "on"
    assert (state.attributes["count"], state.attributes["deadline"]) == (3, date(2027, 1, 5))

    aula.vacation_requests = []
    await _read_again(hass)
    state = _state(hass, "binary_sensor.aula_vacation_request_alma_school")
    assert (state.state, state.attributes["count"], state.attributes["deadline"]) == ("off", 0, None)


async def test_the_vacation_request_count_is_null_until_the_requests_are_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    with patch.object(aula, "get_vacation_requests", AsyncMock(side_effect=ConnectionError("down"))):
        await set_up(hass, freezer)
    state = _state(hass, "binary_sensor.aula_vacation_request_alma_school")
    assert (state.state, state.attributes["count"]) == ("unknown", None)
    [index] = [index for index, entity in enumerate(CONTRACT["entities"]["list"]) if entity["entity_id"].endswith("_vacation_request")]
    assert contract.problems(f"/entities/list/{index}/attributes/count", state.attributes["count"]) == []


async def test_the_vacation_requests_keep_what_was_last_read_while_they_cannot_be_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.vacation_requests = [vacation_request(1)]
    await set_up(hass, freezer)
    with patch.object(aula, "get_vacation_requests", AsyncMock(side_effect=ConnectionError("down"))):
        await _read_again(hass)
    state = _state(hass, "binary_sensor.aula_vacation_request_alma_school")
    assert (state.state, state.attributes["count"]) == ("on", 1)


PICTURE_URL = "https://media.example.com/alma.jpg?Signature=s3cr3t"


def _serve(aioclient_mock: AiohttpClientMocker, **answer: Any) -> None:
    """Answer a GET of the picture's link as `answer` says."""
    get: Callable[..., None] = getattr(aioclient_mock, "get")
    get(PICTURE_URL, **answer)


async def test_a_childs_picture_is_read_anew_when_shown_and_kept_a_while(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    aula.parent.children[0] = replace(CHILD, profile_picture=AulaProfilePicture(id=1, key="a"))
    aula.picture = AulaProfilePicture(id=1, key="a", url=PICTURE_URL)
    _serve(aioclient_mock, content=b"\xff\xd8\xff\xe0picture", headers={"Content-Type": "image/jpeg"})
    try:
        await set_up(hass, freezer)
        state = _state(hass, "image.aula_picture_alma_school")
        assert state.attributes["child_id"] == CHILD.id
        assert PICTURE_URL not in str(state.attributes)
        first = state.state

        image = await async_get_image(hass, "image.aula_picture_alma_school")
        assert (image.content, image.content_type) == (b"\xff\xd8\xff\xe0picture", "image/jpeg")
        await async_get_image(hass, "image.aula_picture_alma_school")
        assert aula.reads.count("get_profile_picture") == 1

        freezer.tick(timedelta(minutes=11))
        await async_get_image(hass, "image.aula_picture_alma_school")
        assert aula.reads.count("get_profile_picture") == 2

        aula.parent.children[0] = replace(CHILD, profile_picture=AulaProfilePicture(id=2, key="b"))
        freezer.tick(timedelta(seconds=1))
        await _read_again(hass)
        assert _state(hass, "image.aula_picture_alma_school").state != first
        await async_get_image(hass, "image.aula_picture_alma_school")
        assert aula.reads.count("get_profile_picture") == 3

        aula.parent.children[0] = CHILD
        await _read_again(hass)
        assert _state(hass, "image.aula_picture_alma_school").state == "unknown"
    finally:
        aula.parent.children[0] = CHILD


async def test_a_picture_that_cannot_be_read_is_none_and_its_link_is_not_logged(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await set_up(hass, freezer)
    assert _state(hass, "image.aula_picture_alma_school").state == "unknown"
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, "image.aula_picture_alma_school")

    aula.picture = AulaProfilePicture(id=1, key="a", url=PICTURE_URL)
    _serve(aioclient_mock, status=403)
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, "image.aula_picture_alma_school")
    aula.error = ConnectionError("url: /api?access_token=s3cr3t")
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, "image.aula_picture_alma_school")
    assert "s3cr3t" not in caplog.text
    assert "picture of image.aula_picture_alma_school could not be read" in caplog.text


async def test_a_picture_that_cannot_be_read_is_unavailable_logged_once_and_once_again_when_back(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entity_id = "image.aula_picture_alma_school"
    aula.picture = AulaProfilePicture(id=1, key="a", url=PICTURE_URL)
    _serve(aioclient_mock, status=403)
    await set_up(hass, freezer)
    for _ in range(2):
        with pytest.raises(HomeAssistantError):
            await async_get_image(hass, entity_id)
    assert _logged(caplog, "could not be read") == 1
    assert _state(hass, entity_id).state == "unavailable"

    reads = aula.reads.count("get_profile_picture")
    await _read_again(hass)
    assert aula.reads.count("get_profile_picture") == reads
    freezer.tick(timedelta(minutes=10))
    await _read_again(hass)
    await _read_again(hass)
    assert aula.reads.count("get_profile_picture") == reads + 1
    assert _state(hass, entity_id).state == "unavailable"
    assert _logged(caplog, "could not be read") == 1

    aioclient_mock.clear_requests()
    _serve(aioclient_mock, content=b"\xff\xd8\xff\xe0picture", headers={"Content-Type": "image/jpeg"})
    freezer.tick(timedelta(minutes=10))
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(entry.runtime_data.data_coordinator, "_async_update_data", AsyncMock(side_effect=UpdateFailed("down"))):
        await _read_again(hass)
    assert aula.reads.count("get_profile_picture") == reads + 1
    await _read_again(hass)
    assert _state(hass, entity_id).state != "unavailable"
    assert _logged(caplog, "can be read again") == 1
    await async_get_image(hass, entity_id)
    assert _logged(caplog, "can be read again") == 1


async def test_a_picture_without_an_image_type_keeps_the_type_it_had(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    aula.picture = AulaProfilePicture(id=1, key="a", url=PICTURE_URL)
    _serve(aioclient_mock, content=b"\xff\xd8\xff\xe0picture", headers={"Content-Type": "text/html"})
    await set_up(hass, freezer)
    image = await async_get_image(hass, "image.aula_picture_alma_school")
    assert image.content_type == "image/jpeg"


def _task(task_id: int, content: str, **fields: Any) -> AulaDailyPlanTask:
    values: dict[str, Any] = {"author": "JD", "content": content, "group": "3A", "id": task_id, "pill": "Dansk", "type": "task"}
    values.update(fields)
    return AulaDailyPlanTask(**values)


def _important() -> list[AulaWeeklyPlan]:
    return [
        AulaWeeklyPlan(
            date(2026, 12, 28),
            "Week 53",
            date(2027, 1, 3),
            "alma",
            [
                AulaDailyPlan(date(2026, 12, 29), [_task(2, "Read page 4\nand page 5"), _task(3, "Bring a ball", type="comment")]),
                AulaDailyPlan(date(2026, 12, 28), [_task(1, "x" * 80, pill="", title=None)]),
            ],
        )
    ]


async def _items(hass: HomeAssistant) -> list[dict[str, Any]]:
    response: Any = await hass.services.async_call(
        "todo", "get_items", {"entity_id": "todo.aula_important_alma_school"}, blocking=True, return_response=True
    )
    return response["todo.aula_important_alma_school"]["items"]


async def test_what_is_important_is_the_weekly_plans_tasks_due_on_their_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.weekly_plans = _important()
    await set_up(hass, freezer)
    assert _state(hass, "todo.aula_important_alma_school").state == "2"
    assert await _items(hass) == [
        {"uid": "1", "summary": "x" * 72 + "...", "status": "needs_action", "due": "2026-12-28", "description": "x" * 80},
        {"uid": "2", "summary": "[Dansk] Read page 4", "status": "needs_action", "due": "2026-12-29", "description": "Read page 4\nand page 5"},
    ]


async def test_what_is_important_ticked_is_remembered_at_home_only_and_only_ticked(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.weekly_plans = _important()
    await set_up(hass, freezer)
    await hass.services.async_call(
        "todo", "update_item", {"entity_id": "todo.aula_important_alma_school", "item": "2", "status": "completed"}, blocking=True
    )
    assert [item["status"] for item in await _items(hass)] == ["needs_action", "completed"]
    assert _state(hass, "todo.aula_important_alma_school").state == "1"
    assert aula.writes == []

    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert [item["status"] for item in await _items(hass)] == ["needs_action", "completed"]

    await hass.services.async_call(
        "todo", "update_item", {"entity_id": "todo.aula_important_alma_school", "item": "2", "status": "needs_action"}, blocking=True
    )
    assert [item["status"] for item in await _items(hass)] == ["needs_action", "needs_action"]

    with pytest.raises(ServiceValidationError) as renamed:
        await hass.services.async_call(
            "todo", "update_item", {"entity_id": "todo.aula_important_alma_school", "item": "2", "rename": "Other"}, blocking=True
        )
    assert renamed.value.translation_key == "important_only_ticked"
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("todo", "add_item", {"entity_id": "todo.aula_important_alma_school", "item": "More"}, blocking=True)


async def test_a_task_not_on_the_list_cannot_be_ticked(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    platform = next(found for found in entity_platform.async_get_platforms(hass, DOMAIN) if found.domain == "todo")
    important = platform.entities["todo.aula_important_alma_school"]
    assert isinstance(important, AulaImportantList)
    with pytest.raises(ServiceValidationError) as missing:
        await important.async_update_todo_item(TodoItem(uid="9", status=TodoItemStatus.COMPLETED))
    assert missing.value.translation_key == "important_not_found"


async def test_an_institution_without_weekly_plans_has_no_list_of_what_is_important(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.widgets = set()
    await set_up(hass, freezer)
    assert hass.states.get("todo.aula_important_alma_school") is None


def message_thread(thread_id: int, latest: str, **fields: Any) -> AulaMessageThread:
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
        "regarding_children": [AulaThreadRegardingChild("Alma Example", CHILD.profile_id, "AE")],
        "sensitive": False,
        "started_datetime": at(1, 8),
        "subject": f"Thread {thread_id}",
        "latest_message": AulaMessagePreview(latest, at(28, 9)),
    }
    values.update(fields)
    return AulaMessageThread(**values)


def note(kind: type[Any], event_type: str, area: str, notification_id: str, badge: bool = True, **fields: Any) -> Any:
    return kind(
        notification_area=NOTIFICATION_AREA.read(area),
        notification_event_type=NOTIFICATION_EVENT_TYPE.read(event_type),
        notification_id=f"{event_type}:{notification_id}:{'Badge' if badge else 'Alert'}",
        notification_type=NotificationType.BADGE if badge else NotificationType.ALERT,
        expires=at(30, 8),
        triggered=at(28, 9),
        institution_code="S1",
        institution_profile_id=21,
        **fields,
    )


def invitation(notification_id: str = "5", badge: bool = True) -> AulaInvitedToEventResponseRequiredNotification:
    return note(
        AulaInvitedToEventResponseRequiredNotification,
        "InvitedToEventResponseRequired",
        "Calendar",
        notification_id,
        badge,
        event_id=5,
        title="Play",
        start_datetime=at(30, 10),
        end_datetime=at(30, 11),
        is_all_day_event=False,
        related_child_institution_profile_id=CHILD.id,
    )


def photo_and_event() -> list[Any]:
    """An album's new photos, a gallery's new album, and an invitation to a calendar event."""
    return [
        note(AulaMediaAddedToAlbumNotification, "MediaAddedToAlbum", "Gallery", "8", album_id=8, media_ids=[]),
        note(AulaNewMediaNotification, "NewMedia", "Album", "3", album_id=8, media_id=3),
        note(AulaNewMediaNotification, "NewMedia", "Album", "4", album_id=8, media_id=4),
        invitation(),
    ]


def _fired(hass: HomeAssistant) -> list[State]:
    """The new states of the event entities from now on, each a fired event."""
    fired: list[State] = []

    @callback
    def changed(found: Event[EventStateChangedData]) -> None:
        old, new = found.data["old_state"], found.data["new_state"]
        if new is None or new.domain != "event" or new.state in ("unknown", "unavailable"):
            return
        if old is None or (old.state, old.attributes) != (new.state, new.attributes):
            fired.append(new)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    return fired


def _told(state: State, *names: str) -> tuple[Any, ...]:
    return (state.entity_id, state.attributes["event_type"], *(state.attributes[name] for name in names))


EVENTS = [
    "event.aula_administration",
    "event.aula_calendar",
    "event.aula_documents",
    "event.aula_file_scanning",
    "event.aula_messages",
    "event.aula_pictures",
    "event.aula_posts",
    "event.aula_presence",
    "event.aula_schedule",
]


async def test_each_item_aula_notifies_fires_once_on_its_areas_event_and_what_was_there_when_set_up_never(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "1", post_id=1, title="Kor")]
    await set_up(hass, freezer)
    assert sorted(state.entity_id for state in hass.states.async_all("event")) == EVENTS
    assert {state.state for state in hass.states.async_all("event")} == {"unknown"}
    [entry] = hass.config_entries.async_entries(DOMAIN)

    fired = _fired(hass)
    aula.message_threads = [message_thread(2, "m2", subject="Trip")]
    aula.notifications = [
        *aula.notifications,
        *photo_and_event(),
        invitation(badge=False),
        note(AulaNewMediaNotification, "NewMedia", "Album", "9", album_id=9, media_id=9),
        note(AulaNewMessagePrivateInboxNotification, "NewMessagePrivateInbox", "Messages", "2", thread_id=2, message_text="Bring boots"),
        note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "2", post_id=2, title="Juleklip"),
    ]
    await _read_again(hass)
    assert [_told(state, "media_ids") for state in fired if state.entity_id == "event.aula_pictures"] == [
        ("event.aula_pictures", "media_added_to_album", []),
        ("event.aula_pictures", "new_media", [3, 4]),
        ("event.aula_pictures", "new_media", [9]),
    ]
    calendar = [state for state in fired if state.entity_id == "event.aula_calendar"]
    assert [_told(state, "event_id", "child_id", "title") for state in calendar] == [
        ("event.aula_calendar", "invited_to_event_response_required", 5, CHILD.id, None)
    ]
    message = [state for state in fired if state.entity_id == "event.aula_messages"]
    assert [_told(state, "thread_id", "subject") for state in message] == [("event.aula_messages", "new_message_private_inbox", 2, "Trip")]
    assert "Bring boots" not in str(message[0].attributes)
    posts = [state for state in fired if state.entity_id == "event.aula_posts"]
    assert [_told(state, "post_id", "title", "config_entry_id") for state in posts] == [
        ("event.aula_posts", "post_shared_with_me", 2, "Juleklip", entry.entry_id)
    ]
    assert len(fired) == 6

    fired.clear()
    await _read_again(hass)
    assert fired == []


async def test_what_aula_notified_of_while_home_assistant_was_down_fires_at_the_next_start(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    aula.notifications = [invitation("4")]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass_storage[f"aula_connect.notifications.{entry.entry_id}"]["data"] == {"seen": {"InvitedToEventResponseRequired:4": [CHILD.id]}}

    aula.notifications = [invitation("4"), invitation("5")]
    fired = _fired(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [_told(state, "event_id") for state in fired] == [("event.aula_calendar", "invited_to_event_response_required", 5)]

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"aula_connect.notifications.{entry.entry_id}" not in hass_storage


async def test_a_message_tells_no_subject_of_a_sensitive_thread_nor_of_one_not_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    fired = _fired(hass)
    aula.message_threads = [message_thread(2, "m2", sensitive=True, subject="Secret")]
    aula.notifications = [
        note(AulaNewMessagePrivateInboxNotification, "NewMessagePrivateInbox", "Messages", "2", thread_id=2),
        note(AulaNewMessagePrivateInboxNotification, "NewMessagePrivateInbox", "Messages", "3", thread_id=3),
    ]
    await _read_again(hass)
    assert [_told(state, "thread_id", "subject") for state in fired] == [
        ("event.aula_messages", "new_message_private_inbox", 2, None),
        ("event.aula_messages", "new_message_private_inbox", 3, None),
    ]


@pytest.mark.parametrize(
    ("shared", "events"),
    [
        (["unread", "news_read", "gallery_read", "messages_read"], EVENTS),
        (
            ["unread"],
            ["event.aula_administration", "event.aula_calendar", "event.aula_documents", "event.aula_file_scanning", "event.aula_presence", "event.aula_schedule"],
        ),
        (["news_read", "gallery_read", "messages_read"], []),
    ],
)
async def test_an_areas_events_are_there_only_where_what_is_unread_and_reading_the_area_are_shared(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, shared: list[str], events: list[str]
) -> None:
    await set_up(hass, freezer, options={"person": "person.pat", "shared_rights": shared}, minor_version=5)
    assert sorted(state.entity_id for state in hass.states.async_all("event")) == events


async def test_an_areas_events_go_once_they_are_no_longer_shared(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    registry = er.async_get(hass)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    hass.config_entries.async_update_entry(entry, options={"shared_rights": ["unread"]})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get("event.aula_posts") is None
    assert registry.async_get("event.aula_calendar") is not None


async def test_the_events_of_new_messages_posts_photos_and_events_are_gone(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    registry = er.async_get(hass)
    assert registry.async_get("event.aula_new_message") is not None
    await set_up(hass, freezer)
    assert [registry.async_get(f"event.aula_new_{key}") for key in ("message", "post", "photo", "event")] == [None] * 4


async def test_notifications_without_their_ids_fire_with_none_of_a_type_not_known_as_unknown_and_of_an_area_not_known_with_no_event(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    common: dict[str, Any] = {"notification_type": NotificationType.BADGE, "institution_profile_id": 21}
    aula.notifications = [
        AulaNewMessagePrivateInboxNotification(
            **common, notification_id="m", notification_area=NotificationArea.MESSAGES, notification_event_type=NotificationEventType.NEW_MESSAGE_PRIVATE_INBOX
        ),
        AulaMediaAddedToAlbumNotification(
            **common, notification_id="g", notification_area=NotificationArea.GALLERY, notification_event_type=NotificationEventType.MEDIA_ADDED_TO_ALBUM
        ),
        AulaInvitedToEventResponseRequiredNotification(**common, notification_id="c", notification_area=NotificationArea.CALENDAR),
        AulaVacationResponseRequiredNotification(
            **common, notification_id="p", notification_area=NotificationArea.PRESENCE, notification_event_type=NotificationEventType.VACATION_RESPONSE_REQUIRED
        ),
        AulaNotification(**common, notification_id="x", notification_area=AulaUnknown(AREA, "Somewhere"), notification_event_type=AulaUnknown(EVENT_TYPE, "Something")),
        AulaGalleryNotification(**common, notification_id="y", notification_area=NotificationArea.GALLERY, notification_event_type=AulaUnknown(EVENT_TYPE, "Something")),
    ]
    aula.reads.clear()
    fired = _fired(hass)
    await _poll(hass, freezer, at(28, 10, 5))

    assert "get_notifications" in aula.reads
    assert "get_message_thread_page" not in aula.reads and "get_vacation_requests" not in aula.reads
    gallery = _state(hass, "binary_sensor.aula_unread_gallery")
    assert (gallery.state, gallery.attributes["total"]) == ("on", 2)
    calendar = _state(hass, "binary_sensor.aula_unread_calendar")
    assert (calendar.attributes["start_datetime"], calendar.attributes["end_datetime"], calendar.attributes["title"]) == (None, None, None)
    assert [_told(state, "album_id", "media_ids", "thread_id", "vacation_request_id") for state in fired] == [
        ("event.aula_messages", "new_message_private_inbox", None, [], None, None),
        ("event.aula_pictures", "media_added_to_album", None, [], None, None),
        ("event.aula_pictures", "unknown", None, [], None, None),
        ("event.aula_presence", "vacation_response_required", None, [], None, None),
    ]


async def test_event_entity_fires_unknown_for_an_unknown_kind(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    aula.notifications = [
        AulaPostSharedWithMeNotification(
            notification_id="n",
            notification_type=NotificationType.BADGE,
            institution_profile_id=21,
            notification_area=NotificationArea.POSTS,
            notification_event_type=AulaUnknown(EVENT_TYPE, "PostLiked"),
        )
    ]
    fired = _fired(hass)
    await _poll(hass, freezer, at(28, 10, 5))
    assert [_told(state) for state in fired] == [("event.aula_posts", "unknown")]
    posts = _state(hass, "event.aula_posts")
    assert "unknown" in posts.attributes["event_types"] and "other" not in posts.attributes["event_types"]


async def test_the_events_are_unavailable_while_the_notifications_cannot_be_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    fired = _fired(hass)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    with patch.object(entry.runtime_data.data_coordinator, "_async_update_data", AsyncMock(side_effect=UpdateFailed("down"))):
        await _read_again(hass)
    assert _state(hass, "event.aula_pictures").state == "unavailable"
    aula.notifications = [invitation()]
    await _read_again(hass)
    assert _state(hass, "event.aula_pictures").state == "unknown"
    assert [_told(state, "event_id") for state in fired] == [("event.aula_calendar", "invited_to_event_response_required", 5)]


async def test_what_aula_notified_of_while_home_assistant_was_down_fires_only_once_it_has_started(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    """Automations listen only from the start; what fires before it is lost to them."""
    aula.notifications = [invitation("4")]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_unload(entry.entry_id)
    aula.notifications = [invitation("4"), invitation("5")]
    hass.set_state(CoreState.not_running)
    fired = _fired(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert fired == []
    await hass.async_start()
    await hass.async_block_till_done()
    assert [_told(state, "event_id") for state in fired] == [("event.aula_calendar", "invited_to_event_response_required", 5)]


async def _switch(hass: HomeAssistant, child: Any, disabled: bool) -> None:
    [entry] = hass.config_entries.async_entries(DOMAIN)
    registry = dr.async_get(hass)
    device = registry.async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_{child.id}"), entry.entry_id)
    assert device is not None
    registry.async_update_child_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER if disabled else None)
    await hass.async_block_till_done()
    await _read_again(hass)


async def test_a_childs_device_disabled_and_enabled_again_fires_nothing_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [invitation("4")]
    await set_up(hass, freezer)
    fired = _fired(hass)
    await _switch(hass, CHILD, disabled=True)
    await _switch(hass, CHILD, disabled=False)
    assert fired == []


async def test_one_of_two_childrens_devices_disabled_and_enabled_again_fires_nothing_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    bo = replace(CHILD, first_name="Bo", id=13, name="Bo Example", profile_id=102, user_id="bo")
    aula.parent = replace(aula.parent, children=[CHILD, bo])
    aula.notifications = [invitation("4"), replace(invitation("6"), related_child_institution_profile_id=bo.id)]
    await set_up(hass, freezer)
    fired = _fired(hass)
    await _switch(hass, bo, disabled=True)
    await _switch(hass, bo, disabled=False)
    assert fired == []
