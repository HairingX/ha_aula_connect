"""The changes sent to Aula through any entry until they are settled - out, gone out without
telling whether they were done, or found done or not done a minute ago - and what became of the
requests that sent them, kept in one private store for every entry."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any, NotRequired, TypedDict, cast

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.ulid import ulid_now

from .clash import Touch, about, clash, past, touches
from .const import DOMAIN, INSTITUTION_ZONE, institution_today
from .midnight import async_track_midnight

_LOGGER = logging.getLogger(__name__)

KEPT_DAYS = 7
"""How many days a change is kept unsettled before it is no longer kept."""

SAVE_DELAY = 1.0
"""Seconds a change of status waits before it is written, so that several are written at once."""

SETTLED_STAY = 60.0
"""Seconds a settled change stays listed, done or not done, so that every subscriber is told the outcome."""

OUTCOMES_KEPT = timedelta(hours=24)
"""How long what became of a request, and of a change settled, is kept."""

_NOT_ARGUMENTS = frozenset({"id", "type", "entry_id", "config_entry_id", "change", "request_key"})


class Status(StrEnum):
    """Where a listed change is."""

    SENDING = "sending"
    """Sent, and Aula's answer not yet come."""
    UNKNOWN = "unknown"
    """Gone out without a good answer, and not told done or not."""
    CHECKING = "checking"
    """Being read back."""
    DONE = "done"
    """Settled: found done, for the minute it stays."""
    NOT_DONE = "not_done"
    """Settled: found not done, for the minute it stays."""


OPEN = frozenset({Status.SENDING, Status.UNKNOWN, Status.CHECKING})
"""The statuses of a change not yet settled, which holds back what is the same or clashes."""


class Unsettled(TypedDict):
    """A change sent to Aula and listed until it is settled.

    `command` is its command without "aula_connect/"; `arguments` those it was sent with but the
    message's id, type and key of the user's call, with the entry's; `request_key` the key of the
    user's call that sent it, as `kept_key` makes it, None for none; `children` those it is a change of in Aula, none for a change of the login's own;
    `about` what it is about, for placing it; `title` what Aula calls what it changes, where making
    it ready read that, else None; `touches` what it alters in Aula; `same` what it does, equal for
    two changes that do the same; `baseline` what its check holds to that was read before it was
    sent, None for nothing; `parts` what a read back found of each child, `done` or `not_done`, by
    the child's id as text; and `settled`, when it was settled, None until it is.
    """

    id: str
    request_key: str | None
    command: str
    arguments: dict[str, Any]
    user_id: str | None
    sent: str
    status: str
    children: list[int]
    about: dict[str, Any]
    title: str | None
    touches: list[Touch]
    same: str
    baseline: dict[str, Any] | None
    parts: dict[str, str]
    settled: str | None


class Outcome(TypedDict):
    """What became of a request: when; what it answered, where it was done; the error it answered,
    where it was not, with its websocket code, text, translation key and placeholders; the listed
    change it is, or that refused it, with whether that one is the same change; and what it was
    sent with."""

    at: str
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    unsettled_id: str | None
    same: bool
    digest: NotRequired[str]
    """What tells the command and the arguments the request was sent with apart."""


class Settled(TypedDict):
    """When a listed change was settled, and as what: `done` or `not_done`."""

    at: str
    result: str


class _Saved(TypedDict):
    changes: list[dict[str, Any]]
    requests: NotRequired[dict[str, Outcome]]
    settled: NotRequired[dict[str, Settled]]


class WriteFailedError(HomeAssistantError):
    """The unsettled changes could not be written."""


class _Store(Store[_Saved]):
    """A store that tells whether its last write failed, as Home Assistant's only logs it."""

    failed: Exception | None = None

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        # Home Assistant's annotation of it leaves a type unknown to a strict check, a bare `dict`;
        # it is taken by name, with the type it has.
        write: Callable[[dict[str, Any]], Awaitable[None]] = getattr(super(), "_async_write_data")
        try:
            await write(data)
        except Exception as err:
            self.failed = err
            raise
        self.failed = None

    async def _async_migrate_func(self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]) -> _Saved:
        if old_major_version == 1:
            return cast(_Saved, unlisted(migrated(old_data)))
        if old_major_version == STORE_VERSION and old_minor_version < STORE_MINOR_VERSION:
            return cast(_Saved, unlisted(renamed(old_data) if old_minor_version < 2 else old_data))
        # Home Assistant then keeps what another minor version of this major version kept, as it is.
        raise NotImplementedError


UNSETTLED: HassKey[UnsettledChanges] = HassKey(f"{DOMAIN}_unsettled")
"""Where Home Assistant holds the unsettled changes of every entry."""


def unsettled_of(hass: HomeAssistant) -> UnsettledChanges:
    """The unsettled changes of every entry, once `async_set_up` has read them."""
    return hass.data[UNSETTLED]


async def async_set_up(hass: HomeAssistant) -> None:
    """Read the unsettled changes of every entry, and leave out those over each midnight until
    Home Assistant stops."""
    changes = UnsettledChanges(hass)
    await changes.async_load()
    stop = changes.async_follow()

    @callback
    def stopping(_: Event) -> None:
        stop()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stopping)
    hass.data[UNSETTLED] = changes


async def async_forget_own(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the store the entry `entry_id` kept its unsettled changes in on its own, unread."""
    await Store[_Saved](hass, 1, f"{DOMAIN}.unsettled.{entry_id}", private=True).async_remove()


def kept_key(user_id: str, request_key: str) -> str:
    """What a user's call is kept by: the user sending it and their key of it, as a user's keys are
    their own."""
    return f"{user_id}\n{request_key}"


type _Same = Callable[[str, dict[str, Any], date], list[Any]]
"""What a change does in Aula, from its command, its arguments as kept and the day it is sent,
whichever login sends it."""


def _trimmed(text: Any) -> str:
    return str(text or "").strip()


def _arguments(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    """What the change's own arguments tell, without those given empty and the thread's page."""
    own = {name: value for name, value in arguments.items() if name not in _NOT_ARGUMENTS | {"page"} and value not in (None, "")}
    return [command, own]


def _reply(_: str, arguments: dict[str, Any], __: date) -> list[Any]:
    return ["reply", arguments.get("thread_id"), _trimmed(arguments.get("text"))]


def _thread(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("thread_id")]


def _sick(command: str, arguments: dict[str, Any], day: date) -> list[Any]:
    return [command, arguments.get("child_id"), day.isoformat()]


def _vacation_add(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    children = sorted(arguments.get("child_ids") or [])
    return [command, children, arguments.get("start"), arguments.get("end"), _trimmed(arguments.get("comment"))]


def _vacation_delete(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("vacation_id")]


def _request_answer(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    answer: list[Any] = [arguments.get("days"), _trimmed(arguments.get("comment"))]
    return [command, arguments.get("vacation_request_id"), arguments.get("child_id"), answer]


_PLAN = ("exit_type", "entry", "exit", "exit_with", "self_decider_start", "self_decider_end", "repeat_end")


def _plan_save(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    spare: dict[str, Any] | None = arguments.get("spare_time")
    if spare is not None:
        spare = {**spare, "comment": _trimmed(spare.get("comment"))}
    scope = arguments.get("scope")
    # A single day of a series is saved as not repeating, with the series' own end, whatever repeat
    # and end are sent with it.
    alone = scope == "day"
    plan = [None if alone and name == "repeat_end" else arguments.get(name) for name in _PLAN]
    what = [command, arguments.get("child_id"), arguments.get("date"), plan, _trimmed(arguments.get("comment")), spare]
    what.append("never" if alone else arguments.get("repeat") or "never")
    return what if scope is None else [*what, scope]


def _plan_delete_repeat(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("child_id"), arguments.get("plan_id"), arguments.get("date")]


def _pickup_add(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, sorted(arguments.get("child_ids") or []), " ".join(str(arguments.get("name") or "").split())]


def _pickup_delete(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("pickup_id")]


def _event_answer(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    numbers = [arguments.get("adult_count"), arguments.get("child_count")]
    return [command, arguments.get("event_id"), arguments.get("occurrence"), arguments.get("answer"), numbers]


def _meeting(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("event_id"), arguments.get("child_id"), arguments.get("slot_id"), arguments.get("index")]


def _decline(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("event_id"), arguments.get("child_id")]


def _clear(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("kind")]


def _seen(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("post_id"), arguments.get("album_id")]


@dataclass(frozen=True)
class Declared:
    """What a change sent to Aula is: a change of the child's in Aula - its presence, its
    vacations, its time in a meeting - the same whichever guardian's login sends it, or one of the
    login's own - its threads, its notifications, the guardian's answer - which is not; what tells
    what it does, everything its read back compares, without the routing hints, such as a thread's
    page; and the right it takes."""

    child: bool
    same: _Same
    right: str


DECLARED: dict[str, Declared] = {
    "sick/report": Declared(True, _sick, "sick_reports"),
    "sick/undo": Declared(True, _sick, "sick_reports"),
    "vacation/create": Declared(True, _vacation_add, "vacations"),
    "vacation/delete": Declared(True, _vacation_delete, "vacations"),
    "vacation_request/answer": Declared(True, _request_answer, "vacation_requests"),
    "plan/save": Declared(True, _plan_save, "presence_plans"),
    "plan/repeat/delete": Declared(True, _plan_delete_repeat, "presence_plans"),
    "pickup/create": Declared(True, _pickup_add, "presence_plans"),
    "pickup/delete": Declared(True, _pickup_delete, "presence_plans"),
    "meeting/book": Declared(True, _meeting, "event_answers"),
    "meeting/move": Declared(True, _meeting, "event_answers"),
    "meeting/decline": Declared(True, _decline, "event_answers"),
    "thread/reply": Declared(False, _reply, "messages_reply"),
    "thread/mark_read": Declared(False, _thread, "messages_mark_read"),
    "thread/mark_unread": Declared(False, _thread, "messages_mark_read"),
    "event/answer": Declared(False, _event_answer, "event_answers"),
    "post/mark_seen": Declared(False, _seen, "news_seen"),
    "album/mark_seen": Declared(False, _seen, "gallery_seen"),
    "notification/clear": Declared(False, _clear, "clear_notifications"),
}
"""Each change sent to Aula, by its command without "aula_connect/"."""

_OWN = Declared(False, _arguments, "")
"""A change not declared: the login's own, doing what its own arguments tell, which no right lets."""

DAY_BOUND = frozenset({"sick/report", "sick/undo"})
"""The changes that can be read back on the day they are sent alone, as Aula tells only today's
presence."""


def declared(command: str) -> Declared:
    """What the change `command` is."""
    return DECLARED.get(command, _OWN)


def _named_children(arguments: Mapping[str, Any]) -> list[int]:
    """The children a change's `arguments` name, none where they name none."""
    if "child_ids" in arguments:
        return sorted(arguments["child_ids"])
    if arguments.get("child_id") is not None:
        return [arguments["child_id"]]
    return []


def children_of(command: str, arguments: Mapping[str, Any], known: list[int] | None = None) -> list[int]:
    """The children the change `command` with its own `arguments` is a change of in Aula: those
    `known`, read when it was made ready, or else those its arguments name; none for a change of
    the login's own, and none where none are known. They tell who is told of it, never whether two
    changes are the same."""
    if not declared(command).child:
        return []
    return sorted(known) if known is not None else _named_children(arguments)


def same_change(command: str, arguments: Mapping[str, Any], day: date) -> str:
    """What `command` does in Aula with `arguments` as kept, with the entry's, sent on `day`: equal
    for two changes that do the same. It holds the entry's for a change of the login's own alone;
    nothing read, as what a change alters is read otherwise once it is done."""
    kept: dict[str, Any] = json.loads(json.dumps(dict(arguments), default=str))
    what = declared(command).same(command, kept, day)
    if not declared(command).child:
        what.append(kept.get("entry_id"))
    return json.dumps(what, sort_keys=True)


def as_sent(entry_id: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """A change's arguments as kept: as validated, with the entry's, without the message's id,
    type and key of the user's call, dates and times as ISO text."""
    given = {name: value for name, value in arguments.items() if name not in ("id", "type", "config_entry_id", "request_key")}
    return json.loads(json.dumps({**given, "entry_id": entry_id}, default=str))


def _when(text: str | None) -> datetime | None:
    return None if text is None else dt_util.parse_datetime(text)


def _local_day(text: str | None) -> date:
    when = _when(text)
    return institution_today() if when is None else when.astimezone(INSTITUTION_ZONE).date()


REFUSED = "service_validation_error"
"""The code of a change refused by Aula's rules, or Aula Connect's."""

STORE_VERSION = 2
"""The version of the store's layout, which follows the API's names and ranges."""

STORE_MINOR_VERSION = 3
"""The minor version of the store's layout, which follows the API's names of every command and
answer, and lists only the changes the API lists."""

KEPT_ERRORS: dict[tuple[str, str], tuple[str, str]] = {
    ("unknown", "unknown"): ("outcome_unknown", "outcome_unknown"),
    ("not_allowed", "not_allowed"): ("not_allowed", "right_missing"),
    ("not_found", "request_not_found"): ("not_found", "vacation_request_not_found"),
    ("home_assistant_error", "not_sent"): ("not_sent", "not_sent"),
    ("home_assistant_error", "not_written"): ("not_sent", "not_written"),
    ("home_assistant_error", "sick_report_unprepared"): (REFUSED, "sick_report_unprepared"),
    ("invalid_format", "invalid_request"): (REFUSED, "invalid_request"),
    ("invalid_format", "plan_outside_hours"): (REFUSED, "plan_outside_hours"),
    ("invalid_format", "meeting_time_not_booked"): (REFUSED, "meeting_time_not_booked"),
    ("not_allowed", "no_custody"): (REFUSED, "no_custody"),
    ("not_supported", "no_sick_route"): (REFUSED, "no_sick_route"),
    ("not_supported", "sick_report_final"): (REFUSED, "sick_report_final"),
}
"""Each code and translation key an error kept by version 1 may hold that is told otherwise now,
and the code and key that tell the same; a day that cannot be planned, `plan_day_` and why, may be
held as `invalid_format` too."""

RENAMED: dict[str, str] = {
    "vacation/add": "vacation/create",
    "plan/delete_repeat": "plan/repeat/delete",
    "pickup/add": "pickup/create",
    "message/reply": "thread/reply",
    "thread/read": "thread/mark_read",
    "thread/unread": "thread/mark_unread",
    "post/seen": "post/mark_seen",
    "album/seen": "album/mark_seen",
    "album/opened": "album/mark_opened",
    "media/shown": "media/mark_seen",
    "notifications/clear": "notification/clear",
}
"""Each command kept by version 1 under another name, with its name now."""

FLAGS = frozenset({"saved", "deleted", "added", "answered", "booked", "moved", "declined"})
"""The fields a change kept by version 1 answered that only said it was done."""

_NOT_ALLOWED = re.compile(r"do not allow (?P<right>.+) for this user")
"""What named the right missing in the text of an error kept without a placeholder of it."""


def _day_after(day: Any) -> str | None:
    """The day after the ISO day `day`, as ISO text; None for none."""
    return None if not day else (date.fromisoformat(str(day)[:10]) + timedelta(days=1)).isoformat()


def _v2_error(error: dict[str, Any]) -> dict[str, Any]:
    """`error`, an error a request was answered with as version 1 kept it, with the code,
    translation key and placeholders it has now, the right missing named where it is one."""
    code, key = error.get("code", ""), error.get("translation_key", "")
    placeholders = dict(error.get("placeholders") or {})
    if "request_id" in placeholders:
        placeholders["vacation_request_id"] = placeholders.pop("request_id")
    if code == "invalid_format" and key.startswith("plan_day_"):
        return {**error, "code": REFUSED, "placeholders": placeholders}
    if (code, key) in KEPT_ERRORS:
        code, key = KEPT_ERRORS[code, key]
    if key == "right_missing" and "right" not in placeholders:
        named = _NOT_ALLOWED.search(str(error.get("message", "")))
        placeholders["right"] = "" if named is None else named["right"].replace(" ", "_")
    return {**error, "code": code, "translation_key": key, "placeholders": placeholders}


def _v2_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """A change's answer, as version 1 kept it, by the names it has now: a mark's `marked`, whether
    it was sent or how many notifications went, and the kinds cleared one by one."""
    told = {"after_error": False, **{name: value for name, value in result.items() if not (name in FLAGS and value is True)}}
    if "marked" in told:
        marked = told.pop("marked")
        told["changed" if isinstance(marked, bool) else "notifications_deleted"] = marked
    if isinstance(kept := told.get("cleared"), dict):
        cleared = cast(dict[str, int], kept)
        told["cleared"] = [{"kind": kind, "count": count} for kind, count in cleared.items()]
        told.setdefault("threads_unread", None)
    return told


def _v2_outcome(outcome: Mapping[str, Any]) -> Outcome:
    """What became of a request, as version 1 kept it, as it is told now. What it was sent with is
    dropped, as it was told by the names the command had then."""
    kept: dict[str, Any] | None = outcome.get("result")
    result = None if kept is None else _v2_result(kept)
    error: dict[str, Any] | None = outcome.get("error")
    return Outcome(
        at=outcome["at"],
        result=result,
        error=None if error is None else _v2_error(error),
        unsettled_id=outcome.get("unsettled_id"),
        same=bool(outcome.get("same", False)),
    )


def _v2_day(day: dict[str, Any]) -> dict[str, Any]:
    """A day of an answer to a vacation request, as version 1 kept it, with `entry` and `exit`."""
    renamed = {"entry_time": "entry", "exit_time": "exit"}
    return {renamed.get(name, name): value for name, value in day.items()}


def _v2_arguments(command: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments of the change `command`, as its name is now, kept by version 1, by the names
    and ranges its command takes now: a vacation's end and a series' end the day after the last."""
    given = dict(arguments)
    match command:
        case "vacation/create":
            given["end"] = _day_after(given.get("end"))
        case "plan/save":
            given["repeat_end"] = _day_after(given.pop("repeat_to", None))
        case "event/answer":
            given["adult_count"] = given.pop("adults", None)
            given["child_count"] = given.pop("children", None)
        case "vacation_request/answer":
            given["vacation_request_id"] = given.pop("request_id", None)
            days: list[dict[str, Any]] = given.get("days") or []
            given["days"] = [_v2_day(day) for day in days]
        case _:
            pass
    return given


def _v2_about(command: str, kept: Mapping[str, Any] | None, arguments: Mapping[str, Any], day: date) -> dict[str, Any]:
    """What a change is about, as version 1 kept it, its first and last days, as it is told now:
    from `start` to the day before `end`, every key told; made anew where none was kept."""
    if not kept:
        return about(command, arguments, {}, day)
    told = about(command, arguments, {}, day)
    ids = {"vacation_request_id" if name == "request_id" else name: value for name, value in kept.items() if name not in ("from", "to")}
    told.update(ids)
    told["start"], told["end"] = kept.get("from"), _day_after(kept.get("to"))
    return told


def _v2_change(kept: Mapping[str, Any]) -> dict[str, Any]:
    """A change as version 1 kept it, with its command, arguments and what it is about as they
    are told now, and what it does made anew; what a change kept before these fields were lacks
    made from its arguments, as the day it was sent made them."""
    old = str(kept.get("command", kept.get("change")))
    command = RENAMED.get(old, old)
    arguments = _v2_arguments(command, kept["arguments"])
    children = list(kept.get("children") or [])
    day = _local_day(kept.get("sent"))
    return {
        **kept,
        "command": command,
        "arguments": arguments,
        "children": children,
        "about": _v2_about(command, kept.get("about"), arguments, day),
        "touches": kept.get("touches") or touches(command, arguments, {}, children, day),
        "same": same_change(command, arguments, day),
    }


def migrated(saved: Mapping[str, Any]) -> dict[str, Any]:
    """What version 1 of the store kept, as version 2.2 kept it."""
    return {
        "changes": [_v2_change(change) for change in saved.get("changes", [])],
        "requests": {key: _v2_outcome(outcome) for key, outcome in saved.get("requests", {}).items()},
        "settled": dict(saved.get("settled", {})),
    }


def _v22_change(kept: Mapping[str, Any]) -> dict[str, Any]:
    """A change as version 2.1 kept it, by the name its command has now, with what it touches and
    does made anew where that name is another."""
    old: str = kept["command"]
    command = RENAMED.get(old, old)
    if command == old:
        return dict(kept)
    arguments, day = kept["arguments"], _local_day(kept.get("sent"))
    return {
        **kept,
        "command": command,
        "touches": touches(command, arguments, {}, kept["children"], day),
        "same": same_change(command, arguments, day),
    }


def renamed(saved: Mapping[str, Any]) -> dict[str, Any]:
    """What version 2.1 of the store kept, as version 2.2 kept it: the changes by their commands'
    names now, and the outcomes by the names their answers' fields have now."""
    requests: dict[str, Outcome] = dict(saved.get("requests", {}))
    return {
        "changes": [_v22_change(change) for change in saved.get("changes", [])],
        "requests": {
            key: cast(Outcome, {**outcome, "result": None if outcome["result"] is None else _v2_result(outcome["result"])})
            for key, outcome in requests.items()
        },
        "settled": dict(saved.get("settled", {})),
    }


UNLISTED = frozenset({"album/mark_opened", "media/mark_seen"})
"""The changes version 2.2 listed that only delete notifications, which are listed no more."""


def unlisted(saved: Mapping[str, Any]) -> dict[str, Any]:
    """What version 2.2 of the store kept, as version 2.3 keeps it: without the changes UNLISTED,
    what became of the requests that listed them and what they were settled as; and each change's
    key of the user's call that sent it as `request_key`."""
    kept: list[dict[str, Any]] = list(saved.get("changes", []))
    dropped = {change["id"] for change in kept if change["command"] in UNLISTED}
    requests: dict[str, Outcome] = dict(saved.get("requests", {}))
    settled: dict[str, Settled] = dict(saved.get("settled", {}))
    return {
        "changes": [
            {**{name: value for name, value in change.items() if name != "request"}, "request_key": change.get("request")}
            for change in kept
            if change["id"] not in dropped
        ],
        "requests": {key: outcome for key, outcome in requests.items() if outcome["unsettled_id"] not in dropped},
        "settled": {key: value for key, value in settled.items() if key not in dropped},
    }


def _normalised(kept: Mapping[str, Any]) -> Unsettled:
    """A change as read from the store."""
    return Unsettled(
        id=kept["id"],
        request_key=kept.get("request_key"),
        command=kept["command"],
        arguments=dict(kept["arguments"]),
        user_id=kept.get("user_id"),
        sent=kept["sent"],
        status=kept["status"],
        children=list(kept["children"]),
        about=kept["about"],
        title=kept.get("title"),
        touches=kept["touches"],
        same=kept["same"],
        baseline=kept.get("baseline"),
        parts=dict(kept.get("parts") or {}),
        settled=kept.get("settled"),
    )


def _old(change: Unsettled, now: datetime) -> bool:
    sent = _when(change["sent"])
    return sent is None or now - sent > timedelta(days=KEPT_DAYS)


def _over(change: Unsettled, now: datetime) -> bool:
    """Whether every day the change can be read back on is gone by: a sick report's day, or the
    days of a plan."""
    today = now.astimezone(INSTITUTION_ZONE).date()
    if change["command"] in DAY_BOUND:
        return _local_day(change["sent"]) < today
    return past(change["touches"], today)


def _fresh(at: str, now: datetime) -> bool:
    when = _when(at)
    return when is not None and now - when <= OUTCOMES_KEPT


class UnsettledChanges:
    """The changes sent to Aula through every entry until they are settled, in the order they were
    sent, and what became of the requests that sent them, telling its listeners when the changes
    change."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store = _Store(hass, STORE_VERSION, f"{DOMAIN}.unsettled", private=True, atomic_writes=True, minor_version=STORE_MINOR_VERSION)
        self._changes: list[Unsettled] = []
        self._requests: dict[str, Outcome] = {}
        self._settled: dict[str, Settled] = {}
        self._preparing: set[str] = set()
        self._listeners: list[Callable[[], None]] = []
        self._reading: dict[str, asyncio.Task[Any]] = {}
        self._leaving: dict[str, CALLBACK_TYPE] = {}

    @property
    def changes(self) -> list[Unsettled]:
        """The listed changes, the oldest first."""
        return [change.copy() for change in self._changes]

    async def async_load(self) -> None:
        """Read what is kept: the changes not settled as unknown, as they may have gone, those
        settled for what is left of their minute; leaving out those kept KEPT_DAYS, those whose
        days are over, and outcomes older than OUTCOMES_KEPT."""
        saved = await self._store.async_load()
        if saved is not None:
            self._changes = [_normalised(change) for change in saved["changes"]]
            self._requests = dict(saved.get("requests", {}))
            self._settled = dict(saved.get("settled", {}))
        for change in self._changes:
            if change["status"] in OPEN:
                change["status"] = Status.UNKNOWN.value
        now = dt_util.utcnow()
        for change in [change for change in self._changes if change["settled"] is not None]:
            settled = _when(change["settled"])
            left = SETTLED_STAY if settled is None else SETTLED_STAY - (now - settled).total_seconds()
            if left <= 0:
                self._changes.remove(change)
            else:
                self._leave(change["id"], left)
        self._drop_old()

    async def async_save(self) -> None:
        """Write the changes now, rather than after SAVE_DELAY; a failure is logged alone."""
        await self._store.async_save(self._data())

    async def async_write(self) -> None:
        """Write the changes now, rather than after SAVE_DELAY.

        Raises:
            WriteFailedError: They could not be written.
        """
        self._store.failed = None
        await self.async_save()
        if self._store.failed is not None:
            raise WriteFailedError(str(self._store.failed))

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` each time the changes change, until the returned callback."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Leave out the changes kept KEPT_DAYS, those whose days are over and the outcomes older
        than OUTCOMES_KEPT each midnight, until the returned callback."""
        stop = async_track_midnight(self._hass, self._async_midnight)

        def stopped() -> None:
            stop()
            for leave in self._leaving.values():
                leave()
            self._leaving.clear()

        return stopped

    def get(self, change_id: str) -> Unsettled | None:
        """The listed change `change_id`, if any."""
        return next((change.copy() for change in self._changes if change["id"] == change_id), None)

    def blocking(self, same: str, touched: list[Touch]) -> tuple[str, bool] | None:
        """The listed change not settled that holds back a change doing `same` and touching
        `touched`, with whether it is the same change; None where none does. A child's touches
        hold back no more once a read back found that child's part."""
        held = [change for change in self._changes if change["status"] in OPEN]
        for change in held:
            if change["same"] == same:
                return change["id"], True
        for change in held:
            free = change["parts"]
            if clash([touch for touch in change["touches"] if touch["child"] is None or str(touch["child"]) not in free], touched):
                return change["id"], False
        return None

    def async_read_once[T](self, key: str, read: Callable[[], Coroutine[Any, Any, T]]) -> Awaitable[T]:
        """What `read` gives: read once for every caller asking with `key` while it is read, each
        told the same, and on to its end where a caller leaves before."""
        running = self._reading.get(key)
        if running is None:
            running = self._hass.async_create_task(read(), f"{DOMAIN} read back", eager_start=True)
            if not running.done():
                self._reading[key] = running
                running.add_done_callback(lambda _: self._reading.pop(key, None))
        return asyncio.shield(running)

    @callback
    def async_add(
        self,
        command: str,
        arguments: dict[str, Any],
        user_id: str | None,
        children: list[int],
        *,
        request_key: str | None,
        about: dict[str, Any],
        title: str | None,
        touches: list[Touch],
        same: str,
        baseline: dict[str, Any] | None,
        digest: str | None = None,
    ) -> str:
        """List a change as it is sent, and the user's call `request_key` names, a key of
        `kept_key`, as having listed it, sent with what `digest` tells, where told; its id. Not yet
        written."""
        change = Unsettled(
            id=ulid_now(),
            request_key=request_key,
            command=command,
            arguments=arguments,
            user_id=user_id,
            sent=dt_util.utcnow().isoformat(),
            status=Status.SENDING.value,
            children=children,
            about=about,
            title=title,
            touches=touches,
            same=same,
            baseline=baseline,
            parts={},
            settled=None,
        )
        self._changes.append(change)
        if request_key is not None:
            outcome = Outcome(at=change["sent"], result=None, error=None, unsettled_id=change["id"], same=True)
            if digest is not None:
                outcome["digest"] = digest
            self._requests[request_key] = outcome
        self._tell()
        return change["id"]

    @callback
    def async_set(self, change_id: str, status: Status) -> None:
        """Set the status of the change `change_id`, where it is listed and not settled."""
        for change in self._changes:
            if change["id"] == change_id and change["status"] != status and change["settled"] is None:
                change["status"] = status.value
                self._save_and_tell()

    @callback
    def async_found(self, change_id: str, children: list[int], found: str) -> None:
        """Keep `found`, `done` or `not_done`, as the part of each of the `children` of the change
        `change_id`, where it is listed and not settled."""
        for change in self._changes:
            if change["id"] == change_id and change["settled"] is None:
                parts = {**change["parts"], **{str(child): found for child in children}}
                if parts != change["parts"]:
                    change["parts"] = parts
                    self._save_and_tell()

    @callback
    def async_settle(self, change_id: str, result: str) -> None:
        """Settle the change `change_id` as `result`, `done` or `not_done`, where it is listed and
        not settled: it stays listed SETTLED_STAY seconds so, and what it was settled as is kept
        OUTCOMES_KEPT."""
        for change in self._changes:
            if change["id"] == change_id and change["settled"] is None:
                now = dt_util.utcnow().isoformat()
                change["status"] = result
                change["settled"] = now
                self._settled[change_id] = Settled(at=now, result=result)
                self._leave(change_id, SETTLED_STAY)
                self._save_and_tell()

    def settled_as(self, change_id: str) -> str | None:
        """What the change `change_id` was settled as in the last OUTCOMES_KEPT, None where it was
        not."""
        settled = self._settled.get(change_id)
        return None if settled is None else settled["result"]

    @callback
    def async_drop(self, change_id: str, result: str | None = None) -> None:
        """List the change `change_id` no more, and forget that its request listed it: what it
        answered takes its place. Where Aula's answer told `result`, `done` or `not_done`, it is
        kept OUTCOMES_KEPT as what the change was settled as."""
        if result is not None and any(change["id"] == change_id for change in self._changes):
            self._settled[change_id] = Settled(at=dt_util.utcnow().isoformat(), result=result)
        self._keep(lambda change: change["id"] != change_id)
        self._requests = {
            key: outcome for key, outcome in self._requests.items() if not (outcome["unsettled_id"] == change_id and _bare(outcome))
        }

    @callback
    def async_keep(self, kept: Callable[[Unsettled], bool]) -> None:
        """List no more the changes `kept` does not take."""
        self._keep(kept)

    async def async_remove(self) -> None:
        """List and keep nothing more, and remove the store, as no entry is left to list a change
        through."""
        self._changes = []
        self._requests = {}
        self._settled = {}
        self._preparing = set()
        for leave in self._leaving.values():
            leave()
        self._leaving.clear()
        await self._store.async_remove()
        self._tell()

    def preparing(self, key: str) -> bool:
        """Whether the request `key` is being made ready, and has no outcome yet."""
        return key in self._preparing

    def outcome(self, key: str) -> Outcome | None:
        """What became of the request `key` in the last OUTCOMES_KEPT, None where nothing is kept."""
        outcome = self._requests.get(key)
        return None if outcome is None else outcome.copy()

    @callback
    def async_begin(self, key: str) -> None:
        """Note the request `key` as being made ready."""
        self._preparing.add(key)

    @callback
    def async_end(self, key: str, outcome: Outcome | None) -> None:
        """Note the request `key` no longer made ready, and keep `outcome` as what became of it;
        None keeps what was kept, such as the change it listed. A request made ready before
        everything was removed keeps nothing."""
        if key not in self._preparing:
            return
        self._preparing.discard(key)
        if outcome is not None:
            self._requests[key] = outcome
            self._store.async_delay_save(self._data, SAVE_DELAY)

    def _keep(self, kept: Callable[[Unsettled], bool]) -> None:
        still = [change for change in self._changes if kept(change)]
        if len(still) != len(self._changes):
            for change in self._changes:
                if change not in still and (leave := self._leaving.pop(change["id"], None)) is not None:
                    leave()
            self._changes = still
            self._save_and_tell()

    def _leave(self, change_id: str, delay: float) -> None:
        """List the change `change_id` no more after `delay` seconds."""

        @callback
        def leave(_: datetime) -> None:
            self._leaving.pop(change_id, None)
            self._keep(lambda change: change["id"] != change_id)

        self._leaving[change_id] = async_call_later(self._hass, delay, leave)

    @callback
    def _async_midnight(self, _: datetime) -> None:
        if self._drop_old():
            self._save_and_tell()

    def _drop_old(self) -> bool:
        """Leave out the changes kept KEPT_DAYS and those whose days are over, each logged by its
        kind alone, and the outcomes older than OUTCOMES_KEPT; whether any change was."""
        now = dt_util.utcnow()
        old = [change for change in self._changes if _old(change, now)]
        for change in old:
            _LOGGER.warning("A change sent to Aula, %s, was not told done or not in %d days, and is no longer kept", change["command"], KEPT_DAYS)
        over = [change for change in self._changes if change not in old and change["settled"] is None and _over(change, now)]
        for change in over:
            _LOGGER.info("A change sent to Aula, %s, can no longer be read back after its days, and is no longer kept", change["command"])
        self._changes = [change for change in self._changes if change not in old and change not in over]
        self._requests = {key: outcome for key, outcome in self._requests.items() if _fresh(outcome["at"], now)}
        self._settled = {key: settled for key, settled in self._settled.items() if _fresh(settled["at"], now)}
        return bool(old or over)

    def _data(self) -> _Saved:
        return {"changes": [dict(change) for change in self._changes], "requests": self._requests, "settled": self._settled}

    def _save_and_tell(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)
        self._tell()

    def _tell(self) -> None:
        for listener in list(self._listeners):
            listener()


def _bare(outcome: Outcome) -> bool:
    """Whether `outcome` tells only that its request listed a change, nothing of what it answered."""
    return outcome["same"] and outcome["result"] is None and outcome["error"] is None
