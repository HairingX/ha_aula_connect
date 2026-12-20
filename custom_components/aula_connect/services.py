"""The integration's actions: what the websocket API reads, answered as the user calling may see it;
what a guardian does in Aula, each sent once, when it is called, and answering what its websocket
command answers; the changes to what is brought; and, for an administrator, reading one method of
Aula's API with who someone is replaced, and a probe of the services Aula's widgets log in to.

An action about a child names it by its device, and several children by their devices, all of one
login; an action about a login names it by its config entry."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol, cast

import probatio
from aula_connect.api.aula_errors import MethodRefusedError
from aula_connect.api.models.module import EVENT_ANSWERS, PARTICIPANTS_MAX, AulaChildProfile
from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_get_config_entry, async_get_device_and_config_entry
from homeassistant.helpers.typing import VolDictType

from . import access, family_actions, listing, pictures
from .aula_data import AulaConfigEntry
from .const import DOMAIN
from .devices import device_child
from .diagnostics import pseudonym_key
from .family_actions import AulaSideError, FamilyActionError, InvalidError, NotFoundError
from .packing import CHANGE_KINDS, MAX_PACK_CHANGES, WHERE_KINDS
from .enums import REPEAT
from .presence_plans import PLAN_SCOPES, PLAN_TYPES
from .redact import error_text
from .unsettled import declared
from .websocket_api import (
    KINDS,
    MAX_ANSWERED_DAYS,
    MAX_CHILDREN,
    MAX_THREADS,
    EXIT_WITH,
    ICON,
    PACK_TEXT,
    PICKUP_NAME,
    PLAN_COMMENT,
    REPLY_TEXT,
    TEXT_ID,
    THING,
    VACATION_COMMENT,
    VACATION_REQUEST_COMMENT,
    async_days,
    async_lessons_read,
    child_for,
    check_unsettled,
    last_day,
    not_boolean,
    packed_days,
    send_change,
)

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
PAGE = probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=0))
"""A page of a list, 0 the first: of an album's pictures and videos, or of the threads, the newest."""
DEVICES = probatio.All(cv.ensure_list, [cv.string], probatio.Length(min=1, max=MAX_CHILDREN))
"""The devices of the children one change applies to."""
PARTICIPANTS = probatio.All(not_boolean, probatio.Coerce(int), probatio.Range(min=0, max=PARTICIPANTS_MAX))
"""How many adults, or children, an answer says come."""
CLOCK = probatio.Any(None, cv.time)
"""A time of day, or none."""
PLAN_TEXT = probatio.Any(None, probatio.All(cv.string, PLAN_COMMENT))
"""A comment of a day's plan, or of its spare time activity, or none."""
PACK_CHANGES = probatio.All(
    [
        {
            probatio.Required("kind"): probatio.In(CHANGE_KINDS),
            probatio.Required("where"): {
                probatio.Required("kind"): probatio.In(WHERE_KINDS),
                probatio.Optional("name"): probatio.Any(None, probatio.All(cv.string, PACK_TEXT)),
            },
            probatio.Optional("thing"): probatio.Any(None, probatio.All(cv.string, PACK_TEXT)),
            probatio.Optional("replaces"): probatio.Any(None, probatio.All(cv.string, PACK_TEXT)),
            probatio.Optional("icon"): probatio.Any(None, probatio.All(cv.string, ICON)),
        }
    ],
    probatio.Length(min=1, max=MAX_PACK_CHANGES),
)
"""Changes of what is brought, each as the websocket command takes it."""
REPEAT_FIELD: VolDictType = {
    probatio.Optional("repeat", default="never"): probatio.In(list(REPEAT)),
    probatio.Optional("repeat_end"): probatio.Any(None, cv.date),
}


def _of_entry(fields: VolDictType) -> probatio.Schema:
    """The schema of an action about a login, with its further fields."""
    return probatio.Schema({probatio.Required("config_entry_id"): cv.string, **fields})


def _of_child(fields: VolDictType) -> probatio.Schema:
    """The schema of an action about one child, named by its device, with its further fields."""
    return probatio.Schema({probatio.Required("device_id"): cv.string, **fields})


def _of_children(fields: VolDictType) -> probatio.Schema:
    """The schema of an action about children of one login, named by their devices, with its further fields."""
    return probatio.Schema({probatio.Required("device_id"): DEVICES, **fields})


def _of_entry_and_child(fields: VolDictType) -> probatio.Schema:
    """The schema of an action about a login, and one of its children where a device is given."""
    return _of_entry({probatio.Optional("device_id"): probatio.Any(None, cv.string), **fields})


@dataclass(frozen=True)
class Called:
    """An action called: the login it acts through, the user calling, None for an automation, the
    children its devices name, in their order, and its fields as its schema validated them."""

    entry: AulaConfigEntry
    user: User | None
    children: list[AulaChildProfile]
    data: Mapping[str, Any]

    @property
    def child(self) -> AulaChildProfile | None:
        """The child the action names, the first where it names several; None where it names none."""
        return self.children[0] if self.children else None


type Work = Callable[[HomeAssistant, Called], Awaitable[ServiceResponse]]
"""What an action does once its login, its children and the user calling are known, and what it responds."""


@dataclass(frozen=True)
class Action:
    """An action: what it does, its fields, the right it takes, None for none, and whether it responds."""

    work: Work
    schema: probatio.Schema
    right: str | None
    supports: SupportsResponse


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


def _login(hass: HomeAssistant, config_entry_id: str) -> AulaConfigEntry:
    """The loaded login `config_entry_id` names.

    Raises:
        ServiceValidationError: It is unknown, another integration's or not loaded, as Home
            Assistant tells it.
    """
    return cast(AulaConfigEntry, async_get_config_entry(hass, DOMAIN, config_entry_id))


def _child_of_device(hass: HomeAssistant, device_id: str) -> tuple[AulaConfigEntry, AulaChildProfile]:
    """The login and the child whose device `device_id` is.

    Raises:
        ServiceValidationError: The device is unknown, a login's own, of another integration, or of
            a login not loaded, as Home Assistant tells it.
        NotFoundError: The device is no child's device of its login, or is disabled.
    """
    device, config_entry = async_get_device_and_config_entry(hass, DOMAIN, device_id, include_main_devices=False)
    entry = cast(AulaConfigEntry, config_entry)
    child_id = device_child(device, entry.entry_id)
    if child_id is None:
        raise NotFoundError("device_not_child", "No child's device", {"device_id": device_id})
    return entry, family_actions.entry_child(hass, entry.runtime_data, child_id)


def _target(hass: HomeAssistant, data: Mapping[str, Any]) -> tuple[AulaConfigEntry, list[AulaChildProfile]]:
    """The login an action acts through and the children its devices name, each once, in their order.

    Raises:
        ServiceValidationError: The config entry is unknown, another integration's or not loaded,
            as Home Assistant tells it.
        NotFoundError: A device names a child of another login.
    """
    devices = data.get("device_id")
    named = [_child_of_device(hass, device) for device in ([] if devices is None else [devices] if isinstance(devices, str) else devices)]
    entry = _login(hass, data["config_entry_id"]) if "config_entry_id" in data else named[0][0]
    children = dict[int, AulaChildProfile]()
    for login, child in named:
        if login.entry_id != entry.entry_id:
            raise NotFoundError("child_not_found", "No such child", {"child_id": str(child.id)})
        children.setdefault(child.id, child)
    return entry, list(children.values())


def _handler(hass: HomeAssistant, action: Action) -> Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]:
    """What does `action` when it is called, as the user calling, where its right is theirs."""

    async def handle(call: ServiceCall) -> ServiceResponse:
        user = await _caller(hass, call)
        try:
            entry, children = _target(hass, call.data)
            if action.right is not None:
                access.require(hass, entry, user, action.right)
            return await action.work(hass, Called(entry, user, children, call.data))
        except FamilyActionError as err:
            raise _raised(err) from None

    return handle


def _sent(command: str) -> Action:
    """The action that sends the change `command` names once, with its right, responding with what it answers."""

    async def work(hass: HomeAssistant, called: Called) -> ServiceResponse:
        given = {name: value for name, value in called.data.items() if name not in ("config_entry_id", "device_id")}
        devices = called.data.get("device_id")
        if isinstance(devices, list):
            given["child_ids"] = [child.id for child in called.children]
        elif called.child is not None:
            given["child_id"] = called.child.id
        return await send_change(hass, called.entry, command, given, None if called.user is None else called.user.id)

    return Action(work, SCHEMAS[command], declared(command).right, SupportsResponse.OPTIONAL)


def _read(work: Work, schema: probatio.Schema, right: str | None = None) -> Action:
    """An action that only reads, with its right."""
    return Action(work, schema, right, SupportsResponse.ONLY)


def _sees_unread(hass: HomeAssistant, called: Called) -> bool:
    return access.sees_unread(hass, called.entry, called.user)


def _child(called: Called) -> AulaChildProfile:
    """The one child an action about a child names, which its schema requires."""
    return called.children[0]


SCHEMAS: dict[str, probatio.Schema] = {
    "sick/report": _of_child({}),
    "sick/undo": _of_child({}),
    "vacation/create": _of_children(
        {
            probatio.Required("start"): cv.date,
            probatio.Required("end"): cv.date,
            probatio.Optional("comment"): probatio.Any(None, probatio.All(cv.string, VACATION_COMMENT)),
        }
    ),
    "vacation/delete": _of_entry({probatio.Required("vacation_id"): AULA_ID}),
    "vacation_request/answer": _of_child(
        {
            probatio.Required("vacation_request_id"): AULA_ID,
            probatio.Required("days"): probatio.All(
                [
                    {
                        probatio.Required("date"): cv.date,
                        probatio.Required("is_coming"): cv.boolean,
                        probatio.Optional("entry"): CLOCK,
                        probatio.Optional("exit"): CLOCK,
                    }
                ],
                probatio.Length(min=1, max=MAX_ANSWERED_DAYS),
            ),
            probatio.Optional("comment"): probatio.Any(None, probatio.All(cv.string, VACATION_REQUEST_COMMENT)),
        }
    ),
    "thread/reply": _of_entry_and_child(
        {
            probatio.Required("thread_id"): AULA_ID,
            probatio.Required("text"): probatio.All(cv.string, REPLY_TEXT),
            probatio.Optional("page"): probatio.Any(None, PAGE),
        }
    ),
    "thread/mark_read": _of_entry({probatio.Required("thread_id"): AULA_ID, probatio.Optional("page"): probatio.Any(None, PAGE)}),
    "thread/mark_unread": _of_entry({probatio.Required("thread_id"): AULA_ID, probatio.Optional("page"): probatio.Any(None, PAGE)}),
    "post/mark_seen": _of_entry({probatio.Required("post_id"): AULA_ID}),
    "album/mark_seen": _of_entry({probatio.Required("album_id"): AULA_ID}),
    "notification/clear": _of_entry({probatio.Optional("kind"): probatio.Any(None, probatio.In(KINDS))}),
    "plan/save": _of_child(
        {
            probatio.Required("date"): cv.date,
            probatio.Optional("exit_type"): probatio.Any(None, probatio.In(list(PLAN_TYPES))),
            probatio.Optional("entry"): CLOCK,
            probatio.Optional("exit"): CLOCK,
            probatio.Optional("exit_with"): probatio.Any(None, probatio.All(cv.string, EXIT_WITH)),
            probatio.Optional("self_decider_start"): CLOCK,
            probatio.Optional("self_decider_end"): CLOCK,
            probatio.Optional("comment"): PLAN_TEXT,
            probatio.Optional("spare_time"): probatio.Any(
                None, {probatio.Optional("start"): CLOCK, probatio.Optional("end"): CLOCK, probatio.Optional("comment"): PLAN_TEXT}
            ),
            **REPEAT_FIELD,
            probatio.Optional("scope"): probatio.Any(None, probatio.In(list(PLAN_SCOPES))),
        }
    ),
    "plan/repeat/delete": _of_child({probatio.Required("plan_id"): AULA_ID, probatio.Required("date"): cv.date}),
    "pickup/create": _of_children({probatio.Required("name"): probatio.All(cv.string, PICKUP_NAME)}),
    "pickup/delete": _of_entry({probatio.Required("pickup_id"): AULA_ID}),
    "event/answer": _of_entry(
        {
            probatio.Required("event_id"): AULA_ID,
            probatio.Required("answer"): probatio.In(list(EVENT_ANSWERS)),
            probatio.Optional("occurrence"): probatio.Any(None, cv.date),
            probatio.Optional("adult_count"): probatio.Any(None, PARTICIPANTS),
            probatio.Optional("child_count"): probatio.Any(None, PARTICIPANTS),
        }
    ),
    "meeting/book": _of_child({probatio.Required("event_id"): AULA_ID, probatio.Required("slot_id"): AULA_ID, probatio.Required("index"): INDEX}),
    "meeting/move": _of_child({probatio.Required("event_id"): AULA_ID, probatio.Required("slot_id"): AULA_ID, probatio.Required("index"): INDEX}),
    "meeting/decline": _of_child(
        {
            probatio.Required("event_id"): AULA_ID,
            probatio.Optional("slot_id"): probatio.Any(None, AULA_ID),
            probatio.Optional("index"): probatio.Any(None, INDEX),
        }
    ),
}
"""The schema of each action that sends a change to Aula, by its command without "aula_connect/"."""

CHANGING: dict[str, str] = {
    "report_sick": "sick/report",
    "undo_sick": "sick/undo",
    "add_vacation": "vacation/create",
    "delete_vacation": "vacation/delete",
    "answer_vacation_request": "vacation_request/answer",
    "reply_to_thread": "thread/reply",
    "mark_thread_read": "thread/mark_read",
    "mark_thread_unread": "thread/mark_unread",
    "mark_post_seen": "post/mark_seen",
    "mark_album_seen": "album/mark_seen",
    "clear_notifications": "notification/clear",
    "save_plan": "plan/save",
    "delete_plan_repeat": "plan/repeat/delete",
    "add_pickup": "pickup/create",
    "delete_pickup": "pickup/delete",
    "answer_event": "event/answer",
    "book_meeting_time": "meeting/book",
    "move_meeting_time": "meeting/move",
    "decline_meeting": "meeting/decline",
}
"""Each action that sends a change to Aula, and the change it sends, by its command without "aula_connect/"."""


async def _check_sick_report(hass: HomeAssistant, called: Called) -> ServiceResponse:
    return await family_actions.check_sick_report(hass, called.entry.runtime_data, _child(called))


async def _days(_: HomeAssistant, called: Called) -> ServiceResponse:
    return await async_days(called.entry, _child(called), called.data["start"], called.data["end"])


async def _child_answer(hass: HomeAssistant, called: Called) -> ServiceResponse:
    return child_for(hass, called.entry, _child(called), called.user)


async def _event(hass: HomeAssistant, called: Called) -> ServiceResponse:
    data = called.data
    return {"event": await family_actions.event(hass, called.entry.runtime_data, data["event_id"], called.child, data.get("occurrence"))}


def _unlinked(attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The attachments without Aula's links, which Home Assistant would keep in a trace on disk."""
    return [{**attachment, "url": None, "thumbnail": None} for attachment in attachments]


def _unlinked_post(post: dict[str, Any]) -> dict[str, Any]:
    return {**post, "attachments": _unlinked(post["attachments"])}


async def _posts(hass: HomeAssistant, called: Called) -> ServiceResponse:
    answer = await family_actions.fresh_posts(called.entry.runtime_data, _sees_unread(hass, called))
    return {**answer, "posts": [_unlinked_post(post) for post in answer["posts"]]}


async def _post(hass: HomeAssistant, called: Called) -> ServiceResponse:
    answer = await family_actions.post(hass, called.entry.runtime_data, called.data["post_id"], _sees_unread(hass, called))
    return {**answer, "post": _unlinked_post(answer["post"])}


async def _albums(hass: HomeAssistant, called: Called) -> ServiceResponse:
    runtime = called.entry.runtime_data
    answer = await family_actions.fresh_albums(runtime, _sees_unread(hass, called))
    return pictures.albums_shown(hass, runtime, answer, pictures.caller_token(hass, called.user))


async def _album(hass: HomeAssistant, called: Called) -> ServiceResponse:
    data, runtime = called.data, called.entry.runtime_data
    answer = await family_actions.album(hass, runtime, data["album_id"], data["page"], _sees_unread(hass, called))
    return pictures.album_shown(hass, runtime, answer, pictures.caller_token(hass, called.user), video_files=False)


async def _media(hass: HomeAssistant, called: Called) -> ServiceResponse:
    runtime = called.entry.runtime_data
    answer = await family_actions.media(hass, runtime, called.data["media_id"], _sees_unread(hass, called))
    return pictures.media_shown(hass, runtime, answer, pictures.caller_token(hass, called.user))


async def _threads(hass: HomeAssistant, called: Called) -> ServiceResponse:
    """The threads about the child named, with the right to reply; else the newest, or a page of
    them further back, with the right to read the messages.

    Raises:
        InvalidError: A page is asked for a child, or threads by id without one.
    """
    entry, user, unread = called.entry, called.user, _sees_unread(hass, called)
    page: int | None = called.data.get("page")
    if (called.child is not None and page is not None) or (called.child is None and called.data["thread_ids"]):
        raise InvalidError("threads_child_or_page", "Threads are read for a child or by page")
    if called.child is not None:
        access.require(hass, entry, user, "messages_reply")
        readable = "messages_read" in access.rights(hass, entry, user)
        return await family_actions.threads(hass, entry.runtime_data, called.child, unread, readable, called.data["thread_ids"])
    access.require(hass, entry, user, "messages_read")
    if page is not None:
        return await family_actions.thread_page(hass, entry.runtime_data, page, unread)
    return family_actions.message_threads(hass, entry.runtime_data, unread)


async def _thread(hass: HomeAssistant, called: Called) -> ServiceResponse:
    data = called.data
    answer = await family_actions.thread_messages(hass, called.entry.runtime_data, data["thread_id"], _sees_unread(hass, called), data.get("page"))
    shown: dict[str, Any] = {**answer, "messages": [{**message, "attachments": _unlinked(message["attachments"])} for message in answer["messages"]]}
    return shown


async def _opening_hours(hass: HomeAssistant, called: Called) -> ServiceResponse:
    data = called.data
    return await family_actions.opening_hours(hass, called.entry.runtime_data, _child(called), data["start"], data["end"])


async def _vacations(hass: HomeAssistant, called: Called) -> ServiceResponse:
    return await family_actions.vacations(hass, called.entry.runtime_data, _child(called))


async def _vacation_requests(hass: HomeAssistant, called: Called) -> ServiceResponse:
    return await family_actions.vacation_requests(hass, called.entry.runtime_data, _child(called))


async def _notifications(_: HomeAssistant, called: Called) -> ServiceResponse:
    return family_actions.unread_items(called.entry.runtime_data)


async def _packing(_: HomeAssistant, called: Called) -> ServiceResponse:
    entry, child = called.entry, _child(called)
    day: date = called.data["date"]
    after = day + timedelta(days=1)
    found = entry.runtime_data.packing.days(child.id, day, after, await async_lessons_read(entry, child, (day, after)))
    answer: dict[str, Any] = {
        "date": day.isoformat(),
        "pack": packed_days(entry.runtime_data.memory, child.id, found["pack"])[day.isoformat()],
        "changes": found["changes"],
    }
    return answer


async def _plans(hass: HomeAssistant, called: Called) -> ServiceResponse:
    child = _child(called)
    return await family_actions.plans(called.entry.runtime_data, child, called.data["start"], called.data["end"], listing.times_listed(hass, called.user, child.id))


async def _plan_overlap(hass: HomeAssistant, called: Called) -> ServiceResponse:
    data = called.data
    repeat = REPEAT[data["repeat"]]
    return await family_actions.plan_overlap(hass, called.entry.runtime_data, _child(called), data["date"], repeat, last_day(data.get("repeat_end")))


async def _go_home_with(hass: HomeAssistant, called: Called) -> ServiceResponse:
    return await family_actions.go_home_with(hass, called.entry.runtime_data, _child(called))


def _author(called: Called) -> str | None:
    return None if called.user is None else called.user.name


async def _add_pack_change(_: HomeAssistant, called: Called) -> ServiceResponse:
    data = called.data
    end: date | None = data.get("end")
    children = [child.id for child in called.children]
    changes = called.entry.runtime_data.packing.async_add_many(children, data["start"], last_day(end), data["changes"], _author(called))
    answer: dict[str, Any] = {"changes": changes}
    return answer


async def _update_pack_standard(_: HomeAssistant, called: Called) -> ServiceResponse:
    called.entry.runtime_data.packing.async_update_standard([child.id for child in called.children], called.data["changes"])
    return {}


async def _set_pack_thing_icon(_: HomeAssistant, called: Called) -> ServiceResponse:
    answer: dict[str, Any] = {"thing": called.entry.runtime_data.packing.async_set_icon(called.data["thing"], called.data["icon"])}
    return answer


async def _delete_pack_change(_: HomeAssistant, called: Called) -> ServiceResponse:
    called.entry.runtime_data.packing.async_delete(called.data["change_id"])
    return {}


async def _probe_widgets(hass: HomeAssistant, called: Called) -> ServiceResponse:
    return await family_actions.probe_widgets(hass, called.entry.runtime_data, called.data["reads"])


def _packing_change(work: Work, schema: probatio.Schema) -> Action:
    """An action that changes what is brought, which nothing of goes to Aula, responding where asked."""
    return Action(work, schema, "pack_changes", SupportsResponse.OPTIONAL)


ACTIONS: dict[str, Action] = {
    **{action: _sent(command) for action, command in CHANGING.items()},
    "add_pack_change": _packing_change(
        _add_pack_change,
        _of_children(
            {
                probatio.Required("start"): cv.date,
                probatio.Optional("end"): probatio.Any(None, cv.date),
                probatio.Required("changes"): PACK_CHANGES,
            }
        ),
    ),
    "update_pack_standard": _packing_change(_update_pack_standard, _of_children({probatio.Required("changes"): PACK_CHANGES})),
    "set_pack_thing_icon": _packing_change(
        _set_pack_thing_icon,
        _of_entry(
            {
                probatio.Required("thing"): probatio.All(cv.string, THING),
                probatio.Optional("icon", default=None): probatio.Any(None, probatio.All(cv.string, ICON)),
            }
        ),
    ),
    "delete_pack_change": _packing_change(_delete_pack_change, _of_entry({probatio.Required("change_id"): probatio.All(cv.string, TEXT_ID)})),
    "check_sick_report": _read(_check_sick_report, _of_child({}), "sick_reports"),
    "get_event": _read(_event, _of_entry_and_child({probatio.Required("event_id"): AULA_ID, probatio.Optional("occurrence"): probatio.Any(None, cv.date)})),
    "get_posts": _read(_posts, _of_entry({}), "news_read"),
    "get_post": _read(_post, _of_entry({probatio.Required("post_id"): AULA_ID}), "news_read"),
    "get_albums": _read(_albums, _of_entry({}), "gallery_read"),
    "get_album": _read(_album, _of_entry({probatio.Required("album_id"): AULA_ID, probatio.Optional("page", default=0): PAGE}), "gallery_read"),
    "get_media": _read(_media, _of_entry({probatio.Required("media_id"): AULA_ID}), "gallery_read"),
    "get_threads": _read(
        _threads,
        _of_entry_and_child(
            {
                probatio.Optional("page"): probatio.Any(None, PAGE),
                probatio.Optional("thread_ids", default=list): probatio.All([AULA_ID], probatio.Length(max=MAX_THREADS)),
            }
        ),
    ),
    "get_thread": _read(_thread, _of_entry({probatio.Required("thread_id"): AULA_ID, probatio.Optional("page"): probatio.Any(None, PAGE)}), "messages_read"),
    "get_days": _read(_days, _of_child({probatio.Required("start"): cv.date, probatio.Required("end"): cv.date})),
    "get_child": _read(_child_answer, _of_child({})),
    "get_opening_hours": _read(_opening_hours, _of_child({probatio.Required("start"): cv.date, probatio.Required("end"): cv.date})),
    "get_vacations": _read(_vacations, _of_child({})),
    "get_vacation_requests": _read(_vacation_requests, _of_child({})),
    "get_notifications": _read(_notifications, _of_entry({}), "unread"),
    "get_packing": _read(_packing, _of_child({probatio.Required("date"): cv.date})),
    "get_plans": _read(_plans, _of_child({probatio.Required("start"): cv.date, probatio.Required("end"): cv.date})),
    "get_plan_overlap": _read(_plan_overlap, _of_child({probatio.Required("date"): cv.date, **REPEAT_FIELD}), "presence_plans"),
    "get_go_home_with": _read(_go_home_with, _of_child({}), "presence_plans"),
}
"""Every action of the family's, by its name: those that send a change to Aula, those that change
what is brought, and those that read."""

PROBE_WIDGETS = _read(_probe_widgets, _of_entry({probatio.Optional("reads", default=list): [cv.string]}))
CHECK_CHANGE_SCHEMA = probatio.Schema({probatio.Required("unsettled_id"): probatio.All(cv.string, TEXT_ID)})


def async_register_services(hass: HomeAssistant) -> None:
    """Register the actions, each as the entry's rights let the user calling, or an automation;
    reading Aula as it answers and probing the services of its widgets for an administrator alone."""

    async def read(call: ServiceCall) -> ServiceResponse:
        entry = _login(hass, call.data["config_entry_id"])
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

    async def check(call: ServiceCall) -> ServiceResponse:
        try:
            return await check_unsettled(hass, await _caller(hass, call), call.data["unsettled_id"])
        except FamilyActionError as err:
            raise _raised(err) from None

    actions = _actions(hass)
    for name, action in ACTIONS.items():
        actions.async_register(DOMAIN, name, _handler(hass, action), action.schema, action.supports)
    actions.async_register(DOMAIN, "check_change", check, CHECK_CHANGE_SCHEMA, SupportsResponse.ONLY)
    actions.async_register(DOMAIN, "read", _for_an_administrator(hass, read), READ_SCHEMA, SupportsResponse.ONLY)
    probe = _for_an_administrator(hass, _handler(hass, PROBE_WIDGETS))
    actions.async_register(DOMAIN, "probe_widgets", probe, PROBE_WIDGETS.schema, SupportsResponse.ONLY)


def _actions(hass: HomeAssistant) -> _Actions:
    return hass.services
