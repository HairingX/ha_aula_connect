"""The integration's actions: read one method of Aula's API, with who someone is replaced; what the
cards read - an event, the news, the pictures, the messages, the contact lists, the opening hours,
the vacations and vacation requests and what is unread - answered as the user calling may see it;
the children's planned coming and going and who may fetch them; what a guardian does in Aula -
report a child sick, register a vacation, answer a vacation request, plan when a child comes and
goes and who fetches it, answer an invitation and book a meeting's time, reply in a thread, clear
notifications - each sent once, when it is called; and a probe of the services Aula's widgets log
in to."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from datetime import date, timedelta
from typing import Any, Protocol

import probatio
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from aula_connect.api.aula_errors import MethodRefusedError
from aula_connect.api.models.module import EVENT_ANSWERS, PARTICIPANTS_MAX, AulaRepeatPattern
from homeassistant.auth.models import User
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, UnknownUser
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import VolDictType

from . import access, family_actions, overview
from .aula_data import AulaConfigEntry
from .const import DOMAIN
from .diagnostics import pseudonym_key
from .family_actions import AulaError, FamilyActionError, NotDoneError, UnknownError
from .redact import error_text
from .notifications import Kind
from .packing import CHANGE_KINDS, WHERE_KINDS
from .presence_plans import PLAN_TYPES, REPEATS
from .websocket_api import KINDS, async_child_lessons, plan_change, vacation_days

SERVICE_READ = "read"
SERVICE_REPORT_SICK = "report_sick"
SERVICE_UNDO_SICK = "undo_sick"
SERVICE_CHECK_SICK_REPORT = "check_sick_report"
SERVICE_ADD_VACATION = "add_vacation"
SERVICE_DELETE_VACATION = "delete_vacation"
SERVICE_ANSWER_VACATION_REQUEST = "answer_vacation_request"
SERVICE_SEND_MESSAGE = "send_message"
SERVICE_PROBE_WIDGETS = "probe_widgets"
SERVICE_MARK_POST_SEEN = "mark_post_seen"
SERVICE_CLEAR_NOTIFICATIONS = "clear_notifications"
SERVICE_ADD_PACK_CHANGE = "add_pack_change"
SERVICE_DELETE_PACK_CHANGE = "delete_pack_change"
SERVICE_SAVE_PLAN = "save_plan"
SERVICE_DELETE_PLAN_REPEAT = "delete_plan_repeat"
SERVICE_ADD_PICKUP = "add_pickup"
SERVICE_DELETE_PICKUP = "delete_pickup"
SERVICE_ANSWER_EVENT = "answer_event"
SERVICE_BOOK_MEETING_TIME = "book_meeting_time"
SERVICE_MOVE_MEETING_TIME = "move_meeting_time"
SERVICE_DECLINE_MEETING = "decline_meeting"

READ_SCHEMA = probatio.Schema(
    {
        probatio.Required("config_entry_id"): cv.string,
        probatio.Required("method"): cv.string,
        probatio.Optional("params", default={}): {cv.string: cv.string},
        probatio.Optional("reveal", default=False): probatio.Any(cv.boolean, [cv.string]),
        probatio.Optional("body"): dict,
    }
)


def _schema(fields: VolDictType) -> probatio.Schema:
    """The schema of an action of an entry, with its further fields."""
    return probatio.Schema({probatio.Required("config_entry_id"): cv.string, **fields})


CHILD_SCHEMA = _schema({probatio.Required("child_id"): cv.positive_int})
ADD_VACATION_SCHEMA = _schema(
    {
        probatio.Required("child_ids"): probatio.All(cv.ensure_list, [cv.positive_int]),
        probatio.Required("start"): cv.date,
        probatio.Required("end"): cv.date,
        probatio.Optional("comment", default=""): cv.string,
    }
)
DELETE_VACATION_SCHEMA = _schema({probatio.Required("vacation_id"): cv.positive_int})
MARK_POST_SEEN_SCHEMA = _schema({probatio.Required("post_id"): cv.positive_int})
ANSWER_VACATION_REQUEST_SCHEMA = _schema(
    {
        probatio.Required("child_id"): cv.positive_int,
        probatio.Required("request_id"): cv.positive_int,
        probatio.Required("days"): [
            {
                probatio.Required("date"): cv.date,
                probatio.Required("is_coming"): cv.boolean,
                probatio.Optional("entry_time"): cv.time,
                probatio.Optional("exit_time"): cv.time,
            }
        ],
        probatio.Optional("comment", default=""): cv.string,
    }
)
SEND_MESSAGE_SCHEMA = _schema(
    {
        probatio.Required("child_id"): cv.positive_int,
        probatio.Required("thread_id"): cv.positive_int,
        probatio.Required("text"): cv.string,
    }
)
PROBE_SCHEMA = _schema({probatio.Optional("reads", default=list): [cv.string]})
ENTRY_SCHEMA = _schema({})
EVENT_SCHEMA = _schema(
    {probatio.Required("event_id"): cv.positive_int, probatio.Optional("child_id"): cv.positive_int, probatio.Optional("occurrence"): cv.date}
)
PARTICIPANTS = probatio.All(probatio.Coerce(int), probatio.Range(min=0, max=PARTICIPANTS_MAX))
"""How many adults, or children, an answer says come."""
ANSWER_EVENT_SCHEMA = _schema(
    {
        probatio.Required("event_id"): cv.positive_int,
        probatio.Required("answer"): probatio.In(list(EVENT_ANSWERS)),
        probatio.Optional("occurrence"): cv.date,
        probatio.Optional("adults"): PARTICIPANTS,
        probatio.Optional("children"): PARTICIPANTS,
    }
)
MEETING_TIME_SCHEMA = _schema(
    {
        probatio.Required("event_id"): cv.positive_int,
        probatio.Required("child_id"): cv.positive_int,
        probatio.Required("slot_id"): cv.positive_int,
        probatio.Required("index"): cv.positive_int,
    }
)
DECLINE_MEETING_SCHEMA = _schema(
    {
        probatio.Required("event_id"): cv.positive_int,
        probatio.Required("child_id"): cv.positive_int,
        probatio.Optional("slot_id"): cv.positive_int,
        probatio.Optional("index"): cv.positive_int,
    }
)
POST_SCHEMA = _schema({probatio.Required("post_id"): cv.positive_int})
ALBUM_SCHEMA = _schema({probatio.Required("album_id"): cv.positive_int, probatio.Optional("index", default=0): cv.positive_int})
MEDIA_SCHEMA = _schema({probatio.Required("media_id"): cv.positive_int})
PAGE = probatio.All(cv.positive_int, probatio.Range(min=1))
"""A page of the threads further back than the newest, 1 the first."""
THREAD_SCHEMA = _schema({probatio.Required("thread_id"): cv.positive_int, probatio.Optional("page"): PAGE})
THREADS_SCHEMA = _schema({probatio.Optional("page"): PAGE})
CONTACTS_SCHEMA = _schema({probatio.Optional("group_id"): cv.positive_int})
OPENING_HOURS_SCHEMA = _schema(
    {probatio.Required("child_id"): cv.positive_int, probatio.Required("start"): cv.date, probatio.Required("end"): cv.date}
)
CLEAR_SCHEMA = _schema({probatio.Optional("kind"): probatio.In(KINDS)})
ADD_PACK_CHANGE_SCHEMA = _schema(
    {
        probatio.Required("child_ids"): probatio.All(cv.ensure_list, [cv.positive_int], probatio.Length(min=1)),
        probatio.Required("from"): cv.date,
        probatio.Optional("to"): probatio.Any(None, cv.date),
        probatio.Required("kind"): probatio.In(CHANGE_KINDS),
        probatio.Required("where"): {
            probatio.Required("kind"): probatio.In(WHERE_KINDS),
            probatio.Optional("name"): probatio.Any(None, cv.string),
        },
        probatio.Optional("thing"): probatio.Any(None, cv.string),
        probatio.Optional("replaces"): probatio.Any(None, cv.string),
    }
)
DELETE_PACK_CHANGE_SCHEMA = _schema({probatio.Required("change_id"): cv.string})
PACKING_SCHEMA = _schema({probatio.Required("child_id"): cv.positive_int, probatio.Required("date"): cv.date})
PLANS_SCHEMA = OPENING_HOURS_SCHEMA
CLOCK = probatio.Any(None, cv.time)
"""A time of day, or none."""
TEXT = probatio.Any(None, cv.string)
"""A text, or none."""
REPEAT: VolDictType = {
    probatio.Optional("repeat", default="never"): probatio.In(REPEATS),
    probatio.Optional("repeat_to"): probatio.Any(None, cv.date),
}
SAVE_PLAN_SCHEMA = _schema(
    {
        probatio.Required("child_id"): cv.positive_int,
        probatio.Required("date"): cv.date,
        probatio.Optional("exit_type"): probatio.Any(None, probatio.In(list(PLAN_TYPES))),
        probatio.Optional("entry"): CLOCK,
        probatio.Optional("exit"): CLOCK,
        probatio.Optional("exit_with"): TEXT,
        probatio.Optional("self_decider_start"): CLOCK,
        probatio.Optional("self_decider_end"): CLOCK,
        probatio.Optional("comment"): TEXT,
        probatio.Optional("spare_time"): probatio.Any(
            None, {probatio.Required("start"): cv.time, probatio.Required("end"): cv.time, probatio.Optional("comment"): TEXT}
        ),
        **REPEAT,
    }
)
PLAN_OVERLAP_SCHEMA = _schema({probatio.Required("child_id"): cv.positive_int, probatio.Required("date"): cv.date, **REPEAT})
DELETE_PLAN_REPEAT_SCHEMA = _schema(
    {probatio.Required("child_id"): cv.positive_int, probatio.Required("plan_id"): cv.positive_int, probatio.Required("date"): cv.date}
)
ADD_PICKUP_SCHEMA = _schema(
    {
        probatio.Required("child_ids"): probatio.All(cv.ensure_list, [cv.positive_int], probatio.Length(min=1)),
        probatio.Required("name"): cv.string,
    }
)
DELETE_PICKUP_SCHEMA = _schema({probatio.Required("pickup_id"): cv.positive_int})


class _Actions(Protocol):
    """The part of Home Assistant's action registry this integration uses, fully typed."""

    def async_register(
        self,
        domain: str,
        service: str,
        service_func: Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]],
        schema: probatio.Schema,
        supports_response: SupportsResponse,
    ) -> None:
        """Register an action."""
        ...


async def _caller(hass: HomeAssistant, call: ServiceCall) -> User | None:
    """The user who called; None where none did, as in an automation.

    Raises:
        UnknownUser: The call names a user Home Assistant does not know.
    """
    if not call.context.user_id:
        return None
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context, user_id=call.context.user_id)
    return user


def _raised(err: FamilyActionError) -> HomeAssistantError:
    """The error an action raises for one of the family's actions that could not be done."""
    kind = HomeAssistantError if isinstance(err, AulaError | NotDoneError | UnknownError) else ServiceValidationError
    return kind(translation_domain=DOMAIN, translation_key=err.translation_key, translation_placeholders=err.placeholders)


def async_register_services(hass: HomeAssistant) -> None:
    """Register the actions, each as the entry's rights let the user calling, or an automation."""

    async def read(call: ServiceCall) -> ServiceResponse:
        entry: AulaConfigEntry | None = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
        user = await _caller(hass, call)
        try:
            access.require(hass, entry, user, "tools")
        except FamilyActionError as err:
            raise _raised(err) from None
        method: str = call.data["method"]
        try:
            answer: dict[str, Any] = await entry.runtime_data.client.read(
                method,
                dict(call.data["params"]),
                await pseudonym_key(hass),
                call.data["reveal"],
                call.data.get("body"),
            )
        except MethodRefusedError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="method_not_read_only",
                translation_placeholders={"method": method, "reason": str(err)},
            ) from None
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": error_text(err)},
            ) from None
        return answer

    def family(
        work: Callable[[ServiceCall, AulaConfigEntry, User | None], Coroutine[Any, Any, ServiceResponse]],
        right: str | None,
    ) -> Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]:
        """The action doing `work` as the user calling, where `right` is theirs; any user without one."""

        async def handle(call: ServiceCall) -> ServiceResponse:
            try:
                entry = family_actions.loaded_entry(hass, call.data["config_entry_id"])
                user = await _caller(hass, call)
                if right is not None:
                    access.require(hass, entry, user, right)
                return await work(call, entry, user)
            except FamilyActionError as err:
                raise _raised(err) from None

        return handle

    async def report_sick(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.report_sick(hass, entry, child)

    async def check_sick_report(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.check_sick_report(hass, entry, child)

    async def undo_sick(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.undo_sick(hass, entry, child)

    async def add_vacation(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        children = [family_actions.entry_child(hass, entry, child_id) for child_id in call.data["child_ids"]]
        await family_actions.add_vacation(hass, entry, children, call.data["start"], call.data["end"], call.data["comment"])
        return None

    async def delete_vacation(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        await family_actions.delete_vacation(hass, entry, call.data["vacation_id"])
        return None

    async def answer_vacation_request(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        days = vacation_days(call.data["days"])
        await family_actions.answer_vacation_request(hass, entry, child, call.data["request_id"], days, call.data["comment"])
        return None

    async def mark_post_seen(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.mark_post_seen(hass, entry, call.data["post_id"])

    async def send_message(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        await family_actions.reply(hass, entry, child, call.data["thread_id"], call.data["text"])
        return None

    async def probe_widgets(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.probe_widgets(hass, entry, call.data["reads"])

    def unread(entry: AulaConfigEntry, user: User | None) -> bool:
        return access.sees_unread(hass, entry, user)

    async def get_event(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"]) if "child_id" in call.data else None
        return await family_actions.event(hass, entry, call.data["event_id"], child, call.data.get("occurrence"))

    async def get_posts(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.fresh_posts(entry, unread(entry, user))

    async def get_post(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.post(hass, entry, call.data["post_id"], unread(entry, user))

    async def get_albums(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.fresh_albums(entry, unread(entry, user))

    async def get_album(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.album(hass, entry, call.data["album_id"], call.data["index"], unread(entry, user))

    async def get_media(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.media(hass, entry, call.data["media_id"], unread(entry, user))

    async def get_threads(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        if "page" in call.data:
            return await family_actions.thread_page(hass, entry, call.data["page"], unread(entry, user))
        return family_actions.message_threads(entry, unread(entry, user))

    async def get_thread(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.thread_messages(hass, entry, call.data["thread_id"], unread(entry, user), call.data.get("page"))

    async def get_contacts(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        if "group_id" in call.data:
            return await family_actions.contacts(hass, entry, call.data["group_id"])
        return await family_actions.fresh_contact_groups(entry)

    async def get_opening_hours(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.opening_hours(hass, entry, child, call.data["start"], call.data["end"])

    async def get_vacations(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.vacations(hass, entry, family_actions.entry_child(hass, entry, call.data["child_id"]))

    async def get_vacation_requests(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.vacation_requests(hass, entry, family_actions.entry_child(hass, entry, call.data["child_id"]))

    async def get_notifications(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return family_actions.unread_items(entry)

    async def clear_notifications(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await overview.clear(hass, entry, Kind(call.data["kind"]) if "kind" in call.data else None)

    async def add_pack_change(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        children = [family_actions.entry_child(hass, entry, child_id).id for child_id in call.data["child_ids"]]
        data = call.data
        change = entry.runtime_data.packing.async_add(
            children, data["from"], data.get("to"), data["kind"], data["where"], data.get("thing"), data.get("replaces"), user.name if user else None
        )
        answer: dict[str, Any] = {"change": change}
        return answer

    async def delete_pack_change(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        entry.runtime_data.packing.async_delete(call.data["change_id"])
        return None

    async def get_packing(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        day: date = call.data["date"]
        after = day + timedelta(days=1)
        found = entry.runtime_data.packing.days(child.id, day, after, await async_child_lessons(entry, child, (day, after)))
        return {"date": day.isoformat(), "pack": found["pack"][day.isoformat()], "changes": found["changes"]}

    async def get_plans(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.plans(entry, child, call.data["start"], call.data["end"])

    async def get_plan_overlap(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        repeat = AulaRepeatPattern(call.data["repeat"])
        return await family_actions.plan_overlap(hass, entry, child, call.data["date"], repeat, call.data.get("repeat_to"))

    async def save_plan(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.save_plan(hass, entry, child, plan_change(call.data["date"], dict(call.data)))

    async def delete_plan_repeat(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.delete_plan_repeat(hass, entry, child, call.data["plan_id"], call.data["date"])

    async def add_pickup(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        children = [family_actions.entry_child(hass, entry, child_id) for child_id in call.data["child_ids"]]
        return await family_actions.add_pickup(hass, entry, children, call.data["name"])

    async def delete_pickup(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.delete_pickup(hass, entry, call.data["pickup_id"])

    async def get_go_home_with(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.go_home_with(hass, entry, family_actions.entry_child(hass, entry, call.data["child_id"]))

    async def answer_event(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        data = call.data
        return await family_actions.answer_event(
            hass, entry, data["event_id"], data["answer"], data.get("occurrence"), data.get("adults"), data.get("children")
        )

    async def book_meeting_time(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.book_meeting_time(hass, entry, child, call.data["event_id"], call.data["slot_id"], call.data["index"])

    async def move_meeting_time(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        return await family_actions.move_meeting_time(hass, entry, child, call.data["event_id"], call.data["slot_id"], call.data["index"])

    async def decline_meeting(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry, call.data["child_id"])
        data = call.data
        return await family_actions.decline_meeting(hass, entry, child, data["event_id"], data.get("slot_id"), data.get("index"))

    actions = _actions(hass)
    actions.async_register(DOMAIN, SERVICE_READ, read, READ_SCHEMA, SupportsResponse.ONLY)
    actions.async_register(DOMAIN, SERVICE_REPORT_SICK, family(report_sick, "sick_reports"), CHILD_SCHEMA, SupportsResponse.OPTIONAL)
    actions.async_register(DOMAIN, SERVICE_UNDO_SICK, family(undo_sick, "sick_reports"), CHILD_SCHEMA, SupportsResponse.OPTIONAL)
    actions.async_register(DOMAIN, SERVICE_CHECK_SICK_REPORT, family(check_sick_report, "sick_reports"), CHILD_SCHEMA, SupportsResponse.ONLY)
    actions.async_register(DOMAIN, SERVICE_ADD_VACATION, family(add_vacation, "vacations"), ADD_VACATION_SCHEMA, SupportsResponse.NONE)
    actions.async_register(DOMAIN, SERVICE_DELETE_VACATION, family(delete_vacation, "vacations"), DELETE_VACATION_SCHEMA, SupportsResponse.NONE)
    actions.async_register(
        DOMAIN, SERVICE_ANSWER_VACATION_REQUEST, family(answer_vacation_request, "vacation_requests"), ANSWER_VACATION_REQUEST_SCHEMA, SupportsResponse.NONE
    )
    actions.async_register(DOMAIN, SERVICE_SEND_MESSAGE, family(send_message, "messages_reply"), SEND_MESSAGE_SCHEMA, SupportsResponse.NONE)
    actions.async_register(DOMAIN, SERVICE_MARK_POST_SEEN, family(mark_post_seen, "news_seen"), MARK_POST_SEEN_SCHEMA, SupportsResponse.OPTIONAL)
    actions.async_register(DOMAIN, SERVICE_PROBE_WIDGETS, family(probe_widgets, "tools"), PROBE_SCHEMA, SupportsResponse.ONLY)
    actions.async_register(
        DOMAIN, SERVICE_CLEAR_NOTIFICATIONS, family(clear_notifications, "clear_notifications"), CLEAR_SCHEMA, SupportsResponse.OPTIONAL
    )
    actions.async_register(
        DOMAIN, SERVICE_ADD_PACK_CHANGE, family(add_pack_change, "pack_changes"), ADD_PACK_CHANGE_SCHEMA, SupportsResponse.OPTIONAL
    )
    actions.async_register(
        DOMAIN, SERVICE_DELETE_PACK_CHANGE, family(delete_pack_change, "pack_changes"), DELETE_PACK_CHANGE_SCHEMA, SupportsResponse.NONE
    )
    changes = [
        (SERVICE_SAVE_PLAN, save_plan, SAVE_PLAN_SCHEMA),
        (SERVICE_DELETE_PLAN_REPEAT, delete_plan_repeat, DELETE_PLAN_REPEAT_SCHEMA),
        (SERVICE_ADD_PICKUP, add_pickup, ADD_PICKUP_SCHEMA),
        (SERVICE_DELETE_PICKUP, delete_pickup, DELETE_PICKUP_SCHEMA),
    ]
    for service, change, schema in changes:
        actions.async_register(DOMAIN, service, family(change, "presence_plans"), schema, SupportsResponse.OPTIONAL)
    answers = [
        (SERVICE_ANSWER_EVENT, answer_event, ANSWER_EVENT_SCHEMA),
        (SERVICE_BOOK_MEETING_TIME, book_meeting_time, MEETING_TIME_SCHEMA),
        (SERVICE_MOVE_MEETING_TIME, move_meeting_time, MEETING_TIME_SCHEMA),
        (SERVICE_DECLINE_MEETING, decline_meeting, DECLINE_MEETING_SCHEMA),
    ]
    for service, change, schema in answers:
        actions.async_register(DOMAIN, service, family(change, "event_answers"), schema, SupportsResponse.OPTIONAL)
    reads: list[tuple[str, Callable[[ServiceCall, AulaConfigEntry, User | None], Coroutine[Any, Any, ServiceResponse]], str | None, probatio.Schema]] = [
        ("get_event", get_event, None, EVENT_SCHEMA),
        ("get_posts", get_posts, "news_read", ENTRY_SCHEMA),
        ("get_post", get_post, "news_read", POST_SCHEMA),
        ("get_albums", get_albums, "gallery_read", ENTRY_SCHEMA),
        ("get_album", get_album, "gallery_read", ALBUM_SCHEMA),
        ("get_media", get_media, "gallery_read", MEDIA_SCHEMA),
        ("get_threads", get_threads, "messages_read", THREADS_SCHEMA),
        ("get_thread", get_thread, "messages_read", THREAD_SCHEMA),
        ("get_contacts", get_contacts, "contacts", CONTACTS_SCHEMA),
        ("get_opening_hours", get_opening_hours, None, OPENING_HOURS_SCHEMA),
        ("get_vacations", get_vacations, None, CHILD_SCHEMA),
        ("get_vacation_requests", get_vacation_requests, None, CHILD_SCHEMA),
        ("get_notifications", get_notifications, "unread", ENTRY_SCHEMA),
        ("get_packing", get_packing, None, PACKING_SCHEMA),
        ("get_plans", get_plans, None, PLANS_SCHEMA),
        ("get_plan_overlap", get_plan_overlap, "presence_plans", PLAN_OVERLAP_SCHEMA),
        ("get_go_home_with", get_go_home_with, "presence_plans", CHILD_SCHEMA),
    ]
    for service, work, right, schema in reads:
        actions.async_register(DOMAIN, service, family(work, right), schema, SupportsResponse.ONLY)


def _actions(hass: HomeAssistant) -> _Actions:
    return hass.services
