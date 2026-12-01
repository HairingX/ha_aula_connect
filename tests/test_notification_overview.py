"""Tests of the overview of what is unread, of clearing Aula's notifications, and of the pictures
marked seen as they are shown."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from aula_connect.api.models.aula_event_detail_models import AulaEventInvitation
from aula_connect.api.models.aula_notification_models import (
    AulaAlbumSharedNotification,
    AulaFileScanFailedPostNotification,
    AulaGalleryNotification,
    AulaMediaAddedToAlbumNotification,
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

from .fake_aula import CHILD, FakeAula
from .test_calendars import at, set_up, without
from .test_family_actions import TRIP, album_note
from .test_family_entities import invitation, message_thread, note, vacation_request
from .test_websocket_api import event_detail


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, **fields: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), **fields})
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


def _added(album_id: int) -> Any:
    return note(AulaMediaAddedToAlbumNotification, "MediaAddedToAlbum", "Gallery", str(album_id), album_id=album_id, album_name="Udflugt", media_ids=[])


async def test_a_kind_s_unread_items_are_told_one_by_one_an_event_read_once_for_each(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    detail = event_detail(id=5)
    aula.event_details[5] = replace(detail, invitations=[*detail.invitations, AulaEventInvitation(CHILD.id, "waiting", None)])
    aula.notifications = [invitation("5"), invitation("6"), invitation("7", badge=False), _substitute(9)]
    await set_up(hass, freezer)
    answer = await _result(client, hass, "notifications/items", kind="calendar")
    assert (answer["kind"], answer["clearable"]) == ("calendar", True)
    [first, second] = answer["items"]
    assert (first["id"], first["event_type"], first["time"], first["event_id"], first["title"]) == (
        "InvitedToEventResponseRequired:5", "invited_to_event_response_required", at(28, 9).isoformat(), 5, "Play"
    )
    assert first["child_id"] == CHILD.id
    assert first["event"]["children"] == [{"id": CHILD.id, "booked": first["event"]["children"][0]["booked"]}]
    assert second["event"] == first["event"]
    assert aula.reads.count("get_event") == 1
    schedule = await _result(client, hass, "notifications/items", kind="schedule")
    assert (schedule["clearable"], [(item["title"], item["event"]) for item in schedule["items"]]) == (False, [("Dansk", None)])
    assert aula.reads.count("get_event") == 2
    assert "get_post" not in aula.reads
    assert aula.writes == []


async def test_a_post_is_told_by_its_notification_never_read_alone_and_its_title_only_to_who_reads_the_news(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2)]
    await set_up(hass, freezer, options={"shared_rights": ["unread"]})
    [item] = (await _result(client, hass, "notifications/items", kind="posts"))["items"]
    assert (item["post_id"], item["title"]) == (2, None)
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options={"shared_rights": RIGHTS})
    await hass.async_block_till_done()
    [item] = (await _result(client, hass, "notifications/items", kind="posts"))["items"]
    assert (item["post_id"], item["title"]) == (2, "Juleklip")
    assert "get_post" not in aula.reads and "get_posts" not in aula.reads


async def test_a_picture_is_told_with_its_album_from_the_list_only_to_who_sees_the_pictures(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71), album_note(9, 91), _added(7)]
    await set_up(hass, freezer, options=without("gallery_read", "gallery_seen"))
    items = (await _result(client, hass, "notifications/items", kind="pictures"))["items"]
    assert [(item["album_id"], item["media_ids"], item["album"], item["title"]) for item in items] == [
        (7, [71], None, None), (9, [91], None, None), (7, [], None, None)
    ]
    assert "get_albums" not in aula.reads
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options={"shared_rights": RIGHTS})
    await hass.async_block_till_done()
    items = (await _result(client, hass, "notifications/items", kind="pictures"))["items"]
    assert [None if item["album"] is None else item["album"]["unread"] for item in items] == [1, None, 1]
    assert (items[0]["album"]["title"], items[2]["title"]) == ("Udflugt", "Udflugt")


async def test_pictures_are_told_without_their_albums_where_aula_cannot_list_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71)]
    await set_up(hass, freezer)
    aula.error = ConnectionError("down")
    [item] = (await _result(client, hass, "notifications/items", kind="pictures"))["items"]
    assert (item["media_ids"], item["album"]) == ([71], None)


async def test_a_vacation_request_and_a_thread_are_told_from_what_was_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_request(1), _request(2)]
    aula.vacation_requests = [vacation_request(1)]
    aula.message_threads = [message_thread(3, "m3"), message_thread(4, "m4", read=True)]
    await set_up(hass, freezer, options=without("messages_read"))
    presence = (await _result(client, hass, "notifications/items", kind="presence"))["items"]
    assert [(item["response_id"], item["title"], item["request"]) for item in presence] == [
        (1, "Juleferie", {"id": 1, "child_id": CHILD.id, "title": "Juleferie", "start": "2027-02-15", "end": "2027-02-19", "deadline": "2027-01-10", "missing_answer": True}),
        (2, "Juleferie", None),
    ]
    [thread] = (await _result(client, hass, "notifications/items", kind="messages"))["items"]
    assert (thread["id"], thread["thread_id"], thread["time"], thread["thread"]) == (3, 3, at(28, 9).isoformat(), None)
    hass.config_entries.async_update_entry(hass.config_entries.async_entries(DOMAIN)[0], options={"shared_rights": RIGHTS})
    await hass.async_block_till_done()
    [thread] = (await _result(client, hass, "notifications/items", kind="messages"))["items"]
    assert (thread["thread"]["subject"], thread["thread"]["read"]) == ("Thread 3", False)


async def test_the_overview_and_clearing_take_their_rights(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2)]
    await set_up(hass, freezer, options={"shared_rights": ["news_read", "news_seen"]})
    assert await _code(client, hass, "notifications/items", kind="posts") == "not_allowed"
    assert await _code(client, hass, "notifications/clear") == "not_allowed"
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(DOMAIN, "clear_notifications", {"config_entry_id": _entry_id(hass)}, blocking=True, return_response=True)
    assert refused.value.translation_key == "not_allowed"
    assert aula.writes == []


async def test_clearing_a_kind_clears_the_part_of_aula_it_is_in_once_and_tells_what_went(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [_post(2), _post(3), _scan(4), invitation("5"), album_note(7, 71), _added(7)]
    await set_up(hass, freezer)
    assert await _result(client, hass, "notifications/clear", kind="posts") == {"cleared": {"posts": 2, "file_scanning": 1}}
    assert aula.writes == [("clear_notifications", (["overview"],))]
    await hass.async_block_till_done()
    unread = (await _result(client, hass, "notifications/items", kind="posts"))["items"]
    assert unread == []
    # Aula clears its Gallery area alone, not the Album area its new pictures are told in.
    assert await _result(client, hass, "notifications/clear", kind="pictures") == {"cleared": {"pictures": 1}}
    await hass.async_block_till_done()
    answer = await hass.services.async_call(DOMAIN, "clear_notifications", {"config_entry_id": _entry_id(hass)}, blocking=True, return_response=True)
    assert answer == {"cleared": {"calendar": 1}}
    assert aula.writes[2] == ("clear_notifications", (["messages", "calendar", "overview", "gallery", "documents", "presence"],))
    assert await _code(client, hass, "notifications/clear", kind="schedule") == "not_supported"
    assert len(aula.writes) == 3


async def test_a_picture_shown_has_only_its_own_badges_deleted_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71), album_note(7, 71, "Alert"), album_note(7, 72)]
    await set_up(hass, freezer)
    assert await _result(client, hass, "media/shown", media_id=71) == {"marked": 1}
    assert aula.writes == [("mark_media_shown", ([71],))]
    await hass.async_block_till_done()
    assert [item["media_ids"] for item in (await _result(client, hass, "notifications/items", kind="pictures"))["items"]] == [[72]]
    assert await _result(client, hass, "media/shown", media_id=71) == {"marked": 0}
    assert len(aula.writes) == 1


async def test_an_album_opened_has_its_own_notifications_deleted_not_its_pictures(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    shared = note(AulaAlbumSharedNotification, "AlbumShared", "Gallery", "s7", album_id=7)
    other = note(AulaGalleryNotification, "MediaAddedToAlbum", "Gallery", "8", album_id=8)
    aula.notifications = [_added(7), shared, other, album_note(7, 71)]
    await set_up(hass, freezer)
    assert await _result(client, hass, "album/opened", album_id=7) == {"marked": 2}
    assert aula.writes == [("mark_album_opened", (7,))]
    assert await _result(client, hass, "album/opened", album_id=9) == {"marked": 0}
    assert len(aula.writes) == 1


async def test_pictures_are_marked_seen_as_shown_only_with_the_right_to(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71), _added(7)]
    await set_up(hass, freezer, options=without("gallery_seen"))
    assert await _code(client, hass, "media/shown", media_id=71) == "not_allowed"
    assert await _code(client, hass, "album/opened", album_id=7) == "not_allowed"
    assert aula.writes == []


async def test_clearing_by_an_automation_takes_the_shared_rights(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [invitation("5")]
    await set_up(hass, freezer, options={"shared_rights": ["unread", "clear_notifications"]})
    answer = await hass.services.async_call(
        DOMAIN, "clear_notifications", {"config_entry_id": _entry_id(hass), "kind": "calendar"}, blocking=True, return_response=True, context=Context()
    )
    assert answer == {"cleared": {"calendar": 1}}
    assert aula.writes == [("clear_notifications", (["calendar"],))]
