"""Tests of the unread items, of clearing Aula's notifications, and of the pictures marked seen as
they are opened."""

from __future__ import annotations

from aula_connect.api.models.module import NotificationType
from aula_connect.api.models.module import AulaEventResponse
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from aula_connect.api.aula_errors import WriteUnconfirmedError
from aula_connect.api.models.aula_event_detail_models import AulaEventInvitation
from aula_connect.api.models.aula_message_thread_models import AulaThreadRecipient
from aula_connect.api.models.aula_notification_models import (
    AulaAlbumSharedNotification,
    AulaFileScanFailedPostNotification,
    AulaGalleryNotification,
    AulaMediaAddedToAlbumNotification,
    AulaNewMessagePrivateInboxNotification,
    AulaPostSharedWithMeNotification,
    AulaSubstituteAddedNotification,
    AulaVacationResponseRequiredNotification,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.unsettled import unsettled_of

from .fake_aula import CHILD, FakeAula
from .test_calendars import at, set_up, without
from .test_family_actions import TRIP, album_note, tagged_note, thread_of
from .test_family_entities import invitation, message_thread, note, vacation_request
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


async def _code(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, **fields: Any) -> str:
    answer = await _ask(client, hass, command, **fields)
    assert not answer["success"], answer
    return answer["error"]["code"]


def _post(post_id: int) -> Any:
    return note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", str(post_id), title="Juleklip", post_id=post_id)


def _scan(post_id: int) -> Any:
    return note(AulaFileScanFailedPostNotification, "FileScanFailedPost", "FileScanning", str(post_id), post_id=post_id)


def _substitute(event_id: int) -> Any:
    return note(AulaSubstituteAddedNotification, "SubstituteAdded", "Schedule", str(event_id), event_id=event_id, title="Dansk")


def _request(response_id: int) -> Any:
    return note(
        AulaVacationResponseRequiredNotification,
        "VacationResponseRequired",
        "Presence",
        str(response_id),
        vacation_registration_response_id=response_id,
        vacation_request_name="Juleferie",
    )


def _message(thread_id: int) -> Any:
    return note(AulaNewMessagePrivateInboxNotification, "NewMessagePrivateInbox", "Messages", str(thread_id), thread_id=thread_id)


def _added(album_id: int) -> Any:
    return note(AulaMediaAddedToAlbumNotification, "MediaAddedToAlbum", "Gallery", str(album_id), album_id=album_id, album_name="Udflugt", media_ids=[])


async def test_a_kind_s_unread_items_are_told_one_by_one_an_event_read_once_for_each(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    detail = event_detail(id=5)
    aula.event_details[5] = replace(detail, invitations=[*detail.invitations, AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None)])
    aula.notifications = [invitation("5"), invitation("6"), invitation("7", badge=False), _substitute(9)]
    await set_up(hass, freezer)
    answer = await _result(client, hass, "notification/list", kind="calendar")
    assert answer["kind"] == "calendar"
    [first, second] = answer["notifications"]
    assert (first["key"], first["event_type"], first["time"], first["event_id"], first["title"]) == (
        "InvitedToEventResponseRequired:5", "invited_to_event_response_required", at(28, 9).isoformat(), 5, "Play"
    )
    assert first["child_id"] == CHILD.id
    assert first["event"]["children"] == [{"child_id": CHILD.id, "booked": first["event"]["children"][0]["booked"], "needs_booking": False}]
    assert second["event"] == first["event"]
    assert (first["occurrence"], second["occurrence"]) == (None, None)
    assert aula.reads.count("get_event") == 1
    schedule = await _result(client, hass, "notification/list", kind="schedule")
    assert [(item["title"], item["event"]) for item in schedule["notifications"]] == [("Dansk", None)]
    assert aula.reads.count("get_event") == 2
    assert "get_post" not in aula.reads
    assert aula.writes == []


async def test_an_event_type_aula_adds_is_told_as_unknown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [note(AulaPostSharedWithMeNotification, "PostSharedAnew", "Posts", "2", post_id=2)]
    await set_up(hass, freezer)
    [item] = (await _result(client, hass, "notification/list", kind="posts"))["notifications"]
    assert (item["key"], item["event_type"], item["post_id"]) == ("PostSharedAnew:2", "unknown", 2)


async def test_a_post_is_told_by_its_notification_never_read_alone_and_its_title_only_to_who_reads_the_news(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2)]
    await set_up(hass, freezer, options={"shared_rights": ["unread"]})
    [item] = (await _result(client, hass, "notification/list", kind="posts"))["notifications"]
    assert (item["post_id"], item["title"]) == (2, None)
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options={"shared_rights": RIGHTS})
    await hass.async_block_till_done()
    [item] = (await _result(client, hass, "notification/list", kind="posts"))["notifications"]
    assert (item["post_id"], item["title"]) == (2, "Juleklip")
    assert "get_post" not in aula.reads and "get_posts" not in aula.reads


async def test_the_pictures_of_an_album_are_one_item_named_only_where_the_albums_are_held_and_never_read_for_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71), album_note(9, 91), _added(7), album_note(7, 72), tagged_note(5)]
    await set_up(hass, freezer)
    items = (await _result(client, hass, "notification/list", kind="pictures"))["notifications"]
    assert [(item["key"], item["album_id"], item["media_ids"], item["unseen_count"], item["title"]) for item in items] == [
        ("NewMedia:71", 7, [71, 72], 2, None),
        ("NewMedia:91", 9, [91], 1, None),
        ("TaggedInMedia:1-5", None, [5], 1, None),
    ]
    assert "get_albums" not in aula.reads
    await _result(client, hass, "album/subscribe")
    await client.receive_json()
    items = (await _result(client, hass, "notification/list", kind="pictures"))["notifications"]
    assert [item["title"] for item in items] == ["Udflugt", None, None]
    assert aula.reads.count("get_albums") == 1


async def test_a_held_album_is_named_only_to_who_sees_the_pictures(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71)]
    await set_up(hass, freezer, options=without("gallery_read", "gallery_seen"))
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.albums_coordinator.async_fresh()
    [item] = (await _result(client, hass, "notification/list", kind="pictures"))["notifications"]
    assert (item["album_id"], item["title"]) == (7, None)


async def test_an_event_is_read_once_while_a_notification_names_it_and_again_once_it_was_gone(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[5] = event_detail(id=5)
    aula.notifications = [invitation("5")]
    await set_up(hass, freezer)
    data = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator
    for _ in range(2):
        [item] = (await _result(client, hass, "notification/list", kind="calendar"))["notifications"]
        assert item["event"]["id"] == 5
    assert aula.reads.count("get_event") == 1
    aula.notifications = []
    await data.async_refresh()
    assert (await _result(client, hass, "notification/list", kind="calendar"))["notifications"] == []
    aula.notifications = [invitation("5")]
    await data.async_refresh()
    await _result(client, hass, "notification/list", kind="calendar")
    assert aula.reads.count("get_event") == 2


async def test_a_vacation_request_and_a_thread_are_told_from_what_was_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_request(1), _request(2)]
    aula.vacation_requests = [vacation_request(1)]
    aula.message_threads = [message_thread(3, "m3"), message_thread(4, "m4", read=True)]
    await set_up(hass, freezer, options=without("messages_read"))
    presence = (await _result(client, hass, "notification/list", kind="presence"))["notifications"]
    assert [(item["vacation_request_id"], item["title"], item["vacation_request"]) for item in presence] == [
        (1, "Juleferie", {"id": 1, "child_id": CHILD.id, "title": "Juleferie", "start": "2027-02-15", "end": "2027-02-20", "deadline": "2027-01-10", "missing_answer": True}),
        (2, "Juleferie", None),
    ]
    [thread] = (await _result(client, hass, "notification/list", kind="messages"))["notifications"]
    assert (thread["key"], thread["thread_id"], thread["time"], thread["thread"]["subject"], thread["thread"]["text"]) == ("3", 3, at(28, 9).isoformat(), None, None)
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options={"shared_rights": RIGHTS})
    await hass.async_block_till_done()
    [thread] = (await _result(client, hass, "notification/list", kind="messages"))["notifications"]
    assert (thread["thread"]["subject"], thread["thread"]["read"]) == ("Thread 3", False)


async def test_the_unread_items_and_clearing_take_their_rights(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2)]
    await set_up(hass, freezer, options={"shared_rights": ["news_read", "news_seen"]})
    assert await _code(client, hass, "notification/list", kind="posts") == "not_allowed"
    assert await _code(client, hass, "notification/clear") == "not_allowed"
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(DOMAIN, "clear_notifications", targeted(hass, "clear_notifications", {"config_entry_id": _entry_id(hass)}), blocking=True, return_response=True)
    assert refused.value.translation_key == "right_missing"
    assert aula.writes == []


async def test_clearing_a_kind_clears_the_part_of_aula_it_is_in_once_and_tells_what_went(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2), _post(3), _scan(4), invitation("5"), album_note(7, 71), _added(7)]
    await set_up(hass, freezer)
    assert await _result(client, hass, "notification/clear", kind="posts") == {
        "after_error": False,
        "cleared": [{"kind": "posts", "count": 2}, {"kind": "file_scanning", "count": 1}],
        "threads_unread": None,
    }
    assert aula.writes == [("clear_notifications", (["overview"],))]
    await hass.async_block_till_done()
    assert (await _result(client, hass, "notification/list", kind="posts"))["notifications"] == []
    assert await _result(client, hass, "notification/clear", kind="pictures") == {"after_error": False, "cleared": [{"kind": "pictures", "count": 1}], "threads_unread": None}
    await hass.async_block_till_done()
    assert (await _result(client, hass, "notification/list", kind="pictures"))["notifications"] == []
    assert await _code(client, hass, "notification/clear", kind="schedule") == "not_supported"
    assert len(aula.writes) == 2


async def test_clearing_with_no_kind_clears_every_part_with_something_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [invitation("5")]
    await set_up(hass, freezer)
    answer = await _result(client, hass, "notification/clear", kind=None)
    assert answer == {"after_error": False, "cleared": [{"kind": "calendar", "count": 1}], "threads_unread": None}
    assert aula.writes == [("clear_notifications", (["calendar"],))]


async def test_clearing_found_done_after_an_error_is_held_only_to_the_parts_cleared_and_the_badges_from_before_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2), invitation("5")]
    await set_up(hass, freezer)
    clear = aula.clear_notifications

    async def clear_then_notify(modules: Any) -> None:
        await clear(modules)
        aula.notifications.append(replace(_post(9), triggered=at(28, 9) + timedelta(days=30)))

    aula.clear_notifications = clear_then_notify
    aula.failing["clear_notifications"] = True
    assert await _result(client, hass, "notification/clear", kind="posts") == {"cleared": [{"kind": "posts", "count": 1}], "threads_unread": None, "after_error": True}
    await hass.async_block_till_done()


async def test_clearing_everything_sends_only_the_parts_of_aula_with_something_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [invitation("5"), _post(2), _request(1), invitation("6", badge=False)]
    await set_up(hass, freezer)
    answer = await hass.services.async_call(DOMAIN, "clear_notifications", targeted(hass, "clear_notifications", {"config_entry_id": _entry_id(hass)}), blocking=True, return_response=True)
    assert answer == {
        "after_error": False,
        "cleared": [{"kind": "calendar", "count": 1}, {"kind": "presence", "count": 1}, {"kind": "posts", "count": 1}],
        "threads_unread": None,
    }
    assert aula.writes == [("clear_notifications", (["calendar", "overview", "presence"],))]
    await hass.async_block_till_done()
    answer = await hass.services.async_call(DOMAIN, "clear_notifications", targeted(hass, "clear_notifications", {"config_entry_id": _entry_id(hass), "kind": None}), blocking=True, return_response=True)
    assert answer == {"after_error": False, "cleared": [], "threads_unread": None}
    assert len(aula.writes) == 1


async def test_clearing_everything_clears_galleri_where_only_new_pictures_are_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [album_note(7, 71), album_note(7, 72)]
    await set_up(hass, freezer)
    answer = await hass.services.async_call(DOMAIN, "clear_notifications", targeted(hass, "clear_notifications", {"config_entry_id": _entry_id(hass)}), blocking=True, return_response=True)
    assert answer == {"after_error": False, "cleared": [{"kind": "pictures", "count": 1}], "threads_unread": None}
    assert aula.writes == [("clear_notifications", (["gallery"],))]


async def test_clearing_the_messages_tells_that_threads_unread_by_their_own_mark_stay_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_message(3)]
    aula.message_threads = [message_thread(3, "m3"), message_thread(4, "m4")]
    await set_up(hass, freezer)
    listed = await _result(client, hass, "notification/list", kind="messages")
    assert (listed["message_notification_count"], [item["key"] for item in listed["notifications"]]) == (1, ["3", "4"])
    answer = await _result(client, hass, "notification/clear", kind="messages")
    assert answer == {"after_error": False, "cleared": [{"kind": "messages", "count": 1}], "threads_unread": 2}
    await hass.async_block_till_done()
    listed = await _result(client, hass, "notification/list", kind="messages")
    assert (listed["message_notification_count"], [item["key"] for item in listed["notifications"]]) == (0, ["3", "4"])


async def test_the_unread_threads_are_listed_in_aula_s_order(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [message_thread(4, "m4"), message_thread(3, "m3")]
    await set_up(hass, freezer)
    listed = await _result(client, hass, "notification/list", kind="messages")
    assert [item["key"] for item in listed["notifications"]] == ["4", "3"]


async def test_a_picture_opened_has_only_its_own_badges_deleted_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71), album_note(7, 71, NotificationType.ALERT), album_note(7, 72)]
    await set_up(hass, freezer)
    assert await _result(client, hass, "media/mark_seen", media_id=71) == {"notifications_deleted": 1}
    assert aula.writes == [("mark_media_shown", ([71],))]
    await hass.async_block_till_done()
    assert [item["media_ids"] for item in (await _result(client, hass, "notification/list", kind="pictures"))["notifications"]] == [[72]]
    assert await _result(client, hass, "media/mark_seen", media_id=71) == {"notifications_deleted": 0}
    assert len(aula.writes) == 1


async def test_an_album_opened_has_its_own_notifications_deleted_not_its_pictures(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    shared = note(AulaAlbumSharedNotification, "AlbumShared", "Gallery", "s7", album_id=7)
    other = note(AulaGalleryNotification, "MediaAddedToAlbum", "Gallery", "8", album_id=8)
    aula.notifications = [_added(7), shared, other, album_note(7, 71)]
    await set_up(hass, freezer)
    assert await _result(client, hass, "album/mark_opened", album_id=7) == {"notifications_deleted": 2}
    assert aula.writes == [("mark_album_opened", (7,))]
    assert await _result(client, hass, "album/mark_opened", album_id=9) == {"notifications_deleted": 0}
    assert len(aula.writes) == 1


@pytest.mark.parametrize(("command", "fields", "method"), [("media/mark_seen", {"media_id": 71}, "mark_media_shown"), ("album/mark_opened", {"album_id": 7}, "mark_album_opened")])
async def test_a_picture_or_an_album_opened_is_sent_once_unlisted_and_not_read_back(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, command: str, fields: dict[str, Any], method: str
) -> None:
    aula.notifications = [album_note(7, 71), _added(7)]
    await set_up(hass, freezer)
    keyed = await _ask(client, hass, command, request_key="call-1", **fields)
    assert keyed["error"]["code"] == "invalid_format"

    async def unanswered(*_: Any) -> None:
        raise WriteUnconfirmedError("Aula gave no answer")

    setattr(aula, method, unanswered)
    reads = len(aula.reads)
    answer = await _ask(client, hass, command, **fields)
    assert (answer["error"]["code"], answer["error"]["translation_key"]) == ("home_assistant_error", "cannot_connect")
    assert answer["error"]["translation_placeholders"] == {"error": "Aula gave no answer"}
    assert answer["error"]["message"] == "Aula could not be read: Aula gave no answer"
    assert unsettled_of(hass).changes == []
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads[reads:] == ["get_notifications"]


async def test_pictures_are_marked_seen_as_opened_only_with_the_right_to(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71), _added(7)]
    await set_up(hass, freezer, options=without("gallery_seen"))
    assert await _code(client, hass, "media/mark_seen", media_id=71) == "not_allowed"
    assert await _code(client, hass, "album/mark_opened", album_id=7) == "not_allowed"
    assert aula.writes == []


async def test_clearing_by_an_automation_takes_the_shared_rights(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [invitation("5")]
    await set_up(hass, freezer, options={"shared_rights": ["unread", "clear_notifications"]})
    answer = await hass.services.async_call(
        DOMAIN, "clear_notifications", targeted(hass, "clear_notifications", {"config_entry_id": _entry_id(hass), "kind": "calendar"}), blocking=True, return_response=True, context=Context()
    )
    assert answer == {"after_error": False, "cleared": [{"kind": "calendar", "count": 1}], "threads_unread": None}
    assert aula.writes == [("clear_notifications", (["calendar"],))]


async def _unread(client: MockHAClientWebSocket, hass: HomeAssistant) -> dict[str, Any]:
    """What the unread subscription sends at once."""
    assert await _result(client, hass, "unread/subscribe") is None
    return (await client.receive_json())["event"]


async def test_unread_counts_badges_only_posts_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [
        _post(2),
        note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "2-again", post_id=2),
        note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "3", badge=False, post_id=3),
        album_note(7, 71),
        album_note(7, 72),
        _added(9),
        _request(1),
    ]
    aula.message_threads = [message_thread(3, "m3"), message_thread(4, "m4", read=True)]
    await set_up(hass, freezer)
    sent = await _unread(client, hass)
    assert [item["post_id"] for item in sent["unread"]["posts"]] == [2, 2]
    assert sent["counts"] == {
        "calendar": 0,
        "schedule": 0,
        "presence": 1,
        "messages": 1,
        "posts": 1,
        "pictures": 3,
        "documents": 0,
        "administration": 0,
        "file_scanning": 0,
    }
    pictures = (await _result(client, hass, "notification/list", kind="pictures"))["notifications"]
    assert [item["unseen_count"] for item in pictures] == [2, 1]
    listed = await _result(client, hass, "notification/list", kind="posts")
    assert "clearable" not in listed
    assert [item["unseen_count"] for item in listed["notifications"]] == [0, 0]


async def test_a_thread_unread_is_always_told_its_subject_names_and_text_only_to_who_reads_the_messages(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread_of(3, recipients=[AulaThreadRecipient("Karen Lund", "Karen Lund", "", "employee", 31)])]
    await set_up(hass, freezer, options=without("messages_read"))
    [item] = (await _result(client, hass, "notification/list", kind="messages"))["notifications"]
    thread = item["thread"]
    assert (thread["id"], thread["read"], thread["child_ids"], thread["time"]) == (3, False, [CHILD.id], at(27, 8).isoformat())
    assert (thread["subject"], thread["started_by"], thread["participants"], thread["text"]) == (None, None, [], None)
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options={"shared_rights": RIGHTS})
    await hass.async_block_till_done()
    [item] = (await _result(client, hass, "notification/list", kind="messages"))["notifications"]
    thread = item["thread"]
    assert (thread["subject"], thread["started_by"], thread["participants"], thread["text"]) == ("Tråd 3", "Karen Lund", ["Karen Lund"], "<p>Hej</p>")
