"""Tests of the websocket API that shows a child's days: lessons, events, weekly plan tasks and birthdays."""

from __future__ import annotations

from aula_connect.api.models.module import AulaEventResponse, AulaLessonStatus, AulaUnknown
import asyncio
import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import (
    AulaBirthdayEvent,
    AulaCalendarEvent,
    AulaCalendarEventLesson,
    AulaCalendarEventLessonParticipant,
    AulaCalendarEventResource,
    AulaCalendarEventTimeSlot,
    AulaCalendarEventTimeSlotEntry,
    AulaCalendarEventTimeSlotEntryAnswer,
    AulaCalendarEventTimeSlotEntryIndex,
    AulaDailyPlan,
    AulaDailyPlanTask,
    AulaEventBooking,
    AulaEventDetail,
    AulaEventInvitation,
    AulaWeeklyPlan,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.websocket_api import all_day_dates, async_child_days

from .fake_aula import CHILD, PARENT, PARENT_AT_SCHOOL, SCHOOL, FakeAula
from .test_calendars import at, event, set_up
from .test_init import DATA


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on past its access token's expiry."""
    # The calendars register their HTTP view, which the running server would no longer take.
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


def _lesson(event_id: int, title: str, start: datetime, end: datetime, **fields: Any) -> AulaCalendarEvent:
    return event(event_id, title, start, end, type="lesson", **fields)


def _task(task_id: int, content: str, **fields: Any) -> AulaDailyPlanTask:
    values: dict[str, Any] = {"author": "JD", "content": content, "group": "3A", "id": task_id, "pill": "Dansk", "type": "task"}
    values.update(fields)
    return AulaDailyPlanTask(**values)


def _plan(*days: AulaDailyPlan) -> AulaWeeklyPlan:
    return AulaWeeklyPlan(date(2026, 12, 28), "Week 53", date(2027, 1, 3), "alma", list(days))


def _meeting(booked_by: int | None) -> AulaCalendarEvent:
    """A meeting over two days, with the second of its two times booked by `booked_by`."""
    times = [
        AulaCalendarEventTimeSlotEntryIndex(start_datetime=at(29, 14), end_datetime=at(29, 14, 15)),
        AulaCalendarEventTimeSlotEntryIndex(start_datetime=at(29, 14, 15), end_datetime=at(29, 14, 30)),
    ]
    answers = [] if booked_by is None else [AulaCalendarEventTimeSlotEntryAnswer(booked_by, 1, booked_by, 1)]
    slot = AulaCalendarEventTimeSlotEntry(answers, at(30, 16), 1, at(29, 8), times)
    return event(
        3,
        "Meeting",
        at(29, 8),
        at(30, 16),
        type="school_home_meeting",
        belongs_to_profiles=[CHILD.id],
        time_slot=AulaCalendarEventTimeSlot([slot]),
    )


def _birthday(name: str, born: date) -> AulaBirthdayEvent:
    return AulaBirthdayEvent(
        institution_profile_id=31, birthday_date=born, institution_code="S1", full_name=name, main_group_name="3A"
    )


async def _subscribe(
    client: MockHAClientWebSocket, entry_id: str, start: str, end: str, child_id: int = CHILD.id
) -> dict[str, Any]:
    """Subscribe to the days, and the first event the subscription sends."""
    await client.send_json_auto_id(
        {"type": "aula_connect/week/subscribe", "entry_id": entry_id, "child_id": child_id, "start": start, "end": end}
    )
    result = await client.receive_json()
    assert result["success"], result
    message = await client.receive_json()
    assert (message["id"], message["type"]) == (result["id"], "event")
    return message["event"]


async def _children(client: MockHAClientWebSocket) -> dict[str, Any]:
    """Subscribe to the children, and the first event the subscription sends, then stop it."""
    await client.send_json_auto_id({"type": "aula_connect/child/subscribe"})
    result = await client.receive_json()
    assert (result["success"], result["result"]) == (True, None), result
    message = await client.receive_json()
    assert (message["id"], message["type"]) == (result["id"], "event")
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": result["id"]})
    assert (await client.receive_json())["success"]
    return message["event"]


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> str:
    await client.send_json_auto_id(message)
    result = await client.receive_json()
    assert not result["success"]
    return result["error"]["code"]


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory, moment: datetime) -> None:
    freezer.move_to(moment)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_the_children_of_every_loaded_entry_are_listed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    second = MockConfigEntry(
        domain=DOMAIN, unique_id="other", title="Aula 2", data={**DATA, "entity_prefix": "Aula 2"}, version=2, minor_version=2
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    listed = await _children(client)
    alma: dict[str, Any] = {"child_id": 11, "first_name": "Alma", "name": "Alma Example", "institution_name": "School", "guardian": "Pat Example", "own": True}
    every = RIGHTS
    # The second is from before its rights, and shares what is unread besides the reading, and
    # changing what is packed.
    before = ["unread", "news_read", "gallery_read", "contacts", "pack_changes"]
    # Aula lists no daily overview of the child, and the presence configurations are read only
    # with the right to report sick.
    facts = {"registers_presence": False, "sick_route": None, "sick_report": None, "vacation_requests_pending": 0, "timetable": None}
    first = {
        "entry_id": _entry_id(hass), **alma, "picture_entity": "image.aula_picture_alma_school", "rights": every, **facts, "sick_route": "aula",
        "sick_report": {"reported": False, "can_report": True, "cannot_report": None, "can_undo": False},
    }
    assert listed == {
        "children": [
            first,
            {"entry_id": second.entry_id, **alma, "picture_entity": "image.aula_2_picture_alma_school", "rights": before, **facts},
        ]
    }

    assert await hass.config_entries.async_unload(second.entry_id)
    assert await _children(client) == {"children": [first]}


async def test_the_children_are_sent_again_as_aula_the_entities_or_the_entries_change_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await client.send_json_auto_id({"type": "aula_connect/child/subscribe"})
    result = await client.receive_json()
    assert (result["success"], result["result"]) == (True, None)
    [alma] = (await client.receive_json())["event"]["children"]
    assert alma["picture_entity"] == "image.aula_picture_alma_school"

    er.async_get(hass).async_update_entity("image.aula_picture_alma_school", new_entity_id="image.alma")
    await hass.async_block_till_done()
    sent = await client.receive_json()
    assert (sent["id"], [child["picture_entity"] for child in sent["event"]["children"]]) == (result["id"], ["image.alma"])

    # A read that changes nothing sends nothing.
    await entry.runtime_data.data_coordinator.async_refresh()
    aula.parent = replace(PARENT, children=[])
    await entry.runtime_data.data_coordinator.async_refresh()
    # The child's entities may go before it is read gone, each sent as it changes.
    sent = await client.receive_json()
    while sent["event"]["children"]:
        sent = await client.receive_json()
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": result["id"]})
    assert (await client.receive_json())["success"]

    await client.send_json_auto_id({"type": "aula_connect/child/subscribe"})
    again = await client.receive_json()
    assert (await client.receive_json())["event"] == {"children": []}
    coordinator = entry.runtime_data.data_coordinator
    assert await hass.config_entries.async_unload(entry.entry_id)
    # The entry unloaded is followed no more.
    coordinator.async_update_listeners()
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": again["id"]})
    assert (await client.receive_json())["success"]


async def test_the_days_are_the_lessons_events_tasks_and_birthdays_aula_was_read_for(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    teacher = AulaCalendarEventLessonParticipant("substituteTeacher", 1, "JD", "Jane Doe")
    nameless = AulaCalendarEventLessonParticipant("primaryTeacher", 2, "", "")
    aula.events[SCHOOL.id] = [
        _lesson(
            1,
            "Math",
            at(29, 9),
            at(29, 10),
            lesson=AulaCalendarEventLesson("L1", AulaLessonStatus.SUBSTITUTE, [teacher, nameless]),
            primary_resource=AulaCalendarEventResource(5, "Room 4"),
        ),
        _lesson(2, "Art", at(28, 8), at(28, 9)),
        event(4, "Trip", at(30, 0), at(31, 0), all_day=True, primary_resource=AulaCalendarEventResource(6, "Zoo"), repeating=True),
        _meeting(SCHOOL.id),
        event(5, "Parents' evening", at(29, 19), at(29, 21), type="parental_meeting"),
        event(6, "Later", at(20, 9, month=1, year=2027), at(20, 10, month=1, year=2027)),
    ]
    aula.weekly_plans = [
        _plan(
            AulaDailyPlan(date(2026, 12, 29), [_task(41, "<p>Pages 4-5</p>", title="Homework")]),
            AulaDailyPlan(date(2026, 12, 28), [_task(42, "Bring boots", type="comment", pill="", author="")]),
            AulaDailyPlan(date(2027, 1, 20), [_task(43, "Later")]),
        )
    ]
    aula.birthdays = [_birthday("Bo Friend", date(2017, 1, 3)), _birthday("Cy Friend", date(2017, 6, 1))]
    await set_up(hass, freezer)
    # What Aula was read for is shown as it was read.
    aula.events = {}
    aula.weekly_plans = []
    aula.birthdays = []

    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")

    assert days == {
        "start": "2026-12-28",
        "end": "2027-01-11",
        "weeks": [{"start": "2026-12-28", "plan": "published"}, {"start": "2027-01-04", "plan": "empty"}],
        "lessons": [
            {
                "id": 2,
                "start": "2026-12-28T08:00:00+01:00",
                "end": "2026-12-28T09:00:00+01:00",
                "title": "Art",
                "teachers": [],
                "location": None,
                "status": "normal",
                "held": True,
                "support": False,
                "subject_key": "art",
            },
            {
                "id": 1,
                "start": "2026-12-29T09:00:00+01:00",
                "end": "2026-12-29T10:00:00+01:00",
                "title": "Math",
                "teachers": ["Jane Doe"],
                "location": "Room 4",
                "status": "substitute",
                "held": True,
                "support": False,
                "subject_key": "math",
            },
        ],
        "events": [
            {
                "id": 3,
                "start": "2026-12-29T14:15:00+01:00",
                "end": "2026-12-29T14:30:00+01:00",
                "all_day": False,
                "title": "Meeting",
                "type": "school_home_meeting",
                "location": "School",
                "occurrence": None,
            },
            {
                "id": 4,
                "start": "2026-12-30",
                "end": "2026-12-31",
                "all_day": True,
                "title": "Trip",
                "type": "event",
                "location": "Zoo",
                "occurrence": "2026-12-30",
            },
        ],
        "tasks": [
            {
                "id": "42",
                "date": "2026-12-28",
                "type": "comment",
                "title": None,
                "content": "Bring boots",
                "subject": "",
                "subject_key": None,
                "group": "3A",
                "author": "",
                "done": False,
            },
            {
                "id": "41",
                "date": "2026-12-29",
                "type": "task",
                "title": "Homework",
                "content": "<p>Pages 4-5</p>",
                "subject": "Dansk",
                "subject_key": "dansk",
                "group": "3A",
                "author": "JD",
                "done": False,
            },
        ],
        "birthdays": [{"date": "2027-01-03", "name": "Bo Friend"}],
        "pack": {(date(2026, 12, 28) + timedelta(days=offset)).isoformat(): [] for offset in range(14)},
        "changes": [],
        "things": [],
        "used": [],
    }


async def test_a_kind_and_a_lesson_status_aula_adds_are_sent_as_unknown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.events[SCHOOL.id] = [
        _lesson(1, "Math", at(29, 9), at(29, 10), lesson=AulaCalendarEventLesson("L1", AulaUnknown("calendar.getEventsByProfileIdsAndResourceIds lessonStatus", "postponed"), [])),
        event(4, "Fair", at(30, 9), at(30, 10), type=AulaUnknown("calendar.getEventsByProfileIdsAndResourceIds type", "fair")),
    ]
    aula.weekly_plans = [_plan(AulaDailyPlan(date(2026, 12, 29), [_task(41, "Sing", type=AulaUnknown("/aulaapi/relatedweekplan/all type", "poll"))]))]
    await set_up(hass, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-04")
    assert [(lesson["status"], lesson["held"]) for lesson in days["lessons"]] == [("unknown", None)]
    assert [item["type"] for item in days["events"]] == ["unknown"]
    assert [task["type"] for task in days["tasks"]] == ["unknown"]


async def test_lessons_are_held_but_cancelled_and_support_is_two_teachers(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    statuses = [None, *AulaLessonStatus, AulaUnknown("calendar.getEventsByProfileIdsAndResourceIds lessonStatus", "moved")]
    statuses.remove(AulaLessonStatus.NORMAL)
    aula.events[SCHOOL.id] = [
        _lesson(index + 1, "IDR", at(29, 8 + index), at(29, 9 + index), lesson=AulaCalendarEventLesson("L1", status, []))
        for index, status in enumerate(statuses)
    ] + [_lesson(9, "2Lær", at(30, 8), at(30, 9))]
    aula.weekly_plans = [_plan(AulaDailyPlan(date(2026, 12, 29), [_task(41, "Read", pill="Dansk"), _task(42, "Hi", pill="")]))]
    await set_up(hass, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-04")
    assert [(lesson["status"], lesson["held"], lesson["support"], lesson["subject_key"]) for lesson in days["lessons"]] == [
        ("normal", True, False, "idræt"),
        ("substitute", True, False, "idræt"),
        ("cancelled", False, False, "idræt"),
        ("absent", True, False, "idræt"),
        ("to_be_deleted", True, False, "idræt"),
        ("will_be_updated", True, False, "idræt"),
        ("unknown", None, False, "idræt"),
        ("normal", True, True, "2lærere"),
    ]
    assert [task["subject_key"] for task in days["tasks"]] == ["dansk", None]


async def test_week_plan_status(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.weekly_plans = [_plan(AulaDailyPlan(date(2026, 12, 29), [_task(41, "Read")]))]
    await set_up(hass, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-30", "2027-01-11")
    assert days["weeks"] == [{"start": "2026-12-28", "plan": "published"}, {"start": "2027-01-04", "plan": "empty"}]
    assert "week_plan" not in days
    with patch.object(aula, "get_weekly_plans", side_effect=ConnectionError("down")):
        days = await _subscribe(client, _entry_id(hass), "2027-01-11", "2027-01-18")
    assert (days["weeks"], days["tasks"]) == ([{"start": "2027-01-11", "plan": None}], None)
    aula.widgets = set()
    await hass.config_entries.async_reload(_entry_id(hass))
    assert [(await client.receive_json())["event"] for _ in range(2)] == [{"ended": True}] * 2
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-04")
    assert days["weeks"] == [{"start": "2026-12-28", "plan": "none"}]


async def test_the_days_asked_keep_their_tasks_where_only_the_rest_of_their_weeks_cannot_be_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.weekly_plans = [AulaWeeklyPlan(date(2027, 1, 11), "Week 2", date(2027, 1, 17), "alma", [AulaDailyPlan(date(2027, 1, 12), [_task(41, "Read")])])]
    await set_up(hass, freezer)
    freezer.move_to(at(30, 10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    with patch.object(aula, "get_weekly_plans", side_effect=ConnectionError("down")):
        days = await async_child_days(hass.config_entries.async_entries(DOMAIN)[0], CHILD, (date(2027, 1, 11), date(2027, 1, 13)))
    assert (days["weeks"], [task["id"] for task in days["tasks"]]) == ([{"start": "2027-01-11", "plan": None}], ["41"])


async def test_a_meeting_not_yet_booked_or_without_times_to_book_spans_its_days(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.events[SCHOOL.id] = [
        _meeting(None),
        event(4, "Talk", at(31, 8), at(31, 9), type="parental_meeting", belongs_to_profiles=[CHILD.id]),
    ]
    await set_up(hass, freezer)

    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-04")

    assert [(item["title"], item["start"], item["end"], item["location"]) for item in days["events"]] == [
        ("Meeting", "2026-12-29T08:00:00+01:00", "2026-12-30T16:00:00+01:00", None),
        ("Talk", "2026-12-31T08:00:00+01:00", "2026-12-31T09:00:00+01:00", None),
    ]


async def test_days_aula_was_not_read_for_are_read_now(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    across = event(7, "Camp", at(27, 12), at(28, 12))
    aula.events[SCHOOL.id] = [across, _lesson(1, "Math", at(29, 9), at(29, 10))]
    aula.weekly_plans = [_plan(AulaDailyPlan(date(2026, 12, 29), [_task(41, "Read")]))]
    await set_up(hass, freezer)
    aula.events[SCHOOL.id] = [
        across,
        _lesson(8, "Music", at(22, 9), at(22, 10)),
        _lesson(9, "Not read yet", at(30, 9), at(30, 10)),
    ]
    aula.weekly_plans = [
        AulaWeeklyPlan(date(2026, 12, 21), "Week 52", date(2026, 12, 27), "alma", [
            AulaDailyPlan(date(2026, 12, 22), [_task(44, "Sing")]),
        ]),
        _plan(AulaDailyPlan(date(2026, 12, 29), [_task(45, "Not read yet")])),
    ]
    aula.birthdays = [_birthday("Di Friend", date(2018, 12, 23))]

    days = await _subscribe(client, _entry_id(hass), "2026-12-21", "2027-01-04")

    assert [(lesson["id"], lesson["title"]) for lesson in days["lessons"]] == [(8, "Music"), (1, "Math")]
    assert [item["title"] for item in days["events"]] == ["Camp"]
    assert [task["content"] for task in days["tasks"]] == ["Sing", "Read"]
    assert days["birthdays"] == [{"date": "2026-12-23", "name": "Di Friend"}]


async def test_a_birthday_on_the_29th_of_february_is_on_the_28th_outside_a_leap_year(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.birthdays = [_birthday("Bo Friend", date(2016, 2, 29))]

    days = await _subscribe(client, _entry_id(hass), "2027-02-22", "2027-03-08")

    assert days["birthdays"] == [{"date": "2027-02-28", "name": "Bo Friend"}]


async def test_an_institution_without_weekly_plans_has_no_tasks_or_birthdays(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.widgets = set()
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    aula.weekly_plans = [_plan(AulaDailyPlan(date(2026, 12, 29), [_task(41, "Read")]))]
    aula.birthdays = [_birthday("Bo Friend", date(2017, 1, 3))]
    await set_up(hass, freezer)

    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")

    assert [lesson["title"] for lesson in days["lessons"]] == ["Math"]
    assert (days["weeks"], days["tasks"], days["birthdays"]) == ([{"start": "2026-12-28", "plan": "none"}, {"start": "2027-01-04", "plan": "none"}], [], [])


async def test_days_aula_cannot_be_read_for_are_left_empty_and_said_so_once(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    down = ConnectionError("down")
    with (
        patch.object(aula, "get_calendar_events", side_effect=down),
        patch.object(aula, "get_weekly_plans", side_effect=down),
        patch.object(aula, "get_birthday_events", side_effect=down),
    ):
        await set_up(hass, freezer)
        days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")

    assert (days["lessons"], days["events"], days["tasks"], days["birthdays"], days["pack"]) == (None, None, None, None, None)
    for what in ("events", "weekly plans", "birthdays"):
        assert caplog.text.count(f"Aula could not read the {what} for the period: down") == 1


async def test_days_whose_login_aula_no_longer_accepts_ask_to_log_in_again_and_are_sent_as_not_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    await set_up(hass, freezer)

    with patch.object(aula, "get_calendar_events", side_effect=AulaCredentialError("expired")):
        days = await _subscribe(client, _entry_id(hass), "2026-12-21", "2027-01-04")
    await hass.async_block_till_done()

    assert (days["lessons"], days["events"]) == (None, None)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow.get("context", {}).get("source") for flow in flows] == ["reauth"]


async def test_the_days_are_sent_again_when_aula_is_read_anew_for_the_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    await set_up(hass, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")
    assert [lesson["title"] for lesson in days["lessons"]] == ["Math"]
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10)), _lesson(2, "Gym", at(30, 9), at(30, 10))]

    # Neither a refresh with nothing due nor one that fails sends anything.
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.calendar_coordinator
    await coordinator.async_refresh()
    with patch.object(aula, "login", side_effect=ConnectionError("down")):
        await coordinator.async_refresh()
    await _poll(hass, freezer, at(29, 10, 1))

    message = await client.receive_json()
    assert message["type"] == "event"
    assert [lesson["title"] for lesson in message["event"]["lessons"]] == ["Math", "Gym"]


async def test_days_aula_is_read_anew_for_while_they_are_first_read_are_sent_again_once_answered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    read = aula.get_calendar_events
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(institutions: list[Any], start: datetime, end: datetime) -> list[Any]:
        found = await read(institutions, start, end)
        if start.date() >= date(2027, 3, 1):
            entered.set()
            await release.wait()
        return found

    with patch.object(aula, "get_calendar_events", side_effect=held):
        await client.send_json_auto_id(
            {"type": "aula_connect/week/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2027-03-01", "end": "2027-03-08"}
        )
        await entered.wait()
        aula.events[SCHOOL.id] = [_lesson(2, "Gym", datetime(2027, 3, 2, 9, tzinfo=at(29, 9).tzinfo), datetime(2027, 3, 2, 10, tzinfo=at(29, 9).tzinfo))]
        freezer.move_to(at(29, 10, 1))
        await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.calendar_coordinator.async_refresh()
        release.set()
        result = await client.receive_json()
        assert result["success"], result
        assert (await client.receive_json())["event"]["lessons"] == []
        await hass.async_block_till_done()
        await client.send_json_auto_id({"type": "ping"})
        again = await client.receive_json()
    assert again["type"] == "event", again
    assert [lesson["title"] for lesson in again["event"]["lessons"]] == ["Gym"]


async def test_unsubscribing_stops_the_days_being_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")
    subscription = 1

    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": subscription})
    assert (await client.receive_json())["success"]
    await _poll(hass, freezer, at(29, 10, 1))

    await client.send_json_auto_id({"type": "aula_connect/child/subscribe"})
    message = await client.receive_json()
    assert (message["type"], message["id"]) == ("result", 3)


async def test_a_user_who_is_not_an_administrator_can_read_the_days(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    assert await async_setup_component(hass, "calendar", {})
    # Connected before the clock is moved on past the access token's expiry.
    client = await hass_ws_client(hass, hass_read_only_access_token)
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    await set_up(hass, freezer)

    assert len((await _children(client))["children"]) == 1
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")
    assert [lesson["title"] for lesson in days["lessons"]] == ["Math"]


async def test_no_token_mitid_user_id_or_unilogin_is_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    child = replace(CHILD, user_id="unilogin-secret")
    aula.parent = replace(PARENT, children=[child], user_id="parent-unilogin-secret")
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    aula.weekly_plans = [
        AulaWeeklyPlan(date(2026, 12, 28), "Week 53", date(2027, 1, 3), "unilogin-secret", [
            AulaDailyPlan(date(2026, 12, 29), [_task(41, "Read")]),
        ])
    ]
    aula.birthdays = [_birthday("Bo Friend", date(2017, 1, 3))]
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(at(28, 10))
    secrets = {
        "mitid_username": "mitid-user-secret",
        "access_token": "access-token-secret",
        "refresh_token": "refresh-token-secret",
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="account",
        title="Aula",
        data={**DATA, **secrets, "entity_prefix": "Aula"},
        version=2,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    children = await _children(client)
    days = await _subscribe(client, entry.entry_id, "2026-12-28", "2027-01-11")

    assert days["lessons"] and days["tasks"] and days["birthdays"]
    sent = json.dumps([children, days])
    assert "secret" not in sent


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-12-28", "2026-12-28"),
        ("2026-12-28", "2026-12-27"),
        ("2026-12-28", "2027-01-19"),
        ("2026-12-28", "28-12-2026"),
        ("2026-12-28", 20261228),
    ],
)
async def test_a_period_that_is_not_one_to_21_days_is_refused(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    start: str,
    end: Any,
) -> None:
    await set_up(hass, freezer)
    message = {"type": "aula_connect/week/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id}
    assert await _error(client, {**message, "start": start, "end": end}) == "invalid_format"


async def test_a_period_of_21_days_is_accepted(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-18")
    assert (days["start"], days["end"]) == ("2026-12-28", "2027-01-18")


async def test_a_subscription_without_a_child_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    message = {"type": "aula_connect/week/subscribe", "entry_id": _entry_id(hass), "start": "2026-12-28", "end": "2027-01-04"}
    assert await _error(client, message) == "invalid_format"


@pytest.mark.parametrize(("entry_id", "child_id"), [("no such entry", CHILD.id), (None, 99)])
async def test_an_unknown_entry_or_child_is_not_found(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    entry_id: str | None,
    child_id: int,
) -> None:
    await set_up(hass, freezer)
    message = {
        "type": "aula_connect/week/subscribe",
        "entry_id": entry_id or _entry_id(hass),
        "child_id": child_id,
        "start": "2026-12-28",
        "end": "2027-01-04",
    }
    assert await _error(client, message) == "not_found"


async def test_an_unloaded_entry_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    assert await hass.config_entries.async_unload(entry_id)
    message = {
        "type": "aula_connect/week/subscribe",
        "entry_id": entry_id,
        "child_id": CHILD.id,
        "start": "2026-12-28",
        "end": "2027-01-04",
    }
    assert await _error(client, message) == "not_found"


async def test_unloading_the_entry_ends_the_subscription_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")

    assert await hass.config_entries.async_unload(_entry_id(hass))
    await hass.async_block_till_done()

    assert await client.receive_json() == {"id": 1, "type": "event", "event": {"ended": True}}
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]


async def test_reloading_the_entry_ends_the_subscription_and_a_new_one_follows_the_reloaded_entry(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    await set_up(hass, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")

    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()

    assert await client.receive_json() == {"id": 1, "type": "event", "event": {"ended": True}}
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")
    assert [lesson["title"] for lesson in days["lessons"]] == ["Math"]
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10)), _lesson(2, "Gym", at(30, 9), at(30, 10))]
    await _poll(hass, freezer, at(29, 10, 1))
    message = await client.receive_json()
    assert message["id"] == 2
    assert [lesson["title"] for lesson in message["event"]["lessons"]] == ["Math", "Gym"]


async def test_a_child_gone_from_aula_is_sent_no_more_until_the_subscription_ends(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-11")
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator

    aula.parent = replace(PARENT, children=[])
    await coordinator.async_refresh()
    aula.events[SCHOOL.id] = [_lesson(1, "Math", at(29, 9), at(29, 10))]
    await entry.runtime_data.calendar_coordinator.async_refresh()
    await hass.async_block_till_done()

    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    assert await _children(client) == {"children": []}


@pytest.mark.parametrize(
    ("start", "end", "days"),
    [
        (at(30, 0), at(31, 0), (date(2026, 12, 30), date(2026, 12, 31))),
        (at(30, 0), at(30, 23, 59), (date(2026, 12, 30), date(2026, 12, 31))),
        (at(30, 0), at(30, 0), (date(2026, 12, 30), date(2026, 12, 31))),
        (at(29, 23), at(31, 23), (date(2026, 12, 29), date(2027, 1, 1))),
    ],
    ids=["midnight to midnight", "ends before midnight", "no length", "two days and a bit"],
)
async def test_an_all_day_event_covers_whole_local_days(
    hass: HomeAssistant, start: datetime, end: datetime, days: tuple[date, date]
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    assert all_day_dates(start, end) == days


def event_detail(**fields: Any) -> AulaEventDetail:
    values: dict[str, Any] = {
        "id": 3,
        "title": "Meeting",
        "type": "school_home_meeting",
        "all_day": False,
        "start_datetime": at(29, 8),
        "end_datetime": at(30, 16),
        "description_html": "<p>Bring the <b>book</b></p>",
        "institution_name": "School",
        "location": None,
        "creator_name": "Jane Doe",
        "creator_role": "teacher",
        "co_organizer_names": ["John Roe"],
        "invited_group_names": ["3A"],
        "invitations": [
            AulaEventInvitation(PARENT_AT_SCHOOL.id, AulaEventResponse.ACCEPTED, at(20, 10)),
            AulaEventInvitation(99, AulaEventResponse.WAITING, None),
            AulaEventInvitation(98, AulaEventResponse.DECLINED, at(21, 9)),
        ],
        "response_required": True,
        "response_deadline": at(25, 23),
        "deadline_exceeded": True,
        "attachment_count": 2,
        "private": False,
        "deleted": False,
        "bookings": [
            AulaEventBooking(77, 98, AulaCalendarEventTimeSlotEntryIndex(start_datetime=at(29, 14), end_datetime=at(29, 14, 15)), "Room 1"),
            AulaEventBooking(CHILD.id, PARENT_AT_SCHOOL.id, AulaCalendarEventTimeSlotEntryIndex(start_datetime=at(29, 14, 15), end_datetime=at(29, 14, 30)), "Room 4"),
        ],
    }
    values.update(fields)
    return AulaEventDetail(**values)


async def _event(client: MockHAClientWebSocket, entry_id: str, event_id: int = 3, child_id: int = CHILD.id) -> dict[str, Any]:
    await client.send_json_auto_id({"type": "aula_connect/event/get", "entry_id": entry_id, "child_id": child_id, "event_id": event_id})
    return await client.receive_json()


async def test_an_event_tells_its_details_the_guardian_s_answer_and_the_child_s_time_but_no_one_else_s(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = event_detail()
    await set_up(hass, freezer)
    result = await _event(client, _entry_id(hass))
    assert result["success"], result
    assert result["result"] == {"event": {
        "id": 3,
        "title": "Meeting",
        "type": "school_home_meeting",
        "all_day": False,
        "start": at(29, 8).isoformat(),
        "end": at(30, 16).isoformat(),
        "description": "<p>Bring the <b>book</b></p>",
        "location": None,
        "institution_name": "School",
        "creator": {"name": "Jane Doe", "role": "teacher"},
        "co_organizers": ["John Roe"],
        "invited_groups": ["3A"],
        "invited_count": 3,
        "answered_count": 2,
        "response_required": True,
        "deadline": at(25, 23).isoformat(),
        "deadline_passed": True,
        "answer": "accepted",
        "answered": True,
        "answered_at": at(20, 10).isoformat(),
        "can_answer": False,
        "awaits_answer": False,
        "overdue": False,
        "answer_options": ["accepted", "declined"],
        "participants": None,
        "series": None,
        "meeting": None,
        "booked": {"start": at(29, 14, 15).isoformat(), "end": at(29, 14, 30).isoformat(), "location": "Room 4"},
        "children": [],
        "attachment_count": 2,
        "private": False,
        "deleted": False,
    }}
    assert "Room 1" not in json.dumps(result)


async def test_an_event_tells_which_of_the_entry_s_children_aula_lists_as_invited_without_a_child_asked_for(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    detail = event_detail()
    aula.event_details[3] = replace(detail, invitations=[*detail.invitations, AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None)])
    aula.event_details[4] = event_detail(id=4)
    await set_up(hass, freezer)
    await client.send_json_auto_id({"type": "aula_connect/event/get", "entry_id": _entry_id(hass), "event_id": 3})
    result = (await client.receive_json())["result"]["event"]
    booked = {"start": at(29, 14, 15).isoformat(), "end": at(29, 14, 30).isoformat(), "location": "Room 4"}
    assert (result["booked"], result["children"]) == (None, [{"child_id": CHILD.id, "booked": booked, "needs_booking": False}])
    await client.send_json_auto_id({"type": "aula_connect/event/get", "entry_id": _entry_id(hass), "event_id": 4})
    assert (await client.receive_json())["result"]["event"]["children"] == []


async def test_an_event_asked_with_a_null_child_is_read_as_without_a_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    detail = event_detail()
    aula.event_details[3] = replace(detail, invitations=[*detail.invitations, AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None)])
    await set_up(hass, freezer)
    await client.send_json_auto_id({"type": "aula_connect/event/get", "entry_id": _entry_id(hass), "event_id": 3, "child_id": None})
    result = await client.receive_json()
    assert result["success"], result
    assert result["result"]["event"]["booked"] is None
    assert [child["child_id"] for child in result["result"]["event"]["children"]] == [CHILD.id]


async def test_an_all_day_event_without_a_creator_answer_or_time_tells_its_days(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = event_detail(
        all_day=True, start_datetime=at(30, 0), end_datetime=at(31, 0), creator_name="", invitations=[], bookings=[], response_deadline=None
    )
    await set_up(hass, freezer)
    result = (await _event(client, _entry_id(hass)))["result"]["event"]
    first, after = all_day_dates(at(30, 0), at(31, 0))
    assert (result["start"], result["end"]) == (first.isoformat(), after.isoformat())
    assert (result["creator"], result["answer"], result["answered_at"], result["booked"], result["deadline"]) == (None, None, None, None, None)
    assert (result["invited_count"], result["answered_count"]) == (0, 0)


async def test_an_invitation_answered_with_a_value_aula_connect_does_not_know_is_not_counted_answered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    unknown = AulaUnknown("calendar.getEventById responseType", "maybe")
    aula.event_details[3] = event_detail(invitations=[*event_detail().invitations, AulaEventInvitation(97, unknown, at(21, 10))])
    await set_up(hass, freezer)
    result = (await _event(client, _entry_id(hass)))["result"]["event"]
    assert (result["invited_count"], result["answered_count"]) == (4, 2)


async def test_an_event_of_an_unknown_child_or_entry_or_one_aula_does_not_have_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    for entry_id, child_id in ((_entry_id(hass), 999), ("no-such-entry", CHILD.id)):
        result = await _event(client, entry_id, child_id=child_id)
        assert result["error"]["code"] == "not_found"
    assert (await _event(client, _entry_id(hass), event_id=404))["error"]["code"] == "not_found"


async def test_an_event_aula_cannot_be_read_for_says_so_without_a_token(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_error = ConnectionError("down at https://www.aula.dk/api/v25?access_token=secret-token")
    await set_up(hass, freezer)
    result = await _event(client, _entry_id(hass))
    assert result["error"]["code"] == "home_assistant_error"
    assert "secret-token" not in result["error"]["message"]
