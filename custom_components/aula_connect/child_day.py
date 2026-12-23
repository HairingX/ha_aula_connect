"""A child's day as facts: Aula's undated daily overview dated, and each fact of a date made by
one pure function from what was read.

Every date and time of day is the institutions' own, in `INSTITUTION_ZONE`. A fact whose inputs
were not read is None; what Aula sends that is not known is `unknown`.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
import re
from typing import TypedDict

from aula_connect import AulaUnknown
from aula_connect.api.models.constants import AulaCalendarEventType
from aula_connect.api.models.module import (
    AulaCalendarEvent,
    AulaChildProfile,
    AulaClosedDay,
    AulaDailyOverview,
    AulaLocation,
    AulaOpeningDay,
    AulaOpeningHoursType,
    AulaPickupResponsibles,
    AulaPresenceActivityType,
    AulaPresencePlan,
    AulaPresenceStatus,
    AulaRepeatPattern,
    AulaSickReportRoute,
    AulaVacation,
    AulaVacationRequest,
    AulaVacationRequestDetail,
    parse_person_label,
)

from .const import INSTITUTION_ZONE, institution_midnight
from .enums import EXIT_TYPE_OF, HOURS_KIND, REPEAT_OF, UNKNOWN, lesson_held, lesson_status, mapped
from .packing import subject_key

SINCE_DAYS = 60
"""The most earlier dates a run of sick or absent days is followed back over."""

TIMETABLE_DAYS = 60
"""How long the memory must have kept the held lessons before no held lesson says the child has
no timetable."""

FALLBACK_CLOSE = time(18)
"""The close a read is compared with where the institution tells no hours."""

CAME: Mapping[AulaPresenceStatus, str] = {
    AulaPresenceStatus.PRESENT: "present",
    AulaPresenceStatus.FIELDTRIP: "field_trip",
    AulaPresenceStatus.SLEEPING: "sleeping",
    AulaPresenceStatus.SPARE_TIME_ACTIVITY: "spare_time_activity",
    AulaPresenceStatus.PHYSICAL_PLACEMENT: "physical_placement",
}
"""The state of each status that says the child came and is in care."""

AWAY: Mapping[AulaPresenceStatus, str] = {AulaPresenceStatus.SICK: "sick", AulaPresenceStatus.REPORTED_ABSENT: "absent"}
"""The state of each status that says the child does not come."""

PHASE: Mapping[str, str] = {
    "upcoming": "expected",
    "not_arrived": "expected",
    "did_not_come": "not_coming",
    "present": "in_care",
    "sleeping": "in_care",
    "field_trip": "in_care",
    "spare_time_activity": "in_care",
    "physical_placement": "in_care",
    "gone": "gone",
    "sick": "not_coming",
    "absent": "not_coming",
    "vacation": "not_coming",
    "off": "none",
    "not_registered": "none",
    UNKNOWN: UNKNOWN,
}
"""The phase of each presence state."""

CLOSED_DAY = "closed_day"
OPEN_KINDS = ("general", "specific")

SUPPORT_LESSON = subject_key("2 lærere")


@dataclass(frozen=True)
class Registration:
    """Aula's daily overview of one child as the date it was read on tells it."""

    day: date
    status: AulaPresenceStatus | AulaUnknown
    check_in: time | None
    check_out: time | None
    location: AulaLocation | None
    comment: str | None
    read_at: datetime
    after_close: bool
    """Whether it was read at or after the institution's close on the date."""


@dataclass(frozen=True)
class CalendarRead:
    """The events of the child's institution read for the dates from `start` to before `end`."""

    start: date
    end: date
    events: Sequence[AulaCalendarEvent]


@dataclass(frozen=True)
class RequestRead:
    """A vacation request of the child, with its answered days; `detail` None where they could not be read."""

    request: AulaVacationRequest
    detail: AulaVacationRequestDetail | None


@dataclass(frozen=True)
class DayInputs:
    """What was read of one child, for the dates the facts are made for.

    A mapping by date holds a date only where it was read for it; a sequence is None where it was
    not read.
    """

    child: AulaChildProfile
    today: date
    """The institutions' date of the facts' making."""
    hours: Mapping[date, AulaOpeningDay | None] = field(default_factory=lambda: dict[date, AulaOpeningDay | None]())
    closed: Sequence[AulaClosedDay] | None = None
    vacations: Sequence[AulaVacation] | None = None
    requests: Sequence[RequestRead] | None = None
    plans: Mapping[date, AulaPresencePlan | None] = field(default_factory=lambda: dict[date, AulaPresencePlan | None]())
    pickup: AulaPickupResponsibles | None = None
    calendar: Sequence[CalendarRead] = ()
    """The reads of the institution's calendar, the first holding a date taken for it."""
    window: CalendarRead | None = None
    """What is read of the institution's calendar around today, whatever is asked."""
    records: Mapping[date, Registration] = field(default_factory=lambda: dict[date, Registration]())
    sick_days: frozenset[date] = frozenset()
    """The dates the child was reported sick through Aula Connect."""
    wrote: frozenset[date] = frozenset()
    held: frozenset[date] = frozenset()
    """The dates the memory saw a lesson held."""
    held_since: date | None = None
    """Since when the memory has noted the held lessons."""
    route: AulaSickReportRoute | None = None
    registers_presence: bool | None = None
    overview_failed: bool = False
    """Whether the latest read of the daily overviews failed."""
    status_now: AulaPresenceStatus | AulaUnknown | None = None
    """The status of the latest daily overview read of the child, undated."""
    lookup: str | None = None
    """Why the last look-up in Tabulex found the child cannot be reported sick; None where it can, or none was made."""


class Hours(TypedDict):
    open: str | None
    close: str | None
    kind: str


class Closure(TypedDict):
    reason: str
    name: str | None
    start: str | None
    end: str | None


class InstitutionDay(TypedDict):
    """The child's institution on a date: open, its hours and what closes it."""

    open: bool | None
    hours: Hours | None
    closure: Closure | None


class Vacation(TypedDict):
    """A vacation of the child: the family's registration, or a run of a request's days answered not coming."""

    source: str
    vacation_id: int | None
    vacation_request_id: int | None
    start: str
    end: str
    title: str | None
    comment: str | None
    editable: bool


class Holiday(TypedDict):
    event_id: int
    title: str


class School(TypedDict):
    """The child's lessons on a date."""

    lessons: int
    cancelled: int
    unknown: int
    start: str | None
    end: str | None


class Person(TypedDict):
    """Whom a way home names."""

    text: str
    name: str | None
    relation: str | None
    group: str | None
    kind: str | None
    pickup_id: int | None
    key: str | None


class Series(TypedDict):
    repeat: str
    start: str
    end: str | None
    parity: str | None


class SelfDecider(TypedDict):
    start: str
    end: str


class SpareTime(TypedDict):
    start: str | None
    end: str | None
    comment: str | None


class Plan(TypedDict):
    """A day's plan of coming and going."""

    id: int | None
    entry: str | None
    exit: str | None
    leaves_by: str | None
    exit_type: str | None
    exit_with: Person | None
    self_decider: SelfDecider | None
    spare_time: SpareTime | None
    comment: str | None
    outside_opening_hours: bool
    series: Series | None


class Location(TypedDict):
    name: str
    description: str | None
    icon: str | None


class Presence(TypedDict):
    """The child's presence on a date."""

    state: str | None
    phase: str | None
    since: str | None
    check_in: str | None
    check_out: str | None
    location: Location | None
    comment: str | None


class SickReport(TypedDict):
    """Whether the child is reported sick, and what may be done of it now."""

    reported: bool
    can_report: bool
    cannot_report: str | None
    can_undo: bool


class Bounds(TypedDict):
    earliest: str
    latest: str


class DaysOff(TypedDict):
    """A run of days off: the longest stretch of consecutive dates the child does not attend."""

    start: str | None
    end: str | None
    weekend: bool | None
    name: str | None


class DayFacts(TypedDict):
    """Every fact of one child's date that is made of the date alone."""

    date: str
    kind: str | None
    attends: bool | None
    school_day: bool | None
    institution: InstitutionDay
    holiday: Holiday | None
    vacation: Vacation | None
    school: School | None
    planned: Plan | None
    presence: Presence
    wrote: bool


class ChildDay(DayFacts):
    """Every fact of one child's date, with the run of days off it is in."""

    days_off: DaysOff | None


def clock(value: time | None) -> str | None:
    """A time of day as the API sends it."""
    return None if value is None else value.strftime("%H:%M")


def _day_after(day: date) -> str:
    return (day + timedelta(days=1)).isoformat()


# The institution


def institution_on(code: str, day: date, hours: Mapping[date, AulaOpeningDay | None], closed: Sequence[AulaClosedDay] | None) -> InstitutionDay:
    """The institution `code` on `day`: a closure wins over any hours Aula lists for the date."""
    opening = hours.get(day)
    period = next((found for found in closed or () if found.institution_code == code and found.start_date <= day <= found.end_date), None)
    if period is not None:
        closure: Closure | None = {"reason": "closed_period", "name": period.name, "start": period.start_date.isoformat(), "end": _day_after(period.end_date)}
    elif opening is not None and opening.kind is AulaOpeningHoursType.CLOSED_DAY:
        closure = {"reason": CLOSED_DAY, "name": None, "start": None, "end": None}
    else:
        closure = None
    if closure is not None:
        return {"open": False, "hours": None, "closure": closure}
    if opening is None:
        return {"open": None, "hours": None, "closure": None}
    kind = mapped(HOURS_KIND, opening.kind)
    if kind == "default":
        return {"open": None, "hours": {"open": None, "close": None, "kind": kind}, "closure": None}
    return {"open": True if kind in OPEN_KINDS else None, "hours": {"open": clock(opening.open_time), "close": clock(opening.close_time), "kind": kind}, "closure": None}


def hours_by_day(opening: Iterable[AulaOpeningDay], code: str, start: date | None, through: date | None) -> dict[date, AulaOpeningDay | None]:
    """The hours of the institution `code` read for each date from `start` to `through`, None
    where Aula lists none; no date where they were not read."""
    if start is None or through is None:
        return {}
    listed = {found.day: found for found in opening if found.institution_code == code}
    return {start + timedelta(days=offset): listed.get(start + timedelta(days=offset)) for offset in range((through - start).days + 1)}


def plans_by_day(plans: Iterable[AulaPresencePlan], child_id: int, start: date | None, through: date | None) -> dict[date, AulaPresencePlan | None]:
    """The child's plan read for each date from `start` to `through`, None where it has none; no
    date where they were not read."""
    if start is None or through is None:
        return {}
    listed = {plan.day: plan for plan in plans if plan.child_id == child_id}
    return {start + timedelta(days=offset): listed.get(start + timedelta(days=offset)) for offset in range((through - start).days + 1)}


def _institution(inputs: DayInputs, day: date) -> InstitutionDay:
    return institution_on(inputs.child.institution_code, day, inputs.hours, inputs.closed)


def plan_bounds(institution: InstitutionDay) -> Bounds | None:
    """The times a plan of the date is held to: the general or specific hours, inclusive."""
    hours = institution["hours"]
    if hours is None or hours["kind"] not in OPEN_KINDS or hours["open"] is None or hours["close"] is None:
        return None
    return {"earliest": hours["open"], "latest": hours["close"]}


REQUEST_BOUNDS: Bounds = {"earliest": "05:00", "latest": "23:59"}
"""The times a day's answer to a vacation request is held to where the institution lists no hours."""


def request_bounds(opening: AulaOpeningDay | None) -> Bounds:
    """The times a day's answer to a vacation request is held to, both included, as Aula's portal
    holds them: the day's specific hours, else its general ones, else REQUEST_BOUNDS."""
    kind = None if opening is None else mapped(HOURS_KIND, opening.kind)
    if opening is None or kind not in OPEN_KINDS or opening.open_time is None or opening.close_time is None:
        return REQUEST_BOUNDS
    return {"earliest": opening.open_time.strftime("%H:%M"), "latest": opening.close_time.strftime("%H:%M")}


def request_day_locked(day: date, today: date, opening: AulaOpeningDay | None, deadline: date | None) -> str | None:
    """Why `day` of a vacation request cannot be answered on `today`, as Aula's portal keeps it
    from being answered; None where it can. A day of a closed period is not kept, only one whose
    hours are of Aula's type `closed_day`."""
    if day <= today:
        return "today_or_past"
    if opening is not None and opening.kind is AulaOpeningHoursType.CLOSED_DAY:
        return "closed"
    if deadline is not None and deadline < today:
        return "deadline"
    return None


def _close_of(institution: InstitutionDay) -> time:
    hours = institution["hours"]
    if hours is None or hours["close"] is None:
        return FALLBACK_CLOSE
    return time.fromisoformat(hours["close"])


YEARS_AHEAD = 1
"""How many years ahead a day may be planned, or a vacation registered, as Aula's portal allows."""


def one_year_after(day: date) -> date:
    """The same day YEARS_AHEAD later; the 28th of February for the 29th."""
    if (day.month, day.day) == (2, 29):
        return date(day.year + YEARS_AHEAD, 2, 28)
    return day.replace(year=day.year + YEARS_AHEAD)


def day_locked(inputs: DayInputs, day: date, on_vacation: bool = False, custody: bool = True) -> str | None:
    """Why `day` cannot be planned, as Aula's portal keeps it from being planned; None where it can."""
    if day.weekday() >= 5:
        return "weekend"
    if day < inputs.today:
        return "past"
    if day > one_year_after(inputs.today):
        return "too_far"
    if _institution(inputs, day)["closure"] is not None:
        return "closed"
    if on_vacation or vacation_on(inputs, day) is not None:
        return "vacation"
    if not custody:
        return "no_custody"
    return None


# Dating the overview


def dated_overview(overview: AulaDailyOverview, read_at: datetime, institution: InstitutionDay) -> Registration | None:
    """Aula's overview, read at `read_at`, as the record of the institution's date of the read;
    None where it is not that date's: the institution is closed, it is a weekend without hours of its
    own, or Aula sent no status.

    Only a status that says the child came brings the check-in, and only a check-out status the check-out.
    """
    local = read_at.astimezone(INSTITUTION_ZONE)
    day = local.date()
    status = overview.status
    if status is None or institution["open"] is False or (day.weekday() >= 5 and institution["open"] is not True):
        return None
    gone = status == AulaPresenceStatus.CHECKED_OUT
    came = (isinstance(status, AulaPresenceStatus) and status in CAME) or gone
    return Registration(
        day,
        status,
        overview.check_in_time if came else None,
        overview.check_out_time if gone else None,
        overview.location if status == AulaPresenceStatus.PHYSICAL_PLACEMENT else None,
        overview.comment if came else None,
        read_at,
        local.time() >= _close_of(institution),
    )


# Vacations


def _registered(vacation: AulaVacation) -> Vacation:
    return {
        "source": "registered",
        "vacation_id": vacation.id,
        "vacation_request_id": None,
        "start": vacation.start_date.isoformat(),
        "end": _day_after(vacation.end_date),
        "title": None,
        "comment": vacation.description,
        "editable": vacation.is_editable,
    }


def _runs(away: Iterable[date], answered: set[date]) -> list[tuple[date, date]]:
    """The runs of `away`, each from its first date to its last, bridging only unanswered weekend dates."""
    runs: list[tuple[date, date]] = []
    for day in sorted(away):
        if runs:
            first, last = runs[-1]
            between = [last + timedelta(days=offset) for offset in range(1, (day - last).days)]
            if all(each.weekday() >= 5 and each not in answered for each in between):
                runs[-1] = (first, day)
                continue
        runs.append((day, day))
    return runs


def _requested(read: RequestRead) -> list[Vacation]:
    detail = read.detail
    if detail is None:
        return []
    answered = {each.day for each in detail.days}
    away = [each.day for each in detail.days if each.is_coming is False]
    return [
        {
            "source": "request",
            "vacation_id": None,
            "vacation_request_id": read.request.response_id,
            "start": first.isoformat(),
            "end": _day_after(last),
            "title": read.request.title,
            "comment": detail.comment,
            "editable": False,
        }
        for first, last in _runs(away, answered)
    ]


def vacations_of(inputs: DayInputs) -> list[Vacation]:
    """The child's vacations, in order of their start: its registrations, and each run of a
    request's days answered not coming that no registration covers."""
    child = inputs.child.id
    registered = [_registered(found) for found in inputs.vacations or () if found.child_id == child]
    requested = [
        run
        for read in inputs.requests or ()
        if read.request.child_id == child
        for run in _requested(read)
        if not any(each["start"] <= run["start"] and run["end"] <= each["end"] for each in registered)
    ]
    return sorted([*registered, *requested], key=lambda vacation: vacation["start"])


def vacation_on(inputs: DayInputs, day: date) -> Vacation | None:
    """The child's vacation covering `day`."""
    found = day.isoformat()
    return next((vacation for vacation in vacations_of(inputs) if vacation["start"] <= found < vacation["end"]), None)


def _vacations_read(inputs: DayInputs, day: date) -> bool:
    """Whether every vacation that could cover `day` was read."""
    if inputs.vacations is None or inputs.requests is None:
        return False
    return not any(
        read.detail is None and read.request.child_id == inputs.child.id and read.request.start_date <= day <= read.request.end_date
        for read in inputs.requests
    )


def pending_requests(inputs: DayInputs) -> int | None:
    """How many of the child's vacation requests wait for an answer and can still be answered today."""
    if inputs.requests is None:
        return None
    return sum(
        1
        for read in inputs.requests
        if read.request.child_id == inputs.child.id and read.request.missing_answer and read.request.answerable(inputs.today)
    )


# The calendar


def _calendar_of(inputs: DayInputs, day: date) -> CalendarRead | None:
    return next((read for read in inputs.calendar if read.start <= day < read.end), None)


def _on(event: AulaCalendarEvent, day: date) -> bool:
    return event.start_datetime < institution_midnight(day + timedelta(days=1)) and event.end_datetime > institution_midnight(day)


def is_support(title: str) -> bool:
    """Whether a lesson titled `title` is a second teacher in another lesson ("2 lærere")."""
    return subject_key(title) == SUPPORT_LESSON


def _lesson_status(event: AulaCalendarEvent) -> str:
    """The lesson's status, held, cancelled or unknown."""
    held = lesson_held(lesson_status(None if event.lesson is None else event.lesson.lesson_status))
    return UNKNOWN if held is None else "held" if held else "cancelled"


def _lessons(events: Iterable[AulaCalendarEvent], day: date) -> list[AulaCalendarEvent]:
    return [
        event
        for event in events
        if event.type == AulaCalendarEventType.LESSON and _on(event, day) and not is_support(event.title)
    ]


def school_on(inputs: DayInputs, day: date) -> School | None:
    """The child's lessons on `day`, a support lesson left out; None where the calendar was not read for it."""
    read = _calendar_of(inputs, day)
    if read is None:
        return None
    lessons = _lessons(read.events, day)
    held = [lesson for lesson in lessons if _lesson_status(lesson) == "held"]
    return {
        "lessons": len(held),
        "cancelled": sum(1 for lesson in lessons if _lesson_status(lesson) == "cancelled"),
        "unknown": sum(1 for lesson in lessons if _lesson_status(lesson) == UNKNOWN),
        "start": _instant(min((lesson.start_datetime for lesson in held), default=None)),
        "end": _instant(max((lesson.end_datetime for lesson in held), default=None)),
    }


def _instant(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(INSTITUTION_ZONE).isoformat()


def _held(event: AulaCalendarEvent) -> bool:
    return event.type == AulaCalendarEventType.LESSON and not is_support(event.title) and _lesson_status(event) == "held"


def held_on(events: Iterable[AulaCalendarEvent], day: date) -> bool:
    """Whether a lesson is held on `day` among `events`."""
    return any(_held(event) for event in events if _on(event, day))


def holiday_on(inputs: DayInputs, day: date) -> Holiday | None:
    """Aula's holiday covering `day` in the institution's calendar; the family's vacation is none."""
    read = _calendar_of(inputs, day)
    found = None if read is None else next((event for event in read.events if event.type == AulaCalendarEventType.HOLIDAY and _on(event, day)), None)
    return None if found is None else {"event_id": found.id, "title": found.title}


def _lesson_days(inputs: DayInputs) -> Iterator[date]:
    """Each date on which a read of the calendar holds a lesson of the child, a support lesson left
    out, whatever its status."""
    reads = [*inputs.calendar, *([] if inputs.window is None else [inputs.window])]
    return (
        day
        for read in reads
        for event in read.events
        if event.type == AulaCalendarEventType.LESSON and not is_support(event.title)
        if read.start <= (day := event.start_datetime.astimezone(INSTITUTION_ZONE).date()) < read.end
    )


def last_lesson(inputs: DayInputs) -> date | None:
    """The latest date on which a read of the calendar holds a lesson of the child, a support
    lesson left out, whatever its status; None where none does."""
    return max(_lesson_days(inputs), default=None)


def timetable_of(inputs: DayInputs) -> bool | None:
    """Whether the child has a timetable: a lesson held around today, or kept in the memory; None
    until the memory has kept the held lessons long enough to tell that it has none."""
    window = inputs.window
    if inputs.held or (window is not None and any(_held(event) for event in window.events)):
        return True
    if inputs.held_since is not None and inputs.held_since <= inputs.today - timedelta(days=TIMETABLE_DAYS):
        return False
    return None


def _timetable_reaches(inputs: DayInputs, day: date) -> bool:
    """Whether the lessons of `day` are in Aula, of a child with a timetable.

    A school's lessons of the weeks ahead are not in Aula before its timetable is published; those
    of the weeks around today, which are always read, are taken as Aula's.
    """
    window = inputs.window
    if window is not None and window.start <= day < window.end:
        return True
    last = last_lesson(inputs)
    return last is not None and day <= last


def school_day(inputs: DayInputs, day: date) -> bool | None:
    """Whether the child's school holds lessons on `day`, whether or not the child attends.

    None where that is not known: the calendar was not read, the timetable does not reach the day,
    the child has none, or every lesson of the day is cancelled or of a status not known, as a
    school cancels its lessons for a day out too.
    """
    school = school_on(inputs, day)
    if school is None:
        return None
    if school["lessons"] >= 1:
        return True
    if school["cancelled"] >= 1 or school["unknown"] >= 1:
        return None
    if day.weekday() >= 5 or holiday_on(inputs, day) is not None:
        return False
    return False if timetable_of(inputs) and _timetable_reaches(inputs, day) else None


# The kind of day


def care_day(inputs: DayInputs, day: date) -> bool | None:
    """Whether the institution takes care of the child on `day`; never read from the calendar."""
    institution = _institution(inputs, day)
    if institution["closure"] is not None or vacation_on(inputs, day) is not None:
        return False
    hours = institution["hours"]
    if day.weekday() >= 5 and day in inputs.hours and (hours is None or hours["kind"] not in OPEN_KINDS):
        return False
    if inputs.closed is not None and day in inputs.hours and _vacations_read(inputs, day):
        return True
    return None


def day_kind(inputs: DayInputs, day: date) -> str | None:
    """What `day` is for the child, by the first row of the truth table that holds; None where a
    row is reached whose input was not read."""
    if vacation_on(inputs, day) is not None:
        return "vacation"
    if not _vacations_read(inputs, day):
        return None
    school = school_on(inputs, day)
    if school is None:
        return None
    if school["lessons"] >= 1:
        return "school"
    institution = _institution(inputs, day)
    if institution["closure"] is not None:
        return "closed"
    if inputs.closed is None or day not in inputs.hours:
        return None
    hours = institution["hours"]
    if (hours is not None and hours["kind"] == UNKNOWN) or school["unknown"] >= 1:
        return UNKNOWN
    if institution["open"]:
        return "open"
    if day.weekday() >= 5:
        return "weekend"
    if holiday_on(inputs, day) is not None:
        return "holiday"
    timetable = timetable_of(inputs)
    if timetable is None:
        return None
    if not timetable:
        return "weekday"
    return "no_school" if _timetable_reaches(inputs, day) else None


ATTENDS: Mapping[str, bool] = {
    "school": True,
    "open": True,
    "weekday": True,
    "vacation": False,
    "closed": False,
    "weekend": False,
    "holiday": False,
    "no_school": False,
}


def attends_of(kind: str | None) -> bool | None:
    """Whether the child attends on a date of `kind`; None where the kind is not known."""
    return None if kind is None else ATTENDS.get(kind)


# Presence


NO_PRESENCE: Presence = {"state": None, "phase": None, "since": None, "check_in": None, "check_out": None, "location": None, "comment": None}


def phase_of(state: str | None) -> str | None:
    """The phase of a presence state."""
    return None if state is None else PHASE[state]


def _sick_day(inputs: DayInputs, day: date) -> bool:
    return inputs.route == AulaSickReportRoute.TABULEX and day in inputs.sick_days


def _since(inputs: DayInputs, day: date, status: AulaPresenceStatus) -> str:
    """The first date of the run of `status` that `day` ends, over dates without a record."""
    since = day
    for offset in range(1, SINCE_DAYS + 1):
        earlier = day - timedelta(days=offset)
        record = inputs.records.get(earlier)
        # A child reported sick through Tabulex keeps Aula's status 0 on its sick days.
        reported = status == AulaPresenceStatus.SICK and _sick_day(inputs, earlier)
        if record is not None and record.status != status and not (reported and record.status == AulaPresenceStatus.NOT_PRESENT):
            break
        if record is not None or reported:
            since = earlier
    return since.isoformat()


def _presence(state: str, since: str | None = None) -> Presence:
    return {"state": state, "phase": phase_of(state), "since": since, "check_in": None, "check_out": None, "location": None, "comment": None}


def _came(state: str, record: Registration, check_out: time | None, today: bool) -> Presence:
    location = record.location if today else None
    return {
        "state": state,
        "phase": phase_of(state),
        "since": None,
        "check_in": clock(record.check_in),
        "check_out": clock(check_out),
        "location": None if location is None else {"name": location.name, "description": location.description or None, "icon": location.icon or None},
        "comment": record.comment if today else None,
    }


def presence_on(inputs: DayInputs, day: date) -> Presence:
    """The child's presence on `day`, by the first row of its table that holds."""
    today = inputs.today
    if day == today and inputs.overview_failed:
        return NO_PRESENCE
    record = inputs.records.get(day)
    care = care_day(inputs, day)
    status = None if record is None else record.status
    if record is not None and isinstance(status, AulaPresenceStatus) and status in AWAY and care is not False:
        return _presence(AWAY[status], _since(inputs, day, status))
    if record is not None and isinstance(status, AulaPresenceStatus) and status in CAME:
        if day < today:
            return _came("gone", record, None, False)
        return _came(CAME[status], record, None, day == today)
    if record is not None and status == AulaPresenceStatus.CHECKED_OUT:
        return _came("gone", record, record.check_out, day == today)
    if isinstance(status, AulaUnknown):
        return _presence(UNKNOWN)
    if _sick_day(inputs, day):
        return _presence("sick", _since(inputs, day, AulaPresenceStatus.SICK))
    if inputs.registers_presence is False:
        return _presence("not_registered")
    vacation = vacation_on(inputs, day)
    if vacation is not None:
        return _presence("vacation", vacation["start"])
    if care is False:
        return _presence("off")
    if day > today:
        return _presence("upcoming")
    if record is not None and status == AulaPresenceStatus.NOT_PRESENT:
        if day == today:
            return _presence("not_arrived")
        if record.after_close:
            return _presence("did_not_come")
    return NO_PRESENCE


# The plan


def name_key(text: str) -> str:
    """The identity of a name: its words, without a closing parenthesis, joined by single spaces and case-folded."""
    return " ".join(re.sub(r"\([^()]*\)\s*$", "", text.strip()).split()).casefold()


def guardian_text(name: str, relation: str | None) -> str:
    """How Aula's portal names a guardian to fetch a child: their name, and their relation in
    parentheses where Aula has one."""
    return f"{name} ({relation})" if relation else name


def person_of(text: str, exit_type: str | None, pickup: AulaPickupResponsibles | None) -> Person:
    """Whom `text` names as a way home of `exit_type`, matched by its `name_key`; the text in
    parentheses after the name is the relation of a guardian or a name saved to fetch the child,
    and the group of a child."""
    key = name_key(text)
    kind: str | None = None
    pickup_id: int | None = None
    if exit_type == "go_home_with":
        kind = "child"
    elif pickup is not None:
        suggestion = next((found for found in pickup.suggestions if name_key(found.name) == key), None)
        if any(name_key(found.name) == key for found in pickup.related_persons):
            kind = "guardian"
        elif suggestion is not None:
            kind, pickup_id = "pickup_name", suggestion.id
    name, told = parse_person_label(text)
    relation = told if kind in ("guardian", "pickup_name") else None
    group = told if kind == "child" else None
    return {"text": text, "name": name or None, "relation": relation, "group": group, "kind": kind, "pickup_id": pickup_id, "key": key or None}


def series_of(plan: AulaPresencePlan) -> Series | None:
    """The series the plan repeats in; None where it does not repeat, or Aula tells no repeat."""
    if plan.repeat_pattern is None or plan.repeat_pattern == AulaRepeatPattern.NEVER or plan.repeat_from is None:
        return None
    repeat = mapped(REPEAT_OF, plan.repeat_pattern)
    parity = None
    if plan.repeat_pattern == AulaRepeatPattern.EVERY_2_WEEKS:
        parity = "even" if plan.repeat_from.isocalendar().week % 2 == 0 else "odd"
    return {
        "repeat": repeat,
        "start": plan.repeat_from.isoformat(),
        "end": None if plan.repeat_to is None else _day_after(plan.repeat_to),
        "parity": parity,
    }


REPEAT_STEP: Mapping[str, int] = {"weekly": 7, "every_2_weeks": 14}
"""The days between two dates of a series, by how it repeats."""


def series_days(repeat: str | None, start: date, end: date | None, first: date, after: date) -> list[date]:
    """The dates from `first` to the day before `after` that a plan repeating as `repeat` from
    `start` to the day before `end`, None for no end, covers: `start` alone where it does not
    repeat."""
    step = REPEAT_STEP.get(repeat or "never")
    last = after if end is None else min(after, end)
    if step is None:
        return [start] if first <= start < last else []
    skipped = max((first - start).days, 0)
    day = start + timedelta(days=-(-skipped // step) * step)
    found = list[date]()
    while day < last:
        found.append(day)
        day += timedelta(days=step)
    return found


def _nothing_planned() -> Plan:
    return {
        "id": None,
        "entry": None,
        "exit": None,
        "leaves_by": None,
        "exit_type": None,
        "exit_with": None,
        "self_decider": None,
        "spare_time": None,
        "comment": None,
        "outside_opening_hours": False,
        "series": None,
    }


def plan_of(plan: AulaPresencePlan | None, pickup: AulaPickupResponsibles | None) -> Plan:
    """A day's plan as the API sends it; Aula's default times are none planned."""
    if plan is None:
        return _nothing_planned()
    exit_type = None if plan.activity_type is None else mapped(EXIT_TYPE_OF, plan.activity_type)
    self_decides = plan.activity_type == AulaPresenceActivityType.SELF_DECIDER
    exit_time = None if self_decides or plan.default_exit_time else clock(plan.exit_time)
    start, end = clock(plan.self_decider_start), clock(plan.self_decider_end)
    spare = plan.spare_time_activity
    return {
        "id": plan.id,
        "entry": None if plan.default_entry_time else clock(plan.entry_time),
        "exit": exit_time,
        "leaves_by": end if self_decides else exit_time,
        "exit_type": exit_type,
        "exit_with": person_of(plan.exit_with, exit_type, pickup) if plan.exit_with else None,
        "self_decider": {"start": start, "end": end} if self_decides and start is not None and end is not None else None,
        "spare_time": None if spare is None else {"start": clock(spare.start_time), "end": clock(spare.end_time), "comment": spare.comment},
        "comment": plan.comment,
        "outside_opening_hours": plan.outside_opening_hours,
        "series": series_of(plan),
    }


def planned_on(inputs: DayInputs, day: date) -> Plan | None:
    """The child's plan of `day`; None where the institution takes no care of it then, the plans were
    not read for it, or Aula registers no presence of the child and holds no plan of it that day."""
    if care_day(inputs, day) is not True or day not in inputs.plans:
        return None
    plan = inputs.plans[day]
    if plan is None and inputs.registers_presence is False:
        return None
    return plan_of(plan, inputs.pickup)


# Sick reports


def sick_report_on(inputs: DayInputs, custody: bool) -> SickReport | None:
    """Whether the child is reported sick today, and whether it may be reported or the report undone
    by a guardian with `custody` (or extended access); None where the route or the overview is not read."""
    route = inputs.route
    if route is None or inputs.overview_failed:
        return None
    if route == AulaSickReportRoute.AULA:
        reported = inputs.status_now == AulaPresenceStatus.SICK
    else:
        reported = _sick_day(inputs, inputs.today)
    if route == AulaSickReportRoute.NONE:
        block: str | None = "no_route"
    elif reported:
        block = "already_reported"
    elif route == AulaSickReportRoute.AULA and not custody:
        block = "no_custody"
    else:
        block = inputs.lookup if route == AulaSickReportRoute.TABULEX else None
    can_undo = reported and route == AulaSickReportRoute.AULA and custody
    return {"reported": reported, "can_report": block is None, "cannot_report": block, "can_undo": can_undo}


# The day


def child_day(inputs: DayInputs, day: date, attending: Attending | None = None) -> DayFacts:
    """Every fact of the child's `day` that is made of the date alone; its kind as `attending`
    has worked it out, where given."""
    kind = day_kind(inputs, day) if attending is None else attending.kind(day)
    return {
        "date": day.isoformat(),
        "kind": kind,
        "attends": attends_of(kind),
        "school_day": school_day(inputs, day),
        "institution": _institution(inputs, day),
        "holiday": holiday_on(inputs, day),
        "vacation": vacation_on(inputs, day),
        "school": school_on(inputs, day),
        "planned": planned_on(inputs, day),
        "presence": presence_on(inputs, day),
        "wrote": day in inputs.wrote,
    }


# Days off


class Attending:
    """The kind of each date for the child, as one set of inputs tells it, worked out once a date."""

    def __init__(self, inputs: DayInputs) -> None:
        self._inputs = inputs
        self._kinds = dict[date, str | None]()

    def kind(self, day: date) -> str | None:
        """What `day` is for the child."""
        if day not in self._kinds:
            self._kinds[day] = day_kind(self._inputs, day)
        return self._kinds[day]

    def __call__(self, day: date) -> bool | None:
        """Whether the child attends on `day`."""
        return attends_of(self.kind(day))


def _runs_off(attending: Attending, days: Iterable[date]) -> list[tuple[date, date]]:
    """The first and last date of each run of days off that holds one of `days`, in order."""
    runs: list[tuple[date, date]] = []
    for day in sorted(set(days)):
        if attending(day) is not False or (runs and runs[-1][0] <= day <= runs[-1][1]):
            continue
        first, last = day, day
        while attending(first - timedelta(days=1)) is False:
            first -= timedelta(days=1)
        while attending(last + timedelta(days=1)) is False:
            last += timedelta(days=1)
        runs.append((first, last))
    return runs


def _holds_weekday(first: date, last: date) -> bool:
    """Whether a Monday to Friday is among the dates from `first` to `last`."""
    return any((first + timedelta(days=offset)).weekday() < 5 for offset in range((last - first).days + 1))


def _name_of(inputs: DayInputs, dates: Sequence[date]) -> str | None:
    """The closed period's name or holiday's title covering the most of `dates`; ties go to the one
    covering the earliest date, then a closed period before a holiday, then the text."""
    covered = dict[tuple[int, str], list[date]]()
    for day in dates:
        closure = _institution(inputs, day)["closure"]
        holiday = holiday_on(inputs, day)
        named = [(0, closure["name"] if closure is not None and closure["reason"] == "closed_period" else None), (1, None if holiday is None else holiday["title"])]
        for source, text in named:
            if text is not None and text.strip():
                covered.setdefault((source, text.strip()), []).append(day)
    ranked = sorted(covered.items(), key=lambda found: (-len(found[1]), found[1][0], found[0]))
    return ranked[0][0][1] if ranked else None


def _days_off(inputs: DayInputs, attending: Attending, first: date, last: date) -> DaysOff:
    """The run of days off from `first` to `last`."""
    dates = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
    after = last + timedelta(days=1)
    start = first.isoformat() if attending(first - timedelta(days=1)) is True else None
    end = after.isoformat() if attending(after) is True else None
    if _holds_weekday(first, last):
        weekend: bool | None = False
    else:
        weekend = True if start is not None and end is not None else None
    return {"start": start, "end": end, "weekend": weekend, "name": _name_of(inputs, dates)}


def days_off_of(inputs: DayInputs, days: Iterable[date], attending: Attending | None = None) -> dict[date, DaysOff | None]:
    """The run of days off each of `days` is in, every date of one run with an equal one; None
    where the child attends on the date, or it is not known whether it does.

    A run is followed as far as the inputs tell: a bound is None where the date beside the run is
    not known to be attended.
    """
    asked = list(days)
    attending = Attending(inputs) if attending is None else attending
    found: dict[date, DaysOff | None] = dict.fromkeys(asked)
    for first, last in _runs_off(attending, asked):
        run = _days_off(inputs, attending, first, last)
        for day in asked:
            if first <= day <= last:
                found[day] = run
    return found


def _ahead(inputs: DayInputs, day: date) -> str | None:
    """What more of Aula may tell the kind of `day`, not known: its calendar, its hours, or the
    lessons of the weeks after it; None where reading cannot."""
    if not _vacations_read(inputs, day):
        return None
    if _calendar_of(inputs, day) is None:
        return "calendar"
    if inputs.closed is None:
        return None
    if day not in inputs.hours:
        return "hours"
    return "lessons" if timetable_of(inputs) is True else None


def reach_horizon(inputs: DayInputs, start: date, end: date) -> date | None:
    """The latest date whose read tells the runs of days off holding a Monday to Friday, among the
    runs meeting the dates from `start` to the day before `end`: the date after each run, or, where
    the lessons after it tell that date or a weekday of the run, the first date from it with a
    lesson, date.max where none is read; None where there is no such run."""
    attending = Attending(inputs)
    dates = [start + timedelta(days=offset) for offset in range((end - start).days)]
    horizons = list[date]()
    for first, last in _runs_off(attending, dates):
        if not _holds_weekday(first, last):
            continue
        after = last + timedelta(days=1)
        run = (first + timedelta(days=offset) for offset in range((last - first).days + 1))
        by_lessons = (attending.kind(after) is None and _ahead(inputs, after) == "lessons") or any(attending.kind(day) == "no_school" for day in run)
        horizons.append(min((day for day in _lesson_days(inputs) if day >= after), default=date.max) if by_lessons else after)
    return max(horizons, default=None)


def reach_edge(inputs: DayInputs, start: date, end: date) -> date | None:
    """The earliest date that ends a run of days off holding a Monday to Friday, among the runs
    meeting the dates from `start` to the day before `end`, whose kind reading the weeks after
    them may tell; None where there is none.

    A date before `end` counts only where the lessons of the weeks after it may tell it, as its own
    calendar and hours are read with the dates.
    """
    attending = Attending(inputs)
    dates = [start + timedelta(days=offset) for offset in range((end - start).days)]
    edges = list[date]()
    for first, last in _runs_off(attending, dates):
        after = last + timedelta(days=1)
        if not _holds_weekday(first, last) or attending.kind(after) is not None:
            continue
        reason = _ahead(inputs, after)
        if reason == "lessons" or (reason is not None and after >= end):
            edges.append(after)
    return min(edges, default=None)
