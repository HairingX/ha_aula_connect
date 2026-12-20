"""What an entry remembers of a family between restarts: the days each child was sick, the thread
the family writes to its teachers in, the days it wrote there, what is important ticked at home,
what was ticked packed each day, the times and the name who fetched it each day was planned with in
Aula, the record of each date Aula's daily overview was dated to, and the dates a lesson was held.

Aula's daily comment and the location of the record of the institutions' today are kept in memory
alone, never on disk.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from typing import Any, TypedDict, cast

from aula_connect.api.models.aula_open_enums import DAILY_OVERVIEW_STATUS
from aula_connect.api.models.module import AulaPresenceStatus
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .child_day import Registration
from .const import DOMAIN, INSTITUTION_ZONE, institution_today

STORE_VERSION = 2

KEPT = timedelta(days=60)
"""How long a sick day, a day written, the thread written in, a tick, a day's things packed, a day
planned, a date's record and a date a lesson was held are remembered."""

SAVE_DELAY = 1.0
"""Seconds a change waits before it is written, so that several are written at once."""

CAME_OR_GONE = range(AulaPresenceStatus.PRESENT, AulaPresenceStatus.CHECKED_OUT + 1)
"""The statuses that say the child came, or came and went."""


class RememberedThread(TypedDict):
    """The thread the family last wrote to a child's teachers in, and when it was chosen."""

    id: int
    at: str


class PlannedDay(TypedDict):
    """The times a day was planned with, as "HH:MM", and the name who fetched the child; None where
    the plan names none."""

    entry: str | None
    exit: str | None
    by: str | None


class Used(TypedDict):
    """A time or a name used on the days remembered: how many days, and the last of them."""

    value: str
    count: int
    last_used: str


class Record(TypedDict):
    """A date's record as it is written: Aula's status as it sent it, the times as "HH:MM:SS", and
    when it was read."""

    status: str | int | float | bool
    check_in: str | None
    check_out: str | None
    read_at: str
    after_close: bool


class ChildMemory(TypedDict, total=False):
    """What is remembered of one child."""

    sick: list[str]
    wrote: list[str]
    thread: RememberedThread
    done: dict[str, str]
    """What is important ticked, by task id, each with its due day."""
    packed: dict[str, list[str]]
    """The things ticked packed, by their day, each by its key."""
    planned: dict[str, PlannedDay]
    """What each day was planned with, by its day."""
    records: dict[str, Record]
    """The record of each date, by its day."""
    held: list[str]
    """The dates a lesson was held."""


class FamilyData(TypedDict):
    """What an entry remembers."""

    held_since: str
    """Since when the dates a lesson was held are noted."""
    children: dict[str, ChildMemory]


def migrated(old: Mapping[str, Any], today: date) -> FamilyData:
    """What version 1 remembered, as version 2 keeps it: the undated times of coming and going are dropped."""
    children = {child: cast(ChildMemory, {key: value for key, value in kept.items() if key != "presence"}) for child, kept in old.items()}
    return {"held_since": today.isoformat(), "children": children}


def school_year_start(day: date) -> date:
    """The first of August that starts the school year `day` is in."""
    return date(day.year if day.month >= 8 else day.year - 1, 8, 1)


class _Store(Store[FamilyData]):
    async def _async_migrate_func(self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]) -> FamilyData:
        if old_major_version == 1:
            return migrated(old_data, institution_today())
        # Home Assistant then keeps what another minor version of this major version kept, as it is.
        raise NotImplementedError


def _time(value: str | None) -> time | None:
    return None if value is None else time.fromisoformat(value)


def _seconds(value: time | None) -> str | None:
    return None if value is None else value.strftime("%H:%M:%S")


class FamilyMemory:
    """The memory of one entry, kept in Home Assistant's storage, private to it."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = _Store(hass, STORE_VERSION, f"{DOMAIN}.family.{entry_id}", private=True)
        self._children: dict[str, ChildMemory] = {}
        self._held_since = institution_today()
        self._today: dict[int, Registration] = {}
        """The latest record of the institutions' today of each child, with its comment and location."""
        self._lookups: dict[int, str | None] = {}
        """Why the last look-up in Tabulex found each child cannot be reported sick."""
        self._listeners: list[Callable[[], None]] = []

    def _data(self) -> FamilyData:
        return {"held_since": self._held_since.isoformat(), "children": self._children}

    async def async_load(self) -> None:
        """Read what was remembered, forgetting what is older than KEPT."""
        saved = await self._store.async_load()
        if saved is None:
            await self._store.async_save(self._data())
        else:
            self._children = saved["children"]
            self._held_since = date.fromisoformat(saved["held_since"])
        self._prune(institution_today())

    async def async_save(self) -> None:
        """Write what is remembered now, rather than after SAVE_DELAY."""
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Forget everything, for good."""
        await self._store.async_remove()

    def _child(self, child_id: int) -> ChildMemory:
        return self._children.setdefault(str(child_id), {})

    def _save(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` each time what is remembered changes, until the returned callback."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _changed(self) -> None:
        self._save()
        for listener in list(self._listeners):
            listener()

    def _prune(self, today: date) -> None:
        oldest = (today - KEPT).isoformat()
        for child in self._children.values():
            if "sick" in child:
                child["sick"] = [day for day in child["sick"] if day >= oldest]
            if "wrote" in child:
                child["wrote"] = [day for day in child["wrote"] if day >= oldest]
            if "held" in child:
                child["held"] = [day for day in child["held"] if day >= oldest]
            if "done" in child:
                child["done"] = {task: due for task, due in child["done"].items() if due >= oldest}
            if "packed" in child:
                child["packed"] = {day: things for day, things in child["packed"].items() if day >= oldest}
            if "planned" in child:
                child["planned"] = {day: planned for day, planned in child["planned"].items() if day >= oldest}
            if "records" in child:
                child["records"] = {day: record for day, record in child["records"].items() if day >= oldest}
            if "thread" in child and datetime.fromisoformat(child["thread"]["at"]).astimezone(INSTITUTION_ZONE).date().isoformat() < oldest:
                del child["thread"]

    def note_sick(self, child_id: int, day: date) -> None:
        """Remember that the child was sick on `day`."""
        child = self._child(child_id)
        days = child.get("sick", [])
        if day.isoformat() not in days:
            child["sick"] = sorted([*days, day.isoformat()])
            self._prune(day)
            self._changed()

    def forget_sick(self, child_id: int, day: date) -> None:
        """Forget that the child was sick on `day`, as when the report is taken back."""
        child = self._child(child_id)
        days = child.get("sick", [])
        if day.isoformat() in days:
            child["sick"] = [found for found in days if found != day.isoformat()]
            self._changed()

    def was_sick(self, child_id: int, day: date) -> bool:
        """Whether the child is remembered as sick on `day`."""
        return day.isoformat() in self._child(child_id).get("sick", [])

    def sick_days(self, child_id: int) -> frozenset[date]:
        """The dates the child is remembered as sick."""
        return frozenset(date.fromisoformat(day) for day in self._child(child_id).get("sick", []))

    def note_lookup(self, child_id: int, block: str | None) -> None:
        """Keep, until the next, why the last look-up in Tabulex found the child cannot be reported sick; None where it can."""
        if self._lookups.get(child_id) != block or child_id not in self._lookups:
            self._lookups[child_id] = block
            for listener in list(self._listeners):
                listener()

    def lookup(self, child_id: int) -> str | None:
        """Why the last look-up in Tabulex found the child cannot be reported sick; None where it can, or none was made."""
        return self._lookups.get(child_id)

    def note_wrote(self, child_id: int, thread_id: int, at: datetime) -> None:
        """Remember that the family wrote in `thread_id` about the child, and that thread as the child's."""
        child = self._child(child_id)
        child["thread"] = {"id": thread_id, "at": at.isoformat()}
        days = child.get("wrote", [])
        day = at.astimezone(INSTITUTION_ZONE).date()
        if day.isoformat() not in days:
            child["wrote"] = sorted([*days, day.isoformat()])
            self._prune(day)
        self._changed()

    def wrote_on(self, child_id: int, day: date) -> bool:
        """Whether the family wrote about the child on `day` through Home Assistant."""
        return day.isoformat() in self._child(child_id).get("wrote", [])

    def wrote_days(self, child_id: int) -> frozenset[date]:
        """The dates the family wrote about the child through Home Assistant."""
        return frozenset(date.fromisoformat(day) for day in self._child(child_id).get("wrote", []))

    def thread(self, child_id: int) -> RememberedThread | None:
        """The thread remembered for the child; None where none is."""
        return self._child(child_id).get("thread")

    def note_registration(self, child_id: int, registration: Registration) -> None:
        """Keep `registration` as the record of its date, but where a status 0 read at or after the
        close would replace a record that says the child came or went."""
        child = self._child(child_id)
        day = registration.day.isoformat()
        records = child.get("records", {})
        kept = records.get(day)
        if registration.status == AulaPresenceStatus.NOT_PRESENT and registration.after_close and kept is not None and DAILY_OVERVIEW_STATUS.read(kept["status"]) in CAME_OR_GONE:
            return
        before = self._today.get(child_id)
        if registration.day == institution_today():
            self._today[child_id] = registration
        record: Record = {
            "status": registration.status.value,
            "check_in": _seconds(registration.check_in),
            "check_out": _seconds(registration.check_out),
            "read_at": registration.read_at.isoformat(),
            "after_close": registration.after_close,
        }
        child["records"] = {**records, day: record}
        self._prune(registration.day)
        same = kept is not None and {**kept, "read_at": ""} == {**record, "read_at": ""}
        shown = (None, None) if before is None or before.day != registration.day else (before.comment, before.location)
        if same and shown == (registration.comment, registration.location):
            self._save()
        else:
            self._changed()

    def records(self, child_id: int) -> dict[date, Registration]:
        """The record of each date of the child; only the institutions' today's with its comment and location."""
        found = {
            date.fromisoformat(day): Registration(
                date.fromisoformat(day),
                DAILY_OVERVIEW_STATUS.read(kept["status"]),
                _time(kept["check_in"]),
                _time(kept["check_out"]),
                None,
                None,
                datetime.fromisoformat(kept["read_at"]),
                kept["after_close"],
            )
            for day, kept in self._child(child_id).get("records", {}).items()
        }
        today = self._today.get(child_id)
        if today is not None and today.day == institution_today() and today.day in found and found[today.day].read_at == today.read_at:
            found[today.day] = today
        return found

    def note_held(self, child_id: int, day: date) -> None:
        """Remember that a lesson of the child was held on `day`."""
        child = self._child(child_id)
        days = child.get("held", [])
        if day.isoformat() not in days:
            child["held"] = sorted([*days, day.isoformat()])
            self._prune(day)
            self._changed()

    def held(self, child_id: int) -> frozenset[date]:
        """The dates a lesson of the child is remembered as held."""
        return frozenset(date.fromisoformat(day) for day in self._child(child_id).get("held", []))

    @property
    def held_since(self) -> date:
        """Since when the dates a lesson was held are noted."""
        return self._held_since

    def ticked(self, child_id: int) -> set[str]:
        """The ids of the child's important tasks ticked at home."""
        return set(self._child(child_id).get("done", {}))

    def tick(self, child_id: int, task_id: str, due: date, done: bool) -> None:
        """Tick the child's important task `task_id`, due on `due`, or take the tick back; the
        listeners are told only of a change."""
        child = self._child(child_id)
        before = child.get("done", {})
        ticked = dict(before)
        if done:
            ticked[task_id] = due.isoformat()
        else:
            ticked.pop(task_id, None)
        if ticked != before:
            child["done"] = ticked
            self._prune(institution_today())
            self._changed()

    def packed(self, child_id: int, day: date) -> set[str]:
        """The keys of the things ticked packed for the child's `day`."""
        return set(self._child(child_id).get("packed", {}).get(day.isoformat(), []))

    def tick_packed(self, child_id: int, day: date, thing: str, done: bool) -> None:
        """Tick the thing keyed `thing` packed for the child's `day`, or take the tick back; the
        listeners are told only of a change."""
        child = self._child(child_id)
        before = child.get("packed", {})
        things = set(before.get(day.isoformat(), []))
        if (thing in things) == done:
            return
        things = things | {thing} if done else things - {thing}
        packed = {found: kept for found, kept in before.items() if found != day.isoformat()}
        if things:
            packed[day.isoformat()] = sorted(things)
        child["packed"] = packed
        self._prune(institution_today())
        self._changed()

    def note_planned(self, child_id: int, start: date, end: date, days: Mapping[date, PlannedDay]) -> None:
        """Remember what the child's days from `start` to `end`, both included, are planned with in
        Aula: `days`, the others planned with nothing."""
        child = self._child(child_id)
        before = child.get("planned", {})
        planned = {day: kept for day, kept in before.items() if not start.isoformat() <= day <= end.isoformat()}
        planned.update({day.isoformat(): kept for day, kept in days.items()})
        child["planned"] = planned
        self._prune(institution_today())
        if child["planned"] != before:
            self._save()

    def often(self, child_id: int) -> dict[str, list[Used]]:
        """The child's times of coming and going and the names who fetched it on the days
        remembered, each with how many days it was used and the last of them, used most first,
        then last used first."""
        planned = sorted(self._child(child_id).get("planned", {}).items(), reverse=True)

        def most(values: list[tuple[str, str | None]]) -> list[Used]:
            counted = Counter(value for _, value in values if value is not None)
            last = dict[str, str]()
            for day, value in values:
                if value is not None:
                    last.setdefault(value, day)
            # Counter keeps the order first seen, the days newest first, for those used as often.
            ordered = sorted(counted.items(), key=lambda item: -item[1])
            return [{"value": value, "count": count, "last_used": last[value]} for value, count in ordered]

        return {
            "entry": most([(day, kept["entry"]) for day, kept in planned]),
            "exit": most([(day, kept["exit"]) for day, kept in planned]),
            "picked_up_by": most([(day, kept["by"]) for day, kept in planned]),
        }

