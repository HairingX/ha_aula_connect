"""What Aula notified of since the read before, found once for each item, and across restarts.

The notifications seen are remembered in a private store of the entry: what came while Home
Assistant was down is told at the next start, and what was there when the entry was first set up
never is.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import TypedDict

from aula_connect.api.models.module import AulaNotification
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .aula_data_coordinator import NOTIFICATIONS, AulaDataCoordinator
from .const import DOMAIN
from .notifications import Kind, event_type_of, ids_of, kind_of, things

_LOGGER = logging.getLogger(__name__)

SAVE_DELAY = 1.0
"""Seconds a change waits before it is written, so that several are written at once."""


class _Saved(TypedDict):
    seen: list[str]


def _store(hass: HomeAssistant, entry_id: str) -> Store[_Saved]:
    return Store(hass, 1, f"{DOMAIN}.notifications.{entry_id}", private=True)


async def async_forget(hass: HomeAssistant, entry_id: str) -> None:
    """Forget the notifications the entry `entry_id` has seen, for good."""
    await _store(hass, entry_id).async_remove()


@dataclass(frozen=True)
class Notified:
    """One item Aula notified of anew, or the new pictures and videos of one album, of one event type."""

    kind: Kind
    event_type: str
    """Aula's event type, in snake case."""
    notifications: tuple[AulaNotification, ...]


def _grouped(kind: Kind, event_type: str, notes: list[AulaNotification]) -> tuple[Kind, str, object]:
    """What new items are told as one by: the pictures of one album of one event type together,
    every other item alone."""
    album_id = ids_of(notes).album_id
    if kind is Kind.PICTURES and album_id is not None:
        return kind, event_type, album_id
    return kind, event_type, notes[0].twin_key


class NotificationEvents:
    """Finds, at each read of an entry's notifications, the items Aula notified of anew, and tells
    those of each kind to whoever listens for it."""

    def __init__(self, hass: HomeAssistant, entry_id: str, coordinator: AulaDataCoordinator) -> None:
        self._store = _store(hass, entry_id)
        self._coordinator = coordinator
        self._seen: set[str] | None = None
        self._listeners: dict[Kind, list[Callable[[list[Notified]], None]]] = {}

    async def async_load(self) -> None:
        """Read the notifications seen before; none were where the entry is new."""
        saved = await self._store.async_load()
        self._seen = None if saved is None else set(saved["seen"])

    async def async_save(self) -> None:
        """Write the notifications seen now, rather than after SAVE_DELAY."""
        if self._seen is not None:
            await self._store.async_save(self._saved())

    @callback
    def async_listen(self, kind: Kind, told: Callable[[list[Notified]], None]) -> CALLBACK_TYPE:
        """Call `told` with the items of `kind` notified anew at each read; returns how to stop."""
        listeners = self._listeners.setdefault(kind, [])
        listeners.append(told)

        @callback
        def stop() -> None:
            listeners.remove(told)

        return stop

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Take in the coordinator's read so far, then each read it makes; returns how to stop."""
        self._async_read()
        return self._coordinator.async_add_listener(self._async_read)

    def _saved(self) -> _Saved:
        return {"seen": sorted(self._seen or set[str]())}

    @callback
    def _async_read(self) -> None:
        coordinator = self._coordinator
        data = coordinator.data
        # A read that failed keeps the notifications of the one before, and tells nothing new.
        if not coordinator.last_update_success or not data or NOTIFICATIONS in data.unreadable:
            return
        found = things(data.notifications)
        if self._seen is not None:
            self._tell([notes for key, notes in found.items() if key not in self._seen])
        if set(found) != self._seen:
            self._seen = set(found)
            self._store.async_delay_save(self._saved, SAVE_DELAY)

    def _tell(self, new: list[list[AulaNotification]]) -> None:
        groups: dict[tuple[Kind, str, object], list[AulaNotification]] = {}
        for notes in new:
            kind = kind_of(notes[0])
            event_type = event_type_of(notes[0])
            if kind is None or event_type is None:
                _LOGGER.debug("A notification of an area or event type not known is told by no event")
                continue
            groups.setdefault(_grouped(kind, event_type, notes), []).extend(notes)
        told: dict[Kind, list[Notified]] = {}
        for (kind, event_type, _), notes in groups.items():
            told.setdefault(kind, []).append(Notified(kind, event_type, tuple(notes)))
        for kind, items in told.items():
            for listener in list(self._listeners.get(kind, [])):
                listener(items)
