"""The websocket API of the entries' children: their days - lessons, events, weekly plan tasks and
birthdays - and what Aula tells of one event alone; their day today; the news, the albums, the
threads, the contact lists and what is unread, each sent at once and again when it changes; the
threads further back, a page at a time; the unread items of one kind, one by one; and what a
guardian does in Aula for them, each on the user's explicit action: report sick, register a
vacation, answer a vacation request, plan when a child comes and goes and who fetches it, answer
an invitation and book a meeting's time, reply in a thread, mark what is unread seen or read, and
clear notifications; the ticks of what is important done and of the things packed, kept at home
alone; and the children's planned coming and going, sent at once and again when it changes."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, cast

import probatio
from aula_connect.api.aula_proxy_client import (
    MESSAGE_MAX_LENGTH,
    PICKUP_NAME_MAX_LENGTH,
    PICKUP_NAME_MIN_LENGTH,
    PLAN_COMMENT_MAX_LENGTH,
    VACATION_COMMENT_MAX_LENGTH,
)
from aula_connect.api.models.constants import AulaCalendarEventType
from aula_connect.api.models.module import (
    AulaCalendarEvent,
    AulaChildProfile,
    AulaPresencePlanChange,
    AulaSpareTimeActivity,
    AulaVacationDay,
    EVENT_ANSWERS,
    PARTICIPANTS_MAX,
)
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import WebSocketCommandHandler
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry, ConfigEntryChange, ConfigEntryState
from homeassistant.auth.models import User
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.typing import VolDictType
from homeassistant.loader import async_get_integration
from homeassistant.helpers.update_coordinator import UpdateFailed

from . import access, clash, family_actions, listing, pictures
from .aula_data import AulaConfigEntry, AulaRuntimeData
from .aula_calendar_coordinator import AulaCalendarCoordinatorData
from .aula_data_coordinator import MESSAGE_THREADS, NOTIFICATIONS, VACATION_REQUESTS, AulaDataCoordinator
from .subscribed_coordinators import SubscribedCoordinator
from .calendar import booked_time_slot, celebrated_on, is_meeting, shown_for
from .const import API, API_REVISION, DEPRECATED, DOMAIN, INSTITUTION_ZONE, institution_midnight
from .day_facts import child_days, child_facts, plans_answer
from .devices import child_identifier
from .enums import CALENDAR_EVENT_TYPE, REPEAT, TASK_TYPE, lesson_held, lesson_status, mapped
from .entity import child_unique_id
from .family_actions import (
    MAX_HOURS_DAYS,
    FamilyActionError,
    InvalidError,
    NotFoundError,
    Prepared,
    Sending,
    all_day_dates,
)
from .notifications import Kind
from .family import FamilyMemory
from .packing import CHANGE_KINDS, MAX_PACK_CHANGES, WHERE_KINDS, subject_key, thing_key
from .child_day import YEARS_AHEAD, CalendarRead, is_support, one_year_after
from .presence_plans import PLAN_DAYS, PLAN_TYPES, weeks_of
from .unsettled import OUTCOMES_KEPT, declared, unsettled_of
from . import unread_items

MAX_DAYS = 21
"""The most days one subscription covers."""

MAX_CHILDREN = 20
"""The most children one command names."""

MAX_THREADS = 10
"""The most threads further back one command asks to be found."""

MAX_ANSWERED_DAYS = 62
"""The most days one answer to a vacation request answers."""

VACATION_REQUEST_COMMENT_MAX_LENGTH = 1000
"""The longest comment of an answer to a vacation request: Aula tells none, so a generous one."""

EXIT_WITH_MAX_LENGTH = 200
"""The longest name a child goes home with: Aula tells none, so a generous one."""

PACK_TEXT_MAX_LENGTH = 200
"""The longest name of a thing brought, or of the subject a change of it is for, kept at home alone."""

ICON_MAX_LENGTH = 100
"""The longest name of a thing's icon, kept at home alone."""

ID_MAX_LENGTH = 64
"""The longest id a request gives as a text: a config entry's, a change's, a task's."""

REQUEST_KEY_MAX_LENGTH = 64
"""The longest key a client gives a change by."""

LIMITS: Mapping[str, int] = {
    "week_days": MAX_DAYS,
    "plan_days": PLAN_DAYS,
    "opening_hours_days": MAX_HOURS_DAYS,
    "child_ids": MAX_CHILDREN,
    "thread_ids": MAX_THREADS,
    "vacation_request_days": MAX_ANSWERED_DAYS,
    "pack_changes": MAX_PACK_CHANGES,
    "comment": VACATION_COMMENT_MAX_LENGTH,
    "pickup_name_min": PICKUP_NAME_MIN_LENGTH,
    "pickup_name_max": PICKUP_NAME_MAX_LENGTH,
    "reply_text": MESSAGE_MAX_LENGTH,
    "participants": PARTICIPANTS_MAX,
    "request_key": REQUEST_KEY_MAX_LENGTH,
    "vacation_request_comment": VACATION_REQUEST_COMMENT_MAX_LENGTH,
    "exit_with": EXIT_WITH_MAX_LENGTH,
    "pack_text": PACK_TEXT_MAX_LENGTH,
    "icon": ICON_MAX_LENGTH,
    "vacation_years": YEARS_AHEAD,
    "request_kept_seconds": int(OUTCOMES_KEPT.total_seconds()),
    "text_id": ID_MAX_LENGTH,
    "day_days": MAX_DAYS,
    "plan_ahead_years": YEARS_AHEAD,
}
"""The limits a request is held to, by the names the API gives them."""


def not_boolean[T](value: T) -> T:
    """`value`, where it is no boolean, which an integer's check takes for one.

    Raises:
        probatio.Invalid: It is true or false.
    """
    if isinstance(value, bool):
        raise probatio.Invalid("expected an integer, not a boolean")
    return value


def number[T](value: T) -> T:
    """`value`, where it is an integer or a float, never a boolean.

    Raises:
        probatio.Invalid: It is not.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise probatio.Invalid("expected a number")
    return value


AULA_ID = probatio.All(int, not_boolean, probatio.Range(min=1))
"""An id of Aula's: an integer, at least 1, never a boolean."""

CHILD_IDS = probatio.All([AULA_ID], probatio.Length(min=1, max=MAX_CHILDREN))
"""The children one change applies to, by Aula's ids."""

VACATION_COMMENT = probatio.All(str, probatio.Length(max=VACATION_COMMENT_MAX_LENGTH))
"""A vacation's comment, no longer than Aula takes."""

VACATION_REQUEST_COMMENT = probatio.All(str, probatio.Length(max=VACATION_REQUEST_COMMENT_MAX_LENGTH))
"""The comment of an answer to a vacation request."""

PACK_TEXT = probatio.All(str, probatio.Length(max=PACK_TEXT_MAX_LENGTH))
"""A thing brought, or the subject a change of it is for."""

EXIT_WITH = probatio.All(str, probatio.Length(max=EXIT_WITH_MAX_LENGTH))
"""The name a child goes home with."""

THING = probatio.All(str, probatio.Length(min=1, max=PACK_TEXT_MAX_LENGTH))
"""A thing brought, by its name."""

ICON = probatio.All(str, probatio.Match(r"^mdi:"), probatio.Length(max=ICON_MAX_LENGTH))
"""A thing's icon, one of Material Design Icons by its name."""

TEXT_ID = probatio.All(str, probatio.Length(max=ID_MAX_LENGTH))
"""An id a request gives as a text."""

PLAN_COMMENT = probatio.All(str, probatio.Length(max=PLAN_COMMENT_MAX_LENGTH))
"""A day's plan's comment, or its spare time activity's, no longer than Aula takes."""

PICKUP_NAME = probatio.All(str, probatio.Strip, probatio.Length(min=PICKUP_NAME_MIN_LENGTH, max=PICKUP_NAME_MAX_LENGTH))
"""A name who may fetch a child, as long as Aula takes it without the spaces around it."""

REPLY_TEXT = probatio.All(str, probatio.Strip, probatio.Length(min=1, max=MESSAGE_MAX_LENGTH))
"""A reply's text, bounded coarsely: the library counts it as Aula does, once escaped."""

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

_async_response: Callable[
    [Callable[[HomeAssistant, ActiveConnection, dict[str, Any]], Awaitable[None]]], WebSocketCommandHandler
] = getattr(websocket_api, "async_response")


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the API's commands."""
    _async_register_command(hass, ws_info)
    _async_register_command(hass, ws_children)
    _async_register_command(hass, ws_subscribe_week)
    _async_register_command(hass, ws_event)
    _async_register_command(hass, ws_subscribe_day)
    _async_register_command(hass, ws_check_sick)
    _async_register_command(hass, ws_threads)
    _async_register_command(hass, ws_vacations)
    _async_register_command(hass, ws_subscribe_posts)
    _async_register_command(hass, ws_opening_hours)
    _async_register_command(hass, ws_subscribe_albums)
    _async_register_command(hass, ws_album)
    _async_register_command(hass, ws_subscribe_messages)
    _async_register_command(hass, ws_thread)
    _async_register_command(hass, ws_thread_page)
    _async_register_command(hass, ws_subscribe_contact_groups)
    _async_register_command(hass, ws_contacts)
    _async_register_command(hass, ws_vacation_requests)
    _async_register_command(hass, ws_subscribe_unread)
    _async_register_command(hass, ws_refresh)
    _async_register_command(hass, ws_notification_items)
    _async_register_command(hass, ws_create_pack_changes)
    _async_register_command(hass, ws_update_pack_standard)
    _async_register_command(hass, ws_delete_pack_change)
    _async_register_command(hass, ws_update_pack_thing)
    _async_register_command(hass, ws_preview_pack)
    _async_register_command(hass, ws_tick_task)
    _async_register_command(hass, ws_tick_packed)
    _async_register_command(hass, ws_subscribe_plans)
    _async_register_command(hass, ws_plan_overlap)
    _async_register_command(hass, ws_go_home_with)
    _async_register_command(hass, ws_check)
    _async_register_command(hass, ws_subscribe_unsettled)
    _async_register_command(hass, ws_request)
    _async_register_command(hass, ws_media_seen)
    _async_register_command(hass, ws_album_opened)
    for command, change in CHANGES.items():
        _async_register_command(hass, _change_command(command, change))


def _loaded_entries(hass: HomeAssistant) -> list[AulaConfigEntry]:
    return cast(list[AulaConfigEntry], hass.config_entries.async_loaded_entries(DOMAIN))


INFO_SCHEMA: VolDictType = {probatio.Required("type"): "aula_connect/info"}
CHILDREN_SCHEMA: VolDictType = {probatio.Required("type"): "aula_connect/child/subscribe"}
WEEK_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/week/subscribe",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("child_id"): AULA_ID,
    probatio.Required("start"): cv.date,
    probatio.Required("end"): cv.date,
}

EVENT_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/event/get",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Optional("child_id"): probatio.Any(None, AULA_ID),
    probatio.Required("event_id"): AULA_ID,
    probatio.Optional("occurrence"): probatio.Any(None, cv.date),
}
INDEX = probatio.All(int, not_boolean, probatio.Range(min=0))
"""A time's place among a meeting's slot's times, 0 the first."""
PARTICIPANTS = probatio.Any(None, probatio.All(int, not_boolean, probatio.Range(min=0, max=PARTICIPANTS_MAX)))
"""How many adults, or children, an answer says come, or none."""
EVENT_ANSWER_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/event/answer",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("event_id"): AULA_ID,
    probatio.Required("answer"): probatio.In(list(EVENT_ANSWERS)),
    probatio.Optional("occurrence"): probatio.Any(None, cv.date),
    probatio.Optional("adult_count"): PARTICIPANTS,
    probatio.Optional("child_count"): PARTICIPANTS,
}


def _child_schema(command: str, **fields: Any) -> VolDictType:
    """The schema of a command about one child of an entry, with its further fields."""
    return {
        probatio.Required("type"): command,
        probatio.Required("entry_id"): TEXT_ID,
        probatio.Required("child_id"): AULA_ID,
        **{probatio.Required(name): value for name, value in fields.items()},
    }


DAYS_SCHEMA = _child_schema("aula_connect/day/subscribe", start=cv.date, end=cv.date)
REPORT_SICK_SCHEMA = _child_schema("aula_connect/sick/report")
UNDO_SICK_SCHEMA = _child_schema("aula_connect/sick/undo")
CHECK_SICK_SCHEMA = _child_schema("aula_connect/sick/check")
THREADS_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/child/thread/list"),
    probatio.Optional("thread_ids", default=[]): probatio.All([AULA_ID], probatio.Length(max=MAX_THREADS)),
}
VACATIONS_SCHEMA = _child_schema("aula_connect/vacation/list")
OPENING_HOURS_SCHEMA = _child_schema("aula_connect/opening_hours/get", start=cv.date, end=cv.date)
ADD_VACATION_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/vacation/create",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("child_ids"): CHILD_IDS,
    probatio.Required("start"): cv.date,
    probatio.Required("end"): cv.date,
    probatio.Optional("comment"): probatio.Any(None, VACATION_COMMENT),
}
PACK_CHANGE_SCHEMA: VolDictType = {
    probatio.Required("kind"): probatio.In(CHANGE_KINDS),
    probatio.Required("where"): {
        probatio.Required("kind"): probatio.In(WHERE_KINDS),
        probatio.Optional("name"): probatio.Any(None, PACK_TEXT),
    },
    probatio.Optional("thing"): probatio.Any(None, PACK_TEXT),
    probatio.Optional("replaces"): probatio.Any(None, PACK_TEXT),
    probatio.Optional("icon"): probatio.Any(None, ICON),
}
REQUEST_KEY = probatio.All(str, probatio.Length(min=1, max=REQUEST_KEY_MAX_LENGTH))
"""A client's key of the user's call that sends a change."""
PACK_CHANGES = probatio.All([PACK_CHANGE_SCHEMA], probatio.Length(min=1, max=MAX_PACK_CHANGES))
PACK_CHANGE_CREATE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/change/create",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("child_ids"): CHILD_IDS,
    probatio.Required("start"): cv.date,
    probatio.Optional("end"): probatio.Any(None, cv.date),
    probatio.Required("changes"): PACK_CHANGES,
    probatio.Required("request_key"): REQUEST_KEY,
}
PACK_STANDARD_UPDATE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/standard/update",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("child_ids"): CHILD_IDS,
    probatio.Required("changes"): PACK_CHANGES,
    probatio.Required("request_key"): REQUEST_KEY,
}
PACK_PREVIEW_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/preview",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("child_ids"): CHILD_IDS,
    probatio.Required("date"): cv.date,
    probatio.Required("changes"): probatio.All([PACK_CHANGE_SCHEMA], probatio.Length(min=0, max=MAX_PACK_CHANGES)),
    probatio.Optional("standard", default=False): bool,
}
PACK_THING_UPDATE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/thing/update",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("thing"): THING,
    probatio.Required("icon"): probatio.Any(None, ICON),
}
DELETE_PACK_CHANGE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pack/change/delete",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("change_id"): TEXT_ID,
}
TICK_TASK_SCHEMA = _child_schema("aula_connect/task/tick", task_id=probatio.All(str, probatio.Length(min=1, max=ID_MAX_LENGTH)), date=cv.date, done=bool)
TICK_PACKED_SCHEMA = _child_schema("aula_connect/pack/tick", date=cv.date, thing=THING, done=bool)
# A command's own "id" is the message's, so the vacation and the request are named apart.
DELETE_VACATION_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/vacation/delete",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("vacation_id"): AULA_ID,
}
POST_SEEN_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/post/mark_seen",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("post_id"): AULA_ID,
}
PAGE = probatio.All(int, not_boolean, probatio.Range(min=0))
"""A page of a list, 0 the first: of an album's pictures and videos, or of the threads, the newest."""
ALBUM_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/album/get",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("album_id"): AULA_ID,
    probatio.Optional("page", default=0): PAGE,
}
ALBUM_SEEN_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/album/mark_seen",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("album_id"): AULA_ID,
}
LISTED_ON = probatio.Any(None, PAGE)
"""The page of the threads a thread was read on, None where not known."""
THREAD_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/get",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("thread_id"): AULA_ID,
    probatio.Optional("page"): LISTED_ON,
}
MEDIA_SHOWN_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/media/mark_seen",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("media_id"): AULA_ID,
}
ALBUM_OPENED_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/album/mark_opened",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("album_id"): AULA_ID,
}
KINDS = [kind.value for kind in Kind]
"""The kinds of what Aula notifies of, by their names."""
NOTIFICATION_ITEMS_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/notification/list",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("kind"): probatio.In(KINDS),
}
CLEAR_NOTIFICATIONS_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/notification/clear",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Optional("kind"): probatio.Any(None, probatio.In(KINDS)),
}
REFRESH_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/refresh",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("kind"): probatio.In(list(family_actions.REFRESHED)),
}


def _entry_schema(command: str) -> VolDictType:
    """The schema of a command about one entry."""
    return {probatio.Required("type"): command, probatio.Required("entry_id"): TEXT_ID}


POSTS_SCHEMA = _entry_schema("aula_connect/post/subscribe")
ALBUMS_SCHEMA = _entry_schema("aula_connect/album/subscribe")
MESSAGES_SCHEMA = _entry_schema("aula_connect/thread/subscribe")
CONTACT_GROUPS_SCHEMA = _entry_schema("aula_connect/contact_group/subscribe")
UNREAD_SCHEMA = _entry_schema("aula_connect/unread/subscribe")
UNSETTLED_SCHEMA: VolDictType = {probatio.Required("type"): "aula_connect/unsettled/subscribe"}
CONTACTS_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/contact_group/get",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("contact_group_id"): AULA_ID,
}
THREAD_PAGE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/list",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("page"): PAGE,
}
THREAD_READ_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/mark_read",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("thread_id"): AULA_ID,
    probatio.Optional("page"): LISTED_ON,
}
THREAD_UNREAD_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/mark_unread",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("thread_id"): AULA_ID,
    probatio.Optional("page"): LISTED_ON,
}
THREAD_REPLY_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/thread/reply",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("thread_id"): AULA_ID,
    probatio.Required("text"): REPLY_TEXT,
    probatio.Optional("child_id"): probatio.Any(None, AULA_ID),
    probatio.Optional("page"): LISTED_ON,
}
VACATION_REQUESTS_SCHEMA = _child_schema("aula_connect/vacation_request/list")
DAY_SCHEMA: VolDictType = {
    probatio.Required("date"): cv.date,
    probatio.Required("is_coming"): bool,
    probatio.Optional("entry"): probatio.Any(None, cv.time),
    probatio.Optional("exit"): probatio.Any(None, cv.time),
}
ANSWER_VACATION_REQUEST_SCHEMA: VolDictType = {
    **_child_schema(
        "aula_connect/vacation_request/answer",
        vacation_request_id=AULA_ID,
        days=probatio.All([DAY_SCHEMA], probatio.Length(min=1, max=MAX_ANSWERED_DAYS)),
    ),
    probatio.Optional("comment"): probatio.Any(None, VACATION_REQUEST_COMMENT),
}


PLANS_SCHEMA = _child_schema("aula_connect/plan/subscribe", start=cv.date, end=cv.date)
CLOCK = probatio.Any(None, cv.time)
"""A time of day, or none."""
PLAN_FIELDS: VolDictType = {
    # The message's own "type" names the command, so the way home is named apart.
    probatio.Optional("exit_type"): probatio.Any(None, probatio.In(list(PLAN_TYPES))),
    probatio.Optional("entry"): CLOCK,
    probatio.Optional("exit"): CLOCK,
    probatio.Optional("exit_with"): probatio.Any(None, EXIT_WITH),
    probatio.Optional("self_decider_start"): CLOCK,
    probatio.Optional("self_decider_end"): CLOCK,
    probatio.Optional("comment"): probatio.Any(None, PLAN_COMMENT),
    probatio.Optional("spare_time"): probatio.Any(
        None, {probatio.Required("start"): cv.time, probatio.Required("end"): cv.time, probatio.Optional("comment"): probatio.Any(None, PLAN_COMMENT)}
    ),
    probatio.Optional("repeat", default="never"): probatio.In(list(REPEAT)),
    probatio.Optional("repeat_end"): probatio.Any(None, cv.date),
}
"""A day's plan as a client sends it, beside its day."""
PLAN_SAVE_SCHEMA: VolDictType = {**_child_schema("aula_connect/plan/save", date=cv.date), **PLAN_FIELDS}
PLAN_OVERLAP_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/plan/overlap/get", date=cv.date),
    probatio.Optional("repeat", default="never"): probatio.In(list(REPEAT)),
    probatio.Optional("repeat_end"): probatio.Any(None, cv.date),
}
PLAN_DELETE_REPEAT_SCHEMA = _child_schema("aula_connect/plan/repeat/delete", plan_id=AULA_ID, date=cv.date)
PICKUP_ADD_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pickup/create",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("child_ids"): CHILD_IDS,
    probatio.Required("name"): PICKUP_NAME,
}
PICKUP_DELETE_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/pickup/delete",
    probatio.Required("entry_id"): TEXT_ID,
    probatio.Required("pickup_id"): AULA_ID,
}
GO_HOME_WITH_SCHEMA = _child_schema("aula_connect/go_home_with/list")
MEETING_BOOK_SCHEMA = _child_schema("aula_connect/meeting/book", event_id=AULA_ID, slot_id=AULA_ID, index=INDEX)
MEETING_MOVE_SCHEMA = _child_schema("aula_connect/meeting/move", event_id=AULA_ID, slot_id=AULA_ID, index=INDEX)
MEETING_DECLINE_SCHEMA: VolDictType = {
    **_child_schema("aula_connect/meeting/decline", event_id=AULA_ID),
    probatio.Optional("slot_id"): probatio.Any(None, AULA_ID),
    probatio.Optional("index"): probatio.Any(None, INDEX),
}


def last_day(end: date | None) -> date | None:
    """The last day of a range that `end` is the day after; None for a range without an end."""
    return None if end is None else end - timedelta(days=1)


def plan_change(day: date, fields: Mapping[str, Any]) -> AulaPresencePlanChange:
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
        repeat_pattern=REPEAT[fields.get("repeat", "never")],
        repeat_to=last_day(fields.get("repeat_end")),
    )


def vacation_days(days: list[dict[str, Any]]) -> list[AulaVacationDay]:
    """The days of an answer to a vacation request, as validated by DAY_SCHEMA."""
    return [AulaVacationDay(day["date"], day["is_coming"], day.get("entry"), day.get("exit")) for day in days]


type Prepare = Callable[[HomeAssistant, AulaRuntimeData, Mapping[str, Any]], Awaitable[Prepared[Any]]]
"""What makes a change ready through an entry, from its runtime data, captured once, and the
change's own arguments, as its schema validated them."""


@dataclass(frozen=True)
class Change:
    """A change sent to Aula: its schema and what makes it ready."""

    schema: VolDictType
    prepare: Prepare


def _children(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> list[AulaChildProfile]:
    return [family_actions.entry_child(hass, runtime, child_id) for child_id in data["child_ids"]]


def _child(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> AulaChildProfile:
    return family_actions.entry_child(hass, runtime, data["child_id"])


async def _report_sick(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_report_sick(hass, runtime, _child(hass, runtime, data))


async def _undo_sick(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_undo_sick(hass, runtime, _child(hass, runtime, data))


async def _reply(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    if data.get("child_id") is not None:
        return await family_actions.prepare_reply(hass, runtime, _child(hass, runtime, data), data["thread_id"], data["text"], data.get("page"))
    return await family_actions.prepare_reply_all(hass, runtime, data["thread_id"], data["text"], data.get("page"))


async def _add_vacation(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    start: date = data["start"]
    after = one_year_after(start) + timedelta(days=1)
    if not start < data["end"] <= after:
        days = str((after - start).days)
        raise InvalidError("invalid_period", f"The period must run forward and be at most {days} days", {"days": days})
    children = _children(hass, runtime, data)
    # Aula takes a vacation's last day; the API's end is the day after it.
    end: date = data["end"] - timedelta(days=1)
    return await family_actions.prepare_add_vacation(hass, runtime, children, start, end, data.get("comment") or "")


async def _delete_vacation(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_delete_vacation(hass, runtime, data["vacation_id"])


async def _answer_request(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    days = vacation_days(data["days"])
    child = _child(hass, runtime, data)
    return await family_actions.prepare_answer_vacation_request(hass, runtime, child, data["vacation_request_id"], days, data.get("comment") or "")


async def _save_plan(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_save_plan(hass, runtime, _child(hass, runtime, data), plan_change(data["date"], data))


async def _delete_repeat(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_delete_plan_repeat(hass, runtime, _child(hass, runtime, data), data["plan_id"], data["date"])


async def _add_pickup(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_add_pickup(hass, runtime, _children(hass, runtime, data), data["name"])


async def _delete_pickup(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_delete_pickup(hass, runtime, data["pickup_id"])


async def _answer_event(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_answer_event(
        hass, runtime, data["event_id"], data["answer"], data.get("occurrence"), data.get("adult_count"), data.get("child_count")
    )


async def _book(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    child = _child(hass, runtime, data)
    return await family_actions.prepare_book_meeting_time(hass, runtime, child, data["event_id"], data["slot_id"], data["index"])


async def _move(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    child = _child(hass, runtime, data)
    return await family_actions.prepare_move_meeting_time(hass, runtime, child, data["event_id"], data["slot_id"], data["index"])


async def _decline(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    child = _child(hass, runtime, data)
    return await family_actions.prepare_decline_meeting(hass, runtime, child, data["event_id"], data.get("slot_id"), data.get("index"))


async def _thread_read(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_mark_thread_read(hass, runtime, data["thread_id"], data.get("page"))


async def _thread_unread(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_mark_thread_unread(hass, runtime, data["thread_id"], data.get("page"))


async def _post_seen(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_mark_post_seen(hass, runtime, data["post_id"])


async def _album_seen(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await family_actions.prepare_mark_album_seen(hass, runtime, data["album_id"])


async def _clear(hass: HomeAssistant, runtime: AulaRuntimeData, data: Mapping[str, Any]) -> Prepared[Any]:
    return await unread_items.prepare_clear(hass, runtime, Kind(data["kind"]) if data.get("kind") is not None else None)


CHANGES: dict[str, Change] = {
    "sick/report": Change(REPORT_SICK_SCHEMA, _report_sick),
    "sick/undo": Change(UNDO_SICK_SCHEMA, _undo_sick),
    "thread/reply": Change(THREAD_REPLY_SCHEMA, _reply),
    "vacation/create": Change(ADD_VACATION_SCHEMA, _add_vacation),
    "vacation/delete": Change(DELETE_VACATION_SCHEMA, _delete_vacation),
    "vacation_request/answer": Change(ANSWER_VACATION_REQUEST_SCHEMA, _answer_request),
    "plan/save": Change(PLAN_SAVE_SCHEMA, _save_plan),
    "plan/repeat/delete": Change(PLAN_DELETE_REPEAT_SCHEMA, _delete_repeat),
    "pickup/create": Change(PICKUP_ADD_SCHEMA, _add_pickup),
    "pickup/delete": Change(PICKUP_DELETE_SCHEMA, _delete_pickup),
    "event/answer": Change(EVENT_ANSWER_SCHEMA, _answer_event),
    "meeting/book": Change(MEETING_BOOK_SCHEMA, _book),
    "meeting/move": Change(MEETING_MOVE_SCHEMA, _move),
    "meeting/decline": Change(MEETING_DECLINE_SCHEMA, _decline),
    "thread/mark_read": Change(THREAD_READ_SCHEMA, _thread_read),
    "thread/mark_unread": Change(THREAD_UNREAD_SCHEMA, _thread_unread),
    "post/mark_seen": Change(POST_SEEN_SCHEMA, _post_seen),
    "album/mark_seen": Change(ALBUM_SEEN_SCHEMA, _album_seen),
    "notification/clear": Change(CLEAR_NOTIFICATIONS_SCHEMA, _clear),
}
"""Each change sent to Aula, by its command without "aula_connect/"."""

CHECK_SCHEMA: VolDictType = {probatio.Required("type"): "aula_connect/unsettled/check", probatio.Required("unsettled_id"): TEXT_ID}
REQUEST_SCHEMA: VolDictType = {
    probatio.Required("type"): "aula_connect/request/get",
    probatio.Required("request_key"): REQUEST_KEY,
    probatio.Required("age"): probatio.All(number, probatio.Range(min=0)),
}


@_websocket_command(INFO_SCHEMA)
@_async_response
async def ws_info(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the API's version and revision, the integration's version, the institutions'
    time zone, the limits a request is held to, whether each kind of what is unread is cleared at
    once and with which kinds, the groups each change that can clash alters, by its command
    without `aula_connect/`, as a listed change names it, and what is deprecated, each by its kind
    and name."""
    integration = await async_get_integration(hass, DOMAIN)
    groups = {command: sorted(kinds) for command, kinds in sorted(clash.KINDS.items()) if kinds}
    connection.send_result(
        msg["id"],
        {
            "api": API,
            "revision": API_REVISION,
            "version": str(integration.version),
            "time_zone": str(INSTITUTION_ZONE),
            "limits": dict(LIMITS),
            "notification_kinds": unread_items.notification_kinds(),
            "change_groups": groups,
            "deprecated": [dict(item) for item in DEPRECATED],
        },
    )


def children_for(hass: HomeAssistant, user: User | None) -> dict[str, Any]:
    """The children of every loaded entry the user may do anything through, the user's own logins
    first: each with its picture, the entry's guardian, whether the login is the user's own,
    `rights`, what the user may do through it by the options' names of the rights, and the facts of
    the child that are no date's."""
    entries = sorted(_loaded_entries(hass), key=lambda entry: not access.is_own(hass, entry, user))
    return {"children": [child_for(hass, entry, child, user) for entry in entries for child in family_actions.enabled_children(hass, entry.runtime_data)]}


def child_for(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, user: User | None) -> dict[str, Any]:
    """The child as read through the entry: its picture, the entry's guardian, whether the login is
    the user's own, `rights`, what the user may do through it by the options' names of the rights,
    and the facts of the child that are no date's."""
    coordinator = entry.runtime_data.data_coordinator
    data = coordinator.data
    return {
        "entry_id": entry.entry_id,
        "child_id": child.id,
        "first_name": child.first_name,
        "name": child.name,
        "institution_name": child.institution_profile.institution_name,
        "picture_entity": er.async_get(hass).async_get_entity_id("image", DOMAIN, child_unique_id(coordinator, "picture", child)),
        "guardian": data.profiles[0].name if data.profiles else entry.title,
        "own": access.is_own(hass, entry, user),
        "rights": access.rights(hass, entry, user),
        **child_facts(entry.runtime_data, child),
    }


@_websocket_command(CHILDREN_SCHEMA)
@callback
def ws_children(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the children, as `children_for` tells them, at once and each time they may have
    changed - an entry's data, state or options, the devices, the entities or the persons - where
    they differ from what was sent last; an entry unloaded ends nothing."""
    subscription = _ChildrenSubscription(hass, connection, msg["id"])
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    connection.send_result(msg["id"])
    subscription.async_send()


def _unread_error(coordinator: AulaDataCoordinator, parts: list[str], accepted: bool) -> family_actions.AulaError:
    """What tells why the data coordinator's `parts` could not be read: the login Aula no longer
    accepts, where it did not, `accepted`; else Aula not read, with the error the first part failed
    with."""
    if not accepted:
        return family_actions.AulaError("login_expired", "The login to Aula has expired. Log in with MitID again.")
    text = next((error for part in parts if (error := coordinator.failures.error(part)) is not None), "")
    return family_actions.AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text})


def _send_error(connection: ActiveConnection, msg_id: int, err: FamilyActionError) -> None:
    """Answer the message `msg_id` with `err`, its code, translation and placeholders."""
    connection.send_error(msg_id, family_actions.code_of(err), str(err), err.translation_key, DOMAIN, err.placeholders)


async def _respond(connection: ActiveConnection, msg: dict[str, Any], work: Callable[[], Awaitable[dict[str, Any]]]) -> None:
    """Answer with what `work` gives, or with the error that tells why it could not be done, with
    its translation and placeholders."""
    try:
        result = await work()
    except FamilyActionError as err:
        _send_error(connection, msg["id"], err)
    else:
        connection.send_result(msg["id"], result)


def _entry_and_child(hass: HomeAssistant, msg: dict[str, Any]) -> tuple[AulaConfigEntry, AulaChildProfile]:
    entry = family_actions.loaded_entry(hass, msg["entry_id"])
    return entry, family_actions.entry_child(hass, entry.runtime_data, msg["child_id"])


async def send_change(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    command: str,
    given: Mapping[str, Any],
    user_id: str | None,
    request_key: str | None = None,
    digest: str | None = None,
) -> dict[str, Any]:
    """Send the change `command` names once, with its own arguments `given`, as its schema
    validated them, for the user `user_id`, None for none, and the key of the user's call they sent
    it with, `request_key`, None for none, with the digest of what it was sent with, `digest`; what
    it answers. See `family_actions.run`."""
    runtime = entry.runtime_data
    sending = Sending(command, given, user_id, request_key, digest)
    return await family_actions.run(hass, runtime, sending, lambda: CHANGES[command].prepare(hass, runtime, given))


def change_arguments(command: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments of the change `command` names, validated by its schema, with the entry's.

    Raises:
        probatio.Invalid: They are not the change's.
    """
    return probatio.Schema(CHANGES[command].schema)({**arguments, "type": f"aula_connect/{command}"})


def remake(hass: HomeAssistant) -> family_actions.Remake:
    """What makes the check of a listed change ready through a login, its arguments validated."""

    def ready(runtime: AulaRuntimeData, command: str, arguments: dict[str, Any]) -> Callable[[], Awaitable[Prepared[Any]]]:
        try:
            given = change_arguments(command, arguments)
        except probatio.Invalid as err:
            raise InvalidError("invalid_request", f"Not checked: {err}", {"reason": str(err)}) from None
        return lambda: CHANGES[command].prepare(hass, runtime, given)

    return ready


async def check_unsettled(hass: HomeAssistant, user: User | None, unsettled_id: str) -> dict[str, Any]:
    """Read back the listed change `unsettled_id`, where it is shown to `user`, sending nothing:
    `result`, its status after, and `found`, what was found of each child the user is shown it for.

    Raises:
        NotFoundError: No such change is shown to the user.
    """
    unsettled = unsettled_of(hass)
    listed = unsettled.get(unsettled_id)
    if listed is None or listing.shown(hass, user, listed) is None:
        raise NotFoundError("unsettled_not_found", "No such unsettled change")
    result = await family_actions.check_listed(hass, listed, remake(hass))
    now = unsettled.get(unsettled_id)
    told = None if now is None else listing.shown(hass, user, now)
    return {"result": result, "found": [] if told is None else told["found"]}


def _change_command(command: str, change: Change) -> WebSocketCommandHandler:
    """The command that sends `change` once, where the user asking has its right, with the key of
    the user's call it is sent with, `request_key`, bound to the command and the arguments it was
    sent with."""

    async def handle(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
        user = connection.user
        request_key, sent = _call_key(msg, change.schema)

        async def work() -> dict[str, Any]:
            entry = family_actions.loaded_entry(hass, msg["entry_id"])
            access.require(hass, entry, user, declared(command).right)
            return await send_change(hass, entry, command, msg, user.id, request_key, sent)

        async def answer() -> dict[str, Any]:
            family_actions.refuse_kept_at_home(hass, user.id, request_key)
            return await family_actions.requested(hass, user.id, request_key, sent, work)

        await _respond(connection, msg, answer)

    return _websocket_command({**change.schema, probatio.Required("request_key"): REQUEST_KEY})(_async_response(handle))


@_websocket_command(MEDIA_SHOWN_SCHEMA)
@_async_response
async def ws_media_seen(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula the guardian has seen a picture or video, as `family_actions.mark_media_seen` does,
    where the user has the right `gallery_seen`: `notifications_deleted`. It is not listed and
    takes no key of the user's call."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_seen")
        return await family_actions.mark_media_seen(hass, entry.runtime_data, msg["media_id"])

    await _respond(connection, msg, work)


@_websocket_command(ALBUM_OPENED_SCHEMA)
@_async_response
async def ws_album_opened(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell Aula the guardian has opened an album, as `family_actions.mark_album_opened` does,
    where the user has the right `gallery_seen`: `notifications_deleted`. It is not listed and
    takes no key of the user's call."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_seen")
        return await family_actions.mark_album_opened(hass, entry.runtime_data, msg["album_id"])

    await _respond(connection, msg, work)


@_websocket_command(CHECK_SCHEMA)
@_async_response
async def ws_check(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Read back whether a listed change was done, sending nothing, where it is shown to the user:
    `result`, `done`, `not_done`, `sending` or `unknown`, and `found`."""
    await _respond(connection, msg, lambda: check_unsettled(hass, connection.user, msg["unsettled_id"]))


@_websocket_command(REQUEST_SCHEMA)
@callback
def ws_request(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell what became of the user's call sent with `request_key` `age` seconds ago, reading
    nothing; see `family_actions.request_answer`."""
    connection.send_result(msg["id"], family_actions.request_answer(hass, connection.user.id, msg["request_key"], msg["age"]))


@_websocket_command(CHECK_SICK_SCHEMA)
@_async_response
async def ws_check_sick(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tell whether the child can be reported sick from here, and where, sending nothing."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "sick_reports")
        return await family_actions.check_sick_report(hass, entry.runtime_data, child)

    await _respond(connection, msg, work)


@_websocket_command(THREADS_SCHEMA)
@_async_response
async def ws_threads(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the threads about the child, and the one remembered for it; the threads
    `thread_ids` names are found further back than the newest page too."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        user = connection.user
        access.require(hass, entry, user, "messages_reply")
        unread = access.sees_unread(hass, entry, user)
        readable = "messages_read" in access.rights(hass, entry, user)
        return await family_actions.threads(hass, entry.runtime_data, child, unread, readable, msg["thread_ids"])

    await _respond(connection, msg, work)


@_websocket_command(OPENING_HOURS_SCHEMA)
@_async_response
async def ws_opening_hours(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the days the child's institution is closed, and its hours from `start` to `end`."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        return await family_actions.opening_hours(hass, entry.runtime_data, child, msg["start"], msg["end"])

    await _respond(connection, msg, work)


@_websocket_command(VACATIONS_SCHEMA)
@_async_response
async def ws_vacations(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the vacations registered for the child."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        return await family_actions.vacations(hass, entry.runtime_data, child)

    await _respond(connection, msg, work)


def _call_key(msg: dict[str, Any], schema: VolDictType) -> tuple[str, str]:
    """The key of the user's call `msg` was sent with, and the digest of what it was sent with, as
    `schema` validated it, in its normal form."""
    return msg["request_key"], family_actions.digest(_normal({name: value for name, value in msg.items() if name not in ("id", "request_key")}, schema))


def _normal(value: Any, schema: Any) -> Any:
    """`value`, as `schema` validated it, without a field that is null or at its default, at any
    depth: a field left out means the same."""
    if isinstance(value, dict):
        fields = _fields(schema)
        kept: dict[str, Any] = {}
        for name, item in cast(dict[str, Any], value).items():
            marker, field = fields.get(name, (None, None))
            default = None if marker is None else marker.default
            if item is None or (callable(default) and item == default()):
                continue
            kept[name] = _normal(item, field)
        return kept
    if isinstance(value, list):
        return [_normal(item, _each(schema)) for item in cast(list[Any], value)]
    return value


def _fields(schema: Any) -> dict[str, tuple[probatio.Optional | probatio.Required | None, Any]]:
    """The fields of the mapping `schema` takes, or one of the schemas it combines takes, by name."""
    if isinstance(schema, dict):
        fields: dict[str, tuple[probatio.Optional | probatio.Required | None, Any]] = {}
        for key, field in cast(dict[Any, Any], schema).items():
            marker = key if isinstance(key, (probatio.Optional, probatio.Required)) else None
            fields[str(key.schema if marker is not None else key)] = (marker, field)
        return fields
    if isinstance(schema, (probatio.All, probatio.Any)):
        none: dict[str, tuple[probatio.Optional | probatio.Required | None, Any]] = {}
        return next((found for each in schema.validators if (found := _fields(each))), none)
    return {}


def _each(schema: Any) -> Any:
    """The schema of each item of the list `schema` takes, or one of the schemas it combines takes."""
    if isinstance(schema, list):
        return cast(list[Any], schema)[0]
    combined: list[Any] = schema.validators if isinstance(schema, (probatio.All, probatio.Any)) else []
    return next((found for each in combined if (found := _each(each)) is not None), None)


@_websocket_command(PACK_CHANGE_CREATE_SCHEMA)
@_async_response
async def ws_create_pack_changes(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Keep changes to what children of one entry bring from `start` to the day before `end`, or
    until further notice, made by the connection's user, all or none, answering with them; a call
    sent again with its `request_key` answers as it did, keeping nothing more."""

    def work(request: tuple[str, str]) -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        children = [family_actions.entry_child(hass, entry.runtime_data, child_id).id for child_id in msg["child_ids"]]
        end: date | None = msg.get("end")
        last = None if end is None else end - timedelta(days=1)
        changes = entry.runtime_data.packing.async_add_many(children, msg["start"], last, msg["changes"], connection.user.name, request=request)
        return {"changes": changes}

    key, sent = _call_key(msg, PACK_CHANGE_CREATE_SCHEMA)
    await _respond(connection, msg, lambda: family_actions.kept_request(hass, connection.user.id, key, sent, work))


@_websocket_command(PACK_STANDARD_UPDATE_SCHEMA)
@_async_response
async def ws_update_pack_standard(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Apply changes to the standard of what children of one entry bring, for each child chosen,
    all or none, leaving the dated changes as they are; a call sent again with its `request_key`
    answers as it did, changing nothing more."""

    def work(request: tuple[str, str]) -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        children = [family_actions.entry_child(hass, entry.runtime_data, child_id).id for child_id in msg["child_ids"]]
        entry.runtime_data.packing.async_update_standard(children, msg["changes"], request=request)
        return {}

    key, sent = _call_key(msg, PACK_STANDARD_UPDATE_SCHEMA)
    await _respond(connection, msg, lambda: family_actions.kept_request(hass, connection.user.id, key, sent, work))


@_websocket_command(PACK_PREVIEW_SCHEMA)
@_async_response
async def ws_preview_pack(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with what each child would bring on `date` were the changes kept for it - for that
    day, or in the standard where `standard` - and which of them would change nothing of it,
    keeping nothing."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        children = [family_actions.entry_child(hass, entry.runtime_data, child_id) for child_id in msg["child_ids"]]
        day: date = msg["date"]
        days = (day, day + timedelta(days=1))
        answers: list[dict[str, Any]] = []
        for child in children:
            lessons = await async_lessons_read(entry, child, days)
            pack, idle = entry.runtime_data.packing.preview(child.id, day, lessons, msg["changes"], standard=msg["standard"])
            packed = packed_days(entry.runtime_data.memory, child.id, {day.isoformat(): list(pack)})[day.isoformat()]
            answers.append({"child_id": child.id, "pack": packed, "idle": idle})
        return {"children": answers}

    await _respond(connection, msg, work)


@_websocket_command(PACK_THING_UPDATE_SCHEMA)
@_async_response
async def ws_update_pack_thing(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Give a thing a rule names an icon, or take it away, wherever it is brought, answering with
    the thing."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        return {"thing": entry.runtime_data.packing.async_set_icon(msg["thing"], msg["icon"])}

    await _respond(connection, msg, work)


@_websocket_command(DELETE_PACK_CHANGE_SCHEMA)
@_async_response
async def ws_delete_pack_change(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Forget a change to what children of one entry bring, answering alike where it is not kept."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "pack_changes")
        entry.runtime_data.packing.async_delete(msg["change_id"])
        return {}

    await _respond(connection, msg, work)


@_websocket_command(TICK_TASK_SCHEMA)
@_async_response
async def ws_tick_task(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tick what the child's weekly plan marks as important for `date` done, or take the tick back;
    kept at home alone, never told to Aula. A tick is taken back whatever the plan holds now."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        day: date = msg["date"]
        if msg["done"] and not await _important_on(entry, child, day, msg["task_id"]):
            raise NotFoundError("task_not_found", "No such task that day", {"task_id": msg["task_id"]})
        entry.runtime_data.memory.tick(child.id, msg["task_id"], day, msg["done"])
        return {}

    await _respond(connection, msg, work)


async def _important_on(entry: AulaConfigEntry, child: AulaChildProfile, day: date, task_id: str) -> bool:
    """Whether the child's weekly plan marks the task `task_id` important for `day`."""
    if not entry.runtime_data.data_coordinator.weekly_plans_supported():
        return False
    tasks = await _async_tasks(entry, child, (day, day + timedelta(days=1)))
    if tasks is None:
        raise _not_read("weekly plans")
    return any(task["id"] == task_id and task["type"] == "task" for task in tasks)


@_websocket_command(TICK_PACKED_SCHEMA)
@_async_response
async def ws_tick_packed(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Tick a thing the child brings on `date` packed, or take the tick back; kept at home alone.
    A tick is taken back whatever the day holds now."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        day: date = msg["date"]
        key = thing_key(msg["thing"])
        if msg["done"]:
            after = day + timedelta(days=1)
            found = entry.runtime_data.packing.days(child.id, day, after, await async_lessons_read(entry, child, (day, after)))
            if all(thing_key(item["name"]) != key for item in found["pack"][day.isoformat()]):
                raise NotFoundError("thing_not_brought", "The child brings no such thing that day", {"thing": msg["thing"]})
        entry.runtime_data.memory.tick_packed(child.id, day, key, msg["done"])
        return {}

    await _respond(connection, msg, work)


@_websocket_command(PLAN_OVERLAP_SCHEMA)
@_async_response
async def ws_plan_overlap(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the period of the child's plans that a plan repeating from `date` would overwrite."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.plan_overlap(hass, entry.runtime_data, child, msg["date"], REPEAT[msg["repeat"]], last_day(msg.get("repeat_end")))

    await _respond(connection, msg, work)


@_websocket_command(GO_HOME_WITH_SCHEMA)
@_async_response
async def ws_go_home_with(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the children the child may go home with."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        access.require(hass, entry, connection.user, "presence_plans")
        return await family_actions.go_home_with(hass, entry.runtime_data, child)

    await _respond(connection, msg, work)


@_websocket_command(ALBUM_SCHEMA)
@_async_response
async def ws_album(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with an album of the entry's gallery, how many pictures and videos it has, the `page`th
    page of them, 0 the first, and whether more follow."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "gallery_read")
        unread = access.sees_unread(hass, entry, connection.user)
        answer = await family_actions.album(hass, entry.runtime_data, msg["album_id"], msg["page"], unread)
        return pictures.album_shown(hass, entry.runtime_data, answer, connection.refresh_token_id)

    await _respond(connection, msg, work)


@_websocket_command(NOTIFICATION_ITEMS_SCHEMA)
@_async_response
async def ws_notification_items(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the items of a kind Aula's notifications leave unread to the entry's guardian,
    one by one, each as far as the user may see it."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "unread")
        return await unread_items.items(hass, entry, Kind(msg["kind"]), access.rights(hass, entry, connection.user))

    await _respond(connection, msg, work)


@_websocket_command(THREAD_SCHEMA)
@_async_response
async def ws_thread(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with a thread's newest messages."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_read")
        unread = access.sees_unread(hass, entry, connection.user)
        return await family_actions.thread_messages(hass, entry.runtime_data, msg["thread_id"], unread, msg.get("page"))

    await _respond(connection, msg, work)


@_websocket_command(THREAD_PAGE_SCHEMA)
@_async_response
async def ws_thread_page(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the `page`th page of the entry's threads, 0 the newest, and whether more follow."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "messages_read")
        unread = access.sees_unread(hass, entry, connection.user)
        return await family_actions.thread_page(hass, entry.runtime_data, msg["page"], unread)

    await _respond(connection, msg, work)


@_websocket_command(REFRESH_SCHEMA)
@_async_response
async def ws_refresh(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Read again now what the entry keeps of `kind`, as a user asked."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, family_actions.REFRESHED[msg["kind"]])
        await family_actions.refresh(hass, entry.runtime_data, msg["kind"])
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
    coordinator: Callable[[AulaConfigEntry], SubscribedCoordinator[Any]] | None = None,
    part: str | None = None,
    reads: tuple[str, ...] = (),
) -> None:
    """Subscribe the connection to what `payload` makes of an entry's data, as a user with or without
    the right to see what is unread is sent it, where they have `right`.

    Where the data comes from a `coordinator` of what is read only while subscribed to, it is read
    first where it is not fresh; a `part` of the data coordinator's is counted as subscribed to. Where it comes
    from the data coordinator's parts `reads`, those never read are read first, together. Any of
    them that cannot be read is an error.
    """
    try:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, right)
    except FamilyActionError as err:
        _send_error(connection, msg["id"], err)
        return
    unread = access.sees_unread(hass, entry, connection.user)
    subscription = _EntrySubscription(hass, connection, msg["id"], entry, lambda: payload(entry, unread))
    # Before the first read, so that a connection closed meanwhile stops it.
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    data_coordinator = entry.runtime_data.data_coordinator
    if coordinator is not None:
        read = coordinator(entry)
        try:
            subscription.async_follow(await read.async_subscribe(subscription.async_send))
        except UpdateFailed:
            subscription.async_unsubscribe()
            if connection.subscriptions.pop(msg["id"], None) is not None:
                _send_error(connection, msg["id"], family_actions.read_error(read.last_exception))
            return
    if missing := [read for read in reads if not data_coordinator.has_read(read)]:
        accepted = await data_coordinator.async_read(*missing)
        if unread_parts := [read for read in missing if not data_coordinator.has_read(read)]:
            subscription.async_unsubscribe()
            if connection.subscriptions.pop(msg["id"], None) is not None:
                _send_error(connection, msg["id"], _unread_error(data_coordinator, unread_parts, accepted))
            return
    if subscription.ended:
        # A closed connection has forgotten its subscriptions; one still open is told.
        if connection.subscriptions.pop(msg["id"], None) is not None:
            _send_error(connection, msg["id"], NotFoundError("entry_not_loaded", "The Aula Connect entry is not loaded"))
        return
    if part is not None:
        subscription.async_follow(data_coordinator.async_subscribe(part))
    # What is unread follows the notifications, which the data coordinator reads.
    subscription.async_follow(data_coordinator.async_add_listener(subscription.async_send))
    subscription.async_answer()


@_websocket_command(POSTS_SCHEMA)
@_async_response
async def ws_subscribe_posts(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the newest posts of the entry's news feed, and again when they, or what of them is
    unread, change."""
    await _async_subscribe(hass, connection, msg, "news_read", lambda entry, unread: family_actions.posts(entry.runtime_data, unread), lambda entry: entry.runtime_data.posts_coordinator)


@_websocket_command(ALBUMS_SCHEMA)
@_async_response
async def ws_subscribe_albums(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the newest albums of the entry's gallery, and again when they, or what of them is
    unseen, change."""
    await _async_subscribe(
        hass,
        connection,
        msg,
        "gallery_read",
        lambda entry, unread: pictures.albums_shown(hass, entry.runtime_data, family_actions.albums(entry.runtime_data, unread), connection.refresh_token_id),
        lambda entry: entry.runtime_data.albums_coordinator,
    )


@_websocket_command(CONTACT_GROUPS_SCHEMA)
@_async_response
async def ws_subscribe_contact_groups(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the groups the entry's children are in, for their contact lists, and again when they change."""
    await _async_subscribe(
        hass,
        connection,
        msg,
        "contacts",
        lambda entry, _: family_actions.contact_groups(entry.runtime_data),
        lambda entry: entry.runtime_data.contacts_coordinator,
    )


@_websocket_command(MESSAGES_SCHEMA)
@_async_response
async def ws_subscribe_messages(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the newest threads of the entry's messages, and again when they change."""
    await _async_subscribe(hass, connection, msg, "messages_read", lambda entry, unread: family_actions.message_threads(hass, entry.runtime_data, unread), part=MESSAGE_THREADS, reads=(MESSAGE_THREADS,))


@_websocket_command(UNREAD_SCHEMA)
@_async_response
async def ws_subscribe_unread(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send what Aula's notifications leave unread to the entry's guardian, by kind, and again when it changes."""
    await _async_subscribe(
        hass, connection, msg, "unread", lambda entry, _: family_actions.unread_items(entry.runtime_data), reads=(NOTIFICATIONS, MESSAGE_THREADS)
    )


@callback
def _person_changed(data: EventStateChangedData) -> bool:
    return data["entity_id"].startswith("person.")


class _UserSubscription:
    """Sends what `payload` tells the connection's user each time it may have changed - the
    devices, an entry's state or options, the persons - where it differs from what was sent last,
    until it is unsubscribed."""

    def __init__(
        self, hass: HomeAssistant, connection: ActiveConnection, msg_id: int, payload: Callable[[HomeAssistant, User | None], dict[str, Any]]
    ) -> None:
        self._hass = hass
        self._connection = connection
        self._msg_id = msg_id
        self._payload = payload
        self._sent: dict[str, Any] | None = None
        self._stops = [
            hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._async_event),
            hass.bus.async_listen(EVENT_STATE_CHANGED, self._async_event, event_filter=_person_changed),
            async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entry_changed),
        ]

    @callback
    def async_send(self) -> None:
        """Send what is told now, where it differs from what was sent last."""
        payload = self._payload(self._hass, self._connection.user)
        if payload != self._sent:
            self._sent = payload
            self._connection.send_message(event_message(self._msg_id, payload))

    @callback
    def async_follow(self, stop: Callable[[], None]) -> None:
        """Call `stop` once the subscription stops."""
        self._stops.append(stop)

    @callback
    def async_unsubscribe(self) -> None:
        """Stop sending."""
        for stop in self._stops:
            stop()
        self._stops = []

    @callback
    def _async_event(self, _: Event[Any]) -> None:
        self.async_send()

    @callback
    def _async_entry_changed(self, _: ConfigEntryChange, __: ConfigEntry) -> None:
        self.async_send()


def _all_of(stops: list[Callable[[], None]]) -> Callable[[], None]:
    """What calls each of `stops`."""

    def stop() -> None:
        for each in stops:
            each()

    return stop


class _ChildrenSubscription(_UserSubscription):
    """Sends the children shown to the connection's user, and again each time an entry's data is
    read or an entity is renamed, as well as when the devices, the entries or the persons change."""

    def __init__(self, hass: HomeAssistant, connection: ActiveConnection, msg_id: int) -> None:
        super().__init__(hass, connection, msg_id, children_for)
        self._data: dict[str, Callable[[], None]] = {}
        self._stops.append(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._async_event))
        self._async_follow_entries()

    @callback
    def async_unsubscribe(self) -> None:
        super().async_unsubscribe()
        for stop in self._data.values():
            stop()
        self._data = {}

    @callback
    def _async_entry_changed(self, _: ConfigEntryChange, __: ConfigEntry) -> None:
        self._async_follow_entries()
        self.async_send()

    @callback
    def _async_follow_entries(self) -> None:
        """Follow the data of each loaded entry, and of no other."""
        loaded = {entry.entry_id: entry for entry in _loaded_entries(self._hass)}
        for entry_id in [entry_id for entry_id in self._data if entry_id not in loaded]:
            self._data.pop(entry_id)()
        for entry_id, entry in loaded.items():
            if entry_id not in self._data:
                runtime = entry.runtime_data
                stops = [
                    runtime.data_coordinator.async_add_listener(self.async_send),
                    runtime.calendar_coordinator.async_add_listener(self.async_send),
                    runtime.memory.async_listen(self.async_send),
                    runtime.data_coordinator.async_listen_days(self.async_send),
                ]
                self._data[entry_id] = _all_of(stops)


@_websocket_command(UNSETTLED_SCHEMA)
@callback
def ws_subscribe_unsettled(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the changes sent to Aula through any entry until they are settled that are shown to
    the user, as `listing.changes_for` tells them, at once and each time they change; an entry
    unloaded ends nothing."""
    subscription = _UserSubscription(hass, connection, msg["id"], listing.changes_for)
    subscription.async_follow(unsettled_of(hass).async_listen(subscription.async_send))
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    connection.send_result(msg["id"])
    subscription.async_send()


@_websocket_command(CONTACTS_SCHEMA)
@_async_response
async def ws_contacts(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the guardians of a group's contact list."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        access.require(hass, entry, connection.user, "contacts")
        return await family_actions.contacts(hass, entry.runtime_data, msg["contact_group_id"])

    await _respond(connection, msg, work)


@_websocket_command(VACATION_REQUESTS_SCHEMA)
@_async_response
async def ws_vacation_requests(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with the child's vacation requests, day by day."""

    async def work() -> dict[str, Any]:
        entry, child = _entry_and_child(hass, msg)
        return await family_actions.vacation_requests(hass, entry.runtime_data, child)

    await _respond(connection, msg, work)


@_websocket_command(DAYS_SCHEMA)
@_async_response
async def ws_subscribe_day(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the facts of each of the child's dates from `start` to the day before `end`, and again
    each time one changes; the plans, hours, closed days and vacations of their weeks are read while
    subscribed to, and their calendar with them."""
    try:
        _check_period(msg["start"], msg["end"])
        entry, child = _entry_and_child(hass, msg)
    except FamilyActionError as err:
        _send_error(connection, msg["id"], err)
        return
    start: date = msg["start"]
    end: date = msg["end"]
    subscription = _DaySubscription(hass, connection, msg["id"], entry, child, (start, end))
    # Before the first read, so that a connection closed meanwhile stops it.
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    store = entry.runtime_data.plans
    subscription.async_follow(store.async_subscribe(child.id, weeks_of(start, end), subscription.async_send))
    try:
        await store.async_fresh(child, weeks_of(start, end))
    except UpdateFailed:
        # A read that fails leaves the facts as the last read made them, null where none was.
        pass
    await subscription.async_answer()


async def async_days(entry: AulaConfigEntry, child: AulaChildProfile, start: date, end: date) -> dict[str, Any]:
    """The facts of each of the child's dates from `start` to the day before `end`, their weeks and
    calendar read first where they are not fresh; a read that fails leaves its facts null.

    Raises:
        InvalidError: The period runs backward, or is longer than one subscription covers.
    """
    _check_period(start, end)
    try:
        await entry.runtime_data.plans.async_fresh(child, weeks_of(start, end))
    except UpdateFailed:
        pass
    read = await async_calendar_read(entry, child, (start, end))
    return {"start": start.isoformat(), "end": end.isoformat(), "days": child_days(entry.runtime_data, child, start, end, read)}


def _check_period(start: date, end: date) -> None:
    """Refuse a period that does not run forward, or is longer than one subscription covers.

    Raises:
        InvalidError: It is so.
    """
    if not start < end <= start + timedelta(days=MAX_DAYS):
        raise InvalidError("invalid_period", f"The period must run forward and be at most {MAX_DAYS} days", {"days": str(MAX_DAYS)})


@_websocket_command(WEEK_SCHEMA)
@_async_response
async def ws_subscribe_week(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the child's days from `start` to the day before `end`, and again when Aula is read anew for the child."""
    try:
        _check_period(msg["start"], msg["end"])
        entry, child = _entry_and_child(hass, msg)
    except FamilyActionError as err:
        _send_error(connection, msg["id"], err)
        return
    subscription = _WeekSubscription(hass, connection, msg["id"], entry, child, (msg["start"], msg["end"]))
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    await subscription.async_answer()


@_websocket_command(PLANS_SCHEMA)
@_async_response
async def ws_subscribe_plans(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the child's days from `start` to the day before `end`, weekends included, each with its
    plan and why it cannot be planned, and who may fetch it, and again when they change; what is
    older than a quarter of an hour is read first."""
    try:
        _check_period(msg["start"], msg["end"])
        entry, child = _entry_and_child(hass, msg)
    except FamilyActionError as err:
        _send_error(connection, msg["id"], err)
        return
    start: date = msg["start"]
    end: date = msg["end"]
    weeks = weeks_of(start, end)
    store = entry.runtime_data.plans
    subscription = _PlansSubscription(hass, connection, msg["id"], entry, child, (start, end))
    # Before the first read, so that a connection closed meanwhile stops it.
    connection.subscriptions[msg["id"]] = subscription.async_unsubscribe
    subscription.async_follow(store.async_subscribe(child.id, weeks, subscription.async_send))
    try:
        await store.async_fresh(child, weeks)
    except UpdateFailed as err:
        subscription.async_unsubscribe()
        if connection.subscriptions.pop(msg["id"], None) is not None:
            _send_error(connection, msg["id"], family_actions.update_error(err))
        return
    await subscription.async_answer()


@_websocket_command(EVENT_SCHEMA)
@_async_response
async def ws_event(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer with what Aula tells of one event alone, as it concerns the guardian, the entry's
    children it invites, and the child asked for, where one is."""

    async def work() -> dict[str, Any]:
        entry = family_actions.loaded_entry(hass, msg["entry_id"])
        child_id = msg.get("child_id")
        child = family_actions.entry_child(hass, entry.runtime_data, child_id) if child_id is not None else None
        return {"event": await family_actions.event(hass, entry.runtime_data, msg["event_id"], child, msg.get("occurrence"))}

    await _respond(connection, msg, work)


@callback
def _disabled_by_changed(data: dr.EventDeviceRegistryUpdatedData) -> bool:
    return data["action"] == "update" and "disabled_by" in data["changes"]


class _ChildSubscription(ABC):
    """Sends what concerns a child to a connection, once it is answered, where it differs from what
    was sent last, until the entry is no longer loaded or the child's device is disabled; then it
    sends `{"ended": true}` once and stops. Nothing is sent while the child is gone from the entry.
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
        self._answered = False
        self._pending = False
        self._ended = False
        self._unloaded = False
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
    def async_follow(self, stop: Callable[[], None]) -> None:
        """Call `stop` once the subscription stops."""
        self._remove_listeners.append(stop)

    async def async_answer(self) -> None:
        """Read what concerns the child, then answer the subscription and send it; where it ended
        meanwhile, answer that the entry is not loaded where it was unloaded, else that the child is
        not found, as its device was disabled, and nothing where the connection stopped it."""
        payload = None if self._ended else await self._current()
        if self._ended:
            # A closed connection has forgotten its subscriptions; one still open is told.
            if self._connection.subscriptions.pop(self._msg_id, None) is not None:
                _send_error(self._connection, self._msg_id, self._gone())
            return
        self._answered = True
        self._connection.send_result(self._msg_id)
        self._deliver(payload)
        if self._pending:
            # What changed while the first read was under way may not be in it.
            self.async_send()

    @callback
    def async_send(self) -> None:
        """Send what concerns the child now, in place of a sending still under way; before it is
        answered, once it is."""
        if not self._answered:
            self._pending = True
            return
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

    def _gone(self) -> NotFoundError:
        """Why the subscription ended before it was answered: its entry unloaded, or the child gone."""
        # An entry reloaded meanwhile is loaded again by the time the read is done.
        if self._unloaded:
            return NotFoundError("entry_not_loaded", "The Aula Connect entry is not loaded")
        return NotFoundError("child_not_found", "No such child", {"child_id": str(self._child.id)})

    @callback
    def _async_end(self) -> None:
        """Say that the subscription has ended, and stop sending; before it is answered, only stop."""
        if self._answered and not self._ended:
            self._connection.send_message(event_message(self._msg_id, {"ended": True}))
        self.async_unsubscribe()

    @callback
    def _async_entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        # An entry is unloaded before it is removed or reloaded.
        if entry.entry_id == self._entry.entry_id and entry.state is not ConfigEntryState.LOADED:
            self._unloaded = True
            self._async_end()

    @callback
    def _async_children_updated(self) -> None:
        self._async_data_updated()

    @callback
    def _async_data_updated(self) -> None:
        """Take in a read of the entry's data coordinator."""

    def _current_child(self) -> AulaChildProfile:
        """The child as the entry's data last read it, as its custody is read anew with it."""
        children = self._entry.runtime_data.data_coordinator.data.children
        return next((found for found in children if found.id == self._child.id), self._child)

    async def _current(self) -> dict[str, Any] | None:
        """What concerns the child now; None while it is gone from the entry."""
        if all(child.id != self._child.id for child in self._entry.runtime_data.data_coordinator.data.children):
            return None
        return await self._payload()

    async def _send(self) -> None:
        self._deliver(await self._current())

    @callback
    def _deliver(self, payload: dict[str, Any] | None) -> None:
        if payload is not None and payload != self._sent:
            self._sent = payload
            self._connection.send_message(event_message(self._msg_id, payload))

    @abstractmethod
    async def _payload(self) -> dict[str, Any]:
        """What is sent of the child."""


class _DaySubscription(_ChildSubscription):
    """Sends the facts of a child's dates each time a read, the memory or the institutions'
    midnight may have changed one; its calendar is read for its dates, the last good read kept."""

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
        self._calendar: CalendarRead | None = None
        self._read_from: AulaCalendarCoordinatorData | None = None
        runtime = entry.runtime_data
        self._remove_listeners.append(runtime.calendar_coordinator.async_add_listener(self.async_send))
        self._remove_listeners.append(runtime.memory.async_listen(self.async_send))
        self._remove_listeners.append(runtime.data_coordinator.async_listen_days(self.async_send))
        self._remove_listeners.append(runtime.data_coordinator.async_subscribe(VACATION_REQUESTS))

    @callback
    def _async_data_updated(self) -> None:
        self.async_send()

    async def _payload(self) -> dict[str, Any]:
        calendar = self._entry.runtime_data.calendar_coordinator.data
        # Another listener of a read, such as the memory's, may send before this one is told of it.
        anew = calendar is not self._read_from and self._child.institution_profile.id in calendar.updated_events_for_listener_keys
        if self._calendar is None or anew:
            read = await async_calendar_read(self._entry, self._child, self._days)
            if read is not None:
                self._calendar, self._read_from = read, calendar
        start, end = self._days
        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": child_days(self._entry.runtime_data, self._current_child(), start, end, self._calendar),
        }


class _WeekSubscription(_ChildSubscription):
    """Sends a child's days each time Aula is read anew for the child, and what the child brings
    and what is ticked each time the standard, a change of it or a tick changes, from the days as
    last read."""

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
        self._generation = 0
        self._remove_listeners.append(entry.runtime_data.calendar_coordinator.async_add_listener(self._async_updated))
        self._remove_listeners.append(entry.runtime_data.packing.async_listen(self.async_send))
        self._remove_listeners.append(entry.runtime_data.memory.async_listen(self.async_send))

    async def _payload(self) -> dict[str, Any]:
        read = self._read
        if read is None:
            generation = self._generation
            read = await async_child_days(self._entry, self._child, self._days)
            # A read Aula was read anew during is sent, but not kept: the next sending reads again.
            if generation == self._generation:
                self._read = read
        runtime = self._entry.runtime_data
        brought = runtime.packing.days(self._child.id, *self._days, read["lessons"] or [])
        lessons = read["lessons"]
        return {
            **read,
            **brought,
            "lessons": None if lessons is None else [_lesson(lesson) for lesson in lessons],
            "tasks": ticked_tasks(runtime.memory, self._child.id, read["tasks"]),
            # What is brought for a lesson is not known while the lessons are not.
            "pack": None if lessons is None else packed_days(runtime.memory, self._child.id, brought["pack"]),
        }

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
            self._generation += 1
            self.async_send()


def _lesson(read: Mapping[str, Any]) -> dict[str, Any]:
    """A lesson as read, with its status as the API names it, whether it is held, whether it is a
    second teacher in another lesson, and its subject's key."""
    status = lesson_status(read["status"])
    return {**read, "status": status, "held": lesson_held(status), "support": is_support(read["title"]), "subject_key": subject_key(read["title"])}


class _PlansSubscription(_ChildSubscription):
    """Sends a child's planned coming and going each time what is kept of it, the child's profile
    or the changes listed change; nothing before it is answered."""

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
        self._remove_listeners.append(entry.runtime_data.data_coordinator.async_listen_days(self.async_send))
        self._remove_listeners.append(unsettled_of(hass).async_listen(self._async_listing_changed))

    @callback
    def _async_data_updated(self) -> None:
        if self._entry.runtime_data.data_coordinator.last_update_success:
            self.async_send()

    @callback
    def _async_listing_changed(self) -> None:
        """Send the days sent last again with the listed changes as they are now, where they changed."""
        if self._sent is not None:
            listed = listing.times_listed(self._hass, self._connection.user, self._child.id)
            self._deliver({**self._sent, "days": [{**day, "listed": listed(date.fromisoformat(day["date"]))} for day in self._sent["days"]]})

    async def _payload(self) -> dict[str, Any]:
        child = self._current_child()
        return plans_answer(self._entry.runtime_data, child, *self._days, listing.times_listed(self._hass, self._connection.user, child.id))


def _midnight(day: date) -> datetime:
    return institution_midnight(day)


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
    read_period: Callable[[datetime, datetime], Awaitable[list[T] | None]],
) -> list[tuple[Days, list[T]]] | None:
    """What the coordinator holds for the part of `days` it read, and what Aula says now for the
    rest, by part; None where Aula could not be read for a part."""
    inside, outside = _split(days, read)
    sources = list[tuple[Days, list[T]]]()
    if inside is not None:
        sources.append((inside, cached()))
    for part in outside:
        try:
            items = await read_period(_midnight(part[0]), _midnight(part[1]))
        except ConfigEntryAuthFailed:
            # Logging in again is asked for already.
            items = None
        if items is None:
            return None
        sources.append((part, items))
    return sources


def _overlaps(start: datetime, end: datetime, days: Days) -> bool:
    first, after = _midnight(days[0]), _midnight(days[1])
    return start < after and (end > first or start >= first)


async def async_calendar_read(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> CalendarRead | None:
    """The events of the child's institution of `days`, the calendar coordinator's where it read
    them and Aula's now for the rest; None where Aula could not be read."""
    coordinator = entry.runtime_data.calendar_coordinator
    institution = child.institution_profile
    sources = await _sources(
        days,
        coordinator.events_read_for(institution),
        lambda: coordinator.get_events(institution),
        lambda start, end: coordinator.get_events_for_interval([institution], start, end),
    )
    if sources is None:
        return None
    # An event lasting days is in each part it overlaps, and is one event of the days still.
    events = {(event.id, event.start_datetime): event for _, items in sources for event in items}
    return CalendarRead(days[0], days[1], list(events.values()))


async def async_child_lessons(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]] | None:
    """The child's lessons from the first day to the day before the last, as the days have them,
    each `status` as Aula tells it; None where Aula could not be read."""
    read = await _async_events(entry, child, days)
    return None if read is None else read[0]


def _not_read(what: str) -> family_actions.AulaError:
    return family_actions.AulaError("cannot_connect", f"Aula could not be read: the {what}", {"error": f"the {what}"})


async def async_lessons_read(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]]:
    """The child's lessons from the first day to the day before the last, each `status` as Aula tells it.

    Raises:
        AulaError: Aula could not be read.
    """
    lessons = await async_child_lessons(entry, child, days)
    if lessons is None:
        raise _not_read("events")
    return lessons


def ticked_tasks(memory: FamilyMemory, child_id: int, tasks: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """The child's weekly plan tasks, each with `done`, whether it is a task and ticked done; None for none read."""
    if tasks is None:
        return None
    ticked = memory.ticked(child_id)
    return [{**task, "done": task["type"] == "task" and task["id"] in ticked} for task in tasks]


def packed_days(memory: FamilyMemory, child_id: int, pack: Mapping[str, list[Any]]) -> dict[str, list[dict[str, Any]]]:
    """What the child brings by its ISO day, each thing with `packed`, whether it is ticked packed that day."""
    days = dict[str, list[dict[str, Any]]]()
    for day, items in pack.items():
        packed = memory.packed(child_id, date.fromisoformat(day))
        days[day] = [{**item, "packed": thing_key(item["name"]) in packed} for item in items]
    return days


def _weeks(days: Days) -> list[date]:
    """The Monday of each week the days meet, in order."""
    monday = days[0] - timedelta(days=days[0].weekday())
    return [monday + timedelta(days=7 * week) for week in range((days[1] - monday + timedelta(days=6)).days // 7)]


def _week_plan(monday: date, tasks: list[dict[str, Any]] | None, supported: bool) -> str | None:
    """The weekly plan of the week from `monday`: published where a task or a note of it is among
    `tasks`, empty where none is, none without weekly plans, and None where they could not be read."""
    if not supported:
        return "none"
    if tasks is None:
        return None
    after = monday + timedelta(days=7)
    return "published" if any(monday <= date.fromisoformat(task["date"]) < after for task in tasks) else "empty"


async def async_child_days(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> dict[str, Any]:
    """The child's lessons, other events, weekly plan tasks and birthdays from the first day to the day before the last.

    A part Aula cannot be read for is None.
    """
    read = await _async_events(entry, child, days)
    lessons, events = (None, None) if read is None else read
    tasks: list[dict[str, Any]] | None = []
    birthdays: list[dict[str, Any]] | None = []
    # The weekly plan widget brings the birthday calendar too.
    week_plan = entry.runtime_data.data_coordinator.weekly_plans_supported()
    weeks = _weeks(days)
    planned: list[dict[str, Any]] | None = None
    if week_plan:
        # Whether a week's plan is published is told by the whole week, though only the days asked for are sent.
        planned = await _async_tasks(entry, child, (weeks[0], weeks[-1] + timedelta(days=7)))
        if planned is None:
            # Where only the rest of the weeks failed, the days asked keep what is held of them.
            held = not _split(days, entry.runtime_data.calendar_coordinator.weekly_plans_read_for(child))[1]
            tasks = await _async_tasks(entry, child, days) if held else None
        else:
            tasks = [task for task in planned if days[0] <= date.fromisoformat(task["date"]) < days[1]]
        birthdays = await _async_birthdays(entry, child, days)
    return {
        "start": days[0].isoformat(),
        "end": days[1].isoformat(),
        "weeks": [{"start": monday.isoformat(), "plan": _week_plan(monday, planned, week_plan)} for monday in weeks],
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
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    coordinator = entry.runtime_data.calendar_coordinator
    institution = child.institution_profile
    sources = await _sources(
        days,
        coordinator.events_read_for(institution),
        lambda: coordinator.get_events(institution),
        lambda start, end: coordinator.get_events_for_interval([institution], start, end),
    )
    if sources is None:
        return None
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
                    "id": event.id,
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
                    "id": event.id,
                    "start": first.isoformat(),
                    "end": after.isoformat(),
                    "all_day": event.all_day,
                    "title": event.title,
                    "type": mapped(CALENDAR_EVENT_TYPE, event.type),
                    "location": location,
                    "occurrence": None if event.occurrence is None else event.occurrence.isoformat(),
                }))
    return (
        [item for _, _, item in sorted(lessons, key=lambda item: (item[0], item[1]))],
        [item for _, _, item in sorted(events, key=lambda item: (item[0], item[1]))],
    )


async def _async_tasks(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]] | None:
    coordinator = entry.runtime_data.calendar_coordinator
    sources = await _sources(
        days,
        coordinator.weekly_plans_read_for(child),
        lambda: coordinator.get_weekly_plans(child),
        lambda start, end: coordinator.get_weekly_plans_for_interval([child], start, end),
    )
    if sources is None:
        return None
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
                        "type": mapped(TASK_TYPE, task.type),
                        "title": task.title,
                        "content": task.content,
                        "subject": task.pill,
                        "subject_key": subject_key(task.pill) or None,
                        "group": task.group,
                        "author": task.author,
                    }))
    return [item for _, item in sorted(tasks, key=lambda item: item[0])]


async def _async_birthdays(entry: AulaConfigEntry, child: AulaChildProfile, days: Days) -> list[dict[str, Any]] | None:
    coordinator = entry.runtime_data.calendar_coordinator
    sources = await _sources(
        days,
        coordinator.birthdays_read_for(child),
        lambda: coordinator.get_birthdays(child),
        lambda start, end: coordinator.get_birthdays_for_interval([child], start, end),
    )
    if sources is None:
        return None
    birthdays = list[tuple[date, str]]()
    for (first, after), items in sources:
        for birthday in items:
            for year in range(first.year, after.year + 1):
                day = celebrated_on(birthday, year)
                if first <= day < after:
                    birthdays.append((day, birthday.full_name))
    return [{"date": day.isoformat(), "name": name} for day, name in sorted(birthdays)]
