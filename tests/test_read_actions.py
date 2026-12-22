"""Tests of the actions that answer with what the websocket API sends, as the user calling may see it."""

from __future__ import annotations

from aula_connect.api.models.module import AulaEventResponse, AulaMessageType, AulaOpeningHoursType
from dataclasses import replace
from datetime import date, time, timedelta
from typing import Any
from unittest.mock import ANY

import probatio
import pytest
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.aula_event_detail_models import AulaEventInvitation
from aula_connect.api.models.aula_message_thread_models import AulaAttachmentKind, AulaMessage, AulaMessageAttachment
from aula_connect.api.models.module import (
    AulaAlbumMedia,
    AulaClosedDay,
    AulaGroup,
    AulaMedia,
    AulaOpeningDay,
    AulaPost,
    AulaPostAttachment,
    AulaPosts,
    AulaVacation,
    AulaVacationRequestDetail,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockUser, async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import CHILD, FakeAula
from .test_calendars import at, set_up
from .test_family_actions import TRIP, album_note, contact_of, post_note, thread_of
from .test_family_entities import message_thread, vacation_request
from .test_websocket_api import event_detail
from .targets import targeted


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _get(hass: HomeAssistant, action: str, *, context: Context | None = None, **data: Any) -> Any:
    return await hass.services.async_call(
        DOMAIN, action, targeted(hass, action, {"config_entry_id": _entry_id(hass), **data}), blocking=True, return_response=True, context=context
    )


JULEKLIP = AulaPost(2, "Juleklip", "<p>Fredag</p>", at(27, 8), None, None, None, False, None, None, None, None, [], [], 0)
PICTURE = AulaMedia(71, False, "Skoven", None, at(24, 9), "https://media.example/71/m.jpg", None, None, [CHILD.id, 99], "Karen Lund", "employee", ["Alma Example"])


async def test_the_actions_answer_with_what_the_websocket_commands_send(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    aula.posts = AulaPosts([JULEKLIP], None, False)
    aula.post = {2: JULEKLIP}
    aula.albums = [TRIP]
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: PICTURE}
    aula.notifications = [post_note(2), album_note(7, 71)]
    aula.message_threads = [thread_of(2)]
    aula.older_threads = [thread_of(5)]
    aula.thread_messages = {2: []}
    aula.groups = {CHILD.id: [AulaGroup(61, "3.B", "S1", True)]}
    aula.contacts = {61: [contact_of(41, "Sam Sample")]}
    aula.closed_days = [AulaClosedDay("S1", "Juleferie", date(2026, 12, 21), date(2027, 1, 1))]
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 28), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17))]
    aula.vacations = [AulaVacation(4, CHILD.id, date(2027, 7, 5), date(2027, 7, 9), "Sommer", True)]
    aula.vacation_requests = [vacation_request(1)]
    aula.vacation_request_details = {1: AulaVacationRequestDetail(1, CHILD.id, date(2027, 2, 15), date(2027, 2, 19), None, False, True, None, [])}
    aula.event_details[3] = event_detail()
    await set_up(hass, freezer)
    child: dict[str, Any] = {"child_id": CHILD.id}

    assert [(post["id"], post["unread"]) for post in (await _get(hass, "get_posts"))["posts"]] == [(2, True)]
    assert (await _get(hass, "get_post", post_id=2))["post"]["title"] == "Juleklip"
    assert [(album["id"], album["unseen_count"]) for album in (await _get(hass, "get_albums"))["albums"]] == [(7, 1)]
    album = await _get(hass, "get_album", album_id=7)
    assert (album["media_count"], album["more"], [(media["id"], media["unseen"], media["child_ids"]) for media in album["media"]]) == (
        1,
        False,
        [(71, True, [CHILD.id])],
    )
    assert (await _get(hass, "get_album", album_id=7, page=1))["media"] == []
    assert (await _get(hass, "get_media", media_id=71))["media"] == album["media"][0]
    newest = await _get(hass, "get_threads")
    assert ([thread["id"] for thread in newest["threads"]], newest["more"]) == ([2], True)
    older = await _get(hass, "get_threads", page=1)
    assert ([thread["id"] for thread in older["threads"]], older["more"]) == ([5], False)
    assert [thread["id"] for thread in (await _get(hass, "get_threads", page=0))["threads"]] == [2]
    with pytest.raises(probatio.Invalid):
        await _get(hass, "get_threads", page=-1)
    assert (await _get(hass, "get_thread", thread_id=2))["thread"]["id"] == 2
    aula.thread_messages[5] = []
    aula.pages.clear()
    assert (await _get(hass, "get_thread", thread_id=5, page=1))["thread"]["id"] == 5
    assert aula.pages == [1]
    with pytest.raises(probatio.Invalid):
        await _get(hass, "get_thread", thread_id=5, page=-1)
    hours = await _get(hass, "get_opening_hours", start="2026-12-28", end="2026-12-29", **child)
    closure = {"reason": "closed_period", "name": "Juleferie", "start": "2026-12-21", "end": "2027-01-02"}
    assert hours["days"] == [{"date": "2026-12-28", "institution": {"open": False, "hours": None, "closure": closure}}]
    assert [vacation["vacation_id"] for vacation in (await _get(hass, "get_vacations", **child))["vacations"]] == [4]
    assert [request["id"] for request in (await _get(hass, "get_vacation_requests", **child))["vacation_requests"]] == [1]
    assert (await _get(hass, "get_event", event_id=3, **child))["event"]["booked"] is not None
    unread = (await _get(hass, "get_notifications"))["unread"]
    assert ([item["post_id"] for item in unread["posts"]], [item["media_ids"] for item in unread["pictures"]]) == ([2], [[71]])
    assert [item["thread_id"] for item in unread["messages"]] == [2]
    assert aula.writes == []


async def test_the_actions_of_the_news_and_the_messages_answer_with_no_link_of_aula_s(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    """Home Assistant keeps an action's response in a trace on disk; the websocket API keeps Aula's links."""
    picture = AulaPostAttachment("Tur.jpg", "https://files.example/tur?Signature=a", "https://files.example/small?Signature=a", True)
    post = replace(JULEKLIP, attachments=[picture, AulaPostAttachment("Seddel.pdf", "https://files.example/seddel", None, False)])
    aula.posts = AulaPosts([post], None, False)
    aula.post = {2: post}
    attached = [
        AulaMessageAttachment("Tur.jpg", AulaAttachmentKind.MEDIA, "https://files.example/tur", "https://files.example/small"),
        AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, "https://files.example/brev"),
    ]
    aula.message_threads = [thread_of(2)]
    aula.thread_messages = {2: [AulaMessage("m1", AulaMessageType.MESSAGE, at(26, 8), attachments=attached)]}
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    posts = await _get(hass, "get_posts")
    one = await _get(hass, "get_post", post_id=2)
    thread = await _get(hass, "get_thread", thread_id=2)
    assert "files.example" not in str([posts, one, thread])
    unlinked = [
        {"name": "Tur.jpg", "url": None, "thumbnail": None, "media": True, "format": "picture", "file": ANY, "preview": ANY},
        {"name": "Seddel.pdf", "url": None, "thumbnail": None, "media": False, "format": "pdf", "file": ANY, "preview": None},
    ]
    assert posts["posts"][0]["attachments"] == one["post"]["attachments"] == unlinked
    assert thread["messages"][0]["attachments"] == [
        {"name": "Tur.jpg", "kind": "media", "url": None, "thumbnail": None, "format": "picture", "file": ANY, "preview": ANY},
        {"name": "Brev.pdf", "kind": "file", "url": None, "thumbnail": None, "format": "pdf", "file": ANY, "preview": None},
    ]
    await client.send_json_auto_id({"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 2})
    answer = await client.receive_json()
    assert answer["result"]["messages"][0]["attachments"][0]["url"] == "https://files.example/tur"


async def test_reading_the_news_or_albums_by_action_reads_them_as_a_subscription_would(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    """The news, which has no interval, is read again unless it is subscribed to; the albums once 45 minutes old."""
    aula.posts = AulaPosts([JULEKLIP], None, False)
    aula.albums = [TRIP]
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    await _get(hass, "get_posts")
    await _get(hass, "get_posts")
    assert aula.reads.count("get_posts") == 2
    await client.send_json_auto_id({"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert (await client.receive_json())["success"]
    await _get(hass, "get_posts")
    assert aula.reads.count("get_posts") == 3

    await _get(hass, "get_albums")
    await _get(hass, "get_albums")
    assert aula.reads.count("get_albums") == 1
    freezer.tick(timedelta(minutes=45))
    async_fire_time_changed(hass)
    await _get(hass, "get_albums")
    assert aula.reads.count("get_albums") == 2


async def test_a_list_aula_cannot_be_read_for_says_so(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    aula.error = ConnectionError("down")
    with pytest.raises(HomeAssistantError) as failed:
        await _get(hass, "get_albums")
    assert (failed.value.translation_key, failed.value.translation_placeholders) == ("cannot_connect", {"error": "down"})
    aula.error = AulaCredentialError("refused")
    with pytest.raises(HomeAssistantError) as expired:
        await _get(hass, "get_posts")
    assert expired.value.translation_key == "login_expired"


async def test_what_aula_does_not_have_or_a_period_too_long_is_said(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    asked: list[tuple[str, dict[str, Any], str]] = [
        ("get_post", {"post_id": 9}, "post_not_found"),
        ("get_media", {"media_id": 9}, "media_not_found"),
        ("get_event", {"event_id": 9}, "event_not_found"),
        ("get_event", {"event_id": 9, "child_id": 99}, "service_device_not_found"),
        ("get_opening_hours", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2027-03-01"}, "invalid_period"),
        ("get_opening_hours", {"child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-27"}, "invalid_period"),
    ]
    for action, data, key in asked:
        with pytest.raises(ServiceValidationError) as refused:
            await _get(hass, action, **data)
        assert refused.value.translation_key == key, action
    assert aula.writes == []


async def test_an_event_tells_the_entry_s_children_aula_lists_as_invited(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    detail = event_detail()
    aula.event_details[3] = replace(detail, invitations=[*detail.invitations, AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None)])
    await set_up(hass, freezer)
    answer = (await _get(hass, "get_event", event_id=3))["event"]
    assert (answer["booked"], [child["child_id"] for child in answer["children"]]) == (None, [CHILD.id])


async def test_an_event_leaves_out_a_child_whose_device_is_disabled_before_aula_is_read_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    detail = event_detail()
    aula.event_details[3] = replace(detail, invitations=[*detail.invitations, AulaEventInvitation(CHILD.id, AulaEventResponse.WAITING, None)])
    await set_up(hass, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    async def unanswered() -> None:
        return None

    monkeypatch.setattr(entry.runtime_data.data_coordinator, "async_request_refresh", unanswered)
    registry = dr.async_get(hass)
    device = registry.async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_{CHILD.id}"), entry.entry_id)
    assert device is not None
    registry.async_update_child_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done()
    assert [child.id for child in entry.runtime_data.data_coordinator.data.children] == [CHILD.id]
    assert (await _get(hass, "get_event", event_id=3))["event"]["children"] == []


async def test_the_actions_take_the_rights_of_the_user_calling_and_an_automation_the_shared_ones(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser, hass_read_only_user: MockUser
) -> None:
    aula.posts = AulaPosts([JULEKLIP], None, False)
    aula.notifications = [post_note(2)]
    aula.message_threads = [message_thread(1, "m1")]
    hass.states.async_set("person.pat", "home", {"user_id": hass_admin_user.id})
    await set_up(hass, freezer, options={"person": "person.pat", "owner_rights": RIGHTS, "shared_rights": ["news_read"]})
    owner = Context(user_id=hass_admin_user.id)
    for context in (Context(), Context(user_id=hass_read_only_user.id)):
        assert [post["unread"] for post in (await _get(hass, "get_posts", context=context))["posts"]] == [False]
        for action in ("get_threads", "get_notifications", "get_albums", "clear_notifications"):
            with pytest.raises(ServiceValidationError) as refused:
                await _get(hass, action, context=context)
            assert refused.value.translation_key == "right_missing", action
    assert [post["unread"] for post in (await _get(hass, "get_posts", context=owner))["posts"]] == [True]
    assert [thread["read"] for thread in (await _get(hass, "get_threads", context=owner))["threads"]] == [False]
    assert aula.writes == []


async def test_a_thread_s_read_mark_is_told_only_to_who_may_see_what_is_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    aula.message_threads = [message_thread(1, "m1")]
    client = await hass_ws_client(hass)
    await set_up(hass, freezer, options={"shared_rights": ["messages_read"]})
    assert (await _get(hass, "get_thread", context=Context(), thread_id=1))["thread"]["read"] is True
    await client.send_json_auto_id({"type": "aula_connect/thread/get", "entry_id": _entry_id(hass), "thread_id": 1})
    assert (await client.receive_json())["result"]["thread"]["read"] is True
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": ["messages_read", "unread"]})
    await hass.async_block_till_done()
    assert (await _get(hass, "get_thread", context=Context(), thread_id=1))["thread"]["read"] is False
