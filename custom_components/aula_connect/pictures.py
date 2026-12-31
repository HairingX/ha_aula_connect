"""The gallery's pictures at Home Assistant's own addresses, each the same while Aula keeps the
picture and signed for the user it is given to, so that their browser keeps it a week; Home
Assistant reads it from Aula when it is asked for, and keeps nothing of it."""

from __future__ import annotations

import asyncio
import logging
import time
from http import HTTPStatus
from typing import Any

import aiohttp
from aiohttp import web
from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN, TOKEN_TYPE_NORMAL, User
from homeassistant.components.http import KEY_HASS_REFRESH_TOKEN_ID, KEY_HASS_USER, HomeAssistantView
from homeassistant.components.http.auth import STORAGE_KEY
from homeassistant.components.websocket_api import current_connection
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.http import current_request

from . import access, family_actions, files
from .addresses import CACHE_CONTROL, FRESH, KEPT, forget_run_out, key_of, sign
from .aula_data import AulaRuntimeData
from .family_actions import FamilyActionError, NotFoundError
from .picture_links import PictureLink

_LOGGER = logging.getLogger(__name__)

PATH = "/api/aula_connect/picture/{entry_id}/{key}"

TIMEOUT = aiohttp.ClientTimeout(total=30)

MEDIA_SIZES = ("thumbnail", "large", "url")
"""The fields of a picture's answer that are pictures; a video's file is no picture."""


def _record(runtime: AulaRuntimeData, link: str, media_id: int | None, size: str) -> str:
    """Keep Aula's link to a picture, read now unless it is the link kept, and answer its address's path."""
    key = key_of(runtime.entry_id, link)
    now = time.monotonic()
    kept = runtime.pictures.links.get(key)
    read = kept.read if kept is not None and kept.url == link else now
    runtime.pictures.links[key] = PictureLink(link, read, now, media_id, size)
    return PATH.format(entry_id=runtime.entry_id, key=key)


def _forget(runtime: AulaRuntimeData) -> None:
    """Forget the links not given for a day, and the addresses whose signature ran out."""
    old = time.monotonic() - KEPT.total_seconds()
    pictures = runtime.pictures
    for key in [key for key, link in pictures.links.items() if link.given <= old]:
        del pictures.links[key]
    forget_run_out(pictures.signed)


def caller_token(hass: HomeAssistant, user: User | None) -> str:
    """The refresh token an action's pictures are signed for: of the user calling, the one of the
    connection or the HTTP request they call through, else the one they used last, long-lived ones
    included; for an automation, or a user with none, Home Assistant's content user's, which has
    the rights shared with every user."""
    if user is not None:
        connection = current_connection.get()
        if connection is not None and connection.user.id == user.id and connection.refresh_token_id is not None:
            return connection.refresh_token_id
        request = current_request.get()
        if request is not None and KEY_HASS_REFRESH_TOKEN_ID in request and request[KEY_HASS_USER].id == user.id:
            requested: str = request[KEY_HASS_REFRESH_TOKEN_ID]
            return requested
        tokens = [token for token in user.refresh_tokens.values() if token.token_type in (TOKEN_TYPE_NORMAL, TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN)]
        if tokens:
            return max(tokens, key=lambda token: token.last_used_at or token.created_at).id
    content: str = hass.data[STORAGE_KEY]
    return content


def albums_shown(hass: HomeAssistant, runtime: AulaRuntimeData, answer: dict[str, Any], token: str | None) -> dict[str, Any]:
    """The answer of the albums with their covers, and who made each's picture, at addresses signed for the refresh token `token`."""
    _forget(runtime)
    return {**answer, "albums": [_album(hass, runtime, album, True, token) for album in answer["albums"]]}


def album_shown(hass: HomeAssistant, runtime: AulaRuntimeData, answer: dict[str, Any], token: str | None, video_files: bool = True) -> dict[str, Any]:
    """The answer of an album with its cover and its pictures at addresses signed for the refresh
    token `token`; a video's file is Aula's link, or null without `video_files`."""
    _forget(runtime)
    album = answer["album"]
    return {
        **answer,
        "album": None if album is None else _album(hass, runtime, album, False, token),
        "media": [_media(hass, runtime, media, token, video_files) for media in answer["media"]],
    }


def media_shown(hass: HomeAssistant, runtime: AulaRuntimeData, answer: dict[str, Any], token: str) -> dict[str, Any]:
    """The answer of a picture or video at addresses signed for the refresh token `token`, a video's file null."""
    _forget(runtime)
    return {**answer, "media": _media(hass, runtime, answer["media"], token, False)}


def _album(hass: HomeAssistant, runtime: AulaRuntimeData, album: dict[str, Any], listed: bool, token: str | None) -> dict[str, Any]:
    covers = [sign(hass, runtime.pictures.signed, _record(runtime, link, None, str(place)), token) for place, link in enumerate(album["thumbnails"])]
    return {**album, "creator_picture": files.creator_shown(hass, runtime, album, listed, token), "thumbnails": covers}


def _media(hass: HomeAssistant, runtime: AulaRuntimeData, media: dict[str, Any], token: str | None, video_files: bool) -> dict[str, Any]:
    shown = dict(media)
    for size in MEDIA_SIZES[:2] if media["video"] else MEDIA_SIZES:
        if (link := media[size]) is not None:
            shown[size] = sign(hass, runtime.pictures.signed, _record(runtime, link, media["id"], size), token)
    # A video is read in ranges, which only an address of a file answers in.
    shown["file"] = files.media_file(hass, runtime, media["id"], media["url"], token) if media["video"] else shown["url"]
    if media["video"] and not video_files:
        shown["url"] = None
    return shown


async def _read_again(hass: HomeAssistant, runtime: AulaRuntimeData, media_id: int | None) -> bool:
    """Read the links of the picture `media_id`, or of the albums' covers, from Aula again, once
    for every address asking meanwhile; false where Aula could not be read."""
    reading = runtime.pictures.reading
    if (task := reading.get(media_id)) is None:
        task = reading[media_id] = hass.async_create_task(_read_from_aula(hass, runtime, media_id), eager_start=False)
    # One address's request ending must not end the read the others wait for.
    return await asyncio.shield(task)


async def _read_from_aula(hass: HomeAssistant, runtime: AulaRuntimeData, media_id: int | None) -> bool:
    """Read the links of the picture `media_id`, or of the albums' covers, from Aula again; false
    where Aula could not be read. The links are forgotten where Aula has the picture no more."""
    pictures = runtime.pictures
    try:
        if media_id is None:
            coordinator = runtime.albums_coordinator
            await coordinator.async_refresh()
            if not coordinator.last_update_success:
                return False
            renewed = [(cover, str(place)) for album in coordinator.data for place, cover in enumerate(album.thumbnails)]
        else:
            try:
                found = (await family_actions.media(hass, runtime, media_id, False))["media"]
            except NotFoundError:
                renewed = []
            except FamilyActionError:
                return False
            else:
                renewed = [(found[size], size) for size in MEDIA_SIZES if found[size] is not None]
        for key in [key for key, link in pictures.links.items() if link.media_id == media_id]:
            del pictures.links[key]
        for link, size in renewed:
            _record(runtime, link, media_id, size)
        return True
    finally:
        del pictures.reading[media_id]


def _image_type(content: bytes) -> str | None:
    """The type of picture `content` is, by its first bytes; None where it is no picture known."""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"GIF8"):
        return "image/gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content[4:8] == b"ftyp":
        brand = content[8:12]
        if brand in (b"avif", b"avis"):
            return "image/avif"
        if brand in (b"heic", b"heix", b"mif1", b"msf1"):
            return "image/heic"
    return None


async def _fetch(hass: HomeAssistant, link: str) -> tuple[bytes, str] | str:
    """The picture at Aula's link and its type, or why there is none.

    Aula's storage may answer a picture without an image type, so the picture's own bytes tell it then.
    """
    try:
        async with async_get_clientsession(hass).get(link, timeout=TIMEOUT) as response:
            if response.status != HTTPStatus.OK:
                return f"Aula answered HTTP {response.status}"
            content_type = response.headers.get("Content-Type", "").split(";")[0].strip()
            content = await response.read()
    except (aiohttp.ClientError, TimeoutError) as err:
        # The error of a download names its signed link; only its kind is told.
        return type(err).__name__
    if content_type.startswith("image/"):
        return content, content_type
    if (found := _image_type(content)) is None:
        return f"Aula answered {content_type or 'no type'}, no picture"
    return content, found


def _failed(runtime: AulaRuntimeData, reason: str) -> None:
    """Log that a picture of the gallery could not be read: once until one can be again."""
    if runtime.pictures.failing:
        _LOGGER.debug("A picture of the gallery could not be read either: %s", reason)
        return
    _LOGGER.warning("A picture of the gallery could not be read: %s", reason)
    runtime.pictures.failing = True


def _read(runtime: AulaRuntimeData) -> None:
    """Log that the gallery's pictures can be read again, where one could not."""
    if runtime.pictures.failing:
        _LOGGER.info("The gallery's pictures can be read again")
        runtime.pictures.failing = False


class AulaPictureView(HomeAssistantView):
    """A picture of an entry's gallery, for a user who may read the gallery, read from Aula."""

    url = PATH
    name = "api:aula_connect:picture"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, key: str) -> web.Response:
        """The picture `key` of the entry `entry_id`, which the browser keeps a week."""
        hass = self.hass
        try:
            entry = family_actions.loaded_entry(hass, entry_id)
        except NotFoundError:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        if "gallery_read" not in access.rights(hass, entry, request[KEY_HASS_USER]):
            return web.Response(status=HTTPStatus.FORBIDDEN)
        runtime = entry.runtime_data
        links = runtime.pictures.links
        if (link := links.get(key)) is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        found = await _fetch(hass, link.url) if time.monotonic() - link.read <= FRESH.total_seconds() else None
        if not isinstance(found, tuple):
            # Aula's link has grown old, or Aula refused it: it is read again once.
            if not await _read_again(hass, runtime, link.media_id):
                _failed(runtime, "Aula could not be read for its link")
                return web.Response(status=HTTPStatus.BAD_GATEWAY)
            if (link := links.get(key)) is None:
                return web.Response(status=HTTPStatus.NOT_FOUND)
            if isinstance(found := await _fetch(hass, link.url), str):
                _failed(runtime, found)
                return web.Response(status=HTTPStatus.BAD_GATEWAY)
        _read(runtime)
        content, content_type = found
        return web.Response(body=content, content_type=content_type, headers={"Cache-Control": CACHE_CONTROL})
