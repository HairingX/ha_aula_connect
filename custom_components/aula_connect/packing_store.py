"""An entry's standard of what to bring and its dated changes, as one list of rules, with the things
they name and the requests that made them, kept in a private store of its own."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any, TypedDict, cast

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from .const import DOMAIN, INSTITUTION_ZONE, institution_today
from .midnight import async_track_midnight
from .family_actions import InvalidError, NotFoundError
from .packing import (
    ICON,
    Change,
    Lesson,
    PackItem,
    Rule,
    Thing,
    Where,
    covering,
    day_pack,
    ends,
    kept,
    last_day,
    named_things,
    standard_applied,
    standard_from_options,
    standard_things,
    thing_key,
    used_things,
)
from .unsettled import OUTCOMES_KEPT

PREVIEW = "preview-"
"""How the id of a change only previewed begins."""

SAVE_DELAY = 1.0
"""Seconds a change waits before it is written, so that several are written at once."""

STORE_VERSION = 2
"""The version of the store's layout: the standard and its changes as one list of rules."""


class Requested(TypedDict):
    """A request that changed what is brought: the key of the user's call, what tells the command
    and the arguments it was sent with, when, and what it answered."""

    key: str
    digest: str
    at: str
    result: dict[str, Any]


class _Saved(TypedDict):
    rules: list[dict[str, Any]]
    things: list[Thing]
    requests: list[Requested]


type Checked = tuple[str, Where, str | None, str | None, str | None]
"""A change's `kind`, `where`, `thing`, `replaces` and `icon`, trimmed and checked."""


def _after(day: date | str | None) -> str | None:
    """The day after `day`, as ISO text; None for none."""
    if day is None:
        return None
    return ((date.fromisoformat(day) if isinstance(day, str) else day) + timedelta(days=1)).isoformat()


def _before(day: str | None) -> str | None:
    """The day before the ISO day `day`; None for none."""
    return None if day is None else (date.fromisoformat(day) - timedelta(days=1)).isoformat()


def _stored(rule: Rule | Change) -> dict[str, Any]:
    """`rule` as the store keeps it: the standard's without days, a change from `start` to the day
    before `end`, None until further notice."""
    if "reach" in rule:
        return {"id": rule["id"], "start": None, "end": None, **{name: value for name, value in rule.items() if name != "id"}}
    change = rule
    dated = {name: value for name, value in change.items() if name not in ("from", "to")}
    return {**dated, "start": change["from"], "end": _after(change["to"])}


def _split(rules: Iterable[Mapping[str, Any]]) -> tuple[list[Rule], list[Change]]:
    """The rules the store keeps, as the standard's and the changes."""
    standard = list[Rule]()
    changes = list[Change]()
    for rule in rules:
        if rule["start"] is None:
            standard.append({"id": rule["id"], "where": rule["where"], "things": rule["things"], "reach": rule["reach"], "children": rule["children"]})
        else:
            dated = {name: value for name, value in rule.items() if name not in ("start", "end")}
            changes.append(cast(Change, {**dated, "from": rule["start"], "to": _before(rule["end"])}))
    return standard, changes


def migrated(changes: Sequence[Mapping[str, Any]]) -> _Saved:
    """What version 1 of the store kept, the changes alone, as version 2 keeps it: each a dated
    rule, without its icon, which becomes the icon of the thing it brings, the change made last
    deciding, and without the key of the request that made it, which named no user."""
    things: dict[str, Thing] = {}
    for change in sorted(changes, key=lambda change: datetime.fromisoformat(change["created"])):
        thing, icon = change.get("thing"), change.get("icon")
        if thing and icon:
            things[thing_key(thing)] = {"name": thing, "icon": icon}
    rules = [
        _stored(cast(Change, {name: value for name, value in change.items() if name not in ("icon", "request")})) for change in changes
    ]
    return {"rules": rules, "things": list(things.values()), "requests": []}


class _Store(Store[_Saved]):
    """The store of an entry's rules, which brings what version 1 kept up to date."""

    async def _async_migrate_func(self, old_major_version: int, old_minor_version: int, old_data: Any) -> _Saved:
        if old_major_version == 1:
            return migrated(cast(list[dict[str, Any]], old_data))
        return cast(_Saved, old_data)


def _store(hass: HomeAssistant, entry_id: str) -> _Store:
    return _Store(hass, STORE_VERSION, f"{DOMAIN}.pack.{entry_id}", private=True)


async def async_forget(hass: HomeAssistant, entry_id: str) -> None:
    """Forget the rules of the entry `entry_id`, for good."""
    await _store(hass, entry_id).async_remove()


async def async_move_standard(hass: HomeAssistant, entry_id: str, things: Sequence[Mapping[str, Any]], packing: Sequence[Mapping[str, Any]]) -> None:
    """Keep the standard an entry's options kept, `things` and `packing`, in the entry's store,
    before the changes it holds, each thing with its icon from the options where they give one;
    where the store holds a standard already, as it does once moved, nothing is moved again."""
    store = _store(hass, entry_id)
    saved: _Saved = await store.async_load() or {"rules": [], "things": [], "requests": []}
    if any(rule["start"] is None for rule in saved["rules"]):
        return
    moved, rules = standard_from_options(things, packing)
    held = {thing_key(thing["name"]): thing for thing in saved["things"]}
    book = [{"name": thing["name"], "icon": thing["icon"] or held.get(thing_key(thing["name"]), thing)["icon"]} for thing in moved]
    known = {thing_key(thing["name"]) for thing in moved}
    book += [thing for thing in saved["things"] if thing_key(thing["name"]) not in known]
    await store.async_save({**saved, "rules": [*map(_stored, rules), *saved["rules"]], "things": cast(list[Thing], book)})


def _name(value: str | None) -> str | None:
    return value.strip() if value is not None and value.strip() else None


def _checked_icon(icon: str | None) -> str | None:
    """`icon` trimmed, None where blank.

    Raises:
        InvalidError: It is no icon of Material Design Icons.
    """
    icon = _name(icon)
    if icon is not None and not ICON.match(icon):
        raise InvalidError("pack_change_icon", "The icon is no mdi icon")
    return icon


def _checked(item: Mapping[str, Any]) -> Checked:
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


def _catalogued(things: Sequence[Thing], checked: Iterable[Checked]) -> list[Thing]:
    """`things` with each thing `checked` names that they lack, and the icon each of them brings
    with, where it brings one."""
    book: list[Thing] = [{"name": thing["name"], "icon": thing["icon"]} for thing in things]
    for _, where, thing, replaces, icon in checked:
        for name in (thing, replaces, where["name"] if where["kind"] == "thing" else None):
            if name is not None and all(thing_key(known["name"]) != thing_key(name) for known in book):
                book.append({"name": name, "icon": None})
        if thing is not None and icon is not None:
            for known in book:
                if thing_key(known["name"]) == thing_key(thing):
                    known["icon"] = icon
    return book


class PackingStore:
    """The standard of one entry and its changes, telling its listeners when either changes."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._store = _store(hass, entry_id)
        self._things: list[Thing] = []
        self._standard: list[Rule] = []
        self._changes: list[Change] = []
        self._requests: list[Requested] = []
        self._listeners: list[Callable[[], None]] = []

    @property
    def changes(self) -> list[dict[str, Any]]:
        """The changes kept, in the order they were made, as they are told."""
        return [self._shown(change) for change in self._changes]

    @property
    def standard(self) -> list[Rule]:
        """The standard's rules, in their order."""
        return list(self._standard)

    @property
    def things(self) -> list[Thing]:
        """The things the rules name, each with its icon or None."""
        return list(self._things)

    def _shown(self, change: Change, child: int | None = None) -> dict[str, Any]:
        """`change` as it is told: its children as `child_ids`, its days from `start` to the day
        before `end`, None until further notice, with `until`, the first day it no longer applies -
        to `child`, where given, else to any of its children - by its own end or where a later
        change of the same part takes over, the keys of the things it names, and the icon of the
        thing it brings, None where it has none."""
        last = last_day(self._changes, change) if child is None else ends(self._changes, change, child)
        return {
            "id": change["id"],
            "child_ids": change["children"],
            "start": change["from"],
            "end": _after(change["to"]),
            "until": _after(last),
            "kind": change["kind"],
            "where": change["where"],
            "thing": change["thing"],
            "thing_key": None if change["thing"] is None else thing_key(change["thing"]),
            "replaces": change["replaces"],
            "replaces_key": None if change["replaces"] is None else thing_key(change["replaces"]),
            "icon": self._icon(change["thing"]),
            "author": change["author"],
            "created": change["created"],
        }

    def _icon(self, name: str | None) -> str | None:
        if name is None:
            return None
        return next((thing["icon"] for thing in self._things if thing_key(thing["name"]) == thing_key(name)), None)

    async def async_load(self) -> None:
        """Read the rules kept, leaving out the changes ended long enough ago and the requests
        older than they are kept."""
        saved = await self._store.async_load()
        if saved is None:
            return
        standard, changes = _split(saved["rules"])
        self._standard = standard
        self._changes = kept(changes, institution_today())
        self._things = saved["things"]
        self._requests = saved["requests"]
        self._tidy()

    async def async_save(self) -> None:
        """Write the rules now, rather than after SAVE_DELAY."""
        await self._store.async_save(self._data())

    def _data(self) -> _Saved:
        return {"rules": [*map(_stored, self._standard), *map(_stored, self._changes)], "things": self._things, "requests": self._requests}

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` each time the standard or a change changes, until the returned callback."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Leave out the changes ended long enough ago, and the requests older than they are kept,
        each midnight, until the returned callback."""
        return async_track_midnight(self._hass, self._async_midnight)

    def request(self, key: str) -> Requested | None:
        """The request kept by `key`, the key of a user's call; None where none is, or where it is
        older than a request is kept."""
        oldest = dt_util.utcnow() - OUTCOMES_KEPT
        return next((request for request in self._requests if request["key"] == key and datetime.fromisoformat(request["at"]) >= oldest), None)

    def _tidy(self) -> None:
        """Forget the things no rule names, and the requests older than they are kept."""
        named = named_things(self._standard, self._changes)
        self._things = [thing for thing in _catalogued(self._things, self._named()) if thing_key(thing["name"]) in named]
        oldest = dt_util.utcnow() - OUTCOMES_KEPT
        self._requests = [request for request in self._requests if datetime.fromisoformat(request["at"]) >= oldest]

    def _named(self) -> list[Checked]:
        """What every rule names, as changes bringing it would, to keep a thing of each."""
        named: list[Checked] = []
        for rule in self._standard:
            named += [("add", rule["where"], thing, None, None) for thing in rule["things"]]
        named += [(change["kind"], change["where"], change["thing"], change["replaces"], None) for change in self._changes]
        return named

    @callback
    def _async_midnight(self, _: datetime) -> None:
        still = kept(self._changes, institution_today())
        ended, requests = len(still) != len(self._changes), len(self._requests)
        self._changes = still
        self._tidy()
        if ended:
            self._save_and_tell()
        elif len(self._requests) != requests:
            self._store.async_delay_save(self._data, SAVE_DELAY)

    def _tell(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _save_and_tell(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)
        self._tell()

    def _note(self, request: tuple[str, str] | None, result: dict[str, Any]) -> None:
        """Keep the request `request`, its key and its digest, as having answered `result`."""
        if request is not None:
            key, digest = request
            self._requests.append({"key": key, "digest": digest, "at": dt_util.utcnow().isoformat(), "result": result})

    @callback
    def async_add_many(
        self,
        children: Sequence[int],
        start: date,
        last: date | None,
        items: Sequence[Mapping[str, Any]],
        author: str | None,
        *,
        request: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Keep a change for each of `items` (`kind`, `where`, `thing`, `replaces` and `icon`, the
        icon given the thing it brings) for `children` from `start` to `last`, both included, or
        until further notice where `last` is None, and return them in order as they are told.

        All are kept or none, and the listeners are told once. The request `request`, its key and
        its digest, where given, is kept with them, in the same write.

        Raises:
            InvalidError: It ends before it starts; a change changes a thing or
                a subject without naming it, or the day naming something; it adds or replaces
                naming no thing to bring, or removes naming one; it replaces or removes naming
                nothing to take away, or adds naming something; its icon is no mdi icon, or it
                removes with one.
        """
        if last is not None and last < start:
            raise InvalidError("pack_change_period", "The change ends before it starts")
        checked = list(map(_checked, items))
        created = dt_util.utcnow().isoformat()
        changes: list[Change] = [
            {
                "id": ulid_now(),
                "children": list(dict.fromkeys(children)),
                "from": start.isoformat(),
                "to": None if last is None else last.isoformat(),
                "kind": kind,
                "where": where,
                "thing": thing,
                "replaces": replaces,
                "author": author,
                "created": created,
            }
            for kind, where, thing, replaces, _ in checked
        ]
        self._things = _catalogued(self._things, checked)
        self._changes.extend(changes)
        shown = [self._shown(change) for change in changes]
        self._note(request, {"changes": shown})
        self._save_and_tell()
        return shown

    @callback
    def async_update_standard(self, children: Sequence[int], items: Sequence[Mapping[str, Any]], *, request: tuple[str, str] | None = None) -> None:
        """Apply each of `items`, as `async_add_many` takes them, to the standard for each of
        `children` in turn, as `standard_applied` does, all or none; the changes kept are left as
        they are. The request `request`, where given, is kept with them, in the same write.

        Raises:
            InvalidError: As `async_add_many` raises it for a change.
        """
        checked = list(map(_checked, items))
        standard = self._standard
        for kind, where, thing, replaces, _ in checked:
            for child in dict.fromkeys(children):
                standard = standard_applied(standard, child, kind, where, thing, replaces)
        self._standard = standard
        self._things = _catalogued(self._things, checked)
        self._tidy()
        self._note(request, {})
        self._save_and_tell()

    @callback
    def async_set_icon(self, name: str, icon: str | None) -> Thing:
        """Give the thing `name`, whatever its capitals, the icon `icon`, or none where None,
        wherever it is brought, and return it; where it has that icon already, nothing is saved
        or told.

        Raises:
            NotFoundError: No rule names the thing.
            InvalidError: The icon is no mdi icon.
        """
        icon = _checked_icon(icon)
        thing = next((thing for thing in self._things if thing_key(thing["name"]) == thing_key(name)), None)
        if thing is None:
            raise NotFoundError("thing_not_found", "No such thing is brought", {"thing": name})
        if thing["icon"] != icon:
            thing["icon"] = icon
            self._save_and_tell()
        return {"name": thing["name"], "icon": thing["icon"]}

    @callback
    def async_delete(self, change_id: str) -> None:
        """Forget the change `change_id`; where none is kept, nothing is saved or told."""
        still = [change for change in self._changes if change["id"] != change_id]
        if len(still) != len(self._changes):
            self._changes = still
            self._tidy()
            self._save_and_tell()

    def preview(
        self, child: int, day: date, lessons: Sequence[Mapping[str, Any]], items: Sequence[Mapping[str, Any]], *, standard: bool = False
    ) -> tuple[list[PackItem], list[int]]:
        """What `child` would bring on `day` were `items` kept for it - as changes of that day made
        after every change kept, or applied to the standard where `standard` - and the indexes of
        those that would change nothing of it; nothing is kept.

        Args:
            lessons: The child's lessons of the day, each with its `start` as an ISO time, its
                `title` and its `status`.

        Raises:
            InvalidError: An item cannot be kept, as `async_add_many` says.
        """
        held = [Lesson(lesson["title"], lesson["status"]) for lesson in lessons]
        checked = list(map(_checked, items))
        created = dt_util.utcnow().isoformat()

        def pack(left_out: int | None) -> list[PackItem]:
            tried = [item for index, item in enumerate(checked) if index != left_out]
            things = _catalogued(self._things, tried)
            if standard:
                rules = self._standard
                for kind, where, thing, replaces, _ in tried:
                    rules = standard_applied(rules, child, kind, where, thing, replaces)
                return day_pack(things, rules, self._changes, child, day, held)
            dated: list[Change] = [
                {
                    "id": f"{PREVIEW}{index}",
                    "children": [child],
                    "from": day.isoformat(),
                    "to": day.isoformat(),
                    "kind": kind,
                    "where": where,
                    "thing": thing,
                    "replaces": replaces,
                    "author": None,
                    "created": created,
                }
                for index, (kind, where, thing, replaces, _) in enumerate(tried)
            ]
            tried_pack = day_pack(things, self._standard, [*self._changes, *dated], child, day, held)
            return [{**item, "change_ids": [found for found in item["change_ids"] if not found.startswith(PREVIEW)]} for item in tried_pack]

        found = pack(None)
        return found, [index for index in range(len(checked)) if pack(index) == found]

    def days(self, child: int, first: date, after: date, lessons: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """What `child` brings each day from `first` to the day before `after`, by its ISO day, as
        `pack`; the changes for the child that can apply on one of them, as they are told, as
        `changes`; the things the standard names in their order, each with its icon or None, as
        `things`; and the things the child's changes brought that the standard has not, as `used`.

        Args:
            lessons: The child's lessons of those days, each with its `start` as an ISO time, its
                `title` and its `status`.
        """
        held: dict[date, list[Lesson]] = {}
        for lesson in lessons:
            day = datetime.fromisoformat(lesson["start"]).astimezone(INSTITUTION_ZONE).date()
            held.setdefault(day, []).append(Lesson(lesson["title"], lesson["status"]))
        pack: dict[str, list[PackItem]] = {}
        day = first
        while day < after:
            pack[day.isoformat()] = day_pack(self._things, self._standard, self._changes, child, day, held.get(day, []))
            day += timedelta(days=1)
        changes = [self._shown(change, child) for change in covering(self._changes, child, first, after - timedelta(days=1))]
        # A thing of the standard keeps the icon set for it; a change bringing it chooses none.
        things = [
            {"name": thing["name"], "key": thing_key(thing["name"]), "icon": thing["icon"], "icon_settable": False}
            for thing in standard_things(self._things, self._standard)
        ]
        used = [{**thing, "key": thing_key(thing["name"]), "icon_settable": True} for thing in used_things(self._things, self._standard, self._changes, child)]
        return {"pack": pack, "changes": changes, "things": things, "used": used}
