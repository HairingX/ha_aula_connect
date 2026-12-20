"""The coordinator that reads an Aula login's profiles, daily overviews, messages and notifications."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, List
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .devices import async_tidy_child_devices, disabled_children
from .child_day import DayInputs, RequestRead, dated_overview, hours_by_day, institution_on, planned_on, plans_by_day, presence_on
from .family import FamilyMemory
from .read_failures import ReadFailures
from .redact import error_text
from .notifications import notified_threads, unread_threads, unread_vacation_requests
from .rights import used
from .schedule import LOOK_AHEAD, presence_due
from .const import ANOMALY_HELP, ANOMALY_WINDOW, CONF_REPORT_NEW, DOMAIN, REPORTED_NEW, anomaly_issue_id, institution_now
from .midnight import async_track_midnight
from .retry import read_twice
from .unknown_values import report_unknown_values
import asyncio
from collections.abc import Awaitable, Callable
import logging

from aula_connect.api.models.constants import AulaWidgetId
from aula_connect.api.models.module import (
    AulaChildProfile,
    AulaClosedDay,
    AulaDailyOverview,
    AulaMessageThread,
    AulaMessageThreadPage,
    AulaOpeningDay,
    AulaPresencePlan,
    AulaProfile,
    AulaSickReportRoute,
    AulaVacation,
    AulaVacationRequest,
    AulaVacationRequestDetail,
    AULA_NOTIFICATION_TYPES,
    sick_route_of,
)
from aula_connect import AnomalyKind
from aula_connect.client import AulaClient
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.aula_proxy_client import AulaProxyClient

_LOGGER = logging.getLogger(__name__)

DATA_COORDINATOR_POLL_INTERVAL = timedelta(minutes=5)
"""How often the notifications are read, which tell when to read the rest."""
THREADS_INTERVAL = timedelta(hours=1)
"""How often the threads are read at the least; a notification of a message read them sooner."""
VACATION_REQUESTS_INTERVAL = timedelta(hours=1)
"""How often the vacation requests are read at the least; a notification of one reads them sooner."""
SUBSCRIBED_INTERVAL = timedelta(minutes=15)
"""How old the threads and the vacation requests may be while they are subscribed to."""

UPDATE_TIMEOUT = timedelta(minutes=4)
"""How long one refresh may take, each part read twice at the most."""

DAILY_OVERVIEWS = "daily overviews"
MESSAGE_THREADS = "message threads"
NOTIFICATIONS = "notifications"
VACATION_REQUESTS = "vacation requests"
PRESENCE_CONFIGURATIONS = "presence configurations"
OPENING_HOURS = "opening hours"
CLOSED_DAYS = "closed days"
VACATIONS = "vacations"
PLANS = "plans"
REQUEST_DAYS = "vacation request days"
DAILY = (OPENING_HOURS, CLOSED_DAYS, VACATIONS, PLANS)
"""The parts read once a day, for the days ahead."""

PLANNED_DAYS = 1
"""How many days after today the plans are read for, besides today's."""
REQUEST_DAYS_KEPT = timedelta(days=60)
"""How long after a vacation request has ended its days are still read."""

CONFIGURATIONS_INTERVAL = timedelta(hours=1)
"""How often the children's presence configurations are read again; they change only with the institution's settings."""

@dataclass
class AulaDataCoordinatorData:
    """What one read of Aula found for the login."""

    device_id: str
    aula_version: int
    profiles: List[AulaProfile]
    children: List[AulaChildProfile]
    daily_overviews: List[AulaDailyOverview]
    message_threads: List[AulaMessageThread]
    notifications: List[AULA_NOTIFICATION_TYPES]
    unreadable: frozenset[str] = frozenset()
    """The parts that failed to read twice in a row; each keeps what was read of it before."""
    vacation_requests: List[AulaVacationRequest] = field(default_factory=lambda: list[AulaVacationRequest]())
    sick_routes: dict[int, AulaSickReportRoute] = field(default_factory=lambda: dict[int, AulaSickReportRoute]())
    """The way each child is reported sick, by its id; a child not read yet is missing."""
    listed_children: List[AulaChildProfile] = field(default_factory=lambda: list[AulaChildProfile]())
    """Every child Aula lists for the login, those whose device is disabled included."""
    more_threads: bool = False
    """Whether Aula has threads further back than `message_threads`."""
    opening: List[AulaOpeningDay] = field(default_factory=lambda: list[AulaOpeningDay]())
    """The institutions' hours, day by day, as last read."""
    opening_from: date | None = None
    opening_through: date | None = None
    """The first and the last day `opening` tells of; None where the hours were never read."""
    closed: List[AulaClosedDay] | None = None
    """The institutions' closed days, such as holidays, as last read; None where never read."""
    vacations: List[AulaVacation] | None = None
    """The vacations registered for the children, as last read; None where never read."""
    plans: List[AulaPresencePlan] | None = None
    """The children's plans of the days from `plans_from` to `plans_through`, as last read; None where never read."""
    plans_from: date | None = None
    plans_through: date | None = None
    requests_read: bool = False
    """Whether `vacation_requests` were ever read."""
    request_days: dict[int, AulaVacationRequestDetail | None] = field(default_factory=lambda: dict[int, AulaVacationRequestDetail | None]())
    """The answered days of each vacation request, by its response id; None where they could not be read."""
    registers_presence: frozenset[int] | None = None
    """The ids of the children the latest daily overviews read listed; None where they were never read."""

    @property
    def overview_failed(self) -> bool:
        """Whether the latest read of the daily overviews failed."""
        return DAILY_OVERVIEWS in self.unreadable


def daily_inputs(data: AulaDataCoordinatorData, memory: FamilyMemory, child: AulaChildProfile, today: date, failed: bool) -> DayInputs:
    """What the coordinator and the memory hold of the child, for its facts by `today`; `failed`
    where the latest read of the daily overviews failed."""
    requests = None
    if data.requests_read:
        oldest = today - REQUEST_DAYS_KEPT
        requests = [
            RequestRead(request, data.request_days.get(request.response_id))
            for request in data.vacation_requests
            if request.child_id == child.id and request.end_date >= oldest
        ]
    return DayInputs(
        child=child,
        today=today,
        hours=hours_by_day(data.opening, child.institution_code, data.opening_from, data.opening_through),
        closed=data.closed,
        vacations=data.vacations,
        requests=requests,
        plans={} if data.plans is None else plans_by_day(data.plans, child.id, data.plans_from, data.plans_through),
        records=memory.records(child.id),
        sick_days=memory.sick_days(child.id),
        wrote=memory.wrote_days(child.id),
        held=memory.held(child.id),
        held_since=memory.held_since,
        route=data.sick_routes.get(child.id),
        registers_presence=None if data.registers_presence is None else child.id in data.registers_presence,
        overview_failed=failed,
        # Aula's switch of a sick report reads the status as it is now, whatever date it is of.
        status_now=next((found.status for found in data.daily_overviews if found.institution_profile.id == child.id), None),
        lookup=memory.lookup(child.id),
    )


@dataclass
class _Bookkeeping:
    """What the coordinator knows of what it has read from Aula, besides the data itself."""

    read_at: dict[str, datetime] = field(default_factory=lambda: dict[str, datetime]())
    """When each part was last read."""
    notified: dict[str, frozenset[int]] = field(default_factory=lambda: dict[str, frozenset[int]]())
    """What the notifications told of the threads and the vacation requests when they were read."""
    presence_due: datetime | None = None
    daily_read: date | None = None
    """The day the daily parts were last read in full on."""
    daily_failed_at: datetime | None = None
    """When a read of the daily parts last failed; None where the last did not."""
    details_read: dict[int, date] = field(default_factory=lambda: dict[int, date]())
    """The day each vacation request's days were last read on, by its response id."""
    unanswered: dict[int, bool] = field(default_factory=lambda: dict[int, bool]())
    """Whether each vacation request waited for an answer when its days were last asked for."""
    details_failed: dict[int, datetime] = field(default_factory=lambda: dict[int, datetime]())
    """When reading each vacation request's days last failed, by its response id; none where it did not."""
    routes_read: datetime | None = None
    mismatches: int = 0
    """How many times the unread threads read did not match the notifications of messages."""

    def copy(self) -> _Bookkeeping:
        """A copy to change, apart from this one."""
        return replace(
            self,
            read_at=dict(self.read_at),
            notified=dict(self.notified),
            details_read=dict(self.details_read),
            unanswered=dict(self.unanswered),
            details_failed=dict(self.details_failed),
        )


MAX_DETAILS = 10
"""How many details a repair issue names before it says how many more there are."""


def _listed(details: list[str]) -> str:
    shown = ", ".join(details[:MAX_DETAILS])
    return shown if len(details) <= MAX_DETAILS else f"{shown} +{len(details) - MAX_DETAILS}"


class AulaDataCoordinator(DataUpdateCoordinator[AulaDataCoordinatorData]):
    """Reads the login's notifications from Aula at each refresh, and the rest where it is due:
    the threads and vacation requests at least hourly and when their notifications change, and
    the children's presence when it is worth reading."""

    _client: AulaClient

    def __init__(
        self, device_id: str, hass: HomeAssistant, client: AulaClient, config_entry: ConfigEntry, memory: FamilyMemory
    ):
        super().__init__(
            hass,
            _LOGGER,
            name="general",
            config_entry=config_entry,
            update_interval=DATA_COORDINATOR_POLL_INTERVAL,
            always_update=True,
        )
        self._client = client
        self._memory = memory
        self._partly_unreadable = False
        self.device_id = device_id
        self._entry_id = config_entry.entry_id
        self._report_new = config_entry.options.get(CONF_REPORT_NEW) is True
        self._watching_since = dt_util.utcnow()
        self.aula_version = client.aula_version
        self._forced = False
        self._midnight = False
        self._day_listeners: list[CALLBACK_TYPE] = []
        # A read works on a copy, kept only once its data is: a read thrown away leaves no trace.
        self._book = _Bookkeeping()
        self._asked = set[str]()
        self._subscribed = dict[str, int]()
        # A round and a read of parts apart from it each build on what the other read.
        self._lock = asyncio.Lock()
        self.failures = ReadFailures()
        """The latest failure of each part it reads."""

        _LOGGER.debug(f"Coordinator {device_id} initialized")

    async def _async_setup(self) -> None:
        """Check that Aula can be reached with the entry's login."""
        try:
            await self._client.connection_check()
        except AulaCredentialError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="login_expired") from err
        except Exception as err:
            # Not chained: the error's own text holds the access token, which a traceback would log.
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": error_text(err)}
            ) from None

    async def _async_update_data(self) -> AulaDataCoordinatorData:
        """Read the login's data from Aula, a part it cannot read left empty.

        A round that fails is thrown away whole: what it read counts as not read, and what it was
        asked to read is asked of the next.
        """
        try:
            async with self._lock:
                forced, self._forced = self._forced, False
                midnight, self._midnight = self._midnight, False
                asked, self._asked = self._asked, set[str]()
                book = self._book.copy()
                try:
                    async with asyncio.timeout(UPDATE_TIMEOUT.total_seconds()):
                        data = await self._fetch_data(book, forced, asked, midnight)
                    if isinstance(data, Exception):
                        raise data
                except Exception:
                    # What a failed round was asked to read is asked of the next.
                    self._forced = self._forced or forced
                    self._asked.update(asked)
                    raise
                self._book = book
                return data
        except AulaCredentialError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="login_expired") from err
        except Exception as err:
            # Not chained: the error's own text holds the access token, which a traceback would log.
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": error_text(err)}
            ) from None
        finally:
            self._report_anomalies()

    def _report_anomalies(self) -> None:
        """Raise the issue of each value Aula sent that is not known; and ask for the diagnostics,
        one issue a kind, while Aula sends anything else not known, where the options ask to be
        told, else only log it, and take away an issue left from before.

        An issue goes once nothing of its kind was met within the window; an issue left from
        before the client was made stays until the client has watched a whole window, as deleting
        it would forget that the user ignored it.
        """
        report_unknown_values(self.hass, self._client.anomalies())
        now = dt_util.utcnow()
        found: dict[AnomalyKind, list[str]] = {}
        for anomaly in self._client.anomalies(since=now - ANOMALY_WINDOW):
            if anomaly.kind in REPORTED_NEW:
                found.setdefault(anomaly.kind, []).append(anomaly.detail)
        # Only those who help develop Aula Connect are asked: no one else can act on it.
        if not self._report_new:
            for kind in REPORTED_NEW:
                ir.async_delete_issue(self.hass, DOMAIN, anomaly_issue_id(kind, self._entry_id))
            for kind, details in found.items():
                _LOGGER.debug("Aula sent what is not known (%s): %s", kind.value, _listed(sorted(details)))
            return
        watched_a_window = now - self._watching_since >= ANOMALY_WINDOW
        for kind in REPORTED_NEW:
            issue = anomaly_issue_id(kind, self._entry_id)
            details = found.get(kind)
            if details is None:
                if watched_a_window:
                    ir.async_delete_issue(self.hass, DOMAIN, issue)
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=kind.value,
                translation_placeholders={"details": _listed(sorted(details))},
                learn_more_url=ANOMALY_HELP[kind],
            )

    async def async_request_refresh(self) -> None:
        """Read everything anew, as a user or an action asked, whatever is due; asked again within
        the cooldown, once at its end."""
        self._forced = True
        await super().async_request_refresh()

    @callback
    def async_follow_days(self) -> CALLBACK_TYPE:
        """Tell the day listeners and read Aula at each of the institutions' midnights, as the
        children's days begin anew; returns how to stop."""

        async def midnight(_: datetime) -> None:
            for listener in list(self._day_listeners):
                listener()
            # A daily overview read at midnight would date the day before's status to the new date.
            self._forced = self._midnight = True
            await super(AulaDataCoordinator, self).async_request_refresh()

        return async_track_midnight(self.hass, midnight)

    @callback
    def async_listen_days(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `listener` at each of the institutions' midnights, until the returned callback."""
        self._day_listeners.append(listener)
        return lambda: self._day_listeners.remove(listener)

    async def async_read_everything(self) -> None:
        """Read everything anew at once, whatever is due."""
        self._forced = True
        await self.async_refresh()

    async def async_request_read(self, *parts: str) -> None:
        """Read `parts` in a round asked for now, besides the notifications and what is due; asked
        again within the cooldown, once at its end."""
        self._asked.update(parts)
        await super().async_request_refresh()

    @property
    def mismatches(self) -> int:
        """How many times the unread threads read did not match the notifications of messages."""
        return self._book.mismatches

    def has_read(self, part: str) -> bool:
        """Whether `part` was ever read from Aula, rather than left empty as it could not be."""
        return part in self._book.read_at

    def read_at(self, part: str) -> datetime | None:
        """When `part` was last read from Aula; None where it never was."""
        return self._book.read_at.get(part)

    @callback
    def async_subscribe(self, what: str) -> CALLBACK_TYPE:
        """Count the threads or the vacation requests as subscribed to until the returned callback is
        called; while subscribed to, they are read once older than SUBSCRIBED_INTERVAL, and now where they are."""
        self._subscribed[what] = self._subscribed.get(what, 0) + 1
        self.async_read_soon(what, older_than=SUBSCRIBED_INTERVAL)

        @callback
        def unsubscribe() -> None:
            self._subscribed[what] -= 1

        return unsubscribe

    @callback
    def async_read_soon(self, *parts: str, older_than: timedelta = timedelta(0)) -> None:
        """Read `parts` apart from a round, in the background."""
        entry = self.config_entry
        assert entry is not None
        entry.async_create_background_task(self.hass, self.async_read(*parts, older_than=older_than), "aula_connect read", eager_start=False)

    async def async_read(self, *parts: str, older_than: timedelta = timedelta(0)) -> bool:
        """Read now those of `parts` read longer than `older_than` ago, apart from a round and
        without its login check, and what notifications that came or went have read; whether Aula
        accepted the login.

        A part that cannot be read keeps what was read of it before; a login Aula no longer
        accepts is asked for again. It never raises.
        """
        async with self._lock:
            data = self.data
            now = institution_now()
            due = {part for part in parts if (read_at := self._book.read_at.get(part)) is None or now - read_at >= older_than}
            if not due:
                return True
            book = self._book.copy()
            try:
                found = await self._read_parts(book, data, due, now)
            except AulaCredentialError:
                entry = self.config_entry
                assert entry is not None
                entry.async_start_reauth(self.hass)
                return False
            self._book = book
            self.data = replace(data, **found)
        self.async_update_listeners()
        return True

    async def _read_parts(self, book: _Bookkeeping, data: AulaDataCoordinatorData, parts: set[str], now: datetime) -> dict[str, Any]:
        """The fields of `data` read anew of `parts`, and of what the notifications read have made due."""
        entry = self.config_entry
        assert entry is not None
        wanted = used(entry)
        children = data.children
        found = dict[str, Any]()

        async def part[T](what: str, read: Callable[[], Awaitable[T]]) -> T | None:
            try:
                value = await read()
            except AulaCredentialError:
                raise
            except Exception as err:
                # Not raised, so that no traceback logs the access token its text may hold.
                _LOGGER.warning("Aula could not be read for %s: %s", what, self.failures.failed(what, err))
                return None
            self.failures.read(what)
            book.read_at[what] = now
            return value

        if NOTIFICATIONS in parts:
            notifications = await part(NOTIFICATIONS, lambda: self._client.get_notifications(children))
            if notifications is not None:
                found["notifications"] = notifications
                if book.notified.get(MESSAGE_THREADS, notified_threads(notifications)) != notified_threads(notifications):
                    parts = {*parts, MESSAGE_THREADS}
                if book.notified.get(VACATION_REQUESTS, unread_vacation_requests(notifications)) != unread_vacation_requests(notifications):
                    parts = {*parts, VACATION_REQUESTS}
        notifications = found.get("notifications", data.notifications)
        if MESSAGE_THREADS in parts and wanted & {"unread", "messages_read"}:
            newest = await part(MESSAGE_THREADS, lambda: self._client.get_message_thread_page(0))
            if newest is not None:
                found["message_threads"] = newest.threads
                found["more_threads"] = newest.more
                self._threads_read(book, newest.threads, notified_threads(notifications))
        if VACATION_REQUESTS in parts and children:
            requests = await part(VACATION_REQUESTS, lambda: self._client.get_vacation_requests(children))
            if requests is not None:
                found["vacation_requests"] = requests
                found["requests_read"] = True
                book.notified[VACATION_REQUESTS] = unread_vacation_requests(notifications)
                found["request_days"] = await self._read_request_days(book, requests, data.request_days, now, REQUEST_DAYS in parts)
        if children and parts & {VACATIONS, PLANS}:
            failed = dict[str, str]()
            found.update(await self._read_daily(book, children, now, failed, parts & {VACATIONS, PLANS}))
            for what, text in failed.items():
                _LOGGER.warning("Aula could not be read for %s: %s", what, text)
        if DAILY_OVERVIEWS in parts and children:
            overviews = await part(DAILY_OVERVIEWS, lambda: self._client.get_daily_overviews(data.profiles))
            if overviews is not None:
                found["daily_overviews"] = overviews
                found["registers_presence"] = frozenset(overview.institution_profile.id for overview in overviews)
                found["unreadable"] = data.unreadable - {DAILY_OVERVIEWS}
                read = replace(data, **found)
                self._date_overviews(read, children, overviews, now)
                book.presence_due = self._next_presence(read, now)
        return found

    @staticmethod
    def _threads_read(book: _Bookkeeping, threads: List[AulaMessageThread], notified: frozenset[int]) -> None:
        """Take in threads just read, the threads Aula notified of when they were read being `notified`."""
        book.notified[MESSAGE_THREADS] = notified
        if unread_threads(threads) != notified:
            book.mismatches += 1

    def _date_overviews(self, data: AulaDataCoordinatorData, children: List[AulaChildProfile], overviews: List[AulaDailyOverview], now: datetime) -> None:
        """Keep each child's overview, read at `now`, as the record of the date it tells of, where it tells of one."""
        day = now.date()
        for child in children:
            overview = next((found for found in overviews if found.institution_profile.id == child.id), None)
            if overview is None:
                continue
            code = child.institution_code
            institution = institution_on(code, day, hours_by_day(data.opening, code, data.opening_from, data.opening_through), data.closed)
            registration = dated_overview(overview, now, institution)
            if registration is not None:
                self._memory.note_registration(child.id, registration)

    def _next_presence(self, data: AulaDataCoordinatorData, now: datetime) -> datetime:
        today = now.date()
        due = [now + timedelta(days=1)]
        for child in data.children:
            inputs = daily_inputs(data, self._memory, child, today, False)
            due.append(presence_due(now, child, presence_on(inputs, today)["state"], planned_on(inputs, today), data.opening))
        return min(due)

    def weekly_plans_supported(self) -> bool:
        """Whether the login's institutions offer weekly plans."""
        return self._client.has_widget(AulaWidgetId.WEEKPLAN_PARENTS)

    def easyiq_weekplan_supported(self) -> bool:
        """Whether the login's institutions offer EasyIQ weekly plans."""
        return self._client.has_widget(AulaWidgetId.EASYIQ_WEEKPLAN)

    def reminders_supported(self) -> bool:
        """Whether the login's institutions offer reminders."""
        return self._client.has_widget(AulaWidgetId.REMINDERS)

    def newsletter_supported(self) -> bool:
        """Whether the login's institutions offer MinUddannelse newsletters."""
        return self._client.has_widget(AulaWidgetId.MY_EDUCATION_WEEKLETTER)

    def assignments_supported(self) -> bool:
        """Whether the login's institutions offer MinUddannelse assignments."""
        return self._client.has_widget(AulaWidgetId.MY_EDUCATION_ASSIGNMENTS)

    async def _fetch_data(self, book: _Bookkeeping, forced: bool, asked: set[str], midnight: bool = False) -> AulaDataCoordinatorData|Exception:
        try:
            logindata = await read_twice("the login", self._client.login)
            profiles = logindata.profiles
            has_tabulex = any(AulaProxyClient.is_tabulex(widget.widget_supplier, widget.url) for widget in logindata.widgets)
            self.aula_version = logindata.api_version
        except AulaCredentialError:
            raise
        except Exception as ex:
            return ex

        listed = [child for profile in profiles for child in profile.children]
        async_tidy_child_devices(self.hass, self._entry_id, listed)
        # A child whose device is disabled is left out before anything is asked of Aula for it.
        left_out = disabled_children(self.hass, self._entry_id, listed)
        profiles = [
            replace(profile, children=[child for child in profile.children if child.id not in left_out])
            for profile in profiles
        ]
        children = [child for profile in profiles for child in profile.children]
        before = self.data
        failures = dict[str, str]()
        now = institution_now()

        entry = self.config_entry
        assert entry is not None
        wanted = used(entry)

        def due(what: str, interval: timedelta, notified: frozenset[int]) -> bool:
            # Read where asked, where it is not yet, where its interval passed, or where the
            # notifications of it changed: one came, or one went as it was seen in Aula.
            read_at = book.read_at.get(what)
            if self._subscribed.get(what):
                interval = min(interval, SUBSCRIBED_INTERVAL)
            return (
                forced or what in asked or read_at is None or now - read_at >= interval or book.notified.get(what) != notified
            )

        async def part[T](
            what: str, read: Callable[[], Awaitable[T]], kept: T, complete: Callable[[T], bool] = lambda _: True
        ) -> tuple[T, bool]:
            try:
                found = await read_twice(what, read, complete)
            except AulaCredentialError:
                raise
            except Exception as ex:
                failures[what] = self.failures.failed(what, ex)
                return kept, False
            self.failures.read(what)
            book.read_at[what] = now
            return found, True

        def every_child(overviews: List[AulaDailyOverview]) -> bool:
            present = {overview.institution_profile.id for overview in overviews}
            return all(child.id in present for child in children)

        notifications, _ = await part(NOTIFICATIONS, lambda: self._client.get_notifications(children), before.notifications if before else [])
        about_messages = notified_threads(notifications)
        about_requests = unread_vacation_requests(notifications)

        newest = AulaMessageThreadPage(before.message_threads, before.more_threads) if before else AulaMessageThreadPage([], False)
        # What no right of the entry's uses is not read from Aula at all.
        if not wanted & {"unread", "messages_read"}:
            newest = AulaMessageThreadPage([], False)
        elif due(MESSAGE_THREADS, THREADS_INTERVAL, about_messages):
            newest, read = await part(MESSAGE_THREADS, lambda: self._client.get_message_thread_page(0), newest)
            if read:
                self._threads_read(book, newest.threads, about_messages)

        vacation_requests = before.vacation_requests if before else []
        requests_read = before.requests_read if before else False
        request_days = before.request_days if before else {}
        if due(VACATION_REQUESTS, VACATION_REQUESTS_INTERVAL, about_requests) or REQUEST_DAYS in asked:
            vacation_requests, read = await part(VACATION_REQUESTS, lambda: self._client.get_vacation_requests(children), vacation_requests)
            if read:
                book.notified[VACATION_REQUESTS] = about_requests
                requests_read = True
        if requests_read:
            request_days = await self._read_request_days(book, vacation_requests, request_days, now, forced or REQUEST_DAYS in asked)

        daily: dict[str, Any] = {
            "opening": before.opening if before else [],
            "opening_from": before.opening_from if before else None,
            "opening_through": before.opening_through if before else None,
            "closed": before.closed if before else None,
            "vacations": before.vacations if before else None,
            "plans": before.plans if before else None,
            "plans_from": before.plans_from if before else None,
            "plans_through": before.plans_through if before else None,
        }
        if children:
            daily.update(await self._read_daily(book, children, now, failures, set(asked) & {VACATIONS, PLANS}))
        read_overviews = False
        daily_overviews = before.daily_overviews if before else []
        registers_presence = before.registers_presence if before else None
        if children and (
            (forced and not midnight)
            or DAILY_OVERVIEWS in asked
            or book.presence_due is None
            or now >= book.presence_due
        ):
            daily_overviews, read_overviews = await part(DAILY_OVERVIEWS, lambda: self._client.get_daily_overviews(profiles), daily_overviews, every_child)
            if read_overviews:
                registers_presence = frozenset(overview.institution_profile.id for overview in daily_overviews)

        sick_routes = (
            await self._presence_configurations(book, children, has_tabulex, before.sick_routes if before else {}, failures)
            if "sick_reports" in wanted
            else {}
        )

        if failures:
            # Logged once when Aula can be read only in part, and once when it can be read in full.
            if not self._partly_unreadable:
                self._partly_unreadable = True
                _LOGGER.warning("Aula could be read only in part, twice in a row: %s", "; ".join(f"{what}: {error}" for what, error in failures.items()))
        elif self._partly_unreadable:
            self._partly_unreadable = False
            _LOGGER.info("Aula can be read in full again")

        data = AulaDataCoordinatorData(
            aula_version=self.aula_version,
            children=children,
            daily_overviews=daily_overviews,
            device_id=self.device_id,
            message_threads=newest.threads,
            more_threads=newest.more,
            notifications=notifications,
            unreadable=frozenset(failures),
            profiles=profiles,
            vacation_requests=vacation_requests,
            sick_routes=sick_routes,
            listed_children=listed,
            requests_read=requests_read,
            request_days=request_days,
            registers_presence=registers_presence,
            **daily,
        )
        if read_overviews:
            self._date_overviews(data, children, daily_overviews, now)
            book.presence_due = self._next_presence(data, now)
        return data

    async def _read_daily(
        self, book: _Bookkeeping, children: List[AulaChildProfile], now: datetime, failures: dict[str, str], asked: set[str]
    ) -> dict[str, Any]:
        """The fields read anew of the institutions' hours and closed days, the children's vacations
        and their plans of today and tomorrow: those `asked`, and all once a day, a read that failed
        tried again an hour after it failed; a part that fails keeps what was read of it before."""
        today = now.date()
        daily_due = book.daily_read != today and (book.daily_failed_at is None or now - book.daily_failed_at >= CONFIGURATIONS_INTERVAL)
        wanted = set(DAILY) if daily_due else asked
        found = dict[str, Any]()
        through = today + timedelta(days=LOOK_AHEAD)
        planned_through = today + timedelta(days=PLANNED_DAYS)
        reads: dict[str, Callable[[], Awaitable[Any]]] = {
            CLOSED_DAYS: lambda: self._client.get_closed_days(children),
            OPENING_HOURS: lambda: self._client.get_opening_hours(children, today, through),
            VACATIONS: lambda: self._client.get_vacations(children),
            PLANS: lambda: self._client.get_presence_plans(children, today, planned_through),
        }
        failed = False
        for what in DAILY:
            if what not in wanted:
                continue
            try:
                value = await read_twice(what, reads[what])
            except AulaCredentialError:
                raise
            except Exception as ex:
                failures[what] = self.failures.failed(what, ex)
                failed = True
                continue
            self.failures.read(what)
            book.read_at[what] = now
            if what == CLOSED_DAYS:
                found["closed"] = value
            elif what == OPENING_HOURS:
                found.update(opening=value, opening_from=today, opening_through=through)
            elif what == VACATIONS:
                found["vacations"] = value
            else:
                found.update(plans=value, plans_from=today, plans_through=planned_through)
        if daily_due:
            book.daily_failed_at = now if failed else None
            book.daily_read = None if failed else today
        return found

    async def _read_request_days(
        self,
        book: _Bookkeeping,
        requests: List[AulaVacationRequest],
        kept: dict[int, AulaVacationRequestDetail | None],
        now: datetime,
        again: bool,
    ) -> dict[int, AulaVacationRequestDetail | None]:
        """The answered days of each vacation request: read where first listed, where its answer was
        given or taken since, once a day, and all where `again`; one that failed an hour after it
        failed; none of a request ended long ago."""
        today = now.date()
        days = dict[int, AulaVacationRequestDetail | None]()
        for request in requests:
            if request.end_date < today - REQUEST_DAYS_KEPT:
                continue
            key = request.response_id
            flipped = book.unanswered.get(key, request.missing_answer) != request.missing_answer
            failed_at = book.details_failed.get(key)
            waiting = failed_at is not None and now - failed_at < CONFIGURATIONS_INTERVAL
            due = again or flipped or (not waiting and (key not in kept or kept[key] is None or book.details_read.get(key) != today))
            if not due:
                days[key] = kept.get(key)
                continue
            book.unanswered[key] = request.missing_answer
            try:
                days[key] = await self._client.get_vacation_request(key)
            except AulaCredentialError:
                raise
            except Exception as ex:
                _LOGGER.warning("Aula could not be read for %s: %s", REQUEST_DAYS, self.failures.failed(REQUEST_DAYS, ex, key))
                days[key] = None
                book.details_failed[key] = now
                continue
            self.failures.read(REQUEST_DAYS, key)
            book.details_read[key] = today
            book.details_failed.pop(key, None)
        return days

    async def _presence_configurations(
        self,
        book: _Bookkeeping,
        children: List[AulaChildProfile],
        has_tabulex: bool,
        kept: dict[int, AulaSickReportRoute],
        failures: dict[str, str],
    ) -> dict[int, AulaSickReportRoute]:
        """The way each child is reported sick, by the children's presence configurations, read
        in one request again once CONFIGURATIONS_INTERVAL has passed."""
        now = dt_util.utcnow()
        if book.routes_read is not None and now - book.routes_read < CONFIGURATIONS_INTERVAL and all(
            child.id in kept for child in children
        ):
            return kept
        try:
            configurations = await read_twice(PRESENCE_CONFIGURATIONS, lambda: self._client.get_presence_configurations(children))
        except AulaCredentialError:
            raise
        except Exception as ex:
            failures[PRESENCE_CONFIGURATIONS] = self.failures.failed(PRESENCE_CONFIGURATIONS, ex)
            return kept
        self.failures.read(PRESENCE_CONFIGURATIONS)
        routes = {child.id: sick_route_of(configurations, child, has_tabulex) for child in children}
        book.routes_read = now
        return routes