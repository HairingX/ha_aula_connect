"""A child's planned coming and going in Aula's presence module, who may fetch it, its
institution's hours and closed days, its vacations and its calendar, read from Aula only while
subscribed to and kept in memory alone.

What is kept of a child is read when it is first subscribed to and older than PLANS_INTERVAL,
every PLANS_INTERVAL while it is subscribed to, and again after a change made through Aula Connect. Of it, only
the times and the name who fetches the child that each day read was planned with are written to
disk, by the family's memory, to tell those used most.

The calendar of the child's institution profile is kept by week, one for every reader of the
child, read when the calendar coordinator has read the profile anew since, and once a day. The
hours and calendar of the weeks ahead that a run of days off reaches are kept apart from the
plans, read once a day while a reader of the child's days holds them, and kept PLANS_INTERVAL
after the last one lets go of them, never once their week has gone by.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging

from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.module import (
    AulaCalendarEvent,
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

from .aula_calendar_coordinator import AulaCalendarCoordinator
from .aula_data_coordinator import AulaDataCoordinator
from .child_day import clock
from .const import DOMAIN, INSTITUTION_ZONE, institution_midnight
from .enums import EXIT_TYPE, EXIT_TYPE_OF, REPEAT_OF
from .family import FamilyMemory, PlannedDay
from .periods import async_sources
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

REACH_INTERVAL = timedelta(days=1)
"""How old the hours and calendar of a week ahead, and a week's calendar, may be."""

REACH_WEEKS = 9
"""The most weeks after the dates asked for that a run of days off is followed into."""

BLOCK_WEEKS = 3
"""The most weeks read at once."""


def monday_of(day: date) -> date:
    """The Monday of the week `day` is in."""
    return day - timedelta(days=day.weekday())


def weeks_of(start: date, end: date) -> list[date]:
    """The Mondays of the weeks from `start` to the day before `end`."""
    first = monday_of(start)
    return [first + timedelta(days=offset) for offset in range(0, (end - first).days, 7)]


def blocks_of(mondays: Iterable[date], most: int | None = BLOCK_WEEKS) -> list[list[date]]:
    """The Mondays of consecutive weeks together, at most `most` at a time where given, in order."""
    found = list[list[date]]()
    for monday in sorted(set(mondays)):
        if found and (most is None or len(found[-1]) < most) and found[-1][-1] + timedelta(days=7) == monday:
            found[-1].append(monday)
        else:
            found.append([monday])
    return found


def this_week(now: datetime) -> date:
    """The Monday of the institutions' week at `now`."""
    return monday_of(now.astimezone(INSTITUTION_ZONE).date())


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


@dataclass
class KeptEvents:
    """The events of a child's institution profile meeting one week, Monday to Sunday."""

    read_at: datetime
    window_at: datetime | None
    """When the calendar coordinator had last read the profile, at the read; None where it had not."""
    events: list[AulaCalendarEvent]


@dataclass
class KeptHours:
    """A child's institution's hours of one week ahead, Monday to Sunday."""

    read_at: datetime
    opening: list[AulaOpeningDay]
    let_go_at: datetime
    """When the last reader holding the week let go of it, or it was read where none has since."""


@dataclass(eq=False)
class Hold:
    """A reader's hold on the weeks ahead of a child's days."""

    weeks: frozenset[date] = frozenset()
    """The Mondays of the weeks ahead the reader holds: those its runs of days off last reached."""


COMING_AND_GOING = "coming and going"
"""What reading a child's coming and going is called among the reads that failed."""

DAYS_AHEAD = "days ahead"
"""What reading the weeks ahead of a child's days is called among the reads that failed."""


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
    calendar: dict[date, KeptEvents] = field(default_factory=lambda: dict[date, KeptEvents]())
    """The calendar of the child's institution profile, by the Monday of each week."""
    reach: dict[date, KeptHours] = field(default_factory=lambda: dict[date, KeptHours]())
    """The hours of each week ahead read for a run of days off, by its Monday."""
    holds: list[Hold] = field(default_factory=lambda: list[Hold]())
    """The readers holding weeks ahead."""
    reach_failed_at: datetime | None = None
    """When reading a week ahead last failed; None where the last read did not."""
    subscribed: dict[date, int] = field(default_factory=lambda: dict[date, int]())
    """How many subscriptions there are to each week, by its Monday."""
    listeners: list[CALLBACK_TYPE] = field(default_factory=lambda: list[CALLBACK_TYPE]())
    changes: int = 0
    """How many changes made through Aula Connect have touched the child."""

    def subscribed_weeks(self) -> list[date]:
        return [monday for monday, subscribers in self.subscribed.items() if subscribers]

    def held(self) -> set[date]:
        """The Mondays of the weeks ahead a reader holds."""
        return {monday for hold in self.holds for monday in hold.weeks}

    def hold(self, hold: Hold, weeks: Iterable[date], now: datetime) -> None:
        """Have `hold` hold the weeks ahead of `weeks` alone; one no reader holds any more is let go
        of at `now`."""
        before = self.held()
        hold.weeks = frozenset(weeks)
        for monday in before - self.held():
            if monday in self.reach:
                self.reach[monday].let_go_at = now
        self.forget(now)

    def forget(self, now: datetime) -> None:
        """Forget the weeks ahead gone by, and those no reader holds PLANS_INTERVAL after they were
        let go of; and the calendar of every week no longer kept or subscribed to."""
        held, first = self.held(), this_week(now)
        self.reach = {
            monday: hours
            for monday, hours in self.reach.items()
            if monday >= first and (monday in held or now - hours.let_go_at < PLANS_INTERVAL)
        }
        self.calendar = {
            monday: events
            for monday, events in self.calendar.items()
            if monday in self.weeks or monday in self.reach or self.subscribed.get(monday)
        }


class PresencePlans:
    """The children's planned coming and going, who may fetch them, and what keeps a day from
    being planned, read from Aula while subscribed to and kept in memory."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: AulaClient,
        data: AulaDataCoordinator,
        calendar: AulaCalendarCoordinator,
        memory: FamilyMemory,
    ) -> None:
        self._hass = hass
        self._memory = memory
        self._entry = entry
        self._client = client
        self._data = data
        self._calendar = calendar
        self._children = dict[int, KeptChild]()
        self._lock = asyncio.Lock()
        self._reaching = dict[int, asyncio.Lock]()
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

    @callback
    def async_hold(self, child_id: int) -> tuple[Hold, CALLBACK_TYPE]:
        """A hold on weeks ahead of the child's days, kept until the returned callback is called."""
        kept = self._children.setdefault(child_id, KeptChild())
        hold = Hold()
        kept.holds.append(hold)

        @callback
        def release() -> None:
            kept.hold(hold, (), dt_util.utcnow())
            kept.holds.remove(hold)

        return hold, release

    @callback
    def async_reached(self, child_id: int, hold: Hold, weeks: Iterable[date]) -> None:
        """Have `hold` hold the child's weeks ahead of `weeks` alone, letting go of the rest."""
        self._children.setdefault(child_id, KeptChild()).hold(hold, weeks, dt_util.utcnow())

    def reaching(self, child_id: int) -> asyncio.Lock:
        """The lock held while the weeks ahead of the child's days are followed."""
        return self._reaching.setdefault(child_id, asyncio.Lock())

    def reach_due(self, child_id: int, hold: Hold) -> list[date]:
        """The Mondays of the weeks ahead `hold` holds of the child, not gone by, whose hours are
        REACH_INTERVAL old."""
        kept = self._children.get(child_id)
        now = dt_util.utcnow()
        first = this_week(now)
        reach: dict[date, KeptHours] = {} if kept is None else kept.reach
        return sorted(monday for monday in hold.weeks if monday >= first and monday in reach and now - reach[monday].read_at >= REACH_INTERVAL)

    def reach_block(self, child_id: int, monday: date, until: date) -> list[date]:
        """The Mondays of the weeks ahead to read next from the week of `monday`: from the first not
        kept, at most BLOCK_WEEKS, all before `until`."""
        kept = self._children.get(child_id)
        reached = set[date]() if kept is None else set(kept.reach)
        while monday in reached:
            monday += timedelta(days=7)
        return [first for week in range(BLOCK_WEEKS) if (first := monday + timedelta(days=7 * week)) < until]

    def _calendar_due(self, child: AulaChildProfile, events: KeptEvents | None, now: datetime) -> bool:
        return events is None or events.window_at != self._calendar.events_read_at(child.institution_profile) or now - events.read_at >= REACH_INTERVAL

    async def async_calendar(self, child: AulaChildProfile, weeks: Iterable[date]) -> None:
        """Read the calendar of the child's `weeks` that is due: not kept, kept from before the
        calendar coordinator last read the child's institution profile, or REACH_INTERVAL old. A
        read that fails keeps what was read before."""
        async with self._lock:
            kept = self._children.setdefault(child.id, KeptChild())
            now = dt_util.utcnow()
            kept.forget(now)
            due = [monday for monday in set(weeks) if self._calendar_due(child, kept.calendar.get(monday), now)]
            self._keep_events(kept, child, await self._async_events(child, due), now)

    async def _async_events(self, child: AulaChildProfile, mondays: Iterable[date]) -> dict[date, list[AulaCalendarEvent]]:
        """The events of the child's institution profile meeting each week of `mondays`, by its
        Monday: what the calendar coordinator holds of them, and Aula's now for the rest, at most
        BLOCK_WEEKS weeks at once; a run of consecutive weeks Aula could not be read for is left out."""
        coordinator = self._calendar
        institution = child.institution_profile

        async def read_period(start: datetime, end: datetime) -> list[AulaCalendarEvent] | None:
            found = list[AulaCalendarEvent]()
            while start < end:
                until = min(end, start + timedelta(weeks=BLOCK_WEEKS))
                events = await coordinator.get_events_for_interval([institution], start, until)
                if events is None:
                    return None
                found.extend(events)
                start = until
            return found

        kept = dict[date, list[AulaCalendarEvent]]()
        for run in blocks_of(mondays, None):
            sources = await async_sources(
                (run[0], run[-1] + timedelta(days=7)),
                coordinator.events_read_for(institution),
                lambda: coordinator.get_events(institution),
                read_period,
            )
            if sources is None:
                continue
            # An event lasting days is in each part it overlaps, and is one event of the days still.
            events = list({(event.id, event.start_datetime): event for _, items in sources for event in items}.values())
            for monday in run:
                first, after = institution_midnight(monday), institution_midnight(monday + timedelta(days=7))
                kept[monday] = [event for event in events if event.start_datetime < after and event.end_datetime > first]
        return kept

    def _keep_events(self, kept: KeptChild, child: AulaChildProfile, events: dict[date, list[AulaCalendarEvent]], now: datetime) -> None:
        window_at = self._calendar.events_read_at(child.institution_profile)
        for monday, meeting in events.items():
            kept.calendar[monday] = KeptEvents(now, window_at, meeting)

    async def async_reach(self, child: AulaChildProfile, weeks: Sequence[date], hold: Hold) -> bool:
        """Read the hours and calendar of the child's `weeks` ahead, and keep each block of them
        where both could be read, held by `hold`; whether all could be. A read is not tried again
        before PLANS_INTERVAL after one failed."""
        async with self._lock:
            kept = self._children.setdefault(child.id, KeptChild())
            now = dt_util.utcnow()
            kept.forget(now)
            if kept.reach_failed_at is not None and now - kept.reach_failed_at < PLANS_INTERVAL:
                return False
            read = False
            for block in blocks_of(weeks):
                try:
                    opening = await self._client.get_opening_hours([child], block[0], block[-1] + timedelta(days=6))
                except AulaCredentialError:
                    self._entry.async_start_reauth(self._hass)
                    opening = None
                except Exception as err:
                    # Not raised, so that no traceback logs the access token its text may hold.
                    text = self.failures.failed(DAYS_AHEAD, err, child.id)
                    _LOGGER.warning("Aula could not be read for the weeks ahead of a child's days: %s", text)
                    opening = None
                # The calendar coordinator logs a calendar that cannot be read.
                events = {} if opening is None else await self._async_events(child, block)
                if opening is None or len(events) < len(block):
                    kept.reach_failed_at = now
                    break
                self.failures.read(DAYS_AHEAD, child.id)
                kept.reach_failed_at = None
                own = [found for found in opening if found.institution_code == child.institution_code]
                for monday in block:
                    kept.reach[monday] = KeptHours(now, [found for found in own if monday <= found.day < monday + timedelta(days=7)], now)
                kept.hold(hold, hold.weeks | set(block), now)
                self._keep_events(kept, child, events, now)
                read = True
        if read:
            for listener in list(kept.listeners):
                listener()
        return read and kept.reach_failed_at is None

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
            kept.forget(now)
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
