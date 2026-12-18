"""What an entry remembers of a family between restarts: the days each child was sick, the thread
the family writes to its teachers in, the days it wrote there, what is important ticked at home,
what was ticked packed each day, the times and the name who fetched it each day was planned with in
Aula, and when it came and went each day, as Aula told it that day."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from typing import TypedDict

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

KEPT = timedelta(days=60)
"""How long a sick day, a day written, the thread written in, a tick, a day's things packed, a day
planned and a day's coming and going are remembered."""

SAVE_DELAY = 1.0
"""Seconds a change waits before it is written, so that several are written at once."""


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


class PresenceDay(TypedDict):
    """When a child came and went on a day, as "HH:MM", as Aula told it that day; None where it
    told none."""

    check_in: str | None
    check_out: str | None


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
    presence: dict[str, PresenceDay]
    """When the child came and went, by its day."""


def previous_school_day(day: date) -> date:
    """The weekday before `day`; holidays are not known here, and are counted as school days."""
    before = day - timedelta(days=1)
    while before.weekday() >= 5:
        before -= timedelta(days=1)
    return before


def school_year_start(day: date) -> date:
    """The first of August that starts the school year `day` is in."""
    return date(day.year if day.month >= 8 else day.year - 1, 8, 1)


class FamilyMemory:
    """The memory of one entry, kept in Home Assistant's storage, private to it."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, ChildMemory]] = Store(hass, 1, f"{DOMAIN}.family.{entry_id}", private=True)
        self._children: dict[str, ChildMemory] = {}
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        """Read what was remembered, forgetting what is older than KEPT."""
        self._children = await self._store.async_load() or {}
        self._prune(dt_util.now().date())

    async def async_save(self) -> None:
        """Write what is remembered now, rather than after SAVE_DELAY."""
        await self._store.async_save(self._children)

    async def async_remove(self) -> None:
        """Forget everything, for good."""
        await self._store.async_remove()

    def _child(self, child_id: int) -> ChildMemory:
        return self._children.setdefault(str(child_id), {})

    def _save(self) -> None:
        self._store.async_delay_save(lambda: self._children, SAVE_DELAY)

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` each time a tick changes, until the returned callback."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _ticked(self) -> None:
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
            if "done" in child:
                child["done"] = {task: due for task, due in child["done"].items() if due >= oldest}
            if "packed" in child:
                child["packed"] = {day: things for day, things in child["packed"].items() if day >= oldest}
            if "planned" in child:
                child["planned"] = {day: planned for day, planned in child["planned"].items() if day >= oldest}
            if "presence" in child:
                child["presence"] = {day: came for day, came in child["presence"].items() if day >= oldest}
            if "thread" in child and dt_util.as_local(datetime.fromisoformat(child["thread"]["at"])).date().isoformat() < oldest:
                del child["thread"]

    def note_sick(self, child_id: int, day: date) -> None:
        """Remember that the child was sick on `day`."""
        child = self._child(child_id)
        days = child.get("sick", [])
        if day.isoformat() not in days:
            child["sick"] = sorted([*days, day.isoformat()])
            self._prune(day)
            self._save()

    def forget_sick(self, child_id: int, day: date) -> None:
        """Forget that the child was sick on `day`, as when the report is taken back."""
        child = self._child(child_id)
        days = child.get("sick", [])
        if day.isoformat() in days:
            child["sick"] = [found for found in days if found != day.isoformat()]
            self._save()

    def was_sick(self, child_id: int, day: date) -> bool:
        """Whether the child is remembered as sick on `day`."""
        return day.isoformat() in self._child(child_id).get("sick", [])

    def sick_since(self, child_id: int, today: date, sick_today: bool) -> date | None:
        """The first school day of the child's sickness that goes on to today or the school day before.

        None where the child is sick neither today nor on the previous school day.
        """
        day = today if sick_today else previous_school_day(today)
        if day != today and not self.was_sick(child_id, day):
            return None
        first = day
        while self.was_sick(child_id, previous_school_day(first)):
            first = previous_school_day(first)
        return first

    def note_wrote(self, child_id: int, thread_id: int, at: datetime) -> None:
        """Remember that the family wrote in `thread_id` about the child, and that thread as the child's."""
        child = self._child(child_id)
        child["thread"] = {"id": thread_id, "at": at.isoformat()}
        days = child.get("wrote", [])
        day = dt_util.as_local(at).date()
        if day.isoformat() not in days:
            child["wrote"] = sorted([*days, day.isoformat()])
            self._prune(day)
        self._save()

    def wrote_on(self, child_id: int, day: date) -> bool:
        """Whether the family wrote about the child on `day` through Home Assistant."""
        return day.isoformat() in self._child(child_id).get("wrote", [])

    def thread(self, child_id: int) -> RememberedThread | None:
        """The thread remembered for the child; None where none is."""
        return self._child(child_id).get("thread")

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
            self._prune(dt_util.now().date())
            self._ticked()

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
        self._prune(dt_util.now().date())
        self._ticked()

    def note_planned(self, child_id: int, start: date, end: date, days: Mapping[date, PlannedDay]) -> None:
        """Remember what the child's days from `start` to `end`, both included, are planned with in
        Aula: `days`, the others planned with nothing."""
        child = self._child(child_id)
        before = child.get("planned", {})
        planned = {day: kept for day, kept in before.items() if not start.isoformat() <= day <= end.isoformat()}
        planned.update({day.isoformat(): kept for day, kept in days.items()})
        child["planned"] = planned
        self._prune(dt_util.now().date())
        if child["planned"] != before:
            self._save()

    def note_presence(self, child_id: int, day: date, check_in: time | None, check_out: time | None) -> None:
        """Remember when the child came and went on `day`, as Aula tells it on that day; where it
        tells neither, the day is forgotten."""
        child = self._child(child_id)
        before = child.get("presence", {})
        came = dict(before)
        if check_in is None and check_out is None:
            came.pop(day.isoformat(), None)
        else:
            came[day.isoformat()] = {"check_in": _clock(check_in), "check_out": _clock(check_out)}
        if came != before:
            child["presence"] = came
            self._prune(day)
            self._save()

    def presence(self, child_id: int, day: date) -> PresenceDay | None:
        """When the child came and went on `day`; None where nothing is remembered of it."""
        return self._child(child_id).get("presence", {}).get(day.isoformat())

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


def _clock(value: time | None) -> str | None:
    return None if value is None else value.strftime("%H:%M")
