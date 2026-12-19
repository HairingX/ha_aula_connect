"""Tests of each change Aula answers with an error, against the library's simulated Aula, told to
answer the write with an error after doing it, without doing it, or with nothing readable after it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from aiohttp import web
from aula_connect.testing import SimulatedAulaApi
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import const, family_actions
from custom_components.aula_connect.const import DOMAIN, INSTITUTION_ZONE, institution_now
from custom_components.aula_connect.unsettled import unsettled_of
from custom_components.aula_connect.services import CHANGING
from custom_components.aula_connect.websocket_api import CHANGES as REGISTERED

from .test_end_to_end import invitee, meeting_times, next_monday, local_cookies, set_up
from .keys import send_keyed
from .targets import targeted

__all__ = ["local_cookies"]

TEACHER = {"answerDirectlyName": "Lærer", "fullName": "Lærer", "metadata": "Skole", "mailBoxOwner": {"id": 31, "portalRole": "employee"}}
ALMA = {"id": 11, "profileId": 101, "fullName": "Alma Example", "role": "child"}
GUARDIAN = {"id": 21, "profileId": 201, "fullName": "Pat Example", "role": "guardian"}
WEDNESDAY = next_monday(2) + timedelta(days=2)
MEETING_DAY = next_monday(2) + timedelta(days=3)
VACATION = (next_monday(6), next_monday(6) + timedelta(days=2))
REQUEST_START = next_monday(2)
REQUEST_ANSWER = {
    "child_id": 11,
    "vacation_request_id": 501,
    "days": [
        {"date": REQUEST_START.isoformat(), "is_coming": True, "entry": "08:00", "exit": "15:30"},
        {"date": (REQUEST_START + timedelta(days=1)).isoformat(), "is_coming": False},
    ],
}
PLAN = {"child_id": 11, "date": WEDNESDAY.isoformat(), "exit_type": "picked_up_by", "entry": "08:00", "exit": "15:30", "exit_with": "Kim Sample"}


def _thread(thread_id: int, **fields: Any) -> dict[str, object]:
    return {
        "id": thread_id,
        "creator": TEACHER,
        "subject": f"Tråd {thread_id}",
        "regardingChildren": [{"displayName": "Alma", "profileId": 101, "shortName": "AE"}],
        "recipients": [],
        "latestMessage": {"id": f"m{thread_id}", "sendDateTime": (dt_util.utcnow() - timedelta(hours=1)).isoformat(), "text": {"html": "<p>Hej</p>"}},
        **fields,
    }


def _note(notification_id: str, area: str, **fields: Any) -> dict[str, object]:
    event_type, *_ = notification_id.split(":")
    return {
        "notificationId": notification_id,
        "institutionProfileId": 21,
        "notificationArea": area,
        "notificationEventType": event_type,
        "notificationType": "Badge",
        **fields,
    }


def _meeting(slot_id: int, booked: int | None) -> dict[str, object]:
    answers = [] if booked is None else [{"id": 2, "selectedTimeSlotIndex": booked, "concerningProfile": ALMA, "instProfile": GUARDIAN}]
    slot = {"id": slot_id, "primaryResource": None, "primaryResourceText": None, "timeSlotIndexes": meeting_times(MEETING_DAY, "14:00", "14:20"), "answers": answers}
    return {
        "invitees": [invitee(21, "guardian"), invitee(11, "child")],
        "responseRequired": True,
        "timeSlot": {"numberOfParticipantsPerTimeSlot": None, "timeSlots": [slot]},
    }


def arrange(api: SimulatedAulaApi) -> None:
    """A family with something for every change to do."""
    school = {"id": 11, "institutionCode": "S1", "institutionName": "School"}
    api.daily_overviews = [{"id": 1, "institutionProfile": school, "status": 0}]
    api.presence_modules = {"report_sick": "editable", "vacation": "editable", "drop_off_time": "editable", "pickup_times": "editable"}
    api.closed_days = []
    api.vacations = [
        {
            "vacationId": 4001,
            "startDate": next_monday(10).isoformat(),
            "endDate": (next_monday(10) + timedelta(days=1)).isoformat(),
            "description": "",
            "isEditable": True,
            "childIds": [11],
        }
    ]
    api.vacation_requests = [
        {
            "responseId": 501,
            "vacationRegistrationId": 50,
            "childId": 11,
            "title": "Vinterferie",
            "startDate": REQUEST_START.isoformat(),
            "endDate": (REQUEST_START + timedelta(days=1)).isoformat(),
            "responseDeadline": (REQUEST_START - timedelta(days=1)).isoformat(),
            "noteToGuardian": "",
            "isEditable": True,
            "isPresenceTimesRequired": True,
        }
    ]
    api.pickup_suggestions = [{"id": 31, "pickupName": "Kim Sample", "uniStudentId": 11}]
    api.threads = [_thread(7, read=False), _thread(8, read=True, subscriptionId=80)]
    api.messages = {
        thread_id: [
            {"id": f"m{thread_id}", "messageType": "Message", "sendDateTime": "2026-12-01T08:00:00+00:00", "sender": TEACHER, "text": {"html": "<p>Hej</p>"}}
        ]
        for thread_id in (7, 8)
    }
    api.notifications = [
        _note("PostSharedWithMe:501:Badge", "Posts", postId=501),
        _note("AlbumShared:701:Badge", "Album", albumId=701),
        _note("NewMedia:801:Badge", "Album", albumId=701, mediaId=801),
        _note("NewMedia:802:Badge", "Album", albumId=702, mediaId=802),
    ]
    start, end = f"{MEETING_DAY.isoformat()}T13:00:00+00:00", f"{MEETING_DAY.isoformat()}T16:00:00+00:00"
    api.events = [
        {"id": 51, "title": "Juleklip", "type": "event", "startDateTime": start, "endDateTime": end},
        {"id": 53, "title": "Samtale", "type": "school_home_meeting", "startDateTime": start, "endDateTime": end},
        {"id": 54, "title": "Samtale", "type": "school_home_meeting", "startDateTime": start, "endDateTime": end},
    ]
    api.event_details = {
        51: {
            "invitees": [invitee(21, "guardian")],
            "responseRequired": True,
            "doRequestNumberOfParticipants": True,
            "maximumNumberOfParticipants": 10,
            "actualNumberOfParticipants": 7,
        },
        53: _meeting(61, None),
        54: _meeting(63, 0),
    }


def _sick(api: SimulatedAulaApi) -> None:
    api.presence_statuses = {11: 1}


@dataclass(frozen=True)
class Change:
    """A change sent to Aula: its command, Aula's method it writes with, what it reads back, the
    fields it is sent with and what it answers."""

    command: str
    method: str
    reads: str
    fields: dict[str, Any]
    answer: dict[str, Any]
    before: tuple[tuple[str, dict[str, Any]], ...] = ()
    """Changes made first, each by its command and fields."""
    also: Callable[[SimulatedAulaApi], None] = field(default=lambda api: None)
    """What the family has besides `arrange`."""
    later: Callable[[SimulatedAulaApi], dict[str, Any]] = field(default=lambda api: {})
    """Fields read from Aula after the changes made first."""


NOTIFICATIONS = "notifications.getNotificationsForActiveProfile"
CHANGES = [
    Change("sick/report", "presence.updateStatusByInstitutionProfileIds", "presence.getDailyOverview", {"child_id": 11}, {"route": "aula"}),
    Change("sick/undo", "presence.updateStatusByInstitutionProfileIds", "presence.getDailyOverview", {"child_id": 11}, {"route": "aula"}, also=_sick),
    Change("thread/reply", "messaging.reply", "messaging.getMessagesForThread", {"child_id": 11, "thread_id": 7, "text": "Alma er syg"}, {"read": True}),
    Change("thread/reply", "messaging.reply", "messaging.getMessagesForThread", {"thread_id": 7, "text": "Alma er syg"}, {"read": True}),
    Change("thread/mark_read", "messaging.setLastReadMessage", "messaging.getThreads", {"thread_id": 7}, {"changed": True}),
    Change("thread/mark_unread", "messaging.updateSubscriptionStatus", "messaging.getThreads", {"thread_id": 8}, {"changed": True}),
    Change("post/mark_seen", "Notifications.deleteNotifications", NOTIFICATIONS, {"post_id": 501}, {"notifications_deleted": 1}),
    Change("album/mark_seen", "Notifications.deleteNotifications", NOTIFICATIONS, {"album_id": 701}, {"notifications_deleted": 1}),
    Change("notification/clear", "notifications.deleteBadgeNotificationByModule", NOTIFICATIONS, {"kind": "posts"}, {"cleared": [{"kind": "posts", "count": 1}], "threads_unread": None}),
    Change(
        "vacation/create",
        "calendar.addVacation",
        "presence.getVacationAnnouncementsByChildren",
        {"child_ids": [11], "start": VACATION[0].isoformat(), "end": VACATION[1].isoformat(), "comment": "Fri"},
        {},
    ),
    Change("vacation/delete", "calendar.deleteEvent", "presence.getVacationAnnouncementsByChildren", {"vacation_id": 4001}, {}),
    Change(
        "vacation_request/answer",
        "calendar.respondToVacationRegistrationRequest",
        "presence.getVacationRegistrationResponse",
        REQUEST_ANSWER,
        {},
    ),
    Change("plan/save", "presence.updatePresenceTemplate", "presence.getPresenceTemplates", PLAN, {}),
    Change(
        "plan/repeat/delete",
        "presence.deleteRepeatingPresenceTemplate",
        "presence.getPresenceTemplates",
        {"child_id": 11, "date": (WEDNESDAY + timedelta(days=7)).isoformat()},
        {},
        before=(("plan/save", {**PLAN, "repeat": "weekly"}),),
        later=lambda api: {"plan_id": api.presence_plans[0]["id"]},
    ),
    Change("pickup/create", "presence.savePickupNames", "presence.getPickupResponsibles", {"child_ids": [11], "name": "Liv Sample"}, {}),
    Change("pickup/delete", "presence.deletePickupResponsible", "presence.getPickupResponsibles", {"pickup_id": 31}, {}),
    Change(
        "event/answer", "calendar.respondToSimpleEvent", "calendar.getEventById", {"event_id": 51, "answer": "accepted", "adult_count": 2, "child_count": 1}, {}
    ),
    Change("meeting/book", "calendar.respondToTimeSlotEvent", "calendar.getEventById", {"child_id": 11, "event_id": 53, "slot_id": 61, "index": 1}, {}),
    Change(
        "meeting/move", "calendar.updateResponseToTimeSlotEvent", "calendar.getEventById", {"child_id": 11, "event_id": 54, "slot_id": 63, "index": 1}, {}
    ),
    Change(
        "meeting/decline",
        "calendar.removeBlockingOrResponseToTimeSlot",
        "calendar.getEventById",
        {"child_id": 11, "event_id": 54, "slot_id": 63, "index": 0},
        {},
    ),
]
"""Every change sent to Aula."""

BASELINE = {"thread/reply", "thread/reply", "album/mark_seen", "notification/clear"}
"""The changes whose check holds to what was read before they were sent."""


async def _failed(_: web.Request) -> web.Response:
    return web.json_response({"status": {"code": 500, "message": "Internal Server Error"}, "data": None}, status=500)


def _then_unreadable(api: SimulatedAulaApi, reads: str) -> None:
    """Answer the change's write with an error, without doing it, and every read of `reads` after it with one too."""

    async def write(request: web.Request) -> web.Response:
        api.requests.append(request.query["method"])
        api.answers[reads] = _failed
        return await _failed(request)

    for method in {change.method for change in CHANGES}:
        api.answers[method] = write


def _plain(found: object) -> bool:
    """Whether `found` is plain data: text, numbers, and lists and dicts of them."""
    if isinstance(found, dict):
        return all(isinstance(key, str) and _plain(value) for key, value in cast(dict[object, object], found).items())
    if isinstance(found, list):
        return all(_plain(item) for item in cast(list[object], found))
    return found is None or isinstance(found, (str, int, float, bool))


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await send_keyed(client, message)
    return await client.receive_json()


def _unreadable_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the next read-back of a change find nothing, as where Aula is not answering then."""
    reading = family_actions.read_back

    async def unreadable(check: family_actions.Check[Any]) -> tuple[family_actions.Result, Any]:
        monkeypatch.setattr(family_actions, "read_back", reading)
        return family_actions.Result.UNKNOWN, None

    monkeypatch.setattr(family_actions, "read_back", unreadable)


@pytest.mark.parametrize("change", CHANGES, ids=[change.command for change in CHANGES])
@pytest.mark.parametrize(
    ("mode", "found"), [(True, "done"), (False, "not_done"), (None, "unknown")], ids=["done_then_failed", "failed_undone", "unreadable"]
)
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_change_aula_answers_with_an_error_is_read_back_and_checked_again_without_sending(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, change: Change, mode: bool | None, found: str
) -> None:
    def arranged(api: SimulatedAulaApi) -> None:
        arrange(api)
        change.also(api)

    async with set_up(hass, arranged) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        for command, fields in change.before:
            assert (await _ask(client, {"type": f"aula_connect/{command}", "entry_id": entry.entry_id, **fields}))["success"]
        fields = {"entry_id": entry.entry_id, **change.fields, **change.later(api)}
        if mode is None:
            _then_unreadable(api, change.reads)
        else:
            api.failing_writes[change.method] = mode
        sent = api.requests.count(change.method)
        answer = await _ask(client, {"type": f"aula_connect/{change.command}", **fields})
        if mode:
            assert answer["result"] == {**change.answer, "after_error": True}
        else:
            assert answer["error"]["code"] == {"unknown": "outcome_unknown"}.get(found, found)
        assert api.requests.count(change.method) == sent + 1
        [listed] = unsettled_of(hass).changes
        assert _plain(listed)
        assert listed["status"] == found
        if mode is None:
            assert answer["error"]["translation_placeholders"] == {"unsettled_id": listed["id"]}
            assert (listed["baseline"] is not None) is (change.command in BASELINE)
        checked = await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": listed["id"]})
        assert checked["result"]["result"] == found
        assert api.requests.count(change.method) == sent + 1
        await hass.async_block_till_done(wait_background_tasks=True)


def test_every_change_sent_to_aula_is_read_back() -> None:
    assert {change.command for change in CHANGES} == set(REGISTERED)


def test_every_action_that_changes_aula_sends_a_change_of_the_websocket_api() -> None:
    assert set(CHANGING.values()) <= set(REGISTERED)


@pytest.mark.parametrize(
    ("modules", "plan"),
    [
        ({"drop_off_time": "readable", "pickup_times": "editable"}, PLAN),
        ({"drop_off_time": "editable", "pickup_times": "editable"}, {"child_id": 11, "date": WEDNESDAY.isoformat(), "entry": "08:00", "comment": "Syg"}),
    ],
    ids=["a_time_the_institution_sets", "no_way_home"],
)
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_plan_found_saved_after_an_error_is_held_to_what_was_sent_not_to_what_was_asked(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, modules: dict[str, str], plan: dict[str, Any]
) -> None:
    def arranged(api: SimulatedAulaApi) -> None:
        arrange(api)
        api.presence_modules = {**api.presence_modules, **modules}
        if "exit_type" not in plan:
            api.presence_ways = dict.fromkeys(api.presence_ways, False)

    async with set_up(hass, arranged) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        api.failing_writes["presence.updatePresenceTemplate"] = True
        answer = await _ask(client, {"type": "aula_connect/plan/save", "entry_id": entry.entry_id, **plan})
        assert answer["result"] == {"after_error": True}
        await hass.async_block_till_done(wait_background_tasks=True)


def _refusing(api: SimulatedAulaApi) -> Callable[[web.Request], Awaitable[web.Response]]:
    async def refused(request: web.Request) -> web.Response:
        api.requests.append(request.query["method"])
        return web.json_response({"status": {"code": 40, "message": "Bad request"}, "data": None}, status=400)

    return refused


@pytest.mark.parametrize("change", CHANGES, ids=[change.command for change in CHANGES])
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_change_aula_refuses_says_it_was_not_done_and_reads_nothing_back(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, change: Change
) -> None:
    def arranged(api: SimulatedAulaApi) -> None:
        arrange(api)
        change.also(api)

    async with set_up(hass, arranged) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        for command, fields in change.before:
            assert (await _ask(client, {"type": f"aula_connect/{command}", "entry_id": entry.entry_id, **fields}))["success"]
        fields = {"entry_id": entry.entry_id, **change.fields, **change.later(api)}
        api.answers[change.method] = _refusing(api)
        answer = await _ask(client, {"type": f"aula_connect/{change.command}", **fields})
        assert answer["error"]["code"] == "not_sent"
        assert answer["error"]["message"].startswith("It was not done: ")
        await hass.async_block_till_done(wait_background_tasks=True)
        assert change.reads not in api.requests[api.requests.index(change.method) :]


def _gone(api: SimulatedAulaApi, remove: Callable[[SimulatedAulaApi], None]) -> Callable[[web.Request], Awaitable[web.Response]]:
    """Answer the change's write with an error, after what it changes has gone from Aula."""

    async def write(request: web.Request) -> web.Response:
        api.requests.append(request.query["method"])
        remove(api)
        return await _failed(request)

    return write


def _thread_gone(api: SimulatedAulaApi) -> None:
    api.threads = [thread for thread in api.threads if thread["id"] != 7]


def _request_gone(api: SimulatedAulaApi) -> None:
    async def no_content(_: web.Request) -> web.Response:
        return web.Response(status=204)

    api.vacation_requests = []
    api.answers["presence.getVacationRegistrationResponse"] = no_content


@pytest.mark.parametrize(
    ("command", "method", "fields", "remove"),
    [
        ("thread/mark_read", "messaging.setLastReadMessage", {"thread_id": 7}, _thread_gone),
        ("vacation_request/answer", "calendar.respondToVacationRegistrationRequest", REQUEST_ANSWER, _request_gone),
    ],
    ids=["thread", "vacation_request"],
)
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_change_whose_subject_is_gone_from_aula_after_an_error_cannot_be_told_done_or_not(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, command: str, method: str, fields: dict[str, Any], remove: Callable[[SimulatedAulaApi], None]
) -> None:
    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        api.answers[method] = _gone(api, remove)
        answer = await _ask(client, {"type": f"aula_connect/{command}", "entry_id": entry.entry_id, **fields})
        assert answer["error"]["code"] == "outcome_unknown"
        await hass.async_block_till_done(wait_background_tasks=True)


def _guardian(api: SimulatedAulaApi) -> dict[str, object]:
    owner = {"id": api.institution["id"], "mailBoxOwnerType": "institutionProfile", "portalRole": "guardian", "profileId": api.guardian["profileId"]}
    return {"answerDirectlyName": "Pat Example", "fullName": "Pat Example", "metadata": "", "mailBoxOwner": owner}


@pytest.mark.parametrize(
    "fields",
    [{"type": "aula_connect/thread/reply", "child_id": 11}, {"type": "aula_connect/thread/reply"}],
    ids=["message_reply", "thread_reply"],
)
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_reply_never_delivered_into_a_thread_whose_newest_message_of_the_guardian_holds_its_text_is_not_found_done(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, fields: dict[str, Any]
) -> None:
    def arranged(api: SimulatedAulaApi) -> None:
        arrange(api)
        sent = (dt_util.utcnow() - timedelta(hours=1)).isoformat()
        earlier: dict[str, object] = {"id": "m7", "messageType": "Message", "sendDateTime": sent, "sender": _guardian(api), "text": {"html": "<p>Alma er syg</p>"}}
        api.messages[7] = [earlier]
        api.threads[0]["latestMessage"] = {"id": "m7", "sendDateTime": sent, "text": {"html": "<p>Alma er syg</p>"}}

    async with set_up(hass, arranged) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        api.failing_writes["messaging.reply"] = False
        answer = await _ask(client, {**fields, "entry_id": entry.entry_id, "thread_id": 7, "text": "Alma er syg"})
        assert answer["error"]["code"] == "not_done"
        assert "messaging.setLastReadMessage" not in api.requests
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("command", "fields"),
    [
        ("thread/reply", {"child_id": 11, "thread_id": 7, "text": "Alma er syg"}),
        ("thread/reply", {"thread_id": 7, "text": "Alma er syg"}),
        ("album/mark_seen", {"album_id": 701}),
        ("notification/clear", {"kind": "posts"}),
    ],
    ids=["message_reply", "thread_reply", "album_seen", "clear"],
)
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_change_whose_check_holds_to_what_was_read_before_it_was_sent_cannot_be_told_without_that_check(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    fields: dict[str, Any],
) -> None:
    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        method = next(change.method for change in CHANGES if change.command == command)
        api.failing_writes[method] = True
        _unreadable_once(monkeypatch)
        answer = await _ask(client, {"type": f"aula_connect/{command}", "entry_id": entry.entry_id, **fields})
        listed = answer["error"]["translation_placeholders"]["unsettled_id"]
        await unsettled_of(hass).async_save()
        [kept] = hass_storage[f"{DOMAIN}.unsettled"]["data"]["changes"]
        del kept["baseline"]
        await unsettled_of(hass).async_load()
        checked = await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": listed})
        assert checked["result"] == {"result": "unknown", "found": []}
        assert api.requests.count(method) == 1
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_check_of_a_change_not_listed_is_not_found_and_reads_nothing(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> None:
    async with set_up(hass, arrange) as (_, api):
        client = await hass_ws_client(hass)
        reads = len(api.requests)
        checked = await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": "01J00000000000000000000000"})
        assert checked["error"]["code"] == "not_found"
        assert len(api.requests) == reads


def _later_badge() -> dict[str, object]:
    """A badge of now, its time the institution's written as UTC, as Aula writes it."""
    return _note("PostSharedWithMe:502:Badge", "Posts", postId=502, triggered=institution_now().replace(tzinfo=UTC).isoformat())


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_change_not_told_done_or_not_is_checked_with_what_was_read_when_it_was_sent_after_a_reload_while_it_is_listed(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)

        async def cleared_then_failed(request: web.Request) -> web.Response:
            api.requests.append(request.query["method"])
            api.notifications = [note for note in api.notifications if note["notificationArea"] != "Posts"] + [_later_badge()]
            api.answers[NOTIFICATIONS] = _failed
            return await _failed(request)

        api.answers["notifications.deleteBadgeNotificationByModule"] = cleared_then_failed
        fields = {"entry_id": entry.entry_id, "kind": "posts"}
        answer = await _ask(client, {"type": "aula_connect/notification/clear", **fields})
        assert answer["error"]["code"] == "outcome_unknown"
        del api.answers[NOTIFICATIONS]
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        listed = answer["error"]["translation_placeholders"]["unsettled_id"]
        response: Any = await hass.services.async_call(DOMAIN, "check_change", targeted(hass, "check_change", {"unsettled_id": listed}), blocking=True, return_response=True)
        assert response == {"result": "done", "found": []}
        checked = await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": listed})
        assert checked["result"] == {"result": "done", "found": []}
        assert api.requests.count("notifications.deleteBadgeNotificationByModule") == 1
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_an_album_marked_seen_is_found_done_by_the_pictures_it_sent_though_another_came_meanwhile(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)

        async def seen_then_failed(request: web.Request) -> web.Response:
            api.requests.append(request.query["method"])
            later = _note("NewMedia:803:Badge", "Album", albumId=701, mediaId=803)
            api.notifications = [note for note in api.notifications if note["notificationId"] != "NewMedia:801:Badge"] + [later]
            return await _failed(request)

        api.answers["Notifications.deleteNotifications"] = seen_then_failed
        answer = await _ask(client, {"type": "aula_connect/album/mark_seen", "entry_id": entry.entry_id, "album_id": 701})
        assert answer["result"] == {"notifications_deleted": 1, "after_error": True}
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_vacation_request_answered_with_times_it_does_not_ask_for_is_found_done_by_what_was_sent(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    def arranged(api: SimulatedAulaApi) -> None:
        arrange(api)
        api.vacation_requests[0]["isPresenceTimesRequired"] = False

    async with set_up(hass, arranged) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        api.failing_writes["calendar.respondToVacationRegistrationRequest"] = True
        answer = await _ask(client, {"type": "aula_connect/vacation_request/answer", "entry_id": entry.entry_id, **REQUEST_ANSWER})
        assert answer["result"] == {"after_error": True}
        await hass.async_block_till_done(wait_background_tasks=True)


def _vacation_that_day(api: SimulatedAulaApi) -> None:
    day = WEDNESDAY.isoformat()
    api.vacations.append({"vacationId": 4002, "startDate": day, "endDate": day, "description": "", "isEditable": True, "childIds": [11]})


def _no_custody(api: SimulatedAulaApi) -> None:
    api.custody = False


def _later_opening(api: SimulatedAulaApi) -> None:
    api.opening_hours = [{"date": WEDNESDAY.isoformat(), "type": "general_opening_hours", "openTime": "09:00", "closeTime": "17:00"}]


def _no_configuration(api: SimulatedAulaApi) -> None:
    async def none(_: web.Request) -> web.Response:
        return web.json_response({"status": {"code": 0, "message": "OK"}, "data": [], "version": SimulatedAulaApi.VERSION})

    api.answers["presence.getPresenceConfigurationByChildIds"] = none


def _another_child_s_request(api: SimulatedAulaApi) -> None:
    api.vacation_requests[0]["childId"] = 12


def _thread_8_gone(api: SimulatedAulaApi) -> None:
    api.threads = [thread for thread in api.threads if thread["id"] != 8]


def _sensitive(api: SimulatedAulaApi) -> None:
    api.threads[0]["sensitive"] = True


def _meeting_gone(api: SimulatedAulaApi) -> None:
    async def no_content(_: web.Request) -> web.Response:
        return web.Response(status=204)

    api.answers["calendar.getEventById"] = no_content


@dataclass(frozen=True)
class Locked:
    """A change, and what in Aula since keeps it from being sent again: how its check finds it,
    and how a send is refused."""

    command: str
    lock: Callable[[SimulatedAulaApi], None]
    found: str
    refused: str
    sent: bool = True
    """Whether the change was sent before it was locked."""
    custody: bool = True
    """Whether the guardian keeps custody of the child, which Aula tells only at a login."""


LOCKED = [
    Locked("plan/save", _vacation_that_day, "done", "service_validation_error"),
    Locked("plan/save", _no_custody, "done", "service_validation_error", custody=False),
    Locked("plan/save", _later_opening, "done", "service_validation_error"),
    Locked("plan/save", _no_configuration, "unknown", "service_validation_error"),
    Locked("plan/repeat/delete", _no_custody, "done", "service_validation_error", custody=False),
    Locked("pickup/create", _no_custody, "done", "service_validation_error", custody=False),
    Locked("pickup/delete", _no_custody, "not_done", "service_validation_error", sent=False, custody=False),
    Locked("vacation_request/answer", _request_gone, "unknown", "not_found"),
    Locked("vacation_request/answer", _another_child_s_request, "unknown", "not_found"),
    Locked("thread/reply", _thread_gone, "unknown", "not_found"),
    Locked("thread/reply", _thread_gone, "unknown", "not_found"),
    Locked("thread/mark_read", _thread_gone, "unknown", "not_found"),
    Locked("thread/mark_read", _sensitive, "done", "not_supported"),
    Locked("thread/mark_unread", _thread_8_gone, "unknown", "not_found"),
    Locked("meeting/decline", _meeting_gone, "unknown", "not_found"),
]
"""Every change whose send Aula Connect refuses for what it reads in Aula, by each refusal, once
the change sent before is no longer waiting."""


@pytest.mark.parametrize("locked", LOCKED, ids=[f"{locked.command}-{locked.lock.__name__.strip('_')}" for locked in LOCKED])
@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_change_is_read_back_though_it_could_not_be_sent_now_and_is_still_refused_a_send(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, monkeypatch: pytest.MonkeyPatch, locked: Locked
) -> None:
    change = next(change for change in CHANGES if change.command == locked.command)
    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        for command, fields in change.before:
            assert (await _ask(client, {"type": f"aula_connect/{command}", "entry_id": entry.entry_id, **fields}))["success"]
        fields = {"entry_id": entry.entry_id, **change.fields, **change.later(api)}
        api.failing_writes[change.method] = locked.sent
        _unreadable_once(monkeypatch)
        answer = await _ask(client, {"type": f"aula_connect/{change.command}", **fields})
        listed = answer["error"]["translation_placeholders"]["unsettled_id"]
        del api.failing_writes[change.method]
        locked.lock(api)
        await entry.runtime_data.data_coordinator.async_read_everything()
        if not locked.custody:
            data = entry.runtime_data.data_coordinator.data
            data.children = [replace(child, has_custody_or_extended_access=False) for child in data.children]
        sent = api.requests.count(change.method)

        checked = await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": listed})
        assert checked["result"]["result"] == locked.found, checked
        answer = await _ask(client, {"type": f"aula_connect/{change.command}", **fields})
        assert answer["error"]["code"] == (locked.refused if locked.found != "unknown" else "unsettled")
        assert api.requests.count(change.method) == sent
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_series_saved_is_still_read_back_once_its_first_day_has_passed(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        fields = {"entry_id": entry.entry_id, **PLAN, "repeat": "weekly"}
        api.failing_writes["presence.updatePresenceTemplate"] = True
        _unreadable_once(monkeypatch)
        answer = await _ask(client, {"type": "aula_connect/plan/save", **fields})
        listed = answer["error"]["translation_placeholders"]["unsettled_id"]
        del api.failing_writes["presence.updatePresenceTemplate"]
        later = datetime.combine(WEDNESDAY + timedelta(days=1), datetime.min.time(), INSTITUTION_ZONE).replace(hour=9)
        monkeypatch.setattr(const, "dt_util", SimpleNamespace(now=later.astimezone))
        sent = api.requests.count("presence.updatePresenceTemplate")

        checked = await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": listed})
        assert checked["result"]["result"] == "done", checked
        answer = await _ask(client, {"type": "aula_connect/plan/save", **fields})
        assert answer["error"]["code"] == "service_validation_error"
        assert api.requests.count("presence.updatePresenceTemplate") == sent
        await hass.async_block_till_done(wait_background_tasks=True)
