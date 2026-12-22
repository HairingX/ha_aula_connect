"""What is attached to the posts and the messages, and the gallery's videos, at Home Assistant's own addresses."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any
from unittest.mock import patch
from urllib.parse import quote

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from aula_connect import AulaUnknown
from aula_connect.api.models.aula_gallery_models import AulaAlbumMedia, AulaMedia
from aula_connect.api.models.aula_message_thread_models import AulaAttachmentKind, AulaMessage, AulaMessageAttachment, AulaMessageType
from aula_connect.api.models.module import AulaMediaType, AulaPostAttachment, AulaPosts
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import CLIENT_ID, MockUser
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import files
from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import FakeAula
from .targets import entry_id_of
from .test_calendars import at, set_up
from .test_family_actions import TRIP, thread_of
from .test_read_actions import JULEKLIP

ClientFactory = Callable[..., Awaitable[Any]]
"""Makes an HTTP client of Home Assistant's, with the access token it is given or without one."""

ADDRESS = re.compile(r"^/api/aula_connect/file/(?P<entry>[0-9a-zA-Z]+)/(?P<key>[0-9a-f]{32})\?authSig=[\w.-]+$")

FILM = bytes(range(256)) * 1024
"""A file longer than what is passed on at a time."""


@dataclass
class Storage:
    """Aula's storage: files by their path, each read only with the signature it takes now."""

    address: str = ""
    files: dict[str, tuple[bytes, str]] = field(default_factory=lambda: dict[str, tuple[bytes, str]]())
    signature: str = "a"
    asked: list[tuple[str, str | None]] = field(default_factory=lambda: list[tuple[str, str | None]]())
    """Each file asked for, and the range of it."""
    cut: bool = False
    """Whether it stops part-way."""

    def link(self, name: str, content: bytes = b"content", kind: str = "application/octet-stream") -> str:
        """The link to a file, kept with its content and the type it is told as."""
        self.files[name] = (content, kind)
        return f"{self.address}/{name}?Signature={self.signature}"

    async def answer(self, request: web.Request) -> web.StreamResponse:
        """The file asked for, or the range of it."""
        name = request.match_info["name"]
        self.asked.append((name, request.headers.get("Range")))
        assert request.headers["Accept-Encoding"] == "identity"
        if request.query["Signature"] != self.signature or name not in self.files:
            return web.Response(status=403)
        content, kind = self.files[name]
        if self.cut:
            response = web.StreamResponse(headers={"Content-Length": str(len(content))})
            await response.prepare(request)
            await response.write(content[:1000])
            assert request.transport is not None
            request.transport.close()
            return response
        asked = request.headers.get("Range")
        if asked is None:
            return web.Response(body=content, headers={"Content-Type": kind, "ETag": '"1"', "Set-Cookie": "aula=1"})
        start, _, end = asked.removeprefix("bytes=").partition("-")
        if int(start) >= len(content):
            return web.Response(status=416, headers={"Content-Range": f"bytes */{len(content)}"})
        last = min(int(end or len(content) - 1), len(content) - 1)
        told = {"Content-Type": kind, "Content-Range": f"bytes {start}-{last}/{len(content)}"}
        return web.Response(status=206, body=content[int(start) : last + 1], headers=told)


@pytest.fixture
async def storage(socket_enabled: None) -> AsyncIterator[Storage]:
    """Aula's storage, answering on this machine alone."""
    found = Storage()
    app = web.Application()
    app.router.add_get("/{name}", found.answer)
    server = TestServer(app)
    await server.start_server()
    found.address = str(server.make_url("")).rstrip("/")
    yield found
    await server.close()


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    return await hass_ws_client(hass)


async def _posts(hass: HomeAssistant, client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    """What is attached to the newest post, as a subscription sends it at once."""
    await client.send_json_auto_id({"type": "aula_connect/post/subscribe", "entry_id": entry_id_of(hass)})
    answer = await client.receive_json()
    assert answer["success"], answer
    attached: list[dict[str, Any]] = (await client.receive_json())["event"]["posts"][0]["attachments"]
    return attached


async def _thread(hass: HomeAssistant, client: MockHAClientWebSocket, **asked: Any) -> list[dict[str, Any]]:
    """What is attached to the newest message of the thread 2."""
    await client.send_json_auto_id({"type": "aula_connect/thread/get", "entry_id": entry_id_of(hass), "thread_id": 2, **asked})
    answer = await client.receive_json()
    assert answer["success"], answer
    attached: list[dict[str, Any]] = answer["result"]["messages"][0]["attachments"]
    return attached


def _attach(aula: FakeAula, *attached: AulaPostAttachment) -> None:
    aula.posts = AulaPosts([replace(JULEKLIP, attachments=list(attached))], None, False)


def _write(aula: FakeAula, *attached: AulaMessageAttachment) -> None:
    aula.message_threads = [thread_of(2)]
    aula.thread_messages = {2: [AulaMessage("m1", AulaMessageType.MESSAGE, at(26, 8), attachments=list(attached))]}


def _file(name: str, link: str | None) -> AulaPostAttachment:
    return AulaPostAttachment(name, link, None, False)


async def test_what_is_attached_to_a_post_says_what_it_can_be_shown_as_and_where_home_assistant_has_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    link = "https://files.example/"
    _attach(
        aula,
        AulaPostAttachment("Tur", f"{link}1", f"{link}1s", True, AulaMediaType.IMAGE),
        AulaPostAttachment("Sang", f"{link}2", f"{link}2s", True, AulaMediaType.VIDEO),
        AulaPostAttachment("Kor", f"{link}3", None, True, AulaMediaType.SOUND),
        AulaPostAttachment("Side", f"{link}4", None, True, AulaMediaType.LINK),
        AulaPostAttachment("Nyt", f"{link}5", None, True, AulaUnknown("posts.getAllPosts mediaType", "hologram")),
        _file("Seddel.PDF", f"{link}6"),
        _file("Seddel", f"{link}7.pdf?Signature=a"),
        _file("Billede.jpeg", f"{link}8"),
        _file("Plan.docx", f"{link}9"),
        _file("Venter.pdf", None),
    )
    await set_up(hass, freezer)
    attached = await _posts(hass, client)
    assert [item["format"] for item in attached] == ["picture", "video", "sound", "file", "unknown", "pdf", "pdf", "picture", "file", "pdf"]
    assert [bool(item["file"] and ADDRESS.match(item["file"])) for item in attached] == [True, True, True, False, True, True, True, True, True, False]
    assert [bool(item["preview"] and ADDRESS.match(item["preview"])) for item in attached] == [True, True] + [False] * 8
    assert [item["url"] for item in attached[:2]] == [f"{link}1", f"{link}2"]
    assert await _posts(hass, client) == attached


async def test_what_is_attached_to_a_message_is_home_assistant_s_where_aula_keeps_it_itself(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    _write(
        aula,
        AulaMessageAttachment("Tur", AulaAttachmentKind.MEDIA, "https://files.example/1", "https://files.example/1s", AulaMediaType.IMAGE),
        AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, "https://files.example/2"),
        AulaMessageAttachment("Plan.pdf", AulaAttachmentKind.LINK, "https://drive.example/plan"),
        AulaMessageAttachment("Referat", AulaAttachmentKind.DOCUMENT, None),
    )
    await set_up(hass, freezer)
    attached = await _thread(hass, client)
    assert [(item["format"], item["file"] is not None, item["preview"] is not None) for item in attached] == [
        ("picture", True, True),
        ("pdf", True, False),
        ("pdf", False, False),
        ("file", False, False),
    ]


async def test_a_file_is_passed_on_from_aula_whole_and_kept_a_week_by_the_browser_alone(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    _attach(aula, _file("Uge 52 æ.pdf", storage.link("6", FILM)))
    await set_up(hass, freezer)
    [attached] = await _posts(hass, client)
    http = await hass_client_no_auth()
    answer = await http.get(attached["file"])
    assert (answer.status, await answer.read()) == (200, FILM)
    told = answer.headers
    assert (told["Content-Type"], told["Content-Length"], told["ETag"], told["Accept-Ranges"]) == ("application/pdf", str(len(FILM)), '"1"', "bytes")
    assert told["Cache-Control"] == "private, max-age=604800, immutable"
    assert told["Content-Disposition"] == "inline; filename*=UTF-8''Uge%2052%20%C3%A6.pdf"
    assert "Set-Cookie" not in told
    assert (await http.get(attached["file"].split("?")[0])).status == 401


async def test_a_range_of_a_video_is_passed_on_as_asked_for(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    _attach(aula, AulaPostAttachment("Sang", storage.link("2", FILM, "video/quicktime"), None, True, AulaMediaType.VIDEO))
    await set_up(hass, freezer)
    [attached] = await _posts(hass, client)
    http = await hass_client_no_auth()
    answer = await http.get(attached["file"], headers={"Range": "bytes=10-19"})
    assert (answer.status, await answer.read()) == (206, FILM[10:20])
    assert (answer.headers["Content-Range"], answer.headers["Content-Type"]) == (f"bytes 10-19/{len(FILM)}", "video/quicktime")
    beyond = await http.get(attached["file"], headers={"Range": f"bytes={len(FILM)}-"})
    assert (beyond.status, beyond.headers["Content-Range"], "Cache-Control" in beyond.headers) == (416, f"bytes */{len(FILM)}", False)
    assert storage.asked == [("2", "bytes=10-19"), ("2", f"bytes={len(FILM)}-")]


@pytest.mark.parametrize(
    ("name", "told", "kind", "shown"),
    [
        ("Side.html", "text/html", "application/octet-stream", False),
        ("Tegning.svg", "image/svg+xml", "application/octet-stream", False),
        ("Plan.docx", "application/msword", "application/octet-stream", False),
        ("Tur.png", "binary/octet-stream", "image/png", True),
        ("Tur.jpg", "text/html", "image/jpeg", True),
        ("Tur", "image/webp; charset=binary", "image/webp", True),
    ],
)
async def test_a_file_that_may_hold_a_script_is_only_ever_saved(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
    name: str,
    told: str,
    kind: str,
    shown: bool,
) -> None:
    """At Home Assistant's own address, a page would run as one of Home Assistant's own."""
    _attach(aula, _file(name, storage.link("1", b"<script>", told)))
    await set_up(hass, freezer)
    [attached] = await _posts(hass, client)
    answer = await (await hass_client_no_auth()).get(attached["file"])
    assert (answer.status, answer.headers["Content-Type"], answer.headers["X-Content-Type-Options"]) == (200, kind, "nosniff")
    assert answer.headers["Content-Disposition"].split(";")[0] == ("inline" if shown else "attachment")


@pytest.mark.parametrize(
    ("name", "stored", "told", "saved"),
    [
        ("Juletur", "1", "image/jpeg", "Juletur.jpg"),
        ("Uge 52. Sangen", "1", "video/quicktime", "Uge 52. Sangen.mov"),
        ("Plan", "1.docx", "application/msword", "Plan.docx"),
        ("Plan", "1", "application/msword", "Plan"),
        ("Tur.JPG", "1", "image/jpeg", "Tur.JPG"),
    ],
)
async def test_a_file_is_saved_under_a_name_its_program_opens_it_by(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
    name: str,
    stored: str,
    told: str,
    saved: str,
) -> None:
    """Aula titles a picture as its teacher wrote it, often with no ending."""
    _attach(aula, _file(name, storage.link(stored, b"content", told)))
    await set_up(hass, freezer)
    [attached] = await _posts(hass, client)
    answer = await (await hass_client_no_auth()).get(attached["file"])
    assert answer.headers["Content-Disposition"].endswith(f"''{quote(saved)}")


async def test_a_file_is_read_with_the_right_to_read_what_it_is_attached_to(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client: ClientFactory,
    hass_admin_user: MockUser,
    storage: Storage,
) -> None:
    _attach(aula, _file("Seddel.pdf", storage.link("1")))
    _write(aula, AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, storage.link("2")))
    await set_up(hass, freezer)
    refresh = await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
    http = await hass_client(hass.auth.async_create_access_token(refresh))
    post, message = [(await read(hass, client))[0]["file"].split("?")[0] for read in (_posts, _thread)]
    assert [(await http.get(path)).status for path in (post, message)] == [200, 200]
    assert (await http.get(f"/api/aula_connect/file/{entry_id_of(hass)}/{'0' * 32}")).status == 404
    assert (await http.get(post.replace(entry_id_of(hass), "other"))).status == 404
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": [right for right in RIGHTS if right != "messages_read"]})
    await hass.async_block_till_done()
    assert [(await http.get(path)).status for path in (post, message)] == [200, 403]


async def test_a_file_opens_though_the_news_were_read_hours_ago(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    _attach(aula, _file("Seddel.pdf", storage.link("1")), _file("Plan.pdf", storage.link("2")))
    await set_up(hass, freezer)
    first, second = await _posts(hass, client)
    storage.signature = "b"
    _attach(aula, _file("Seddel.pdf", storage.link("1")), _file("Plan.pdf", storage.link("2")))
    http = await hass_client_no_auth()
    freezer.tick(timedelta(hours=3))
    assert (await http.get(first["file"])).status == 200
    assert (await http.get(second["file"])).status == 200
    assert (aula.reads.count("get_posts"), [name for name, _ in storage.asked]) == (2, ["1", "2"])
    aula.posts = AulaPosts([], None, False)
    freezer.tick(timedelta(hours=3))
    assert (await http.get(first["file"])).status == 404


async def test_a_message_s_file_aula_refuses_is_read_again_with_its_thread(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    _write(aula, AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, storage.link("2")))
    await set_up(hass, freezer)
    [attached] = await _thread(hass, client)
    storage.signature = "b"
    _write(aula, AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, storage.link("2")))
    http = await hass_client_no_auth()
    assert (await http.get(attached["file"])).status == 200
    assert aula.reads.count("get_messages") == 2
    aula.thread_messages = {}
    freezer.tick(timedelta(hours=1))
    assert (await http.get(attached["file"])).status == 404


async def test_a_file_aula_cannot_give_is_logged_once_without_its_link_until_one_can_be_read_again(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _attach(aula, _file("Seddel.pdf", storage.link("1")), _file("Nede.pdf", "http://127.0.0.1:1/nede?Signature=a"))
    _write(aula, AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, storage.link("2")))
    await set_up(hass, freezer)
    seddel, down = await _posts(hass, client)
    [brev] = await _thread(hass, client)
    http = await hass_client_no_auth()
    assert (await http.get(down["file"])).status == 502
    freezer.tick(timedelta(hours=1))
    with patch.object(aula, "get_posts", side_effect=ConnectionError("down")):
        assert (await http.get(seddel["file"])).status == 502
    with patch.object(aula, "get_messages", side_effect=ConnectionError("down")):
        assert (await http.get(brev["file"])).status == 502

    def said(level: int) -> list[str]:
        return [record.getMessage() for record in caplog.records if record.name == files.__name__ and record.levelno >= level]

    assert said(logging.INFO) == ["A file could not be read from Aula: ClientConnectorError"]
    assert (await http.get(seddel["file"])).status == 200
    assert said(logging.INFO)[1:] == ["Files can be read from Aula again"]
    assert "Signature" not in str(said(logging.DEBUG))


async def test_a_file_aula_stops_part_way_is_not_taken_for_a_whole_one(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    _attach(aula, _file("Seddel.pdf", storage.link("1", FILM)))
    await set_up(hass, freezer)
    [attached] = await _posts(hass, client)
    storage.cut = True
    answer = await (await hass_client_no_auth()).get(attached["file"])
    with pytest.raises(aiohttp.ClientPayloadError):
        await answer.read()


async def test_a_video_of_the_gallery_is_home_assistant_s_file_too_and_read_again_once_old(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    def film(link: str | None) -> AulaMedia:
        return AulaMedia(72, True, None, None, None, None, None, link, [])

    picture = AulaMedia(71, False, None, None, None, None, None, "https://media.example/71.jpg", [])
    aula.album_media = {7: AulaAlbumMedia(TRIP, [film(storage.link("72.mp4", FILM)), picture, film(None)], 3)}
    await set_up(hass, freezer)
    await client.send_json_auto_id({"type": "aula_connect/album/get", "entry_id": entry_id_of(hass), "album_id": 7, "page": 0})
    video, shown, gone = (await client.receive_json())["result"]["media"]
    assert ADDRESS.match(video["file"])
    assert (shown["file"], gone["file"]) == (shown["url"], None)
    http = await hass_client_no_auth()
    answer = await http.get(video["file"], headers={"Range": "bytes=0-1"})
    assert (answer.status, answer.headers["Content-Type"]) == (206, "video/mp4")
    storage.signature = "b"
    aula.media = {72: film(storage.link("72.mp4", FILM))}
    freezer.tick(timedelta(hours=1))
    assert (await http.get(video["file"])).status == 200
    aula.media = {}
    freezer.tick(timedelta(hours=1))
    assert (await http.get(video["file"])).status == 404


async def test_a_video_aula_tells_no_link_to_any_more_is_not_found(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
) -> None:
    film = AulaMedia(72, True, None, None, None, None, None, "https://media.example/72.mp4", [])
    aula.album_media = {7: AulaAlbumMedia(TRIP, [film], 1)}
    await set_up(hass, freezer)
    await client.send_json_auto_id({"type": "aula_connect/album/get", "entry_id": entry_id_of(hass), "album_id": 7, "page": 0})
    [video] = (await client.receive_json())["result"]["media"]
    aula.media = {72: replace(film, url=None)}
    freezer.tick(timedelta(hours=1))
    assert (await (await hass_client_no_auth()).get(video["file"])).status == 404


async def test_a_file_not_given_for_a_day_is_forgotten_with_the_signatures_run_out(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    _attach(aula, _file("Seddel.pdf", "https://files.example/1"))
    _write(aula, AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, "https://files.example/2"))
    await set_up(hass, freezer)
    asked = {"config_entry_id": entry_id_of(hass)}
    await hass.services.async_call(DOMAIN, "get_posts", asked, blocking=True, return_response=True)
    freezer.tick(timedelta(days=9))
    await hass.services.async_call(DOMAIN, "get_thread", {**asked, "thread_id": 2}, blocking=True, return_response=True)
    kept = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.files
    assert [link.name for link in kept.links.values()] == ["Brev.pdf"]
    assert len(kept.signed) == 1


async def test_the_actions_answer_with_files_at_home_assistant_s_addresses_alone(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_admin_user: MockUser,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
) -> None:
    """Home Assistant keeps an action's response in a trace on disk, where no link of Aula's may be."""
    _attach(aula, _file("Seddel.pdf", storage.link("1")))
    aula.post = {2: aula.posts.posts[0]}
    _write(aula, AulaMessageAttachment("Brev.pdf", AulaAttachmentKind.FILE, storage.link("2")))
    await set_up(hass, freezer)
    await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)

    async def act(action: str, **data: Any) -> Any:
        asked = {"config_entry_id": entry_id_of(hass), **data}
        return await hass.services.async_call(DOMAIN, action, asked, blocking=True, return_response=True)

    posts, post, thread = await act("get_posts"), await act("get_post", post_id=2), await act("get_thread", thread_id=2)
    assert storage.address not in str([posts, post, thread])
    found = [posts["posts"][0]["attachments"][0], post["post"]["attachments"][0], thread["messages"][0]["attachments"][0]]
    assert [item["url"] for item in found] == [None, None, None]
    http = await hass_client_no_auth()
    assert [(await http.get(item["file"])).status for item in found] == [200, 200, 200]
