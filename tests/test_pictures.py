"""The gallery's pictures at Home Assistant's own addresses."""

from __future__ import annotations

import logging

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aula_connect.api.models.aula_gallery_models import AulaAlbum, AulaAlbumMedia, AulaMedia
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import CLIENT_ID, MockUser
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import FakeAula
from .test_calendars import at, set_up
from .test_family_actions import TRIP

ClientFactory = Callable[..., Awaitable[Any]]
"""Makes an HTTP client of Home Assistant's, with the access token it is given or without one."""

JPEG = b"\xff\xd8\xff\xe0picture"
PICTURE = AulaMedia(71, False, None, None, at(24, 9), "https://media.example/71/m.jpg?Signature=a", "https://media.example/71/l.jpg?Signature=a", "https://media.example/71.jpg?Signature=a", [])
VIDEO = AulaMedia(72, True, None, None, None, "https://media.example/72/m.jpg?Signature=a", None, "https://media.example/72.mp4?Signature=a", [])
RENEWED = AulaMedia(71, False, None, None, None, "https://media.example/71/m.jpg?Signature=b", "https://media.example/71/l.jpg?Signature=b", "https://media.example/71.jpg?Signature=b", [])
ADDRESS = re.compile(r"^/api/aula_connect/picture/(?P<entry>[0-9a-zA-Z]+)/(?P<key>[0-9a-f]{32})\?authSig=[\w.-]+$")


def _logged(caplog: pytest.LogCaptureFixture, text: str) -> int:
    """How many times `text` was logged at info or above."""
    return sum(1 for record in caplog.records if record.levelno >= logging.INFO and text in record.getMessage())


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _result(client: MockHAClientWebSocket, message: dict[str, Any]) -> Any:
    await client.send_json_auto_id(message)
    answer = await client.receive_json()
    assert answer["success"], answer
    return answer["result"]


async def _shown(client: MockHAClientWebSocket, message: dict[str, Any]) -> Any:
    """What a subscription sends at once."""
    assert await _result(client, message) is None
    return (await client.receive_json())["event"]


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    return await hass_ws_client(hass)


async def _bearer(hass: HomeAssistant, user: MockUser) -> str:
    """An access token of `user`'s, made at the clock's time."""
    refresh = await hass.auth.async_create_refresh_token(user, CLIENT_ID)
    return hass.auth.async_create_access_token(refresh)


def _serve(aioclient_mock: AiohttpClientMocker, url: str, **answer: Any) -> None:
    """Answer a GET of a link of Aula's as `answer` says."""
    get: Callable[..., None] = getattr(aioclient_mock, "get")
    get(url, **answer)


def _address(text: str | None) -> re.Match[str]:
    assert text is not None
    found = ADDRESS.match(text)
    assert found, text
    return found


async def _album(hass: HomeAssistant, client: MockHAClientWebSocket) -> dict[str, Any]:
    return await _result(client, {"type": "aula_connect/album/get", "entry_id": _entry_id(hass), "album_id": 7, "page": 0})


async def test_the_gallerys_pictures_are_at_home_assistants_own_addresses_the_same_each_time(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.albums = [TRIP]
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE, VIDEO], 2)}
    await set_up(hass, freezer)
    listed = await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)})
    [cover] = listed["albums"][0]["thumbnails"]
    assert _address(cover)["entry"] == _entry_id(hass)
    assert (await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)}))["albums"][0]["thumbnails"] == [cover]
    answer = await _album(hass, client)
    assert answer["album"]["thumbnails"] == [cover]
    picture, video = answer["media"]
    keys = {_address(picture[size])["key"] for size in ("thumbnail", "large", "url")}
    assert len(keys) == 3
    assert _address(video["thumbnail"])
    assert video["url"] == VIDEO.url
    assert (await _album(hass, client))["media"][0] == picture
    assert "media.example" not in str([picture, answer["album"]])


async def test_a_picture_is_answered_from_aula_kept_a_week_by_the_browser_alone(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await set_up(hass, freezer)
    large = (await _album(hass, client))["media"][0]["large"]
    http = await hass_client_no_auth()
    response = await http.get(large)
    assert response.status == 200
    assert await response.read() == JPEG
    assert response.headers["Content-Type"] == "image/jpeg"
    assert response.headers["Cache-Control"] == "private, max-age=604800, immutable"
    assert (await http.get(large.split("?")[0])).status == 401


async def test_a_picture_is_refused_without_the_gallerys_right_and_unknown_where_never_given(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client: ClientFactory,
    hass_client_no_auth: ClientFactory,
    hass_admin_user: MockUser,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await set_up(hass, freezer)
    large = _address((await _album(hass, client))["media"][0]["large"])
    http = await hass_client(await _bearer(hass, hass_admin_user))
    path = f"/api/aula_connect/picture/{large['entry']}"
    assert (await http.get(f"{path}/{large['key']}")).status == 200
    assert (await http.get(f"{path}/{'0' * 32}")).status == 404
    assert (await http.get(f"/api/aula_connect/picture/other/{large['key']}")).status == 404
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": [right for right in RIGHTS if right != "gallery_read"]})
    await hass.async_block_till_done()
    assert (await http.get(f"/api/aula_connect/picture/{_entry_id(hass)}/{large['key']}")).status == 403
    assert aioclient_mock.call_count == 1
    assert (await (await hass_client_no_auth()).get(f"{path}/{large['key']}")).status == 401


async def test_a_pictures_link_is_read_again_from_aula_once_it_has_grown_old_or_fails(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aula.albums = [TRIP]
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: RENEWED}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", status=403)
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=b", content=JPEG, headers={"Content-Type": "image/jpeg"})
    _serve(aioclient_mock, "https://media.example/71/m.jpg?Signature=b", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await set_up(hass, freezer)
    media = (await _album(hass, client))["media"][0]
    http = await hass_client_no_auth()
    assert (await http.get(media["large"])).status == 200
    assert aula.reads.count("get_media") == 1
    freezer.tick(timedelta(minutes=41))
    assert (await http.get(media["thumbnail"])).status == 200
    assert aula.reads.count("get_media") == 2

    aula.media = {}
    freezer.tick(timedelta(minutes=41))
    assert (await http.get(media["large"])).status == 404


async def test_an_albums_cover_is_read_again_with_the_albums_once_old(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aula.albums = [AulaAlbum(7, "Udflugt", "", None, None, ["https://media.example/7.jpg?Signature=a"])]
    _serve(aioclient_mock, "https://media.example/7.jpg?Signature=b", content=JPEG, headers={"Content-Type": "image/jpeg"})
    _serve(aioclient_mock, "https://media.example/7.jpg?Signature=a", content=b"<html>", headers={"Content-Type": "text/html"})
    await set_up(hass, freezer)
    [cover] = (await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)}))["albums"][0]["thumbnails"]
    http = await hass_client_no_auth()
    assert (await http.get(cover)).status == 502
    reads = aula.reads.count("get_albums")
    aula.albums = [AulaAlbum(7, "Udflugt", "", None, None, ["https://media.example/7.jpg?Signature=b"])]
    freezer.tick(timedelta(minutes=41))
    assert (await http.get(cover)).status == 200
    assert aula.reads.count("get_albums") == reads + 1
    aula.albums = []
    freezer.tick(timedelta(minutes=41))
    assert (await http.get(cover)).status == 404


async def test_a_pictures_address_is_signed_anew_a_day_before_its_week_runs_out(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    await set_up(hass, freezer)
    first = (await _album(hass, client))["media"][0]["large"]
    freezer.tick(timedelta(days=6, hours=23))
    assert (await _album(hass, client))["media"][0]["large"] == first
    freezer.tick(timedelta(hours=2))
    again = (await _album(hass, client))["media"][0]["large"]
    assert again != first
    assert again.split("?")[0] == first.split("?")[0]


async def test_a_link_shown_again_unchanged_keeps_its_age_and_is_not_asked_for_once_old(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: RENEWED}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", status=403)
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=b", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await set_up(hass, freezer)
    await _album(hass, client)
    freezer.tick(timedelta(minutes=41))
    large = (await _album(hass, client))["media"][0]["large"]
    assert (await (await hass_client_no_auth()).get(large)).status == 200
    calls: list[tuple[Any, ...]] = getattr(aioclient_mock, "mock_calls")
    assert [str(call[1]) for call in calls] == ["https://media.example/71/l.jpg?Signature=b"]


async def test_the_pictures_asked_for_together_read_aula_once(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: RENEWED}
    for size in ("m", "l"):
        _serve(aioclient_mock, f"https://media.example/71/{size}.jpg?Signature=b", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await set_up(hass, freezer)
    media = (await _album(hass, client))["media"][0]
    freezer.tick(timedelta(minutes=41))
    http = await hass_client_no_auth()
    together: list[Awaitable[Any]] = [http.get(media["thumbnail"]), http.get(media["large"])]
    assert [answer.status for answer in await asyncio.gather(*together)] == [200, 200]
    assert aula.reads.count("get_media") == 1


async def test_a_picture_is_not_answered_where_aula_cannot_be_read_or_answers_no_picture(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aula.albums = [TRIP]
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: PICTURE}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", exc=aiohttp.ClientConnectionError("https://media.example/71/l.jpg?Signature=a"))
    _serve(aioclient_mock, "https://media.example/7.jpg", status=403)
    await set_up(hass, freezer)
    [cover] = (await _shown(client, {"type": "aula_connect/album/subscribe", "entry_id": _entry_id(hass)}))["albums"][0]["thumbnails"]
    large = (await _album(hass, client))["media"][0]["large"]
    http = await hass_client_no_auth()
    assert (await http.get(large)).status == 502
    assert "Signature" not in caplog.text
    assert "ClientConnectionError" in caplog.text
    with patch.object(aula, "get_media", side_effect=ConnectionError("down")):
        assert (await http.get(large)).status == 502
    with patch.object(aula, "get_albums", side_effect=ConnectionError("down")):
        assert (await http.get(cover)).status == 502


async def test_a_picture_that_cannot_be_read_is_logged_once_until_one_can_be_again(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: PICTURE}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", status=403)
    _serve(aioclient_mock, "https://media.example/71/m.jpg?Signature=a", content=JPEG)
    await set_up(hass, freezer)
    media = (await _album(hass, client))["media"][0]
    http = await hass_client_no_auth()
    for _ in range(3):
        assert (await http.get(media["large"])).status == 502
    assert _logged(caplog, "could not be read") == 1
    assert (await http.get(media["thumbnail"])).status == 200
    assert (await http.get(media["thumbnail"])).status == 200
    assert _logged(caplog, "can be read again") == 1
    assert (await http.get(media["large"])).status == 502
    assert _logged(caplog, "could not be read") == 2


async def test_a_picture_not_shown_for_a_day_is_forgotten_with_the_signatures_run_out(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    await set_up(hass, freezer)
    large = (await _album(hass, client))["media"][0]["large"]
    freezer.tick(timedelta(days=9))
    aula.album_media = {7: AulaAlbumMedia(TRIP, [VIDEO], 1)}
    await _album(hass, client)
    pictures = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.pictures
    assert sorted(link.size for link in pictures.links.values()) == ["0", "thumbnail"]
    assert len(pictures.signed) == 2
    assert (await (await hass_client_no_auth()).get(large)).status == 401


async def test_a_picture_aula_answers_without_an_image_type_is_served_by_its_own_bytes(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    png = b"\x89PNG\r\n\x1a\npicture"
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", content=JPEG, headers={"Content-Type": "binary/octet-stream"})
    _serve(aioclient_mock, "https://media.example/71/m.jpg?Signature=a", content=png)
    await set_up(hass, freezer)
    media = (await _album(hass, client))["media"][0]
    http = await hass_client_no_auth()
    large = await http.get(media["large"])
    assert (large.status, large.headers["Content-Type"]) == (200, "image/jpeg")
    thumbnail = await http.get(media["thumbnail"])
    assert (thumbnail.status, thumbnail.headers["Content-Type"]) == (200, "image/png")


async def test_why_aula_gave_no_picture_is_logged_without_its_link(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: PICTURE}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", content=b"<html>", headers={"Content-Type": "text/html"})
    _serve(aioclient_mock, "https://media.example/71/m.jpg?Signature=a", status=403)
    await set_up(hass, freezer)
    media = (await _album(hass, client))["media"][0]
    http = await hass_client_no_auth()
    assert (await http.get(media["large"])).status == 502
    assert "Aula answered text/html, no picture" in caplog.text
    assert (await http.get(media["thumbnail"])).status == 502
    assert "Aula answered HTTP 403" in caplog.text
    assert "media.example" not in caplog.text


@pytest.mark.parametrize(
    ("content", "status", "kind"),
    [
        (b"GIF89apicture", 200, "image/gif"),
        (b"RIFF\0\0\0\0WEBPpicture", 200, "image/webp"),
        (b"\0\0\0\x1cftypavifpicture", 200, "image/avif"),
        (b"\0\0\0\x18ftypheicpicture", 200, "image/heic"),
        (b"\0\0\0\x18ftypisomvideo", 502, None),
        (b"RIFF\0\0\0\0WAVEsound", 502, None),
    ],
    ids=["gif", "webp", "avif", "heic", "video", "sound"],
)
async def test_a_picture_without_an_image_type_is_told_by_its_first_bytes(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    aioclient_mock: AiohttpClientMocker,
    content: bytes,
    status: int,
    kind: str | None,
) -> None:
    aula.album_media = {7: AulaAlbumMedia(TRIP, [PICTURE], 1)}
    aula.media = {71: PICTURE}
    _serve(aioclient_mock, "https://media.example/71/l.jpg?Signature=a", content=content, headers={"Content-Type": "application/octet-stream"})
    await set_up(hass, freezer)
    answer = await (await hass_client_no_auth()).get((await _album(hass, client))["media"][0]["large"])
    assert (answer.status, answer.headers.get("Content-Type") if status == 200 else None) == (status, kind)
