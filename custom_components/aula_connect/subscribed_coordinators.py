"""Coordinators that read the news, the albums and the groups of the contact lists from Aula only
while they are subscribed to, and keep each group's contact list in memory a week.

Nothing of it is written to disk: after a restart or a reload it is read anew when it is first
subscribed to.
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
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .aula_data_coordinator import NOTIFICATIONS, AulaDataCoordinator
from .const import DOMAIN
from .file_links import Files, Source
from .notifications import Kind, ids_of, things
from aula_connect.api.models.module import AulaNotification
from .read_failures import ReadFailures
from .redact import error_text

_LOGGER = logging.getLogger(__name__)

POSTS = 20
"""How many of the news feed's newest posts are read."""

ALBUMS = 20
"""How many of the gallery's newest albums are read."""

ALBUMS_INTERVAL = timedelta(minutes=45)
"""How old the albums may be while they are subscribed to; Aula's links to their pictures expire within
the hour."""

CONTACTS_INTERVAL = timedelta(weeks=1)
"""How long the contact lists are kept in memory."""

NOTIFICATIONS_FRESH = timedelta(minutes=1)
"""How old the notifications may be when something appears in the news or the albums, before
they are read again first."""


CONTACT_LIST = "contact list"
"""What reading a group's contact list is called among the reads that failed."""


class SubscribedCoordinator[T](DataUpdateCoordinator[T]):
    """Reads one kind of what is read of Aula only while it is subscribed to.

    A subscription reads it where nothing is read or what is read is older than the interval, or,
    where the kind has none, where no one is subscribed to it yet. While it is subscribed to, it is
    read again an interval after it was read.
    """

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator, name: str, interval: timedelta | None
    ) -> None:
        super().__init__(hass, _LOGGER, name=name, config_entry=entry, update_interval=interval, always_update=False)
        self._client = client
        self._data = data
        self._subscribers = 0
        self._first = asyncio.Lock()
        self._read_at: datetime | None = None
        self._reading = False
        self._due: CALLBACK_TYPE | None = None
        self.failures = ReadFailures()
        """The latest failure of each read it makes."""

    @property
    def read_at(self) -> datetime | None:
        """When it was last read from Aula; None where it has not been."""
        return self._read_at

    @property
    def subscribed(self) -> bool:
        """Whether anyone is subscribed to it now."""
        return self._subscribers > 0

    async def async_subscribe(self, update_callback: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `update_callback` at each read until the returned callback is called, read first
        where it is not fresh. Where that read fails, what was read before is kept and sent.

        Raises:
            UpdateFailed: Nothing has been read, and it could not be.
        """
        async with self._first:
            await self._async_read_where_due()
            self._subscribers += 1
            remove = self.async_add_listener(update_callback)
            self._async_read_when_due()

        @callback
        def unsubscribe() -> None:
            self._subscribers -= 1
            remove()
            if not self.subscribed:
                self._async_cancel_due()

        return unsubscribe

    async def async_fresh(self) -> T:
        """What is read, read first where a subscription would read it; it is not subscribed to by this.

        Raises:
            UpdateFailed: Nothing has been read, and it could not be.
        """
        async with self._first:
            await self._async_read_where_due()
        return self.data

    async def _async_read_where_due(self) -> None:
        if self._read_at is None or (self._old() and (self.update_interval is not None or not self.subscribed)):
            await self.async_refresh()
            if self._read_at is None:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="cannot_connect",
                    translation_placeholders={"error": error_text(self.last_exception) if self.last_exception else ""},
                )

    @callback
    def _async_read_when_due(self) -> None:
        # Home Assistant schedules a read a whole interval after its first listener, however old
        # what is read already is.
        interval = self.update_interval
        if interval is None or self._read_at is None or self._due is not None:
            return
        due = self._read_at + interval - dt_util.utcnow()
        if due < interval:
            self._due = async_call_later(self.hass, due, HassJob(self._async_due_now, cancel_on_shutdown=True))

    @callback
    def _async_due_now(self, _: datetime) -> None:
        self._due = None
        entry = self.config_entry
        assert entry is not None
        entry.async_create_background_task(self.hass, self.async_refresh(), f"aula_connect {self.name}", eager_start=False)

    @callback
    def _async_cancel_due(self) -> None:
        if self._due is not None:
            self._due()
            self._due = None

    @callback
    def _async_refresh_finished(self) -> None:
        # A read reschedules Home Assistant's own, an interval from now.
        self._async_cancel_due()

    async def async_shutdown(self) -> None:
        """Stop reading."""
        self._async_cancel_due()
        await super().async_shutdown()

    def _old(self) -> bool:
        interval = self.update_interval
        return interval is None or self._read_at is None or dt_util.utcnow() - self._read_at >= interval

    async def _async_update_data(self) -> T:
        self._reading = True
        try:
            found = await self._read()
            await self._async_after_read(found)
        except AulaCredentialError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="login_expired") from err
        except Exception as err:
            # Not chained: the error's own text holds the access token, which a traceback would log.
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": self.failures.failed(self.name, err)}
            ) from None
        finally:
            self._reading = False
        self.failures.read(self.name)
        self._read_at = dt_util.utcnow()
        return found

    @abstractmethod
    async def _read(self) -> T:
        """Read it from Aula."""

    async def _async_after_read(self, found: T) -> None:
        """Do what reading `found` calls for, before it is sent."""


class NotifiedCoordinator[T](SubscribedCoordinator[T]):
    """Reads one kind of what is read of Aula only while it is subscribed to, and again when a notification
    of the kind comes while it is subscribed to."""

    notified: Kind
    """The kind of notification that reads it again when one comes while it is subscribed to."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator, name: str, interval: timedelta | None
    ) -> None:
        super().__init__(hass, entry, client, data, name, interval)
        self._notified: frozenset[str] | None = None
        self._came = set[str]()

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Read it again when a notification of its kind comes while it is subscribed to; returns how to stop."""
        self._notified = self._notifications()
        return self._data.async_add_listener(self._async_notifications_read)

    def _notifications(self) -> frozenset[str] | None:
        data = self._data.data
        return None if not data else frozenset(things(data.notifications, self.notified))

    @callback
    def _async_notifications_read(self) -> None:
        before, self._notified = self._notified, self._notifications()
        if before is None or self._notified is None or not self.subscribed:
            return
        came = self._notified - before
        if self._reading:
            # Weighed once the read under way has ended, against what it read.
            self._came |= came
        elif came:
            self._async_read_soon()

    @callback
    def _async_read_soon(self) -> None:
        entry = self.config_entry
        assert entry is not None
        entry.async_create_background_task(self.hass, self.async_request_refresh(), f"aula_connect {self.name}", eager_start=False)

    async def _async_update_data(self) -> T:
        self._came.clear()
        return await super()._async_update_data()

    async def _async_after_read(self, found: T) -> None:
        came, self._came = self._came, set[str]()
        if self._read_at is not None and self._appeared(self.data, found):
            # So that what appeared is unread or not as Aula has it now.
            await self._data.async_read(NOTIFICATIONS, older_than=NOTIFICATIONS_FRESH)
        came |= self._came
        self._came.clear()
        items = things(self._data.data.notifications, self.notified)
        if any(key in items and not self._holds(found, items[key]) for key in came):
            self._async_read_soon()

    @abstractmethod
    def _appeared(self, before: T, found: T) -> bool:
        """Whether `found` holds an item `before` did not."""

    @abstractmethod
    def _holds(self, found: T, notes: list[AulaNotification]) -> bool:
        """Whether `found` holds the item `notes` are about."""


class AulaPostsCoordinator(NotifiedCoordinator[AulaPosts]):
    """The news feed's newest posts, read when first subscribed to and when a notification of a post comes
    while subscribed to, never at an interval: reading the feed moves Aula's mark of when the posts were
    last seen."""

    notified = Kind.POSTS

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator) -> None:
        super().__init__(hass, entry, client, data, "posts", None)

    async def _read(self) -> AulaPosts:
        return await self._client.get_posts(self._data.data.profiles, POSTS)

    def _appeared(self, before: AulaPosts, found: AulaPosts) -> bool:
        return not {post.id for post in found.posts} <= {post.id for post in before.posts}

    def _holds(self, found: AulaPosts, notes: list[AulaNotification]) -> bool:
        return ids_of(notes).post_id in {post.id for post in found.posts}


class AulaAlbumsCoordinator(NotifiedCoordinator[list[AulaAlbum]]):
    """The gallery's newest albums, read when first subscribed to and older than ALBUMS_INTERVAL, at that
    interval while subscribed to, and when a notification of a picture comes while subscribed to."""

    notified = Kind.PICTURES

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator) -> None:
        super().__init__(hass, entry, client, data, "albums", ALBUMS_INTERVAL)

    async def _read(self) -> list[AulaAlbum]:
        return await self._client.get_albums(self._data.data.profiles, ALBUMS)

    def _appeared(self, before: list[AulaAlbum], found: list[AulaAlbum]) -> bool:
        return not {album.id for album in found} <= {album.id for album in before}

    def _holds(self, found: list[AulaAlbum], notes: list[AulaNotification]) -> bool:
        return ids_of(notes).album_id in {album.id for album in found}


class AulaContactsCoordinator(SubscribedCoordinator[dict[int, list[AulaGroup]]]):
    """The groups of the children, by the child's id, read when first subscribed to and a week old; and the
    contact list of each group asked for, kept in memory a week after it was read and forgotten
    then, or when it stops, with the links to its pictures in `files`."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator, files: Files) -> None:
        super().__init__(hass, entry, client, data, "contact groups", CONTACTS_INTERVAL)
        self._files = files
        self._contacts = dict[int, tuple[list[AulaContact], CALLBACK_TYPE]]()
        self._contacts_lock = asyncio.Lock()

    @property
    def kept(self) -> frozenset[int]:
        """The groups whose contact list is kept in memory."""
        return frozenset(self._contacts)

    async def _read(self) -> dict[int, list[AulaGroup]]:
        return await self._client.get_groups(self._data.data.children)

    async def async_contacts(self, group_id: int, again: bool = False) -> list[AulaContact]:
        """The children of the group's contact list with their guardians, read where none are kept,
        or `again`; read once for every caller at the same time."""
        async with self._contacts_lock:
            kept = self._contacts.get(group_id)
            if kept is not None and not again:
                return kept[0]
            try:
                found = await self._client.get_contacts(group_id, "child")
            except Exception as err:
                self.failures.failed(CONTACT_LIST, err, group_id)
                raise
            self.failures.read(CONTACT_LIST, group_id)

            @callback
            def forget(_: datetime) -> None:
                self._contacts.pop(group_id, None)
                self._files.forget(Source("contacts", contact_group_id=group_id))

            if kept is not None:
                kept[1]()
            self._contacts[group_id] = (found, async_call_later(self.hass, CONTACTS_INTERVAL, HassJob(forget, cancel_on_shutdown=True)))
            return found

    @callback
    def _async_forget(self) -> None:
        for group_id, (_, cancel) in self._contacts.items():
            cancel()
            self._files.forget(Source("contacts", contact_group_id=group_id))
        self._contacts.clear()

    async def async_read_again(self) -> None:
        """Forget the contact lists kept, and read the groups again, as a user asked."""
        self._async_forget()
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        """Stop reading, and forget the contact lists kept."""
        self._async_forget()
        await super().async_shutdown()

