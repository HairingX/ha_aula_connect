"""A child's planned coming and going in Aula's presence module, who may fetch it, its
institution's hours and closed days and its vacations, read from Aula only while subscribed to and
kept in memory alone.

What is kept of a child is read when it is first subscribed to and older than PLANS_INTERVAL,
every PLANS_INTERVAL while it is subscribed to, and again after a change made through Aula Connect. Of it, only
the times and the name who fetches the child that each day read was planned with are written to
disk, by the family's memory, to tell those used most.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging

from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import (
    AulaChildProfile,
    AulaClosedDay,
    AulaOpeningDay,
    AulaPickupResponsibles,
    AulaPickupSuggestion,
    AulaPresenceActivityType,
    AulaPresenceConfiguration,
    AulaPresenceModuleType,
    AulaPresencePlan,
    AulaVacation,
)
from aula_connect.client import AulaClient
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .aula_data_coordinator import AulaDataCoordinator
from .child_day import clock
from .const import DOMAIN
from .enums import EXIT_TYPE, EXIT_TYPE_OF, REPEAT_OF
from .family import FamilyMemory, PlannedDay
from .read_failures import ReadFailures

_LOGGER = logging.getLogger(__name__)

PLAN_DAYS = 21
"""The most days the plans are asked for at once."""

PLANS_INTERVAL = timedelta(minutes=15)
"""How old what is kept of a child's coming and going may be while it is subscribed to."""

PLAN_TYPES = EXIT_TYPE
"""Each way home a plan can name, by its name in the websocket API."""

PLAN_SCOPES = ("day", "series")
"""What saving a day of a series changes: the day alone, or the series from it."""

def monday_of(day: date) -> date:
    """The Monday of the week `day` is in."""
    return day - timedelta(days=day.weekday())


def weeks_of(start: date, end: date) -> list[date]:
    """The Mondays of the weeks from `start` to the day before `end`."""
    first = monday_of(start)
    return [first + timedelta(days=offset) for offset in range(0, (end - first).days, 7)]


def supported(plan: AulaPresencePlan) -> bool:
    """Whether the API names the plan's way home and its repeat, or the plan names none."""
    known_way = plan.activity_type is None or plan.activity_type in EXIT_TYPE_OF
    return known_way and (plan.repeat_pattern is None or plan.repeat_pattern in REPEAT_OF)


def planned_day(plan: AulaPresencePlan) -> PlannedDay:
    """The times a plan names, and the name who fetches the child where it is fetched."""
    fetched = plan.activity_type == AulaPresenceActivityType.PICKED_UP_BY
    return {"entry": clock(plan.entry_time), "exit": clock(plan.exit_time), "by": plan.exit_with if fetched else None}


def fields_of(configuration: AulaPresenceConfiguration | None) -> dict[str, bool]:
    """Which of a plan's times the guardian may set."""
    if configuration is None:
        return {"entry": False, "exit": False, "spare_time": False}
    return {
        "entry": configuration.editable(AulaPresenceModuleType.DROP_OFF_TIME),
        "exit": configuration.editable(AulaPresenceModuleType.PICKUP_TIMES),
        "spare_time": configuration.editable(AulaPresenceModuleType.SPARE_TIME_ACTIVITY),
    }


@dataclass
class KeptWeek:
    """A child's plans and its institution's hours of one week, Monday to Sunday."""

    read_at: datetime
    plans: list[AulaPresencePlan]
    opening: list[AulaOpeningDay]


COMING_AND_GOING = "coming and going"
"""What reading a child's coming and going is called among the reads that failed."""


@dataclass
class KeptChild:
    """What is kept of one child."""

    read_at: datetime | None = None
    """When the parts that are no week's were read; None where they have not been."""
    failed_at: datetime | None = None
    """When a read last failed; None where the last one did not."""
    error: UpdateFailed | None = None
    """Why the last read failed; None where it did not."""
    configuration: AulaPresenceConfiguration | None = None
    pickup: AulaPickupResponsibles | None = None
    vacations: list[AulaVacation] = field(default_factory=lambda: list[AulaVacation]())
    closed: list[AulaClosedDay] = field(default_factory=lambda: list[AulaClosedDay]())
    weeks: dict[date, KeptWeek] = field(default_factory=lambda: dict[date, KeptWeek]())
    subscribed: dict[date, int] = field(default_factory=lambda: dict[date, int]())
    """How many subscriptions there are to each week, by its Monday."""
    listeners: list[CALLBACK_TYPE] = field(default_factory=lambda: list[CALLBACK_TYPE]())
    changes: int = 0
    """How many changes made through Aula Connect have touched the child."""

    def subscribed_weeks(self) -> list[date]:
        return [monday for monday, subscribers in self.subscribed.items() if subscribers]


class PresencePlans:
    """The children's planned coming and going, who may fetch them, and what keeps a day from
    being planned, read from Aula while subscribed to and kept in memory."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: AulaClient, data: AulaDataCoordinator, memory: FamilyMemory
    ) -> None:
        self._hass = hass
        self._memory = memory
        self._entry = entry
        self._client = client
        self._data = data
        self._children = dict[int, KeptChild]()
        self._lock = asyncio.Lock()
        self._due: CALLBACK_TYPE | None = None
        self.failures = ReadFailures()
        """The latest failure of each child's read, the child never named."""

    def kept(self, child_id: int) -> KeptChild | None:
        """What is kept of the child; None where nothing is."""
        return self._children.get(child_id)

    def suggestion(self, suggestion_id: int) -> AulaPickupSuggestion | None:
        """The name saved to fetch a child that has the id, among those kept; None where none has."""
        return next(
            (
                other
                for kept in self._children.values()
                if kept.pickup is not None
                for other in kept.pickup.suggestions
                if other.id == suggestion_id
            ),
            None,
        )

    @callback
    def async_listen(self, child_id: int, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `update` when what is kept of the child changes, until the returned callback is
        called, without subscribing to any of its weeks."""
        return self.async_subscribe(child_id, (), update)

    @callback
    def async_subscribe(self, child_id: int, weeks: Iterable[date], update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Count the child's `weeks` as subscribed to, and call `update` when what is kept of the child
        changes, until the returned callback is called."""
        kept = self._children.setdefault(child_id, KeptChild())
        subscribed = list(weeks)
        for monday in subscribed:
            kept.subscribed[monday] = kept.subscribed.get(monday, 0) + 1
        kept.listeners.append(update)

        @callback
        def unsubscribe() -> None:
            for monday in subscribed:
                kept.subscribed[monday] -= 1
            kept.listeners.remove(update)
            self._async_schedule()

        return unsubscribe

    async def async_fresh(self, child: AulaChildProfile, weeks: Sequence[date]) -> None:
        """Read what of the child and its `weeks` is not read or older than PLANS_INTERVAL.

        Raises:
            UpdateFailed: Something of it has never been read, and could not be.
        """
        await self._async_read(child, weeks, PLANS_INTERVAL)
        kept = self._children[child.id]
        if kept.error is not None and (kept.read_at is None or any(monday not in kept.weeks for monday in weeks)):
            raise kept.error

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Read what is subscribed to of the children at an interval, by the children the data coordinator
        last read, until the returned callback is called."""
        stop_listening = self._data.async_add_listener(self._async_schedule)

        @callback
        def stop() -> None:
            stop_listening()
            self.async_stop()

        return stop

    @callback
    def async_changed(self, child_ids: Iterable[int]) -> None:
        """Forget what is kept of the children, and read what of it is subscribed to again,
        in the background, as a change made through Aula Connect touched it."""
        for child_id in child_ids:
            kept = self._children.get(child_id)
            if kept is None:
                continue
            kept.changes += 1
            subscribed = kept.subscribed_weeks()
            kept.weeks = {monday: week for monday, week in kept.weeks.items() if monday in subscribed}
            child = next((found for found in self._data.data.children if found.id == child_id), None)
            if not subscribed or child is None:
                kept.read_at = None
                kept.weeks.clear()
                continue
            self._entry.async_create_background_task(
                self._hass, self._async_read(child, subscribed, timedelta(0)), "aula_connect presence plans", eager_start=False
            )

    @callback
    def async_stop(self) -> None:
        """Stop reading at an interval."""
        if self._due is not None:
            self._due()
            self._due = None

    async def _async_read(self, child: AulaChildProfile, weeks: Sequence[date], older_than: timedelta) -> None:
        """Read what of the child and its `weeks` was read `older_than` ago or more, or not at all,
        and keep it where all of it could be read; else keep what was read before."""
        async with self._lock:
            kept = self._children.setdefault(child.id, KeptChild())
            changes = kept.changes
            now = dt_util.utcnow()
            # What is no longer subscribed to is kept only while it would not be read again.
            kept.weeks = {
                monday: week for monday, week in kept.weeks.items() if kept.subscribed.get(monday) or now - week.read_at < PLANS_INTERVAL
            }
            parts: tuple[list[AulaPresenceConfiguration], list[AulaPickupResponsibles], list[AulaVacation], list[AulaClosedDay]] | None = None
            read = dict[date, tuple[list[AulaPresencePlan], list[AulaOpeningDay]]]()
            try:
                if kept.read_at is None or now - kept.read_at >= older_than:
                    parts = (
                        await self._client.get_presence_configurations([child]),
                        await self._client.get_pickup_responsibles([child]),
                        await self._client.get_vacations([child]),
                        await self._client.get_closed_days([child]),
                    )
                for monday in weeks:
                    week = kept.weeks.get(monday)
                    if week is None or now - week.read_at >= older_than:
                        sunday = monday + timedelta(days=6)
                        read[monday] = (
                            await self._client.get_presence_plans([child], monday, sunday),
                            await self._client.get_opening_hours([child], monday, sunday),
                        )
            except AulaCredentialError:
                self._entry.async_start_reauth(self._hass)
                kept.failed_at = now
                kept.error = UpdateFailed(translation_domain=DOMAIN, translation_key="login_expired")
                parts, read = None, {}
            except Exception as err:
                # Not raised, so that no traceback logs the access token its text may hold.
                text = self.failures.failed(COMING_AND_GOING, err, child.id)
                _LOGGER.warning("Aula could not be read for a child's coming and going: %s", text)
                kept.failed_at = now
                kept.error = UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": text})
                parts, read = None, {}
            else:
                self.failures.read(COMING_AND_GOING, child.id)
                kept.failed_at = kept.error = None
            # What a change made meanwhile may have outdated is kept, but due to be read again.
            read_at = now if kept.changes == changes else now - PLANS_INTERVAL
            if parts is not None:
                configurations, pickup, vacations, closed = parts
                kept.configuration = next((found for found in configurations if found.child_id == child.id), None)
                kept.pickup = next((found for found in pickup if found.child_id == child.id), None)
                kept.vacations = [found for found in vacations if found.child_id == child.id]
                kept.closed = [found for found in closed if found.institution_code == child.institution_code]
                kept.read_at = read_at
            for monday, (plans, opening) in read.items():
                own = [found for found in plans if found.child_id == child.id]
                kept.weeks[monday] = KeptWeek(
                    read_at,
                    own,
                    [found for found in opening if found.institution_code == child.institution_code],
                )
                # A day on vacation was planned, but not used.
                days = {found.day: planned_day(found) for found in own if not found.on_vacation}
                self._memory.note_planned(child.id, monday, monday + timedelta(days=6), days)
        if parts is not None or read:
            for listener in list(kept.listeners):
                listener()
        self._async_schedule()

    def _next_read(self, kept: KeptChild) -> datetime | None:
        """When what is subscribed to of a child is next due; None where nothing is."""
        subscribed = kept.subscribed_weeks()
        if not subscribed:
            return None
        read = [kept.read_at, *(kept.weeks[monday].read_at if monday in kept.weeks else None for monday in subscribed)]
        oldest = min((at for at in read if at is not None), default=None)
        due = dt_util.utcnow() if oldest is None or None in read else oldest + PLANS_INTERVAL
        # A read that failed is not tried again before the interval, so that an Aula out of reach is not asked on and on.
        return due if kept.failed_at is None else max(due, kept.failed_at + PLANS_INTERVAL)

    @callback
    def _async_schedule(self) -> None:
        """Read again when what is subscribed to is next due."""
        self.async_stop()
        listed = {child.id for child in self._data.data.children}
        due = [at for child_id, kept in self._children.items() if child_id in listed and (at := self._next_read(kept)) is not None]
        if due:
            delay = max(min(due) - dt_util.utcnow(), timedelta(0))
            self._due = async_call_later(self._hass, delay, HassJob(self._async_due_now, cancel_on_shutdown=True))

    @callback
    def _async_due_now(self, _: datetime) -> None:
        self._due = None
        now = dt_util.utcnow()
        started = False
        for child_id, kept in self._children.items():
            due = self._next_read(kept)
            child = next((found for found in self._data.data.children if found.id == child_id), None)
            if due is None or due > now or child is None:
                continue
            started = True
            self._entry.async_create_background_task(
                self._hass, self._async_read(child, kept.subscribed_weeks(), PLANS_INTERVAL), "aula_connect presence plans", eager_start=False
            )
        # Each read sets the timer again when it ends; a timer that fired early is set again here.
        if not started:
            self._async_schedule()
