"""The websocket API of the entries' children: their days - lessons, events, weekly plan tasks and
birthdays - and what Aula tells of one event alone; their day today; the news, the albums, the
threads, the contact lists and what is unread, each sent at once and again when it changes; the
threads further back, a page at a time; the unread items of one kind, one by one; and what a
guardian does in Aula for them, each on the user's explicit action: report sick, register a
vacation, answer a vacation request, plan when a child comes and goes and who fetches it, answer
an invitation and book a meeting's time, reply in a thread, mark what is unread seen or read, and
clear notifications; and the children's planned coming and going, sent at once and again when it
changes."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any, cast

import probatio
from aula_connect.api.models.constants import AulaCalendarEventType
from aula_connect.api.models.module import (
    AulaCalendarEvent,
    AulaChildProfile,
    AulaPresencePlanChange,
    AulaRepeatPattern,
    AulaSpareTimeActivity,
    AulaVacationDay,
    EVENT_ANSWERS,
    PARTICIPANTS_MAX,
)
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import (
    ERR_HOME_ASSISTANT_ERROR,
    ERR_INVALID_FORMAT,
    ERR_NOT_FOUND,
    ERR_NOT_SUPPORTED,
    WebSocketCommandHandler,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry, ConfigEntryChange, ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.typing import VolDictType
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from . import access, family_actions
from .aula_data import AulaConfigEntry
from .aula_data_coordinator import MESSAGE_THREADS, NOTIFICATIONS, VACATION_REQUESTS
from .shown_coordinators import ShownCoordinator
from .calendar import booked_time_slot, celebrated_on, is_meeting, shown_for
from .const import DOMAIN
from .devices import child_identifier
from .entity import child_unique_id
from .family_actions import (
    AulaError,
    FamilyActionError,
    Check,
    InvalidError,
    NotAllowedError,
    NotDoneError,
    NotFoundError,
    NotSupportedError,
    SlotTakenError,
    UnknownError,
    all_day_dates,
)
from .notifications import Kind
from .packing import CHANGE_KINDS, WHERE_KINDS
from .presence_plans import PLAN_TYPES, REPEATS, weeks_of
from . import overview

MAX_DAYS = 21
"""The most days one subscription covers."""

type Days = tuple[date, date]
"""A first day and the day after the last."""

# Home Assistant's signatures name probatio's All without its type parameter, which a strict
# check takes for an unknown type; these are the types they have.
_websocket_command: Callable[[VolDictType], Callable[[WebSocketCommandHandler], WebSocketCommandHandler]] = getattr(
    websocket_api, "websocket_command"
)
_async_register_command: Callable[[HomeAssistant, WebSocketCommandHandler], None] = getattr(
    websocket_api, "async_register_command"
)

ERR_NOT_ALLOWED = "not_allowed"
"""The error of a change in Aula the entry's options do not allow."""
ERR_SLOT_TAKEN = "slot_taken"
"""The error of a meeting's time that was taken, as read or meanwhile, and not booked."""
ERR_NOT_DONE = "not_done"
"""The error of a change Aula answered with an error, and that was read back as not done."""
ERR_UNKNOWN = "unknown"
"""The error of a change Aula answered with an error, and whose result could not be read back."""
_async_response: Callable[
    [Callable[[HomeAssistant, ActiveConnection, dict[str, Any]], Awaitable[None]]], WebSocketCommandHandler
] = getattr(websocket_api, "async_response")


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the API's commands."""
    _async_register_command(hass, ws_children)
    _async_register_command(hass, ws_subscribe_week)
    _async_register_command(hass, ws_event)
    _async_register_command(hass, ws_subscribe_today)
    _async_register_command(hass, ws_report_sick)
    _async_register_command(hass, ws_undo_sick)
    _async_register_command(hass, ws_check_sick)
    _async_register_command(hass, ws_threads)
    _async_register_command(hass, ws_reply)
    _async_register_command(hass, ws_vacations)
    _async_register_command(hass, ws_subscribe_posts)
    _async_register_command(hass, ws_opening_hours)
    _async_register_command(hass, ws_add_vacation)
    _async_register_command(hass, ws_delete_vacation)
    _async_register_command(hass, ws_post_seen)
    _async_register_command(hass, ws_subscribe_albums)
    _async_register_command(hass, ws_album)
    _async_register_command(hass, ws_album_seen)
    _async_register_command(hass, ws_subscribe_messages)
    _async_register_command(hass, ws_thread)
    _async_register_command(hass, ws_thread_page)
    _async_register_command(hass, ws_thread_read)
    _async_register_command(hass, ws_thread_unread)
    _async_register_command(hass, ws_thread_reply)
    _async_register_command(hass, ws_subscribe_contact_groups)
    _async_register_command(hass, ws_contacts)
    _async_register_command(hass, ws_vacation_requests)
    _async_register_command(hass, ws_answer_vacation_request)
    _async_register_command(hass, ws_subscribe_unread)
    _async_register_command(hass, ws_refresh)
    _async_register_command(hass, ws_album_opened)
    _async_register_command(hass, ws_media_shown)
    _async_register_command(hass, ws_notification_items)
    _async_register_command(hass, ws_clear_notifications)
    _async_register_command(hass, ws_add_pack_change)
    _async_register_command(hass, ws_delete_pack_change)
    _async_register_command(hass, ws_subscribe_plans)
    _async_register_command(hass, ws_plan_overlap)
    _async_register_command(hass, ws_save_plan)
    _async_register_command(hass, ws_delete_plan_repeat)
    _async_register_command(hass, ws_add_pickup)
    _async_register_command(hass, ws_delete_pickup)
    _async_register_command(hass, ws_go_home_with)
    _async_register_command(hass, ws_answer_event)
    _async_register_command(hass, ws_book_meeting_time)
    _async_register_command(hass, ws_move_meeting_time)
    _async_register_command(hass, ws_decline_meeting)
    _async_register_command(hass, ws_check)


def _loaded_entries(hass: HomeAssistant) -> list[AulaConfigEntry]:
    return cast(list[AulaConfigEntry], hass.config_entries.async_loaded_entries(DOMAIN))


CHILDREN_SCHEMA: VolDictType = {probatio.Required("type"): "aula_connect/children"}
WEEK_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/week/subscribe",
    probatio.Required("entry_id"): str,
    probatio.Required("child_id"): int,
    probatio.Required("start"): cv.date,
    probatio.Required("end"): cv.date,
}

EVENT_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/event",
    probatio.Required("entry_id"): str,
    probatio.Optional("child_id"): int,
    probatio.Required("event_id"): int,
    probatio.Optional("occurrence"): probatio.Any(None, cv.date),
}
PARTICIPANTS = probatio.Any(None, probatio.All(int, probatio.Range(min=0, max=PARTICIPANTS_MAX)))
"""How many adults, or children, an answer says come, or none."""
EVENT_ANSWER_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/event/answer",
    probatio.Required("entry_id"): str,
    probatio.Required("event_id"): int,
    probatio.Required("answer"): probatio.In(list(EVENT_ANSWERS)),
    probatio.Optional("occurrence"): probatio.Any(None, cv.date),
    probatio.Optional("adults"): PARTICIPANTS,
    probatio.Optional("children"): PARTICIPANTS,
}


def _child_schema(command: str, **fields: Any) -> VolDictType:
    """The schema of a command about one child of an entry, with its further fields."""
    return {
        probatio.Required("type"): command,
        probatio.Required("entry_id"): str,
        probatio.Required("child_id"): int,
        **{probatio.Required(name): value for name, value in fields.items()},
    }


TODAY_SCHEMA = _child_schema("aula_connect/today/subscribe")
REPORT_SICK_SCHEMA = _child_schema("aula_connect/sick/report")
UNDO_SICK_SCHEMA = _child_schema("aula_connect/sick/undo")
CHECK_SICK_SCHEMA = _child_schema("aula_connect/sick/check")
THREADS_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/threads"),
    probatio.Optional("thread_ids", default=[]): [int],
}
REPLY_SCHEMA = _child_schema("aula_connect/message/reply", thread_id=int, text=str)
VACATIONS_SCHEMA = _child_schema("aula_connect/vacations")
OPENING_HOURS_SCHEMA = _child_schema("aula_connect/opening_hours", start=cv.date, end=cv.date)
ADD_VACATION_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/vacation/add",
    probatio.Required("entry_id"): str,
    probatio.Required("child_ids"): [int],
    probatio.Required("start"): cv.date,
    probatio.Required("end"): cv.date,
    probatio.Optional("comment", default=""): str,
}
PACK_CHANGE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/change/add",
    probatio.Required("entry_id"): str,
    probatio.Required("child_ids"): probatio.All([int], probatio.Length(min=1)),
    probatio.Required("from"): cv.date,
    probatio.Optional("to"): probatio.Any(None, cv.date),
    probatio.Required("kind"): probatio.In(CHANGE_KINDS),
    probatio.Required("where"): {
        probatio.Required("kind"): probatio.In(WHERE_KINDS),
        probatio.Optional("name"): probatio.Any(None, str),
    },
    probatio.Optional("thing"): probatio.Any(None, str),
    probatio.Optional("replaces"): probatio.Any(None, str),
}
DELETE_PACK_CHANGE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/change/delete",
    probatio.Required("entry_id"): str,
    probatio.Required("change_id"): str,
}
# A command's own "id" is the message's, so the vacation and the request are named apart.
DELETE_VACATION_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/vacation/delete",
    probatio.Required("entry_id"): str,
    probatio.Required("vacation_id"): int,
}
POST_SEEN_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/post/seen",
    probatio.Required("entry_id"): str,
    probatio.Required("post_id"): int,
}
ALBUM_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/album",
    probatio.Required("entry_id"): str,
    probatio.Required("album_id"): int,
    probatio.Optional("index", default=0): probatio.All(int, probatio.Range(min=0)),
}
ALBUM_SEEN_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/album/seen",
    probatio.Required("entry_id"): str,
    probatio.Required("album_id"): int,
}
PAGE = probatio.All(int, probatio.Range(min=1))
"""A page of the threads further back than the newest, 1 the first."""
THREAD_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread",
    probatio.Required("entry_id"): str,
    probatio.Required("thread_id"): int,
    probatio.Optional("page"): PAGE,
}
MEDIA_SHOWN_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/media/shown",
    probatio.Required("entry_id"): str,
    probatio.Required("media_id"): int,
}
ALBUM_OPENED_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/album/opened",
    probatio.Required("entry_id"): str,
    probatio.Required("album_id"): int,
}
KINDS = [kind.value for kind in Kind]
"""The kinds of what Aula notifies of, by their names."""
NOTIFICATION_ITEMS_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/notifications/items",
    probatio.Required("entry_id"): str,
    probatio.Required("kind"): probatio.In(KINDS),
}
CLEAR_NOTIFICATIONS_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/notifications/clear",
    probatio.Required("entry_id"): str,
    probatio.Optional("kind"): probatio.In(KINDS),
}
REFRESH_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/refresh",
    probatio.Required("entry_id"): str,
    probatio.Required("kind"): probatio.In(list(family_actions.REFRESHED)),
}


def _entry_schema(command: str) -> VolDictType:
    """The schema of a command about one entry."""
    return {probatio.Required("type"): command, probatio.Required("entry_id"): str}


POSTS_SCHEMA = _entry_schema("aula_connect/posts/subscribe")
ALBUMS_SCHEMA = _entry_schema("aula_connect/albums/subscribe")
MESSAGES_SCHEMA = _entry_schema("aula_connect/messages/subscribe")
CONTACT_GROUPS_SCHEMA = _entry_schema("aula_connect/contact_groups/subscribe")
UNREAD_SCHEMA = _entry_schema("aula_connect/unread/subscribe")
CONTACTS_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/contacts",
    probatio.Required("entry_id"): str,
    probatio.Required("group_id"): int,
}
THREAD_PAGE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/threads/page",
    probatio.Required("entry_id"): str,
    probatio.Required("page"): PAGE,
}
THREAD_READ_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/read",
    probatio.Required("entry_id"): str,
    probatio.Required("thread_id"): int,
    probatio.Optional("page"): PAGE,
}
THREAD_UNREAD_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/unread",
    probatio.Required("entry_id"): str,
    probatio.Required("thread_id"): int,
    probatio.Optional("page"): PAGE,
}
THREAD_REPLY_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/reply",
    probatio.Required("entry_id"): str,
    probatio.Required("thread_id"): int,
    probatio.Required("text"): str,
    probatio.Optional("page"): PAGE,
}
VACATION_REQUESTS_SCHEMA = _child_schema("aula_connect/vacation_requests")
DAY_SCHEMA: VolDictType = {
    probatio.Required("date"): cv.date,
    probatio.Required("is_coming"): bool,
    probatio.Optional("entry_time"): probatio.Any(None, cv.time),
    probatio.Optional("exit_time"): probatio.Any(None, cv.time),
}
ANSWER_VACATION_REQUEST_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/vacation_request/answer", request_id=int, days=[DAY_SCHEMA]),
    probatio.Optional("comment", default=""): str,
}


PLANS_SCHEMA = _child_schema("aula_connect/plans/subscribe", start=cv.date, end=cv.date)
CLOCK = probatio.Any(None, cv.time)
"""A time of day, or none."""
TEXT = probatio.Any(None, str)
"""A text, or none."""
PLAN_FIELDS: VolDictType = {
    # The message's own "type" names the command, so the way home is named apart.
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
    probatio.Optional("repeat", default="never"): probatio.In(REPEATS),
    probatio.Optional("repeat_to"): probatio.Any(None, cv.date),
}
"""A day's plan as the cards send it, beside its day."""
PLAN_SAVE_SCHEMA: VolDictType = {**_child_schema("aula_connect/plan/save", date=cv.date), **PLAN_FIELDS}
PLAN_OVERLAP_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/plan/overlap", date=cv.date),
    probatio.Optional("repeat", default="never"): probatio.In(REPEATS),
    probatio.Optional("repeat_to"): probatio.Any(None, cv.date),
}
PLAN_DELETE_REPEAT_SCHEMA = _child_schema("aula_connect/plan/delete_repeat", plan_id=int, date=cv.date)
PICKUP_ADD_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pickup/add",
    probatio.Required("entry_id"): str,
    probatio.Required("child_ids"): probatio.All([int], probatio.Length(min=1)),
    probatio.Required("name"): str,
}
PICKUP_DELETE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pickup/delete",
    probatio.Required("entry_id"): str,
    probatio.Required("pickup_id"): int,
}
GO_HOME_WITH_SCHEMA = _child_schema("aula_connect/go_home_with")
MEETING_BOOK_SCHEMA = _child_schema("aula_connect/meeting/book", event_id=int, slot_id=int, index=int)
MEETING_MOVE_SCHEMA = _child_schema("aula_connect/meeting/move", event_id=int, slot_id=int, index=int)
MEETING_DECLINE_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/meeting/decline", event_id=int),
    probatio.Optional("slot_id"): probatio.Any(None, int),
    probatio.Optional("index"): probatio.Any(None, int),
}


def plan_change(day: date, fields: dict[str, Any]) -> AulaPresencePlanChange:
    """A day's plan as validated by PLAN_FIELDS."""
    kind = fields.get("exit_type")
    spare = fields.get("spare_time")
    return AulaPresencePlanChange(
        day=day,
        activity_type=None if kind is None else PLAN_TYPES[kind],
        entry_time=fields.get("entry"),
        exit_time=fields.get("exit"),
        exit_with=fields.get("exit_with"),
        self_decider_start=fields.get("self_decider_start"),
        self_decider_end=fields.get("self_decider_end"),
        comment=fields.get("comment"),
        spare_time_activity=None if spare is None else AulaSpareTimeActivity(spare["start"], spare["end"], spare.get("comment")),
        repeat_pattern=AulaRepeatPattern(fields.get("repeat", "never")),
        repeat_to=fields.get("repeat_to"),
    )


def vacation_days(days: list[dict[str, Any]]) -> list[AulaVacationDay]:
    """The days of an answer to a vacation request, as validated by DAY_SCHEMA."""
    return [AulaVacationDay(day["date"], day["is_coming"], day.get("entry_time"), day.get("exit_time")) for day in days]


type Checker = Callable[[HomeAssistant, AulaConfigEntry, dict[str, Any]], Awaitable[Check]]
"""What reads back a change, from the change's own arguments."""


def _children(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> list[AulaChildProfile]:
    return [family_actions.entry_child(hass, entry, child_id) for child_id in msg["child_ids"]]


def _child(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> AulaChildProfile:
    return family_actions.entry_child(hass, entry, msg["child_id"])


async def _sick(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.sick_done(hass, entry, _child(hass, entry, msg), True)


async def _not_sick(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.sick_done(hass, entry, _child(hass, entry, msg), False)


async def _replied(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return await family_actions.reply_check(hass, entry, _child(hass, entry, msg), msg["thread_id"], msg["text"])


async def _replied_all(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return await family_actions.reply_all_check(hass, entry, msg["thread_id"], msg["text"], msg.get("page"))


async def _vacation_added(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.vacation_added(hass, entry, _children(hass, entry, msg), msg["start"], msg["end"])


async def _vacation_deleted(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.vacation_deleted(hass, entry, msg["vacation_id"])


async def _request_answered(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    _child(hass, entry, msg)
    return family_actions.vacation_request_answered(hass, entry, msg["request_id"], vacation_days(msg["days"]))


async def _plan_saved(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.plan_saved(hass, entry, _child(hass, entry, msg), plan_change(msg["date"], msg))


async def _repeat_deleted(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.plan_repeat_deleted(hass, entry, _child(hass, entry, msg), msg["plan_id"], msg["date"])


async def _pickup_added(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.pickup_added(hass, entry, _children(hass, entry, msg), msg["name"])


async def _pickup_deleted(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.pickup_deleted(hass, entry, msg["pickup_id"])


async def _event_answered(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.event_answered(
        hass, entry, msg["event_id"], msg["answer"], msg.get("occurrence"), msg.get("adults"), msg.get("children")
    )


async def _meeting_booked(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.meeting_booked(hass, entry, _child(hass, entry, msg), msg["event_id"], msg["slot_id"], msg["index"])


async def _meeting_declined(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.meeting_declined(hass, entry, _child(hass, entry, msg), msg["event_id"])


async def _thread_read(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.thread_marked(hass, entry, msg["thread_id"], msg.get("page"), True)


async def _thread_unread(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.thread_marked(hass, entry, msg["thread_id"], msg.get("page"), False)


async def _post_seen(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.post_seen(hass, entry, msg["post_id"])


async def _album_opened(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.album_opened(hass, entry, msg["album_id"])


async def _album_seen(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.album_seen(hass, entry, msg["album_id"])


async def _media_seen(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return family_actions.media_seen(hass, entry, msg["media_id"])


async def _cleared(hass: HomeAssistant, entry: AulaConfigEntry, msg: dict[str, Any]) -> Check:
    return overview.cleared(hass, entry, Kind(msg["kind"]) if "kind" in msg else None)


CHECKS: dict[str, tuple[VolDictType, str, Checker]] = {
    "sick/report": (REPORT_SICK_SCHEMA, "sick_reports", _sick),
    "sick/undo": (UNDO_SICK_SCHEMA, "sick_reports", _not_sick),
    "message/reply": (REPLY_SCHEMA, "messages_reply", _replied),
    "thread/reply": (THREAD_REPLY_SCHEMA, "messages_reply", _replied_all),
    "vacation/add": (ADD_VACATION_SCHEMA, "vacations", _vacation_added),
    "vacation/delete": (DELETE_VACATION_SCHEMA, "vacations", _vacation_deleted),
    "vacation_request/answer": (ANSWER_VACATION_REQUEST_SCHEMA, "vacation_requests", _request_answered),
    "plan/save": (PLAN_SAVE_SCHEMA, "presence_plans", _plan_saved),
    "plan/delete_repeat": (PLAN_DELETE_REPEAT_SCHEMA, "presence_plans", _repeat_deleted),
    "pickup/add": (PICKUP_ADD_SCHEMA, "presence_plans", _pickup_added),
    "pickup/delete": (PICKUP_DELETE_SCHEMA, "presence_plans", _pickup_deleted),
    "event/answer": (EVENT_ANSWER_SCHEMA, "event_answers", _event_answered),
    "meeting/book": (MEETING_BOOK_SCHEMA, "event_answers", _meeting_booked),
    "meeting/move": (MEETING_MOVE_SCHEMA, "event_answers", _meeting_booked),
    "meeting/decline": (MEETING_DECLINE_SCHEMA, "event_answers", _meeting_declined),
    "thread/read": (THREAD_READ_SCHEMA, "messages_mark_read", _thread_read),
    "thread/unread": (THREAD_UNREAD_SCHEMA, "messages_mark_read", _thread_unread),
    "post/seen": (POST_SEEN_SCHEMA, "news_seen", _post_seen),
    "album/opened": (ALBUM_OPENED_SCHEMA, "gallery_seen", _album_opened),
    "album/seen": (ALBUM_SEEN_SCHEMA, "gallery_seen", _album_seen),
    "media/shown": (MEDIA_SHOWN_SCHEMA, "gallery_seen", _media_seen),
    "notifications/clear": (CLEAR_NOTIFICATIONS_SCHEMA, "clear_notifications", _cleared),
}
"""Each change sent to Aula, by its command without "aula_connect/": its schema, the right it
takes, and what reads it back."""

CHECK_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/check",
    probatio.Required("change"): probatio.In(sorted(CHECKS)),
    probatio.Optional(str): object,
}


CARD_READS = {"unread": "unread", "news_read": "news", "gallery_read": "gallery", "messages_read": "messages", "contacts": "contacts"}
"""What may be read through an entry, by the cards' names, by the right that lets it; the
children's days, `day`, may always be."""

CARD_CHANGES = {
    "sick_reports": "sick_reports",
    "vacations": "vacations",
    "vacation_requests": "vacation_requests",
    "messages_reply": "messages",
    "messages_mark_read": "read_messages",
    "news_seen": "news_seen",
    "gallery_seen": "gallery_seen",
    "clear_notifications": "clear_notifications",
    "pack_changes": "pack_changes",
    "presence_plans": "presence_plans",
    "event_answers": "event_answers",
}
"""What may be changed through an entry - in Aula, and what is to be packed - by the cards' names,
by the right that lets it."""


@_websocket_command(CHILDREN_SCHEMA)
@callback
def ws_children(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the children of every loaded entry, the user's own logins first: each with its
    picture, the entry's guardian, what the user may read through it and what they may change."""
    registry = er.async_get(hass)
    user = connection.user
    entries = sorted(_loaded_entries(hass), key=lambda entry: not access.is_own(hass, entry, user))
    children = list[dict[str, Any]]()
    for entry in entries:
        coordinator = entry.runtime_data.data_coordinator
        data = coordinator.data
        guardian = data.profiles[0].name if data.profiles else entry.title
        own = access.is_own(hass, entry, user)
        rights = access.rights(hass, entry, user)
        reads = ["day", *(read for right, read in CARD_READS.items() if right in rights)]
        changes = [change for right, change in CARD_CHANGES.items() if right in rights]
        for child in family_actions.enabled_children(hass, entry):
            children.append({
                "entry_id": entry.entry_id,
                "child_id": child.id,
                "first_name": child.first_name,
                "name": child.name,
                "institution_name": child.institution_profile.institution_name,
                "picture_entity": registry.async_get_entity_id("image", DOMAIN, child_unique_id(coordinator, "picture", child)),
                "guardian": guardian,
                "own": own,
                "reads": reads,
                "allowed": changes,
            })
    connection.send_result(msg["id"], {"children": children})


async def _respond(connection: ActiveConnection, msg: dict[str, Any], work: Callable[[], Awaitable[dict[str, Any]]]) -> None:
    """Answer with what `work` gives, or with the error that tells why it could not be done."""
    try:
        result = await work()
    except NotFoundError as err:
        connection.send_error(msg["id"], ERR_NOT_FOUND, str(err))
    except InvalidError as err:
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, str(err))
    except NotSupportedError as err:
        connection.send_error(msg["id"], ERR_NOT_SUPPORTED, str(err))
    except NotAllowedError as err:
        connection.send_error(msg["id"], ERR_NOT_ALLOWED, str(err))
    except SlotTakenError as err:
        connection.send_error(msg["id"], ERR_SLOT_TAKEN, str(err))
    except NotDoneError as err:
        connection.send_error(msg["id"], ERR_NOT_DONE, str(err))
    except UnknownError as err:
        connection.send_error(msg["id"], ERR_UNKNOWN, str(err))
    except AulaError as err:
        connection.send_error(msg["id"], ERR_HOME_ASSISTANT_ERROR, str(err))
    else:
        connection.send_result(msg["id"], result)


def _entry_and_child(hass: HomeAssistant, msg: dict[str, Any]) -> tuple[AulaConfigEntry, AulaChildProfile]:
    entry = family_actions.loaded_entry(hass, msg["entry_id"])
    return entry, family_actions.entry_child(hass, entry, msg["child_id"])


@_websocket_command(CHECK_SCHEMA)
@_async_response
async def ws_check(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Read back whether a change was done, sending nothing: `done`, `not_done`, or `unknown`
    where that cannot be read. The message holds the change's own arguments, and `change`, its
    command without "aula_connect/"; it takes the change's right."""
    schema, right, checker = CHECKS[msg["change"]]
    arguments = {name: value for name, value in msg.items() if name not in ("id", "change")}
    try:
        given: dict[str, Any] = probatio.Schema(schema)({**arguments, "type": f"aula_connect/{msg['change']}"})
    except probatio.Invalid as err:
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, str(err))
        return

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, given["entry_id"])
        access.require(hass, entry, connection.user, right)
        return {"result": await family_actions.read_back_from(lambda: checker(hass, entry, given))}

    await _respond(connection, msg, work)


@_websocket_command(REPORT_SICK_SCHEMA)
@_async_response
async def ws_report_sick(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Report the child sick today, the way Aula offers for it."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "sick_reports")
        return await family_actions.report_sick(hass, entry, child)

    await _respond(connection, msg, work)


@_websocket_command(CHECK_SICK_SCHEMA)
@_async_response
async def ws_check_sick(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell whether the child can be reported sick from here, and where, sending nothing."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "sick_reports")
        return await family_actions.check_sick_report(hass, entry, child)

    await _respond(connection, msg, work)


@_websocket_command(UNDO_SICK_SCHEMA)
@_async_response
async def ws_undo_sick(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Take back today's report that the child is sick."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "sick_reports")
        return await family_actions.undo_sick(hass, entry, child)

    await _respond(connection, msg, work)


@_websocket_command(THREADS_SCHEMA)
@_async_response
async def ws_threads(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the threads about the child, and the one remembered for it; the threads
    `thread_ids` names are found further back than the newest page too."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "messages_reply")
        return await family_actions.threads(hass, entry, child, msg["thread_ids"])

    await _respond(connection, msg, work)


@_websocket_command(REPLY_SCHEMA)
@_async_response
async def ws_reply(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Reply in a thread about the child, and remember the thread for it."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "messages_reply")
        return await family_actions.reply(hass, entry, child, msg["thread_id"], msg["text"])

    await _respond(connection, msg, work)


@_websocket_command(OPENING_HOURS_SCHEMA)
@_async_response
async def ws_opening_hours(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the days the child's institution is closed, and its hours from `start` to `end`."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        return await family_actions.opening_hours(hass, entry, child, msg["start"], msg["end"])

    await _respond(connection, msg, work)


@_websocket_command(VACATIONS_SCHEMA)
@_async_response
async def ws_vacations(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the vacations registered for the child."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        return await family_actions.vacations(hass, entry, child)

    await _respond(connection, msg, work)


@_websocket_command(ADD_VACATION_SCHEMA)
@_async_response
async def ws_add_vacation(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Register a vacation for children of one entry."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "vacations")
        children = [family_actions.entry_child(hass, entry, child_id) for child_id in msg["child_ids"]]
        return await family_actions.add_vacation(hass, entry, children, msg["start"], msg["end"], msg["comment"])

    await _respond(connection, msg, work)


@_websocket_command(PACK_CHANGE_SCHEMA)
@_async_response
async def ws_add_pack_change(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Keep a change to what children of one entry bring, made by the connection's user."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        children = [family_actions.entry_child(hass, entry, child_id).id for child_id in msg["child_ids"]]
        change = entry.runtime_data.packing.async_add(
            children, msg["from"], msg.get("to"), msg["kind"], msg["where"], msg.get("thing"), msg.get("replaces"), connection.user.name
        )
        return {"change": change}

    await _respond(connection, msg, work)


@_websocket_command(DELETE_PACK_CHANGE_SCHEMA)
@_async_response
async def ws_delete_pack_change(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Forget a change to what children of one entry bring."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        entry.runtime_data.packing.async_delete(msg["change_id"])
        return {}

    await _respond(connection, msg, work)


@_websocket_command(PLAN_OVERLAP_SCHEMA)
@_async_response
async def ws_plan_overlap(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the period of the child's plans that a plan repeating from `date` would overwrite."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.plan_overlap(hass, entry, child, msg["date"], AulaRepeatPattern(msg["repeat"]), msg.get("repeat_to"))

    await _respond(connection, msg, work)


@_websocket_command(PLAN_SAVE_SCHEMA)
@_async_response
async def ws_save_plan(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Save the child's plan for a day, and from it on where it repeats."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.save_plan(hass, entry, child, plan_change(msg["date"], msg))

    await _respond(connection, msg, work)


@_websocket_command(PLAN_DELETE_REPEAT_SCHEMA)
@_async_response
async def ws_delete_plan_repeat(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """End the child's repeating plan the day before `date`."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.delete_plan_repeat(hass, entry, child, msg["plan_id"], msg["date"])

    await _respond(connection, msg, work)


@_websocket_command(PICKUP_ADD_SCHEMA)
@_async_response
async def ws_add_pickup(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Save a name as one who may fetch children of one entry."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "presence_plans")
        children = [family_actions.entry_child(hass, entry, child_id) for child_id in msg["child_ids"]]
        return await family_actions.add_pickup(hass, entry, children, msg["name"])

    await _respond(connection, msg, work)


@_websocket_command(PICKUP_DELETE_SCHEMA)
@_async_response
async def ws_delete_pickup(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Delete a name saved as one who may fetch a child of one entry."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.delete_pickup(hass, entry, msg["pickup_id"])

    await _respond(connection, msg, work)


@_websocket_command(GO_HOME_WITH_SCHEMA)
@_async_response
async def ws_go_home_with(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the children the child may go home with."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.go_home_with(hass, entry, child)

    await _respond(connection, msg, work)


@_websocket_command(EVENT_ANSWER_SCHEMA)
@_async_response
async def ws_answer_event(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer the guardian's invitation to an event, for one occurrence or the whole of it."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "event_answers")
        return await family_actions.answer_event(
            hass, entry, msg["event_id"], msg["answer"], msg.get("occurrence"), msg.get("adults"), msg.get("children")
        )

    await _respond(connection, msg, work)


@_websocket_command(MEETING_BOOK_SCHEMA)
@_async_response
async def ws_book_meeting_time(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Book a meeting's time for the child."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "event_answers")
        return await family_actions.book_meeting_time(hass, entry, child, msg["event_id"], msg["slot_id"], msg["index"])

    await _respond(connection, msg, work)


@_websocket_command(MEETING_MOVE_SCHEMA)
@_async_response
async def ws_move_meeting_time(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Move the child's time booked in a meeting to another."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "event_answers")
        return await family_actions.move_meeting_time(hass, entry, child, msg["event_id"], msg["slot_id"], msg["index"])

    await _respond(connection, msg, work)


@_websocket_command(MEETING_DECLINE_SCHEMA)
@_async_response
async def ws_decline_meeting(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Decline a meeting for the child, for all its guardians."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "event_answers")
        return await family_actions.decline_meeting(hass, entry, child, msg["event_id"], msg.get("slot_id"), msg.get("index"))

    await _respond(connection, msg, work)


@_websocket_command(POST_SEEN_SCHEMA)
@_async_response
async def ws_post_seen(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula a post of an entry's news feed has been seen."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "news_seen")
        return await family_actions.mark_post_seen(hass, entry, msg["post_id"])

    await _respond(connection, msg, work)


@_websocket_command(ALBUM_SCHEMA)
@_async_response
async def ws_album(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with an album of the entry's gallery and its pictures and videos from `index` on."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_read")
        unread = access.sees_unread(hass, entry, connection.user)
        return await family_actions.album(hass, entry, msg["album_id"], msg["index"], unread)

    await _respond(connection, msg, work)


@_websocket_command(ALBUM_OPENED_SCHEMA)
@_async_response
async def ws_album_opened(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula an album of the entry's gallery has been opened, as opening it in Aula does."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_seen")
        return await family_actions.mark_album_opened(hass, entry, msg["album_id"])

    await _respond(connection, msg, work)


@_websocket_command(MEDIA_SHOWN_SCHEMA)
@_async_response
async def ws_media_shown(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula a picture or video of the entry's gallery has been shown, as showing it in Aula does."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_seen")
        return await family_actions.mark_media_shown(hass, entry, msg["media_id"])

    await _respond(connection, msg, work)


@_websocket_command(NOTIFICATION_ITEMS_SCHEMA)
@_async_response
async def ws_notification_items(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the items of a kind Aula's notifications leave unread to the entry's guardian,
    one by one, each as far as the user may see it."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "unread")
        return await overview.items(hass, entry, Kind(msg["kind"]), access.rights(hass, entry, connection.user))

    await _respond(connection, msg, work)


@_websocket_command(CLEAR_NOTIFICATIONS_SCHEMA)
@_async_response
async def ws_clear_notifications(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Clear the guardian's notifications of the part of Aula a kind is in, or of every part."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "clear_notifications")
        return await overview.clear(hass, entry, Kind(msg["kind"]) if "kind" in msg else None)

    await _respond(connection, msg, work)


@_websocket_command(ALBUM_SEEN_SCHEMA)
@_async_response
async def ws_album_seen(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula an album of the entry's gallery and its unseen pictures have been seen."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_seen")
        return await family_actions.mark_album_seen(hass, entry, msg["album_id"])

    await _respond(connection, msg, work)


@_websocket_command(THREAD_SCHEMA)
@_async_response
async def ws_thread(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with a thread's newest messages."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_read")
        unread = access.sees_unread(hass, entry, connection.user)
        return await family_actions.thread_messages(hass, entry, msg["thread_id"], unread, msg.get("page"))

    await _respond(connection, msg, work)


@_websocket_command(THREAD_PAGE_SCHEMA)
@_async_response
async def ws_thread_page(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with a page of the entry's threads further back than the newest, and whether more follow."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_read")
        unread = access.sees_unread(hass, entry, connection.user)
        return await family_actions.thread_page(hass, entry, msg["page"], unread)

    await _respond(connection, msg, work)


@_websocket_command(THREAD_READ_SCHEMA)
@_async_response
async def ws_thread_read(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula a thread has been read to its newest message."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_mark_read")
        return await family_actions.mark_thread_read(hass, entry, msg["thread_id"], msg.get("page"))

    await _respond(connection, msg, work)


@_websocket_command(THREAD_UNREAD_SCHEMA)
@_async_response
async def ws_thread_unread(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula a thread has not been read."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_mark_read")
        return await family_actions.mark_thread_unread(hass, entry, msg["thread_id"], msg.get("page"))

    await _respond(connection, msg, work)


@_websocket_command(THREAD_REPLY_SCHEMA)
@_async_response
async def ws_thread_reply(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Reply to everyone in a thread of the entry's messages, and mark it read to the reply."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_reply")
        return await family_actions.reply_all(hass, entry, msg["thread_id"], msg["text"], msg.get("page"))

    await _respond(connection, msg, work)


@_websocket_command(REFRESH_SCHEMA)
@_async_response
async def ws_refresh(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Read again now what the entry keeps of `kind`, as a user asked."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, family_actions.REFRESHED[msg["kind"]])
        await family_actions.refresh(hass, entry, msg["kind"])
        return {}

    await _respond(connection, msg, work)


class _EntrySubscription:
    """Sends what `payload` makes of an entry's data at once and each time it changes, until the
    entry is no longer loaded; then it sends `{"ended": true}` once and stops."""

    def __init__(
        self, hass: HomeAssistant, connection: ActiveConnection, msg_id: int, entry: AulaConfigEntry, payload: Callable[[], dict[str, Any]]
    ) -> None:
        self._connection = connection
        self._msg_id = msg_id
        self._entry_id = entry.entry_id
        self._payload = payload
        self._sent: dict[str, Any] | None = None
        self._answered = False
        self.ended = False
        self._stops = [async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entry_changed)]

    @callback
    def async_answer(self) -> None:
        """Answer the subscription, and send the payload as it is now."""
        self._answered = True
        self._connection.send_result(self._msg_id)
        self.async_send()

    @callback
    def async_follow(self, stop: Callable[[], None]) -> None:
        """Call `stop` once the subscription stops, or now where it has stopped."""
        if self.ended:
            stop()
        else:
            self._stops.append(stop)

    @callback
    def async_send(self) -> None:
        """Send the payload as it is now, where it differs from what was sent last."""
        payload = self._payload()
        if payload != self._sent and self._answered and not self.ended:
            self._sent = payload
            self._connection.send_message(event_message(self._msg_id, payload))

    @callback
    def async_unsubscribe(self) -> None:
        """Stop sending; nothing more once stopped."""
        if self.ended:
            return
        self.ended = True
        for stop in self._stops:
            stop()

    @callback
    def _async_entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        # An entry is unloaded before it is removed or reloaded.
        if entry.entry_id == self._entry_id and entry.state is not ConfigEntryState.LOADED and not self.ended:
            # Before it is answered, the answer says that the entry is gone.
            if self._answered:
                self._connection.send_message(event_message(self._msg_id, {"ended": True}))
            self.async_unsubscribe()


async def _async_subscribe(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    right: str,
    payload: Callable[[AulaConfigEntry, bool], dict[str, Any]],
    coordinator: Callable[[AulaConfigEntry], ShownCoordinator[Any]] | None = None,
    part: str | None = None,
    reads: tuple[str, ...] = (),
) -> None:
    """Subscribe the connection to what `payload` makes of an entry's data, as a user with or without
    the right to see what is unread is shown it, where they have `right`.

    Where the data comes from a `coordinator` of what is read only while shown, it is read first
    where it is not fresh; a `part` of the data coordinator's is counted as shown. Where it comes
    from the data coordinator's parts `reads`, those never read are read first, together. Any of
    them that cannot be read is an error.
    """
    try:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, right)
    except NotFoundError as err:
        connection.send_error(msg["id"], ERR_NOT_FOUND, str(err))
        return
    except NotAllowedError as err:
        connection.send_error(msg["id"], ERR_NOT_ALLOWED, str(err))
        return
    unread = access.sees_unread(hass, entry, connection.user)
    subscription = _EntrySubscription(hass, connection, msg["id"], entry, lambda: payload(entry, unread))
    # Before the first read, so that a connection closed meanwhile stops it.
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    data_coordinator = entry.runtime_data.data_coordinator
    if coordinator is not None:
        try:
            subscription.async_follow(await coordinator(entry).async_show(subscription.async_send))
        except UpdateFailed as err:
            subscription.async_unsubscribe()
            if connection.subscriptions.pop(msg["id"], None) is not None:
                connection.send_error(msg["id"], ERR_HOME_ASSISTANT_ERROR, str(err))
            return
    if missing := [read for read in reads if not data_coordinator.has_read(read)]:
        await data_coordinator.async_read(*missing)
        if not all(data_coordinator.has_read(read) for read in missing):
            subscription.async_unsubscribe()
            if connection.subscriptions.pop(msg["id"], None) is not None:
                connection.send_error(msg["id"], ERR_HOME_ASSISTANT_ERROR, "Aula could not be read")
            return
    if subscription.ended:
        # A closed connection has forgotten its subscriptions; one still open is told.
        if connection.subscriptions.pop(msg["id"], None) is not None:
            connection.send_error(msg["id"], ERR_NOT_FOUND, "The Aula Connect entry is not loaded")
        return
    if part is not None:
        subscription.async_follow(data_coordinator.async_show(part))
    # What is unread follows the notifications, which the data coordinator reads.
    subscription.async_follow(data_coordinator.async_add_listener(subscription.async_send))
    subscription.async_answer()


@_websocket_command(POSTS_SCHEMA)
@_async_response
async def ws_subscribe_posts(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the newest posts of the entry's news feed, and again when they, or what of them is
    unread, change."""
    await _async_subscribe(hass, connection, msg, "news_read", family_actions.posts, lambda entry: entry.runtime_data.posts_coordinator)


@_websocket_command(ALBUMS_SCHEMA)
@_async_response
async def ws_subscribe_albums(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the newest albums of the entry's gallery, and again when they, or what of them is
    unseen, change."""
    await _async_subscribe(hass, connection, msg, "gallery_read", family_actions.albums, lambda entry: entry.runtime_data.albums_coordinator)


@_websocket_command(CONTACT_GROUPS_SCHEMA)
@_async_response
async def ws_subscribe_contact_groups(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the groups the entry's children are in, for their contact lists, and again when they change."""
    await _async_subscribe(
        hass,
        connection,
        msg,
        "contacts",
        lambda entry, _: family_actions.contact_groups(entry),
        lambda entry: entry.runtime_data.contacts_coordinator,
    )


@_websocket_command(MESSAGES_SCHEMA)
@_async_response
async def ws_subscribe_messages(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the newest threads of the entry's messages, and again when they change."""
    await _async_subscribe(hass, connection, msg, "messages_read", family_actions.message_threads, part=MESSAGE_THREADS, reads=(MESSAGE_THREADS,))


@_websocket_command(UNREAD_SCHEMA)
@_async_response
async def ws_subscribe_unread(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send what Aula's notifications leave unread to the entry's guardian, by kind, and again when it changes."""
    await _async_subscribe(
        hass, connection, msg, "unread", lambda entry, _: family_actions.unread_items(entry), reads=(NOTIFICATIONS, MESSAGE_THREADS)
    )


@_websocket_command(CONTACTS_SCHEMA)
@_async_response
async def ws_contacts(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the guardians of a group's contact list."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "contacts")
        return await family_actions.contacts(hass, entry, msg["group_id"])

    await _respond(connection, msg, work)


@_websocket_command(DELETE_VACATION_SCHEMA)
@_async_response
async def ws_delete_vacation(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Delete a vacation of one of an entry's children."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "vacations")
        return await family_actions.delete_vacation(hass, entry, msg["vacation_id"])

    await _respond(connection, msg, work)


@_websocket_command(VACATION_REQUESTS_SCHEMA)
@_async_response
async def ws_vacation_requests(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the child's vacation requests, day by day."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        return await family_actions.vacation_requests(hass, entry, child)

    await _respond(connection, msg, work)


@_websocket_command(ANSWER_VACATION_REQUEST_SCHEMA)
@_async_response
async def ws_answer_vacation_request(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer one of the child's vacation requests, day by day."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "vacation_requests")
        return await family_actions.answer_vacation_request(hass, entry, child, msg["request_id"], vacation_days(msg["days"]), msg["comment"])

    await _respond(connection, msg, work)


@_websocket_command(TODAY_SCHEMA)
@callback
def ws_subscribe_today(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the child's day today, and again each time the entry's data is read anew."""
    try:
        entry, child = _entry_and_child(hass, msg)
    except FamilyActionError:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "No such child")
        return
    subscription = _TodaySubscription(hass, connection, msg["id"], entry, child)
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    connection.send_result(msg["id"])
    subscription.async_send()


@_websocket_command(WEEK_SCHEMA)
@callback
def ws_subscribe_week(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the child's days from `start` to the day before `end`, and again when Aula is read anew for the child."""
    start: date = msg["start"]
    end: date = msg["end"]
    if not start < end <= start + timedelta(days=MAX_DAYS):
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, f"end must be after start, by at most {MAX_DAYS} days")
        return
    entry = next((entry for entry in _loaded_entries(hass) if entry.entry_id == msg["entry_id"]), None)
    child = None if entry is None else next((child for child in family_actions.enabled_children(hass, entry) if child.id == msg["child_id"]), None)
    if entry is None or child is None:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "No such child")
        return

    subscription = _WeekSubscription(hass, connection, msg["id"], entry, child, (start, end))
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    connection.send_result(msg["id"])
    subscription.async_send()


@_websocket_command(PLANS_SCHEMA)
@_async_response
async def ws_subscribe_plans(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the child's weekdays from `start` to the day before `end`, each with its plan, and who
    may fetch it, and again when they change; what is older than a quarter of an hour is read first."""
    start: date = msg["start"]
    end: date = msg["end"]
    if not start < end <= start + timedelta(days=MAX_DAYS):
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, f"end must be after start, by at most {MAX_DAYS} days")
        return
    try:
        entry, child = _entry_and_child(hass, msg)
    except FamilyActionError:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "No such child")
        return
    weeks = weeks_of(start, end)
    store = entry.runtime_data.plans
    subscription = _PlansSubscription(hass, connection, msg["id"], entry, child, (start, end))
    # Before the first read, so that a connection closed meanwhile stops it.
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    subscription.async_follow(store.async_show(child.id, weeks, subscription.async_send))
    try:
        await store.async_fresh(child, weeks)
    except UpdateFailed as err:
        subscription.async_unsubscribe()
        if connection.subscriptions.pop(msg["id"], None) is not None:
            connection.send_error(msg["id"], ERR_HOME_ASSISTANT_ERROR, str(err))
        return
    if subscription.ended:
        # A closed connection has forgotten its subscriptions; one still open is told.
        if connection.subscriptions.pop(msg["id"], None) is not None:
            connection.send_error(msg["id"], ERR_NOT_FOUND, "No such child")
        return
    subscription.async_answer()


@_websocket_command(EVENT_SCHEMA)
@_async_response
async def ws_event(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with what Aula tells of one event alone, as it concerns the guardian, the entry's
    children it invites, and the child asked for, where one is."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        child = family_actions.entry_child(hass, entry, msg["child_id"]) if "child_id" in msg else None
        return await family_actions.event(hass, entry, msg["event_id"], child, msg.get("occurrence"))

    await _respond(connection, msg, work)


@callback
def _disabled_by_changed(data: dr.EventDeviceRegistryUpdatedData) -> bool:
    return data["action"] == "update" and "disabled_by" in data["changes"]


class _ChildSubscription(ABC):
    """Sends what concerns a child to a connection where it differs from what was sent last, until
    the entry is no longer loaded or the child's device is disabled; then it sends
    `{"ended": true}` once and stops. Nothing is sent while the child is gone from the entry.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        connection: ActiveConnection,
        msg_id: int,
        entry: AulaConfigEntry,
        child: AulaChildProfile,
    ) -> None:
        self._hass = hass
        self._connection = connection
        self._msg_id = msg_id
        self._entry = entry
        self._child = child
        self._task: asyncio.Task[None] | None = None
        self._ended = False
        self._sent: dict[str, Any] | None = None
        self._remove_listeners = [
            entry.runtime_data.data_coordinator.async_add_listener(self._async_children_updated),
            async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entry_changed),
            # Home Assistant reloads an entry when a device is enabled, never when one is disabled.
            hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._async_device_updated, event_filter=_disabled_by_changed),
        ]

    @callback
    def _async_device_updated(self, event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        device = dr.async_get(self._hass).async_get(event.data["device_id"])
        if device is not None and device.disabled and child_identifier(self._entry.entry_id, self._child) in device.identifiers:
            self._async_end()

    @callback
    def async_send(self) -> None:
        """Send what concerns the child now, in place of a sending still under way."""
        if self._task is not None:
            self._task.cancel()
        self._task = self._hass.async_create_task(self._send())

    @callback
    def async_unsubscribe(self) -> None:
        """Stop sending; nothing more once stopped."""
        if self._ended:
            return
        self._ended = True
        for remove in self._remove_listeners:
            remove()
        if self._task is not None:
            self._task.cancel()

    @callback
    def _async_end(self) -> None:
        """Say that the subscription has ended, and stop sending."""
        if not self._ended:
            self._connection.send_message(event_message(self._msg_id, {"ended": True}))
            self.async_unsubscribe()

    @callback
    def _async_entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        # An entry is unloaded before it is removed or reloaded.
        if entry.entry_id == self._entry.entry_id and entry.state is not ConfigEntryState.LOADED:
            self._async_end()

    @callback
    def _async_children_updated(self) -> None:
        self._async_data_updated()

    @callback
    def _async_data_updated(self) -> None:
        """Take in a read of the entry's data coordinator."""

    async def _send(self) -> None:
        if all(child.id != self._child.id for child in self._entry.runtime_data.data_coordinator.data.children):
            return
        payload = await self._payload()
        if payload != self._sent:
            self._sent = payload
            self._connection.send_message(event_message(self._msg_id, payload))

    @abstractmethod
    async def _payload(self) -> dict[str, Any]:
        """What is sent of the child."""


class _TodaySubscription(_ChildSubscription):
    """Sends a child's day today each time the entry's data is read anew; while sent, the vacation
    requests are read again once a quarter of an hour old."""

    def __init__(
        self, hass: HomeAssistant, connection: ActiveConnection, msg_id: int, entry: AulaConfigEntry, child: AulaChildProfile
    ) -> None:
        super().__init__(hass, connection, msg_id, entry, child)
        self._remove_listeners.append(entry.runtime_data.data_coordinator.async_show(VACATION_REQUESTS))

    @callback
    def _async_data_updated(self) -> None:
        if self._entry.runtime_data.data_coordinator.last_update_success:
            self.async_send()

    async def _payload(self) -> dict[str, Any]:
        return family_actions.today(self._entry, self._child)


class _WeekSubscription(_ChildSubscription):
    """Sends a child's days each time Aula is read anew for the child, and what the child brings
    each time the standard or a change of it changes, from the days as last read."""

    def __init__(
        self,
        hass: HomeAssistant,
        connection: ActiveConnection,
        msg_id: int,
        entry: AulaConfigEntry,
        child: AulaChildProfile,
        days: Days,
    ) -> None:
        super().__init__(hass, connection, msg_id, entry, child)
        self._days = days
        self._read: dict[str, Any] | None = None
        self._remove_listeners.append(entry.runtime_data.calendar_coordinator.async_add_listener(self._async_updated))
        self._remove_listeners.append(entry.runtime_data.packing.async_listen(self.async_send))

    async def _payload(self) -> dict[str, Any]:
        if self._read is None:
            self._read = await async_child_days(self._entry, self._child, self._days)
        packing = self._entry.runtime_data.packing
        return {**self._read, **packing.days(self._child.id, *self._days, self._read["lessons"])}

    @callback
    def _async_updated(self) -> None:
        coordinator = self._entry.runtime_data.calendar_coordinator
        data = coordinator.data
        # The coordinator tells its listeners every poll, though it reads each kind only when it is due.
        if coordinator.last_update_success and (
            self._child.institution_profile.id in data.updated_events_for_listener_keys
            or self._child.id in data.updated_weekly_plans_for_listener_keys
            or self._child.id in data.updated_birthdays_for_listener_keys
        ):
            self._read = None
            self.async_send()


class _PlansSubscription(_ChildSubscription):
    """Sends a child's planned coming and going each time what is kept of it, or the child's
    profile, changes; nothing before it is answered."""

    def __init__(
        self,
        hass: HomeAssistant,
        connection: ActiveConnection,
        msg_id: int,
        entry: AulaConfigEntry,
        child: AulaChildProfile,
        days: Days,
    ) -> None:
        super().__init__(hass, connection, msg_id, entry, child)
        self._days = days
        self._answered = False

    @property
    def ended(self) -> bool:
        """Whether the subscription has stopped."""
        return self._ended

    @callback
    def async_follow(self, stop: Callable[[], None]) -> None:
        """Call `stop` once the subscription stops."""
        self._remove_listeners.append(stop)

    @callback
    def async_answer(self) -> None:
        """Answer the subscription, and send what concerns the child now."""
        self._answered = True
        self._connection.send_result(self._msg_id)
        self.async_send()

    @callback
    def async_send(self) -> None:
        if self._answered:
            super().async_send()

    @callback
    def _async_end(self) -> None:
        # Before it is answered, the answer says that the child is gone.
        if self._answered:
            super()._async_end()
        else:
            self.async_unsubscribe()

    @callback
    def _async_data_updated(self) -> None:
        if self._entry.runtime_data.data_coordinator.last_update_success:
            self.async_send()

    async def _payload(self) -> dict[str, Any]:
        # Custody is the child's profile's, read anew with the entry's data.
        children = self._entry.runtime_data.data_coordinator.data.children
        child = next((found for found in children if found.id == self._child.id), self._child)
        return self._entry.runtime_data.plans.answer(child, *self._days)


def _midnight(day: date) -> datetime:
    return dt_util.start_of_local_day(day)


def _split(days: Days, read: Days | None) -> tuple[Days | None, list[Days]]:
    """The part of `days` within `read`, and the parts of `days` outside it."""
    start, end = days
    if read is None or read[1] <= start or end <= read[0]:
        return None, [days]
    inside = (max(start, read[0]), min(end, read[1]))
    outside = [part for part in ((start, inside[0]), (inside[1], end)) if part[0] < part[1]]
    return inside, outside


async def _sources[T](
    days: Days,
    read: Days | None,
    cached: Callable[[], list[T]],
    read_period: Callable[[datetime, datetime], Awaitable[list[T]]],
) -> list[tuple[Days, list[T]]]:
    """What the coordinator holds for the part of `days` it read, and what Aula says now for the rest, by part."""
    inside, outside = _split(days, read)
    sources = list[tuple[Days, list[T]]]()
    if inside is not None:
        sources.append((inside, cached()))
    for part in outside:
        try:
            items = await read_period(_midnight(part[0]), _midnight(part[1]))
        except ConfigEntryAuthFailed:
            # Logging in again is asked for already; the card shows what there is meanwhile.
            items = list[T]()
        sources.append((part, items))
    return sources


def _overlaps(start: datetime, end: datetime, days: Days) -> bool:
    first, after = _midnight(days[0]), _midnight(days[1])
    return start < after and (end > first or start >= first)


async def async_child_lessons(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]]:
    """The child's lessons from the first day to the day before the last, as the days have them."""
    lessons, _ = await _async_events(entry, child, days)
    return lessons


async def async_child_days(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> dict[str, Any]:
    """The child's lessons, other events, weekly plan tasks and birthdays from the first day to the day before the last.

    A part Aula cannot be read for is left out.
    """
    lessons, events = await _async_events(entry, child, days)
    tasks: list[dict[str, Any]] = []
    birthdays: list[dict[str, Any]] = []
    # The weekly plan widget brings the birthday calendar too.
    week_plan = entry.runtime_data.data_coordinator.weekly_plans_supported()
    if week_plan:
        tasks = await _async_tasks(entry, child, days)
        birthdays = await _async_birthdays(entry, child, days)
    return {
        "start": days[0].isoformat(),
        "end": days[1].isoformat(),
        "week_plan": week_plan,
        "lessons": lessons,
        "events": events,
        "tasks": tasks,
        "birthdays": birthdays,
    }


def _times(child: AulaChildProfile, event: AulaCalendarEvent) -> tuple[datetime, datetime, bool]:
    """When the event is for the child, and whether that is a booked time slot."""
    booked = booked_time_slot(child.institution_profile, event) if is_meeting(event) else None
    if booked is None:
        return event.start_datetime, event.end_datetime, False
    return booked.start_datetime, booked.end_datetime, True


async def _async_events(
    entry: AulaConfigEntry, child: AulaChildProfile, days: Days
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    coordinator = entry.runtime_data.calendar_coordinator
    institution = child.institution_profile
    sources = await _sources(
        days,
        coordinator.events_read_for(institution),
        lambda: coordinator.get_events(institution),
        lambda start, end: coordinator.get_events_for_interval([institution], start, end),
    )
    lessons = list[tuple[datetime, datetime, dict[str, Any]]]()
    events = list[tuple[datetime, datetime, dict[str, Any]]]()
    seen = set[tuple[int, datetime]]()
    for part, items in sources:
        for event in items:
            # A repeating event is listed once for each occurrence, with the event's id.
            key = (event.id, event.start_datetime)
            if key in seen or not shown_for(child, institution, event):
                continue
            start, end, booked = _times(child, event)
            if not _overlaps(start, end, part):
                continue
            seen.add(key)
            location = event.primary_resource.name if event.primary_resource is not None else None
            if event.type == AulaCalendarEventType.LESSON:
                lesson = event.lesson
                lessons.append((start, end, {
                    "id": str(event.id),
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "title": event.title,
                    "teachers": [p.teacher_name for p in lesson.participants if p.teacher_name] if lesson else [],
                    "location": location,
                    "status": lesson.lesson_status if lesson else None,
                }))
            else:
                if booked and location is None:
                    location = institution.institution_name
                first, after = all_day_dates(start, end) if event.all_day else (start, end)
                events.append((start, end, {
                    "id": str(event.id),
                    "start": first.isoformat(),
                    "end": after.isoformat(),
                    "all_day": event.all_day,
                    "title": event.title,
                    "type": event.type,
                    "location": location,
                    "occurrence": dt_util.as_local(event.start_datetime).date().isoformat() if event.repeating else None,
                }))
    return (
        [item for _, _, item in sorted(lessons, key=lambda item: (item[0], item[1]))],
        [item for _, _, item in sorted(events, key=lambda item: (item[0], item[1]))],
    )


async def _async_tasks(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]]:
    coordinator = entry.runtime_data.calendar_coordinator
    sources = await _sources(
        days,
        coordinator.weekly_plans_read_for(child),
        lambda: coordinator.get_weekly_plans(child),
        lambda start, end: coordinator.get_weekly_plans_for_interval([child], start, end),
    )
    tasks = list[tuple[date, dict[str, Any]]]()
    for (first, after), plans in sources:
        for plan in plans:
            for daily in plan.daily_plans:
                if not first <= daily.date < after:
                    continue
                for task in daily.tasks:
                    tasks.append((daily.date, {
                        "id": str(task.id),
                        "date": daily.date.isoformat(),
                        "type": task.type,
                        "title": task.title,
                        "content": task.content,
                        "subject": task.pill,
                        "group": task.group,
                        "author": task.author,
                    }))
    return [item for _, item in sorted(tasks, key=lambda item: item[0])]


async def _async_birthdays(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]]:
    coordinator = entry.runtime_data.calendar_coordinator
    sources = await _sources(
        days,
        coordinator.birthdays_read_for(child),
        lambda: coordinator.get_birthdays(child),
        lambda start, end: coordinator.get_birthdays_for_interval([child], start, end),
    )
    birthdays = list[tuple[date, str]]()
    for (first, after), items in sources:
        for birthday in items:
            for year in range(first.year, after.year + 1):
                day = celebrated_on(birthday, year)
                if first <= day < after:
                    birthdays.append((day, birthday.full_name))
    return [{"date": day.isoformat(), "name": name} for day, name in sorted(birthdays)]
