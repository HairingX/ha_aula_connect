"""The changes sent to Aula through any entry that are not yet settled - out, or gone out without
telling whether they were done - kept in one private store for every entry."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any, TypedDict

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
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
    arguments as sent but the message's id and type, with the entry's, the user who sent it, when,
    and its status; the children it is a change of, none for a change of the login's own, kept for
    good; what its check holds to that was read before it was sent, as plain data, None for
    nothing; and the part found of each child by checks that read part of it, `done` or
    `not_done`, by the child's id as text."""

    id: str
    change: str
    arguments: dict[str, Any]
    user_id: str | None
    sent: str
    status: str
    children: list[int]
    baseline: dict[str, Any] | None
    parts: dict[str, str]


class _Saved(TypedDict):
    changes: list[Unsettled]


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


UNSETTLED: HassKey[UnsettledChanges] = HassKey(f"{DOMAIN}_unsettled")
"""Where Home Assistant holds the unsettled changes of every entry."""


def unsettled_of(hass: HomeAssistant) -> UnsettledChanges:
    """The unsettled changes of every entry, once `async_set_up` has read them."""
    return hass.data[UNSETTLED]


async def async_set_up(hass: HomeAssistant) -> None:
    """Read the unsettled changes of every entry, and leave out the old ones each midnight until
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
    return [command, arguments.get("request_id"), arguments.get("child_id"), answer]


_PLAN = ("exit_type", "entry", "exit", "exit_with", "self_decider_start", "self_decider_end", "repeat_to")


def _plan_save(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    spare: dict[str, Any] | None = arguments.get("spare_time")
    if spare is not None:
        spare = {**spare, "comment": _trimmed(spare.get("comment"))}
    plan = [arguments.get(name) for name in _PLAN]
    return [command, arguments.get("child_id"), arguments.get("date"), plan, _trimmed(arguments.get("comment")), spare, arguments.get("repeat") or "never"]


def _plan_delete_repeat(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("child_id"), arguments.get("plan_id"), arguments.get("date")]


def _pickup_add(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, sorted(arguments.get("child_ids") or []), " ".join(str(arguments.get("name") or "").split())]


def _pickup_delete(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    return [command, arguments.get("pickup_id")]


def _event_answer(command: str, arguments: dict[str, Any], _: date) -> list[Any]:
    numbers = [arguments.get("adults"), arguments.get("children")]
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
    login's own - its threads, its notifications, the guardian's answer - which is not; and what
    tells what it does, everything its read back compares, without the routing hints, such as a
    thread's page."""

    child: bool
    same: _Same


DECLARED: dict[str, Declared] = {
    "sick/report": Declared(True, _sick),
    "sick/undo": Declared(True, _sick),
    "vacation/add": Declared(True, _vacation_add),
    "vacation/delete": Declared(True, _vacation_delete),
    "vacation_request/answer": Declared(True, _request_answer),
    "plan/save": Declared(True, _plan_save),
    "plan/delete_repeat": Declared(True, _plan_delete_repeat),
    "pickup/add": Declared(True, _pickup_add),
    "pickup/delete": Declared(True, _pickup_delete),
    "meeting/book": Declared(True, _meeting),
    "meeting/move": Declared(True, _meeting),
    "meeting/decline": Declared(True, _decline),
    "message/reply": Declared(False, _reply),
    "thread/reply": Declared(False, _reply),
    "thread/read": Declared(False, _thread),
    "thread/unread": Declared(False, _thread),
    "event/answer": Declared(False, _event_answer),
    "post/seen": Declared(False, _seen),
    "album/seen": Declared(False, _seen),
    "album/opened": Declared(False, _arguments),
    "media/shown": Declared(False, _arguments),
    "notifications/clear": Declared(False, _clear),
}
"""Each change sent to Aula, by its command without "aula_connect/"."""

_OWN = Declared(False, _arguments)
"""A change not declared: the login's own, doing what its own arguments tell."""

DAY_BOUND = frozenset({"sick/report", "sick/undo"})
"""The changes that can be read back on the day they are sent alone, as Aula tells only today's
presence."""


def _named_children(arguments: Mapping[str, Any]) -> list[int]:
    """The children a change's `arguments` name, none where they name none."""
    if "child_ids" in arguments:
        return sorted(arguments["child_ids"])
    if "child_id" in arguments:
        return [arguments["child_id"]]
    return []


def children_of(command: str, arguments: Mapping[str, Any], known: list[int] | None = None) -> list[int]:
    """The children the change `command` with its own `arguments` is a change of in Aula: those
    `known`, read when it was made ready, or else those its arguments name; none for a change of
    the login's own, and none where none are known. They tell who is told of it, never whether two
    changes are the same."""
    if not DECLARED.get(command, _OWN).child:
        return []
    return sorted(known) if known is not None else _named_children(arguments)


def same_change(command: str, arguments: Mapping[str, Any], day: date) -> str:
    """What `command` does in Aula with `arguments` as kept, with the entry's, sent on `day`: equal
    for two changes that do the same. It holds the entry's for a change of the login's own alone;
    nothing read, as what a change alters is read otherwise once it is done."""
    kept: dict[str, Any] = json.loads(json.dumps(dict(arguments), default=str))
    declared = DECLARED.get(command, _OWN)
    what = declared.same(command, kept, day)
    if not declared.child:
        what.append(kept.get("entry_id"))
    return json.dumps(what, sort_keys=True)


def as_sent(entry_id: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """A change's arguments as kept: as validated, with the entry's, without the message's id and
    type, dates and times as ISO text."""
    given = {name: value for name, value in arguments.items() if name not in ("id", "type", "config_entry_id")}
    return json.loads(json.dumps({**given, "entry_id": entry_id}, default=str))


def _with_status(change: Unsettled, status: Status) -> Unsettled:
    copy = change.copy()
    copy["status"] = status.value
    return copy


def _with_parts(change: Unsettled) -> Unsettled:
    """The change as kept, with no part found where it was kept before parts were."""
    copy = change.copy()
    copy["parts"] = dict(change.get("parts") or {})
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
    day = dt_util.now().date() if sent is None else dt_util.as_local(sent).date()
    return same_change(change["change"], change["arguments"], day)


class UnsettledChanges:
    """The unsettled changes of every entry, in the order they were sent, telling its listeners when
    they change."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store = _Store(hass, 1, f"{DOMAIN}.unsettled", private=True, atomic_writes=True)
        self._changes: list[Unsettled] = []
        self._listeners: list[Callable[[], None]] = []
        self._reading: dict[str, asyncio.Task[Any]] = {}

    @property
    def changes(self) -> list[Unsettled]:
        """The unsettled changes, the oldest first."""
        return [change.copy() for change in self._changes]

    async def async_load(self) -> None:
        """Read the changes kept, those sent before as unknown, as they may have gone, leaving out
        those kept KEPT_DAYS and those of a day passed that can be read back on their day alone."""
        saved = await self._store.async_load()
        changes = [] if saved is None else saved["changes"]
        self._changes = [_with_status(_with_parts(change), Status.UNKNOWN) for change in changes]
        self._drop_old()

    async def async_save(self) -> None:
        """Write the changes now, rather than after SAVE_DELAY; a failure is logged alone."""
        await self._store.async_save({"changes": self._changes})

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
        """Leave out the changes kept KEPT_DAYS, and those of a day passed that can be read back on
        their day alone, each midnight, until the returned callback."""
        return async_track_time_change(self._hass, self._async_midnight, hour=0, minute=0, second=0)

    def find(self, same: str, among: Callable[[Unsettled], bool] = lambda _: True) -> Unsettled | None:
        """The unsettled change `among` takes that does what `same_change` tells as `same`, if any."""
        return next((change.copy() for change in self._changes if _same(change) == same and among(change)), None)

    def get(self, change_id: str) -> Unsettled | None:
        """The unsettled change `change_id`, if any."""
        return next((change.copy() for change in self._changes if change["id"] == change_id), None)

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
        self, command: str, arguments: dict[str, Any], user_id: str | None, children: list[int], baseline: dict[str, Any] | None
    ) -> str:
        """List a change as it is sent, with its arguments as kept, the children it is a change of
        and what its check holds to; its id. Not yet written."""
        change = Unsettled(
            id=ulid_now(),
            change=command,
            arguments=arguments,
            user_id=user_id,
            sent=dt_util.utcnow().isoformat(),
            status=Status.SENDING.value,
            children=children,
            baseline=baseline,
            parts={},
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
        self._keep(lambda change: change["id"] != change_id)

    @callback
    def async_found(self, change_id: str, children: list[int], found: str) -> None:
        """Keep `found`, `done` or `not_done`, as the part of each of the `children` of the change
        `change_id`, where it is listed."""
        for index, change in enumerate(self._changes):
            if change["id"] == change_id:
                parts = {**change["parts"], **{str(child): found for child in children}}
                if parts != change["parts"]:
                    copy = change.copy()
                    copy["parts"] = parts
                    self._changes[index] = copy
                    self._save_and_tell()

    @callback
    def async_keep(self, kept: Callable[[Unsettled], bool]) -> None:
        """List no more the changes `kept` does not take."""
        self._keep(kept)

    @callback
    def async_tell(self) -> None:
        """Tell the listeners, as what the changes are to each of them may have changed."""
        self._tell()

    async def async_remove(self) -> None:
        """List nothing more, and remove the store, as no entry is left to list a change through."""
        self._changes = []
        await self._store.async_remove()
        self._tell()

    def _keep(self, kept: Callable[[Unsettled], bool]) -> None:
        still = [change for change in self._changes if kept(change)]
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
