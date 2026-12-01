"""The coordinators of what is read of Aula only while a card shows it: the news, the albums and
the groups of the contact lists, with each group's contact list kept in memory.

No entity listens to them, so they read only while a subscription listens. Nothing of it is
written to disk: after a restart or a reload it is read anew when it is first shown.
"""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from datetime import datetime, timedelta
import logging

from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import AulaAlbum, AulaContact, AulaGroup, AulaPosts
from aula_connect.client import AulaClient
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .aula_data_coordinator import NOTIFICATIONS, AulaDataCoordinator
from .const import DOMAIN
from .notifications import Kind, things
from .redact import error_text

_LOGGER = logging.getLogger(__name__)

POSTS = 20
"""How many of the news feed's newest posts are read."""

ALBUMS = 20
"""How many of the gallery's newest albums are read."""

ALBUMS_INTERVAL = timedelta(minutes=45)
"""How old the albums may be while they are shown; Aula's links to their pictures expire within
the hour."""

CONTACTS_INTERVAL = timedelta(weeks=1)
"""How long the contact lists are kept in memory."""

NOTIFICATIONS_FRESH = timedelta(minutes=1)
"""How old the notifications may be when something appears in the news or the albums, before
they are read again first."""


class ShownCoordinator[T](DataUpdateCoordinator[T]):
    """Reads one kind of what is read of Aula only while it is shown.

    The first to show it reads it, where nothing is read or what is read is older than the
    interval, or always where the kind has none; while it is shown, Home Assistant reads it again
    each interval.
    """

    notified: Kind | None = None
    """The kind of notification that reads it again when one comes while it is shown."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator, name: str, interval: timedelta | None
    ) -> None:
        super().__init__(hass, _LOGGER, name=name, config_entry=entry, update_interval=interval, always_update=False)
        self._client = client
        self._data = data
        self._viewers = 0
        self._first = asyncio.Lock()
        self._read_at: datetime | None = None
        self._reading = False
        self._notified: frozenset[str] | None = None

    @property
    def read_at(self) -> datetime | None:
        """When it was last read from Aula; None where it has not been."""
        return self._read_at

    @property
    def shown(self) -> bool:
        """Whether anyone shows it now."""
        return self._viewers > 0

    async def async_show(self, update_callback: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `update_callback` at each read until the returned callback is called, read first
        where it is not fresh.

        Raises:
            UpdateFailed: It could not be read, and there is nothing read before.
        """
        async with self._first:
            if self._read_at is None or (not self.shown and self._old()):
                await self.async_refresh()
                if self._read_at is None or not self.last_update_success:
                    raise UpdateFailed(
                        translation_domain=DOMAIN,
                        translation_key="cannot_connect",
                        translation_placeholders={"error": error_text(self.last_exception) if self.last_exception else ""},
                    )
            self._viewers += 1
            remove = self.async_add_listener(update_callback)

        @callback
        def hide() -> None:
            self._viewers -= 1
            remove()

        return hide

    def _old(self) -> bool:
        interval = self.update_interval
        return interval is None or self._read_at is None or dt_util.utcnow() - self._read_at >= interval

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Read it again when a notification of its kind comes while it is shown; returns how to stop."""
        self._notified = self._notifications()
        return self._data.async_add_listener(self._async_notifications_read)

    def _notifications(self) -> frozenset[str] | None:
        data = self._data.data
        return None if not data or self.notified is None else frozenset(things(data.notifications, self.notified))

    @callback
    def _async_notifications_read(self) -> None:
        before, self._notified = self._notified, self._notifications()
        came = before is not None and self._notified is not None and not self._notified <= before
        # The notifications read while it is read are those it reads them for.
        if came and self.shown and not self._reading:
            entry = self.config_entry
            assert entry is not None
            entry.async_create_background_task(self.hass, self.async_request_refresh(), f"aula_connect {self.name}", eager_start=False)

    async def _async_update_data(self) -> T:
        self._reading = True
        try:
            found = await self._read()
            if self._read_at is not None and self._appeared(self.data, found):
                # So that what appeared is unread or not as Aula has it now.
                await self._data.async_read(NOTIFICATIONS, older_than=NOTIFICATIONS_FRESH)
        except AulaCredentialError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="login_expired") from err
        except Exception as err:
            # Not chained: the error's own text holds the access token, which a traceback would log.
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": error_text(err)}
            ) from None
        finally:
            self._reading = False
        self._read_at = dt_util.utcnow()
        return found

    @abstractmethod
    async def _read(self) -> T:
        """Read it from Aula."""

    def _appeared(self, before: T, found: T) -> bool:
        """Whether `found` holds an item `before` did not."""
        return False


class AulaPostsCoordinator(ShownCoordinator[AulaPosts]):
    """The news feed's newest posts, read when first shown and when a notification of a post comes
    while shown, never at an interval: reading the feed moves Aula's mark of when the posts were
    last seen."""

    notified = Kind.POSTS

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator) -> None:
        super().__init__(hass, entry, client, data, "posts", None)

    async def _read(self) -> AulaPosts:
        return await self._client.get_posts(self._data.data.profiles, POSTS)

    def _appeared(self, before: AulaPosts, found: AulaPosts) -> bool:
        return not {post.id for post in found.posts} <= {post.id for post in before.posts}


class AulaAlbumsCoordinator(ShownCoordinator[list[AulaAlbum]]):
    """The gallery's newest albums, read when first shown and older than ALBUMS_INTERVAL, at that
    interval while shown, and when a notification of a picture comes while shown."""

    notified = Kind.PICTURES

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator) -> None:
        super().__init__(hass, entry, client, data, "albums", ALBUMS_INTERVAL)

    async def _read(self) -> list[AulaAlbum]:
        return await self._client.get_albums(self._data.data.profiles, ALBUMS)

    def _appeared(self, before: list[AulaAlbum], found: list[AulaAlbum]) -> bool:
        return not {album.id for album in found} <= {album.id for album in before}


class AulaContactsCoordinator(ShownCoordinator[dict[int, list[AulaGroup]]]):
    """The groups of the children, by the child's id, read when first shown and a week old; and the
    contact list of each group asked for, kept in memory a week."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator) -> None:
        super().__init__(hass, entry, client, data, "contact groups", CONTACTS_INTERVAL)
        self._contacts = dict[int, tuple[datetime, list[AulaContact]]]()
        self._contacts_lock = asyncio.Lock()

    async def _read(self) -> dict[int, list[AulaGroup]]:
        return await self._client.get_groups(self._data.data.children)

    async def async_contacts(self, group_id: int) -> list[AulaContact]:
        """The guardians of the group's contact list, read where none are kept or they are a week old;
        read once for every caller at the same time."""
        async with self._contacts_lock:
            kept = self._contacts.get(group_id)
            if kept is not None and dt_util.utcnow() - kept[0] < CONTACTS_INTERVAL:
                return kept[1]
            found = await self._client.get_contacts(group_id)
            self._contacts[group_id] = (dt_util.utcnow(), found)
            return found

    async def async_read_again(self) -> None:
        """Forget the contact lists kept, and read the groups again, as a user asked."""
        self._contacts.clear()
        await self.async_request_refresh()

