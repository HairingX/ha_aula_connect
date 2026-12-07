"""What a guardian does in Aula through Home Assistant - report a child sick, register a vacation,
answer a vacation request, plan when a child comes and goes and who fetches it, answer an
invitation and book a meeting's time, reply in a thread - and what is read for it.

Each write is sent once, on the user's explicit action only, and never again by itself: where Aula
answers it with an error, where its result would be is read at once, and it is told as done, not
done, or not known where that cannot be read.
"""

from __future__ import annotations

import logging
import re

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

from aula_connect.api.aula_errors import (
    AulaCredentialError,
    NoSickReportRouteError,
    SickReportFinalError,
    TabulexError,
    TimeSlotTakenError,
    WriteUnconfirmedError,
)
from aula_connect.api.models.aula_notification_models import opened_album, shown_media
from aula_connect.api.models.module import (
    AulaAlbum,
    AulaAlbumMedia,
    AulaChildProfile,
    AulaEventDetail,
    AulaEventInvitation,
    AulaMedia,
    AulaPost,
    AulaMessage,
    AulaMessageThread,
    AulaNotification,
    AulaThreadRecipient,
    AulaPresenceActivityType,
    AulaPresenceConfiguration,
    AulaPresencePlanChange,
    AulaPresenceStatus,
    AulaRepeatPattern,
    AulaSickReportRoute,
    AulaVacationDay,
    EVENT_ANSWERS,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .aula_data import AulaConfigEntry, AulaRuntimeData
from .aula_data_coordinator import DAILY_OVERVIEWS, MESSAGE_THREADS, NOTIFICATIONS, VACATION_REQUESTS, pending_vacation_requests
from .const import DOMAIN
from .devices import disabled_children
from .family import previous_school_day, school_year_start
from .presence_plans import PLAN_DAYS, day_locked, fields_of, hours_of, weeks_of
from .redact import error_text
from .schedule import planned_in, planned_out
from .unsettled import Status, Unsettled, WriteFailedError, as_sent, children_of, same_change, unsettled_of
from .notifications import (
    AREAS,
    Kind,
    NotifiedIds,
    UnreadPictures,
    about_post,
    about_thread,
    event_type_of,
    ids_of,
    unread,
    unread_pictures,
    unread_posts,
    unread_threads,
)
from .shown_coordinators import ShownCoordinator


_LOGGER = logging.getLogger(__name__)

MEDIA = 60
"""How many of an album's pictures and videos are read at a time."""

MAX_HOURS_DAYS = 62
"""The most days the opening hours are read for at once."""

class FamilyActionError(Exception):
    """An action that could not be done, with the translation that tells why.

    Attributes:
        translation_key: The key of the text under the integration's exceptions.
        placeholders: The values the text names.
    """

    def __init__(self, translation_key: str, message: str, placeholders: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.translation_key = translation_key
        self.placeholders = placeholders or {}


class NotFoundError(FamilyActionError):
    """The entry, child, thread or request asked for is not there."""


class InvalidError(FamilyActionError):
    """What was asked breaks one of Aula's rules, and was not sent."""


class NotSupportedError(FamilyActionError):
    """What was asked is done another way, which Aula Connect cannot use."""


class NotAllowedError(FamilyActionError):
    """What was asked is not among what the entry's options let the user asking do."""


class AulaSideError(FamilyActionError):
    """Aula kept an action from being done, or from being known to be done: not what was asked."""


class AulaError(AulaSideError):
    """Aula refused, or could not be reached."""


class SlotTakenError(FamilyActionError):
    """The meeting time chosen is taken, as read or as Aula answered; it was not booked."""


class NotDoneError(AulaSideError):
    """A change went out without a good answer, and where its result would be shows it was not done."""


class UnknownError(AulaSideError):
    """A change went out without a good answer, and whether it was done could not be read."""


class UnsettledError(FamilyActionError):
    """The same change was sent before, and whether it was done is not yet known: it was not sent
    again."""


class Result(StrEnum):
    """What reading back after a change finds."""

    DONE = "done"
    NOT_DONE = "not_done"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Done[T]:
    """A change found done where its result would be, with what was found of it."""

    value: T


type Check[T = Any] = Callable[[], Awaitable[Done[T] | bool | None]]
"""Whether a change is found done where its result would be, with what was found of it where it
tells that; None where that cannot be told."""


@dataclass(frozen=True)
class Changed[T]:
    """A change sent once: Aula's answer to it; or, where that answer failed and the change was
    found done, what was found of it, None where nothing was told."""

    value: T | None
    after_error: bool = False

    def answer(self, **fields: Any) -> dict[str, Any]:
        """`fields`, with `after_error` where Aula's answer failed and the change was found done."""
        return {**fields, "after_error": True} if self.after_error else fields


@dataclass(frozen=True)
class Baseline[T]:
    """What a change's check holds to that was read before it was sent, as plain data to keep, and
    what makes that check from such data kept before."""

    kept: dict[str, Any]
    check: Callable[[Mapping[str, Any]], Check[T]]


@dataclass(frozen=True)
class Prepared[T]:
    """A change made ready, all it needs read first: what reads it back, what sends it once (None
    where there is nothing to send), what it answers once sent, what it answers unsent, why it is
    refused, where it is, and what reads again what it touched once it is done."""

    check: Check[T]
    send: Callable[[], Awaitable[T]] | None
    finish: Callable[[Changed[T]], Awaitable[dict[str, Any]]]
    unsent: dict[str, Any] = field(default_factory=dict[str, Any])
    refused: FamilyActionError | None = None
    """Why it is not to be sent, found in what was read. It guards sending alone: `check` reads the
    change back all the same."""
    baseline: Baseline[T] | None = None
    """What `check` holds to that was read before the change was sent, None where it holds to
    nothing: a check made ready after it was sent holds to what was kept of it then."""
    after: Callable[[Changed[T]], None] | None = None
    """What reads again, in the background, what the change touched once it is done; it sends
    nothing to Aula."""
    children: list[int] | None = None
    """The children the change is of in Aula, as read when it was made ready, None where its
    arguments tell them or nothing does."""


@dataclass(frozen=True)
class Sending:
    """A change about to be sent: its command without "aula_connect/", its own arguments as its
    schema validated them, and the user sending it, None for none."""

    command: str
    arguments: Mapping[str, Any]
    user_id: str | None


async def _untold() -> None:
    """Tell nothing of a change: what reads back one whose subject can no longer be read."""
    return None


class _Unconfirmed(UnknownError):
    """A write that went out without a good answer, not yet read back: it may have been done."""


def loaded_entry(hass: HomeAssistant, entry_id: str) -> AulaConfigEntry:
    """The loaded Aula Connect entry `entry_id`.

    Raises:
        NotFoundError: No such entry is loaded.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise NotFoundError("entry_not_loaded", "The Aula Connect entry is not loaded")
    return cast(AulaConfigEntry, entry)


def enabled_children(hass: HomeAssistant, entry: AulaConfigEntry) -> list[AulaChildProfile]:
    """The entry's children as last read, without those whose device the user has disabled since."""
    children = entry.runtime_data.data_coordinator.data.children
    disabled = disabled_children(hass, entry.entry_id, children)
    return [child for child in children if child.id not in disabled]


def entry_child(hass: HomeAssistant, entry: AulaConfigEntry, child_id: int) -> AulaChildProfile:
    """The entry's child `child_id`, where its device is enabled.

    Raises:
        NotFoundError: The entry has no such child, or its device is disabled.
    """
    for child in enabled_children(hass, entry):
        if child.id == child_id:
            return child
    raise NotFoundError("child_not_found", "No such child", {"child_id": str(child_id)})


async def _aula[T](hass: HomeAssistant, entry: AulaConfigEntry, call: Callable[[], Awaitable[T]]) -> T:
    """What `call` gives, its errors told as the actions tell them.

    Raises:
        InvalidError: The library refused it before sending anything.
        NotSupportedError: Aula offers no way to report the child sick, or its report cannot be
            taken back.
        SlotTakenError: The meeting time chosen is taken, as read or as Aula answered.
        AulaError: Aula or Tabulex could not be reached or read, or refused it, or the login, for
            which a login is asked.
        _Unconfirmed: A write went out, and no answer came, or one telling the server failed.
    """
    try:
        return await call()
    except WriteUnconfirmedError as err:
        text = error_text(err)
        raise _Unconfirmed("unknown", f"Aula did not confirm it: {text}") from None
    except SickReportFinalError as err:
        raise NotSupportedError("sick_report_final", f"The child is reported sick through {err.route}, which takes no report back") from None
    except TabulexError as err:
        # What Tabulex answered is for the log: a user knows the report only as Aula's.
        text = error_text(err)
        _LOGGER.warning("Reading or reporting through IST's Tabulex failed: %s", text)
        raise AulaError("sick_report_unprepared", f"Tabulex could not be read: {text}") from None
    except NoSickReportRouteError:
        raise NotSupportedError("no_sick_route", "Aula offers no way to report the child sick") from None
    except TimeSlotTakenError:
        raise SlotTakenError("slot_taken", "The time is taken, and was not booked; choose another") from None
    except AulaCredentialError:
        entry.async_start_reauth(hass)
        raise AulaError("login_expired", "The login to Aula has expired. Log in with MitID again.") from None
    except ValueError as err:
        raise InvalidError("invalid_request", f"Not sent: {error_text(err)}", {"reason": error_text(err)}) from None
    except Exception as err:
        # Not chained: the error's own text can hold the access token, which a traceback would log.
        text = error_text(err)
        raise AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text}) from None


async def read_back[T](check: Check[T]) -> tuple[Result, T | None]:
    """What `check` finds of a change, and what it found of it where it tells that; UNKNOWN where
    it cannot be read."""
    try:
        found = await check()
    except FamilyActionError as err:
        _LOGGER.warning("Whether a change was done in Aula could not be read: %s", err)
        return Result.UNKNOWN, None
    if isinstance(found, Done):
        return Result.DONE, found.value
    if found is None:
        return Result.UNKNOWN, None
    return (Result.DONE if found else Result.NOT_DONE), None


def _same(entry: AulaConfigEntry, command: str, arguments: Mapping[str, Any]) -> str:
    """What the change `command` with its own `arguments`, as validated, does in Aula made through
    the entry today, as `same_change` tells it."""
    return same_change(command, as_sent(entry.entry_id, arguments), dt_util.now().date())


def _loaded_as(entry: AulaConfigEntry, runtime: AulaRuntimeData) -> bool:
    """Whether the entry is loaded still, with `runtime` its runtime data."""
    return entry.state is ConfigEntryState.LOADED and getattr(entry, "runtime_data", None) is runtime


def _still_loaded(entry: AulaConfigEntry, runtime: AulaRuntimeData) -> None:
    """Refuse to go on where the entry is no longer loaded with `runtime` its runtime data.

    Raises:
        NotFoundError: It is not.
    """
    if not _loaded_as(entry, runtime):
        raise NotFoundError("entry_not_loaded", "The Aula Connect entry is not loaded")


def loaded_entries(hass: HomeAssistant) -> list[AulaConfigEntry]:
    """The Aula Connect entries loaded."""
    return cast(list[AulaConfigEntry], hass.config_entries.async_loaded_entries(DOMAIN))


def _shared(hass: HomeAssistant, entry: AulaConfigEntry, listed: Unsettled) -> set[int]:
    """The children of the change `listed` that are the entry's, whose device is enabled."""
    return {child.id for child in enabled_children(hass, entry)} & set(listed["children"])


def listed_through(hass: HomeAssistant, entry: AulaConfigEntry, listed: Unsettled) -> bool:
    """Whether the change `listed` was sent through the entry, or is a change of one of the entry's
    children whose device is enabled, through whichever entry it was sent."""
    return listed["arguments"].get("entry_id") == entry.entry_id or bool(_shared(hass, entry, listed))


def listed_elsewhere(hass: HomeAssistant, entry_id: str) -> Callable[[Unsettled], bool]:
    """What tells whether a change is listed through a loaded entry other than `entry_id`."""
    return lambda listed: any(listed_through(hass, other, listed) for other in loaded_entries(hass) if other.entry_id != entry_id)


def whole_through(hass: HomeAssistant, entry: AulaConfigEntry, listed: Unsettled) -> bool:
    """Whether the entry has, enabled, every child of the change `listed` that any loaded entry
    has enabled: a child left out everywhere leaves its part unread by all alike."""
    anywhere = {child.id for other in loaded_entries(hass) for child in enabled_children(hass, other)}
    return anywhere & set(listed["children"]) <= _shared(hass, entry, listed)


def projected(hass: HomeAssistant, entry: AulaConfigEntry, listed: Unsettled) -> dict[str, Any]:
    """The arguments the change `listed` was sent with, as kept, as the entry makes it: through
    the entry, of those of its children the entry has, enabled, alone."""
    arguments = listed["arguments"]
    if "child_ids" not in arguments:
        return {**arguments, "entry_id": entry.entry_id}
    own = {child.id for child in enabled_children(hass, entry)}
    return {**arguments, "entry_id": entry.entry_id, "child_ids": [child_id for child_id in arguments["child_ids"] if child_id in own]}


async def _ready(entry: AulaConfigEntry, runtime: AulaRuntimeData, prepare: Callable[[], Awaitable[Prepared[Any]]]) -> Prepared[Any]:
    """What `prepare` makes ready, where the entry is loaded still with `runtime` its runtime data
    once it is.

    Raises:
        NotFoundError: The entry was unloaded meanwhile, whatever `prepare` raised.
        FamilyActionError: `prepare` raises it.
    """
    try:
        prepared = await prepare()
    except Exception:
        _still_loaded(entry, runtime)
        raise
    _still_loaded(entry, runtime)
    return prepared


async def _prepared(entry: AulaConfigEntry, runtime: AulaRuntimeData, prepare: Callable[[], Awaitable[Prepared[Any]]]) -> Prepared[Any] | None:
    """What `prepare` makes ready, as `_ready` tells it; None where Aula cannot be read to make it ready."""
    try:
        return await _ready(entry, runtime, prepare)
    except AulaError as err:
        _LOGGER.warning("Whether a change was done in Aula could not be read: %s", err)
        return None


def _after(entry: AulaConfigEntry, runtime: AulaRuntimeData, prepared: Prepared[Any], changed: Changed[Any]) -> None:
    """Read again, in the background, what the change done touched, where the entry is loaded still
    with `runtime` its runtime data; a failure is logged alone, as the change is done all the same."""
    if prepared.after is None or not _loaded_as(entry, runtime):
        return
    try:
        prepared.after(changed)
    except Exception as err:
        _LOGGER.warning("What a change done in Aula touched could not be read again: %s", error_text(err))


async def read_back_from(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    command: str,
    arguments: Mapping[str, Any],
    prepare: Callable[[], Awaitable[Prepared[Any]]],
    listed: Unsettled | None = None,
) -> Result:
    """What the check `prepare` makes ready of the change `command` with its own `arguments`, as
    validated, made through the entry, finds, as `read_back` tells it, sending nothing; UNKNOWN
    where Aula cannot be read to make it ready.

    The change is the one `listed` unsettled, or else the one listed through the entry that does
    the same, if any. A listed change is read back through the entry once for every check of it
    through the entry at the same time, each told the same. A check that holds to what was read
    before the change was sent holds to what the listed change kept of it, and is UNKNOWN without.
    Where the entry lacks a child of the change another loaded entry has, it reads back the
    entry's part alone, and leaves the change listed as it is; otherwise the change is listed as
    checking while it is read, where it was unknown, and no more once it is found done or not
    done, where it is not out. Where it is found done, what it touched is read again, in the
    background.

    Raises:
        NotFoundError: The entry was unloaded while it was made ready.
        FamilyActionError: `prepare` raises it, but for an error of Aula's.
    """
    runtime = entry.runtime_data
    if listed is None:
        prepared = await _prepared(entry, runtime, prepare)
        if prepared is None:
            return Result.UNKNOWN
        listed = unsettled_of(hass).find(_same(entry, command, arguments), lambda found: listed_through(hass, entry, found))
        if listed is None:
            return await _read(entry, runtime, None, prepared)

        async def ready() -> Prepared[Any]:
            return prepared

        prepare = ready
    whole = whole_through(hass, entry, listed)
    key = f"{listed['id']}/{entry.entry_id}"
    return await unsettled_of(hass).async_read_once(key, lambda: _read_listed(hass, entry, runtime, listed["id"], prepare, whole))


async def _read_listed(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    runtime: AulaRuntimeData,
    listed_id: str,
    prepare: Callable[[], Awaitable[Prepared[Any]]],
    whole: bool,
) -> Result:
    """What the check `prepare` makes ready finds of the change listed as `listed_id`, its status
    kept where `whole`, as `read_back_from` tells it."""
    unsettled = unsettled_of(hass)
    listed = unsettled.get(listed_id)
    status = None if listed is None else listed["status"]
    checking = whole and status == Status.UNKNOWN
    if checking:
        unsettled.async_set(listed_id, Status.CHECKING)
    found = Result.UNKNOWN
    try:
        prepared = await _prepared(entry, runtime, prepare)
        if prepared is not None:
            found = await _read(entry, runtime, None if listed is None else listed["baseline"], prepared)
    finally:
        if whole and status != Status.SENDING and found is not Result.UNKNOWN:
            unsettled.async_settle(listed_id)
        elif checking:
            unsettled.async_set(listed_id, Status.UNKNOWN)
    return found


async def _read(entry: AulaConfigEntry, runtime: AulaRuntimeData, kept: Mapping[str, Any] | None, prepared: Prepared[Any]) -> Result:
    """What the check `prepared` holds finds, held to what was `kept` of what was read before the
    change was sent where it holds to that; what the change touched is read again where it is
    found done."""
    check = prepared.check
    if prepared.baseline is not None:
        if kept is None:
            return Result.UNKNOWN
        check = prepared.baseline.check(kept)
    found, value = await read_back(check)
    if found is Result.DONE:
        _after(entry, runtime, prepared, Changed(value, after_error=True))
    return found


async def _change[T](hass: HomeAssistant, entry: AulaConfigEntry, send: Callable[[], Awaitable[T]], check: Check[T]) -> Changed[T]:
    """Send a change once: Aula's answer; or, where it went out without a good answer and `check`
    finds it done, what the check found.

    Raises:
        NotDoneError: It went out without a good answer, and `check` finds it not done.
        UnknownError: It went out without a good answer, and `check` cannot tell.
        AulaError: It could not be sent, or Aula refused it: it was not done.
        FamilyActionError: As `_aula` raises.
    """
    try:
        return Changed(await _aula(hass, entry, send))
    except _Unconfirmed as err:
        _LOGGER.warning("A change went out without a good answer; reading back whether it was done: %s", err)
    except AulaError as err:
        if err.translation_key != "cannot_connect":
            raise
        text = err.placeholders["error"]
        raise AulaError("not_sent", f"It was not done: {text}", {"error": text}) from None
    found, value = await read_back(check)
    if found is Result.NOT_DONE:
        raise NotDoneError("not_done", "It went out without a good answer, and it was not done")
    if found is Result.UNKNOWN:
        raise UnknownError("unknown", "Aula is not answering now, so whether it was done cannot be seen")
    return Changed(value, after_error=True)


def _answering(**fields: Any) -> Callable[[Changed[Any]], Awaitable[dict[str, Any]]]:
    """What a change answers once sent: `fields`."""

    async def finish(changed: Changed[Any]) -> dict[str, Any]:
        return changed.answer(**fields)

    return finish


def _plans_read(entry: AulaConfigEntry, child_ids: Iterable[int]) -> Callable[[Changed[Any]], None]:
    """What reads the children's plans again, in the background."""
    children = tuple(child_ids)

    def after(_: Changed[Any]) -> None:
        entry.runtime_data.plans.async_changed(children)

    return after


def _reading(entry: AulaConfigEntry, *parts: str) -> Callable[[Changed[Any]], None]:
    """What reads the entry's `parts` again, in the background."""

    def after(_: Changed[Any]) -> None:
        entry.runtime_data.data_coordinator.async_read_soon(*parts)

    return after


async def run(hass: HomeAssistant, entry: AulaConfigEntry, sending: Sending, prepare: Callable[[], Awaitable[Prepared[Any]]]) -> dict[str, Any]:
    """Send the change `sending` tells, as `prepare` makes it ready, once, where there is something
    to send; what it answers. Once it is done, as Aula answered or as its check found, what it
    touched is read again, in the background.

    It is listed unsettled, with what its check holds to that was read before, from before it is
    sent, written first, until Aula's answer or its check tells it done or not done, or Aula
    refused it; where neither can tell, it stays listed.

    Raises:
        NotFoundError: The entry was unloaded while it was made ready; nothing is sent.
        UnsettledError: A change that does the same in Aula is listed unsettled, through any
            entry; nothing is sent.
        AulaError: It could not be listed on disk first; nothing is sent.
        FamilyActionError: The change is refused, or as `_change` raises.
    """
    runtime = entry.runtime_data
    prepared = await _ready(entry, runtime, prepare)
    children = children_of(sending.command, sending.arguments, prepared.children)
    unsettled = unsettled_of(hass)
    if unsettled.find(_same(entry, sending.command, sending.arguments)) is not None:
        raise UnsettledError("unsettled", "Not sent: the same change was sent before, and whether it was done is not yet known")
    if prepared.refused is not None:
        raise prepared.refused
    if prepared.send is None:
        return prepared.unsent
    baseline = None if prepared.baseline is None else prepared.baseline.kept
    # Listed before anything awaits, so that the same change sent meanwhile finds it.
    listed = unsettled.async_add(sending.command, as_sent(entry.entry_id, sending.arguments), sending.user_id, children, baseline)
    # Settled until it is sent, so that a failed write or a cancel before then lists it no more.
    settled = True
    try:
        try:
            await unsettled.async_write()
        except WriteFailedError as err:
            raise AulaError("not_written", f"It could not be written down before it was sent, so it was not sent: {err}", {"error": str(err)}) from None
        settled = False
        changed = await _change(hass, entry, prepared.send, prepared.check)
        settled = True
    except UnknownError:
        raise
    except FamilyActionError:
        settled = True
        raise
    finally:
        if settled:
            unsettled.async_settle(listed)
        else:
            unsettled.async_set(listed, Status.UNKNOWN)
    try:
        return await prepared.finish(changed)
    finally:
        _after(entry, runtime, prepared, changed)


async def fresh_notifications(hass: HomeAssistant, entry: AulaConfigEntry) -> list[AulaNotification]:
    """Aula's notifications to the entry's guardian, read now."""
    coordinator = entry.runtime_data.data_coordinator
    children = coordinator.data.children if coordinator.data else []
    return await _aula(hass, entry, lambda: entry.runtime_data.client.get_notifications(children))


def _clock(value: time | None) -> str | None:
    return None if value is None else value.strftime("%H:%M")


def today(entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The child's presence today, with the times the family planned it to come and go, never
    Aula's defaults, whether it is sick and since when, and its vacation requests to answer."""
    runtime = entry.runtime_data
    data = runtime.data_coordinator.data
    day = dt_util.now().date()
    overview = data.overview(child.id)
    sick_today = overview.status == AulaPresenceStatus.SICK if overview is not None else runtime.memory.was_sick(child.id, day)
    since = runtime.memory.sick_since(child.id, day, sick_today)
    return {
        "presence": None if overview is None else {
            "status": overview.status,
            "check_in": _clock(overview.check_in_time),
            "check_out": _clock(overview.check_out_time),
            "planned_in": _clock(planned_in(overview)),
            "planned_out": _clock(planned_out(overview)),
            "exit_with": overview.exit_with or None,
        },
        "sick": {
            "route": data.sick_routes.get(child.id, AulaSickReportRoute.NONE).value,
            "today": sick_today,
            "since": None if since is None else since.isoformat(),
            "wrote_yesterday": runtime.memory.wrote_on(child.id, previous_school_day(day)),
        },
        "vacation_requests_pending": len(pending_vacation_requests(data, child)),
    }


def sick_done(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, sick: bool) -> Check[AulaSickReportRoute]:
    """Whether the child is told as reported sick today where it is to be `sick`, or as not, with
    the way it is reported along where it is; None on a day after the check was made, as Aula tells
    only today's presence."""
    day = dt_util.now().date()

    async def check() -> Done[AulaSickReportRoute] | bool | None:
        if dt_util.now().date() != day:
            return None
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.check_sick_report(child))
        if found.sick_today is None:
            return None
        return Done(found.route) if found.sick_today is sick else False

    return check


async def prepare_report_sick(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> Prepared[AulaSickReportRoute]:
    """Report the child sick today, the way Aula offers; it answers the way it was reported."""
    runtime = entry.runtime_data

    async def finish(changed: Changed[AulaSickReportRoute]) -> dict[str, Any]:
        runtime.memory.note_sick(child.id, dt_util.now().date())
        return changed.answer(route=(changed.value or AulaSickReportRoute.AULA).value)

    return Prepared(
        sick_done(hass, entry, child, True), lambda: runtime.client.report_sick(child), finish, after=_reading(entry, DAILY_OVERVIEWS)
    )


async def check_sick_report(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """What reporting the child sick would do, found without sending anything."""
    check = await _aula(hass, entry, lambda: entry.runtime_data.client.check_sick_report(child))
    return {
        "route": check.route.value,
        "child_found": check.found,
        "same_institution": check.same_institution,
        "sick_today": check.sick_today,
        "would_send": check.request,
    }


async def prepare_undo_sick(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> Prepared[AulaSickReportRoute]:
    """Take back today's report that the child is sick, which only Aula's presence module takes;
    it answers the way it was taken back."""
    runtime = entry.runtime_data

    async def undo() -> AulaSickReportRoute:
        await runtime.client.undo_sick(child)
        return AulaSickReportRoute.AULA

    async def finish(changed: Changed[AulaSickReportRoute]) -> dict[str, Any]:
        runtime.memory.forget_sick(child.id, dt_util.now().date())
        return changed.answer(route=AulaSickReportRoute.AULA.value)

    return Prepared(sick_done(hass, entry, child, False), undo, finish, after=_reading(entry, DAILY_OVERVIEWS))


def _household(hass: HomeAssistant) -> set[int]:
    """The institution profile ids of the guardians of every loaded entry."""
    entries = cast(list[AulaConfigEntry], hass.config_entries.async_loaded_entries(DOMAIN))
    return {
        own.id
        for entry in entries
        for profile in entry.runtime_data.data_coordinator.data.profiles
        for own in profile.institution_profiles
    }


def _family(hass: HomeAssistant) -> set[str]:
    """The names of the guardians of every loaded entry."""
    entries = cast(list[AulaConfigEntry], hass.config_entries.async_loaded_entries(DOMAIN))
    return {profile.name for entry in entries for profile in entry.runtime_data.data_coordinator.data.profiles}


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)


def _last_activity(thread: AulaMessageThread) -> datetime:
    return _aware(thread.latest_message.send_datetime if thread.latest_message is not None else thread.started_datetime)


def _can_reply(thread: AulaMessageThread) -> bool:
    return not thread.is_thread_or_subscription_deleted


async def _about(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, wanted: Sequence[int]) -> list[AulaMessageThread]:
    """The threads of the newest page about the child, and those `wanted` about it from further back.

    Those wanted that are not among the newest about the child are looked for in one pass over
    Aula's list of threads, from the newest page, as far as it is searched; the newest page is
    read once.
    """
    return await _aula(hass, entry, lambda: entry.runtime_data.client.threads_about(child, wanted))


async def threads(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, wanted: Sequence[int] = ()) -> dict[str, Any]:
    """The threads about the child, newest first, with the one remembered for it and whether it is to be asked again.

    The thread remembered for the child, and those `wanted`, are found further back than the
    newest page too, where they are about the child.
    """
    runtime = entry.runtime_data
    remembered = runtime.memory.thread(child.id)
    remembered_id = None if remembered is None else remembered["id"]
    found = await _about(hass, entry, child, [*([] if remembered_id is None else [remembered_id]), *wanted])
    family = _family(hass)
    thread = next((thread for thread in found if thread.id == remembered_id), None)
    year = dt_util.start_of_local_day(school_year_start(dt_util.now().date()))
    stale = remembered_id is not None and (thread is None or _aware(thread.started_datetime) < year or not _can_reply(thread))
    return {
        "threads": [
            {
                "thread_id": thread.id,
                "subject": thread.subject,
                "last_activity": _last_activity(thread).isoformat(),
                "employees": [recipient.full_name for recipient in thread.recipients if recipient.full_name not in family],
                "can_reply": _can_reply(thread),
            }
            for thread in sorted(found, key=_last_activity, reverse=True)
        ],
        "remembered": remembered_id,
        "remembered_stale": stale,
    }


def _plain(html: str) -> str:
    """The words of `html`, without its markup, one space between each."""
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


def _newer(message: AulaMessage, than: Mapping[str, Any]) -> bool:
    """Whether `message` was sent after the message `than` tells, by its `message_id` and `sent`
    time, or is another sent at the same time."""
    sent, before = _aware(message.send_datetime), dt_util.parse_datetime(str(than["sent"]))
    return before is not None and (sent > before or (sent == before and message.id != than["message_id"]))


def newest_of(thread: AulaMessageThread) -> dict[str, Any]:
    """The id and time of the newest message `thread` tells, None for each where it tells none."""
    newest = thread.latest_message
    return {"message_id": None, "sent": None} if newest is None else {"message_id": newest.id, "sent": _aware(newest.send_datetime).isoformat()}


def replied(hass: HomeAssistant, entry: AulaConfigEntry, thread: AulaMessageThread, text: str, before: Mapping[str, Any]) -> Check[str | None]:
    """Whether the newest message of the guardian's in the thread is newer than the message
    `before` tells, as `newest_of` tells it, and holds `text`, as plain text, with that message's id
    where it does; None where `before` tells no message to hold it to."""

    async def check() -> Done[str | None] | bool | None:
        if before.get("sent") is None:
            return None
        messages = await _aula(hass, entry, lambda: entry.runtime_data.client.get_messages(thread))
        guardian, _ = _own(entry)
        own = [message for message in messages if message.sender is not None and message.sender.institution_profile_id in guardian]
        newest = max(own, key=lambda message: _aware(message.send_datetime), default=None)
        if newest is None or not _newer(newest, before) or newest.text is None:
            return False
        return Done(newest.id) if _plain(newest.text.html) == " ".join(text.split()) else False

    return check


def _replied_since(hass: HomeAssistant, entry: AulaConfigEntry, thread: AulaMessageThread, text: str) -> Baseline[str | None]:
    """What a reply's check holds to: the newest message of the thread before it was sent."""
    return Baseline(newest_of(thread), lambda kept: replied(hass, entry, thread, text, kept))


def _not_repliable(thread_id: int) -> NotFoundError:
    return NotFoundError("thread_not_found", "No thread about the child can be replied in with that id", {"thread_id": str(thread_id)})


async def prepare_reply(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, thread_id: int, text: str) -> Prepared[str | None]:
    """Reply in a thread about the child, remember it as the child's, and mark the thread read to
    the reply. It is refused (`NotFoundError`) where the thread is not one about the child that
    can be replied in."""
    runtime = entry.runtime_data
    found = await _about(hass, entry, child, [thread_id])
    thread = next((thread for thread in found if thread.id == thread_id), None)
    if thread is None:
        return Prepared(_untold, None, _answering(), refused=_not_repliable(thread_id))

    async def finish(changed: Changed[str | None]) -> dict[str, Any]:
        runtime.memory.note_wrote(child.id, thread_id, dt_util.now())
        await _read_after_reply(runtime, thread, changed.value)
        return changed.answer()

    return Prepared(
        replied(hass, entry, thread, text, newest_of(thread)),
        lambda: runtime.client.reply(thread_id, text),
        finish,
        refused=None if _can_reply(thread) else _not_repliable(thread_id),
        baseline=_replied_since(hass, entry, thread, text),
        after=_replied_read(entry, thread),
    )


async def _read_after_reply(runtime: AulaRuntimeData, thread: AulaMessageThread, sent: str | None) -> bool:
    """Mark a thread just replied in read to the reply, and delete Aula's notifications of its
    messages, as writing in it in Aula's portal leaves nothing in it unread; whether it was marked.

    The reply has gone: nothing here fails it, so that it is never sent again.
    """
    client = runtime.client
    if thread.sensitive:
        return False
    try:
        if sent is not None:
            await client.mark_read_to(thread.id, sent)
        notes = about_thread(await client.get_notifications(runtime.data_coordinator.data.children), thread.id)
        if notes:
            await client.delete_notifications(list(notes))
    except Exception as err:
        _LOGGER.warning("A reply was sent, but its thread could not be marked read: %s", error_text(err))
        return False
    return sent is not None


def _replied_read(entry: AulaConfigEntry, thread: AulaMessageThread) -> Callable[[Changed[Any]], None]:
    """What reads again, in the background, after a reply in `thread`: the threads where it is
    sensitive, and the threads and the notifications where it is not."""
    return _reading(entry, MESSAGE_THREADS) if thread.sensitive else _reading(entry, NOTIFICATIONS, MESSAGE_THREADS)


def _own(entry: AulaConfigEntry) -> tuple[set[int], dict[int, int]]:
    """The guardian's institution profile ids, and the children's ids by their profile ids."""
    data = entry.runtime_data.data_coordinator.data
    guardian = {own.id for profile in data.profiles for own in profile.institution_profiles}
    return guardian, {child.profile_id: child.id for child in data.children}


def _sender(recipient: AulaThreadRecipient | None, guardian: set[int]) -> dict[str, Any]:
    """Who wrote, as the cards show it: their name and role, and whether it was the guardian."""
    if recipient is None:
        return {"name": None, "role": "", "own": False}
    own = recipient.institution_profile_id in guardian
    return {"name": recipient.full_name or None, "role": recipient.role, "own": own}


def _thread(entry: AulaConfigEntry, thread_id: int) -> AulaMessageThread:
    """The thread `thread_id` among the newest page of the entry's threads, as last read.

    Raises:
        NotFoundError: It is not there.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    found = entry.runtime_data.data_coordinator.data.message_threads
    thread = next((item for item in found if item.id == thread_id), None)
    if thread is None:
        raise NotFoundError("thread_not_found", "No such thread among the newest", {"thread_id": str(thread_id)})
    if thread.sensitive:
        raise NotSupportedError("thread_sensitive", "The thread is marked sensitive; read it in Aula")
    return thread


def _threads_answer(entry: AulaConfigEntry, found: Sequence[AulaMessageThread], more: bool, unread: bool) -> dict[str, Any]:
    """A page of threads as they are listed, the one with the newest message first, and whether more follow."""
    return {"threads": [thread_answer(entry, thread, unread) for thread in sorted(found, key=_last_activity, reverse=True)], "more": more}


def message_threads(entry: AulaConfigEntry, unread: bool) -> dict[str, Any]:
    """The newest page of the entry's message threads as last read, the one with the newest
    message first, and whether Aula has more further back; without `unread`, each is read. A
    thread marked sensitive says so, and nothing of what it holds."""
    data = entry.runtime_data.data_coordinator.data
    return _threads_answer(entry, data.message_threads, data.more_threads, unread)


async def thread_page(hass: HomeAssistant, entry: AulaConfigEntry, page: int, unread: bool) -> dict[str, Any]:
    """The `page`th page of the entry's message threads, 0 the newest, as `message_threads`
    answers; read from Aula now, once, and kept nowhere."""
    read = await _aula(hass, entry, lambda: entry.runtime_data.client.get_message_thread_page(page))
    return _threads_answer(entry, read.threads, read.more, unread)


def thread_answer(entry: AulaConfigEntry, thread: AulaMessageThread, unread: bool) -> dict[str, Any]:
    """A thread as it is listed; without `unread`, it is read. One marked sensitive says so, and
    nothing of what it holds."""
    guardian, children = _own(entry)
    return {
        "id": thread.id,
        "subject": thread.subject,
        "time": _last_activity(thread).isoformat(),
        "text": None if thread.sensitive or thread.latest_message is None or thread.latest_message.text is None else thread.latest_message.text.html,
        "read": thread.read or not unread,
        "sensitive": thread.sensitive,
        "children": [children[child.profile_id] for child in thread.regarding_children if child.profile_id in children],
        "from": _sender(thread.creator, guardian)["name"],
    }


async def _on_page(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int) -> tuple[AulaMessageThread | None, bool]:
    """The thread `thread_id` on the `page`th page of the entry's threads, 0 the newest, or None,
    and whether more pages follow it."""
    read = await _aula(hass, entry, lambda: entry.runtime_data.client.get_message_thread_page(page))
    return next((thread for thread in read.threads if thread.id == thread_id), None), read.more


async def _near(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int) -> AulaMessageThread | None:
    """The thread `thread_id` on the `page`th page of the entry's threads, or on the page before or
    after it; None where none of them has it."""
    found, more = await _on_page(hass, entry, thread_id, page)
    # A new thread moves the others a place further back, and one gone a place nearer. The newest
    # page has just been looked at as last read.
    if found is None and page > 1:
        found, _ = await _on_page(hass, entry, thread_id, page - 1)
    if found is None and more:
        found, _ = await _on_page(hass, entry, thread_id, page + 1)
    return found


async def _found_thread(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None = None) -> AulaMessageThread:
    """The thread `thread_id` among the newest page of the entry's threads, as last read, or read
    from further back in Aula's list of them: first on the `page`th page it was listed on and the
    pages beside it, where `page` is given, then from the newest, as far as Aula's list is searched.

    Raises:
        NotFoundError: Aula's list has no such thread.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    try:
        return _thread(entry, thread_id)
    except NotFoundError:
        further = None if page is None else await _near(hass, entry, thread_id, page)
    if further is None:
        further = (await _aula(hass, entry, lambda: entry.runtime_data.client.find_threads([thread_id]))).get(thread_id)
    if further is None:
        raise NotFoundError("thread_not_found", "No such thread", {"thread_id": str(thread_id)})
    if further.sensitive:
        raise NotSupportedError("thread_sensitive", "The thread is marked sensitive; read it in Aula")
    return further


async def thread_messages(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, unread: bool, page: int | None = None) -> dict[str, Any]:
    """A thread's newest page of messages, the newest first, found further back than the newest
    page of threads too; without `unread`, the thread is read. Reading them leaves the thread as
    Aula has it, read or not. An unread thread names the newest message it was read to, as its
    read mark was before the messages were read; null where none was. `page` is the page of
    threads it was listed on, where known."""
    client = entry.runtime_data.client
    thread = await _found_thread(hass, entry, thread_id, page)
    messages = await _aula(hass, entry, lambda: client.get_messages(thread))
    guardian, children = _own(entry)
    return {
        "thread": {
            "id": thread.id,
            "subject": thread.subject,
            "read": thread.read or not unread,
            "last_read": None if thread.read or not unread else thread.last_read_message_id,
            "children": [children[child.profile_id] for child in thread.regarding_children if child.profile_id in children],
        },
        "messages": [
            {
                "id": message.id,
                "kind": message.message_type,
                "time": _aware(message.send_datetime).isoformat(),
                "html": message.text.html if message.text else "",
                "from": _sender(message.sender, guardian),
                "attachments": [
                    {"name": attachment.name, "kind": str(attachment.kind), "url": attachment.url, "thumbnail": attachment.thumbnail_url}
                    for attachment in message.attachments
                ],
            }
            for message in messages
        ],
    }


async def prepare_reply_all(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, text: str, page: int | None = None) -> Prepared[str | None]:
    """Reply to everyone in a thread, once, found further back than the newest page of threads
    too, and mark the thread read to the reply; it answers whether it was marked. `page` is the
    page of threads it was listed on, where known.

    It is refused where Aula's list has no such thread or it cannot be replied in
    (`NotFoundError`), or it is marked sensitive, to be read in Aula alone (`NotSupportedError`).
    """
    runtime = entry.runtime_data
    try:
        thread = await _found_thread(hass, entry, thread_id, page)
    except (NotFoundError, NotSupportedError) as err:
        return Prepared(_untold, None, _answering(), refused=err)
    unrepliable = NotFoundError("thread_not_found", "The thread cannot be replied in", {"thread_id": str(thread_id)})

    async def finish(changed: Changed[str | None]) -> dict[str, Any]:
        return changed.answer(read=await _read_after_reply(runtime, thread, changed.value))

    return Prepared(
        replied(hass, entry, thread, text, newest_of(thread)),
        lambda: runtime.client.reply(thread_id, text),
        finish,
        refused=None if _can_reply(thread) else unrepliable,
        baseline=_replied_since(hass, entry, thread, text),
        after=_replied_read(entry, thread),
    )


async def prepare_mark_thread_read(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None = None) -> Prepared[bool]:
    """Tell Aula the guardian has read the thread to its newest message, as opening it in Aula
    does, once, found further back than the newest page of threads too; it answers whether there
    was a message to read. The threads are read again after, in the background. `page` is the page
    of threads it was listed on, where known.

    It is refused where Aula's list has no such thread (`NotFoundError`), or it is marked
    sensitive, to be read in Aula alone (`NotSupportedError`).
    """
    runtime = entry.runtime_data
    check = thread_marked(hass, entry, thread_id, page, True)
    after = _reading(entry, MESSAGE_THREADS)

    async def finish(changed: Changed[bool]) -> dict[str, Any]:
        return changed.answer(marked=bool(changed.value))

    try:
        thread = await _found_thread(hass, entry, thread_id, page)
    except (NotFoundError, NotSupportedError) as err:
        return Prepared(check, None, finish, refused=err, after=after)

    async def mark() -> bool:
        return await runtime.client.mark_thread_read(thread) is not None

    return Prepared(check, mark, finish, after=after)


def thread_marked(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None, read: bool) -> Check[bool]:
    """Whether the thread `thread_id`, read anew as `_found_thread` reads it from further back,
    is read by its own read mark where it is to be `read`, or unread, telling that it was marked;
    None where it is not found."""

    async def check() -> Done[bool] | bool | None:
        found = None if page is None else await _near(hass, entry, thread_id, page)
        if found is None:
            found = (await _aula(hass, entry, lambda: entry.runtime_data.client.find_threads([thread_id]))).get(thread_id)
        if found is None:
            return None
        return Done(True) if found.read is read else False

    return check


async def prepare_mark_thread_unread(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None = None) -> Prepared[bool]:
    """Tell Aula the guardian has not read the thread, as "Markér som ulæst" in Aula does, once,
    found further back than the newest page of threads too; it answers whether it was sent, which
    it is not where Aula told no subscription to the thread. The threads and the notifications, to
    which Aula adds one of the thread, are read again after, in the background. `page` is the page
    of threads it was listed on, where known.

    It is refused where Aula's list has no such thread (`NotFoundError`), or it is marked
    sensitive, to be read in Aula alone (`NotSupportedError`).
    """
    runtime = entry.runtime_data
    check = thread_marked(hass, entry, thread_id, page, False)
    after = _reading(entry, MESSAGE_THREADS, NOTIFICATIONS)

    async def finish(changed: Changed[bool]) -> dict[str, Any]:
        return changed.answer(marked=bool(changed.value))

    try:
        thread = await _found_thread(hass, entry, thread_id, page)
    except (NotFoundError, NotSupportedError) as err:
        return Prepared(check, None, finish, refused=err, after=after)
    return Prepared(check, lambda: runtime.client.mark_thread_unread(thread), finish, after=after)


def _notifications(entry: AulaConfigEntry) -> list[AulaNotification]:
    """Aula's notifications, as the entry read them last."""
    data = entry.runtime_data.data_coordinator.data
    return data.notifications if data else []


def _post(post: AulaPost, unread: frozenset[int]) -> dict[str, Any]:
    """A post as it is told, unread where its id is among `unread`."""
    return {
        "id": post.id,
        "title": post.title,
        "html": post.html,
        "time": post.timestamp.isoformat(),
        "unread": post.id in unread,
        "important": post.is_important,
        "important_from": post.important_from.isoformat() if post.important_from else None,
        "important_to": post.important_to.isoformat() if post.important_to else None,
        "author": post.author,
        "institution": post.institution,
        "groups": post.groups,
        "comments": post.comment_count,
        "children": post.children,
        "attachments": [
            {"name": attachment.name, "url": attachment.url, "thumbnail": attachment.thumbnail_url, "media": attachment.is_media}
            for attachment in post.attachments
        ],
    }


def _unread_posts(entry: AulaConfigEntry, unread: bool) -> frozenset[int]:
    return unread_posts(_notifications(entry)) if unread else frozenset[int]()


def posts(entry: AulaConfigEntry, unread: bool) -> dict[str, Any]:
    """The newest posts of the entry's news feed as last read, each saying whether it is unread:
    while Aula has a notification of it, and only with `unread`."""
    found = entry.runtime_data.posts_coordinator.data
    unread_ids = _unread_posts(entry, unread)
    return {"posts": [_post(post, unread_ids) for post in found.posts]}


async def fresh[T](coordinator: ShownCoordinator[T]) -> T:
    """What a coordinator of what is shown holds, read first where showing it would read it.

    Raises:
        AulaError: Nothing has been read, and it could not be.
    """
    try:
        return await coordinator.async_fresh()
    except UpdateFailed:
        failed = coordinator.last_exception
        if isinstance(failed, ConfigEntryAuthFailed):
            raise AulaError("login_expired", "The login to Aula has expired. Log in with MitID again.") from None
        text = (failed.translation_placeholders or {}).get("error", "") if isinstance(failed, UpdateFailed) else ""
        raise AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text}) from None


async def fresh_posts(entry: AulaConfigEntry, unread: bool) -> dict[str, Any]:
    """The newest posts of the entry's news feed, read where showing them would read them; as `posts`."""
    await fresh(entry.runtime_data.posts_coordinator)
    return posts(entry, unread)


async def post(hass: HomeAssistant, entry: AulaConfigEntry, post_id: int, unread: bool) -> dict[str, Any]:
    """The post `post_id` as Aula tells it alone, read now; reading it may tell Aula the post was read.

    Raises:
        NotFoundError: Aula has no such post for the guardian.
    """
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_post(post_id))
    if found is None:
        raise NotFoundError("post_not_found", "No such post", {"post_id": str(post_id)})
    return {"post": _post(found, _unread_posts(entry, unread))}


async def prepare_mark_post_seen(hass: HomeAssistant, entry: AulaConfigEntry, post_id: int) -> Prepared[list[AulaNotification]]:
    """Tell Aula the guardian has seen the post, as opening it in Aula does, once; it answers how
    many of Aula's notifications of it went.

    Aula's notifications of the post are deleted, read anew first; where there are none, nothing
    is sent. The entry reads its notifications again after.
    """
    client = entry.runtime_data.client
    seen = about_post(await fresh_notifications(hass, entry), post_id)

    send = (lambda: client.delete_notifications(list(seen))) if seen else None
    return Prepared(post_seen(hass, entry, post_id), send, _answering(marked=len(seen)), {"marked": 0}, after=_reading(entry, NOTIFICATIONS))


def post_seen(hass: HomeAssistant, entry: AulaConfigEntry, post_id: int) -> Check:
    """Whether Aula has no notification of the post, read anew."""

    async def check() -> bool:
        return not about_post(await fresh_notifications(hass, entry), post_id)

    return check


def album_answer(album: AulaAlbum, unread: int) -> dict[str, Any]:
    """An album as it is told, with how many of its pictures and videos are unseen."""
    return {
        "id": album.id,
        "title": album.title,
        "description": album.description,
        "time": album.created.isoformat() if album.created else None,
        "creator": album.creator,
        "thumbnails": album.thumbnails,
        "unread": unread,
    }


def albums(entry: AulaConfigEntry, unread: bool) -> dict[str, Any]:
    """The newest albums of the entry's gallery as last read, each with how many of its pictures and
    videos are unseen: while Aula has a notification of them, and only with `unread`."""
    found = entry.runtime_data.albums_coordinator.data
    unseen = unread_pictures(_notifications(entry)).albums if unread else dict[int, frozenset[int]]()
    return {"albums": [album_answer(album, len(unseen.get(album.id, frozenset[int]()))) for album in found]}


async def fresh_albums(entry: AulaConfigEntry, unread: bool) -> dict[str, Any]:
    """The newest albums of the entry's gallery, read where showing them would read them; as `albums`."""
    await fresh(entry.runtime_data.albums_coordinator)
    return albums(entry, unread)


def _media(media: AulaMedia, own: set[int], unseen: frozenset[int]) -> dict[str, Any]:
    """A picture or video as it is told, with the entry's children `own` tagged in it, unseen where
    its id is among `unseen`."""
    return {
        "id": media.id,
        "video": media.is_video,
        "title": media.title,
        "description": media.description,
        "time": media.created.isoformat() if media.created else None,
        "thumbnail": media.thumbnail_url,
        "large": media.large_url,
        "url": media.url,
        "children": [child for child in media.children if child in own],
        "unread": media.id in unseen,
        "by": media.creator,
        "tagged": media.tagged,
    }


def _own_children(entry: AulaConfigEntry) -> set[int]:
    coordinator = entry.runtime_data.data_coordinator
    return {child.id for child in (coordinator.data.children if coordinator.data else [])}


def _unseen(entry: AulaConfigEntry, unread: bool) -> UnreadPictures:
    return unread_pictures(_notifications(entry) if unread else [])


async def album(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int, index: int, unread: bool) -> dict[str, Any]:
    """An album of the entry's gallery and its pictures and videos, the newest first, from the
    `index`th; each says the entry's children tagged in it, and whether it is unseen, only with
    `unread`."""
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator

    async def read() -> AulaAlbumMedia:
        return await client.get_album_media(coordinator.data.profiles, album_id, index, MEDIA)

    page = await _aula(hass, entry, read)
    unseen = _unseen(entry, unread)
    own = _own_children(entry)
    return {
        "album": album_answer(page.album, len(unseen.albums.get(album_id, frozenset[int]()))) if page.album else None,
        "total": page.total,
        "index": index,
        "media": [_media(media, own, unseen.media) for media in page.media],
    }


async def media(hass: HomeAssistant, entry: AulaConfigEntry, media_id: int, unread: bool) -> dict[str, Any]:
    """The picture or video `media_id` as Aula tells it alone, read now; as an album's, and whether
    it is unseen only with `unread`.

    Raises:
        NotFoundError: Aula has no such picture or video for the guardian, or has deleted it.
    """
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_media(media_id))
    if found is None:
        raise NotFoundError("media_not_found", "No such picture or video", {"media_id": str(media_id)})
    return {"media": _media(found, _own_children(entry), _unseen(entry, unread).media)}


async def _album_media_ids(entry: AulaConfigEntry, album_id: int) -> set[int]:
    """The ids of every picture and video of the album, read a page at a time."""
    client = entry.runtime_data.client
    profiles = entry.runtime_data.data_coordinator.data.profiles
    found = set[int]()
    index = 0
    while True:
        page = await client.get_album_media(profiles, album_id, index, MEDIA)
        found.update(media.id for media in page.media)
        index += len(page.media)
        if not page.media or index >= page.total:
            return found


def _went(expected: list[AulaNotification], changed: Changed[list[AulaNotification]]) -> list[AulaNotification]:
    """The notifications a change deleting them deleted, as Aula told it, or `expected` where it told nothing."""
    return expected if changed.value is None else changed.value


def _marked(expected: list[AulaNotification]) -> Callable[[Changed[list[AulaNotification]]], Awaitable[dict[str, Any]]]:
    """What a change deleting notifications answers: how many went, as `_went` tells it."""

    async def finish(changed: Changed[list[AulaNotification]]) -> dict[str, Any]:
        return changed.answer(marked=len(_went(expected, changed)))

    return finish


def _marked_read(entry: AulaConfigEntry, expected: list[AulaNotification]) -> Callable[[Changed[list[AulaNotification]]], None]:
    """What reads the entry's notifications again, in the background, where a change deleting them
    deleted one: as Aula told it, or as `expected` tells it where Aula told nothing."""
    any_expected = bool(expected)

    def after(changed: Changed[list[AulaNotification]]) -> None:
        if any_expected if changed.value is None else changed.value:
            entry.runtime_data.data_coordinator.async_read_soon(NOTIFICATIONS)

    return after


async def prepare_mark_album_seen(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> Prepared[list[AulaNotification]]:
    """Tell Aula the guardian has seen every unseen picture and video of the album, as showing them
    in Aula does, once: the badges of those new and of those the guardian is tagged in are deleted;
    it answers how many went.

    The notifications are read anew first. A notification that the guardian is tagged in a picture
    names no album, so where there is one, the album's pictures are read to know whether it is
    one of them. Where there is nothing to mark, nothing is sent. The entry reads its notifications
    again after.
    """
    client = entry.runtime_data.client
    notes = await fresh_notifications(hass, entry)
    shown = sorted(await _unseen_of_album(hass, entry, album_id, notes))
    send = (lambda: client.mark_media_shown(shown, notes)) if shown else None
    went = shown_media(notes, shown)
    baseline = Baseline[list[AulaNotification]]({"shown": shown}, lambda kept: album_seen(hass, entry, kept["shown"]))
    return Prepared(album_seen(hass, entry, shown), send, _marked(went), {"marked": 0}, baseline=baseline, after=_marked_read(entry, went))


async def _unseen_of_album(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int, notes: Sequence[AulaNotification]) -> set[int]:
    """The ids of the album's pictures and videos `notes` tell as unseen.

    A notification that the guardian is tagged in a picture names no album, so where there is
    one, the album's pictures are read to know whether it is one of them.
    """
    unseen = unread_pictures(notes)
    shown = set(unseen.albums.get(album_id, frozenset[int]()))
    loose = unseen.media.difference(*unseen.albums.values())
    if loose:
        shown |= loose & await _aula(hass, entry, lambda: _album_media_ids(entry, album_id))
    return shown


def album_seen(hass: HomeAssistant, entry: AulaConfigEntry, shown: Iterable[int]) -> Check:
    """Whether Aula's notifications, read anew, have no badge that one of the pictures and videos
    `shown` is new or that the guardian is tagged in it."""

    async def check() -> bool:
        return not shown_media(await fresh_notifications(hass, entry), shown)

    return check


async def prepare_mark_media_shown(hass: HomeAssistant, entry: AulaConfigEntry, media_id: int) -> Prepared[list[AulaNotification]]:
    """Tell Aula the guardian has seen the picture or video `media_id`, as showing it in Aula does,
    once: the badges that it is new or that the guardian is tagged in it are deleted, found among
    the notifications last read; it answers how many went. Where there are none, nothing is sent.
    The entry reads its notifications again after one is deleted."""
    notes = _notifications(entry)
    went = shown_media(notes, [media_id])
    return Prepared(
        media_seen(hass, entry, media_id),
        lambda: entry.runtime_data.client.mark_media_shown([media_id], notes),
        _marked(went),
        after=_marked_read(entry, went),
    )


def media_seen(hass: HomeAssistant, entry: AulaConfigEntry, media_id: int) -> Check:
    """Whether Aula's notifications, read anew, have no badge that the picture or video is new or
    that the guardian is tagged in it."""

    async def check() -> bool:
        return not shown_media(await fresh_notifications(hass, entry), [media_id])

    return check


async def prepare_mark_album_opened(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> Prepared[list[AulaNotification]]:
    """Tell Aula the guardian has opened the album `album_id`, as opening it in Aula does, once: the
    notifications that it was shared or had pictures added are deleted, found among the
    notifications last read; it answers how many went. Where there are none, nothing is sent. The
    entry reads its notifications again after one is deleted."""
    notes = _notifications(entry)
    went = opened_album(notes, album_id)
    return Prepared(
        album_opened(hass, entry, album_id),
        lambda: entry.runtime_data.client.mark_album_opened(album_id, notes),
        _marked(went),
        after=_marked_read(entry, went),
    )


def album_opened(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> Check:
    """Whether Aula's notifications, read anew, have none that the album was shared or had pictures added."""

    async def check() -> bool:
        return not opened_album(await fresh_notifications(hass, entry), album_id)

    return check


async def opening_hours(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, start: date, end: date) -> dict[str, Any]:
    """The days the child's institution is closed, by name, and its hours from `start` to `end`.

    Raises:
        InvalidError: The period runs backward, or is longer than MAX_HOURS_DAYS.
    """
    if end < start or (end - start).days > MAX_HOURS_DAYS:
        raise InvalidError("invalid_period", f"The period must run forward and be at most {MAX_HOURS_DAYS} days", {"days": str(MAX_HOURS_DAYS)})
    client = entry.runtime_data.client
    closed = await _aula(hass, entry, lambda: client.get_closed_days([child]))
    days = await _aula(hass, entry, lambda: client.get_opening_hours([child], start, end))
    code = child.institution_code
    return {
        "closed_days": [
            {"name": day.name, "start": day.start_date.isoformat(), "end": day.end_date.isoformat()}
            for day in closed
            if day.institution_code == code
        ],
        "days": [
            {
                "date": day.day.isoformat(),
                "closed": day.closed,
                "open": day.open_time.strftime("%H:%M") if day.open_time else None,
                "close": day.close_time.strftime("%H:%M") if day.close_time else None,
            }
            for day in days
            if day.institution_code == code
        ],
    }


async def vacations(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The vacations registered for the child."""
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations([child]))
    return {
        "vacations": [
            {
                "id": vacation.id,
                "start": vacation.start_date.isoformat(),
                "end": vacation.end_date.isoformat(),
                "comment": vacation.description,
                "editable": vacation.is_editable,
            }
            for vacation in found
            if vacation.child_id == child.id
        ]
    }


async def prepare_add_vacation(
    hass: HomeAssistant, entry: AulaConfigEntry, children: list[AulaChildProfile], start: date, end: date, comment: str
) -> Prepared[None]:
    """Register a vacation for the children, `start` to `end` included; the children's plans are
    read again after, in the background."""

    return Prepared(
        vacation_added(hass, entry, children, start, end),
        lambda: entry.runtime_data.client.add_vacation(children, start, end, comment),
        _answering(),
        after=_plans_read(entry, [child.id for child in children]),
    )


def vacation_added(hass: HomeAssistant, entry: AulaConfigEntry, children: Sequence[AulaChildProfile], start: date, end: date) -> Check:
    """Whether each of the children has a vacation registered from `start` to `end`."""

    async def check() -> bool:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations(list(children)))
        return all(
            any(vacation.child_id == child.id and (vacation.start_date, vacation.end_date) == (start, end) for vacation in found)
            for child in children
        )

    return check


async def prepare_delete_vacation(hass: HomeAssistant, entry: AulaConfigEntry, vacation_id: int) -> Prepared[None]:
    """Delete a vacation of one of the entry's children, a change of the children it is
    registered for, as read first, none where none of them has it; the children's plans are read
    again after, in the background."""
    children = entry.runtime_data.data_coordinator.data.children
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations(children))
    owners = sorted({vacation.child_id for vacation in found if vacation.id == vacation_id})
    return Prepared(
        vacation_deleted(hass, entry, vacation_id),
        lambda: entry.runtime_data.client.delete_vacation(vacation_id),
        _answering(),
        after=_plans_read(entry, [child.id for child in children]),
        children=owners or None,
    )


def vacation_deleted(hass: HomeAssistant, entry: AulaConfigEntry, vacation_id: int) -> Check:
    """Whether none of the entry's children has the vacation `vacation_id` registered."""

    async def check() -> bool:
        children = entry.runtime_data.data_coordinator.data.children
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations(children))
        return all(vacation.id != vacation_id for vacation in found)

    return check


def _weekdays(start: date, end: date) -> list[date]:
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    return [day for day in days if day.weekday() < 5]


async def vacation_requests(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The child's vacation requests among those the entry read last, each with every weekday of its
    period and the answer Aula has for it now, None where it has none."""
    client = entry.runtime_data.client
    found = entry.runtime_data.data_coordinator.data.vacation_requests
    requests = list[dict[str, Any]]()
    for request in found:
        if request.child_id != child.id:
            continue
        response_id = request.response_id
        detail = await _aula(hass, entry, lambda: client.get_vacation_request(response_id))
        answered = {} if detail is None else {day.day: day for day in detail.days}
        times = request.is_presence_times_required if detail is None else detail.is_presence_times_required
        days = list[dict[str, Any]]()
        for day in _weekdays(request.start_date, request.end_date):
            answer = answered.get(day)
            days.append({
                "date": day.isoformat(),
                "is_coming": None if answer is None else answer.is_coming,
                "entry_time": None if answer is None else _clock(answer.entry_time),
                "exit_time": None if answer is None else _clock(answer.exit_time),
            })
        requests.append({
            "id": response_id,
            "title": request.title,
            "start": request.start_date.isoformat(),
            "end": request.end_date.isoformat(),
            "deadline": None if request.response_deadline is None else request.response_deadline.isoformat(),
            "missing_answer": request.missing_answer,
            "note": request.note_to_guardian,
            "times_required": bool(times),
            "days": days,
        })
    return {"requests": requests}


async def prepare_answer_vacation_request(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    child: AulaChildProfile,
    response_id: int,
    days: Sequence[AulaVacationDay],
    comment: str,
) -> Prepared[None]:
    """Answer the child's vacation request day by day. It is refused (`NotFoundError`) where the
    child has no such request."""
    client = entry.runtime_data.client
    detail = await _aula(hass, entry, lambda: client.get_vacation_request(response_id))
    missing = None
    if detail is None or detail.child_id != child.id:
        missing = NotFoundError("request_not_found", "The child has no vacation request with that id", {"request_id": str(response_id)})

    return Prepared(
        vacation_request_answered(hass, entry, child, response_id, days),
        lambda: client.answer_vacation_request(response_id, days, comment),
        _answering(),
        refused=missing,
        after=_reading(entry, VACATION_REQUESTS, NOTIFICATIONS),
    )


def vacation_request_answered(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, response_id: int, days: Sequence[AulaVacationDay]
) -> Check:
    """Whether the child's vacation request's answer for each of `days` is as answering it with
    the day sends it; None where the request is gone, or is no longer the child's."""

    async def check() -> bool | None:
        detail = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacation_request(response_id))
        if detail is None or detail.child_id != child.id:
            return None
        return all(day.answered_in(detail) for day in days)

    return check


async def plans(entry: AulaConfigEntry, child: AulaChildProfile, start: date, end: date) -> dict[str, Any]:
    """The child's weekdays from `start` to the day before `end`, each with its plan and why it
    cannot be planned, the ways it may go home, the times the guardian may set, whether they have
    custody of it, and who may fetch it; read where what is kept is older than a quarter of an hour.

    Raises:
        InvalidError: The period runs backward, or is longer than PLAN_DAYS.
        AulaError: Something of it has never been read, and could not be.
    """
    if not start < end <= start + timedelta(days=PLAN_DAYS):
        raise InvalidError("invalid_period", f"The period must run forward and be at most {PLAN_DAYS} days", {"days": str(PLAN_DAYS)})
    store = entry.runtime_data.plans
    try:
        await store.async_fresh(child, weeks_of(start, end))
    except UpdateFailed as err:
        raise AulaError(err.translation_key or "cannot_connect", str(err), err.translation_placeholders or {}) from None
    return store.answer(child, start, end)


def _no_custody(children: Iterable[AulaChildProfile]) -> NotAllowedError | None:
    """Why a change to the children's coming and going is refused where Aula says the guardian has
    no custody of one of them, nor extended access to it; None where it is not."""
    if any(child.has_custody_or_extended_access is False for child in children):
        return NotAllowedError("no_custody", "Aula lets only a guardian with custody of the child plan its coming and going")
    return None


async def plan_overlap(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, day: date, repeat: AulaRepeatPattern, repeat_to: date | None
) -> dict[str, Any]:
    """The period of the child's plans saved before that a plan from `day`, repeating by `repeat`
    until `repeat_to`, would overwrite, as Aula tells it; None where it overlaps none, or does not
    repeat. It only reads."""
    if repeat is AulaRepeatPattern.NEVER:
        return {"overlap": None}
    client = entry.runtime_data.client
    found = await _aula(hass, entry, lambda: client.get_presence_plan_overlap(child, day, repeat, repeat_to))
    if found is None:
        return {"overlap": None}
    return {"overlap": {"start": found.start.isoformat(), "end": None if found.end is None else found.end.isoformat()}}


def _outside(hours: tuple[time, time], change: AulaPresencePlanChange, fields: dict[str, bool]) -> bool:
    """Whether a time of `change` the guardian may set is outside `hours`, as Aula's portal holds it."""
    first, last = hours

    def out(at: time | None) -> bool:
        return at is not None and not first <= at <= last

    if fields["entry"] and out(change.entry_time):
        return True
    if not fields["exit"]:
        return False
    if change.activity_type is AulaPresenceActivityType.SELF_DECIDER:
        return out(change.self_decider_start) or out(change.self_decider_end)
    return out(change.exit_time)


async def prepare_save_plan(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, change: AulaPresencePlanChange) -> Prepared[None]:
    """Save the child's plan for a day, and from it on where it repeats, once, as Aula's portal
    saves it; the child's plans are read again after, in the background.

    The child's institution's hours and closed days and the child's vacations are read first, as
    the library does not hold the day to them. It is refused where the guardian has no custody of
    the child (`NotAllowedError`), the day cannot be planned, Aula tells nothing of how the child
    comes and goes, or a time the guardian may set is outside the institution's hours that day
    (`InvalidError`). Where Aula tells nothing of how the child comes and goes, nothing reads it
    back.

    Raises:
        InvalidError: The plan breaks another of Aula's rules.
    """
    client = entry.runtime_data.client
    day = change.day
    opening = await _aula(hass, entry, lambda: client.get_opening_hours([child], day, day))
    closed = await _aula(hass, entry, lambda: client.get_closed_days([child]))
    vacations = await _aula(hass, entry, lambda: client.get_vacations([child]))
    configurations = await _aula(hass, entry, lambda: client.get_presence_configurations([child]))
    code = child.institution_code
    hours = [found for found in opening if found.institution_code == code]
    locked = day_locked(
        day,
        dt_util.now().date(),
        hours,
        [found for found in closed if found.institution_code == code],
        [found for found in vacations if found.child_id == child.id],
    )
    held = hours_of(day, hours)
    configuration = next((found for found in configurations if found.child_id == child.id), None)
    refused = _no_custody([child])
    if refused is None and locked is not None:
        refused = InvalidError(f"plan_day_{locked}", f"Not sent: {day.isoformat()} cannot be planned ({locked})", {"date": day.isoformat()})
    after = _plans_read(entry, [child.id])
    if configuration is None:
        missing = InvalidError("invalid_request", "Not sent: Aula tells nothing of how the child comes and goes", {"reason": "no presence configuration"})
        return Prepared(_untold, None, _answering(saved=True), refused=refused or missing, after=after)
    if refused is None and held is not None and _outside(held, change, fields_of(configuration)):
        first, last = (at.strftime("%H:%M") for at in held)
        refused = InvalidError("plan_outside_hours", f"Not sent: a time is outside the institution's hours, {first} to {last}", {"open": first, "close": last})

    return Prepared(
        plan_saved(hass, entry, child, change, configuration),
        lambda: client.save_presence_plan(child, change),
        _answering(saved=True),
        refused=refused,
        after=after,
    )


def plan_saved(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, change: AulaPresencePlanChange, configuration: AulaPresenceConfiguration
) -> Check:
    """Whether the child's plan for the change's day holds what the change sent, as the child's
    presence configuration lets it be sent."""

    async def check() -> bool:
        day = change.day
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_presence_plans([child], day, day))
        plan = next((plan for plan in found if plan.child_id == child.id and plan.day == day), None)
        return plan is not None and change.saved_in(plan, configuration)

    return check


async def prepare_delete_plan_repeat(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, plan_id: int, day: date) -> Prepared[None]:
    """End the child's repeating plan `plan_id` the day before `day`, once, as Aula's portal's
    "Fjern denne gentagelse" does; the child's plans are read again after, in the background.

    It is refused where the guardian has no custody of the child (`NotAllowedError`).

    Raises:
        InvalidError: The day has passed, or the child's plan that day is not a repeating plan of the id.
    """
    return Prepared(
        plan_repeat_deleted(hass, entry, child, plan_id, day),
        lambda: entry.runtime_data.client.delete_presence_plan_repeat(child, plan_id, day),
        _answering(deleted=True),
        refused=_no_custody([child]),
        after=_plans_read(entry, [child.id]),
    )


def plan_repeat_deleted(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, plan_id: int, day: date) -> Check:
    """Whether the child's repeating plan `plan_id` no longer holds on `day`."""

    async def check() -> bool:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_presence_plans([child], day, day))
        return not any(plan.id == plan_id and plan.child_id == child.id and plan.day == day for plan in found)

    return check


async def prepare_add_pickup(hass: HomeAssistant, entry: AulaConfigEntry, children: Sequence[AulaChildProfile], name: str) -> Prepared[None]:
    """Save `name` as one who may fetch the children, once; who may fetch them is read again
    after, in the background.

    It is refused where the guardian has no custody of one of the children (`NotAllowedError`).

    Raises:
        InvalidError: The name is shorter than 2 characters or longer than 100.
    """
    return Prepared(
        pickup_added(hass, entry, children, name),
        lambda: entry.runtime_data.client.add_pickup_name(list(children), name),
        _answering(added=True),
        refused=_no_custody(children),
        after=_plans_read(entry, [child.id for child in children]),
    )


def _words(text: str) -> str:
    """`text` with one space between its words, and none around them."""
    return " ".join(text.split())


def pickup_added(hass: HomeAssistant, entry: AulaConfigEntry, children: Sequence[AulaChildProfile], name: str) -> Check:
    """Whether `name`, its spacing aside, is among the others who may fetch each of the children."""

    async def check() -> bool:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_pickup_responsibles(list(children)))
        named = {(each.child_id, _words(other.name)) for each in found for other in each.suggestions}
        return all((child.id, _words(name)) in named for child in children)

    return check


async def prepare_delete_pickup(hass: HomeAssistant, entry: AulaConfigEntry, pickup_id: int) -> Prepared[None]:
    """Delete the name `pickup_id` saved as one who may fetch one of the entry's children, once, a
    change of that child's; who may fetch it is read again after, in the background. The people
    Aula relates to a child are never deleted.

    It is refused where no name saved for a child of the entry whose device is enabled has the
    id (`NotFoundError`), or the guardian has no custody of its child (`NotAllowedError`).
    """
    store = entry.runtime_data.plans
    client = entry.runtime_data.client
    children = enabled_children(hass, entry)
    shown = {child.id: child for child in children}
    check = pickup_deleted(hass, entry, pickup_id)
    child_id = store.suggestion_child(pickup_id)
    if child_id not in shown:
        found = await _aula(hass, entry, lambda: client.get_pickup_responsibles(children))
        child_id = next((each.child_id for each in found for other in each.suggestions if other.id == pickup_id), None)
    if child_id is None:
        missing = NotFoundError("pickup_not_found", "No name saved to fetch the children has that id", {"pickup_id": str(pickup_id)})
        # Found deleted, the name no longer tells whose it was, so every child's is read again.
        everyone = _plans_read(entry, [each.id for each in children])
        return Prepared(check, None, _answering(deleted=True), refused=missing, after=everyone)
    child = shown[child_id]
    return Prepared(
        check,
        lambda: client.delete_pickup_suggestion(pickup_id),
        _answering(deleted=True),
        refused=_no_custody([child]),
        after=_plans_read(entry, [child.id]),
        children=[child.id],
    )


def pickup_deleted(hass: HomeAssistant, entry: AulaConfigEntry, pickup_id: int) -> Check:
    """Whether the name `pickup_id` is no longer among the others who may fetch the entry's children."""

    async def check() -> bool:
        children = enabled_children(hass, entry)
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_pickup_responsibles(children))
        return all(other.id != pickup_id for each in found for other in each.suggestions)

    return check


async def go_home_with(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The children the child may go home with, as Aula's portal lists them to choose from, each
    with its main group; read now, and kept nowhere."""
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_go_home_with(child))
    return {"children": [{"name": other.name, "group": other.main_group} for other in found]}


async def probe_widgets(hass: HomeAssistant, entry: AulaConfigEntry, reads: list[str]) -> dict[str, Any]:
    """Follow once how each widget with a login of its own logs the guardian in, read what its service names and `reads`, and tell what was found; no value of a secret."""
    # The library follows each chain on a session of its own, closed after it: a service's cookies are not Aula's.
    report = await _aula(hass, entry, lambda: entry.runtime_data.client.probe_widgets(reads=reads))
    return report.as_dict()


REFRESHED = {
    "posts": "news_read",
    "albums": "gallery_read",
    "threads": "messages_read",
    "contacts": "contacts",
    "notifications": "unread",
}
"""What a user may have read again now, by the right that lets them."""


async def refresh(hass: HomeAssistant, entry: AulaConfigEntry, kind: str) -> None:
    """Read `kind` again now, as a user asked; asked again within the cooldown, once at its end."""
    runtime = entry.runtime_data
    if kind == "posts":
        await runtime.posts_coordinator.async_request_refresh()
    elif kind == "albums":
        await runtime.albums_coordinator.async_request_refresh()
    elif kind == "contacts":
        await runtime.contacts_coordinator.async_read_again()
    else:
        # The notifications are read in every round.
        await runtime.data_coordinator.async_request_read(MESSAGE_THREADS if kind == "threads" else NOTIFICATIONS)


def contact_groups(entry: AulaConfigEntry) -> dict[str, Any]:
    """The groups the entry's children are in as last read, each once with the children in it, the
    one Aula's portal shows first marked default."""
    runtime = entry.runtime_data
    found = runtime.contacts_coordinator.data
    groups: dict[int, dict[str, Any]] = {}
    for child in runtime.data_coordinator.data.children:
        for group in found.get(child.id, []):
            item = groups.setdefault(group.id, {"id": group.id, "name": group.name, "default": False, "children": []})
            item["children"].append(child.id)
            item["default"] = item["default"] or group.default
    return {"groups": list(groups.values())}


async def fresh_contact_groups(entry: AulaConfigEntry) -> dict[str, Any]:
    """The groups the entry's children are in, read where showing them would read them; as `contact_groups`."""
    await fresh(entry.runtime_data.contacts_coordinator)
    return contact_groups(entry)


async def contacts(hass: HomeAssistant, entry: AulaConfigEntry, group_id: int) -> dict[str, Any]:
    """The guardians of a group of the entry's children, by name, with their children and what they
    let Aula show of how to reach them. The household's own guardians are left out. It is kept in
    memory a week at the most, never on disk.

    Raises:
        NotFoundError: None of the entry's children is in the group.
    """
    coordinator = entry.runtime_data.contacts_coordinator
    if coordinator.read_at is None:
        await coordinator.async_refresh()
        if coordinator.read_at is None:
            text = error_text(coordinator.last_exception) if coordinator.last_exception is not None else ""
            raise AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text})
    if not any(group["id"] == group_id for group in contact_groups(entry)["groups"]):
        raise NotFoundError("group_not_found", "None of the children is in that group", {"group_id": str(group_id)})
    found = await _aula(hass, entry, lambda: coordinator.async_contacts(group_id))
    household = _household(hass)
    return {
        "contacts": [
            {
                "id": contact.id,
                "name": contact.name,
                "first_name": contact.first_name,
                "address": contact.address,
                "home_phone": contact.home_phone,
                "mobile_phone": contact.mobile_phone,
                "work_phone": contact.work_phone,
                "email": contact.email,
                "children": [
                    {"name": child.name, "first_name": child.first_name, "relation": child.relation}
                    for child in contact.children
                ],
            }
            for contact in found
            if contact.id not in household
        ],
    }


def unread_items(entry: AulaConfigEntry) -> dict[str, Any]:
    """What is unread to the entry's guardian, by kind: each item of Aula's notifications by what
    its badge and alert share, with its event type and Aula's ids of what it is about; the threads
    by their own read mark, each by its id."""
    data = entry.runtime_data.data_coordinator.data
    found = {
        kind.value: [
            {"id": key, "event_type": event_type_of(notes[0]), **ids_answer(ids_of(notes))}
            for key, notes in unread(data.notifications, kind).items()
        ]
        for kind in AREAS
    }
    found[Kind.MESSAGES.value] = [
        {"id": thread_id, "event_type": None, **ids_answer(NotifiedIds(thread_id=thread_id))}
        for thread_id in sorted(unread_threads(data.message_threads))
    ]
    return {"unread": found}


def ids_answer(ids: NotifiedIds) -> dict[str, Any]:
    """Aula's ids of what an item is about, each None, or empty, where none is named."""
    return {
        "child_id": ids.child_id,
        "event_id": ids.event_id,
        "response_id": ids.response_id,
        "post_id": ids.post_id,
        "thread_id": ids.thread_id,
        "album_id": ids.album_id,
        "media_ids": list(ids.media_ids),
        "common_file_id": ids.common_file_id,
        "document_id": ids.document_id,
    }


def all_day_dates(start: datetime, end: datetime) -> tuple[date, date]:
    """The local days an all-day event covers: the first, and the day after the last."""
    first = dt_util.as_local(start).date()
    last = dt_util.as_local(end)
    after = last.date() if last.time() == time(0) else last.date() + timedelta(days=1)
    return first, max(after, first + timedelta(days=1))


def _booked(detail: AulaEventDetail, child_id: int) -> dict[str, Any] | None:
    booking = detail.booking_for(child_id)
    if booking is None:
        return None
    return {"start": booking.time.start_datetime.isoformat(), "end": booking.time.end_datetime.isoformat(), "location": booking.location}


def _open(detail: AulaEventDetail) -> bool:
    """Whether the event may still be answered or booked, as Aula's portal lets it be."""
    return not detail.deadline_exceeded and not detail.deleted


def _participants(detail: AulaEventDetail, invitation: AulaEventInvitation | None) -> dict[str, Any] | None:
    """How many may come and have said they come, and the guardian's own numbers, where the event asks."""
    if not detail.asks_participants:
        return None
    most = detail.max_participants or None
    taken = detail.actual_participants
    earlier = 0
    if invitation is not None and invitation.response == "accepted":
        earlier = (invitation.adults or 0) + (invitation.children or 0)
    return {
        "max": most,
        "taken": taken,
        "free": None if most is None else max(min(most, most - (taken or 0) + earlier), 0),
        "adults": None if invitation is None else invitation.adults,
        "children": None if invitation is None else invitation.children,
    }


def _series(detail: AulaEventDetail) -> dict[str, Any] | None:
    """The occurrence of a repeating event read, by the day Aula's portal answers it by, and
    whether the whole series may be answered at once; None for an event that does not repeat."""
    if detail.occurrence is None:
        return None
    return {"occurrence": detail.occurrence.isoformat(), "can_answer_series": detail.can_answer_for_series}


def _meeting(detail: AulaEventDetail, invitation: AulaEventInvitation | None, child: AulaChildProfile | None) -> dict[str, Any] | None:
    """A meeting's times, each as it concerns `child`, and whether the guardian may book one for
    it; None for an event that is no meeting."""
    if not detail.has_time_slots:
        return None
    books = invitation is not None and invitation.role != "child"
    can_book = child is not None and books and _open(detail) and detail.invitation_of([child.id]) is not None
    return {
        "can_book": can_book,
        "per_time": detail.participants_per_time,
        "times": [
            {
                "slot_id": slot.id,
                "index": each.index,
                "start": each.start_datetime.isoformat(),
                "end": each.end_datetime.isoformat(),
                "location": slot.location,
                "free": each.free,
                "blocked": each.blocked,
                "own": child is not None and child.id in each.booked_for,
            }
            for slot in detail.time_slots
            for each in slot.times
        ],
    }


def event_details(detail: AulaEventDetail, children: Sequence[AulaChildProfile], own: list[int], child: AulaChildProfile | None) -> dict[str, Any]:
    """What the event tells, as it concerns the guardian's institution profiles `own`, the
    `children` it invites, each with the time booked for it, and `child` where one is asked.

    Of those invited, only how many there are and how many answered are told, not who; a child
    is invited where Aula lists it among those invited, and none is taken to be otherwise. The
    guardian may answer an invitation to an event that is no meeting while its deadline has not
    passed, and book a meeting's time for `child` where both are invited, the guardian not as a
    child.
    """
    first, after = all_day_dates(detail.start_datetime, detail.end_datetime) if detail.all_day else (detail.start_datetime, detail.end_datetime)
    invitation = detail.invitation_of(own)
    return {
        "id": str(detail.id),
        "title": detail.title,
        "type": detail.type,
        "all_day": detail.all_day,
        "start": first.isoformat(),
        "end": after.isoformat(),
        "description": detail.description_html,
        "location": detail.location,
        "institution_name": detail.institution_name,
        "creator": {"name": detail.creator_name, "role": detail.creator_role} if detail.creator_name else None,
        "co_organizers": detail.co_organizer_names,
        "invited_groups": detail.invited_group_names,
        "invited": len(detail.invitations),
        "answered": sum(1 for invitation in detail.invitations if invitation.response != "waiting"),
        "response_required": detail.response_required,
        "response_deadline": detail.response_deadline.isoformat() if detail.response_deadline else None,
        "deadline_passed": detail.deadline_exceeded,
        "answer": invitation.response if invitation else None,
        "answered_at": invitation.answered_at.isoformat() if invitation and invitation.answered_at else None,
        "can_answer": invitation is not None and not detail.has_time_slots and _open(detail),
        "answer_options": list(EVENT_ANSWERS),
        "participants": _participants(detail, invitation),
        "series": _series(detail),
        "meeting": _meeting(detail, invitation, child),
        "booked": None if child is None else _booked(detail, child.id),
        "children": [
            {"id": invited.id, "booked": _booked(detail, invited.id)}
            for invited in children
            if detail.invitation_of([invited.id]) is not None
        ],
        "attachments": detail.attachment_count,
        "private": detail.private,
        "deleted": detail.deleted,
    }


def _guardian(entry: AulaConfigEntry) -> list[int]:
    """The institution profile ids of the entry's guardian."""
    data = entry.runtime_data.data_coordinator.data
    return [institution.id for profile in data.profiles for institution in profile.institution_profiles]


async def _read_event(hass: HomeAssistant, entry: AulaConfigEntry, event_id: int, occurrence: date | None) -> AulaEventDetail:
    """The event `event_id` as Aula tells it alone, read now, of the occurrence on `occurrence`.

    Raises:
        NotFoundError: Aula has no such event.
    """
    detail = await _aula(hass, entry, lambda: entry.runtime_data.client.get_event(event_id, occurrence))
    if detail is None:
        raise NotFoundError("event_not_found", "No such event", {"event_id": str(event_id)})
    return detail


async def event(
    hass: HomeAssistant, entry: AulaConfigEntry, event_id: int, child: AulaChildProfile | None, occurrence: date | None = None
) -> dict[str, Any]:
    """What Aula tells of the event `event_id` alone, of the occurrence on `occurrence` where it
    repeats, read now, as it concerns the guardian, the entry's children it invites whose device is
    enabled, and `child` where one is asked.

    Raises:
        NotFoundError: Aula has no such event.
    """
    detail = await _read_event(hass, entry, event_id, occurrence)
    return event_details(detail, enabled_children(hass, entry), _guardian(entry), child)


def _event_read(entry: AulaConfigEntry, event_id: int) -> Callable[[Changed[Any]], None]:
    """What forgets the event `event_id` kept for the overview, so that it is read anew, and reads
    the calendar's events and the notifications again, in the background."""

    def after(_: Changed[Any]) -> None:
        runtime = entry.runtime_data
        for key in [key for key in runtime.unread_events if key[0] == event_id]:
            del runtime.unread_events[key]
        runtime.calendar_coordinator.async_read_events_soon()
        runtime.data_coordinator.async_read_soon(NOTIFICATIONS)

    return after


async def prepare_answer_event(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    event_id: int,
    answer: str,
    occurrence: date | None,
    adults: int | None,
    children: int | None,
) -> Prepared[None]:
    """Answer the guardian's invitation to the event `event_id`, once, as Aula's portal does: for
    the occurrence on `occurrence` of a repeating event, or for the whole event, with how many
    adults and children come where it asks.

    Raises:
        InvalidError: The event cannot be answered so, as Aula's portal holds it; nothing was sent.
    """
    return Prepared(
        event_answered(hass, entry, event_id, answer, occurrence, adults, children),
        lambda: entry.runtime_data.client.answer_event(event_id, answer, occurrence, adults, children),
        _answering(answered=True),
        after=_event_read(entry, event_id),
    )


def event_answered(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    event_id: int,
    answer: str,
    occurrence: date | None,
    adults: int | None,
    children: int | None,
) -> Check:
    """Whether the guardian's answer to the event, of the occurrence on `occurrence` where
    given, is `answer`, with as many adults and children as given."""

    async def check() -> bool:
        invitation = (await _read_event(hass, entry, event_id, occurrence)).invitation_of(_guardian(entry))
        return (
            invitation is not None
            and invitation.response == answer
            and (adults is None or invitation.adults == adults)
            and (children is None or invitation.children == children)
        )

    return check


def meeting_booked(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int, index: int) -> Check:
    """Whether the child's time booked in the meeting is the time `index` of the slot `slot_id`."""

    async def check() -> bool:
        booked = (await _read_event(hass, entry, event_id, None)).booked_time(child.id)
        return booked is not None and (booked[0].id, booked[1].index) == (slot_id, index)

    return check


def meeting_declined(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int) -> Check:
    """Whether no time is booked for the child in the meeting."""

    async def check() -> bool:
        return (await _read_event(hass, entry, event_id, None)).booked_time(child.id) is None

    return check


async def prepare_book_meeting_time(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int, index: int
) -> Prepared[None]:
    """Book the time `index` of the slot `slot_id` of the meeting `event_id` for the child, once.

    Raises:
        InvalidError: The time cannot be booked for the child, as Aula's portal holds it.
        SlotTakenError: The time is taken.
    """
    return Prepared(
        meeting_booked(hass, entry, child, event_id, slot_id, index),
        lambda: entry.runtime_data.client.book_meeting_time(event_id, child, slot_id, index),
        _answering(booked=True),
        after=_event_read(entry, event_id),
    )


async def prepare_move_meeting_time(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int, index: int
) -> Prepared[None]:
    """Move the child's time booked in the meeting `event_id` to the time `index` of the slot
    `slot_id`, once.

    Raises:
        InvalidError: The child has no time booked, or the time cannot be booked, as Aula's portal holds it.
        SlotTakenError: The time is taken.
    """
    return Prepared(
        meeting_booked(hass, entry, child, event_id, slot_id, index),
        lambda: entry.runtime_data.client.move_meeting_time(event_id, child, slot_id, index),
        _answering(moved=True),
        after=_event_read(entry, event_id),
    )


async def prepare_decline_meeting(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int | None, index: int | None
) -> Prepared[None]:
    """Decline the meeting `event_id` for the child, by the time booked for it, once, as Aula's
    portal's "Afslå samtale for mit barn" does: for every guardian of the child, after which no
    time can be booked. Where `slot_id` or `index` is given, the meeting is read first, and it is
    refused where Aula has no such event (`NotFoundError`), or they do not name the time booked
    (`InvalidError`).
    """
    check = meeting_declined(hass, entry, child, event_id)
    finish = _answering(declined=True)
    after = _event_read(entry, event_id)
    if slot_id is not None or index is not None:
        try:
            detail = await _read_event(hass, entry, event_id, None)
        except NotFoundError as err:
            return Prepared(check, None, finish, refused=err, after=after)
        booked = detail.booked_time(child.id)
        named = booked is not None and slot_id in (None, booked[0].id) and index in (None, booked[1].index)
        if not named:
            other = InvalidError("meeting_time_not_booked", "Not sent: the time named is not the one booked for the child")
            return Prepared(check, None, finish, refused=other, after=after)
    return Prepared(check, lambda: entry.runtime_data.client.decline_meeting(event_id, child), finish, after=after)
