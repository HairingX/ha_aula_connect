"""The coordinator that reads an Aula login's profiles, daily overviews, messages and notifications."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, List
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .devices import async_tidy_child_devices, disabled_children
from .family import FamilyMemory
from .read_failures import ReadFailures
from .redact import error_text
from .notifications import notified_threads, unread_threads, unread_vacation_requests
from .rights import used
from .schedule import LOOK_AHEAD, hours_on, presence_due
from .const import ANOMALY_HELP, ANOMALY_WINDOW, CONF_REPORT_NEW, DOMAIN, anomaly_issue_id
from .retry import read_twice
import asyncio
from collections.abc import Awaitable, Callable, Iterable
import logging

from aula_connect.api.models.constants import AulaWidgetId
from aula_connect.api.models.module import (
    AulaChildProfile,
    AulaClosedDay,
    AulaDailyOverview,
    AulaMessageThread,
    AulaMessageThreadPage,
    AulaOpeningDay,
    AulaPresenceStatus,
    AulaProfile,
    AulaSickReportRoute,
    AulaVacationRequest,
    AULA_NOTIFICATION_TYPES
)
from aula_connect import AnomalyKind
from aula_connect.client import AulaClient
from aula_connect.api.aula_errors import AulaCredentialError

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
SICK_ROUTES = "sick report routes"
OPENING_HOURS = "opening hours"
CLOSED_DAYS = "closed days"

SICK_ROUTES_INTERVAL = timedelta(hours=1)
"""How often the way each child is reported sick is read again; it changes only with the institution's settings."""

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
    overviews_read_on: date | None = None
    """The local day `daily_overviews` were read on."""
    opening: List[AulaOpeningDay] = field(default_factory=lambda: list[AulaOpeningDay]())
    """The institutions' hours, day by day, as last read."""
    opening_through: date | None = None
    """The last day `opening` tells of; None where the hours were never read."""
    closed: List[AulaClosedDay] = field(default_factory=lambda: list[AulaClosedDay]())
    """The institutions' closed days, such as holidays, as last read."""

    def overview(self, child: AulaChildProfile) -> AulaDailyOverview | None:
        """The child's daily overview of today, as last read; None where none of today's is, as on
        a day its institution is not open."""
        today = dt_util.now().date()
        if self.overviews_read_on != today:
            return None
        return todays_overview(self.daily_overviews, child, today, self.opening, self.opening_through, self.closed)

    def open_today(self, child: AulaChildProfile) -> bool:
        """Whether the child's institution is open today by the hours and the closed days read;
        True where neither tells of today."""
        return institution_open(child, dt_util.now().date(), self.opening, self.opening_through, self.closed)


def institution_open(
    child: AulaChildProfile, day: date, opening: Iterable[AulaOpeningDay], through: date | None, closed: Iterable[AulaClosedDay]
) -> bool:
    """Whether the child's institution is open on `day`: not on one of its `closed` days, nor on a
    closed day or a weekend day the hours `opening`, read to `through`, tell no hours for; True
    where neither reaches `day`."""
    if any(found.institution_code == child.institution_code and found.start_date <= day <= found.end_date for found in closed):
        return False
    return through is None or day > through or hours_on(day, child.institution_code, opening, None) is not None


def todays_overview(
    overviews: Iterable[AulaDailyOverview],
    child: AulaChildProfile,
    today: date,
    opening: Iterable[AulaOpeningDay],
    through: date | None,
    closed: Iterable[AulaClosedDay],
) -> AulaDailyOverview | None:
    """The child's overview among `overviews`, read on `today`, where it tells of today.

    Aula's daily overview names no day, and on a day the institution is not open it tells the last
    day the child was registered: an overview is today's only on a day the institution is open by
    the hours and the closed days read, or where they do not reach today.
    """
    if not institution_open(child, today, opening, through, closed):
        return None
    return next((found for found in overviews if found.institution_profile.id == child.id), None)

def pending_vacation_requests(data: AulaDataCoordinatorData, child: AulaChildProfile) -> List[AulaVacationRequest]:
    """The child's vacation requests that wait for an answer and can still be answered today."""
    today = dt_util.now().date()
    return [
        request for request in data.vacation_requests
        if request.child_id == child.id and request.missing_answer and request.answerable(today)
    ]


@dataclass
class _Bookkeeping:
    """What the coordinator knows of what it has read from Aula, besides the data itself."""

    read_at: dict[str, datetime] = field(default_factory=lambda: dict[str, datetime]())
    """When each part was last read."""
    notified: dict[str, frozenset[int]] = field(default_factory=lambda: dict[str, frozenset[int]]())
    """What the notifications told of the threads and the vacation requests when they were read."""
    presence_due: datetime | None = None
    opening: List[AulaOpeningDay] = field(default_factory=lambda: list[AulaOpeningDay]())
    opening_read: date | None = None
    opening_through: date | None = None
    """The last day `opening` tells of; None where the hours were never read."""
    closed: List[AulaClosedDay] = field(default_factory=lambda: list[AulaClosedDay]())
    """The institutions' closed days, as last read."""
    routes_read: datetime | None = None
    mismatches: int = 0
    """How many times the unread threads read did not match the notifications of messages."""

    def copy(self) -> _Bookkeeping:
        """A copy to change, apart from this one."""
        return replace(self, read_at=dict(self.read_at), notified=dict(self.notified))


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
                asked, self._asked = self._asked, set[str]()
                book = self._book.copy()
                try:
                    async with asyncio.timeout(UPDATE_TIMEOUT.total_seconds()):
                        data = await self._fetch_data(book, forced, asked)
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
        """Ask for the diagnostics, one issue a kind, while Aula sends what is not known, where
        the options ask to be told; else only log it, and take away an issue left from before.

        An issue goes once nothing of its kind was met within the window; an issue left from
        before the client was made stays until the client has watched a whole window, as deleting
        it would forget that the user ignored it.
        """
        now = dt_util.utcnow()
        found: dict[AnomalyKind, list[str]] = {}
        for anomaly in self._client.anomalies(since=now - ANOMALY_WINDOW):
            found.setdefault(anomaly.kind, []).append(anomaly.detail)
        # Only those who help develop Aula Connect are asked: no one else can act on it.
        if not self._report_new:
            for kind in AnomalyKind:
                ir.async_delete_issue(self.hass, DOMAIN, anomaly_issue_id(kind, self._entry_id))
            for kind, details in found.items():
                _LOGGER.debug("Aula sent what is not known (%s): %s", kind.value, _listed(sorted(details)))
            return
        watched_a_window = now - self._watching_since >= ANOMALY_WINDOW
        for kind in AnomalyKind:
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
        """Read Aula at each local midnight, as the children's days begin anew; returns how to stop."""
        return async_track_time_change(self.hass, self._async_midnight, hour=0, minute=0, second=0)

    async def _async_midnight(self, _: datetime) -> None:
        await self.async_request_refresh()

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
            now = dt_util.now()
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
                book.notified[VACATION_REQUESTS] = unread_vacation_requests(notifications)
        if DAILY_OVERVIEWS in parts and children:
            overviews = await part(DAILY_OVERVIEWS, lambda: self._client.get_daily_overviews(data.profiles))
            if overviews is not None:
                found["daily_overviews"] = overviews
                found["overviews_read_on"] = now.date()
                self._note_overviews(book, children, overviews, now.date())
                book.presence_due = self._next_presence(book, now, children, overviews)
        return found

    @staticmethod
    def _threads_read(book: _Bookkeeping, threads: List[AulaMessageThread], notified: frozenset[int]) -> None:
        """Take in threads just read, the threads Aula notified of when they were read being `notified`."""
        book.notified[MESSAGE_THREADS] = notified
        if unread_threads(threads) != notified:
            book.mismatches += 1

    def _note_overviews(self, book: _Bookkeeping, children: List[AulaChildProfile], overviews: List[AulaDailyOverview], day: date) -> None:
        """Remember of each child shown whether it is sick on `day`, and when it came and went,
        where its overview read on `day` tells of that day; a day its institution is not open is
        forgotten."""
        for child in children:
            if not institution_open(child, day, book.opening, book.opening_through, book.closed):
                self._memory.note_presence(child.id, day, None, None)
                continue
            overview = todays_overview(overviews, child, day, book.opening, book.opening_through, book.closed)
            if overview is None:
                continue
            if overview.status == AulaPresenceStatus.SICK:
                self._memory.note_sick(child.id, day)
            self._memory.note_presence(child.id, day, overview.check_in_time, overview.check_out_time)

    @staticmethod
    def _next_presence(book: _Bookkeeping, now: datetime, children: List[AulaChildProfile], overviews: List[AulaDailyOverview]) -> datetime:
        return min(
            presence_due(now, child, next((found for found in overviews if found.institution_profile.id == child.id), None), book.opening)
            for child in children
        )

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

    async def _fetch_data(self, book: _Bookkeeping, forced: bool, asked: set[str]) -> AulaDataCoordinatorData|Exception:
        try:
            logindata = await read_twice("the login", self._client.login)
            profiles = logindata.profiles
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
        now = dt_util.now()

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
        if due(VACATION_REQUESTS, VACATION_REQUESTS_INTERVAL, about_requests):
            vacation_requests, read = await part(VACATION_REQUESTS, lambda: self._client.get_vacation_requests(children), vacation_requests)
            if read:
                book.notified[VACATION_REQUESTS] = about_requests

        today = now.date()
        read_overviews = False
        await self._read_opening_hours(book, children, today, failures)
        # An overview tells at most of the day it was read on, so one of an earlier day is not kept.
        overviews_read_on = before.overviews_read_on if before else None
        daily_overviews = before.daily_overviews if before and overviews_read_on == today else []
        if children and (
            forced
            or DAILY_OVERVIEWS in asked
            or overviews_read_on != today
            or book.presence_due is None
            or now >= book.presence_due
        ):
            daily_overviews, read_overviews = await part(DAILY_OVERVIEWS, lambda: self._client.get_daily_overviews(profiles), daily_overviews, every_child)
            if read_overviews:
                overviews_read_on = today
                book.presence_due = self._next_presence(book, now, children, daily_overviews)

        sick_routes = await self._sick_routes(book, children, before.sick_routes if before else {}, failures) if "sick_reports" in wanted else {}

        if read_overviews:
            self._note_overviews(book, children, daily_overviews, today)

        if failures:
            # Logged once when Aula can be read only in part, and once when it can be read in full.
            if not self._partly_unreadable:
                self._partly_unreadable = True
                _LOGGER.warning("Aula could be read only in part, twice in a row: %s", "; ".join(f"{what}: {error}" for what, error in failures.items()))
        elif self._partly_unreadable:
            self._partly_unreadable = False
            _LOGGER.info("Aula can be read in full again")

        return AulaDataCoordinatorData(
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
            overviews_read_on=overviews_read_on,
            opening=book.opening,
            opening_through=book.opening_through,
            closed=book.closed,
        )

    async def _read_opening_hours(self, book: _Bookkeeping, children: List[AulaChildProfile], today: date, failures: dict[str, str]) -> None:
        """Read the institutions' hours for the days ahead and their closed days once a day, to know
        when presence is worth reading and on which days Aula's overview is the day's."""
        if not children or book.opening_read == today:
            return
        # Read once a day even where it fails: presence is read by the fallback hours meanwhile,
        # and the closed days last read are kept.
        book.opening_read = today
        try:
            book.closed = await read_twice(CLOSED_DAYS, lambda: self._client.get_closed_days(children))
        except AulaCredentialError:
            raise
        except Exception as ex:
            failures[CLOSED_DAYS] = self.failures.failed(CLOSED_DAYS, ex)
        else:
            self.failures.read(CLOSED_DAYS)
        try:
            book.opening = await read_twice(
                OPENING_HOURS, lambda: self._client.get_opening_hours(children, today, today + timedelta(days=LOOK_AHEAD))
            )
        except AulaCredentialError:
            raise
        except Exception as ex:
            failures[OPENING_HOURS] = self.failures.failed(OPENING_HOURS, ex)
            return
        book.opening_through = today + timedelta(days=LOOK_AHEAD)
        self.failures.read(OPENING_HOURS)

    async def _sick_routes(
        self, book: _Bookkeeping, children: List[AulaChildProfile], kept: dict[int, AulaSickReportRoute], failures: dict[str, str]
    ) -> dict[int, AulaSickReportRoute]:
        """The way each child is reported sick, read again once SICK_ROUTES_INTERVAL has passed."""
        now = dt_util.utcnow()
        if book.routes_read is not None and now - book.routes_read < SICK_ROUTES_INTERVAL and all(
            child.id in kept for child in children
        ):
            return kept

        async def read() -> List[tuple[int, AulaSickReportRoute]]:
            return [(child.id, await self._client.get_sick_report_route(child)) for child in children]

        try:
            routes = dict(await read_twice(SICK_ROUTES, read))
        except AulaCredentialError:
            raise
        except Exception as ex:
            failures[SICK_ROUTES] = self.failures.failed(SICK_ROUTES, ex)
            return kept
        self.failures.read(SICK_ROUTES)
        book.routes_read = now
        return routes