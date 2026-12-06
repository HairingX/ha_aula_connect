"""An entry's standard of what to bring, from its options, and the changes made to it, kept in a
private store of its own."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry, ConfigEntryChange, ConfigEntryState
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from .const import DOMAIN
from .family_actions import InvalidError
from .packing import Change, Lesson, PackItem, covering, day_pack, ends, kept, overtaken, rename_changes, stored_standard

SAVE_DELAY = 1.0
"""Seconds a change waits before it is written, so that several are written at once."""


def _store(hass: HomeAssistant, entry_id: str) -> Store[list[Change]]:
    return Store(hass, 1, f"{DOMAIN}.pack.{entry_id}", private=True)


async def async_forget(hass: HomeAssistant, entry_id: str) -> None:
    """Forget the changes of the entry `entry_id`, for good."""
    await _store(hass, entry_id).async_remove()


async def async_rename(hass: HomeAssistant, entry: ConfigEntry, old: str, new: str) -> None:
    """Rename the thing `old` to `new` in the changes of the entry, loaded or not."""
    if entry.state is ConfigEntryState.LOADED:
        entry.runtime_data.packing.async_rename(old, new)
        return
    store = _store(hass, entry.entry_id)
    changes = await store.async_load() or []
    renamed = rename_changes(changes, old, new)
    if renamed != changes:
        await store.async_save(renamed)


def _name(value: str | None) -> str | None:
    return value.strip() if value is not None and value.strip() else None


def _same(one: Change, other: Change) -> bool:
    """Whether `one` and `other` change the same, whoever made either and whenever."""
    return set(one["children"]) == set(other["children"]) and all(
        one[field] == other[field] for field in ("from", "to", "kind", "where", "thing", "replaces")
    )


class PackingStore:
    """The standard of one entry and its changes, telling its listeners when either changes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._store = _store(hass, entry.entry_id)
        self._changes: list[Change] = []
        self._standard = stored_standard(entry.options)
        self._listeners: list[Callable[[], None]] = []

    @property
    def changes(self) -> list[Change]:
        """The changes kept, in the order they were made."""
        return list(self._changes)

    async def async_load(self) -> None:
        """Read the changes kept, leaving out those ended long enough ago."""
        self._changes = kept(await self._store.async_load() or [], dt_util.now().date())

    async def async_save(self) -> None:
        """Write the changes now, rather than after SAVE_DELAY."""
        await self._store.async_save(self._changes)

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` each time the standard or a change changes, until the returned callback."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Follow the options for the standard, and leave out the changes ended long enough ago
        each midnight, until the returned callback."""
        removers = [
            async_dispatcher_connect(self._hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entry_changed),
            async_track_time_change(self._hass, self._async_midnight, hour=0, minute=0, second=0),
        ]

        def remove() -> None:
            for remover in removers:
                remover()

        return remove

    @callback
    def _async_entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if change is ConfigEntryChange.UPDATED and entry.entry_id == self._entry.entry_id:
            standard = stored_standard(entry.options)
            if standard != self._standard:
                self._standard = standard
                self._tell()

    @callback
    def _async_midnight(self, _: datetime) -> None:
        still = kept(self._changes, dt_util.now().date())
        if len(still) != len(self._changes):
            self._changes = still
            self._save_and_tell()

    def _tell(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _save_and_tell(self) -> None:
        self._store.async_delay_save(lambda: self._changes, SAVE_DELAY)
        self._tell()

    @callback
    def async_add(
        self,
        children: Sequence[int],
        start: date,
        end: date | None,
        kind: str,
        where: Mapping[str, Any],
        thing: str | None,
        replaces: str | None,
        author: str | None,
    ) -> Change:
        """Keep a change for `children` from `start` to `end`, both included, or until further
        notice where `end` is None, and return it.

        Where the same change is kept already - for the same children, whatever their order, and
        the same names, whatever spaces surround them, whoever made it - and no later change of a
        part that can decide over it is kept for one of its children, so that keeping it again would
        change nothing, nothing is kept, saved or told, and the change kept is returned.

        Raises:
            InvalidError: It ends before it starts; it changes a thing or a subject without naming
                it, or the day naming something; it adds or replaces naming no thing to bring, or
                removes naming one; it replaces or removes naming nothing to take away, or adds
                naming something.
        """
        if end is not None and end < start:
            raise InvalidError("pack_change_period", "The change ends before it starts")
        where_name = _name(where.get("name"))
        if (where["kind"] == "day") != (where_name is None):
            raise InvalidError("pack_change_where", "A thing or a subject is named, and the day is not")
        thing, replaces = _name(thing), _name(replaces)
        if (kind == "remove") != (thing is None):
            raise InvalidError("pack_change_thing", "An addition or a replacement names the thing to bring, and a removal does not")
        if (kind == "add") != (replaces is None):
            raise InvalidError("pack_change_replaces", "A replacement or a removal names the thing taken away, and an addition does not")
        change: Change = {
            "id": ulid_now(),
            "children": list(dict.fromkeys(children)),
            "from": start.isoformat(),
            "to": None if end is None else end.isoformat(),
            "kind": kind,
            "where": {"kind": where["kind"], "name": where_name},
            "thing": thing,
            "replaces": replaces,
            "author": author,
            "created": dt_util.utcnow().isoformat(),
        }
        same = next((earlier for earlier in self._changes if _same(earlier, change) and not overtaken(self._changes, earlier)), None)
        if same is not None:
            return same
        self._changes.append(change)
        self._save_and_tell()
        return change

    @callback
    def async_rename(self, old: str, new: str) -> None:
        """Rename the thing `old` to `new` wherever a change names it, whatever its capitals."""
        renamed = rename_changes(self._changes, old, new)
        if renamed != self._changes:
            self._changes = renamed
            self._save_and_tell()

    @callback
    def async_delete(self, change_id: str) -> None:
        """Forget the change `change_id`; where none is kept, nothing is saved or told."""
        still = [change for change in self._changes if change["id"] != change_id]
        if len(still) != len(self._changes):
            self._changes = still
            self._save_and_tell()

    def days(self, child: int, first: date, after: date, lessons: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """What `child` brings each day from `first` to the day before `after`, by its ISO day, as
        `pack`; the changes for the child that can apply on one of them, each with the last day it
        can, as `changes`; and the standard's things in their order, each with its icon or None,
        as `things`.

        Args:
            lessons: The child's lessons of those days, each with its `start` as an ISO time, its
                `title` and its `status`.
        """
        held: dict[date, list[Lesson]] = {}
        for lesson in lessons:
            day = dt_util.as_local(datetime.fromisoformat(lesson["start"])).date()
            held.setdefault(day, []).append(Lesson(lesson["title"], lesson["status"]))
        things, rules = self._standard
        pack: dict[str, list[PackItem]] = {}
        day = first
        while day < after:
            pack[day.isoformat()] = day_pack(things, rules, self._changes, child, day, held.get(day, []))
            day += timedelta(days=1)
        changes = [
            {**change, "ends": None if (end := ends(self._changes, change, child)) is None else end.isoformat()}
            for change in covering(self._changes, child, first, after - timedelta(days=1))
        ]
        book = [{"name": thing["name"], "icon": thing.get("icon")} for thing in things]
        return {"pack": pack, "changes": changes, "things": book}
