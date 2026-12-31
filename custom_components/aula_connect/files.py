"""What is attached to the posts and the messages, the gallery's videos, and the pictures of the
people Aula names, at Home Assistant's own addresses: each the same while Aula keeps the file and signed for the user it is given to; Home
Assistant reads it from Aula as it is asked for, whole or the range asked for, and keeps nothing
of it."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from http import HTTPStatus
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import aiohttp
from aiohttp import hdrs, web
from homeassistant.components.http import KEY_HASS_USER, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

from . import access, family_actions
from .addresses import CACHE_CONTROL, FRESH, KEPT, forget_run_out, key_of, sign
from .aula_data import AulaRuntimeData
from .family_actions import FamilyActionError, NotFoundError
from .file_links import ALBUMS, NEWS, FileLink, Linked, Source
from .subscribed_coordinators import AulaAlbumsCoordinator, AulaPostsCoordinator

_LOGGER = logging.getLogger(__name__)

PATH = "/api/aula_connect/file/{entry_id}/{key}"

# No limit in all, as a video is read for as long as it is watched.
TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=30)

CHUNK = 64 * 1024
"""How much of a file is passed on at a time."""

TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".heic": "image/heic",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".pdf": "application/pdf",
}
"""The types of files a browser is told and shows, by the ending of a file's name. A page or a drawing
that may hold a script is none of them, as it would run as one of Home Assistant's own."""

TYPE_OF_FORMAT = {"picture": "image/jpeg", "video": "video/mp4", "sound": "audio/mpeg", "pdf": "application/pdf"}
"""The type a file is told as where neither Aula nor its name tells it, by its format."""

ANSWERED = (HTTPStatus.OK, HTTPStatus.PARTIAL_CONTENT, HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
"""The answers of Aula's storage that are passed on."""

ENDING = re.compile(r"\.[a-z0-9]{2,5}$", re.IGNORECASE)
"""The ending of a file's name that tells what it is."""

PASSED_ON = (hdrs.CONTENT_LENGTH, hdrs.CONTENT_RANGE, hdrs.ETAG, hdrs.LAST_MODIFIED)
"""The headers of Aula's storage that are passed on."""


def _ending(name: str) -> str:
    return PurePosixPath(name).suffix.lower()


def _record(runtime: AulaRuntimeData, linked: Linked, source: Source) -> str:
    """Keep Aula's link to a file, read now unless it is the link kept, and answer its address's path."""
    files = runtime.files
    # Aula has one picture of a person wherever it names them, and each place takes a right of its own.
    key = key_of(f"{runtime.entry_id}/{source.right}" if linked.person else runtime.entry_id, linked.url)
    now = time.monotonic()
    kept = files.links.get(key)
    read = kept.read if kept is not None and kept.url == linked.url else now
    files.links[key] = FileLink(linked.url, read, now, source, linked.name, linked.format, linked.person)
    return PATH.format(entry_id=runtime.entry_id, key=key)


def _forget(runtime: AulaRuntimeData) -> None:
    """Forget the links not given for a day, and the addresses whose signature ran out."""
    old = time.monotonic() - KEPT.total_seconds()
    links = runtime.files.links
    for key in [key for key, link in links.items() if link.given <= old]:
        del links[key]
    forget_run_out(runtime.files.signed)


def _attached(attachment: dict[str, Any]) -> list[tuple[str, str, str]]:
    """The links of an attachment to files of Aula's, each with the field it is, and its format."""
    found = [("file", attachment["file"], attachment["format"]), ("preview", attachment["preview"], "picture")]
    return [(name, link, format) for name, link, format in found if link is not None]


def _shown(hass: HomeAssistant, runtime: AulaRuntimeData, attachments: list[dict[str, Any]], source: Source, token: str | None, links: bool) -> list[dict[str, Any]]:
    """The attachments with their files at addresses signed for the refresh token `token`; without
    `links`, none of Aula's links."""
    signed = runtime.files.signed
    return [
        {
            **attachment,
            **({} if links else {"url": None, "thumbnail": None}),
            **{name: sign(hass, signed, _record(runtime, Linked(link, attachment["name"], format), source), token) for name, link, format in _attached(attachment)},
        }
        for attachment in attachments
    ]


def _person(hass: HomeAssistant, runtime: AulaRuntimeData, linked: Linked | None, source: Source, token: str | None) -> str | None:
    """The address of a person's picture signed for the refresh token `token`; None without one."""
    return None if linked is None else sign(hass, runtime.files.signed, _record(runtime, linked, source), token)


def _portrait(link: str | None, name: str | None) -> Linked | None:
    """Aula's link to the picture of the person `name`; None without one."""
    return None if link is None else Linked(link, name or "", "picture", True)


def _author(post: dict[str, Any]) -> Linked | None:
    return _portrait(post["author_picture"], post["author"])


def _creator(album: dict[str, Any]) -> Linked | None:
    return _portrait(album["creator_picture"], album["creator"]["name"] if album["creator"] else None)


def _named(person: dict[str, Any]) -> Linked | None:
    return _portrait(person["picture"], person["name"])


def post_shown(hass: HomeAssistant, runtime: AulaRuntimeData, post: dict[str, Any], token: str | None, links: bool = True) -> dict[str, Any]:
    """A post with what is attached, and its author's picture, at addresses signed for the refresh
    token `token`; without `links`, none of Aula's links."""
    _forget(runtime)
    return {
        **post,
        "author_picture": _person(hass, runtime, _author(post), NEWS, token),
        "attachments": _shown(hass, runtime, post["attachments"], NEWS, token, links),
    }


def posts_shown(hass: HomeAssistant, runtime: AulaRuntimeData, answer: dict[str, Any], token: str | None, links: bool = True) -> dict[str, Any]:
    """The answer of the posts, each as `post_shown` shows it."""
    return {**answer, "posts": [post_shown(hass, runtime, post, token, links) for post in answer["posts"]]}


def thread_shown(
    hass: HomeAssistant, runtime: AulaRuntimeData, answer: dict[str, Any], page: int | None, token: str | None, links: bool = True
) -> dict[str, Any]:
    """The answer of a thread's messages with what is attached, and who wrote each's picture, at
    addresses signed for the refresh token `token`; without `links`, none of Aula's links. `page`
    is the page of threads it was listed on, where known."""
    _forget(runtime)
    source = Source("messages_read", thread_id=answer["thread"]["id"], page=page)
    messages = [
        {
            **message,
            "from": {**message["from"], "picture": _person(hass, runtime, _named(message["from"]), source, token)},
            "attachments": _shown(hass, runtime, message["attachments"], source, token, links),
        }
        for message in answer["messages"]
    ]
    return {**answer, "messages": messages}


def creator_shown(hass: HomeAssistant, runtime: AulaRuntimeData, album: dict[str, Any], listed: bool, token: str | None) -> str | None:
    """The address of the picture of who made an album, one of the newest where `listed`, signed
    for the refresh token `token`; None without one."""
    _forget(runtime)
    return _person(hass, runtime, _creator(album), ALBUMS if listed else Source("gallery_read", album_id=album["id"]), token)


def contacts_shown(hass: HomeAssistant, runtime: AulaRuntimeData, answer: dict[str, Any], token: str | None) -> dict[str, Any]:
    """The answer of a contact list with the pictures of the children and their guardians at
    addresses signed for the refresh token `token`."""
    _forget(runtime)
    source = Source("contacts", contact_group_id=answer["contact_group"]["id"])

    def shown(person: dict[str, Any]) -> dict[str, Any]:
        return {**person, "picture": _person(hass, runtime, _named(person), source, token)}

    children = [{**shown(child), "guardians": [shown(guardian) for guardian in child["guardians"]]} for child in answer["children"]]
    return {**answer, "children": children}


def media_file(hass: HomeAssistant, runtime: AulaRuntimeData, media_id: int, link: str | None, token: str | None) -> str | None:
    """The address of a video of the gallery signed for the refresh token `token`; None without a link to it."""
    _forget(runtime)
    if link is None:
        return None
    return sign(hass, runtime.files.signed, _record(runtime, Linked(link, URL(link).name, "video"), Source("gallery_read", media_id=media_id)), token)


async def _read_again(hass: HomeAssistant, runtime: AulaRuntimeData, source: Source) -> bool:
    """Read the links of `source` from Aula again, once for every address asking meanwhile; false
    where Aula could not be read."""
    reading = runtime.files.reading
    if (task := reading.get(source)) is None:
        task = reading[source] = hass.async_create_task(_read_from_aula(hass, runtime, source), eager_start=False)
    # One address's request ending must not end the read the others wait for.
    return await asyncio.shield(task)


async def _read_from_aula(hass: HomeAssistant, runtime: AulaRuntimeData, source: Source) -> bool:
    """Read the links of `source` from Aula again; false where Aula could not be read. The links
    Aula has no more are forgotten."""
    try:
        try:
            renewed = await _links_of(hass, runtime, source)
        except NotFoundError:
            renewed = []
        except FamilyActionError:
            return False
        runtime.files.forget(source)
        for linked in renewed:
            _record(runtime, linked, source)
        return True
    finally:
        del runtime.files.reading[source]


async def _links_of(hass: HomeAssistant, runtime: AulaRuntimeData, source: Source) -> list[Linked]:
    """The links to files `source` has now, read from Aula.

    Raises:
        NotFoundError: Aula has it no more.
        AulaError: Aula could not be read.
    """
    if source.media_id is not None:
        link = (await family_actions.media(hass, runtime, source.media_id, False))["media"]["url"]
        return [] if link is None else [Linked(link, URL(link).name, "video")]
    if source.contact_group_id is not None:
        children = (await family_actions.contacts(hass, runtime, source.contact_group_id, again=True))["children"]
        return [linked for child in children for person in (child, *child["guardians"]) if (linked := _named(person)) is not None]
    if source.album_id is not None:
        album = (await family_actions.album(hass, runtime, source.album_id, 0, False))["album"]
        return [linked] if album is not None and (linked := _creator(album)) is not None else []
    if source == ALBUMS:
        await _refresh(runtime.albums_coordinator)
        return [linked for album in family_actions.albums(runtime, False)["albums"] if (linked := _creator(album)) is not None]
    if source.thread_id is not None:
        thread = await family_actions.thread_messages(hass, runtime, source.thread_id, False, source.page)
        holders = thread["messages"]
        people = [_named(message["from"]) for message in holders]
    else:
        await _refresh(runtime.posts_coordinator)
        holders = family_actions.posts(runtime, False)["posts"]
        people = [_author(post) for post in holders]
    attached = [
        Linked(link, attachment["name"], format)
        for holder in holders
        for attachment in holder["attachments"]
        for _, link, format in _attached(attachment)
    ]
    return [*attached, *(linked for linked in people if linked is not None)]


async def _refresh(coordinator: AulaPostsCoordinator | AulaAlbumsCoordinator) -> None:
    """Read what the coordinator reads again.

    Raises:
        AulaError: Aula could not be read.
    """
    await coordinator.async_refresh()
    if not coordinator.last_update_success:
        raise family_actions.read_error(coordinator.last_exception)


def _type_of(link: FileLink, told: str) -> str | None:
    """The type the file is told as: the one Aula told, where a browser shows it, else by its name
    or its format; None for a file only to be saved."""
    if told in TYPES.values():
        return told
    return TYPES.get(_ending(link.name)) or TYPE_OF_FORMAT.get(link.format)


def _saved_as(link: FileLink, told: str | None) -> str:
    """The name the file is saved under: its own, with the ending of what it is where it has none."""
    if not link.person and ENDING.search(link.name):
        return link.name
    ending = next((ending for ending, kind in TYPES.items() if kind == told), None) or _ending(URL(link.url).path)
    return f"{link.name}{ending}"


def _failed(runtime: AulaRuntimeData, reason: str) -> None:
    """Log that a file could not be read: once until one can be again."""
    if runtime.files.failing:
        _LOGGER.debug("A file could not be read from Aula either: %s", reason)
        return
    _LOGGER.warning("A file could not be read from Aula: %s", reason)
    runtime.files.failing = True


def _read(runtime: AulaRuntimeData) -> None:
    """Log that files can be read again, where one could not."""
    if runtime.files.failing:
        _LOGGER.info("Files can be read from Aula again")
        runtime.files.failing = False


class AulaFileView(HomeAssistantView):
    """A file attached to a post or a message, a video of the gallery or a person's picture, for a
    user who may read what it belongs to, passed on from Aula."""

    url = PATH
    name = "api:aula_connect:file"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, key: str) -> web.StreamResponse:
        """The file `key` of the entry `entry_id`, or the range of it asked for, which the browser keeps a week, but for a contact list's."""
        hass = self.hass
        try:
            entry = family_actions.loaded_entry(hass, entry_id)
        except NotFoundError:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        runtime = entry.runtime_data
        links = runtime.files.links
        if (link := links.get(key)) is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        if link.source.right not in access.rights(hass, entry, request[KEY_HASS_USER]):
            return web.Response(status=HTTPStatus.FORBIDDEN)
        found = await self._open(request, link) if time.monotonic() - link.read <= FRESH.total_seconds() else None
        if found is None or isinstance(found, str):
            # Aula's link has grown old, or Aula refused it: it is read again once.
            if not await _read_again(hass, runtime, link.source):
                _failed(runtime, "Aula could not be read for its link")
                return web.Response(status=HTTPStatus.BAD_GATEWAY)
            if (link := links.get(key)) is None:
                return web.Response(status=HTTPStatus.NOT_FOUND)
            if isinstance(found := await self._open(request, link), str):
                _failed(runtime, found)
                return web.Response(status=HTTPStatus.BAD_GATEWAY)
        _read(runtime)
        return await self._pass_on(request, link, found)

    async def _open(self, request: web.Request, link: FileLink) -> aiohttp.ClientResponse | str:
        """Aula's answer for the file, or for the range of it asked for, its content not read yet; or why there is none."""
        # As it is stored, as its length and its ranges count the bytes sent.
        headers = {hdrs.ACCEPT_ENCODING: "identity"}
        headers |= {name: request.headers[name] for name in (hdrs.RANGE, hdrs.IF_RANGE) if name in request.headers}
        try:
            answer = await async_get_clientsession(self.hass).get(link.url, headers=headers, timeout=TIMEOUT)
        except (aiohttp.ClientError, TimeoutError) as err:
            # The error of a download names its signed link; only its kind is told.
            return type(err).__name__
        if answer.status in ANSWERED:
            return answer
        answer.close()
        return f"Aula answered HTTP {answer.status}"

    async def _pass_on(self, request: web.Request, link: FileLink, answer: aiohttp.ClientResponse) -> web.StreamResponse:
        """Send Aula's answer on as it comes."""
        told = _type_of(link, answer.headers.get(hdrs.CONTENT_TYPE, "").split(";")[0].strip().lower())
        response = web.StreamResponse(status=answer.status, headers={name: answer.headers[name] for name in PASSED_ON if name in answer.headers})
        response.content_type = told or "application/octet-stream"
        response.headers[hdrs.ACCEPT_RANGES] = "bytes"
        response.headers[hdrs.X_CONTENT_TYPE_OPTIONS] = "nosniff"
        response.headers[hdrs.CONTENT_DISPOSITION] = f"{'attachment' if told is None else 'inline'}; filename*=UTF-8''{quote(_saved_as(link, told), safe='')}"
        if answer.status != HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE:
            # Other families' contact lists are never on disk, a browser's neither.
            response.headers[hdrs.CACHE_CONTROL] = CACHE_CONTROL if link.source.contact_group_id is None else "no-store"
        try:
            await response.prepare(request)
            async for chunk in answer.content.iter_chunked(CHUNK):
                await response.write(chunk)
            await response.write_eof()
        except (aiohttp.ClientError, ConnectionError, TimeoutError) as err:
            # The browser has gone, or Aula stopped part-way: an answer cut short must not be
            # taken for a whole one, nor its connection used for the next.
            _LOGGER.debug("A file was not sent to its end: %s", type(err).__name__)
            if request.transport is not None:
                request.transport.close()
        finally:
            answer.close()
        return response
