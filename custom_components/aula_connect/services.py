"""The integration's actions: read one method of Aula's API, with who someone is replaced; what the
websocket API reads - an event, the news, the pictures, the messages, the contact lists, the opening hours,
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
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import VolDictType

from . import access, family_actions
from .aula_data import AulaConfigEntry
from .const import DOMAIN
from .diagnostics import pseudonym_key
from .family_actions import AulaSideError, FamilyActionError
from .redact import error_text
from .packing import CHANGE_KINDS, WHERE_KINDS
from .presence_plans import PLAN_TYPES, REPEATS
from .unsettled import declared
from .websocket_api import (
    KINDS,
    MAX_ANSWERED_DAYS,
    MAX_CHILDREN,
    PICKUP_NAME,
    PLAN_COMMENT,
    REPLY_TEXT,
    VACATION_COMMENT,
    async_lessons_read,
    check_unsettled,
    last_day,
    not_boolean,
    packed_days,
    send_change,
)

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
SERVICE_CHECK_CHANGE = "check_change"

READ_SCHEMA = probatio.Schema(
    {
        probatio.Required("config_entry_id"): cv.string,
        probatio.Required("method"): cv.string,
        probatio.Optional("params", default={}): {cv.string: cv.string},
        probatio.Optional("reveal", default=False): probatio.Any(cv.boolean, [cv.string]),
        probatio.Optional("body"): dict,
    }
)


AULA_ID = probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=1))
"""An id of Aula's: an integer, or a text of one, as a template gives it, at least 1, never a boolean."""
INDEX = probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=0))
"""A time's place among a meeting's slot's times, 0 the first."""
CHILD_IDS = probatio.All(cv.ensure_list, [AULA_ID], probatio.Length(min=1, max=MAX_CHILDREN))
"""The children one change applies to, by Aula's ids."""


def _schema(fields: VolDictType) -> probatio.Schema:
    """The schema of an action of an entry, with its further fields."""
    return probatio.Schema({probatio.Required("config_entry_id"): cv.string, **fields})


CHILD_SCHEMA = _schema({probatio.Required("child_id"): AULA_ID})
ADD_VACATION_SCHEMA = _schema(
    {
        probatio.Required("child_ids"): CHILD_IDS,
        probatio.Required("start"): cv.date,
        probatio.Required("end"): cv.date,
        probatio.Optional("comment", default=""): probatio.All(cv.string, VACATION_COMMENT),
    }
)
DELETE_VACATION_SCHEMA = _schema({probatio.Required("vacation_id"): AULA_ID})
MARK_POST_SEEN_SCHEMA = _schema({probatio.Required("post_id"): AULA_ID})
ANSWER_VACATION_REQUEST_SCHEMA = _schema(
    {
        probatio.Required("child_id"): AULA_ID,
        probatio.Required("vacation_request_id"): AULA_ID,
        probatio.Required("days"): probatio.All(
            [
                {
                    probatio.Required("date"): cv.date,
                    probatio.Required("is_coming"): cv.boolean,
                    probatio.Optional("entry"): probatio.Any(None, cv.time),
                    probatio.Optional("exit"): probatio.Any(None, cv.time),
                }
            ],
            probatio.Length(min=1, max=MAX_ANSWERED_DAYS),
        ),
        probatio.Optional("comment", default=""): cv.string,
    }
)
SEND_MESSAGE_SCHEMA = _schema(
    {
        probatio.Required("child_id"): AULA_ID,
        probatio.Required("thread_id"): AULA_ID,
        probatio.Required("text"): probatio.All(cv.string, REPLY_TEXT),
    }
)
PROBE_SCHEMA = _schema({probatio.Optional("reads", default=list): [cv.string]})
ENTRY_SCHEMA = _schema({})
EVENT_SCHEMA = _schema(
    {probatio.Required("event_id"): AULA_ID, probatio.Optional("child_id"): AULA_ID, probatio.Optional("occurrence"): cv.date}
)
PARTICIPANTS = probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=0, max=PARTICIPANTS_MAX))
"""How many adults, or children, an answer says come."""
ANSWER_EVENT_SCHEMA = _schema(
    {
        probatio.Required("event_id"): AULA_ID,
        probatio.Required("answer"): probatio.In(list(EVENT_ANSWERS)),
        probatio.Optional("occurrence"): cv.date,
        probatio.Optional("adult_count"): probatio.Any(None, PARTICIPANTS),
        probatio.Optional("child_count"): probatio.Any(None, PARTICIPANTS),
    }
)
MEETING_TIME_SCHEMA = _schema(
    {
        probatio.Required("event_id"): AULA_ID,
        probatio.Required("child_id"): AULA_ID,
        probatio.Required("slot_id"): AULA_ID,
        probatio.Required("index"): INDEX,
    }
)
DECLINE_MEETING_SCHEMA = _schema(
    {
        probatio.Required("event_id"): AULA_ID,
        probatio.Required("child_id"): AULA_ID,
        probatio.Optional("slot_id"): AULA_ID,
        probatio.Optional("index"): INDEX,
    }
)
CHECK_CHANGE_SCHEMA = probatio.Schema({probatio.Required("unsettled_id"): cv.string})
POST_SCHEMA = _schema({probatio.Required("post_id"): AULA_ID})
ALBUM_PAGE = probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=0))
"""A page of an album's pictures and videos, 0 the first."""
ALBUM_SCHEMA = _schema({probatio.Required("album_id"): AULA_ID, probatio.Optional("page", default=0): ALBUM_PAGE})
MEDIA_SCHEMA = _schema({probatio.Required("media_id"): AULA_ID})
PAGE = probatio.Any(None, probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=0)))
"""A page of the threads, 0 the newest; None where none is given."""
THREAD_SCHEMA = _schema({probatio.Required("thread_id"): AULA_ID, probatio.Optional("page"): PAGE})
THREADS_SCHEMA = _schema({probatio.Optional("page"): PAGE})
CONTACTS_SCHEMA = _schema({probatio.Optional("contact_group_id"): AULA_ID})
OPENING_HOURS_SCHEMA = _schema(
    {probatio.Required("child_id"): AULA_ID, probatio.Required("start"): cv.date, probatio.Required("end"): cv.date}
)
CLEAR_SCHEMA = _schema({probatio.Optional("kind"): probatio.Any(None, probatio.In(KINDS))})
ADD_PACK_CHANGE_SCHEMA = _schema(
    {
        probatio.Required("child_ids"): CHILD_IDS,
        probatio.Required("from"): cv.date,
        probatio.Optional("to"): probatio.Any(None, cv.date),
        probatio.Required("kind"): probatio.In(CHANGE_KINDS),
        probatio.Required("where"): {
            probatio.Required("kind"): probatio.In(WHERE_KINDS),
            probatio.Optional("name"): probatio.Any(None, cv.string),
        },
        probatio.Optional("thing"): probatio.Any(None, cv.string),
        probatio.Optional("replaces"): probatio.Any(None, cv.string),
        probatio.Optional("icon"): probatio.Any(None, cv.string),
    }
)
DELETE_PACK_CHANGE_SCHEMA = _schema({probatio.Required("change_id"): cv.string})
PACKING_SCHEMA = _schema({probatio.Required("child_id"): AULA_ID, probatio.Required("date"): cv.date})
PLANS_SCHEMA = OPENING_HOURS_SCHEMA
CLOCK = probatio.Any(None, cv.time)
"""A time of day, or none."""
TEXT = probatio.Any(None, cv.string)
"""A text, or none."""
PLAN_TEXT = probatio.Any(None, probatio.All(cv.string, PLAN_COMMENT))
"""A comment of a day's plan, or of its spare time activity, or none."""
REPEAT: VolDictType = {
    probatio.Optional("repeat", default="never"): probatio.In(REPEATS),
    probatio.Optional("repeat_end"): probatio.Any(None, cv.date),
}
SAVE_PLAN_SCHEMA = _schema(
    {
        probatio.Required("child_id"): AULA_ID,
        probatio.Required("date"): cv.date,
        probatio.Optional("exit_type"): probatio.Any(None, probatio.In(list(PLAN_TYPES))),
        probatio.Optional("entry"): CLOCK,
        probatio.Optional("exit"): CLOCK,
        probatio.Optional("exit_with"): TEXT,
        probatio.Optional("self_decider_start"): CLOCK,
        probatio.Optional("self_decider_end"): CLOCK,
        probatio.Optional("comment"): PLAN_TEXT,
        probatio.Optional("spare_time"): probatio.Any(
            None, {probatio.Required("start"): cv.time, probatio.Required("end"): cv.time, probatio.Optional("comment"): PLAN_TEXT}
        ),
        **REPEAT,
    }
)
PLAN_OVERLAP_SCHEMA = _schema({probatio.Required("child_id"): AULA_ID, probatio.Required("date"): cv.date, **REPEAT})
DELETE_PLAN_REPEAT_SCHEMA = _schema(
    {probatio.Required("child_id"): AULA_ID, probatio.Required("plan_id"): AULA_ID, probatio.Required("date"): cv.date}
)
ADD_PICKUP_SCHEMA = _schema(
    {
        probatio.Required("child_ids"): CHILD_IDS,
        probatio.Required("name"): probatio.All(cv.string, PICKUP_NAME),
    }
)
DELETE_PICKUP_SCHEMA = _schema({probatio.Required("pickup_id"): AULA_ID})


CHANGING: dict[str, tuple[str, probatio.Schema, SupportsResponse]] = {
    SERVICE_REPORT_SICK: ("sick/report", CHILD_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_UNDO_SICK: ("sick/undo", CHILD_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_ADD_VACATION: ("vacation/create", ADD_VACATION_SCHEMA, SupportsResponse.NONE),
    SERVICE_DELETE_VACATION: ("vacation/delete", DELETE_VACATION_SCHEMA, SupportsResponse.NONE),
    SERVICE_ANSWER_VACATION_REQUEST: ("vacation_request/answer", ANSWER_VACATION_REQUEST_SCHEMA, SupportsResponse.NONE),
    SERVICE_SEND_MESSAGE: ("thread/reply", SEND_MESSAGE_SCHEMA, SupportsResponse.NONE),
    SERVICE_MARK_POST_SEEN: ("post/mark_seen", MARK_POST_SEEN_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_CLEAR_NOTIFICATIONS: ("notification/clear", CLEAR_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_SAVE_PLAN: ("plan/save", SAVE_PLAN_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_DELETE_PLAN_REPEAT: ("plan/repeat/delete", DELETE_PLAN_REPEAT_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_ADD_PICKUP: ("pickup/create", ADD_PICKUP_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_DELETE_PICKUP: ("pickup/delete", DELETE_PICKUP_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_ANSWER_EVENT: ("event/answer", ANSWER_EVENT_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_BOOK_MEETING_TIME: ("meeting/book", MEETING_TIME_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_MOVE_MEETING_TIME: ("meeting/move", MEETING_TIME_SCHEMA, SupportsResponse.OPTIONAL),
    SERVICE_DECLINE_MEETING: ("meeting/decline", DECLINE_MEETING_SCHEMA, SupportsResponse.OPTIONAL),
}
"""Each action that sends a change to Aula: the change it sends, by its command without
"aula_connect/", its schema, and whether it answers."""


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


def _for_an_administrator(
    hass: HomeAssistant, work: Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]
) -> Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]:
    """The action doing `work` for an administrator or an automation alone, as Home Assistant's
    own administrator actions are.

    Raises:
        UnknownUser: The call names a user Home Assistant does not know.
        Unauthorized: The user calling is no administrator.
    """

    async def handle(call: ServiceCall) -> ServiceResponse:
        user = await _caller(hass, call)
        if user is not None and not user.is_admin:
            raise Unauthorized(context=call.context)
        return await work(call)

    return handle


def _raised(err: FamilyActionError) -> HomeAssistantError:
    """The error an action raises for one of the family's actions that could not be done."""
    kind = HomeAssistantError if isinstance(err, AulaSideError) else ServiceValidationError
    return kind(translation_domain=DOMAIN, translation_key=err.translation_key, translation_placeholders=err.placeholders)


def async_register_services(hass: HomeAssistant) -> None:
    """Register the actions, each as the entry's rights let the user calling, or an automation;
    reading Aula as it answers and probing the services of its widgets for an administrator alone."""

    async def read(call: ServiceCall) -> ServiceResponse:
        entry: AulaConfigEntry | None = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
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

    async def check_sick_report(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"])
        return await family_actions.check_sick_report(hass, entry.runtime_data, child)

    async def probe_widgets(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.probe_widgets(hass, entry.runtime_data, call.data["reads"])

    def unread(entry: AulaConfigEntry, user: User | None) -> bool:
        return access.sees_unread(hass, entry, user)

    async def get_event(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child_id = call.data.get("child_id")
        child = family_actions.entry_child(hass, entry.runtime_data, child_id) if child_id is not None else None
        return {"event": await family_actions.event(hass, entry.runtime_data, call.data["event_id"], child, call.data.get("occurrence"))}

    async def get_posts(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.fresh_posts(entry.runtime_data, unread(entry, user))

    async def get_post(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.post(hass, entry.runtime_data, call.data["post_id"], unread(entry, user))

    async def get_albums(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.fresh_albums(entry.runtime_data, unread(entry, user))

    async def get_album(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.album(hass, entry.runtime_data, call.data["album_id"], call.data["page"], unread(entry, user))

    async def get_media(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.media(hass, entry.runtime_data, call.data["media_id"], unread(entry, user))

    async def get_threads(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        if call.data.get("page") is not None:
            return await family_actions.thread_page(hass, entry.runtime_data, call.data["page"], unread(entry, user))
        return family_actions.message_threads(hass, entry.runtime_data, unread(entry, user))

    async def get_thread(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        return await family_actions.thread_messages(hass, entry.runtime_data, call.data["thread_id"], unread(entry, user), call.data.get("page"))

    async def get_contacts(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        if "contact_group_id" in call.data:
            return await family_actions.contacts(hass, entry.runtime_data, call.data["contact_group_id"])
        return await family_actions.fresh_contact_groups(entry.runtime_data)

    async def get_opening_hours(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"])
        return await family_actions.opening_hours(hass, entry.runtime_data, child, call.data["start"], call.data["end"])

    async def get_vacations(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.vacations(hass, entry.runtime_data, family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"]))

    async def get_vacation_requests(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.vacation_requests(hass, entry.runtime_data, family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"]))

    async def get_notifications(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return family_actions.unread_items(entry.runtime_data)

    async def add_pack_change(call: ServiceCall, entry: AulaConfigEntry, user: User | None) -> ServiceResponse:
        children = [family_actions.entry_child(hass, entry.runtime_data, child_id).id for child_id in call.data["child_ids"]]
        data = call.data
        change = entry.runtime_data.packing.async_add(
            children,
            data["from"],
            data.get("to"),
            data["kind"],
            data["where"],
            data.get("thing"),
            data.get("replaces"),
            user.name if user else None,
            icon=data.get("icon"),
        )
        answer: dict[str, Any] = {"change": change}
        return answer

    async def delete_pack_change(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        entry.runtime_data.packing.async_delete(call.data["change_id"])
        return None

    async def get_packing(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"])
        day: date = call.data["date"]
        after = day + timedelta(days=1)
        found = entry.runtime_data.packing.days(child.id, day, after, await async_lessons_read(entry, child, (day, after)))
        answer: dict[str, Any] = {
            "date": day.isoformat(),
            "pack": packed_days(entry.runtime_data.memory, child.id, found["pack"])[day.isoformat()],
            "changes": found["changes"],
        }
        return answer

    async def get_plans(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"])
        return await family_actions.plans(entry.runtime_data, child, call.data["start"], call.data["end"])

    async def get_plan_overlap(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        child = family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"])
        repeat = AulaRepeatPattern(call.data["repeat"])
        return await family_actions.plan_overlap(hass, entry.runtime_data, child, call.data["date"], repeat, last_day(call.data.get("repeat_end")))

    async def get_go_home_with(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
        return await family_actions.go_home_with(hass, entry.runtime_data, family_actions.entry_child(hass, entry.runtime_data, call.data["child_id"]))

    def changing(command: str, supports: SupportsResponse) -> Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]:
        """The action that sends the change `command` names once, answering as `supports` lets it."""

        async def work(call: ServiceCall, entry: AulaConfigEntry, _: User | None) -> ServiceResponse:
            answer = await send_change(hass, entry, command, call.data, call.context.user_id)
            return None if supports is SupportsResponse.NONE else answer

        return family(work, declared(command).right)

    async def check(call: ServiceCall) -> ServiceResponse:
        try:
            return await check_unsettled(hass, await _caller(hass, call), call.data["unsettled_id"])
        except FamilyActionError as err:
            raise _raised(err) from None

    actions = _actions(hass)
    actions.async_register(DOMAIN, SERVICE_READ, _for_an_administrator(hass, read), READ_SCHEMA, SupportsResponse.ONLY)
    actions.async_register(DOMAIN, SERVICE_CHECK_SICK_REPORT, family(check_sick_report, "sick_reports"), CHILD_SCHEMA, SupportsResponse.ONLY)
    actions.async_register(
        DOMAIN, SERVICE_PROBE_WIDGETS, _for_an_administrator(hass, family(probe_widgets, None)), PROBE_SCHEMA, SupportsResponse.ONLY
    )
    actions.async_register(
        DOMAIN, SERVICE_ADD_PACK_CHANGE, family(add_pack_change, "pack_changes"), ADD_PACK_CHANGE_SCHEMA, SupportsResponse.OPTIONAL
    )
    actions.async_register(
        DOMAIN, SERVICE_DELETE_PACK_CHANGE, family(delete_pack_change, "pack_changes"), DELETE_PACK_CHANGE_SCHEMA, SupportsResponse.NONE
    )
    for service, (command, schema, supports) in CHANGING.items():
        actions.async_register(DOMAIN, service, changing(command, supports), schema, supports)
    actions.async_register(DOMAIN, SERVICE_CHECK_CHANGE, check, CHECK_CHANGE_SCHEMA, SupportsResponse.ONLY)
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
