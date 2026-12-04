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
from .family import FamilyMemory
from .redact import error_text
from .notifications import notified_threads, unread_threads, unread_vacation_requests
from .rights import used
from .schedule import LOOK_AHEAD, presence_due
from .const import ANOMALY_HELP, ANOMALY_WINDOW, CONF_REPORT_NEW, DOMAIN, anomaly_issue_id
from .retry import read_twice
import asyncio
from collections.abc import Awaitable, Callable
import logging

from aula_connect.api.models.constants import AulaWidgetId
from aula_connect.api.models.module import (
    AulaChildProfile,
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
SHOWN_INTERVAL = timedelta(minutes=15)
"""How old the threads and the vacation requests may be while they are shown."""

UPDATE_TIMEOUT = timedelta(minutes=4)
"""How long one refresh may take, each part read twice at the most."""

DAILY_OVERVIEWS = "daily overviews"
MESSAGE_THREADS = "message threads"
NOTIFICATIONS = "notifications"
VACATION_REQUESTS = "vacation requests"
SICK_ROUTES = "sick report routes"
OPENING_HOURS = "opening hours"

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
    """The local day `daily_overviews` were read on; they tell of that day alone."""

def pending_vacation_requests(data: AulaDataCoordinatorData, child: AulaChildProfile) -> List[AulaVacationRequest]:
    """The child's vacation requests that wait for an answer and can still be answered today."""
    today = dt_util.now().date()
    return [
        request for request in data.vacation_requests
        if request.child_id == child.id and request.missing_answer and request.answerable(today)
    ]


@dataclass(frozen=True)
class _Bookkeeping:
    """What the coordinator knows of what it read and was asked to read, at the start of a round."""

    read_at: dict[str, datetime]
    notified: dict[str, frozenset[int]]
    presence_due: datetime | None
    opening: List[AulaOpeningDay]
    opening_read: date | None
    routes_read: datetime | None
    forced: bool
    asked: frozenset[str]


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
        self._routes_read: datetime | None = None
        self.device_id = device_id
        self._entry_id = config_entry.entry_id
        self._report_new = config_entry.options.get(CONF_REPORT_NEW) is True
        self._watching_since = dt_util.utcnow()
        self.aula_version = client.aula_version
        self._forced = False
        self._read_at = dict[str, datetime]()
        self._notified = dict[str, frozenset[int]]()
        self._presence_due: datetime | None = None
        self._opening = list[AulaOpeningDay]()
        self._opening_read: date | None = None
        self._asked = set[str]()
        self._shown = dict[str, int]()
        # A round and a read of parts apart from it each build on what the other read.
        self._lock = asyncio.Lock()
        self.mismatches = 0
        """How many times the unread threads read did not match the notifications of messages."""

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
                kept = self._bookkeeping()
                try:
                    async with asyncio.timeout(UPDATE_TIMEOUT.total_seconds()):
                        data = await self._fetch_data()
                    if isinstance(data, Exception):
                        raise data
                    return data
                except Exception:
                    self._restore(kept)
                    raise
        except AulaCredentialError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="login_expired") from err
        except Exception as err:
            # Not chained: the error's own text holds the access token, which a traceback would log.
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="cannot_connect", translation_placeholders={"error": error_text(err)}
            ) from None
        finally:
            self._report_anomalies()

    def _bookkeeping(self) -> _Bookkeeping:
        return _Bookkeeping(
            dict(self._read_at),
            dict(self._notified),
            self._presence_due,
            self._opening,
            self._opening_read,
            self._routes_read,
            self._forced,
            frozenset(self._asked),
        )

    def _restore(self, kept: _Bookkeeping) -> None:
        self._read_at = kept.read_at
        self._notified = kept.notified
        self._presence_due = kept.presence_due
        self._opening = kept.opening
        self._opening_read = kept.opening_read
        self._routes_read = kept.routes_read
        # Asked meanwhile, a refresh is not to be forgotten either.
        self._forced = self._forced or kept.forced
        self._asked.update(kept.asked)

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

    async def async_read_everything(self) -> None:
        """Read everything anew at once, whatever is due."""
        self._forced = True
        await self.async_refresh()

    async def async_request_read(self, *parts: str) -> None:
        """Read `parts` in a round asked for now, besides the notifications and what is due; asked
        again within the cooldown, once at its end."""
        self._asked.update(parts)
        await super().async_request_refresh()

    def has_read(self, part: str) -> bool:
        """Whether `part` was ever read from Aula, rather than left empty as it could not be."""
        return part in self._read_at

    @callback
    def async_show(self, what: str) -> CALLBACK_TYPE:
        """Count the threads or the vacation requests as shown until the returned callback is
        called; while shown, they are read once older than SHOWN_INTERVAL, and now where they are."""
        self._shown[what] = self._shown.get(what, 0) + 1
        self.async_read_soon(what, older_than=SHOWN_INTERVAL)

        @callback
        def hide() -> None:
            self._shown[what] -= 1

        return hide

    @callback
    def async_read_soon(self, *parts: str, older_than: timedelta = timedelta(0)) -> None:
        """Read `parts` apart from a round, in the background."""
        entry = self.config_entry
        assert entry is not None
        entry.async_create_background_task(self.hass, self.async_read(*parts, older_than=older_than), "aula_connect read", eager_start=False)

    async def async_read(self, *parts: str, older_than: timedelta = timedelta(0)) -> None:
        """Read now those of `parts` read longer than `older_than` ago, apart from a round and
        without its login check, and what notifications that came or went have read.

        A part that cannot be read keeps what was read of it before; a login Aula no longer
        accepts is asked for again. It never raises.
        """
        async with self._lock:
            data = self.data
            now = dt_util.now()
            due = {part for part in parts if (read_at := self._read_at.get(part)) is None or now - read_at >= older_than}
            if not due:
                return
            try:
                found = await self._read_parts(data, due, now)
            except AulaCredentialError:
                entry = self.config_entry
                assert entry is not None
                entry.async_start_reauth(self.hass)
                return
            self.data = replace(data, **found)
        self.async_update_listeners()

    async def _read_parts(self, data: AulaDataCoordinatorData, parts: set[str], now: datetime) -> dict[str, Any]:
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
                _LOGGER.warning("Aula could not be read for %s: %s", what, error_text(err))
                return None
            self._read_at[what] = now
            return value

        if NOTIFICATIONS in parts:
            notifications = await part(NOTIFICATIONS, lambda: self._client.get_notifications(children))
            if notifications is not None:
                found["notifications"] = notifications
                if self._notified.get(MESSAGE_THREADS, notified_threads(notifications)) != notified_threads(notifications):
                    parts = {*parts, MESSAGE_THREADS}
                if self._notified.get(VACATION_REQUESTS, unread_vacation_requests(notifications)) != unread_vacation_requests(notifications):
                    parts = {*parts, VACATION_REQUESTS}
        notifications = found.get("notifications", data.notifications)
        if MESSAGE_THREADS in parts and wanted & {"unread", "messages_read"}:
            newest = await part(MESSAGE_THREADS, lambda: self._client.get_message_thread_page(0))
            if newest is not None:
                found["message_threads"] = newest.threads
                found["more_threads"] = newest.more
                self._threads_read(newest.threads, notified_threads(notifications))
        if VACATION_REQUESTS in parts and children:
            requests = await part(VACATION_REQUESTS, lambda: self._client.get_vacation_requests(children))
            if requests is not None:
                found["vacation_requests"] = requests
                self._notified[VACATION_REQUESTS] = unread_vacation_requests(notifications)
        if DAILY_OVERVIEWS in parts and children:
            overviews = await part(DAILY_OVERVIEWS, lambda: self._client.get_daily_overviews(data.profiles))
            if overviews is not None:
                found["daily_overviews"] = overviews
                found["overviews_read_on"] = now.date()
                self._presence_due = self._next_presence(now, children, overviews)
        return found

    def _threads_read(self, threads: List[AulaMessageThread], notified: frozenset[int]) -> None:
        """Take in threads just read, the threads Aula notified of when they were read being `notified`."""
        self._notified[MESSAGE_THREADS] = notified
        if unread_threads(threads) != notified:
            self.mismatches += 1

    def _next_presence(self, now: datetime, children: List[AulaChildProfile], overviews: List[AulaDailyOverview]) -> datetime:
        return min(
            presence_due(now, child, next((found for found in overviews if found.institution_profile.id == child.id), None), self._opening)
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

    async def _fetch_data(self) -> AulaDataCoordinatorData|Exception:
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
        forced, self._forced = self._forced, False
        asked, self._asked = self._asked, set[str]()

        entry = self.config_entry
        assert entry is not None
        wanted = used(entry)

        def due(what: str, interval: timedelta, notified: frozenset[int]) -> bool:
            # Read where asked, where it is not yet, where its interval passed, or where the
            # notifications of it changed: one came, or one went as it was seen in Aula.
            read_at = self._read_at.get(what)
            if self._shown.get(what):
                interval = min(interval, SHOWN_INTERVAL)
            return (
                forced or what in asked or read_at is None or now - read_at >= interval or self._notified.get(what) != notified
            )

        async def part[T](
            what: str, read: Callable[[], Awaitable[T]], kept: T, complete: Callable[[T], bool] = lambda _: True
        ) -> tuple[T, bool]:
            try:
                found = await read_twice(what, read, complete)
            except AulaCredentialError:
                raise
            except Exception as ex:
                failures[what] = error_text(ex)
                return kept, False
            self._read_at[what] = now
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
                self._threads_read(newest.threads, about_messages)

        vacation_requests = before.vacation_requests if before else []
        if due(VACATION_REQUESTS, VACATION_REQUESTS_INTERVAL, about_requests):
            vacation_requests, read = await part(VACATION_REQUESTS, lambda: self._client.get_vacation_requests(children), vacation_requests)
            if read:
                self._notified[VACATION_REQUESTS] = about_requests

        today = now.date()
        await self._read_opening_hours(children, today, failures)
        # An overview tells of the day it was read on alone, so one of an earlier day is not kept.
        overviews_read_on = before.overviews_read_on if before else None
        daily_overviews = before.daily_overviews if before and overviews_read_on == today else []
        if children and (
            forced
            or DAILY_OVERVIEWS in asked
            or overviews_read_on != today
            or self._presence_due is None
            or now >= self._presence_due
        ):
            daily_overviews, read = await part(DAILY_OVERVIEWS, lambda: self._client.get_daily_overviews(profiles), daily_overviews, every_child)
            if read:
                overviews_read_on = today
                self._presence_due = self._next_presence(now, children, daily_overviews)

        sick_routes = await self._sick_routes(children, before.sick_routes if before else {}, failures) if "sick_reports" in wanted else {}

        for overview in daily_overviews:
            if overview.status == AulaPresenceStatus.SICK and any(child.id == overview.institution_profile.id for child in children):
                self._memory.note_sick(overview.institution_profile.id, today)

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
        )

    async def _read_opening_hours(self, children: List[AulaChildProfile], today: date, failures: dict[str, str]) -> None:
        """Read the institutions' hours for the days ahead once a day, to know when presence is worth reading."""
        if not children or self._opening_read == today:
            return
        # Read once a day even where it fails: presence is read by the fallback hours meanwhile.
        self._opening_read = today
        try:
            self._opening = await read_twice(
                OPENING_HOURS, lambda: self._client.get_opening_hours(children, today, today + timedelta(days=LOOK_AHEAD))
            )
        except AulaCredentialError:
            raise
        except Exception as ex:
            failures[OPENING_HOURS] = error_text(ex)

    async def _sick_routes(
        self, children: List[AulaChildProfile], kept: dict[int, AulaSickReportRoute], failures: dict[str, str]
    ) -> dict[int, AulaSickReportRoute]:
        """The way each child is reported sick, read again once SICK_ROUTES_INTERVAL has passed."""
        now = dt_util.utcnow()
        if self._routes_read is not None and now - self._routes_read < SICK_ROUTES_INTERVAL and all(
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
            failures[SICK_ROUTES] = error_text(ex)
            return kept
        self._routes_read = now
        return routes