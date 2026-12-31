"""Tests of the subscriptions that send the news, the albums, the threads, the contact groups and
what is unread, and of when what they send is read from Aula."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import AulaAlbum, AulaContact, AulaGroup, AulaPost, AulaPosts
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.websocket_api.const import SIGNAL_WEBSOCKET_DISCONNECTED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN

from .fake_aula import CHILD, FakeAula
from .test_calendars import at, set_up
from .test_entities import thread
from .test_family_actions import AT_HOME, TRIP, album_note, post_note, tagged_note
from .test_family_entities import vacation_request
from .test_fetching import message_note, request_note
from .keys import send_keyed

ALL_POSTS = AulaPosts(
    [
        AulaPost(2, "Juleklip", "", at(27, 8), None, None, None, False, None, None, None, None, [], [], 0),
        AulaPost(1, "Kor", "", at(20, 8), None, None, None, False, None, None, None, None, [], [], 0),
    ],
    None,
    False,
)
OLDER_POSTS = AulaPosts(ALL_POSTS.posts[1:], None, False)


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


async def subscribe(client: MockHAClientWebSocket, hass: HomeAssistant, kind: str) -> tuple[int, dict[str, Any]]:
    """Subscribe to `kind` of the entry; the subscription's id, and what it sent at once."""
    answer = await _ask(client, {"type": f"aula_connect/{kind}/subscribe", "entry_id": _entry_id(hass)})
    assert answer["success"], answer
    sent = await client.receive_json()
    assert (sent["id"], sent["type"]) == (answer["id"], "event")
    return answer["id"], sent["event"]


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _round(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int, client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    """Move the clock on and refresh the data coordinator as its timer would; what `client` was
    sent meanwhile.

    The client answers the heartbeat the clock's jump makes the websocket send, by a ping, so that
    the next jump does not end its connection.
    """
    freezer.tick(timedelta(minutes=minutes))
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await client.send_json_auto_id({"type": "ping"})
    sent = list[dict[str, Any]]()
    while (message := await client.receive_json())["type"] != "pong":
        sent.append(message)
    return sent


def _ids(sent: dict[str, Any], kind: str) -> list[tuple[int, Any]]:
    flag = {"posts": "unread", "albums": "unseen_count", "threads": "read"}[kind]
    return [(item["id"], item[flag]) for item in sent[kind]]


async def test_the_posts_are_read_when_first_subscribed_to_and_sent_to_every_subscriber_from_that_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_ws_client: WebSocketGenerator
) -> None:
    aula.posts = ALL_POSTS
    other = await hass_ws_client(hass)
    await set_up(hass, freezer)
    assert "get_posts" not in aula.reads
    _, sent = await subscribe(client, hass, "post")
    assert _ids(sent, "posts") == [(2, False), (1, False)]
    _, again = await subscribe(other, hass, "post")
    assert again == sent
    assert aula.reads.count("get_posts") == 1


async def test_the_posts_are_never_read_at_an_interval_while_subscribed_to(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    await subscribe(client, hass, "post")
    await _tick(hass, freezer, 180)
    assert aula.reads.count("get_posts") == 1


async def test_the_posts_are_read_again_when_subscribed_to_anew(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    watch, _ = await subscribe(client, hass, "post")
    assert (await _ask(client, {"type": "unsubscribe_events", "subscription": watch}))["success"]
    await subscribe(client, hass, "post")
    assert aula.reads.count("get_posts") == 2


async def test_a_notification_of_a_post_that_comes_while_subscribed_to_reads_the_posts_and_sends_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    watch, sent = await subscribe(client, hass, "post")
    assert _ids(sent, "posts") == [(1, False)]
    aula.posts = ALL_POSTS
    aula.notifications = [post_note(2)]
    [told] = await _round(hass, freezer, 5, client)
    assert (told["id"], _ids(told["event"], "posts")) == (watch, [(2, True), (1, False)])
    assert aula.reads.count("get_posts") == 2
    aula.notifications = []
    [told] = await _round(hass, freezer, 5, client)
    assert _ids(told["event"], "posts") == [(2, False), (1, False)]
    assert aula.reads.count("get_posts") == 2


async def test_a_notification_of_a_post_while_no_one_shows_them_reads_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    watch, _ = await subscribe(client, hass, "post")
    await _ask(client, {"type": "unsubscribe_events", "subscription": watch})
    aula.notifications = [post_note(2)]
    await _round(hass, freezer, 5, client)
    assert aula.reads.count("get_posts") == 1


async def test_a_post_that_appears_reads_the_notifications_first_where_they_are_a_minute_old(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    await subscribe(client, hass, "post")
    aula.posts = ALL_POSTS
    aula.notifications = [post_note(2)]
    freezer.tick(timedelta(minutes=2))
    aula.reads.clear()
    await client.send_json_auto_id({"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "post"})
    sent, answered = await client.receive_json(), await client.receive_json()
    assert answered["success"]
    assert aula.reads == ["get_posts", "get_notifications"]
    assert _ids(sent["event"], "posts") == [(2, True), (1, False)]


async def test_a_post_that_appears_within_a_minute_of_the_notifications_reads_nothing_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    await subscribe(client, hass, "post")
    aula.posts = ALL_POSTS
    aula.reads.clear()
    await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "post"})
    assert aula.reads == ["get_posts"]


async def test_the_albums_are_read_again_at_45_minutes_while_subscribed_to(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    await set_up(hass, freezer)
    _, sent = await subscribe(client, hass, "album")
    assert _ids(sent, "albums") == [(7, 0)]
    await _tick(hass, freezer, 44)
    assert aula.reads.count("get_albums") == 1
    await _tick(hass, freezer, 1)
    assert aula.reads.count("get_albums") == 2


async def test_the_albums_first_subscribed_to_are_read_only_where_45_minutes_old(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    albums = entry.runtime_data.albums_coordinator
    (await albums.async_subscribe(lambda: None))()
    await _tick(hass, freezer, 44)
    (await albums.async_subscribe(lambda: None))()
    assert aula.reads.count("get_albums") == 1
    await _tick(hass, freezer, 1)
    unsubscribe = await albums.async_subscribe(lambda: None)
    assert aula.reads.count("get_albums") == 2
    unsubscribe()
    await _tick(hass, freezer, 120)
    assert aula.reads.count("get_albums") == 2


async def test_a_new_picture_in_an_album_already_subscribed_to_reads_the_albums_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71)]
    await set_up(hass, freezer)
    _, sent = await subscribe(client, hass, "album")
    assert _ids(sent, "albums") == [(7, 1)]
    aula.notifications = [album_note(7, 71), album_note(7, 72)]
    [told] = await _round(hass, freezer, 5, client)
    assert aula.reads.count("get_albums") == 2
    assert _ids(told["event"], "albums") == [(7, 2)]
    # One seen in Aula reads nothing.
    aula.notifications = [album_note(7, 72)]
    await _round(hass, freezer, 5, client)
    assert aula.reads.count("get_albums") == 2


async def test_a_subscription_to_what_cannot_be_read_is_refused_without_its_token(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, caplog: pytest.LogCaptureFixture
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_albums", side_effect=ConnectionError("url: /api?access_token=secret")):
        answer = await _ask(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)})
    assert answer["error"]["code"] == "home_assistant_error"
    assert "secret" not in str(answer) and "secret" not in caplog.text


@pytest.mark.parametrize(
    ("kind", "method"), [("thread", "get_message_thread_page"), ("unread", "get_notifications"), ("unread", "get_message_thread_page")]
)
async def test_the_messages_and_what_is_unread_never_read_are_read_at_the_start_or_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, kind: str, method: str
) -> None:
    with patch.object(aula, method, side_effect=ConnectionError("down")):
        await set_up(hass, freezer)
        answer = await _ask(client, {"type": f"aula_connect/{kind}/subscribe", "entry_id": _entry_id(hass)})
    assert answer["error"]["code"] == "home_assistant_error"
    aula.notifications = [message_note(3)]
    aula.message_threads = [thread("Trip", id=3, read=False)]
    _, sent = await subscribe(client, hass, kind)
    found = [thread["id"] for thread in sent["threads"]] if kind == "thread" else [item["thread_id"] for item in sent["unread"]["messages"]]
    assert found == [3]


async def test_the_threads_unread_are_sent_in_aula_s_order(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread("Trip", id=4, read=False), thread("Sick", id=3, read=False)]
    await set_up(hass, freezer)
    _, sent = await subscribe(client, hass, "unread")
    assert [found["thread_id"] for found in sent["unread"]["messages"]] == [4, 3]


async def test_a_subscription_whose_login_aula_no_longer_accepts_asks_to_log_in_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_posts", side_effect=AulaCredentialError("expired")):
        answer = await _ask(client, {"type": "aula_connect/post/subscribe", "entry_id": _entry_id(hass)})
    assert answer["error"]["code"] == "home_assistant_error"
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow.get("context", {}).get("source") for flow in flows] == ["reauth"]


async def test_what_is_subscribed_to_and_read_again_but_cannot_be_keeps_what_was_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    await set_up(hass, freezer)
    watch, _ = await subscribe(client, hass, "album")
    with patch.object(aula, "get_albums", side_effect=ConnectionError("down")):
        assert (await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "album"}))["success"]
    aula.notifications = [album_note(7, 71)]
    with patch.object(aula, "get_albums", side_effect=ConnectionError("down")):
        sent = await _round(hass, freezer, 5, client)
    assert sent == [{"id": watch, "type": "event", "event": {"albums": [{**_album_sent(), "unseen_count": 1}]}}]


def _album_sent() -> dict[str, Any]:
    return {
        "id": 7,
        "title": "Udflugt",
        "description": "Turen til skoven",
        "time": at(24, 9).isoformat(),
        "creator": {"name": "Karen Lund", "role": None},
        "creator_picture": None,
        "thumbnails": [AT_HOME],
        "unseen_count": 0,
    }


async def test_the_threads_subscribed_to_are_read_when_a_quarter_old_and_hourly_when_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread("Trip", id=2, read=False)]
    await set_up(hass, freezer)
    reads = aula.reads.count("get_message_thread_page")
    watch, sent = await subscribe(client, hass, "thread")
    assert _ids(sent, "threads") == [(2, False)]
    assert aula.reads.count("get_message_thread_page") == reads
    await _round(hass, freezer, 15, client)
    assert aula.reads.count("get_message_thread_page") == reads + 1
    await _ask(client, {"type": "unsubscribe_events", "subscription": watch})
    await _round(hass, freezer, 30, client)
    assert aula.reads.count("get_message_thread_page") == reads + 1
    await subscribe(client, hass, "thread")
    assert aula.reads.count("get_message_thread_page") == reads + 2


async def test_a_thread_marked_read_is_read_again_and_sent_without_waiting_for_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread("Trip", id=2, read=False)]
    await set_up(hass, freezer)
    watch, _ = await subscribe(client, hass, "thread")
    aula.message_threads = [thread("Trip", id=2, read=True)]
    marked = await _ask(client, {"type": "aula_connect/thread/mark_read", "entry_id": _entry_id(hass), "thread_id": 2})
    assert marked["result"] == {"after_error": False, "changed": False}
    await hass.async_block_till_done(wait_background_tasks=True)
    sent = await client.receive_json()
    assert (sent["id"], _ids(sent["event"], "threads")) == (watch, [(2, True)])


async def test_the_threads_are_read_again_now_on_a_refresh(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.reads.clear()
    for kind in ("thread", "notification"):
        assert (await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": kind}))["success"]
        freezer.tick(timedelta(seconds=11))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads.count("get_message_thread_page") == 1
    assert aula.reads.count("get_notifications") == 2
    assert "get_daily_overviews" not in aula.reads


async def test_the_vacation_requests_are_read_when_a_quarter_old_while_a_day_is_shown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    reads = aula.reads.count("get_vacation_requests")
    children = await _ask(client, {"type": "aula_connect/child/subscribe"})
    [child] = (await client.receive_json())["event"]["children"]
    assert child["vacation_requests_pending"] == 0
    answer = await _ask(client, {"type": "aula_connect/day/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-29"})
    assert answer["success"], answer
    await client.receive_json()
    aula.vacation_requests = [vacation_request(5)]
    told = await _round(hass, freezer, 15, client)
    assert aula.reads.count("get_vacation_requests") == reads + 1
    [child] = [message["event"]["children"][0] for message in told if message["id"] == children["id"]]
    assert child["vacation_requests_pending"] == 1


async def test_the_vacation_requests_a_quarter_old_are_read_at_once_when_a_day_is_shown(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    reads = aula.reads.count("get_vacation_requests")
    coordinator.async_subscribe("vacation requests")()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads.count("get_vacation_requests") == reads
    freezer.tick(timedelta(minutes=15))
    coordinator.async_subscribe("vacation requests")()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads.count("get_vacation_requests") == reads + 1


async def test_a_day_sent_again_unchanged_is_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    answer = await _ask(client, {"type": "aula_connect/day/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-29"})
    await client.receive_json()
    [entry] = hass.config_entries.async_entries(DOMAIN)
    entry.runtime_data.data_coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert (await _ask(client, {"type": "unsubscribe_events", "subscription": answer["id"]}))["type"] == "result"


async def test_a_child_whose_device_is_disabled_ends_its_subscriptions_and_is_back_once_enabled(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    today = await _ask(client, {"type": "aula_connect/day/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-29"})
    await client.receive_json()
    registry = dr.async_get(hass)
    device = registry.async_get_child_device_by_identifier((DOMAIN, f"{_entry_id(hass)}_{CHILD.id}"), _entry_id(hass))
    assert device is not None
    registry.async_update_child_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await client.receive_json() == {"id": today["id"], "type": "event", "event": {"ended": True}}
    refused = await _ask(client, {"type": "aula_connect/day/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-29"})
    assert refused["error"]["code"] == "not_found"
    registry.async_update_child_device(device.id, disabled_by=None)
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    again = await _ask(client, {"type": "aula_connect/day/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2026-12-28", "end": "2026-12-29"})
    assert again["success"]


async def test_the_contact_lists_are_kept_in_memory_a_week_and_read_again_on_refresh(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.groups = {CHILD.id: [AulaGroup(61, "3A", "S1", True)]}
    aula.contacts = {61: [AulaContact(5, "Bo Sample", "Bo", "child", None, None, None, None, None, [])]}
    await set_up(hass, freezer)
    _, sent = await subscribe(client, hass, "contact_group")
    assert sent == {"contact_groups": [{"id": 61, "name": "3A", "default": True, "child_ids": [CHILD.id]}]}
    contacts = {"type": "aula_connect/contact_group/get", "entry_id": _entry_id(hass), "contact_group_id": 61}
    for _ in range(2):
        assert [child["id"] for child in (await _ask(client, contacts))["result"]["children"]] == [5]
    assert (aula.reads.count("get_groups"), aula.reads.count("get_contacts")) == (1, 1)
    assert (await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "contact_group"}))["success"]
    await _ask(client, contacts)
    assert (aula.reads.count("get_groups"), aula.reads.count("get_contacts")) == (2, 2)


async def test_a_contact_list_is_forgotten_a_week_after_it_was_read_and_when_the_entry_is_unloaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.groups = {CHILD.id: [AulaGroup(61, "3A", "S1", True), AulaGroup(62, "SFO", "S1", False)]}
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    contacts = entry.runtime_data.contacts_coordinator
    await contacts.async_contacts(61)
    await _tick(hass, freezer, 6 * 24 * 60)
    await contacts.async_contacts(62)
    assert contacts.kept == {61, 62}
    await _tick(hass, freezer, 24 * 60)
    assert contacts.kept == {62}
    await contacts.async_contacts(61)
    assert aula.reads.count("get_contacts") == 3
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert contacts.kept == set()


async def test_the_contact_lists_are_forgotten_when_the_entry_is_reloaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.groups = {CHILD.id: [AulaGroup(61, "3A", "S1", True)]}
    await set_up(hass, freezer)
    contacts = {"type": "aula_connect/contact_group/get", "entry_id": _entry_id(hass), "contact_group_id": 61}
    await _ask(client, contacts)
    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    await _ask(client, contacts)
    assert (aula.reads.count("get_groups"), aula.reads.count("get_contacts")) == (2, 2)


async def test_a_contact_list_whose_groups_cannot_be_read_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_groups", side_effect=ConnectionError("down")):
        answer = await _ask(client, {"type": "aula_connect/contact_group/get", "entry_id": _entry_id(hass), "contact_group_id": 61})
    assert answer["error"]["code"] == "home_assistant_error"


async def test_what_is_unread_is_sent_by_kind_from_the_notifications_and_again_when_it_changes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [post_note(2), album_note(7, 71), message_note(3), request_note(5)]
    aula.message_threads = [thread("Trip", id=3, read=True), thread("Meeting", id=4, read=False)]
    await set_up(hass, freezer)
    watch, sent = await subscribe(client, hass, "unread")
    unread = sent["unread"]
    assert sorted(unread) == ["administration", "calendar", "documents", "file_scanning", "messages", "pictures", "posts", "presence", "schedule"]
    assert [(item["key"], item["event_type"], item["post_id"]) for item in unread["posts"]] == [("PostSharedWithMe:2", "post_shared_with_me", 2)]
    assert [(item["album_id"], item["media_ids"]) for item in unread["pictures"]] == [(7, [71])]
    # A thread is unread by its own read mark, as the entity counts it.
    assert [(item["key"], item["event_type"], item["thread_id"]) for item in unread["messages"]] == [("4", None, 4)]
    state = hass.states.get("binary_sensor.aula_unread_message")
    assert state is not None and state.attributes["total"] == 1
    assert [item["vacation_request_id"] for item in unread["presence"]] == [5]
    assert unread["calendar"] == []
    assert await _round(hass, freezer, 5, client) == []
    aula.notifications = [post_note(2)]
    [told] = await _round(hass, freezer, 5, client)
    assert (told["id"], told["event"]["unread"]["pictures"], len(told["event"]["unread"]["posts"])) == (watch, [], 1)


async def test_the_unseen_pictures_of_one_album_are_one_item_as_aula_counts_its_gallery(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.notifications = [album_note(7, 71), album_note(9, 91), album_note(7, 72), tagged_note(5)]
    await set_up(hass, freezer)
    _, sent = await subscribe(client, hass, "unread")
    assert [(item["album_id"], item["media_ids"]) for item in sent["unread"]["pictures"]] == [(7, [71, 72]), (9, [91]), (None, [5])]
    state = hass.states.get("binary_sensor.aula_unread_gallery")
    assert state is not None and state.attributes["total"] == 3


async def test_each_subscription_takes_its_right_and_ends_with_the_entry(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer, options={"shared_rights": ["news_read"]})
    for kind in ("album", "thread", "contact_group", "unread"):
        refused = await _ask(client, {"type": f"aula_connect/{kind}/subscribe", "entry_id": _entry_id(hass)})
        assert refused["error"]["code"] == "not_allowed", kind
    refused = await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "notification"})
    assert refused["error"]["code"] == "not_allowed"
    missing = await _ask(client, {"type": "aula_connect/post/subscribe", "entry_id": "gone"})
    assert missing["error"]["code"] == "not_found"
    watch, _ = await subscribe(client, hass, "post")
    assert await hass.config_entries.async_unload(_entry_id(hass))
    assert await client.receive_json() == {"id": watch, "type": "event", "event": {"ended": True}}
    assert (await _ask(client, {"type": "unsubscribe_events", "subscription": watch}))["success"]


async def test_the_unread_is_sent_only_to_a_user_who_may_see_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    aula.albums = [TRIP]
    aula.notifications = [post_note(2), album_note(7, 71)]
    await set_up(hass, freezer, options={"shared_rights": ["news_read", "gallery_read"]})
    _, posts = await subscribe(client, hass, "post")
    assert _ids(posts, "posts") == [(2, False), (1, False)]
    _, albums = await subscribe(client, hass, "album")
    assert _ids(albums, "albums") == [(7, 0)]


async def test_a_subscription_whose_entry_is_unloaded_while_it_is_read_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    posts = entry.runtime_data.posts_coordinator
    read = aula.get_posts

    async def unloading(*args: Any) -> AulaPosts:
        assert await hass.config_entries.async_unload(entry_id)
        return await read(*args)

    with patch.object(aula, "get_posts", unloading):
        answer = await _ask(client, {"type": "aula_connect/post/subscribe", "entry_id": entry_id})
    assert answer["error"]["code"] == "not_found"
    assert not posts.subscribed


async def test_a_subscription_whose_connection_closes_while_it_is_read_leaves_nothing_behind(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    read = aula.get_posts
    reading, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    # Home Assistant runs a listener not marked a callback in its executor, where setting an
    # asyncio event someone awaits fails.
    @callback
    def disconnected() -> None:
        closed.set()

    async_dispatcher_connect(hass, SIGNAL_WEBSOCKET_DISCONNECTED, disconnected)

    async def waiting(*args: Any) -> AulaPosts:
        reading.set()
        await release.wait()
        return await read(*args)

    with patch.object(aula, "get_posts", waiting):
        await client.send_json_auto_id({"type": "aula_connect/post/subscribe", "entry_id": entry.entry_id})
        await reading.wait()
        await client.close()
        await closed.wait()
        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert not entry.runtime_data.posts_coordinator.subscribed
    aula.notifications = [post_note(2)]
    await entry.runtime_data.data_coordinator.async_read("notifications")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads.count("get_posts") == 1


async def test_a_part_read_apart_from_a_round_that_fails_is_logged_without_its_token(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    with patch.object(aula, "get_daily_overviews", side_effect=ConnectionError("url: /api?access_token=secret")):
        await coordinator.async_read("daily overviews")
    assert "Aula could not be read for daily overviews" in caplog.text
    assert "secret" not in caplog.text and "Traceback" not in caplog.text
    with patch.object(aula, "get_notifications", side_effect=AulaCredentialError("expired")):
        await coordinator.async_read("notifications")
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow.get("context", {}).get("source") for flow in flows] == ["reauth"]


async def test_a_notification_of_a_message_read_apart_from_a_round_reads_the_threads_too(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    aula.notifications = [message_note(2), request_note(5)]
    aula.message_threads = [thread("Trip", id=2, read=False)]
    aula.reads.clear()
    await coordinator.async_read("notifications")
    assert sorted(aula.reads) == ["get_message_thread_page", "get_notifications", "get_vacation_requests"]
    aula.reads.clear()
    await coordinator.async_read("notifications", older_than=timedelta(minutes=1))
    assert aula.reads == []


async def test_a_new_album_reads_the_notifications_first(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    await subscribe(client, hass, "album")
    aula.albums = [AulaAlbum(8, "Juleklip", "", None, None, [])]
    aula.notifications = [album_note(8, 81)]
    freezer.tick(timedelta(minutes=2))
    aula.reads.clear()
    await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "album"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads == ["get_albums", "get_notifications"]


async def test_the_albums_subscribed_to_are_read_again_45_minutes_after_they_were_read_not_after_subscribing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    albums = entry.runtime_data.albums_coordinator
    (await albums.async_subscribe(lambda: None))()
    await _tick(hass, freezer, 40)
    unsubscribe = await albums.async_subscribe(lambda: None)
    assert aula.reads.count("get_albums") == 1
    await _tick(hass, freezer, 5)
    assert aula.reads.count("get_albums") == 2
    unsubscribe()


async def test_the_albums_older_than_45_minutes_are_read_again_for_a_second_subscriber(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.albums = [TRIP]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    albums = entry.runtime_data.albums_coordinator
    first = await albums.async_subscribe(lambda: None)
    with patch.object(aula, "get_albums", side_effect=ConnectionError("down")):
        await _tick(hass, freezer, 50)
        # What was read before is kept and shown where it cannot be read again.
        second = await albums.async_subscribe(lambda: None)
    assert albums.data == [TRIP]
    third = await albums.async_subscribe(lambda: None)
    assert aula.reads.count("get_albums") == 2
    for unsubscribe in (first, second, third):
        unsubscribe()


async def test_a_notification_of_a_post_that_comes_while_the_posts_are_read_reads_them_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    posts = entry.runtime_data.posts_coordinator
    unsubscribe = await posts.async_subscribe(lambda: None)
    read = aula.get_posts

    async def notified_meanwhile(*args: Any) -> AulaPosts:
        found = await read(*args)
        aula.notifications = [post_note(2)]
        await entry.runtime_data.data_coordinator.async_read("notifications")
        return found

    with patch.object(aula, "get_posts", notified_meanwhile):
        await posts.async_refresh()
    aula.posts = ALL_POSTS
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [post.id for post in posts.data.posts] == [2, 1]
    unsubscribe()


async def test_threads_read_apart_from_a_round_count_where_they_do_not_match_the_notifications(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    before = coordinator.mismatches
    aula.message_threads = [thread("Trip", id=2, read=False)]
    await coordinator.async_read("message threads")
    assert coordinator.mismatches == before + 1


async def test_a_refresh_within_ten_seconds_of_one_answers_at_once_and_reads_at_their_end(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    await subscribe(client, hass, "post")
    refresh = {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "post"}
    assert (await _ask(client, refresh))["success"]
    assert aula.reads.count("get_posts") == 2
    assert (await _ask(client, refresh))["success"]
    assert aula.reads.count("get_posts") == 2
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aula.reads.count("get_posts") == 3
