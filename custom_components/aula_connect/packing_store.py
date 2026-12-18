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
from .family_actions import InvalidError, NotFoundError
from .packing import ICON, Change, Lesson, PackItem, Where, covering, day_pack, ends, kept, rename_changes, stored_standard, used_things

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


def _after(day: date | str | None) -> str | None:
    """The day after `day`, as ISO text; None for none."""
    if day is None:
        return None
    return ((date.fromisoformat(day) if isinstance(day, str) else day) + timedelta(days=1)).isoformat()


def _shown(change: Change, ended: date | None = None) -> dict[str, Any]:
    """`change` as it is told: its children as `child_ids`, its days from `start` to the day before
    `end`, None until further notice, with `ends`, the day after `ended`, where a later change ends
    it, and its icon, None where it has none; without the request it was made with, which is the
    store's own."""
    return {
        "id": change["id"],
        "child_ids": change["children"],
        "start": change["from"],
        "end": _after(change["to"]),
        "ends": _after(ended),
        "kind": change["kind"],
        "where": change["where"],
        "thing": change["thing"],
        "replaces": change["replaces"],
        "icon": change.get("icon"),
        "author": change["author"],
        "created": change["created"],
    }


def _checked_icon(icon: str | None) -> str | None:
    """`icon` trimmed, None where blank.

    Raises:
        InvalidError: It is no icon of Material Design Icons.
    """
    icon = _name(icon)
    if icon is not None and not ICON.match(icon):
        raise InvalidError("pack_change_icon", "The icon is no mdi icon")
    return icon


def _checked(item: Mapping[str, Any]) -> tuple[str, Where, str | None, str | None, str | None]:
    """The `kind`, `where`, `thing`, `replaces` and `icon` of the change `item`, trimmed.

    Raises:
        InvalidError: It changes a thing or a subject without naming it, or the day naming
            something; it adds or replaces naming no thing to bring, or removes naming one; it
            replaces or removes naming nothing to take away, or adds naming something; its icon is
            no mdi icon, or it removes with one.
    """
    kind, where = item["kind"], item["where"]
    where_name = _name(where.get("name"))
    if (where["kind"] == "day") != (where_name is None):
        raise InvalidError("pack_change_where", "A thing or a subject is named, and the day is not")
    thing, replaces = _name(item.get("thing")), _name(item.get("replaces"))
    if (kind == "remove") != (thing is None):
        raise InvalidError("pack_change_thing", "An addition or a replacement names the thing to bring, and a removal does not")
    if (kind == "add") != (replaces is None):
        raise InvalidError("pack_change_replaces", "A replacement or a removal names the thing taken away, and an addition does not")
    icon = _checked_icon(item.get("icon"))
    if icon is not None and thing is None:
        raise InvalidError("pack_change_icon", "A removal brings no thing to have an icon")
    return kind, {"kind": where["kind"], "name": where_name}, thing, replaces, icon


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
    def changes(self) -> list[dict[str, Any]]:
        """The changes kept, in the order they were made, as they are told."""
        return [_shown(change) for change in self._changes]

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
        *,
        icon: str | None = None,
        request: str | None = None,
    ) -> dict[str, Any]:
        """Keep one change, as `async_add_many` keeps several, and return it as it is told.

        Raises:
            InvalidError: As `async_add_many` raises it.
        """
        item = {"kind": kind, "where": where, "thing": thing, "replaces": replaces, "icon": icon}
        return self.async_add_many(children, start, end, [item], author, request=request)[0]

    @callback
    def async_add_many(
        self,
        children: Sequence[int],
        start: date,
        end: date | None,
        items: Sequence[Mapping[str, Any]],
        author: str | None,
        *,
        request: str | None = None,
    ) -> list[dict[str, Any]]:
        """Keep a change for each of `items` (`kind`, `where`, `thing`, `replaces` and `icon`, the
        icon of the thing it brings) for `children` from `start` to `end`, both included, or until
        further notice where `end` is None, and return them in order as they are told.

        All are kept or none: once every one is found valid, where changes made with the same
        `request` are kept, nothing is kept, saved or told, and those are returned; without
        `request`, the changes are always kept. The listeners are told once.

        Raises:
            InvalidError: It ends before it starts; a change changes a thing or
                a subject without naming it, or the day naming something; it adds or replaces
                naming no thing to bring, or removes naming one; it replaces or removes naming
                nothing to take away, or adds naming something; its icon is no mdi icon, or it
                removes with one.
        """
        if end is not None and end < start:
            raise InvalidError("pack_change_period", "The change ends before it starts")
        created = dt_util.utcnow().isoformat()
        changes: list[Change] = [
            {
                "id": ulid_now(),
                "children": list(dict.fromkeys(children)),
                "from": start.isoformat(),
                "to": None if end is None else end.isoformat(),
                "kind": kind,
                "where": where,
                "thing": thing,
                "replaces": replaces,
                "icon": icon,
                "author": author,
                "created": created,
            }
            for kind, where, thing, replaces, icon in map(_checked, items)
        ]
        if request is not None:
            if made := [earlier for earlier in self._changes if earlier.get("request") == request]:
                return [_shown(change) for change in made]
            for change in changes:
                change["request"] = request
        self._changes.extend(changes)
        self._save_and_tell()
        return [_shown(change) for change in changes]

    @callback
    def async_rename(self, old: str, new: str) -> None:
        """Rename the thing `old` to `new` wherever a change names it, whatever its capitals."""
        renamed = rename_changes(self._changes, old, new)
        if renamed != self._changes:
            self._changes = renamed
            self._save_and_tell()

    @callback
    def async_set_icon(self, change_id: str, icon: str | None) -> dict[str, Any]:
        """Give the thing the change `change_id` brings the icon `icon`, or none where None, and
        return the change; where it has that icon already, nothing is saved or told.

        Raises:
            NotFoundError: No change `change_id` is kept.
            InvalidError: The icon is no mdi icon, or the change brings no thing.
        """
        icon = _checked_icon(icon)
        change = next((change for change in self._changes if change["id"] == change_id), None)
        if change is None:
            raise NotFoundError("pack_change_not_found", "No such change is kept", {"change_id": change_id})
        if change["thing"] is None:
            raise InvalidError("pack_change_icon", "A removal brings no thing to have an icon")
        if change.get("icon") != icon:
            change["icon"] = icon
            self._save_and_tell()
        return _shown(change)

    @callback
    def async_delete(self, change_id: str) -> None:
        """Forget the change `change_id`; where none is kept, nothing is saved or told."""
        still = [change for change in self._changes if change["id"] != change_id]
        if len(still) != len(self._changes):
            self._changes = still
            self._save_and_tell()

    def preview(self, child: int, day: date, lessons: Sequence[Mapping[str, Any]], items: Sequence[Mapping[str, Any]]) -> tuple[list[PackItem], list[int]]:
        """What `child` would bring on `day` were `items` kept for it that day, made after every
        change kept, and the indexes of those that would change nothing of it; nothing is kept.

        Args:
            lessons: The child's lessons of the day, each with its `start` as an ISO time, its
                `title` and its `status`.

        Raises:
            InvalidError: An item cannot be kept, as `async_add_many` says.
        """
        held = [Lesson(lesson["title"], lesson["status"]) for lesson in lessons]
        created = dt_util.utcnow().isoformat()
        tried: list[Change] = [
            {
                "id": f"preview-{index}",
                "children": [child],
                "from": day.isoformat(),
                "to": day.isoformat(),
                "kind": kind,
                "where": where,
                "thing": thing,
                "replaces": replaces,
                "icon": icon,
                "author": None,
                "created": created,
            }
            for index, (kind, where, thing, replaces, icon) in enumerate(map(_checked, items))
        ]
        things, rules = self._standard
        pack = day_pack(things, rules, [*self._changes, *tried], child, day, held)
        idle = [
            index
            for index in range(len(tried))
            if day_pack(things, rules, [*self._changes, *tried[:index], *tried[index + 1 :]], child, day, held) == pack
        ]
        return pack, idle

    def days(self, child: int, first: date, after: date, lessons: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """What `child` brings each day from `first` to the day before `after`, by its ISO day, as
        `pack`; the changes for the child that can apply on one of them, as they are told, as
        `changes`; the standard's things in their order, each with its icon or None, as `things`;
        and the things the child's changes brought that the standard has not, as `used`.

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
            _shown(change, ends(self._changes, change, child))
            for change in covering(self._changes, child, first, after - timedelta(days=1))
        ]
        book = [{"name": thing["name"], "icon": thing.get("icon")} for thing in things]
        return {"pack": pack, "changes": changes, "things": book, "used": used_things(things, self._changes, child)}
