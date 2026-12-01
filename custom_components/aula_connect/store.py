"""What is read of Aula only when someone looks at it - the news, the albums, the threads and the
contact lists - kept in memory for every viewer alike, and read again when it is old while someone
looks, or when Aula's notifications say it changed.

Nothing of it is written to disk: after a restart it is read anew when it is first looked at.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from .notifications import ALBUM, GALLERY, POSTS as POST_AREA, field_of
from aula_connect.client import AulaClient
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.util import dt as dt_util

from .aula_data_coordinator import MESSAGE_THREADS, AulaDataCoordinator
from .redact import error_text

_LOGGER = logging.getLogger(__name__)

POSTS = "posts"
ALBUMS = "albums"
THREADS = "threads"
CONTACTS = "contacts"

AGES = {POSTS: timedelta(minutes=15), ALBUMS: timedelta(hours=1), THREADS: timedelta(minutes=15), CONTACTS: timedelta(days=1)}
"""How old what is kept of each kind may be before it is read again for a viewer; an album's
pictures are linked to by addresses Aula lets expire within the hour."""


def kind_of(key: str) -> str:
    """The kind of what is kept under `key`: the part before its first colon."""
    return key.split(":", 1)[0]


@dataclass
class _Kept:
    value: Any
    read_at: datetime
    read: Callable[[], Awaitable[Any]]
    ids: Callable[[Any], frozenset[int]] | None


class AulaStore:
    """What is read of an entry's login when it is looked at, by key, kept in memory."""

    def __init__(
        self, client: AulaClient, coordinator: AulaDataCoordinator, background: Callable[[Coroutine[Any, Any, None]], object]
    ) -> None:
        self._client = client
        self._coordinator = coordinator
        self._background = background
        self._kept = dict[str, _Kept]()
        self._locks = dict[str, asyncio.Lock]()
        self._watchers = dict[str, list[Callable[[], None]]]()
        self._notified = dict[str, frozenset[int]]()
        self._appeared = dict[str, frozenset[int]]()

    async def get[T](
        self, key: str, read: Callable[[], Awaitable[T]], ids: Callable[[T], frozenset[int]] | None = None
    ) -> T:
        """What is kept under `key`, read with `read` where nothing is, or it is older than its
        kind may be; read once for every caller at the same time.

        With `ids`, what has appeared since the read before is told by `appeared` until Aula's
        notifications are read again.
        """
        kept = self._kept.get(key)
        if kept is not None and not self._old(key, kept):
            return cast(T, kept.value)
        async with self._locks.setdefault(key, asyncio.Lock()):
            kept = self._kept.get(key)
            if kept is not None and not self._old(key, kept):
                return cast(T, kept.value)
            value = await read()
            self._keep(key, value, cast(Callable[[], Awaitable[Any]], read), cast(Callable[[Any], frozenset[int]] | None, ids))
            return value

    def appeared(self, kind: str) -> frozenset[int]:
        """The ids of what appeared at the last read of `kind`, which only Aula's next
        notifications tell whether it is new."""
        return self._appeared.get(kind, frozenset())

    async def async_refresh(self, kind: str) -> None:
        """Read again now everything kept of `kind` that has been read before."""
        for key in [key for key in self._kept if kind_of(key) == kind]:
            kept = self._kept[key]
            async with self._locks.setdefault(key, asyncio.Lock()):
                self._keep(key, await kept.read(), kept.read, kept.ids)

    @callback
    def async_watch(self, kind: str, changed: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `changed` each time what is kept of `kind`, or what is new of it, changes; while
        watched, it is read again once it is old. Returns how to stop."""
        watchers = self._watchers.setdefault(kind, [])
        watchers.append(changed)

        @callback
        def stop() -> None:
            watchers.remove(changed)

        return stop

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Follow the data coordinator's reads, from the one it has made; returns how to stop."""
        self._async_coordinator_read()
        return self._coordinator.async_add_listener(self._async_coordinator_read)

    @callback
    def _async_coordinator_read(self) -> None:
        data = self._coordinator.data
        # A coordinator whose first read failed has no data yet.
        if not data:
            return
        read_at = self._coordinator.read_at(MESSAGE_THREADS)
        threads = self._kept.get(THREADS)
        if read_at is not None and (threads is None or threads.read_at < read_at):
            read = self._client.get_message_threads
            self._kept[THREADS] = _Kept(data.message_threads, read_at, read, None)
            self._changed(THREADS)
        # The notifications are read anew: they tell what is new, and what appeared no longer does.
        appeared, self._appeared = self._appeared, {}
        notified = {
            POSTS: frozenset(
                post_id for note in data.notifications if note.notification_area == POST_AREA and (post_id := field_of(note, "post_id", int)) is not None
            ),
            ALBUMS: frozenset(
                album_id
                for note in data.notifications
                if note.notification_area in (ALBUM, GALLERY) and (album_id := field_of(note, "album_id", int)) is not None
            ),
        }
        due = {kind_of(key) for key, kept in self._kept.items() if self._watchers.get(kind_of(key)) and self._old(key, kept)}
        for kind, ids in notified.items():
            if self._notified.get(kind, ids) != ids and self._watchers.get(kind):
                due.add(kind)
            if self._notified.get(kind, ids) != ids or appeared.get(kind):
                self._changed(kind)
            self._notified[kind] = ids
        for kind in due:
            self._background(self._async_refresh_in_background(kind))

    async def _async_refresh_in_background(self, kind: str) -> None:
        try:
            await self.async_refresh(kind)
        except Exception as err:
            # Not raised, so that no traceback logs the access token its text may hold.
            _LOGGER.warning("Aula could not be read again for %s: %s", kind, error_text(err))

    def _old(self, key: str, kept: _Kept) -> bool:
        return dt_util.utcnow() - kept.read_at >= AGES[kind_of(key)]

    def _keep(self, key: str, value: Any, read: Callable[[], Awaitable[Any]], ids: Callable[[Any], frozenset[int]] | None) -> None:
        before = self._kept.get(key)
        if ids is not None and before is not None:
            self._appeared[kind_of(key)] = ids(value) - ids(before.value)
        self._kept[key] = _Kept(value, dt_util.utcnow(), read, ids)
        if before is None or before.value != value:
            self._changed(kind_of(key))

    def _changed(self, kind: str) -> None:
        for changed in list(self._watchers.get(kind, [])):
            changed()
