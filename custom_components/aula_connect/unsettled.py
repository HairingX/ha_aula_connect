"""The changes sent to Aula through an entry that are not yet settled - out, or gone out without
telling whether they were done - kept in a private store of the entry's own."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any, TypedDict

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

KEPT_DAYS = 7
"""How many days a change is kept unsettled before it is no longer kept."""

SAVE_DELAY = 1.0
"""Seconds a change of status waits before it is written, so that several are written at once."""

_NOT_ARGUMENTS = frozenset({"id", "type", "entry_id", "config_entry_id", "change"})


class Status(StrEnum):
    """Where an unsettled change is."""

    SENDING = "sending"
    """Sent, and Aula's answer not yet come."""
    UNKNOWN = "unknown"
    """Gone out without a good answer, and not told done or not."""
    CHECKING = "checking"
    """Being read back."""


class Unsettled(TypedDict):
    """A change sent to Aula and not yet settled: its id, its command without "aula_connect/", its
    arguments as sent but the message's id and type, the user who sent it, when, and its status."""

    id: str
    change: str
    arguments: dict[str, Any]
    user_id: str | None
    sent: str
    status: str


class _Saved(TypedDict):
    changes: list[Unsettled]


def _store(hass: HomeAssistant, entry_id: str) -> Store[_Saved]:
    return Store(hass, 1, f"{DOMAIN}.unsettled.{entry_id}", private=True)


async def async_forget(hass: HomeAssistant, entry_id: str) -> None:
    """Forget the unsettled changes of the entry `entry_id`, for good."""
    await _store(hass, entry_id).async_remove()


def change_key(command: str, arguments: Mapping[str, Any]) -> str:
    """What tells a change apart from others: its command and its own arguments, as validated or as
    kept, without the message's or the entry's and without those given empty."""
    given = {name: value for name, value in arguments.items() if name not in _NOT_ARGUMENTS and value not in (None, "")}
    return json.dumps([command, given], sort_keys=True, default=str)


type _Same = Callable[[str, dict[str, Any], date], list[Any]]
"""What a change does in Aula, from its command, its arguments as kept and the day it is sent."""


def _trimmed(text: Any) -> str:
    return str(text or "").strip()


def _reply(_: str, arguments: dict[str, Any], __: date) -> list[Any]:
    return ["reply", arguments.get("entry_id"), arguments.get("thread_id"), _trimmed(arguments.get("text"))]


def _thread(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("entry_id"), arguments.get("thread_id")]


# A change of the child's in Aula - its presence, its vacations, its time in a meeting - is the
# same whichever guardian's login sends it; one of the login's own - its threads, its
# notifications, the guardian's answer - is not.


def _sick(command: str, arguments: dict[str, Any], day: date) -> list[Any]:
    return [command, arguments.get("child_id"), day.isoformat()]


def _vacation_add(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    children = sorted(arguments.get("child_ids") or [])
    return [command, children, arguments.get("start"), arguments.get("end"), _trimmed(arguments.get("comment"))]


def _vacation_delete(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("vacation_id")]


def _request_answer(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    answer: list[Any] = [arguments.get("days"), _trimmed(arguments.get("comment"))]
    return [command, arguments.get("request_id"), arguments.get("child_id"), answer]


def _event_answer(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("entry_id"), arguments.get("event_id"), arguments.get("occurrence"), arguments.get("answer")]


def _meeting(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("event_id"), arguments.get("child_id"), arguments.get("slot_id")]


def _clear(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("entry_id"), arguments.get("kind")]


def _seen(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("entry_id"), arguments.get("post_id"), arguments.get("album_id")]


SAME: dict[str, _Same] = {
    "message/reply": _reply,
    "thread/reply": _reply,
    "thread/read": _thread,
    "thread/unread": _thread,
    "sick/report": _sick,
    "sick/undo": _sick,
    "vacation/add": _vacation_add,
    "vacation/delete": _vacation_delete,
    "vacation_request/answer": _request_answer,
    "event/answer": _event_answer,
    "meeting/book": _meeting,
    "meeting/move": _meeting,
    "meeting/decline": _meeting,
    "notifications/clear": _clear,
    "post/seen": _seen,
    "album/seen": _seen,
}
"""What tells what each change does in Aula, by its command without "aula_connect/": the routing
hints, such as a thread's page, and the sender left out."""

DAY_BOUND = frozenset({"sick/report", "sick/undo"})
"""The changes that can be read back on the day they are sent alone, as Aula tells only today's
presence."""


def same_change(command: str, arguments: Mapping[str, Any], day: date) -> str:
    """What `command` does in Aula with `arguments` as kept, with the entry's, sent on `day`: equal
    for two changes that do the same. It holds the entry's only for a change of the login's own,
    not of the child's. A change not in SAME does what its own arguments tell, without those given empty and the
    thread's page."""
    kept: dict[str, Any] = json.loads(json.dumps(dict(arguments), default=str))
    same = SAME.get(command)
    if same is not None:
        return json.dumps(same(command, kept, day), sort_keys=True)
    own = {name: value for name, value in kept.items() if name not in _NOT_ARGUMENTS | {"page"} and value not in (None, "")}
    return json.dumps([command, kept.get("entry_id"), own], sort_keys=True)


def as_sent(entry_id: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """A change's arguments as kept: as validated, with the entry's, without the message's id and
    type, dates and times as ISO text."""
    given = {name: value for name, value in arguments.items() if name not in ("id", "type", "config_entry_id")}
    return json.loads(json.dumps({**given, "entry_id": entry_id}, default=str))


def _with_status(change: Unsettled, status: Status) -> Unsettled:
    copy = change.copy()
    copy["status"] = status.value
    return copy


def _sent(change: Unsettled) -> datetime | None:
    return dt_util.parse_datetime(change["sent"])


def _old(change: Unsettled, now: datetime) -> bool:
    sent = _sent(change)
    return sent is None or now - sent > timedelta(days=KEPT_DAYS)


def _day_passed(change: Unsettled, now: datetime) -> bool:
    sent = _sent(change)
    return change["change"] in DAY_BOUND and sent is not None and dt_util.as_local(sent).date() < dt_util.as_local(now).date()


def _same(change: Unsettled) -> str:
    sent = _sent(change)
    return same_change(change["change"], change["arguments"], dt_util.now().date() if sent is None else dt_util.as_local(sent).date())


class UnsettledChanges:
    """The unsettled changes of one entry, in the order they were sent, telling its listeners when
    they change."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._store = _store(hass, entry_id)
        self._changes: list[Unsettled] = []
        self._listeners: list[Callable[[], None]] = []

    @property
    def changes(self) -> list[Unsettled]:
        """The unsettled changes, the oldest first."""
        return [change.copy() for change in self._changes]

    async def async_load(self) -> None:
        """Read the changes kept, those sent before as unknown, as they may have gone, leaving out
        those kept KEPT_DAYS and those of a day passed that can be read back on their day alone."""
        saved = await self._store.async_load()
        changes = [] if saved is None else saved["changes"]
        self._changes = [_with_status(change, Status.UNKNOWN) for change in changes]
        self._drop_old()

    async def async_save(self) -> None:
        """Write the changes now, rather than after SAVE_DELAY."""
        await self._store.async_save({"changes": self._changes})

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` each time the changes change, until the returned callback."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_follow(self) -> CALLBACK_TYPE:
        """Leave out the changes kept KEPT_DAYS, and those of a day passed that can be read back on
        their day alone, each midnight, until the returned callback."""
        return async_track_time_change(self._hass, self._async_midnight, hour=0, minute=0, second=0)

    def find(self, same: str) -> Unsettled | None:
        """The unsettled change that does what `same_change` tells as `same`, if any."""
        return next((change.copy() for change in self._changes if _same(change) == same), None)

    def get(self, change_id: str) -> Unsettled | None:
        """The unsettled change `change_id`, if any."""
        return next((change.copy() for change in self._changes if change["id"] == change_id), None)

    @callback
    def async_add(self, command: str, arguments: dict[str, Any], user_id: str | None) -> str:
        """List a change as it is sent, with its arguments as kept; its id. Not yet written."""
        change = Unsettled(
            id=ulid_now(), change=command, arguments=arguments, user_id=user_id, sent=dt_util.utcnow().isoformat(), status=Status.SENDING.value
        )
        self._changes.append(change)
        self._tell()
        return change["id"]

    @callback
    def async_set(self, change_id: str, status: Status) -> None:
        """Set the status of the change `change_id`, where it is listed."""
        for index, change in enumerate(self._changes):
            if change["id"] == change_id and change["status"] != status:
                self._changes[index] = _with_status(change, status)
                self._save_and_tell()

    @callback
    def async_settle(self, change_id: str) -> None:
        """List the change `change_id` no more."""
        still = [change for change in self._changes if change["id"] != change_id]
        if len(still) != len(self._changes):
            self._changes = still
            self._save_and_tell()

    @callback
    def _async_midnight(self, _: datetime) -> None:
        if self._drop_old():
            self._save_and_tell()

    def _drop_old(self) -> bool:
        """Leave out the changes kept KEPT_DAYS, and those of a day passed that can be read back on
        their day alone, each logged by its kind alone; whether any were."""
        now = dt_util.utcnow()
        old = [change for change in self._changes if _old(change, now)]
        for change in old:
            _LOGGER.warning("A change sent to Aula, %s, was not told done or not in %d days, and is no longer kept", change["change"], KEPT_DAYS)
        passed = [change for change in self._changes if change not in old and _day_passed(change, now)]
        for change in passed:
            _LOGGER.info("A change sent to Aula, %s, can no longer be read back after its day, and is no longer kept", change["change"])
        self._changes = [change for change in self._changes if change not in old and change not in passed]
        return bool(old or passed)

    def _save_and_tell(self) -> None:
        self._store.async_delay_save(lambda: {"changes": self._changes}, SAVE_DELAY)
        self._tell()

    def _tell(self) -> None:
        for listener in list(self._listeners):
            listener()
