"""Tests of what is read of Aula only when it is looked at, kept for every viewer alike."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.models.module import AulaPost, AulaPostNotification, AulaPosts
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN

from .fake_aula import FakeAula
from .test_calendars import at, set_up
from .test_entities import notification, thread
from .test_family_actions import TRIP, album_note, post_note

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
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def _posts(hass: HomeAssistant, client: MockHAClientWebSocket) -> list[tuple[int, bool]]:
    answer = await _ask(client, {"type": "aula_connect/posts", "entry_id": _entry_id(hass)})
    return [(post["id"], post["new"]) for post in answer["result"]["posts"]]


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _watch(hass: HomeAssistant, client: MockHAClientWebSocket, *kinds: str) -> int:
    answer = await _ask(client, {"type": "aula_connect/changes/subscribe", "entry_id": _entry_id(hass), "kinds": list(kinds)})
    assert answer["success"], answer
    return answer["id"]


async def test_every_viewer_is_shown_the_same_posts_read_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    assert await _posts(hass, client) == await _posts(hass, client) == [(2, False), (1, False)]
    assert aula.reads.count("get_posts") == 1


async def test_posts_watched_are_read_again_once_old_and_the_watchers_told(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    await _posts(hass, client)
    watch = await _watch(hass, client, "posts")
    aula.posts = ALL_POSTS
    await _tick(hass, freezer, 15)
    assert await client.receive_json() == {"id": watch, "type": "event", "event": {"changed": "posts"}}
    assert aula.reads.count("get_posts") == 2
    # Appeared since the read before, it is new until the notifications are read again.
    assert await _posts(hass, client) == [(2, True), (1, False)]
    await _tick(hass, freezer, 5)
    assert await client.receive_json() == {"id": watch, "type": "event", "event": {"changed": "posts"}}
    assert await _posts(hass, client) == [(2, False), (1, False)]


async def test_posts_no_one_watches_are_not_read_again_until_asked_for(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    await _posts(hass, client)
    aula.notifications = [post_note(2)]
    await _tick(hass, freezer, 20)
    assert aula.reads.count("get_posts") == 1
    assert await _posts(hass, client) == [(2, True), (1, False)]
    assert aula.reads.count("get_posts") == 2


async def test_a_notification_of_a_post_reads_the_posts_watched_at_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    await _posts(hass, client)
    watch = await _watch(hass, client, "posts")
    aula.posts = ALL_POSTS
    aula.notifications = [post_note(2)]
    await _tick(hass, freezer, 5)
    # Told once that what is new changed, and once the posts read again.
    for _ in range(2):
        assert await client.receive_json() == {"id": watch, "type": "event", "event": {"changed": "posts"}}
    assert aula.reads.count("get_posts") == 2
    assert await _posts(hass, client) == [(2, True), (1, False)]


async def test_the_albums_watched_are_read_again_when_aula_notifies_new_pictures(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    await set_up(hass, freezer)
    await _ask(client, {"type": "aula_connect/albums", "entry_id": _entry_id(hass)})
    await _watch(hass, client, "albums")
    aula.notifications = [album_note(7, 71)]
    await _tick(hass, freezer, 5)
    assert aula.reads.count("get_albums") == 2


async def test_refreshing_reads_again_now_what_has_been_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    refresh = {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "posts"}
    assert (await _ask(client, refresh))["result"] == {}
    assert aula.reads.count("get_posts") == 0
    await _posts(hass, client)
    assert (await _ask(client, refresh))["result"] == {}
    assert aula.reads.count("get_posts") == 2


async def test_a_post_read_again_in_the_background_that_fails_is_logged_without_its_token(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, caplog: pytest.LogCaptureFixture
) -> None:
    aula.posts = ALL_POSTS
    await set_up(hass, freezer)
    await _posts(hass, client)
    await _watch(hass, client, "posts")
    with patch.object(aula, "get_posts", side_effect=ConnectionError("url: /api?access_token=secret")):
        await _tick(hass, freezer, 15)
    assert "Aula could not be read again for posts" in caplog.text
    assert "secret" not in caplog.text and "Traceback" not in caplog.text


async def test_the_threads_read_for_the_entities_are_those_shown_and_read_again_once_marked_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.message_threads = [thread("Trip", id=2, read=False)]
    await set_up(hass, freezer)
    reads = aula.reads.count("get_message_threads")
    answer = await _ask(client, {"type": "aula_connect/messages", "entry_id": _entry_id(hass)})
    assert [found["id"] for found in answer["result"]["threads"]] == [2]
    assert aula.reads.count("get_message_threads") == reads
    await _watch(hass, client, "threads")
    await _ask(client, {"type": "aula_connect/thread/read", "entry_id": _entry_id(hass), "thread_id": 2})
    assert aula.reads.count("get_message_threads") == reads + 1


async def test_the_contact_lists_are_kept_in_memory_a_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    groups = {"type": "aula_connect/contact_groups", "entry_id": _entry_id(hass)}
    await _ask(client, groups)
    await _ask(client, groups)
    assert aula.reads.count("get_groups") == 1
    freezer.tick(timedelta(days=1))
    await _ask(client, groups)
    assert aula.reads.count("get_groups") == 2


async def test_watching_takes_the_right_to_read_each_kind_and_ends_with_the_entry(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
) -> None:
    await set_up(hass, freezer, options={"shared_rights": ["news_read"]})
    refused = await _ask(client, {"type": "aula_connect/changes/subscribe", "entry_id": _entry_id(hass), "kinds": ["posts", "threads"]})
    assert refused["error"]["code"] == "not_allowed"
    refused = await _ask(client, {"type": "aula_connect/refresh", "entry_id": _entry_id(hass), "kind": "contacts"})
    assert refused["error"]["code"] == "not_allowed"
    missing = await _ask(client, {"type": "aula_connect/changes/subscribe", "entry_id": "gone", "kinds": ["posts"]})
    assert missing["error"]["code"] == "not_found"
    watch = await _watch(hass, client, "posts")
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await client.receive_json() == {"id": watch, "type": "event", "event": {"ended": True}}
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": watch})
    assert (await client.receive_json())["success"]


async def test_watching_stops_once_unsubscribed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.posts = OLDER_POSTS
    await set_up(hass, freezer)
    await _posts(hass, client)
    watch = await _watch(hass, client, "posts")
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": watch})
    assert (await client.receive_json())["success"]
    await _tick(hass, freezer, 15)
    assert aula.reads.count("get_posts") == 1


@pytest.mark.parametrize(("shared", "title"), [(["unread", "news_read"], "Juleklip"), (["unread"], None)])
async def test_a_new_post_is_told_by_its_id_and_its_title_where_the_news_is_shared(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, shared: list[str], title: str | None
) -> None:
    await set_up(hass, freezer, options={"shared_rights": shared})
    aula.notifications = [notification(AulaPostNotification, notification_id="p2", title="Juleklip", post_id=2)]
    await _tick(hass, freezer, 5)
    state = hass.states.get("event.aula_new_post")
    assert state is not None and (state.attributes["post_id"], state.attributes["title"]) == (2, title)


async def test_callers_at_the_same_time_share_one_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    reads: list[int] = []

    async def read() -> int:
        reads.append(1)
        await asyncio.sleep(0)
        return len(reads)

    assert await asyncio.gather(entry.runtime_data.store.get("posts", read), entry.runtime_data.store.get("posts", read)) == [1, 1]
