"""A made-up Aula account, read through the client's methods."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from aula_connect import Anomaly
from aula_connect.api.aula_errors import NoSickReportRouteError, SickReportFinalError, WriteUnconfirmedError
from aula_connect.widget_probe import WidgetProbeReport
from aula_connect.api.models.aula_notification_models import (
    MODULE_AREAS,
    NotificationArea,
    NotificationModule,
    NotificationType,
    opened_album,
    shown_media,
)
from aula_connect.api.models.module import (
    AulaWidget,
    AulaContact,
    AulaGroup,
    AULA_NOTIFICATION_TYPES,
    AulaAlbum,
    AulaAlbumMedia,
    AulaBirthdayEvent,
    AulaCalendarEvent,
    AulaChildProfile,
    AulaClosedDay,
    AulaDailyOverview,
    AulaEasyiqWeeklyPlan,
    AulaEventDetail,
    AulaInstitutionGroup,
    AulaInstitutionProfile,
    AulaLoginData,
    AulaMedia,
    AulaPost,
    AulaMessage,
    AulaMessageThread,
    AulaMessageThreadPage,
    AulaOpeningDay,
    AulaGoHomeWithChild,
    AulaPickupResponsibles,
    AulaPickupSuggestion,
    AulaPosts,
    AulaPresenceConfiguration,
    AulaPresencePermission,
    AulaPresencePlan,
    AulaPresencePlanChange,
    AulaPresencePlanOverlap,
    AulaRelatedPerson,
    AulaRepeatPattern,
    AulaProfile,
    AulaProfilePicture,
    AulaSickReportCheck,
    AulaSickReportRoute,
    AulaVacation,
    AulaVacationDay,
    AulaVacationRequest,
    AulaVacationRequestDetail,
    AulaWeeklyNewsletter,
    AulaWeeklyPlan,
)

COPENHAGEN = ZoneInfo("Europe/Copenhagen")

SCHOOL = AulaInstitutionProfile(id=11, institution_code="S1", institution_name="School")
PARENT_AT_SCHOOL = AulaInstitutionProfile(id=21, institution_code="S1", institution_name="School")
GROUP = AulaInstitutionGroup(id=1, name="3A", short_name="3A")
CHILD = AulaChildProfile(
    first_name="Alma",
    id=11,
    institution_code="S1",
    institution_profile=SCHOOL,
    main_group=GROUP,
    name="Alma Example",
    profile_id=101,
    short_name="AE",
    user_id="alma",
)
PARENT = AulaProfile(
    children=[CHILD],
    first_name="Pat",
    institution_profiles=[PARENT_AT_SCHOOL],
    name="Pat Example",
    profile_id=201,
    user_id="pat",
)


class FakeAula:
    """An Aula account read through the client's methods, with the data each test gives it."""

    def __init__(self, parent: AulaProfile) -> None:
        self.parent = parent
        self.aula_version = 23
        self.found: list[Anomaly] = []
        self.login_error: Exception | None = None
        self.widgets: set[str] = {"0001", "0004", "0029"}
        self.birthdays: list[AulaBirthdayEvent] = []
        self.events: dict[int, list[AulaCalendarEvent]] = {}
        self.weekly_plans: list[AulaWeeklyPlan] = []
        self.easyiq_plans: list[AulaEasyiqWeeklyPlan] = []
        self.newsletters: list[AulaWeeklyNewsletter] = []
        self.daily_overviews: list[AulaDailyOverview] = []
        self.message_threads: list[AulaMessageThread] = []
        self.thread_messages: dict[int, list[AulaMessage]] = {}
        self.older_threads: list[AulaMessageThread] = []
        """Threads further back than the newest page."""
        self.older_per_page = 20
        """How many of `older_threads` each page further back than the newest holds."""
        self.pages: list[int] = []
        """The pages of threads read, in order, 0 the newest."""
        self.notifications: list[AULA_NOTIFICATION_TYPES] = []
        self.groups: dict[int, list[AulaGroup]] = {}
        """The groups of each child, by the child's id."""
        self.contacts: dict[int, list[AulaContact]] = {}
        """The people of each group's contact list, by the group's id."""
        self.contact_roles: list[str] = []
        """Whose contact list each read asked for: "child", "guardian" or "employee"."""
        self.reply_id: str | None = "r1"
        """The id Aula answers a reply with."""
        self.read_error: Exception | None = None
        """What marking a thread read to a message raises."""
        self.event_details: dict[int, AulaEventDetail] = {}
        self.event_error: Exception | None = None
        self.occurrences: list[date | None] = []
        """The occurrence each event was read for, in order; None for none."""
        self.calendar_reads = 0
        """How many times the institutions' calendar events were read."""
        self.calendar_asked: list[tuple[date, date]] = []
        """The first and last date in Copenhagen each read of the calendar events asked for, in order."""
        self.vacation_requests: list[AulaVacationRequest] = []
        self.vacation_request_details: dict[int, AulaVacationRequestDetail] = {}
        self.vacations: list[AulaVacation] = []
        self.posts = AulaPosts([], None, False)
        self.albums: list[AulaAlbum] = []
        self.album_media: dict[int, AulaAlbumMedia] = {}
        self.media: dict[int, AulaMedia] = {}
        """Each picture or video read alone, by its id."""
        self.post: dict[int, AulaPost] = {}
        """Each post read alone, by its id."""
        self.closed_days: list[AulaClosedDay] = []
        self.opening_days: list[AulaOpeningDay] = []
        self.opening_asked: list[tuple[date, date]] = []
        self.routes: dict[int, AulaSickReportRoute] = {}
        self.sick: set[int] = set()
        """The children reported sick today, by their ids."""
        self.presence_configurations: list[AulaPresenceConfiguration] = [
            AulaPresenceConfiguration(
                child_id=11,
                modules={"drop_off_time": AulaPresencePermission.EDITABLE, "pickup_times": AulaPresencePermission.EDITABLE},
                pickup=True,
                self_decider=True,
                send_home=True,
                go_home_with=True,
            )
        ]
        self.presence_plans: list[AulaPresencePlan] = []
        self.pickup: list[AulaPickupResponsibles] = [
            AulaPickupResponsibles(11, [AulaRelatedPerson("Pat Example", "Mor", 21)], [AulaPickupSuggestion(31, "Kim Sample", 11)])
        ]
        self.go_home_with: list[AulaGoHomeWithChild] = [AulaGoHomeWithChild("Bo Sample", "3A"), AulaGoHomeWithChild("Cy Sample", None)]
        self.overlap: AulaPresencePlanOverlap | None = None
        self.threads: list[AulaMessageThread] = []
        self.picture: AulaProfilePicture | None = None
        self.probe: WidgetProbeReport | None = None
        self.probe_reads: tuple[str, ...] | None = None
        """The addresses the latest probe was asked to read."""
        self.error: Exception | None = None
        """What every call below raises, where it is set."""
        self.failing: dict[str, bool] = {}
        """The writes Aula answers with an error, by method: True after doing them, False without."""
        self.writes: list[tuple[str, tuple[Any, ...]]] = []
        """Each write asked for, by its method, with its arguments."""
        self.reads: list[str] = []
        """Each of the calls below that only reads, by its method."""
        self.asked: list[int] = []
        """The id of each child and institution profile a read was asked about."""

    def __getattribute__(self, name: str) -> Any:
        found = object.__getattribute__(self, name)
        if object.__getattribute__(self, "__dict__").get("failing", {}).get(name) is not True:
            return found

        async def done_then_failed(*args: Any, **kwargs: Any) -> Any:
            await found(*args, **kwargs)
            raise WriteUnconfirmedError("Aula answered HTTP 500")

        return done_then_failed

    def _call(self, method: str, *args: Any, write: bool = True) -> None:
        if write:
            self.writes.append((method, args))
        else:
            self.reads.append(method)
        if self.error is not None:
            raise self.error
        if write and self.failing.get(method) is False:
            raise WriteUnconfirmedError("Aula answered HTTP 500")

    async def get_vacation_requests(self, children: list[AulaChildProfile]) -> list[AulaVacationRequest]:
        self.asked.extend(child.id for child in children)
        self._call("get_vacation_requests", write=False)
        return list(self.vacation_requests)

    async def get_vacation_request(self, response_id: int) -> AulaVacationRequestDetail | None:
        self._call("get_vacation_request", write=False)
        return self.vacation_request_details.get(response_id)

    async def answer_vacation_request(self, response_id: int, days: Sequence[AulaVacationDay], comment: str = "") -> None:
        self._call("answer_vacation_request", response_id, list(days), comment)

    async def report_sick(self, child: AulaChildProfile) -> AulaSickReportRoute:
        self._call("report_sick", child.id)
        route = self._route(child)
        self.sick.add(child.id)
        return route

    async def check_sick_report(self, child: AulaChildProfile) -> AulaSickReportCheck:
        self._call("check_sick_report", write=False)
        route = self.routes.get(child.id, AulaSickReportRoute.AULA)
        found = route is not AulaSickReportRoute.NONE
        return AulaSickReportCheck(route, found, child.id in self.sick, "PUT /x" if found else None, True if found else None)

    async def undo_sick(self, child: AulaChildProfile) -> None:
        self._call("undo_sick", child.id)
        if self._route(child) is AulaSickReportRoute.TABULEX:
            raise SickReportFinalError("IST Tabulex")
        self.sick.discard(child.id)

    def _route(self, child: AulaChildProfile) -> AulaSickReportRoute:
        route = self.routes.get(child.id, AulaSickReportRoute.AULA)
        if route is AulaSickReportRoute.NONE:
            raise NoSickReportRouteError("none")
        return route

    async def get_posts(self, profiles: list[AulaProfile], limit: int = 20) -> AulaPosts:
        self._call("get_posts", write=False)
        return self.posts

    async def get_albums(self, profiles: list[AulaProfile], limit: int = 20) -> list[AulaAlbum]:
        self._call("get_albums", write=False)
        return list(self.albums)

    async def get_album_media(self, profiles: list[AulaProfile], album_id: int, index: int = 0, limit: int = 60) -> AulaAlbumMedia:
        self._call("get_album_media", album_id, index, write=False)
        found = self.album_media.get(album_id, AulaAlbumMedia(None, [], 0))
        return AulaAlbumMedia(found.album, found.media[index:index + limit], found.total)

    async def get_closed_days(self, children: list[AulaChildProfile]) -> list[AulaClosedDay]:
        self._call("get_closed_days", write=False)
        return list(self.closed_days)

    async def get_opening_hours(self, children: list[AulaChildProfile], start: date, end: date) -> list[AulaOpeningDay]:
        self._call("get_opening_hours", write=False)
        self.opening_asked.append((start, end))
        return [day for day in self.opening_days if start <= day.day <= end]

    async def get_presence_configurations(self, children: list[AulaChildProfile]) -> list[AulaPresenceConfiguration]:
        """The configurations kept, each child asked whose route is Aula's able to report sick there."""
        self.asked.extend(child.id for child in children)
        self._call("get_presence_configurations", write=False)
        found = {configuration.child_id: configuration for configuration in self.presence_configurations}
        for child in children:
            if self.routes.get(child.id, AulaSickReportRoute.AULA) is AulaSickReportRoute.AULA:
                kept = found.get(child.id, AulaPresenceConfiguration(child.id))
                found[child.id] = replace(kept, modules={**kept.modules, "report_sick": AulaPresencePermission.EDITABLE})
        return list(found.values())

    async def get_presence_plans(self, children: list[AulaChildProfile], start: date, end: date) -> list[AulaPresencePlan]:
        self._call("get_presence_plans", write=False)
        return [plan for plan in self.presence_plans if start <= plan.day <= end]

    async def get_presence_plan_overlap(
        self, child: AulaChildProfile, day: date, repeat_pattern: AulaRepeatPattern, repeat_to: date | None = None
    ) -> AulaPresencePlanOverlap | None:
        self._call("get_presence_plan_overlap", write=False)
        return self.overlap

    async def save_presence_plan(self, child: AulaChildProfile, change: AulaPresencePlanChange) -> None:
        self._call("save_presence_plan", child.id, change)
        self.presence_plans = [plan for plan in self.presence_plans if plan.day != change.day]
        self.presence_plans.append(
            AulaPresencePlan(
                900, child.id, change.day, change.activity_type, change.entry_time, change.exit_time, change.exit_with,
                change.self_decider_start, change.self_decider_end, change.comment, change.spare_time_activity,
                change.repeat_pattern, change.day, change.repeat_to, False, False, False, False,
            )
        )

    async def delete_presence_plan_repeat(self, child: AulaChildProfile, plan_id: int, day: date) -> None:
        self._call("delete_presence_plan_repeat", child.id, plan_id, day)
        self.presence_plans = [plan for plan in self.presence_plans if plan.id != plan_id or plan.day < day]

    async def get_pickup_responsibles(self, children: list[AulaChildProfile]) -> list[AulaPickupResponsibles]:
        self._call("get_pickup_responsibles", write=False)
        return list(self.pickup)

    async def add_pickup_name(self, children: list[AulaChildProfile], name: str) -> None:
        self._call("add_pickup_name", [child.id for child in children], name)
        for found in self.pickup:
            found.suggestions.append(AulaPickupSuggestion(32, name, found.child_id))

    async def delete_pickup_suggestion(self, suggestion_id: int) -> None:
        self._call("delete_pickup_suggestion", suggestion_id)
        for found in self.pickup:
            found.suggestions = [other for other in found.suggestions if other.id != suggestion_id]

    async def get_go_home_with(self, child: AulaChildProfile) -> list[AulaGoHomeWithChild]:
        self._call("get_go_home_with", write=False)
        return list(self.go_home_with)

    async def get_vacations(self, children: list[AulaChildProfile]) -> list[AulaVacation]:
        self._call("get_vacations", write=False)
        return list(self.vacations)

    async def add_vacation(self, children: list[AulaChildProfile], start: date, end: date, comment: str = "") -> None:
        self._call("add_vacation", [child.id for child in children], start, end, comment)

    async def delete_notifications(self, notifications: list[AULA_NOTIFICATION_TYPES]) -> None:
        self._call("delete_notifications", [note.notification_id for note in notifications])
        self.notifications = [note for note in self.notifications if note not in notifications]

    async def mark_media_shown(self, media_ids: Sequence[int], notifications: Sequence[AULA_NOTIFICATION_TYPES] | None = None) -> list[AULA_NOTIFICATION_TYPES]:
        found = shown_media(self.notifications if notifications is None else notifications, media_ids)
        if found:
            self._call("mark_media_shown", sorted(media_ids))
            self.notifications = [note for note in self.notifications if note not in found]
        return found

    async def mark_album_opened(self, album_id: int, notifications: Sequence[AULA_NOTIFICATION_TYPES] | None = None) -> list[AULA_NOTIFICATION_TYPES]:
        found = opened_album(self.notifications if notifications is None else notifications, album_id)
        if found:
            self._call("mark_album_opened", album_id)
            self.notifications = [note for note in self.notifications if note not in found]
        return found

    async def clear_notifications(self, modules: Sequence[NotificationModule]) -> None:
        self._call("clear_notifications", [str(module) for module in modules])
        areas = {area for module in modules for area in MODULE_AREAS[module]}
        if NotificationModule.GALLERY in modules:
            # Aula deletes the new pictures' badges in the Album area with Galleri's.
            areas.add(NotificationArea.ALBUM)
        self.notifications = [note for note in self.notifications if not (note.area in areas and note.notification_type == NotificationType.BADGE)]

    async def get_post(self, post_id: int) -> AulaPost | None:
        self._call("get_post", post_id, write=False)
        return self.post.get(post_id)

    async def get_media(self, media_id: int) -> AulaMedia | None:
        self._call("get_media", media_id, write=False)
        return self.media.get(media_id)

    async def delete_vacation(self, vacation_id: int) -> None:
        self._call("delete_vacation", vacation_id)

    async def threads_about(self, child: AulaChildProfile, wanted: Iterable[int] = (), pages: int = 10) -> list[AulaMessageThread]:
        self._call("threads_about", write=False)
        self.pages.append(0)
        first = AulaMessageThreadPage(list(self.threads), bool(self.older_threads))
        about = [thread for thread in first.threads if self._regards(thread, child)]
        missing = set(wanted) - {thread.id for thread in about}
        if missing:
            about += [thread for thread in (await self.find_threads(missing, pages, first)).values() if self._regards(thread, child)]
        return about

    @staticmethod
    def _regards(thread: AulaMessageThread, child: AulaChildProfile) -> bool:
        return any(about.profile_id == child.profile_id for about in thread.regarding_children)

    async def find_threads(
        self, thread_ids: Iterable[int], pages: int = 10, first: AulaMessageThreadPage | None = None
    ) -> dict[int, AulaMessageThread]:
        self._call("find_threads", write=False)
        missing = set(thread_ids)
        found: dict[int, AulaMessageThread] = {}
        for page in range(pages):
            if not missing:
                break
            if page or first is None:
                self.pages.append(page)
            start = (page - 1) * self.older_per_page
            listed = (self.threads if first is None else first.threads) if page == 0 else self.older_threads[start : start + self.older_per_page]
            for thread in listed:
                if thread.id in missing:
                    missing.discard(thread.id)
                    found[thread.id] = thread
            if len(self.older_threads) <= start + self.older_per_page:
                break
        return found

    async def get_groups(self, children: list[AulaChildProfile]) -> dict[int, list[AulaGroup]]:
        self._call("get_groups", write=False)
        return {child.id: list(self.groups.get(child.id, [])) for child in children}

    async def get_contacts(self, group_id: int, role: str = "guardian") -> list[AulaContact]:
        self._call("get_contacts", write=False)
        self.contact_roles.append(role)
        return list(self.contacts.get(group_id, []))

    async def reply(self, thread_id: int, text: str) -> str | None:
        self._call("reply", thread_id, text)
        return self.reply_id

    async def mark_read_to(self, thread_id: int, message_id: str) -> None:
        self.writes.append(("mark_read_to", (thread_id, message_id)))
        if self.read_error is not None:
            raise self.read_error

    async def get_profile_picture(self, child: AulaChildProfile) -> AulaProfilePicture | None:
        self.asked.append(child.id)
        self._call("get_profile_picture", write=False)
        return self.picture

    async def probe_widgets(self, session: Any = None, reads: Sequence[str] = ()) -> WidgetProbeReport:
        self._call("probe_widgets", write=False)
        self.probe_reads = tuple(reads)
        assert self.probe is not None
        return self.probe

    @property
    def widget_probe(self) -> WidgetProbeReport | None:
        return self.probe

    def anomalies(self, since: datetime | None = None) -> tuple[Anomaly, ...]:
        return tuple(anomaly for anomaly in self.found if since is None or anomaly.last_seen >= since)

    async def connection_check(self) -> None:
        return None

    async def login(self) -> AulaLoginData:
        if self.login_error is not None:
            raise self.login_error
        tabulex = AulaWidget(1, "Tabulex", "0101", url="https://example.com/tabulexaulalogin", widget_supplier="IST")
        widgets = [tabulex] if AulaSickReportRoute.TABULEX in self.routes.values() else []
        return AulaLoginData(api_version=23, profiles=[self.parent], widgets=widgets)

    def has_widget(self, widget_id: str) -> bool:
        return widget_id in self.widgets

    async def get_daily_overviews(self, profiles: list[AulaProfile]) -> list[AulaDailyOverview]:
        self.asked.extend(child.id for profile in profiles for child in profile.children)
        self.reads.append("get_daily_overviews")
        return list(self.daily_overviews)

    async def get_message_thread_page(self, page: int) -> AulaMessageThreadPage:
        self.reads.append("get_message_thread_page")
        self.pages.append(page)
        if self.error is not None:
            raise self.error
        if page == 0:
            return AulaMessageThreadPage(list(self.message_threads), bool(self.older_threads))
        start = (page - 1) * self.older_per_page
        end = start + self.older_per_page
        return AulaMessageThreadPage(self.older_threads[start:end], len(self.older_threads) > end)

    async def get_messages(self, thread: AulaMessageThread) -> list[AulaMessage]:
        self._call("get_messages", write=False)
        return list(self.thread_messages.get(thread.id, []))

    async def mark_thread_unread(self, thread: AulaMessageThread) -> bool:
        self._call("mark_thread_unread", thread.id)
        return thread.subscription_id is not None

    async def mark_thread_read(self, thread: AulaMessageThread) -> str | None:
        messages = self.thread_messages.get(thread.id, [])
        self._call("mark_thread_read", thread.id)
        return messages[0].id if messages else None

    async def get_notifications(self, children: list[AulaChildProfile]) -> list[AULA_NOTIFICATION_TYPES]:
        self.asked.extend(child.id for child in children)
        self.reads.append("get_notifications")
        if not children:
            return []
        asked = {child.id for child in children}
        return [note for note in self.notifications if note.related_child_institution_profile_id in (None, *asked)]

    async def get_birthday_events(self, profiles: list[AulaChildProfile], start: datetime, end: datetime) -> list[AulaBirthdayEvent]:
        self.asked.extend(profile.id for profile in profiles)
        return list(self.birthdays)

    async def get_calendar_events(
        self, institutions: list[AulaInstitutionProfile], start: datetime, end: datetime
    ) -> list[AulaCalendarEvent]:
        """The events of the institutions that meet the dates asked for, the last one whole, as Aula answers."""
        self.asked.extend(institution.id for institution in institutions)
        self.calendar_reads += 1
        first, last = start.astimezone(COPENHAGEN).date(), end.astimezone(COPENHAGEN).date()
        self.calendar_asked.append((first, last))
        after = datetime.combine(last + timedelta(days=1), time(), COPENHAGEN)
        since = datetime.combine(first, time(), COPENHAGEN)
        return [item for institution in institutions for item in self.events.get(institution.id, []) if item.start_datetime < after and item.end_datetime > since]

    async def get_event(self, event_id: int, occurrence: date | None = None) -> AulaEventDetail | None:
        self.reads.append("get_event")
        self.occurrences.append(occurrence)
        if self.event_error is not None:
            raise self.event_error
        detail = self.event_details.get(event_id)
        if detail is None or occurrence is None or not detail.repeating:
            return detail
        # Aula tells the occurrence asked of a repeating event, its times moved to its day.
        shift = occurrence - detail.start_datetime.date()
        return replace(detail, start_datetime=detail.start_datetime + shift, end_datetime=detail.end_datetime + shift)

    async def answer_event(
        self, event_id: int, answer: str, occurrence: date | None = None, adults: int | None = None, children: int | None = None
    ) -> None:
        self._call("answer_event", event_id, answer, occurrence, adults, children)

    async def book_meeting_time(self, event_id: int, child: AulaChildProfile, slot_id: int, index: int) -> None:
        self._call("book_meeting_time", event_id, child.id, slot_id, index)

    async def move_meeting_time(self, event_id: int, child: AulaChildProfile, slot_id: int, index: int) -> None:
        self._call("move_meeting_time", event_id, child.id, slot_id, index)

    async def decline_meeting(self, event_id: int, child: AulaChildProfile) -> None:
        self._call("decline_meeting", event_id, child.id)

    async def get_weekly_plans(self, profiles: list[AulaChildProfile], start: datetime, end: datetime) -> list[AulaWeeklyPlan]:
        self.asked.extend(profile.id for profile in profiles)
        return list(self.weekly_plans)

    async def get_easyiq_weekly_plans(self, profiles: list[AulaChildProfile], start: datetime, end: datetime) -> list[AulaEasyiqWeeklyPlan]:
        self.asked.extend(profile.id for profile in profiles)
        return list(self.easyiq_plans)

    async def get_newsletters(self, profiles: list[AulaChildProfile], start: datetime, end: datetime) -> list[AulaWeeklyNewsletter]:
        self.asked.extend(profile.id for profile in profiles)
        return list(self.newsletters)


def failing_once(read: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """`read`, failing the first time it is called."""
    calls = 0

    async def once(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("down")
        return await read(*args)

    return once
