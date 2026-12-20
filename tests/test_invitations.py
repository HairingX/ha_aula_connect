"""Tests of answering an invitation and booking, moving and declining a meeting's time, through the
websocket API and the actions."""

from __future__ import annotations

from aula_connect.api.models.module import AulaEventResponse
from datetime import date
from typing import Any

from unittest.mock import AsyncMock, patch

import pytest
from aula_connect.api.aula_errors import TimeSlotTakenError, WriteUnconfirmedError
from aula_connect.api.models.aula_event_detail_models import AulaEventInvitation, AulaEventTime, AulaEventTimeSlot
from aula_connect.api.models.aula_notification_models import AulaPostSharedWithMeNotification
from aula_connect.api.models.module import AulaCalendarEventTimeSlotEntryIndex, AulaEventBooking
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.family_actions import event_details
from custom_components.aula_connect.notifications import occurrence_of
from custom_components.aula_connect.unsettled import unsettled_of

from .fake_aula import CHILD, PARENT_AT_SCHOOL, FakeAula
from .test_calendars import at, set_up, without
from .test_family_entities import invitation, note
from .test_websocket_api import event_detail
from .keys import send_keyed
from .targets import targeted


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, **fields: Any) -> dict[str, Any]:
    await send_keyed(client, {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), **fields})
    return await client.receive_json()


async def _result(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, **fields: Any) -> Any:
    answer = await _ask(client, hass, command, **fields)
    assert answer["success"], answer
    return answer["result"]


async def _event(client: MockHAClientWebSocket, hass: HomeAssistant, **fields: Any) -> Any:
    return (await _result(client, hass, "event/get", **fields))["event"]


async def _error(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, **fields: Any) -> dict[str, str]:
    answer = await _ask(client, hass, command, **fields)
    assert not answer["success"], answer
    return answer["error"]


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    return await hass.services.async_call(DOMAIN, service, targeted(hass, service, {"config_entry_id": _entry_id(hass), **data}), blocking=True, return_response=True)


def _guardian(response: AulaEventResponse = AulaEventResponse.WAITING, **fields: Any) -> AulaEventInvitation:
    return AulaEventInvitation(PARENT_AT_SCHOOL.id, response, None, role="guardian", **fields)


def party(**fields: Any) -> Any:
    """An open invitation to a repeating event that asks how many come."""
    values: dict[str, Any] = {
        "type": "event",
        "deadline_exceeded": False,
        "bookings": [],
        "invitations": [_guardian(AulaEventResponse.ACCEPTED, adults=2, children=1)],
        "asks_participants": True,
        "max_participants": 30,
        "actual_participants": 12,
        "repeating": True,
        "can_answer_for_series": True,
    }
    values.update(fields)
    return event_detail(**values)


def _meeting(**fields: Any) -> Any:
    """An open meeting with two times, the first booked for the child."""
    values: dict[str, Any] = {
        "deadline_exceeded": False,
        "bookings": [],
        "invitations": [_guardian(), AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None, role="child")],
        "has_time_slots": True,
        "participants_per_time": 1,
        "time_slots": [
            AulaEventTimeSlot(
                4,
                [
                    AulaEventTime(0, at(29, 14), at(29, 14, 15), 0, False, [CHILD.id]),
                    AulaEventTime(1, at(29, 14, 15), at(29, 14, 30), 1, False),
                    AulaEventTime(2, at(29, 14, 30), at(29, 14, 45), 0, True),
                ],
                "Room 4",
            )
        ],
    }
    values.update(fields)
    return event_detail(**values)


def _time(index: int, start: int, free: int, blocked: bool = False, own: bool = False, bookable: bool = False) -> dict[str, Any]:
    return {
        "slot_id": 4,
        "index": index,
        "start": at(29, 14, start).isoformat(),
        "end": at(29, 14, start + 15).isoformat(),
        "location": "Room 4",
        "free": free,
        "blocked": blocked,
        "own": own,
        "bookable": bookable,
    }


async def test_an_invitation_tells_whether_it_may_be_answered_how_many_may_come_and_the_occurrence_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = party()
    await set_up(hass, freezer)
    result = await _event(client, hass, event_id=3, occurrence="2026-12-29")
    assert aula.occurrences == [date(2026, 12, 29)]
    assert (result["can_answer"], result["answer_options"], result["meeting"]) == (True, ["accepted", "declined"], None)
    assert result["participants"] == {"max": 30, "taken": 12, "max_answer": 21, "adult_count": 2, "child_count": 1}
    assert result["series"] == {"occurrence": "2026-12-29", "can_answer_series": True}
    await _event(client, hass, event_id=3)
    assert aula.occurrences[-1] is None


@pytest.mark.parametrize(
    ("fields", "participants"),
    [
        ({"max_participants": None, "actual_participants": None, "invitations": []}, {"max": None, "taken": None, "max_answer": None, "adult_count": None, "child_count": None}),
        ({"max_participants": 0, "invitations": [_guardian()]}, {"max": None, "taken": 12, "max_answer": None, "adult_count": None, "child_count": None}),
        ({"max_participants": 10, "invitations": [_guardian(AulaEventResponse.DECLINED, adults=1)]}, {"max": 10, "taken": 12, "max_answer": 0, "adult_count": 1, "child_count": None}),
        ({"max_participants": 15, "actual_participants": None, "invitations": [_guardian(AulaEventResponse.ACCEPTED, adults=1)]}, {"max": 15, "taken": None, "max_answer": 15, "adult_count": 1, "child_count": None}),
    ],
)
async def test_the_room_left_counts_back_the_guardian_s_own_acceptance_and_never_goes_below_none_or_above_the_most(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    fields: dict[str, Any], participants: dict[str, Any],
) -> None:
    aula.event_details[3] = party(**fields)
    await set_up(hass, freezer)
    assert (await _event(client, hass, event_id=3))["participants"] == participants


@pytest.mark.parametrize(
    "fields",
    [
        {"invitations": []},
        {"deadline_exceeded": True},
        {"deleted": True},
    ],
)
async def test_an_invitation_not_the_guardian_s_past_its_deadline_or_deleted_cannot_be_answered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any]
) -> None:
    aula.event_details[3] = party(**fields)
    await set_up(hass, freezer)
    assert (await _event(client, hass, event_id=3))["can_answer"] is False


async def test_an_event_that_asks_nothing_and_does_not_repeat_tells_neither(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = party(asks_participants=False, repeating=False)
    await set_up(hass, freezer)
    result = await _event(client, hass, event_id=3)
    assert (result["participants"], result["series"]) == (None, None)


async def test_a_meeting_tells_its_times_as_they_concern_the_child_and_is_booked_not_answered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = _meeting()
    await set_up(hass, freezer)
    result = await _event(client, hass, event_id=3, child_id=CHILD.id)
    assert result["can_answer"] is False
    assert result["meeting"] == {
        "can_book": True,
        "per_time": 1,
        "times": [_time(0, 0, 0, own=True), _time(1, 15, 1, bookable=True), _time(2, 30, 0, blocked=True)],
    }
    without_child = await _event(client, hass, event_id=3)
    assert without_child["meeting"] == {"can_book": False, "per_time": 1, "times": [_time(0, 0, 0), _time(1, 15, 1), _time(2, 30, 0, blocked=True)]}


@pytest.mark.parametrize(
    "fields",
    [
        {"invitations": [AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None, role="child")]},
        {"invitations": [AulaEventInvitation(PARENT_AT_SCHOOL.id, AulaEventResponse.WAITING, None, role="child"), AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None, role="child")]},
        {"invitations": [_guardian()]},
        {"deadline_exceeded": True},
        {"deleted": True},
    ],
)
async def test_a_meeting_s_time_is_not_offered_for_a_child_not_invited_by_one_invited_as_a_child_or_once_closed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any]
) -> None:
    aula.event_details[3] = _meeting(**fields)
    await set_up(hass, freezer)
    assert (await _event(client, hass, event_id=3, child_id=CHILD.id))["meeting"]["can_book"] is False


async def test_an_invitation_is_answered_and_a_meeting_s_time_booked_moved_and_declined_once_each(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = _meeting()
    aula.event_details[5] = party(id=5)
    await set_up(hass, freezer)
    answered = await _result(client, hass, "event/answer", event_id=5, answer="accepted", occurrence="2026-12-29", adult_count=2, child_count=0)
    assert answered == {"after_error": False}
    assert await _result(client, hass, "event/answer", event_id=5, answer="declined") == {"after_error": False}
    assert await _result(client, hass, "meeting/book", event_id=3, child_id=CHILD.id, slot_id=4, index=1) == {"after_error": False}
    assert await _result(client, hass, "meeting/move", event_id=3, child_id=CHILD.id, slot_id=4, index=1) == {"after_error": False}
    assert await _result(client, hass, "meeting/decline", event_id=3, child_id=CHILD.id, slot_id=4, index=0) == {"after_error": False}
    assert await _result(client, hass, "meeting/decline", event_id=3, child_id=CHILD.id) == {"after_error": False}
    assert aula.writes == [
        ("answer_event", (5, "accepted", date(2026, 12, 29), 2, 0)),
        ("answer_event", (5, "declined", None, None, None)),
        ("book_meeting_time", (3, CHILD.id, 4, 1)),
        ("move_meeting_time", (3, CHILD.id, 4, 1)),
        ("decline_meeting", (3, CHILD.id)),
        ("decline_meeting", (3, CHILD.id)),
    ]


async def test_the_actions_answer_book_move_and_decline_as_the_websocket_commands_do(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.event_details[3] = _meeting()
    aula.event_details[5] = party(id=5)
    await set_up(hass, freezer)
    answer = {"event_id": 5, "answer": "accepted", "occurrence": "2026-12-29", "adult_count": "1", "child_count": 2}
    assert await _call(hass, "answer_event", answer) == {"after_error": False}
    time = {"event_id": 3, "child_id": CHILD.id, "slot_id": 4, "index": 1}
    assert await _call(hass, "book_meeting_time", time) == {"after_error": False}
    assert await _call(hass, "move_meeting_time", time) == {"after_error": False}
    assert await _call(hass, "decline_meeting", {"event_id": 3, "child_id": CHILD.id, "index": 0}) == {"after_error": False}
    assert aula.writes == [
        ("answer_event", (5, "accepted", date(2026, 12, 29), 1, 2)),
        ("book_meeting_time", (3, CHILD.id, 4, 1)),
        ("move_meeting_time", (3, CHILD.id, 4, 1)),
        ("decline_meeting", (3, CHILD.id)),
    ]
    with pytest.raises(ServiceValidationError) as missing:
        await _call(hass, "book_meeting_time", {**time, "child_id": 99})
    assert missing.value.translation_key == "service_device_not_found"
    assert len(aula.writes) == 4


@pytest.mark.parametrize(
    ("named", "code"),
    [
        ({"slot_id": 4, "index": 1}, "service_validation_error"),
        ({"slot_id": 5}, "service_validation_error"),
        ({"slot_id": 4}, None),
    ],
)
async def test_a_meeting_is_declined_only_by_the_time_booked_for_the_child_where_one_is_named(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    named: dict[str, int], code: str | None,
) -> None:
    aula.event_details[3] = _meeting()
    await set_up(hass, freezer)
    answer = await _ask(client, hass, "meeting/decline", event_id=3, child_id=CHILD.id, **named)
    if code is None:
        assert answer["result"] == {"after_error": False}
        assert aula.writes == [("decline_meeting", (3, CHILD.id))]
    else:
        assert (answer["success"], answer["error"]["code"]) == (False, code)
        assert "may" not in answer["error"]["message"] and aula.writes == []


async def test_a_meeting_not_booked_for_the_child_or_not_there_is_not_declined_by_a_time_named(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    detail = _meeting()
    detail.time_slots[0].times[0].booked_for = []
    aula.event_details[3] = detail
    await set_up(hass, freezer)
    assert (await _error(client, hass, "meeting/decline", event_id=3, child_id=CHILD.id, slot_id=4, index=0))["code"] == "service_validation_error"
    assert (await _error(client, hass, "meeting/decline", event_id=8, child_id=CHILD.id, slot_id=4, index=0))["code"] == "not_found"
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "decline_meeting", {"event_id": 3, "child_id": CHILD.id, "slot_id": 4, "index": 0})
    assert refused.value.translation_key == "meeting_time_not_booked"
    assert aula.writes == []


async def test_a_time_taken_meanwhile_says_so_and_one_refused_before_sending_says_nothing_was_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[5] = party(id=5)
    await set_up(hass, freezer)
    time = {"event_id": 3, "child_id": CHILD.id, "slot_id": 4, "index": 1}
    aula.error = TimeSlotTakenError("The time is taken")
    taken_now = await _error(client, hass, "meeting/book", **time)
    assert (taken_now["code"], taken_now["message"]) == ("slot_taken", "The time is taken, and was not booked; choose another")
    with pytest.raises(ServiceValidationError) as taken:
        await _call(hass, "move_meeting_time", time)
    assert taken.value.translation_key == "slot_taken"
    aula.error = ValueError("The deadline has passed")
    late = await _error(client, hass, "event/answer", event_id=5, answer="declined")
    assert (late["code"], late["message"]) == ("service_validation_error", "Not sent: The deadline has passed")
    aula.error = ConnectionError("down")
    reads = len(aula.reads)
    with pytest.raises(HomeAssistantError) as unreached:
        await _call(hass, "answer_event", {"event_id": 5, "answer": "accepted", "adult_count": 1})
    assert (unreached.value.translation_key, unreached.value.translation_placeholders) == ("not_sent", {"error": "down"})
    assert aula.reads[reads:] == ["get_event"]
    aula.error = WriteUnconfirmedError("down")
    error = await _error(client, hass, "meeting/decline", event_id=3, child_id=CHILD.id)
    [declined] = unsettled_of(hass).changes
    assert (error["code"], error["message"]) == ("outcome_unknown", "Aula is not answering now, so whether it was done cannot be seen")
    assert error["translation_placeholders"] == {"unsettled_id": declined["id"]}
    # Read to be answered, then unreadable when it is read back.
    with patch.object(aula, "get_event", AsyncMock(side_effect=[aula.event_details[5], ConnectionError("down")])), pytest.raises(HomeAssistantError) as failed:
        await _call(hass, "answer_event", {"event_id": 5, "answer": "declined"})
    assert not isinstance(failed.value, ServiceValidationError)
    [_, answered] = unsettled_of(hass).changes
    assert (failed.value.translation_key, failed.value.translation_placeholders) == ("outcome_unknown", {"unsettled_id": answered["id"]})
    assert [method for method, _ in aula.writes] == ["book_meeting_time", "move_meeting_time", "answer_event", "answer_event", "decline_meeting", "answer_event"]


@pytest.mark.parametrize(
    "fields",
    [
        {"answer": "tentative"},
        {"answer": "accepted", "adult_count": 21},
        {"answer": "accepted", "child_count": -1},
        {"answer": "accepted", "occurrence": "29-12-2026"},
    ],
)
async def test_an_answer_aula_s_portal_would_not_send_is_refused_before_anything_is_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    assert (await _error(client, hass, "event/answer", event_id=5, **fields))["code"] == "invalid_format"
    assert aula.writes == []


@pytest.mark.parametrize(
    ("service", "command", "fields"),
    [
        ("answer_event", "event/answer", {"event_id": 5, "answer": "accepted"}),
        ("book_meeting_time", "meeting/book", {"event_id": 3, "child_id": CHILD.id, "slot_id": 4, "index": 1}),
        ("move_meeting_time", "meeting/move", {"event_id": 3, "child_id": CHILD.id, "slot_id": 4, "index": 1}),
        ("decline_meeting", "meeting/decline", {"event_id": 3, "child_id": CHILD.id}),
    ],
)
async def test_answering_and_booking_the_options_do_not_allow_is_refused_by_the_action_and_the_websocket_command_alike(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    service: str, command: str, fields: dict[str, Any],
) -> None:
    await set_up(hass, freezer, options=without("event_answers"))
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, service, fields)
    assert refused.value.translation_key == "right_missing"
    assert (await _error(client, hass, command, **fields))["code"] == "not_allowed"
    assert aula.writes == []


async def test_after_an_answer_the_calendar_and_the_notifications_are_read_again_and_the_kept_event_anew(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[5] = party(id=5)
    aula.notifications = [invitation("5")]
    await set_up(hass, freezer)
    await _result(client, hass, "notification/list", kind="calendar")
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert set(entry.runtime_data.unread_events) == {(5, None)}
    calendar_reads = aula.calendar_reads
    aula.reads.clear()
    await _result(client, hass, "event/answer", event_id=5, answer="accepted", adult_count=1, child_count=1)
    assert entry.runtime_data.unread_events == {}
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.calendar_reads > calendar_reads
    assert "get_notifications" in aula.reads and aula.reads.count("get_event") == 1
    await _result(client, hass, "notification/list", kind="calendar")
    assert aula.reads.count("get_event") == 2


async def test_the_unread_items_read_and_tell_the_occurrence_an_invitation_s_notification_names(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[5] = party(id=5)
    named = invitation("5")
    named.occurrence_datetime = at(29, 23, 30)
    aula.notifications = [named]
    await set_up(hass, freezer)
    [item] = (await _result(client, hass, "notification/list", kind="calendar"))["notifications"]
    assert (item["event"]["can_answer"], item["occurrence"]) == (True, "2026-12-29")
    assert aula.occurrences == [date(2026, 12, 29)]


async def test_the_unread_items_read_each_occurrence_of_a_series_its_invitations_name_apart(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[5] = party(id=5)
    first, second = invitation("5"), invitation("6")
    first.occurrence_datetime, second.occurrence_datetime = at(29, 10), at(30, 10)
    aula.notifications = [first, second]
    await set_up(hass, freezer)
    items = (await _result(client, hass, "notification/list", kind="calendar"))["notifications"]
    assert [item["event"]["series"]["occurrence"] for item in items] == ["2026-12-29", "2026-12-30"]
    assert set(aula.occurrences) == {date(2026, 12, 29), date(2026, 12, 30)}
    await _result(client, hass, "event/answer", event_id=5, answer="accepted", occurrence="2026-12-30", adult_count=1, child_count=0)
    assert aula.writes == [("answer_event", (5, "accepted", date(2026, 12, 30), 1, 0))]


def test_the_occurrence_of_an_item_is_the_local_day_its_first_invitation_names() -> None:
    first = invitation("5")
    named = invitation("6")
    named.occurrence_datetime = at(30, 23, 30)
    post = note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "2", title="", post_id=2)
    assert (occurrence_of([first]), occurrence_of([post])) == (None, None)
    assert occurrence_of([post, first, named]) == date(2026, 12, 30)


def _told(detail: Any) -> dict[str, Any]:
    """The event as it concerns the guardian and the made-up child."""
    return event_details(detail, [CHILD], [PARENT_AT_SCHOOL.id], CHILD)


def test_awaits_answer_follows_can_respond_and_deadline_exceeded() -> None:
    open_waiting = _told(party(invitations=[_guardian()]))
    assert (open_waiting["can_answer"], open_waiting["awaits_answer"], open_waiting["answer"], open_waiting["answered"]) == (True, True, "waiting", False)
    answered = _told(party())
    assert (answered["can_answer"], answered["awaits_answer"], answered["answered"]) == (True, False, True)
    declined = _told(party(invitations=[_guardian(AulaEventResponse.DECLINED)]))
    assert (declined["awaits_answer"], declined["answered"]) == (False, True)
    passed = _told(party(invitations=[_guardian()], deadline_exceeded=True))
    assert (passed["can_answer"], passed["awaits_answer"]) == (False, False)
    meeting = _told(_meeting())
    assert (meeting["can_answer"], meeting["awaits_answer"]) == (False, False)
    uninvited = _told(party(invitations=[]))
    assert (uninvited["answer"], uninvited["awaits_answer"], uninvited["answered"]) == (None, False, False)
    for role, shown in (("guardian", False), ("child", False), ("daycare", False), ("early-student", False), ("middle-late-student", False), ("teacher", True)):
        assert (_told(party(creator_role=role))["creator"] is not None) is shown, role


def test_overdue_only_while_still_asked() -> None:
    assert _told(party(invitations=[_guardian()], deadline_exceeded=True))["overdue"] is True
    assert _told(party(deadline_exceeded=True))["overdue"] is False
    assert _told(party(invitations=[_guardian()]))["overdue"] is False
    assert _told(party(invitations=[], deadline_exceeded=True))["overdue"] is False
    unbooked = _told(_meeting(deadline_exceeded=True))
    assert (unbooked["overdue"], unbooked["children"]) == (True, [{"child_id": CHILD.id, "booked": None, "needs_booking": False}])
    assert _told(_meeting(deleted=True, deadline_exceeded=True))["overdue"] is False
    booking = AulaEventBooking(CHILD.id, PARENT_AT_SCHOOL.id, AulaCalendarEventTimeSlotEntryIndex(start_datetime=at(29, 14), end_datetime=at(29, 14, 15)), "Room 4")
    booked = _told(_meeting(deadline_exceeded=True, bookings=[booking]))
    assert (booked["overdue"], booked["children"][0]["needs_booking"]) == (False, False)
    assert _told(party())["children"] == []


def test_room_counts_the_guardians_own_answer_back() -> None:
    accepted = _told(party())["participants"]
    assert accepted["max_answer"] == 21 and "free" not in accepted
    waiting = _told(party(invitations=[_guardian()]))["participants"]
    assert waiting["max_answer"] == 18
    assert _told(party(max_participants=None))["participants"]["max_answer"] is None
    meeting = _told(_meeting())["meeting"]
    assert [(time["index"], time["bookable"]) for time in meeting["times"]] == [(0, False), (1, True), (2, False)]


def test_a_meeting_needs_booking_only_while_the_guardian_may_still_book_a_time_for_the_child() -> None:
    assert [each["needs_booking"] for each in _told(_meeting())["children"]] == [True]
    child_only = [AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None, role="child")]
    as_child = [AulaEventInvitation(PARENT_AT_SCHOOL.id, AulaEventResponse.WAITING, None, role="child"), *child_only]
    for fields in ({"deadline_exceeded": True}, {"deleted": True}, {"invitations": child_only}, {"invitations": as_child}):
        assert [each["needs_booking"] for each in _told(_meeting(**fields))["children"]] == [False], fields
    for invitations in (child_only, as_child):
        assert _told(_meeting(invitations=invitations, deadline_exceeded=True))["overdue"] is False


def test_a_meeting_s_time_is_bookable_only_where_a_time_can_be_booked_for_the_child() -> None:
    child_only = [AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None, role="child")]
    for fields in ({"deadline_exceeded": True}, {"deleted": True}, {"invitations": child_only}):
        assert [time["bookable"] for time in _told(_meeting(**fields))["meeting"]["times"]] == [False, False, False], fields
    without_child = event_details(_meeting(), [CHILD], [PARENT_AT_SCHOOL.id], None)
    assert [time["bookable"] for time in without_child["meeting"]["times"]] == [False, False, False]
