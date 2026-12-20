"""The inputs of a child's facts merged from what each reader holds, and the facts made of them: the
newest read of a date is taken, a subscription's own before the daily one of the same moment; and
the weeks ahead read for a run of days off."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from aula_connect.api.models.module import AulaChildProfile, AulaOpeningDay, AulaPresencePlan

from .aula_data import AulaRuntimeData
from .aula_data_coordinator import CLOSED_DAYS, OPENING_HOURS, PLANS, VACATIONS, daily_inputs
from .child_day import (
    Attending,
    CalendarRead,
    child_day,
    ChildDay,
    day_locked,
    days_off_of,
    DayInputs,
    guardian_text,
    institution_on,
    name_key,
    pending_requests,
    plan_bounds,
    planned_on,
    reach_edge,
    reach_horizon,
    sick_report_on,
    timetable_of,
)
from .const import institution_today
from .enums import EXIT_TYPE_OF, SICK_ROUTE, mapped
from .presence_plans import REACH_WEEKS, Hold, fields_of, monday_of, supported, weeks_of

REACH_ROUNDS = 3
"""The most reads of weeks ahead made at once for a run of days off."""


def window_of(runtime: AulaRuntimeData, child: AulaChildProfile) -> CalendarRead | None:
    """What the calendar coordinator has read of the child's institution's calendar; None where nothing."""
    coordinator = runtime.calendar_coordinator
    institution = child.institution_profile
    read = coordinator.events_read_for(institution)
    return None if read is None else CalendarRead(read[0], read[1], coordinator.get_events(institution))


def day_inputs(runtime: AulaRuntimeData, child: AulaChildProfile) -> DayInputs:
    """What is read of the child for its facts, by the institutions' today: the weeks, weeks ahead
    and parts kept while subscribed before the data coordinator's daily read, and the calendar
    coordinator's read of the institution's calendar before the weeks of it kept."""
    coordinator = runtime.data_coordinator
    data = coordinator.data
    failed = not coordinator.last_update_success or data.overview_failed
    inputs = daily_inputs(data, runtime.memory, child, institution_today(), failed)
    window = window_of(runtime, child)
    kept = runtime.plans.kept(child.id)
    weeks = [] if kept is None else [CalendarRead(monday, monday + timedelta(days=7), kept.calendar[monday].events) for monday in sorted(kept.calendar)]
    inputs = replace(inputs, calendar=[read for read in (window, *weeks) if read is not None], window=window)
    if kept is None:
        return inputs
    hours: dict[date, AulaOpeningDay | None] = dict(inputs.hours)
    plans: dict[date, AulaPresencePlan | None] = dict(inputs.plans)
    hours_read, plans_read = coordinator.read_at(OPENING_HOURS), coordinator.read_at(PLANS)
    for monday, ahead in kept.reach.items():
        opening = {found.day: found for found in ahead.opening}
        for day in (monday + timedelta(days=offset) for offset in range(7)):
            if day not in hours or _newer(ahead.read_at, hours_read):
                hours[day] = opening.get(day)
    for monday, week in kept.weeks.items():
        opening = {found.day: found for found in week.opening}
        planned = {found.day: found for found in week.plans}
        for offset in range(7):
            day = monday + timedelta(days=offset)
            if day not in hours or _newer(week.read_at, hours_read):
                hours[day] = opening.get(day)
            if day not in plans or _newer(week.read_at, plans_read):
                plans[day] = planned.get(day)
    inputs = replace(inputs, hours=hours, plans=plans, pickup=kept.pickup)
    if kept.read_at is not None and _newer(kept.read_at, coordinator.read_at(CLOSED_DAYS)):
        inputs = replace(inputs, closed=kept.closed)
    if kept.read_at is not None and _newer(kept.read_at, coordinator.read_at(VACATIONS)):
        inputs = replace(inputs, vacations=kept.vacations)
    return inputs


def _newer(read_at: datetime, than: datetime | None) -> bool:
    """Whether a read at `read_at` is as new as one at `than`, or newer; a subscription's read is
    taken before the daily one of the same moment."""
    return than is None or read_at >= than


def child_days(runtime: AulaRuntimeData, child: AulaChildProfile, start: date, end: date) -> list[ChildDay]:
    """The facts of each of the child's dates from `start` to the day before `end`, each with the
    run of days off it is in."""
    inputs = day_inputs(runtime, child)
    attending = Attending(inputs)
    dates = [start + timedelta(days=offset) for offset in range((end - start).days)]
    runs = days_off_of(inputs, dates, attending)
    return [ChildDay(**child_day(inputs, day, attending), days_off=runs[day]) for day in dates]


async def async_reach(runtime: AulaRuntimeData, child: AulaChildProfile, start: date, end: date, hold: Hold) -> None:
    """Have `hold` hold the weeks ahead that the runs of days off holding a Monday to Friday among
    the dates from `start` to the day before `end` reach, and read those a day old; then read the
    hours and calendar of the weeks after the dates as far as such a run goes: at most REACH_WEEKS
    weeks after them, in at most REACH_ROUNDS reads, never of a week gone by."""
    plans = runtime.plans
    first = monday_of(end - timedelta(days=1)) + timedelta(days=7)
    until = first + timedelta(weeks=REACH_WEEKS)

    def reached() -> list[date]:
        horizon = reach_horizon(day_inputs(runtime, child), start, end)
        return [] if horizon is None else weeks_of(first, min(horizon, until - timedelta(days=1)) + timedelta(days=1))

    async with plans.reaching(child.id):
        plans.async_reached(child.id, hold, reached())
        due = plans.reach_due(child.id, hold)
        if not due or await plans.async_reach(child, due, hold):
            this_week = monday_of(institution_today())
            for _ in range(REACH_ROUNDS):
                edge = reach_edge(day_inputs(runtime, child), start, end)
                weeks = [] if edge is None or edge < this_week else plans.reach_block(child.id, max(monday_of(edge), first), until)
                if not weeks or not await plans.async_reach(child, weeks, hold):
                    break
        plans.async_reached(child.id, hold, reached())


def custody_of(child: AulaChildProfile) -> bool:
    """Whether the guardian has custody of the child, or extended access to it, as far as Aula tells."""
    return child.has_custody_or_extended_access is not False


def child_facts(runtime: AulaRuntimeData, child: AulaChildProfile) -> dict[str, Any]:
    """The facts of the child that are no date's: whether Aula registers its presence, how it is
    reported sick and whether it is, its vacation requests waiting for an answer, and whether it has a timetable."""
    inputs = day_inputs(runtime, child)
    return {
        "registers_presence": inputs.registers_presence,
        "sick_route": None if inputs.route is None else mapped(SICK_ROUTE, inputs.route),
        "sick_report": sick_report_on(inputs, custody_of(child)),
        "vacation_requests_pending": pending_requests(inputs),
        "timetable": timetable_of(inputs),
    }


def plans_answer(
    runtime: AulaRuntimeData, child: AulaChildProfile, start: date, end: date, listed: Callable[[date], list[str]]
) -> dict[str, Any]:
    """The child's days from `start` to the day before `end`, weekends too, each with its plan, why
    it cannot be planned, the hours a plan is held to and the ids `listed` gives of the listed
    changes of its times that cover it, the ways it may go home, the times the guardian may set,
    whether they have custody of it, who may fetch it, as last read, and the times and names used
    of the days remembered.

    A plan whose way home or repeat the API does not name is locked as `unsupported`, so that it is
    not saved over."""
    inputs = day_inputs(runtime, child)
    custody = custody_of(child)
    days = list[dict[str, Any]]()
    for offset in range((end - start).days):
        day = start + timedelta(days=offset)
        raw = inputs.plans.get(day)
        locked = day_locked(inputs, day, raw is not None and raw.on_vacation, custody)
        if raw is not None and not supported(raw):
            locked = "unsupported"
        institution = institution_on(child.institution_code, day, inputs.hours, inputs.closed)
        days.append({"date": day.isoformat(), "plan": planned_on(inputs, day), "locked": locked, "bounds": plan_bounds(institution), "listed": listed(day)})
    kept = runtime.plans.kept(child.id)
    pickup = None if kept is None else kept.pickup
    configuration = None if kept is None else kept.configuration
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": days,
        "types": [] if configuration is None else [EXIT_TYPE_OF[kind] for kind in configuration.activity_types() if kind in EXIT_TYPE_OF],
        "fields": fields_of(configuration),
        "custody": custody,
        "pickup": {
            "parents": []
            if pickup is None
            else [
                {"name": person.name, "relation": person.relation, "key": name_key(person.name), "text": guardian_text(person.name, person.relation)}
                for person in pickup.related_persons
            ],
            "others": [] if pickup is None else [{"id": other.id, "name": other.name, "key": name_key(other.name)} for other in pickup.suggestions],
        },
        "often": runtime.memory.often(child.id),
    }
