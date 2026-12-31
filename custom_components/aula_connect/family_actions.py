"""What a guardian does in Aula through Home Assistant - report a child sick, register a vacation,
answer a vacation request, plan when a child comes and goes and who fetches it, answer an
invitation and book a meeting's time, reply in a thread - and what is read for it.

Each write is sent once, on the user's explicit action only, and never again by itself: where Aula
answers it with an error, where its result would be is read at once, and it is told as done, not
done, or not known where that cannot be read.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import unquote, unquote_plus, urlsplit

from aula_connect.api.aula_proxy_client import PICKUP_NAME_MAX_LENGTH, PICKUP_NAME_MIN_LENGTH
from aula_connect.api.aula_errors import (
    AulaCredentialError,
    NoSickReportRouteError,
    SickReportFinalError,
    TabulexError,
    TimeSlotTakenError,
    WriteUnconfirmedError,
)
from aula_connect.api.models.aula_message_thread_models import AulaAttachmentKind, AulaMessageAttachment, AulaMessagePreview
from aula_connect.api.models.aula_notification_models import shown_media
from aula_connect.widget_probe import CHANGING, CHANGING_WORDS
from aula_connect.api.models.module import (
    AulaAlbum,
    AulaAlbumMedia,
    AulaChildProfile,
    AulaEventDetail,
    AulaEventResponse,
    AulaEventInvitation,
    AulaGoHomeWithChild,
    AulaMedia,
    AulaOpeningDay,
    AulaMediaType,
    AulaPost,
    AulaPostAttachment,
    AulaProfile,
    AulaMessage,
    AulaMessageThread,
    AulaNotification,
    AulaThreadRecipient,
    AulaPresenceActivityType,
    AulaPickupResponsibles,
    AulaPresenceConfiguration,
    AulaPresencePlan,
    AulaPresencePlanChange,
    AulaRepeatPattern,
    AulaSickReportRoute,
    AulaVacationDay,
    AulaVacationRequestDetail,
    EVENT_ANSWERS,
)
from homeassistant.components.websocket_api.const import (
    ERR_HOME_ASSISTANT_ERROR,
    ERR_INVALID_FORMAT,
    ERR_NOT_ALLOWED,
    ERR_NOT_FOUND,
    ERR_NOT_SUPPORTED,
    ERR_SERVICE_VALIDATION_ERROR,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .aula_data import AulaConfigEntry, AulaRuntimeData
from .aula_data_coordinator import DAILY_OVERVIEWS, MESSAGE_THREADS, NOTIFICATIONS, PLANS, REQUEST_DAYS, VACATION_REQUESTS, VACATIONS, daily_inputs
from .child_day import (
    Bounds,
    day_locked,
    DayInputs,
    guardian_text,
    hours_by_day,
    institution_on,
    InstitutionDay,
    name_key,
    one_year_after,
    plan_bounds,
    request_bounds,
    request_day_locked,
    sick_report_on,
    vacations_of,
)
from .const import DOMAIN, INSTITUTION_ZONE, institution_midnight, institution_now, institution_today
from .day_facts import custody_of, day_inputs, plans_answer
from .devices import disabled_children, entry_children
from .enums import ATTACHMENT_KIND, CALENDAR_EVENT_TYPE, EVENT_ANSWER, MESSAGE_KIND, REPEAT_OF, SICK_ROUTE, attachment_format, mapped
from .family import FamilyMemory, school_year_start
from .presence_plans import PLAN_DAYS, fields_of, supported, weeks_of
from .redact import error_text
from .clash import about, touches
from .unsettled import OUTCOMES_KEPT, Outcome, Status, Unsettled, WriteFailedError, as_sent, children_of, kept_key, same_change, unsettled_of
from .notifications import (
    AREAS,
    Kind,
    NotifiedIds,
    UnreadPictures,
    about_post,
    about_thread,
    ids_of,
    item_event_type,
    unread,
    unread_counts,
    unread_pictures,
    unread_posts,
    unread_threads,
)
from .subscribed_coordinators import SubscribedCoordinator

if TYPE_CHECKING:
    # Imported for the type check alone, as importing it here would be circular.
    from .packing_store import Requested


_LOGGER = logging.getLogger(__name__)

MEDIA = 12
"""How many of an album's pictures and videos are read at a time to be shown, as Aula's web app reads them."""

MEDIA_IDS = 60
"""How many of an album's pictures and videos are read at a time to find all of them."""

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
    """What was asked is malformed in a way its schema cannot tell, and was not sent."""


class RefusedError(FamilyActionError):
    """What was asked is well formed, and Aula's rules, or Aula Connect's, refuse it: it was not sent."""


class NotSupportedError(FamilyActionError):
    """What was asked is done another way, which Aula Connect cannot use."""


class NotAllowedError(FamilyActionError):
    """What was asked is not among what the entry's options let the user asking do."""


class AulaSideError(FamilyActionError):
    """Aula kept an action from being done, or from being known to be done: not what was asked."""


class AulaError(AulaSideError):
    """Aula could not be reached or read, or no longer accepts the login."""


class NotSentError(AulaSideError):
    """A change was not done: Aula could not be reached or refused it, or it could not be noted first."""


class SlotTakenError(FamilyActionError):
    """The meeting time chosen is taken, as read or as Aula answered; it was not booked."""


class NotDoneError(AulaSideError):
    """A change went out without a good answer, and where its result would be shows it was not done."""


class UnknownError(AulaSideError):
    """A change went out without a good answer, and whether it was done could not be read."""


class UnsettledError(FamilyActionError):
    """The same change was sent before, and whether it was done is not yet known: it was not sent
    again."""


class InProgressError(FamilyActionError):
    """The change a request key was first sent with is still being made ready: nothing more is sent."""


class RequestConflictError(FamilyActionError):
    """A request key was sent before with another command or other arguments: nothing is sent."""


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
        """`after_error`, whether Aula's answer failed and the change was found done, with `fields`."""
        return {"after_error": self.after_error, **fields}


@dataclass(frozen=True)
class Baseline[T]:
    """What a change's check holds to that was read before it was sent, as plain data to keep, and
    what makes that check from such data kept before."""

    kept: dict[str, Any]
    check: Callable[[Mapping[str, Any]], Check[T]]


@dataclass(frozen=True)
class Prepared[T]:
    """A change made ready, all it needs read first: what reads it back, what sends it once (None
    where there is nothing to send), what finishes it once it is done, what it answers unsent, why
    it is refused, where it is, and what reads again what it touched once it is done."""

    check: Check[T]
    send: Callable[[], Awaitable[T]] | None
    finish: Callable[[Changed[T]], Awaitable[dict[str, Any]]]
    """What is remembered of the change and tidied after it in Aula once it is found done, and what
    it answers: the same whether Aula answered it, its check found it done as it was sent, or a
    check made later did."""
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
    read: dict[str, Any] = field(default_factory=dict[str, Any])
    """What making it ready read of what it alters, as plain data: a plan's id, a series' repeat, a
    name, a vacation's days."""
    title: str | None = None
    """What Aula calls what it changes, where making it ready read that."""
    refusal: str = "invalid_request"
    """The key of the error that tells the library refused the change by Aula's rules before
    sending it."""


@dataclass(frozen=True)
class Sending:
    """A change about to be sent: its command without "aula_connect/", its own arguments as its
    schema validated them, the user sending it, None for none, the key of the user's call they
    sent it with, None for none, and what tells the command and the arguments the key was sent
    with apart, as `digest` makes it, None for none."""

    command: str
    arguments: Mapping[str, Any]
    user_id: str | None
    request_key: str | None = None
    digest: str | None = None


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


def enabled_children(hass: HomeAssistant, runtime: AulaRuntimeData) -> list[AulaChildProfile]:
    """The entry's children as last read, without those whose device the user has disabled since."""
    children = runtime.data_coordinator.data.children
    disabled = disabled_children(hass, runtime.entry_id, children)
    return [child for child in children if child.id not in disabled]


def entry_child(hass: HomeAssistant, runtime: AulaRuntimeData, child_id: int) -> AulaChildProfile:
    """The entry's child `child_id`, where its device is enabled.

    Raises:
        NotFoundError: The entry has no such child, or its device is disabled.
    """
    for child in enabled_children(hass, runtime):
        if child.id == child_id:
            return child
    raise NotFoundError("child_not_found", "No such child", {"child_id": str(child_id)})


async def _aula[T](hass: HomeAssistant, runtime: AulaRuntimeData, call: Callable[[], Awaitable[T]], refusal: str = "invalid_request") -> T:
    """What `call` gives, its errors told as the actions tell them.

    Raises:
        RefusedError: The library refused it by Aula's rules before sending anything, told by the
            key `refusal` with the library's reason; or Aula offers no way to report the child
            sick, its report cannot be taken back, or Tabulex could not be read for it.
        SlotTakenError: The meeting time chosen is taken, as read or as Aula answered.
        AulaError: Aula could not be reached or read, or the login, for which a login is asked.
        _Unconfirmed: A write went out, and no answer came, or one telling the server failed.
    """
    try:
        return await call()
    except WriteUnconfirmedError as err:
        text = error_text(err)
        raise _Unconfirmed("unconfirmed", f"Aula did not confirm it: {text}", {"error": text}) from None
    except SickReportFinalError as err:
        raise RefusedError("sick_report_final", f"The child is reported sick through {err.route}, which takes no report back") from None
    except TabulexError as err:
        # What Tabulex answered is for the log: a user knows the report only as Aula's.
        text = error_text(err)
        _LOGGER.warning("Reading or reporting through IST's Tabulex failed: %s", text)
        raise RefusedError("sick_report_unprepared", f"Tabulex could not be read: {text}") from None
    except NoSickReportRouteError:
        raise RefusedError("no_sick_route", "Aula offers no way to report the child sick") from None
    except TimeSlotTakenError:
        raise SlotTakenError("slot_taken", "The time is taken, and was not booked; choose another") from None
    except AulaCredentialError:
        _reauth(hass, runtime)
        raise AulaError("login_expired", "The login to Aula has expired. Log in with MitID again.") from None
    except ValueError as err:
        raise RefusedError(refusal, f"Not sent: {error_text(err)}", {"reason": error_text(err)}) from None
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


def _still_loaded(runtime: AulaRuntimeData) -> None:
    """Refuse to go on where the entry is no longer loaded with `runtime` its runtime data.

    Raises:
        NotFoundError: It is not.
    """
    if not runtime.loaded:
        raise NotFoundError("entry_not_loaded", "The Aula Connect entry is not loaded")


def _reauth(hass: HomeAssistant, runtime: AulaRuntimeData) -> None:
    """Ask for a login to Aula again, where the entry is loaded with `runtime` still."""
    config_entry = hass.config_entries.async_get_entry(runtime.entry_id)
    if runtime.loaded and config_entry is not None:
        config_entry.async_start_reauth(hass)


def current_runtime(hass: HomeAssistant, entry_id: str) -> AulaRuntimeData | None:
    """The runtime data of the entry `entry_id` as it is now: None where it is not loaded, as while
    it reloads, or once it is removed."""
    config_entry = hass.config_entries.async_get_entry(entry_id)
    if config_entry is None or config_entry.state is not ConfigEntryState.LOADED:
        return None
    return cast(AulaConfigEntry, config_entry).runtime_data


def loaded_entries(hass: HomeAssistant) -> list[AulaConfigEntry]:
    """The Aula Connect entries loaded."""
    return cast(list[AulaConfigEntry], hass.config_entries.async_loaded_entries(DOMAIN))


def _holding(hass: HomeAssistant, but: str | None = None) -> dict[str, dict[int, bool]]:
    """The children each Aula Connect entry but `but` has a device of, loaded or not, each with
    whether one of its devices is enabled, by the entry's id."""
    return {each.entry_id: entry_children(hass, each.entry_id) for each in hass.config_entries.async_entries(DOMAIN) if each.entry_id != but}


def counted(hass: HomeAssistant, listed: Unsettled) -> set[int]:
    """The children of the change `listed` not left out: those an entry, loaded or not, has an
    enabled device of. A child left out everywhere can be read by none, so its part is never
    waited for."""
    return enabled_anywhere(hass) & set(listed["children"])


def still_held(hass: HomeAssistant, but: str | None = None) -> Callable[[Unsettled], bool]:
    """What tells whether a change stays listed with every Aula Connect entry but `but`, loaded or
    not: one sent through one of them, or one of a child one of them has a device of, enabled or
    not."""
    others = _holding(hass, but)
    held = {child for children in others.values() for child in children}
    return lambda listed: listed["arguments"].get("entry_id") in others or bool(held & set(listed["children"]))


def enabled_anywhere(hass: HomeAssistant) -> set[int]:
    """The children an Aula Connect entry, loaded or not, has an enabled device of."""
    return {child for children in _holding(hass).values() for child, enabled in children.items() if enabled}


@callback
def settle_found(hass: HomeAssistant) -> None:
    """Settle each listed change of children, not out, whose every child not left out has a part
    found, as `counted` tells them: done where each of those was found done, else not done."""
    unsettled = unsettled_of(hass)
    for listed in unsettled.changes:
        parts = listed["parts"]
        if listed["status"] not in (Status.UNKNOWN, Status.CHECKING) or not parts:
            continue
        wanted = counted(hass, listed)
        if wanted <= {int(child) for child in parts}:
            considered = [str(child) for child in wanted] or list(parts)
            done = all(parts[child] == Result.DONE for child in considered)
            unsettled.async_settle(listed["id"], Status.DONE if done else Status.NOT_DONE)


async def _ready(runtime: AulaRuntimeData, prepare: Callable[[], Awaitable[Prepared[Any]]]) -> Prepared[Any]:
    """What `prepare` makes ready, where the entry is loaded still with `runtime` its runtime data
    once it is.

    Raises:
        NotFoundError: The entry was unloaded meanwhile, whatever `prepare` raised.
        FamilyActionError: `prepare` raises it.
    """
    try:
        prepared = await prepare()
    except Exception:
        _still_loaded(runtime)
        raise
    _still_loaded(runtime)
    return prepared


def _after(runtime: AulaRuntimeData, prepared: Prepared[Any], changed: Changed[Any]) -> None:
    """Read again, in the background, what the change done touched, where the entry is loaded still
    with `runtime` its runtime data; a failure is logged alone, as the change is done all the same."""
    if prepared.after is None or not runtime.loaded:
        return
    try:
        prepared.after(changed)
    except Exception as err:
        _LOGGER.warning("What a change done in Aula touched could not be read again: %s", error_text(err))


async def _read(runtime: AulaRuntimeData, kept: Mapping[str, Any] | None, prepared: Prepared[Any]) -> Result:
    """What the check `prepared` holds finds, held to what was `kept` of what was read before the
    change was sent where it holds to that; a change found done is finished as one Aula answered,
    and what it touched is read again."""
    check = prepared.check
    if prepared.baseline is not None:
        if kept is None:
            return Result.UNKNOWN
        check = prepared.baseline.check(kept)
    found, value = await read_back(check)
    if found is Result.DONE:
        changed = Changed(value, after_error=True)
        try:
            await prepared.finish(changed)
        finally:
            _after(runtime, prepared, changed)
    return found


type Remake = Callable[[AulaRuntimeData, str, dict[str, Any]], Callable[[], Awaitable[Prepared[Any]]]]
"""What makes the check of a listed change ready through a login: from its runtime data, taken
once, the change's command and its arguments in that login's terms.

Raises:
    InvalidError: The arguments are not the change's.
"""


async def check_listed(hass: HomeAssistant, listed: Unsettled, remake: Remake) -> str:
    """Read back the change `listed`, as listed, sending nothing; its status after: `done` or
    `not_done` where it is settled, `sending` where it is still out, which reads nothing, else
    `unknown`. A change of the login's own is read through the login that sent it; a change of
    children, each child whose part is not found through a loaded login with an enabled device of
    it, the sending login first, each login reading its children's part. What a login cannot read
    stays unknown. Checks of one change at the same time read it once, and are told alike."""
    if listed["status"] not in (Status.UNKNOWN, Status.CHECKING):
        return listed["status"]
    return await unsettled_of(hass).async_read_once(listed["id"], lambda: _check_listed(hass, listed, remake))


async def _check_listed(hass: HomeAssistant, listed: Unsettled, remake: Remake) -> str:
    """Read back the listed change `listed` as `check_listed` tells it; its status after."""
    unsettled = unsettled_of(hass)
    unsettled.async_set(listed["id"], Status.CHECKING)
    try:
        for runtime, children in readers(hass, listed):
            found = await _part(runtime, listed, children, remake)
            if found is Result.UNKNOWN:
                continue
            if children:
                unsettled.async_found(listed["id"], children, found.value)
            else:
                unsettled.async_settle(listed["id"], found.value)
        settle_found(hass)
    finally:
        unsettled.async_set(listed["id"], Status.UNKNOWN)
    now = unsettled.get(listed["id"])
    return Status.UNKNOWN.value if now is None else now["status"]


def readers(hass: HomeAssistant, listed: Unsettled) -> list[tuple[AulaRuntimeData, list[int]]]:
    """The loaded logins that read the listed change back, each with the children whose part it
    reads, none for a change of the login's own, which the login that sent it reads alone."""
    sender = str(listed["arguments"].get("entry_id"))
    if not listed["children"]:
        runtime = current_runtime(hass, sender)
        return [] if runtime is None else [(runtime, [])]
    order = [sender, *(each.entry_id for each in hass.config_entries.async_entries(DOMAIN) if each.entry_id != sender)]
    loaded = [(runtime, entry_children(hass, runtime.entry_id)) for entry_id in order if (runtime := current_runtime(hass, entry_id)) is not None]
    wanted = sorted(counted(hass, listed) - {int(child) for child in listed["parts"]})
    reading: dict[str, tuple[AulaRuntimeData, list[int]]] = {}
    for child in wanted:
        reader = next((runtime for runtime, children in loaded if children.get(child)), None)
        if reader is not None:
            reading.setdefault(reader.entry_id, (reader, []))[1].append(child)
    return list(reading.values())


async def _part(runtime: AulaRuntimeData, listed: Unsettled, children: list[int], remake: Remake) -> Result:
    """What reading the listed change back through the login `runtime` is the runtime data of finds
    of its `children`, all of it for none; UNKNOWN where it cannot be made ready or read."""
    arguments = {**listed["arguments"], "entry_id": runtime.entry_id}
    if children and "child_ids" in arguments:
        arguments["child_ids"] = [child for child in arguments["child_ids"] if child in children]
    try:
        prepared = await _ready(runtime, remake(runtime, listed["command"], arguments))
    except FamilyActionError as err:
        _LOGGER.warning("Whether a change was done in Aula could not be read: %s", err)
        return Result.UNKNOWN
    return await _read(runtime, listed["baseline"], prepared)


async def _change[T](
    hass: HomeAssistant, runtime: AulaRuntimeData, prepared: Prepared[T], send: Callable[[], Awaitable[T]], listed: str
) -> Changed[T]:
    """Send the change `prepared` once by `send`, listed as `listed`: Aula's answer; or, where it
    went out without a good answer and its check finds it done, what the check found. Where the
    entry is no longer loaded with `runtime` once it went out without a good answer, it is not
    read back.

    Raises:
        NotDoneError: It went out without a good answer, and its check finds it not done.
        UnknownError: It went out without a good answer, and its check cannot tell, or is not
            asked; its placeholder `unsettled_id` is `listed`.
        NotSentError: Aula could not be reached, or refused it: it was not done.
        FamilyActionError: As `_aula` raises, the library's refusal told by `prepared.refusal`.
    """
    try:
        return Changed(await _aula(hass, runtime, send, prepared.refusal))
    except _Unconfirmed as err:
        _LOGGER.warning("A change went out without a good answer; reading back whether it was done: %s", err)
    except AulaError as err:
        if err.translation_key != "cannot_connect":
            raise
        text = err.placeholders["error"]
        raise NotSentError("not_sent", f"It was not done: {text}", {"error": text}) from None
    found, value = (Result.UNKNOWN, None) if not runtime.loaded else await read_back(prepared.check)
    if found is Result.NOT_DONE:
        raise NotDoneError("not_done", "It went out without a good answer, and it was not done")
    if found is Result.UNKNOWN:
        raise UnknownError("outcome_unknown", "Aula is not answering now, so whether it was done cannot be seen", {"unsettled_id": listed})
    return Changed(value, after_error=True)


def _answering(**fields: Any) -> Callable[[Changed[Any]], Awaitable[dict[str, Any]]]:
    """What a change answers once sent: `fields`."""

    async def finish(changed: Changed[Any]) -> dict[str, Any]:
        return changed.answer(**fields)

    return finish


def _memory(hass: HomeAssistant, runtime: AulaRuntimeData) -> FamilyMemory | None:
    """What the entry `runtime` was the runtime data of remembers of the family as it is now: that
    of the runtime data it was reloaded with, None where it is not loaded or was removed."""
    now = current_runtime(hass, runtime.entry_id)
    return None if now is None else now.memory


def _plans_read(runtime: AulaRuntimeData, child_ids: Iterable[int]) -> Callable[[Changed[Any]], None]:
    """What reads the children's plans and vacations again, in the background."""
    children = tuple(child_ids)

    def after(_: Changed[Any]) -> None:
        runtime.plans.async_changed(children)
        runtime.data_coordinator.async_read_soon(VACATIONS, PLANS)

    return after


def _reading(runtime: AulaRuntimeData, *parts: str) -> Callable[[Changed[Any]], None]:
    """What reads the entry's `parts` again, in the background."""

    def after(_: Changed[Any]) -> None:
        runtime.data_coordinator.async_read_soon(*parts)

    return after


async def run(hass: HomeAssistant, runtime: AulaRuntimeData, sending: Sending, prepare: Callable[[], Awaitable[Prepared[Any]]]) -> dict[str, Any]:
    """Send the change `sending` tells through the entry `runtime` is the runtime data of, as
    `prepare` makes it ready, once, where there is something to send; what it answers. Once it is
    done, as Aula answered or as its check found, what it touched is read again, in the background.

    It is refused where a listed change not settled is the same, or alters the same in Aula, as
    `UnsettledError` tells, checked in the same step as it is listed. It is listed, with what its
    check holds to that was read before, and written, before it is sent; Aula's good answer lists it
    no more, and its check, where Aula's answer failed, settles it done or not done; where neither
    can tell, it stays listed, unknown. A change Aula refused, or that could not be sent, is listed
    no more.

    Raises:
        NotFoundError: The entry was unloaded while it was made ready; nothing is sent.
        UnsettledError: A listed change holds it back; nothing is sent. Its placeholders name that
            change, `unsettled_id`, and whether it is the same, `same`, "true" or "false".
        NotSentError: It could not be written first; nothing is sent.
        UnknownError: It went out without a good answer, and whether it was done cannot be read;
            its placeholder `unsettled_id` names it as listed.
        FamilyActionError: The change is refused, or as `_change` raises.
    """
    prepared = await _ready(runtime, prepare)
    command = sending.command
    children = children_of(command, sending.arguments, prepared.children)
    unsettled = unsettled_of(hass)
    kept = as_sent(runtime.entry_id, sending.arguments)
    day = institution_today()
    same = same_change(command, kept, day)
    touched = touches(command, kept, prepared.read, children, day)
    if (holding := unsettled.blocking(same, touched)) is not None:
        held_by, alike = holding
        placeholders = {"unsettled_id": held_by, "same": "true" if alike else "false"}
        raise UnsettledError("unsettled", "Not sent: a change not yet known done or not holds it back", placeholders)
    if prepared.refused is not None:
        raise prepared.refused
    if prepared.send is None:
        return {"after_error": False, **prepared.unsent}
    baseline = None if prepared.baseline is None else prepared.baseline.kept
    key = None if sending.request_key is None or sending.user_id is None else kept_key(sending.user_id, sending.request_key)
    # Listed in the same step as the lock above, so that the same change sent meanwhile finds it.
    listed = unsettled.async_add(
        command,
        kept,
        sending.user_id,
        children,
        request_key=key,
        about=about(command, kept, prepared.read, day),
        title=prepared.title,
        touches=touched,
        same=same,
        baseline=baseline,
        digest=sending.digest,
    )
    gone = False
    try:
        try:
            await unsettled.async_write()
        except WriteFailedError as err:
            raise NotSentError("not_written", f"It could not be written down before it was sent, so it was not sent: {err}", {"error": str(err)}) from None
        gone = True
        changed = await _change(hass, runtime, prepared, prepared.send, listed)
    except NotDoneError:
        unsettled.async_settle(listed, Status.NOT_DONE)
        raise
    except UnknownError:
        unsettled.async_set(listed, Status.UNKNOWN)
        raise
    except FamilyActionError:
        unsettled.async_drop(listed, Status.NOT_DONE)
        raise
    except BaseException:
        # Cancelled: once it may have gone, it is not known whether it was done.
        if gone:
            unsettled.async_set(listed, Status.UNKNOWN)
        else:
            unsettled.async_drop(listed)
        raise
    if changed.after_error:
        unsettled.async_settle(listed, Status.DONE)
    else:
        unsettled.async_drop(listed, Status.DONE)
    try:
        return await prepared.finish(changed)
    finally:
        _after(runtime, prepared, changed)


class KeptError(FamilyActionError):
    """A request sent again, answered with the error it was answered with before.

    Attributes:
        code: The websocket error code it was answered with.
    """

    def __init__(self, code: str, translation_key: str, message: str, placeholders: dict[str, str] | None = None) -> None:
        super().__init__(translation_key, message, placeholders)
        self.code = code


ERRORS: list[tuple[type[FamilyActionError], str]] = [
    (NotFoundError, ERR_NOT_FOUND),
    (InvalidError, ERR_INVALID_FORMAT),
    (RefusedError, ERR_SERVICE_VALIDATION_ERROR),
    (NotSupportedError, ERR_NOT_SUPPORTED),
    (NotAllowedError, ERR_NOT_ALLOWED),
    (NotSentError, "not_sent"),
    (SlotTakenError, "slot_taken"),
    (NotDoneError, "not_done"),
    (UnknownError, "outcome_unknown"),
    (UnsettledError, "unsettled"),
    (InProgressError, "in_progress"),
    (RequestConflictError, "request_conflict"),
]
"""The websocket error code of each error of an action; any other is `home_assistant_error`."""


def code_of(err: FamilyActionError) -> str:
    """The websocket error code `err` is answered with."""
    if isinstance(err, KeptError):
        return err.code
    return next((code for kind, code in ERRORS if isinstance(err, kind)), ERR_HOME_ASSISTANT_ERROR)


def _failed(err: FamilyActionError, sent: str) -> Outcome:
    """What became of a request sent as the digest `sent` tells and answered with `err`, with the
    listed change it is or that refused it."""
    listed = err.placeholders.get("unsettled_id")
    error = {"code": code_of(err), "message": str(err), "translation_key": err.translation_key, "placeholders": err.placeholders}
    same = err.placeholders.get("same", "true") == "true"
    return Outcome(at=dt_util.utcnow().isoformat(), result=None, error=error, unsettled_id=listed, same=same, digest=sent)


def _replayed(kept: Outcome) -> dict[str, Any]:
    """What a request sent again answers, as kept: its answer, or its error raised.

    Raises:
        KeptError: It was answered with an error.
        UnsettledError: It listed a change, and its answer was not kept, as where Home Assistant
            stopped before it came.
    """
    if kept["result"] is not None:
        return kept["result"]
    if (error := kept["error"]) is not None:
        raise KeptError(error["code"], error["translation_key"], error["message"], error["placeholders"])
    raise UnsettledError("unsettled", "Not sent again: it was sent before", {"unsettled_id": str(kept["unsettled_id"]), "same": "true"})


def digest(arguments: Mapping[str, Any]) -> str:
    """What tells a change's command and arguments, `arguments` as its schema validated them with
    its `type`, apart from any other's, whatever the order of their fields."""
    return hashlib.sha256(json.dumps(arguments, sort_keys=True, default=str).encode()).hexdigest()


async def requested(hass: HomeAssistant, user_id: str, request_key: str, sent: str, work: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """What `work`, sending the change whose command and arguments `digest` made `sent` of, answers
    for the user's call `request_key`, the key `user_id` sent the change with: noted as made ready
    from now until it answers, and what it answers kept by the user and the key, with what it was
    sent with, as `request_answer` tells it. A call already answered is answered as before, and
    `work` is not done again.

    Raises:
        InProgressError: The call is being made ready already.
        RequestConflictError: The key was sent before with another command or other arguments.
        FamilyActionError: As `work` raises, or as the call was answered before.
    """
    unsettled = unsettled_of(hass)
    key = kept_key(user_id, request_key)
    if unsettled.preparing(key):
        raise InProgressError("in_progress", "This request is being made ready already")
    if (kept := unsettled.outcome(key)) is not None:
        # An outcome kept without a digest tells nothing of what it was sent with.
        if kept.get("digest", sent) != sent:
            raise RequestConflictError("request_conflict", "This request was sent before with another command or other arguments")
        return _replayed(kept)
    unsettled.async_begin(key)
    try:
        answer = await work()
    except FamilyActionError as err:
        unsettled.async_end(key, _failed(err, sent))
        raise
    except BaseException:
        unsettled.async_end(key, None)
        raise
    unsettled.async_end(key, Outcome(at=dt_util.utcnow().isoformat(), result=answer, error=None, unsettled_id=None, same=False, digest=sent))
    return answer


def _kept_at_home(hass: HomeAssistant, key: str) -> Requested | None:
    """The change of what is brought kept by `key`, a user's key of a call, through a loaded entry;
    None where none is."""
    return next((found for entry in loaded_entries(hass) if (found := entry.runtime_data.packing.request(key)) is not None), None)


def refuse_kept_at_home(hass: HomeAssistant, user_id: str, request_key: str) -> None:
    """Refuse the user's call `request_key`, the key `user_id` sends a change to Aula with, where a
    change of what is brought was kept with it.

    Raises:
        RequestConflictError: A change of what is brought was kept with the key.
    """
    if _kept_at_home(hass, kept_key(user_id, request_key)) is not None:
        raise RequestConflictError("request_conflict", "This request was sent before with another command or other arguments")


async def kept_request(
    hass: HomeAssistant, user_id: str, request_key: str, sent: str, work: Callable[[tuple[str, str]], dict[str, Any]]
) -> dict[str, Any]:
    """What `work` answers for the user's call `request_key`, the key `user_id` sent a change kept
    at home with, whose command and arguments `digest` made `sent` of; `work` is given the key and
    `sent` to keep with what it changes, in the same write. A call kept before is answered as it
    was, and `work` is not done again.

    Raises:
        InProgressError: A change sent to Aula with the key is being made ready.
        RequestConflictError: The key was sent before with another command or other arguments.
        FamilyActionError: As `work` raises.
    """
    key = kept_key(user_id, request_key)
    unsettled = unsettled_of(hass)
    if unsettled.preparing(key):
        raise InProgressError("in_progress", "This request is being made ready already")
    kept = _kept_at_home(hass, key)
    if unsettled.outcome(key) is not None or (kept is not None and kept["digest"] != sent):
        raise RequestConflictError("request_conflict", "This request was sent before with another command or other arguments")
    if kept is not None:
        return kept["result"]
    return work((key, sent))


def request_answer(hass: HomeAssistant, user_id: str, request_key: str, age: float) -> dict[str, Any]:
    """What became of the call the user `user_id` sent with `request_key` `age` seconds ago, reading
    nothing: `preparing` while it is made ready; `not_sent` where nothing is kept of it, as nothing
    was sent; `forgotten` where nothing is kept of it and it is older than what is kept, so it
    cannot be told; `done` with what it answered; `failed` with the error it was answered with, its
    code, message, translation key, translation domain and placeholders; or `unsettled`, with the
    listed change it is or that refused it, whether that is the same, and that change's status, or
    what it was settled as, None where neither is kept. Every field is sent, None where the status
    has none."""
    unsettled = unsettled_of(hass)
    key = kept_key(user_id, request_key)
    none: dict[str, Any] = {"result": None, "error": None, "unsettled_id": None, "same": None, "change": None}
    if unsettled.preparing(key):
        return {"status": "preparing", **none}
    kept = unsettled.outcome(key)
    if kept is None:
        if (at_home := _kept_at_home(hass, key)) is not None:
            return {**none, "status": "done", "result": at_home["result"]}
        return {"status": "forgotten" if age > OUTCOMES_KEPT.total_seconds() else "not_sent", **none}
    if (listed_id := kept["unsettled_id"]) is not None:
        listed = unsettled.get(listed_id)
        status = unsettled.settled_as(listed_id) if listed is None else listed["status"]
        return {**none, "status": "unsettled", "unsettled_id": listed_id, "same": kept["same"], "change": status}
    if kept["result"] is not None:
        return {**none, "status": "done", "result": kept["result"]}
    error = kept["error"] or {}
    return {
        **none,
        "status": "failed",
        "error": {
            "code": error.get("code"),
            "message": error.get("message"),
            "translation_key": error.get("translation_key"),
            "translation_domain": DOMAIN,
            "translation_placeholders": error.get("placeholders") or {},
        },
    }


async def fresh_notifications(hass: HomeAssistant, runtime: AulaRuntimeData) -> list[AulaNotification]:
    """Aula's notifications to the entry's guardian, read now."""
    coordinator = runtime.data_coordinator
    children = coordinator.data.children if coordinator.data else []
    return await _aula(hass, runtime, lambda: runtime.client.get_notifications(children))


def _clock(value: time | None) -> str | None:
    return None if value is None else value.strftime("%H:%M")


def _day_after(day: date | None) -> str | None:
    """The day after `day`, which ends a range it is the last day of, as ISO text; None for none."""
    return None if day is None else (day + timedelta(days=1)).isoformat()


def sick_done(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, sick: bool) -> Check[AulaSickReportRoute]:
    """Whether the child is told as reported sick today where it is to be `sick`, or as not, with
    the way it is reported along where it is; None on a day after the check was made, as Aula tells
    only today's presence."""
    day = institution_today()

    async def check() -> Done[AulaSickReportRoute] | bool | None:
        if institution_today() != day:
            return None
        found = await _aula(hass, runtime, lambda: runtime.client.check_sick_report(child))
        if found.sick_today is None:
            return None
        return Done(found.route) if found.sick_today is sick else False

    return check


async def prepare_report_sick(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile) -> Prepared[AulaSickReportRoute]:
    """Report the child sick today, the way Aula offers; it answers the way it was reported."""

    async def finish(changed: Changed[AulaSickReportRoute]) -> dict[str, Any]:
        if (memory := _memory(hass, runtime)) is not None:
            memory.note_sick(child.id, institution_today())
        return changed.answer(route=mapped(SICK_ROUTE, changed.value or AulaSickReportRoute.AULA))

    return Prepared(
        sick_done(hass, runtime, child, True),
        lambda: runtime.client.report_sick(child),
        finish,
        refused=_sick_custody(runtime, child),
        after=_reading(runtime, DAILY_OVERVIEWS),
    )


async def check_sick_report(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile) -> dict[str, Any]:
    """The way the child is reported sick, and whether it is and may be, found without sending
    anything: through Aula's presence module by the child's presence read anew, through Tabulex by
    looking the child up, kept until the next look-up."""
    check = await _aula(hass, runtime, lambda: runtime.client.check_sick_report(child))
    if check.route == AulaSickReportRoute.AULA:
        await runtime.data_coordinator.async_read(DAILY_OVERVIEWS)
    elif check.route == AulaSickReportRoute.TABULEX:
        block = "child_not_found" if check.found is False else "other_institution" if check.same_institution is False else None
        runtime.memory.note_lookup(child.id, block)
    inputs = replace(day_inputs(runtime, child), route=check.route)
    return {"route": mapped(SICK_ROUTE, check.route), "sick_report": sick_report_on(inputs, custody_of(child))}


def _sick_custody(runtime: AulaRuntimeData, child: AulaChildProfile) -> RefusedError | None:
    """Why a sick report of the child is refused where Aula's presence module takes it and the
    guardian has no custody of the child, nor extended access to it; None where it is not."""
    if runtime.data_coordinator.data.sick_routes.get(child.id) == AulaSickReportRoute.AULA and not custody_of(child):
        return RefusedError("no_custody", "Aula lets only a guardian with custody of the child report it sick or take the report back")
    return None


async def prepare_undo_sick(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile) -> Prepared[AulaSickReportRoute]:
    """Take back today's report that the child is sick, which only Aula's presence module takes;
    it answers the way it was taken back."""

    async def undo() -> AulaSickReportRoute:
        await runtime.client.undo_sick(child)
        return AulaSickReportRoute.AULA

    async def finish(changed: Changed[AulaSickReportRoute]) -> dict[str, Any]:
        if (memory := _memory(hass, runtime)) is not None:
            memory.forget_sick(child.id, institution_today())
        return changed.answer(route=mapped(SICK_ROUTE, AulaSickReportRoute.AULA))

    return Prepared(sick_done(hass, runtime, child, False), undo, finish, refused=_sick_custody(runtime, child), after=_reading(runtime, DAILY_OVERVIEWS))


def _profiles(hass: HomeAssistant) -> list[AulaProfile]:
    """The guardians' profiles of every loaded entry, as each read them last."""
    return [profile for each in loaded_entries(hass) for profile in each.runtime_data.data_coordinator.data.profiles]


def _family(hass: HomeAssistant) -> set[str]:
    """The names of the guardians of every loaded entry."""
    return {profile.name for profile in _profiles(hass)}


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)


def _last_activity(thread: AulaMessageThread) -> datetime:
    return _aware(thread.latest_message.send_datetime if thread.latest_message is not None else thread.started_datetime)


def _can_reply(thread: AulaMessageThread) -> bool:
    return not thread.is_thread_or_subscription_deleted


def _not_repliable(thread_id: int) -> NotFoundError:
    return NotFoundError("thread_not_found", "No thread that can be replied in has that id", {"thread_id": str(thread_id)})


def _reply(
    hass: HomeAssistant, runtime: AulaRuntimeData, thread: AulaMessageThread, text: str, wrote: Callable[[], None] = lambda: None
) -> Prepared[str | None]:
    """Reply to everyone in `thread`, once, and mark it read to the reply, but a sensitive thread,
    which is left as Aula has it; it answers whether it was marked. Once it is done, `wrote` is
    called. It is refused (`NotFoundError`) where the thread cannot be replied in, and
    (`message_too_long`) where the library finds the text, as Aula counts it, longer than Aula takes.
    """

    async def finish(changed: Changed[str | None]) -> dict[str, Any]:
        wrote()
        return changed.answer(read=await _read_after_reply(runtime, thread, changed.value))

    return Prepared(
        replied(hass, runtime, thread, text, newest_of(thread)),
        lambda: runtime.client.reply(thread.id, text),
        finish,
        refused=None if _can_reply(thread) else _not_repliable(thread.id),
        baseline=_replied_since(hass, runtime, thread, text),
        after=_replied_read(runtime, thread),
        read={"sensitive": True} if thread.sensitive else {},
        title=thread.subject,
        refusal="message_too_long",
    )


async def _about(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, wanted: Sequence[int]) -> list[AulaMessageThread]:
    """The threads of the newest page about the child, and those `wanted` about it from further back.

    Those wanted that are not among the newest about the child are looked for in one pass over
    Aula's list of threads, from the newest page, as far as it is searched; the newest page is
    read once.
    """
    return await _aula(hass, runtime, lambda: runtime.client.threads_about(child, wanted))


async def threads(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, unread: bool, readable: bool, wanted: Sequence[int] = ()
) -> dict[str, Any]:
    """The threads about the child, newest first, each as `thread_answer` tells it, with the one
    remembered for it and whether it is to be asked again, null where none is.

    The thread remembered for the child, and those `wanted`, are found further back than the
    newest page too, where they are about the child.
    """
    remembered = runtime.memory.thread(child.id)
    remembered_id = None if remembered is None else remembered["id"]
    found = await _about(hass, runtime, child, [*([] if remembered_id is None else [remembered_id]), *wanted])
    thread = next((thread for thread in found if thread.id == remembered_id), None)
    year = institution_midnight(school_year_start(institution_today()))
    stale = thread is None or _aware(thread.started_datetime) < year or not _can_reply(thread)
    return {
        "threads": [thread_answer(hass, runtime, thread, unread, readable) for thread in found],
        "remembered": None if remembered_id is None else {"thread_id": remembered_id, "stale": stale},
    }


def _plain(html: str) -> str:
    """The words of `html`, without its markup, one space between each."""
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


def _newer(message: AulaMessage | AulaMessagePreview, than: Mapping[str, Any]) -> bool:
    """Whether `message` was sent after the message `than` tells, by its `message_id` and `sent`
    time, or is another sent at the same time."""
    sent, before = _aware(message.send_datetime), dt_util.parse_datetime(str(than["sent"]))
    return before is not None and (sent > before or (sent == before and message.id != than["message_id"]))


def newest_of(thread: AulaMessageThread) -> dict[str, Any]:
    """The id and time of the newest message `thread` tells, None for each where it tells none."""
    newest = thread.latest_message
    return {"message_id": None, "sent": None} if newest is None else {"message_id": newest.id, "sent": _aware(newest.send_datetime).isoformat()}


def replied(hass: HomeAssistant, runtime: AulaRuntimeData, thread: AulaMessageThread, text: str, before: Mapping[str, Any]) -> Check[str | None]:
    """Whether the newest message of the guardian's in the thread is newer than the message
    `before` tells, as `newest_of` tells it, and holds `text`, as plain text, with that message's id
    where it does; None where `before` tells no message to hold it to.

    A sensitive thread's messages are never read: its newest message, as Aula's list of threads
    tells it, is held to `before` and `text` alone, and where it is newer and its text cannot be told
    the same, whether it is the reply cannot be told (None)."""

    async def check() -> Done[str | None] | bool | None:
        if before.get("sent") is None:
            return None
        if thread.sensitive:
            return await _replied_as_listed(hass, runtime, thread, text, before)
        messages = await _aula(hass, runtime, lambda: runtime.client.get_messages(thread))
        guardian, _ = _own(runtime)
        own = [message for message in messages if message.sender is not None and message.sender.institution_profile_id in guardian]
        newest = max(own, key=lambda message: _aware(message.send_datetime), default=None)
        if newest is None or not _newer(newest, before) or newest.text is None:
            return False
        return Done(newest.id) if _plain(newest.text.html) == " ".join(text.split()) else False

    return check


async def _replied_as_listed(
    hass: HomeAssistant, runtime: AulaRuntimeData, thread: AulaMessageThread, text: str, before: Mapping[str, Any]
) -> Done[str | None] | bool | None:
    """Whether the newest message of `thread`, read anew from Aula's list of threads, is the reply
    `text` sent after the message `before` tells: not where nothing is newer, and None where what is
    newer cannot be told to be it."""
    listed = (await _aula(hass, runtime, lambda: runtime.client.find_threads([thread.id]))).get(thread.id)
    newest = None if listed is None else listed.latest_message
    if newest is None:
        return None
    if not _newer(newest, before):
        return False
    return Done(newest.id) if newest.text is not None and _plain(newest.text.html) == " ".join(text.split()) else None


def _replied_since(hass: HomeAssistant, runtime: AulaRuntimeData, thread: AulaMessageThread, text: str) -> Baseline[str | None]:
    """What a reply's check holds to: the newest message of the thread before it was sent."""
    return Baseline(newest_of(thread), lambda kept: replied(hass, runtime, thread, text, kept))


async def prepare_reply(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, thread_id: int, text: str, page: int | None = None
) -> Prepared[str | None]:
    """Reply in a thread about the child as `_reply` does, and remember it as the child's. With
    `page`, the page of threads it was listed on, it is found as `_find_thread` finds it. It is
    refused (`NotFoundError`) where the thread is not one about the child that can be replied in."""
    thread: AulaMessageThread | None
    if page is None:
        found = await _about(hass, runtime, child, [thread_id])
        thread = next((thread for thread in found if thread.id == thread_id), None)
    else:
        try:
            thread = await _find_thread(hass, runtime, thread_id, page)
        except NotFoundError:
            thread = None
        if thread is not None and all(about.profile_id != child.profile_id for about in thread.regarding_children):
            thread = None
    if thread is None:
        return Prepared(_untold, None, _answering(), refused=_not_repliable(thread_id))

    def wrote() -> None:
        if (memory := _memory(hass, runtime)) is not None:
            memory.note_wrote(child.id, thread_id, institution_now())

    return _reply(hass, runtime, thread, text, wrote)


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


def _replied_read(runtime: AulaRuntimeData, thread: AulaMessageThread) -> Callable[[Changed[Any]], None]:
    """What reads again, in the background, after a reply in `thread`: the threads where it is
    sensitive, and the threads and the notifications where it is not."""
    return _reading(runtime, MESSAGE_THREADS) if thread.sensitive else _reading(runtime, NOTIFICATIONS, MESSAGE_THREADS)


def _own(runtime: AulaRuntimeData) -> tuple[set[int], dict[int, int]]:
    """The guardian's institution profile ids, and the children's ids by their profile ids."""
    data = runtime.data_coordinator.data
    guardian = {own.id for profile in data.profiles for own in profile.institution_profiles}
    return guardian, {child.profile_id: child.id for child in data.children}


def _concerned(named: Sequence[int], children: Iterable[int]) -> list[int]:
    """The children `named`, or every one of `children` where Aula names none."""
    return list(named) or list(children)


def _thread_children(runtime: AulaRuntimeData, thread: AulaMessageThread) -> list[int]:
    """The login's children the thread is about; every one where Aula names none, and none where
    it names only others."""
    _, children = _own(runtime)
    if not thread.regarding_children:
        return list(children.values())
    return [children[child.profile_id] for child in thread.regarding_children if child.profile_id in children]


def _sender(recipient: AulaThreadRecipient | None, guardian: set[int]) -> dict[str, Any]:
    """Who wrote: their name and role, whether it was the guardian, and Aula's link to their picture."""
    if recipient is None:
        return {"name": None, "role": "", "own": False, "picture": None}
    own = recipient.institution_profile_id in guardian
    return {"name": recipient.full_name or None, "role": recipient.role, "own": own, "picture": recipient.picture_url}


def _readable(thread: AulaMessageThread) -> AulaMessageThread:
    """The thread, where it may be read.

    Raises:
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    if thread.sensitive:
        raise NotSupportedError("thread_sensitive", "The thread is marked sensitive; read it in Aula")
    return thread


def _threads_answer(hass: HomeAssistant, runtime: AulaRuntimeData, found: Sequence[AulaMessageThread], more: bool, unread: bool) -> dict[str, Any]:
    """A page of threads in Aula's order, and whether more follow."""
    return {"threads": [thread_answer(hass, runtime, thread, unread) for thread in found], "more": more}


def message_threads(hass: HomeAssistant, runtime: AulaRuntimeData, unread: bool) -> dict[str, Any]:
    """The newest page of the entry's message threads as last read, in Aula's order, and
    whether Aula has more further back; without `unread`, each is read. A
    thread marked sensitive says so, and nothing of what it holds."""
    data = runtime.data_coordinator.data
    return _threads_answer(hass, runtime, data.message_threads, data.more_threads, unread)


async def thread_page(hass: HomeAssistant, runtime: AulaRuntimeData, page: int, unread: bool) -> dict[str, Any]:
    """The `page`th page of the entry's message threads, 0 the newest, as `message_threads`
    answers; read from Aula now, once, and kept nowhere."""
    read = await _aula(hass, runtime, lambda: runtime.client.get_message_thread_page(page))
    return _threads_answer(hass, runtime, read.threads, read.more, unread)


def thread_answer(hass: HomeAssistant, runtime: AulaRuntimeData, thread: AulaMessageThread, unread: bool, readable: bool = True) -> dict[str, Any]:
    """A thread as it is listed, with the names of the staff in it: those Aula gives the role of an
    employee, and, where it gives no role, those not of the family of any loaded entry. Without
    `unread`, it is read, and without `readable` its newest message is not told. One marked
    sensitive says so, and nothing of what it holds."""
    guardian, _ = _own(runtime)
    newest = thread.latest_message
    family = _family(hass)
    return {
        "id": thread.id,
        "subject": thread.subject,
        "time": _last_activity(thread).isoformat(),
        "text": None if not readable or thread.sensitive or newest is None or newest.text is None else newest.text.html,
        "read": thread.read or not unread,
        "sensitive": thread.sensitive,
        "child_ids": _thread_children(runtime, thread),
        "started_by": _sender(thread.creator, guardian)["name"],
        "can_reply": _can_reply(thread),
        "participants": [
            recipient.full_name
            for recipient in thread.recipients
            if recipient.role == "employee" or (not recipient.role and recipient.full_name not in family)
        ],
    }


async def _on_page(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int) -> tuple[AulaMessageThread | None, bool]:
    """The thread `thread_id` on the `page`th page of the entry's threads, 0 the newest, or None,
    and whether more pages follow it."""
    read = await _aula(hass, runtime, lambda: runtime.client.get_message_thread_page(page))
    return next((thread for thread in read.threads if thread.id == thread_id), None), read.more


async def _near(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int) -> AulaMessageThread | None:
    """The thread `thread_id` on the `page`th page of the entry's threads, or on the page before or
    after it; None where none of them has it."""
    found, more = await _on_page(hass, runtime, thread_id, page)
    # A new thread moves the others a place further back, and one gone a place nearer. The newest
    # page has just been looked at as last read.
    if found is None and page > 1:
        found, _ = await _on_page(hass, runtime, thread_id, page - 1)
    if found is None and more:
        found, _ = await _on_page(hass, runtime, thread_id, page + 1)
    return found


async def _read_thread(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int | None) -> AulaMessageThread | None:
    """The thread `thread_id` read anew from Aula's list of threads: first on the `page`th page it
    was listed on and the pages beside it, where `page` is given, then from the newest, as far as
    Aula's list is searched; None where it is not found."""
    found = None if page is None else await _near(hass, runtime, thread_id, page)
    if found is None:
        found = (await _aula(hass, runtime, lambda: runtime.client.find_threads([thread_id]))).get(thread_id)
    return found


async def _find_thread(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int | None = None) -> AulaMessageThread:
    """The thread `thread_id` among the newest page of the entry's threads, as last read, or read
    anew from further back, as `_read_thread` reads it, sensitive or not.

    Raises:
        NotFoundError: Aula's list has no such thread.
    """
    newest = runtime.data_coordinator.data.message_threads
    thread = next((item for item in newest if item.id == thread_id), None) or await _read_thread(hass, runtime, thread_id, page)
    if thread is None:
        raise NotFoundError("thread_not_found", "No such thread", {"thread_id": str(thread_id)})
    return thread


async def _found_thread(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int | None = None) -> AulaMessageThread:
    """The thread `thread_id`, found as `_find_thread` finds it, where it may be read.

    Raises:
        NotFoundError: Aula's list has no such thread.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    return _readable(await _find_thread(hass, runtime, thread_id, page))


def _file(attachment: AulaPostAttachment | AulaMessageAttachment, kept: bool) -> dict[str, Any]:
    """What an attachment can be shown as, and Aula's links to its file and to a smaller picture of
    it; no file where Aula does not keep it itself, as `kept` or its medium tells."""
    kept = kept and attachment.media_type is not AulaMediaType.LINK
    return {
        "format": attachment_format(attachment.name, attachment.url, attachment.media_type),
        "file": attachment.url if kept else None,
        "preview": attachment.thumbnail_url,
    }


async def thread_messages(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, unread: bool, page: int | None = None) -> dict[str, Any]:
    """A thread's newest page of messages, the newest first, found further back than the newest
    page of threads too; without `unread`, the thread is read. Reading them leaves the thread as
    Aula has it, read or not. An unread thread names the newest message it was read to, as its
    read mark was before the messages were read; null where none was; each message after it is
    unread, every one where it names none. `page` is the page of threads it was listed on, where
    known."""
    client = runtime.client
    thread = await _found_thread(hass, runtime, thread_id, page)
    messages = await _aula(hass, runtime, lambda: client.get_messages(thread))
    guardian, _ = _own(runtime)
    last_read = None if thread.read or not unread else thread.last_read_message_id
    read_to = next((index for index, message in enumerate(messages) if message.id == last_read), len(messages))
    return {
        "thread": {
            "id": thread.id,
            "subject": thread.subject,
            "read": thread.read or not unread,
            "last_read": last_read,
            "child_ids": _thread_children(runtime, thread),
        },
        "messages": [
            {
                "id": message.id,
                "kind": mapped(MESSAGE_KIND, message.message_type),
                "time": _aware(message.send_datetime).isoformat(),
                "unread": not thread.read and unread and index < read_to,
                "html": message.text.html if message.text else "",
                "from": _sender(message.sender, guardian),
                "attachments": [
                    {
                        "name": attachment.name,
                        "kind": mapped(ATTACHMENT_KIND, attachment.kind),
                        "url": attachment.url,
                        "thumbnail": attachment.thumbnail_url,
                        **_file(attachment, attachment.kind in (AulaAttachmentKind.FILE, AulaAttachmentKind.MEDIA)),
                    }
                    for attachment in message.attachments
                ],
            }
            for index, message in enumerate(messages)
        ],
    }


async def prepare_reply_all(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, text: str, page: int | None = None) -> Prepared[str | None]:
    """Reply in a thread as `_reply` does, found further back than the newest page of threads too.
    `page` is the page of threads it was listed on, where known. It is refused (`NotFoundError`)
    where Aula's list has no such thread or it cannot be replied in."""
    try:
        thread = await _find_thread(hass, runtime, thread_id, page)
    except NotFoundError as err:
        return Prepared(_untold, None, _answering(), refused=err)
    return _reply(hass, runtime, thread, text)


async def prepare_mark_thread_read(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int | None = None) -> Prepared[bool]:
    """Tell Aula the guardian has read the thread to its newest message, as opening it in Aula
    does, once, found further back than the newest page of threads too; it answers whether there
    was a message to read. The threads are read again after, in the background. `page` is the page
    of threads it was listed on, where known.

    It is refused where Aula's list has no such thread (`NotFoundError`), or it is marked
    sensitive, to be read in Aula alone (`NotSupportedError`).
    """
    check = thread_marked(hass, runtime, thread_id, page, True)
    after = _reading(runtime, MESSAGE_THREADS)

    async def finish(changed: Changed[bool]) -> dict[str, Any]:
        return changed.answer(changed=bool(changed.value))

    try:
        thread = await _found_thread(hass, runtime, thread_id, page)
    except (NotFoundError, NotSupportedError) as err:
        return Prepared(check, None, finish, refused=err, after=after)

    async def mark() -> bool:
        return await runtime.client.mark_thread_read(thread) is not None

    return Prepared(check, mark, finish, after=after, title=thread.subject)


def thread_marked(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int | None, read: bool) -> Check[bool]:
    """Whether the thread `thread_id`, read anew as `_found_thread` reads it from further back,
    is read by its own read mark where it is to be `read`, or unread, telling that it was marked;
    None where it is not found."""

    async def check() -> Done[bool] | bool | None:
        found = await _read_thread(hass, runtime, thread_id, page)
        if found is None:
            return None
        return Done(True) if found.read is read else False

    return check


async def prepare_mark_thread_unread(hass: HomeAssistant, runtime: AulaRuntimeData, thread_id: int, page: int | None = None) -> Prepared[bool]:
    """Tell Aula the guardian has not read the thread, as Aula's "mark as unread" does, once,
    found further back than the newest page of threads too; it answers whether it was sent, which
    it is not where Aula told no subscription to the thread. The threads and the notifications, to
    which Aula adds one of the thread, are read again after, in the background. `page` is the page
    of threads it was listed on, where known.

    It is refused where Aula's list has no such thread (`NotFoundError`), or it is marked
    sensitive, to be read in Aula alone (`NotSupportedError`).
    """
    check = thread_marked(hass, runtime, thread_id, page, False)
    after = _reading(runtime, MESSAGE_THREADS, NOTIFICATIONS)

    async def finish(changed: Changed[bool]) -> dict[str, Any]:
        return changed.answer(changed=bool(changed.value))

    try:
        thread = await _found_thread(hass, runtime, thread_id, page)
    except (NotFoundError, NotSupportedError) as err:
        return Prepared(check, None, finish, refused=err, after=after)
    return Prepared(check, lambda: runtime.client.mark_thread_unread(thread), finish, after=after, title=thread.subject)


def _notifications(runtime: AulaRuntimeData) -> list[AulaNotification]:
    """Aula's notifications, as the entry read them last."""
    data = runtime.data_coordinator.data
    return data.notifications if data else []


def _post(post: AulaPost, unread: frozenset[int], children: Iterable[int]) -> dict[str, Any]:
    """A post as it is told, unread where its id is among `unread`, about every one of `children`
    where Aula relates it to none."""
    return {
        "id": post.id,
        "title": post.title,
        "html": post.html,
        "time": post.timestamp.isoformat(),
        "unread": post.id in unread,
        "important": post.is_important,
        "important_start": post.important_from.isoformat() if post.important_from else None,
        "important_end": _day_after(post.important_to),
        "author": post.author,
        "author_picture": post.author_picture_url,
        "institution_name": post.institution,
        "groups": post.groups,
        "comment_count": post.comment_count,
        "attachments": [
            {"name": attachment.name, "url": attachment.url, "thumbnail": attachment.thumbnail_url, "media": attachment.is_media, **_file(attachment, True)}
            for attachment in post.attachments
        ],
        "child_ids": _concerned(post.children, children),
    }


def _unread_posts(runtime: AulaRuntimeData, unread: bool) -> frozenset[int]:
    return unread_posts(_notifications(runtime)) if unread else frozenset[int]()


def posts(runtime: AulaRuntimeData, unread: bool) -> dict[str, Any]:
    """The newest posts of the entry's news feed as last read, each saying whether it is unread:
    while Aula has a notification of it, and only with `unread`."""
    found = runtime.posts_coordinator.data
    unread_ids = _unread_posts(runtime, unread)
    children = [child.id for child in runtime.data_coordinator.data.children]
    return {"posts": [_post(post, unread_ids, children) for post in found.posts]}


async def fresh[T](coordinator: SubscribedCoordinator[T]) -> T:
    """What a coordinator of what is subscribed to holds, read first where a subscription would read it.

    Raises:
        AulaError: Nothing has been read, and it could not be.
    """
    try:
        return await coordinator.async_fresh()
    except UpdateFailed:
        raise read_error(coordinator.last_exception) from None


def read_error(failed: BaseException | None) -> AulaError:
    """What tells why a coordinator's read failed, from its last exception, `failed`: the login
    Aula no longer accepts, or Aula not read."""
    if isinstance(failed, ConfigEntryAuthFailed):
        return AulaError("login_expired", "The login to Aula has expired. Log in with MitID again.")
    text = (failed.translation_placeholders or {}).get("error", "") if isinstance(failed, UpdateFailed) else ""
    return AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text})


def update_error(err: UpdateFailed) -> AulaError:
    """What tells why a read that failed with `err`, translated, failed."""
    return AulaError(err.translation_key or "cannot_connect", str(err), err.translation_placeholders or {})


async def fresh_posts(runtime: AulaRuntimeData, unread: bool) -> dict[str, Any]:
    """The newest posts of the entry's news feed, read where a subscription would read them; as `posts`."""
    await fresh(runtime.posts_coordinator)
    return posts(runtime, unread)


async def post(hass: HomeAssistant, runtime: AulaRuntimeData, post_id: int, unread: bool) -> dict[str, Any]:
    """The post `post_id` as Aula tells it alone, read now; reading it may tell Aula the post was read.

    Raises:
        NotFoundError: Aula has no such post for the guardian.
    """
    found = await _aula(hass, runtime, lambda: runtime.client.get_post(post_id))
    if found is None:
        raise NotFoundError("post_not_found", "No such post", {"post_id": str(post_id)})
    return {"post": _post(found, _unread_posts(runtime, unread), [child.id for child in runtime.data_coordinator.data.children])}


async def prepare_mark_post_seen(hass: HomeAssistant, runtime: AulaRuntimeData, post_id: int) -> Prepared[list[AulaNotification]]:
    """Tell Aula the guardian has seen the post, as opening it in Aula does, once; it answers how
    many of Aula's notifications of it went.

    Aula's notifications of the post are deleted, read anew first; where there are none, nothing
    is sent. The entry reads its notifications again after.
    """
    client = runtime.client
    seen = about_post(await fresh_notifications(hass, runtime), post_id)

    send = (lambda: client.delete_notifications(list(seen))) if seen else None
    return Prepared(post_seen(hass, runtime, post_id), send, _answering(notifications_deleted=len(seen)), {"notifications_deleted": 0}, after=_reading(runtime, NOTIFICATIONS))


def post_seen(hass: HomeAssistant, runtime: AulaRuntimeData, post_id: int) -> Check:
    """Whether Aula has no notification of the post, read anew."""

    async def check() -> bool:
        return not about_post(await fresh_notifications(hass, runtime), post_id)

    return check


def album_answer(album: AulaAlbum, unread: int) -> dict[str, Any]:
    """An album as it is told, with how many of its pictures and videos are unseen."""
    return {
        "id": album.id,
        "title": album.title,
        "description": album.description,
        "time": album.created.isoformat() if album.created else None,
        "creator": None if album.creator is None else {"name": album.creator, "role": None},
        "creator_picture": album.creator_picture_url,
        "thumbnails": album.thumbnails,
        "unseen_count": unread,
    }


def albums(runtime: AulaRuntimeData, unread: bool) -> dict[str, Any]:
    """The newest albums of the entry's gallery as last read, each with how many of its pictures and
    videos are unseen: while Aula has a notification of them, and only with `unread`."""
    found = runtime.albums_coordinator.data
    unseen = unread_pictures(_notifications(runtime)).albums if unread else dict[int, frozenset[int]]()
    return {"albums": [album_answer(album, len(unseen.get(album.id, frozenset[int]()))) for album in found]}


async def fresh_albums(runtime: AulaRuntimeData, unread: bool) -> dict[str, Any]:
    """The newest albums of the entry's gallery, read where a subscription would read them; as `albums`."""
    await fresh(runtime.albums_coordinator)
    return albums(runtime, unread)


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
        "child_ids": [child for child in media.children if child in own],
        "unseen": media.id in unseen,
        "by": media.creator,
        "tagged": media.tagged,
    }


def _own_children(runtime: AulaRuntimeData) -> set[int]:
    coordinator = runtime.data_coordinator
    return {child.id for child in (coordinator.data.children if coordinator.data else [])}


def _unseen(runtime: AulaRuntimeData, unread: bool) -> UnreadPictures:
    return unread_pictures(_notifications(runtime) if unread else [])


async def album(hass: HomeAssistant, runtime: AulaRuntimeData, album_id: int, page: int, unread: bool) -> dict[str, Any]:
    """An album of the entry's gallery, how many pictures and videos it has, and the `page`th page
    of them, 0 the first, the newest first, and whether more follow; each says the entry's children
    tagged in it, and whether it is unseen, only with `unread`."""
    client = runtime.client
    coordinator = runtime.data_coordinator
    index = page * MEDIA

    async def read() -> AulaAlbumMedia:
        return await client.get_album_media(coordinator.data.profiles, album_id, index, MEDIA)

    found = await _aula(hass, runtime, read)
    unseen = _unseen(runtime, unread)
    own = _own_children(runtime)
    return {
        "album": album_answer(found.album, len(unseen.albums.get(album_id, frozenset[int]()))) if found.album else None,
        "media_count": found.total,
        "more": bool(found.media) and index + len(found.media) < found.total,
        "media": [_media(media, own, unseen.media) for media in found.media],
    }


async def media(hass: HomeAssistant, runtime: AulaRuntimeData, media_id: int, unread: bool) -> dict[str, Any]:
    """The picture or video `media_id` as Aula tells it alone, read now; as an album's, and whether
    it is unseen only with `unread`.

    Raises:
        NotFoundError: Aula has no such picture or video for the guardian, or has deleted it.
    """
    found = await _aula(hass, runtime, lambda: runtime.client.get_media(media_id))
    if found is None:
        raise NotFoundError("media_not_found", "No such picture or video", {"media_id": str(media_id)})
    return {"media": _media(found, _own_children(runtime), _unseen(runtime, unread).media)}


async def _album_media_ids(runtime: AulaRuntimeData, album_id: int) -> set[int]:
    """The ids of every picture and video of the album, read a page at a time."""
    client = runtime.client
    profiles = runtime.data_coordinator.data.profiles
    found = set[int]()
    index = 0
    while True:
        page = await client.get_album_media(profiles, album_id, index, MEDIA_IDS)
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
        return changed.answer(notifications_deleted=len(_went(expected, changed)))

    return finish


def _marked_read(runtime: AulaRuntimeData, expected: list[AulaNotification]) -> Callable[[Changed[list[AulaNotification]]], None]:
    """What reads the entry's notifications again, in the background, where a change deleting them
    deleted one: as Aula told it, or as `expected` tells it where Aula told nothing."""
    any_expected = bool(expected)

    def after(changed: Changed[list[AulaNotification]]) -> None:
        if any_expected if changed.value is None else changed.value:
            runtime.data_coordinator.async_read_soon(NOTIFICATIONS)

    return after


async def prepare_mark_album_seen(hass: HomeAssistant, runtime: AulaRuntimeData, album_id: int) -> Prepared[list[AulaNotification]]:
    """Tell Aula the guardian has seen every unseen picture and video of the album, as showing them
    in Aula does, once: the badges of those new and of those the guardian is tagged in are deleted;
    it answers how many went.

    The notifications are read anew first. A notification that the guardian is tagged in a picture
    names no album, so where there is one, the album's pictures are read to know whether it is
    one of them. Where there is nothing to mark, nothing is sent. The entry reads its notifications
    again after.
    """
    client = runtime.client
    notes = await fresh_notifications(hass, runtime)
    shown = sorted(await _unseen_of_album(hass, runtime, album_id, notes))
    send = (lambda: client.mark_media_shown(shown, notes)) if shown else None
    went = shown_media(notes, shown)
    baseline = Baseline[list[AulaNotification]]({"shown": shown}, lambda kept: album_seen(hass, runtime, kept["shown"]))
    return Prepared(album_seen(hass, runtime, shown), send, _marked(went), {"notifications_deleted": 0}, baseline=baseline, after=_marked_read(runtime, went))


async def _unseen_of_album(hass: HomeAssistant, runtime: AulaRuntimeData, album_id: int, notes: Sequence[AulaNotification]) -> set[int]:
    """The ids of the album's pictures and videos `notes` tell as unseen.

    A notification that the guardian is tagged in a picture names no album, so where there is
    one, the album's pictures are read to know whether it is one of them.
    """
    unseen = unread_pictures(notes)
    shown = set(unseen.albums.get(album_id, frozenset[int]()))
    loose = unseen.media.difference(*unseen.albums.values())
    if loose:
        shown |= loose & await _aula(hass, runtime, lambda: _album_media_ids(runtime, album_id))
    return shown


def album_seen(hass: HomeAssistant, runtime: AulaRuntimeData, shown: Iterable[int]) -> Check:
    """Whether Aula's notifications, read anew, have no badge that one of the pictures and videos
    `shown` is new or that the guardian is tagged in it."""

    async def check() -> bool:
        return not shown_media(await fresh_notifications(hass, runtime), shown)

    return check


async def _unlisted(hass: HomeAssistant, runtime: AulaRuntimeData, send: Callable[[], Awaitable[list[AulaNotification]]]) -> dict[str, Any]:
    """Send a change that only deletes notifications once, neither listed nor read back, as one
    lost does no harm: `notifications_deleted`, how many went, as Aula told it. The entry reads its
    notifications again after one went, or where Aula did not confirm it.

    Raises:
        AulaError: Aula could not be reached, did not confirm it, or no longer accepts the login.
    """
    try:
        went = await _aula(hass, runtime, send)
    except _Unconfirmed as err:
        if runtime.loaded:
            runtime.data_coordinator.async_read_soon(NOTIFICATIONS)
        text = err.placeholders["error"]
        raise AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text}) from None
    if went and runtime.loaded:
        runtime.data_coordinator.async_read_soon(NOTIFICATIONS)
    return {"notifications_deleted": len(went)}


async def mark_media_seen(hass: HomeAssistant, runtime: AulaRuntimeData, media_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has seen the picture or video `media_id`, as showing it in Aula does,
    once, as `_unlisted` sends it: the badges that it is new or that the guardian is tagged in it
    are deleted, found among the notifications last read. Where there are none, nothing is sent.

    Raises:
        AulaError: As `_unlisted` raises.
    """
    notes = _notifications(runtime)
    return await _unlisted(hass, runtime, lambda: runtime.client.mark_media_shown([media_id], notes))


async def mark_album_opened(hass: HomeAssistant, runtime: AulaRuntimeData, album_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has opened the album `album_id`, as opening it in Aula does, once, as
    `_unlisted` sends it: the notifications that it was shared or had pictures added are deleted,
    found among the notifications last read. Where there are none, nothing is sent.

    Raises:
        AulaError: As `_unlisted` raises.
    """
    notes = _notifications(runtime)
    return await _unlisted(hass, runtime, lambda: runtime.client.mark_album_opened(album_id, notes))


async def opening_hours(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, start: date, end: date) -> dict[str, Any]:
    """The days the child's institution is closed, by name, each to the day after its last, and its
    hours from `start` to the day before `end`.

    Raises:
        InvalidError: The period does not run forward, or is longer than MAX_HOURS_DAYS.
    """
    if not start < end <= start + timedelta(days=MAX_HOURS_DAYS):
        raise InvalidError("invalid_period", f"The period must run forward and be at most {MAX_HOURS_DAYS} days", {"days": str(MAX_HOURS_DAYS)})
    client = runtime.client
    last = end - timedelta(days=1)
    closed = await _aula(hass, runtime, lambda: client.get_closed_days([child]))
    days = await _aula(hass, runtime, lambda: client.get_opening_hours([child], start, last))
    code = child.institution_code
    hours = hours_by_day(days, code, start, last)
    return {
        "closed_days": [
            {"name": day.name, "start": day.start_date.isoformat(), "end": _day_after(day.end_date)}
            for day in closed
            if day.institution_code == code
        ],
        "days": [{"date": day.isoformat(), "institution": institution_on(code, day, hours, closed)} for day in hours],
    }


async def vacations(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile) -> dict[str, Any]:
    """The child's vacations, in order of their start: those registered, read anew, and the runs
    of days answered not coming to a vacation request, each to the day after its last."""
    found = await _aula(hass, runtime, lambda: runtime.client.get_vacations([child]))
    return {"vacations": vacations_of(replace(day_inputs(runtime, child), vacations=found))}


def check_vacation(start: date, end: date, today: date) -> None:
    """Check a vacation from `start` to the day before `end` as Aula's portal holds it, on `today`.

    Raises:
        RefusedError: It starts before today, ends before it starts, or ends more than a year
            after it starts (`vacation_period`, with its `reason`).
    """
    reason = None
    if start < today:
        reason = "start_past"
    elif end <= start:
        reason = "end_before_start"
    elif end - timedelta(days=1) > one_year_after(start):
        reason = "end_too_far"
    if reason is not None:
        raise RefusedError("vacation_period", f"Not sent: the vacation's days cannot be registered ({reason})", {"reason": reason})


async def prepare_add_vacation(
    hass: HomeAssistant, runtime: AulaRuntimeData, children: list[AulaChildProfile], start: date, end: date, comment: str
) -> Prepared[None]:
    """Register a vacation for the children, `start` to the day before `end`; the children's plans
    are read again after, in the background. It is refused where `check_vacation` refuses it
    (`RefusedError`)."""
    last = end - timedelta(days=1)
    refused = None
    try:
        check_vacation(start, end, institution_today())
    except RefusedError as err:
        refused = err
    return Prepared(
        vacation_added(hass, runtime, children, start, last),
        lambda: runtime.client.add_vacation(children, start, last, comment),
        _answering(),
        refused=refused,
        after=_plans_read(runtime, [child.id for child in children]),
    )


def vacation_added(hass: HomeAssistant, runtime: AulaRuntimeData, children: Sequence[AulaChildProfile], start: date, end: date) -> Check:
    """Whether each of the children has a vacation registered from `start` to `end`."""

    async def check() -> bool:
        found = await _aula(hass, runtime, lambda: runtime.client.get_vacations(list(children)))
        return all(
            any(vacation.child_id == child.id and (vacation.start_date, vacation.end_date) == (start, end) for vacation in found)
            for child in children
        )

    return check


async def prepare_delete_vacation(hass: HomeAssistant, runtime: AulaRuntimeData, vacation_id: int) -> Prepared[None]:
    """Delete a vacation of one of the entry's children whose device is enabled, a change of the
    children it is registered for, as read first, but those whose device is disabled in every
    entry; the children's plans are read again after, in the background. It is refused
    (`NotFoundError`) where none of the entry's children whose device is enabled has it."""
    children = runtime.data_coordinator.data.children
    found = await _aula(hass, runtime, lambda: runtime.client.get_vacations(children))
    asked = {child.id for child in enabled_children(hass, runtime)}
    shown = enabled_anywhere(hass)
    registered = [vacation for vacation in found if vacation.id == vacation_id and vacation.child_id in shown]
    check = vacation_deleted(hass, runtime, vacation_id)
    after = _plans_read(runtime, [child.id for child in children])
    if not any(vacation.child_id in asked for vacation in registered):
        missing = NotFoundError("vacation_not_found", "No child shown has a vacation with that id", {"vacation_id": str(vacation_id)})
        return Prepared(check, None, _answering(), refused=missing, after=after)
    days = {"start": min(vacation.start_date for vacation in registered).isoformat(), "end": max(vacation.end_date for vacation in registered).isoformat()}
    return Prepared(
        check,
        lambda: runtime.client.delete_vacation(vacation_id),
        _answering(),
        after=after,
        children=sorted({vacation.child_id for vacation in registered}),
        read=days,
    )


def vacation_deleted(hass: HomeAssistant, runtime: AulaRuntimeData, vacation_id: int) -> Check:
    """Whether none of the entry's children has the vacation `vacation_id` registered."""

    async def check() -> bool:
        children = runtime.data_coordinator.data.children
        found = await _aula(hass, runtime, lambda: runtime.client.get_vacations(children))
        return all(vacation.id != vacation_id for vacation in found)

    return check


def _weekdays(start: date, end: date) -> list[date]:
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    return [day for day in days if day.weekday() < 5]


async def vacation_requests(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile) -> dict[str, Any]:
    """The child's vacation requests among those the entry read last, each to the day after its
    last, with every weekday of its period and the answer Aula has for it now, None where it has
    none, whether its deadline has passed, and whether the guardian may answer it now: each day
    with why it cannot be answered and the times its answer is held to, from the institution's
    hours as they are held, those of the days ahead not held read once."""
    client = runtime.client
    found = [request for request in runtime.data_coordinator.data.vacation_requests if request.child_id == child.id]
    today = institution_today()
    custody = custody_of(child)
    opening = dict(day_inputs(runtime, child).hours)
    # A day gone by is not answered, whatever its hours.
    missing = [day for request in found for day in _weekdays(request.start_date, request.end_date) if day > today and day not in opening]
    if missing:
        first, last = min(missing), max(missing)
        read = await _aula(hass, runtime, lambda: client.get_opening_hours([child], first, last))
        opening |= hours_by_day(read, child.institution_code, first, last)
    requests = list[dict[str, Any]]()
    for request in found:
        response_id = request.response_id
        detail = await _aula(hass, runtime, lambda: client.get_vacation_request(response_id))
        answered = {} if detail is None else {day.day: day for day in detail.days}
        times = request.is_presence_times_required if detail is None else detail.is_presence_times_required
        days = list[dict[str, Any]]()
        for day in _weekdays(request.start_date, request.end_date):
            answer = answered.get(day)
            hours = opening.get(day)
            days.append({
                "date": day.isoformat(),
                "is_coming": None if answer is None else answer.is_coming,
                "entry": None if answer is None else _clock(answer.entry_time),
                "exit": None if answer is None else _clock(answer.exit_time),
                "locked": request_day_locked(day, today, hours, request.response_deadline),
                "bounds": request_bounds(hours),
            })
        requests.append({
            "id": response_id,
            "title": request.title,
            "start": request.start_date.isoformat(),
            "end": _day_after(request.end_date),
            "deadline": None if request.response_deadline is None else request.response_deadline.isoformat(),
            "deadline_passed": request.response_deadline is not None and request.response_deadline < today,
            "missing_answer": request.missing_answer,
            "can_answer": request.answerable(today) and custody,
            "note": request.note_to_guardian,
            "times_required": bool(times),
            "days": days,
        })
    return {"vacation_requests": requests}


async def prepare_answer_vacation_request(
    hass: HomeAssistant,
    runtime: AulaRuntimeData,
    child: AulaChildProfile,
    response_id: int,
    days: Sequence[AulaVacationDay],
    comment: str,
) -> Prepared[None]:
    """Answer the child's vacation request day by day; the request and the institution's hours of
    its period are read first. It is refused where the child has no such request
    (`NotFoundError`), or where `check_request_answer` refuses the answer (`RefusedError`)."""
    client = runtime.client
    detail = await _aula(hass, runtime, lambda: client.get_vacation_request(response_id))
    missing: FamilyActionError | None = None
    read: dict[str, Any] = {}
    if detail is None or detail.child_id != child.id:
        missing = NotFoundError("vacation_request_not_found", "The child has no vacation request with that id", {"vacation_request_id": str(response_id)})
    else:
        first, last = detail.start_date, detail.end_date
        read = {"start": first.isoformat(), "end": last.isoformat()}
        opening = await _aula(hass, runtime, lambda: client.get_opening_hours([child], first, last))
        try:
            check_request_answer(detail, days, hours_by_day(opening, child.institution_code, first, last), institution_today())
        except RefusedError as err:
            missing = err
    known = runtime.data_coordinator.data.vacation_requests
    title = next((request.title for request in known if request.response_id == response_id), None)

    return Prepared(
        vacation_request_answered(hass, runtime, child, response_id, days),
        lambda: client.answer_vacation_request(response_id, days, comment),
        _answering(),
        refused=missing,
        after=_reading(runtime, VACATION_REQUESTS, REQUEST_DAYS, NOTIFICATIONS),
        read=read,
        title=title,
    )


def _request_refusal(key: str, message: str, day: date, **more: str) -> RefusedError:
    return RefusedError(key, f"Not sent: {message} on {day.isoformat()}", {"date": day.isoformat(), **more})


def check_request_answer(
    detail: AulaVacationRequestDetail, days: Sequence[AulaVacationDay], hours: Mapping[date, AulaOpeningDay | None], today: date
) -> None:
    """Check an answer to a vacation request as Aula's portal holds it, on `today`, with the
    institution's `hours` of the request's period: no day it keeps from being answered is
    answered, every other weekday of the period is, and where the request asks for times, each day
    the child comes has both, the entry first, within the day's bounds, both included.

    Raises:
        RefusedError: The first problem, in that order, on the first day it is found.
    """
    deadline = detail.response_deadline
    answered = {day.day: day for day in days}
    for day in sorted(answered):
        if (locked := request_day_locked(day, today, hours.get(day), deadline)) is not None:
            raise _request_refusal("vacation_request_day_locked", "the day cannot be answered", day, reason=locked)
    for day in _weekdays(detail.start_date, detail.end_date):
        if day not in answered and request_day_locked(day, today, hours.get(day), deadline) is None:
            raise _request_refusal("vacation_request_day_unanswered", "the day is not answered", day)
    if not detail.is_presence_times_required:
        return
    coming = [answered[day] for day in sorted(answered) if answered[day].is_coming]
    for each in coming:
        if each.entry_time is None or each.exit_time is None:
            raise _request_refusal("vacation_request_times_missing", "the day needs its entry and exit times", each.day)
    for each in coming:
        if cast(time, each.entry_time) >= cast(time, each.exit_time):
            raise _request_refusal("plan_times_order", "entry is not before exit", each.day, first="entry", then="exit")
    for each in coming:
        bounds = request_bounds(hours.get(each.day))
        for field_name, at in (("entry", cast(time, each.entry_time)), ("exit", cast(time, each.exit_time))):
            if not bounds["earliest"] <= at.strftime("%H:%M") <= bounds["latest"]:
                raise _outside_hours(bounds, field_name, each.day)


def _outside_hours(bounds: Bounds, field_name: str, day: date) -> RefusedError:
    first, last = bounds["earliest"], bounds["latest"]
    return RefusedError(
        "plan_outside_hours",
        f"Not sent: {field_name} is outside the institution's hours on {day.isoformat()}, {first} to {last}",
        {"open": first, "close": last, "field": field_name, "date": day.isoformat()},
    )


def vacation_request_answered(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, response_id: int, days: Sequence[AulaVacationDay]
) -> Check:
    """Whether the child's vacation request's answer for each of `days` is as answering it with
    the day sends it; None where the request is gone, or is no longer the child's."""

    async def check() -> bool | None:
        detail = await _aula(hass, runtime, lambda: runtime.client.get_vacation_request(response_id))
        if detail is None or detail.child_id != child.id:
            return None
        return all(day.answered_in(detail) for day in days)

    return check


async def plans(
    runtime: AulaRuntimeData, child: AulaChildProfile, start: date, end: date, listed: Callable[[date], list[str]]
) -> dict[str, Any]:
    """The child's weekdays from `start` to the day before `end`, each with its plan, why it
    cannot be planned and the ids `listed` gives of the listed changes of its times that cover it,
    the ways it may go home, the times the guardian may set, whether they have custody of it, and
    who may fetch it; read where what is kept is older than a quarter of an hour.

    Raises:
        InvalidError: The period runs backward, or is longer than PLAN_DAYS.
        AulaError: Something of it has never been read, and could not be.
    """
    if not start < end <= start + timedelta(days=PLAN_DAYS):
        raise InvalidError("invalid_period", f"The period must run forward and be at most {PLAN_DAYS} days", {"days": str(PLAN_DAYS)})
    try:
        await runtime.plans.async_fresh(child, weeks_of(start, end))
    except UpdateFailed as err:
        raise update_error(err) from None
    return plans_answer(runtime, child, start, end, listed)


def _no_custody(children: Iterable[AulaChildProfile]) -> RefusedError | None:
    """Why a change to the children's coming and going is refused where Aula says the guardian has
    no custody of one of them, nor extended access to it; None where it is not."""
    if any(child.has_custody_or_extended_access is False for child in children):
        return RefusedError("no_custody", "Aula lets only a guardian with custody of the child change its coming and going or who may fetch it")
    return None


async def plan_overlap(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, day: date, repeat: AulaRepeatPattern, repeat_to: date | None
) -> dict[str, Any]:
    """The period of the child's plans saved before that a plan from `day`, repeating by `repeat`
    until `repeat_to` included, would overwrite, as Aula tells it, to the day after its last; None
    where it overlaps none, or does not repeat. It only reads."""
    if repeat is AulaRepeatPattern.NEVER:
        return {"overlap": None}
    client = runtime.client
    found = await _aula(hass, runtime, lambda: client.get_presence_plan_overlap(child, day, repeat, repeat_to))
    if found is None:
        return {"overlap": None}
    return {"overlap": {"start": found.start.isoformat(), "end": _day_after(found.end)}}


def _words(text: str | None) -> str:
    """A text by its words, one space between each; empty for none."""
    return " ".join((text or "").split())


def check_pickup_name(name: str) -> None:
    """Check a name to save as one who may fetch a child as Aula takes it, by its length once stripped.

    Raises:
        RefusedError: It is shorter than PICKUP_NAME_MIN_LENGTH or longer than PICKUP_NAME_MAX_LENGTH
            (`pickup_name_length`).
    """
    if not PICKUP_NAME_MIN_LENGTH <= len(name.strip()) <= PICKUP_NAME_MAX_LENGTH:
        raise RefusedError(
            "pickup_name_length",
            f"Not sent: a name to fetch the child is from {PICKUP_NAME_MIN_LENGTH} to {PICKUP_NAME_MAX_LENGTH} characters",
            {"min": str(PICKUP_NAME_MIN_LENGTH), "max": str(PICKUP_NAME_MAX_LENGTH)},
        )


def known_pickup(name: str, pickup: AulaPickupResponsibles) -> bool:
    """Whether `name` is, by its `name_key`, a person Aula relates to the child or a name saved to fetch it."""
    key = name_key(name)
    return any(name_key(other.name) == key for other in (*pickup.related_persons, *pickup.suggestions))


def picking_up(name: str, pickup: AulaPickupResponsibles) -> str | None:
    """Whom `name` names to fetch the child, by its `name_key`, as Aula's portal names them: a
    guardian as their name and relation, a name saved to fetch the child as saved; None where it
    names none, or not one alone."""
    key = name_key(name)
    found = [
        *(guardian_text(person.name, person.relation) for person in pickup.related_persons if name_key(person.name) == key),
        *(other.name for other in pickup.suggestions if name_key(other.name) == key),
    ]
    return found[0] if len(found) == 1 else None


def going_with(name: str, listed: Sequence[AulaGoHomeWithChild]) -> AulaGoHomeWithChild | None:
    """The child of `listed` that `name` names: by its name and group as Aula names it, else by
    its `name_key` where one child alone has it; None where it names none, or not one alone."""
    words = _words(name).casefold()
    exact = next((other for other in listed if _words(other.exit_with).casefold() == words), None)
    if exact is not None:
        return exact
    key = name_key(name)
    found = [other for other in listed if name_key(other.name) == key]
    return found[0] if len(found) == 1 else None


def _missing(field_name: str) -> RefusedError:
    return RefusedError("plan_field_missing", f"Not sent: the plan needs its {field_name}", {"field": field_name})


def _order(first: str, then: str, day: date) -> RefusedError:
    return RefusedError(
        "plan_times_order", f"Not sent: {first} is not before {then} on {day.isoformat()}", {"first": first, "then": then, "date": day.isoformat()}
    )


def _repeat_end(reason: str, end: date) -> RefusedError:
    return RefusedError("plan_repeat_end", f"Not sent: the repeat cannot end so ({reason})", {"reason": reason, "day": end.isoformat()})


def check_plan(
    change: AulaPresencePlanChange,
    scope: str | None,
    plan_before: AulaPresencePlan | None,
    configuration: AulaPresenceConfiguration,
    institution: InstitutionDay,
    pickup: AulaPickupResponsibles | None,
    go_home_with: Sequence[AulaGoHomeWithChild] | None,
    today: date,
) -> None:
    """Check a day's plan as Aula's portal holds it, on `today`, with the day's plan before it, the
    child's presence configuration and institution that day, who may fetch the child and whom it
    may go home with, where read: what the plan takes is there - the scope of a day of a series,
    the way home where one is offered, the exit, whom with and the times of each - the times are in
    order and within the day's general or specific hours, both included, a name to add is as long
    as Aula takes, and a repeat ends from the day to a year after `today`.

    Raises:
        RefusedError: The first problem, in that order.
    """
    day = change.day
    kind = change.activity_type
    fields = fields_of(configuration)
    if plan_before is not None and plan_before.repeats and scope is None:
        raise _missing("scope")
    if kind is None and configuration.activity_types():
        raise _missing("exit_type")
    leaves = kind not in (None, AulaPresenceActivityType.SELF_DECIDER)
    if fields["exit"] and leaves and change.exit_time is None:
        raise _missing("exit")
    named = _words(change.exit_with)
    if kind is AulaPresenceActivityType.PICKED_UP_BY:
        if not named:
            raise _missing("exit_with")
        if pickup is not None and not known_pickup(named, pickup):
            check_pickup_name(named)
    if kind is AulaPresenceActivityType.GO_HOME_WITH:
        if not named:
            raise _missing("exit_with")
        if go_home_with is not None and going_with(named, go_home_with) is None:
            raise RefusedError("plan_go_home_with_unknown", "Not sent: the child cannot go home with one not listed", {"name": named})
    times: list[tuple[str, time]] = []
    if kind is AulaPresenceActivityType.SELF_DECIDER:
        start, end = change.self_decider_start, change.self_decider_end
        if start is None:
            raise _missing("self_decider_start")
        if end is None:
            raise _missing("self_decider_end")
        if start >= end:
            raise _order("self_decider_start", "self_decider_end", day)
        times += [("self_decider_start", start), ("self_decider_end", end)]
    if fields["entry"]:
        if change.entry_time is None:
            raise _missing("entry")
        times.insert(0, ("entry", change.entry_time))
    if fields["exit"] and leaves and change.exit_time is not None:
        times.append(("exit", change.exit_time))
    for (first, at), (then, later) in zip(times, times[1:]):
        # The entry may be the start of a self-decider's interval, as Aula's portal takes it.
        if at > later or (at == later and (first, then) != ("entry", "self_decider_start")):
            raise _order(first, then, day)
    bounds = plan_bounds(institution)
    if bounds is not None:
        for field_name, at in times:
            if not bounds["earliest"] <= at.strftime("%H:%M") <= bounds["latest"]:
                raise _outside_hours(bounds, field_name, day)
    spare = change.spare_time_activity
    if fields["spare_time"] and spare is not None:
        if spare.start_time is None or spare.end_time is None:
            raise _missing("spare_time")
        if spare.start_time >= spare.end_time:
            raise _order("spare_time.start", "spare_time.end", day)
    if scope != "day" and change.repeat_pattern is not AulaRepeatPattern.NEVER and change.repeat_to is not None:
        if change.repeat_to < day:
            raise _repeat_end("before_day", day + timedelta(days=1))
        if change.repeat_to > (furthest := one_year_after(today)):
            raise _repeat_end("too_far", furthest + timedelta(days=1))


def build_plan_request(
    change: AulaPresencePlanChange, scope: str | None, plan_before: AulaPresencePlan | None, fields: Mapping[str, bool]
) -> AulaPresencePlanChange:
    """The plan Aula's portal would save of `change`: without the fields the institution does not
    offer, the times the way home does not take, nor whom with for a way home that names none; a
    single day of a series as not repeating, with the series' end."""
    kind = change.activity_type
    leaves = kind not in (None, AulaPresenceActivityType.SELF_DECIDER)
    alone = kind is AulaPresenceActivityType.SELF_DECIDER
    repeat, repeat_to = change.repeat_pattern, change.repeat_to
    if scope == "day":
        repeat = AulaRepeatPattern.NEVER
        repeat_to = plan_before.repeat_to if plan_before is not None and plan_before.repeats else None
    elif repeat is AulaRepeatPattern.NEVER:
        repeat_to = None
    return AulaPresencePlanChange(
        day=change.day,
        activity_type=kind,
        entry_time=change.entry_time if fields["entry"] else None,
        exit_time=change.exit_time if fields["exit"] and leaves else None,
        exit_with=(_words(change.exit_with) or None) if kind in (AulaPresenceActivityType.PICKED_UP_BY, AulaPresenceActivityType.GO_HOME_WITH) else None,
        self_decider_start=change.self_decider_start if alone else None,
        self_decider_end=change.self_decider_end if alone else None,
        comment=change.comment,
        spare_time_activity=change.spare_time_activity if fields["spare_time"] else None,
        repeat_pattern=repeat,
        repeat_to=repeat_to,
    )


async def prepare_save_plan(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, change: AulaPresencePlanChange, scope: str | None = None
) -> Prepared[None]:
    """Save the child's plan for a day, and from it on where it repeats, once, as Aula's portal
    saves it, built by `build_plan_request`; a single day of a series where `scope` is "day". Where
    the child is to be fetched by a name Aula knows none of for it, the name is saved first, under
    the same change, as Aula's portal does. The child's plans are read again after, in the
    background.

    The child's institution's hours and closed days, the child's vacations, its plan that day, for
    the plan it was part of, and who may fetch it or whom it may go home with are read first, as
    the library does not hold the day to them; the days of its vacation requests are those last
    read. It is refused where the guardian has no custody of the child, the day cannot be planned
    or holds a way home the API does not name, Aula tells nothing of how the child comes and goes,
    or `check_plan` refuses it (`RefusedError`). Where Aula tells nothing of how the child comes and
    goes, nothing reads it back.
    """
    client = runtime.client
    day = change.day
    opening = await _aula(hass, runtime, lambda: client.get_opening_hours([child], day, day))
    closed = await _aula(hass, runtime, lambda: client.get_closed_days([child]))
    vacations = await _aula(hass, runtime, lambda: client.get_vacations([child]))
    configurations = await _aula(hass, runtime, lambda: client.get_presence_configurations([child]))
    planned = await _aula(hass, runtime, lambda: client.get_presence_plans([child], day, day))
    pickup: AulaPickupResponsibles | None = None
    listed: list[AulaGoHomeWithChild] | None = None
    if change.activity_type is AulaPresenceActivityType.PICKED_UP_BY:
        found = await _aula(hass, runtime, lambda: client.get_pickup_responsibles([child]))
        pickup = next((each for each in found if each.child_id == child.id), AulaPickupResponsibles(child.id, [], []))
    elif change.activity_type is AulaPresenceActivityType.GO_HOME_WITH:
        listed = await _aula(hass, runtime, lambda: client.get_go_home_with(child))
    before = next((plan for plan in planned if plan.child_id == child.id and plan.day == day), None)
    read: dict[str, Any] = {"plan_id": None if before is None else before.id}
    code = child.institution_code
    hours = hours_by_day(opening, code, day, day)
    today = institution_today()
    requests = daily_inputs(runtime.data_coordinator.data, runtime.memory, child, today, False).requests
    inputs = DayInputs(child=child, today=today, hours=hours, closed=closed, vacations=vacations, requests=requests)
    locked = day_locked(inputs, day, before is not None and before.on_vacation)
    if locked is None and before is not None and not supported(before):
        locked = "unsupported"
    configuration = next((found for found in configurations if found.child_id == child.id), None)
    refused = _no_custody([child])
    if refused is None and locked is not None:
        refused = RefusedError(f"plan_day_{locked}", f"Not sent: {day.isoformat()} cannot be planned ({locked})", {"date": day.isoformat()})
    after = _plans_read(runtime, [child.id])
    if configuration is None:
        missing = RefusedError("invalid_request", "Not sent: Aula tells nothing of how the child comes and goes", {"reason": "no presence configuration"})
        return Prepared(_untold, None, _answering(), refused=refused or missing, after=after, read=read)
    if refused is None:
        try:
            check_plan(change, scope, before, configuration, institution_on(code, day, hours, closed), pickup, listed, today)
        except RefusedError as err:
            refused = err
    if listed is not None and (other := going_with(_words(change.exit_with), listed)) is not None:
        change = replace(change, exit_with=other.exit_with)
    if pickup is not None and (named := picking_up(_words(change.exit_with), pickup)) is not None:
        change = replace(change, exit_with=named)
    request = build_plan_request(change, scope, before, fields_of(configuration))
    name = request.exit_with
    new = pickup is not None and name is not None and not known_pickup(name, pickup)

    async def send() -> None:
        if new:
            await client.add_pickup_name([child], cast(str, name))
        await client.save_presence_plan(child, request)

    return Prepared(
        plan_saved(hass, runtime, child, request, configuration),
        send,
        _answering(),
        refused=refused,
        after=after,
        read=read,
    )


def plan_saved(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, change: AulaPresencePlanChange, configuration: AulaPresenceConfiguration
) -> Check:
    """Whether the child's plan for the change's day holds what the change sent, as the child's
    presence configuration lets it be sent."""

    async def check() -> bool:
        day = change.day
        found = await _aula(hass, runtime, lambda: runtime.client.get_presence_plans([child], day, day))
        plan = next((plan for plan in found if plan.child_id == child.id and plan.day == day), None)
        return plan is not None and change.saved_in(plan, configuration)

    return check


async def prepare_delete_plan_repeat(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, plan_id: int, day: date) -> Prepared[None]:
    """End the child's repeating plan `plan_id` the day before `day`, once, as Aula's portal's
    "remove this repetition" does; the child's plans that day are read first, for how the series
    repeats, and again after, in the background.

    It is refused where the guardian has no custody of the child (`RefusedError`).

    Raises:
        RefusedError: The day has passed, or the child's plan that day is not a repeating plan of the id.
    """
    plans = await _aula(hass, runtime, lambda: runtime.client.get_presence_plans([child], day, day))
    series = next((plan for plan in plans if plan.id == plan_id and plan.child_id == child.id), None)
    read: dict[str, Any] = {}
    if series is not None and series.repeat_pattern is not None:
        read = {"repeat": mapped(REPEAT_OF, series.repeat_pattern), "repeat_to": None if series.repeat_to is None else series.repeat_to.isoformat()}
    return Prepared(
        plan_repeat_deleted(hass, runtime, child, plan_id, day),
        lambda: runtime.client.delete_presence_plan_repeat(child, plan_id, day),
        _answering(),
        refused=_no_custody([child]),
        after=_plans_read(runtime, [child.id]),
        read=read,
    )


def plan_repeat_deleted(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, plan_id: int, day: date) -> Check:
    """Whether the child's repeating plan `plan_id` no longer holds on `day`."""

    async def check() -> bool:
        found = await _aula(hass, runtime, lambda: runtime.client.get_presence_plans([child], day, day))
        return not any(plan.id == plan_id and plan.child_id == child.id and plan.day == day for plan in found)

    return check


async def prepare_add_pickup(hass: HomeAssistant, runtime: AulaRuntimeData, children: Sequence[AulaChildProfile], name: str) -> Prepared[None]:
    """Save `name`, without the spaces around it, as one who may fetch the children, once; who may
    fetch them is read first, and again after, in the background. Where it is, by its `name_key`,
    a person Aula relates to each of the children or a name saved to fetch it already, nothing is
    sent, and it is done.

    It is refused where the guardian has no custody of one of the children, or `check_pickup_name`
    refuses the name (`RefusedError`).
    """
    name = _words(name)
    after = _plans_read(runtime, [child.id for child in children])
    refused = _no_custody(children)
    if refused is None:
        try:
            check_pickup_name(name)
        except RefusedError as err:
            refused = err
    send: Callable[[], Awaitable[None]] | None = lambda: runtime.client.add_pickup_name(list(children), name)
    if refused is None:
        found = await _aula(hass, runtime, lambda: runtime.client.get_pickup_responsibles(list(children)))
        if all(any(each.child_id == child.id and known_pickup(name, each) for each in found) for child in children):
            send = None
    return Prepared(pickup_added(hass, runtime, children, name), send, _answering(), refused=refused, after=after, title=name)


def pickup_added(hass: HomeAssistant, runtime: AulaRuntimeData, children: Sequence[AulaChildProfile], name: str) -> Check:
    """Whether `name`, by its `name_key`, may fetch each of the children: a person Aula relates to
    it, or a name saved to fetch it."""

    async def check() -> bool:
        found = await _aula(hass, runtime, lambda: runtime.client.get_pickup_responsibles(list(children)))
        return all(any(each.child_id == child.id and known_pickup(name, each) for each in found) for child in children)

    return check


async def prepare_delete_pickup(hass: HomeAssistant, runtime: AulaRuntimeData, pickup_id: int) -> Prepared[None]:
    """Delete the name `pickup_id` saved as one who may fetch one of the entry's children, once, a
    change of that child's, keeping the name; who may fetch it is read again after, in the
    background. The people Aula relates to a child are never deleted.

    It is refused where no name saved for a child of the entry whose device is enabled has the
    id (`NotFoundError`), or the guardian has no custody of its child (`RefusedError`).
    """
    store = runtime.plans
    client = runtime.client
    children = enabled_children(hass, runtime)
    shown = {child.id: child for child in children}
    check = pickup_deleted(hass, runtime, pickup_id)
    suggestion = store.suggestion(pickup_id)
    if suggestion is None or suggestion.child_id not in shown:
        found = await _aula(hass, runtime, lambda: client.get_pickup_responsibles(children))
        suggestion = next((other for each in found for other in each.suggestions if other.id == pickup_id), None)
    if suggestion is None:
        missing = NotFoundError("pickup_not_found", "No name saved to fetch the children has that id", {"pickup_id": str(pickup_id)})
        # Found deleted, the name no longer tells whose it was, so every child's is read again.
        everyone = _plans_read(runtime, [each.id for each in children])
        return Prepared(check, None, _answering(), refused=missing, after=everyone)
    child = shown[suggestion.child_id]
    return Prepared(
        check,
        lambda: client.delete_pickup_suggestion(pickup_id),
        _answering(),
        refused=_no_custody([child]),
        after=_plans_read(runtime, [child.id]),
        children=[child.id],
        read={"name": suggestion.name},
        title=suggestion.name,
    )


def pickup_deleted(hass: HomeAssistant, runtime: AulaRuntimeData, pickup_id: int) -> Check:
    """Whether the name `pickup_id` is no longer among the others who may fetch the entry's children."""

    async def check() -> bool:
        children = enabled_children(hass, runtime)
        found = await _aula(hass, runtime, lambda: runtime.client.get_pickup_responsibles(children))
        return all(other.id != pickup_id for each in found for other in each.suggestions)

    return check


async def go_home_with(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile) -> dict[str, Any]:
    """The children the child may go home with, as Aula's portal lists them to choose from, each
    with its main group; read now, and kept nowhere."""
    found = await _aula(hass, runtime, lambda: runtime.client.get_go_home_with(child))
    return {"children": [{"name": other.name, "group": other.main_group} for other in found]}


def names_change(address: str) -> bool:
    """Whether a word of `address`'s path or query, as it is written or in its camel-cased parts,
    tells of a change, by the words the library's probe never reads unasked."""
    split = urlsplit(address)
    # Aula's own API names its method in the query, so the query is read as the path is.
    path = f"{unquote(split.path)} {unquote_plus(split.query)}"
    whole = re.findall(r"[a-z]+", path.lower())
    parts = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", path).lower())
    spaced = f" {' '.join(parts)} "
    return any(word.startswith(CHANGING) for word in (*whole, *parts)) or any(
        f" {word} " in spaced or word.replace(" ", "") in whole for word in CHANGING_WORDS
    )


async def probe_widgets(hass: HomeAssistant, runtime: AulaRuntimeData, reads: list[str]) -> dict[str, Any]:
    """Follow once how each widget with a login of its own logs the guardian in, read what its service names and `reads`, and tell what was found; no value of a secret.

    Raises:
        InvalidError: An address of `reads` names a change, and nothing was read.
    """
    if changing := next((address for address in reads if names_change(address)), None):
        raise InvalidError("probe_read_changes", "A probe reads no address that names a change", {"address": changing})
    # The library follows each chain on a session of its own, closed after it: a service's cookies are not Aula's.
    report = await _aula(hass, runtime, lambda: runtime.client.probe_widgets(reads=reads))
    return report.as_dict()


REFRESHED = {
    "post": "news_read",
    "album": "gallery_read",
    "thread": "messages_read",
    "contact_group": "contacts",
    "notification": "unread",
}
"""What a user may have read again now, by the right that lets them."""


async def refresh(hass: HomeAssistant, runtime: AulaRuntimeData, kind: str) -> None:
    """Read `kind` again now, as a user asked; asked again within the cooldown, once at its end."""
    if kind == "post":
        await runtime.posts_coordinator.async_request_refresh()
    elif kind == "album":
        await runtime.albums_coordinator.async_request_refresh()
    elif kind == "contact_group":
        await runtime.contacts_coordinator.async_read_again()
    else:
        # The notifications are read in every round.
        await runtime.data_coordinator.async_request_read(MESSAGE_THREADS if kind == "thread" else NOTIFICATIONS)


def contact_groups(runtime: AulaRuntimeData) -> dict[str, Any]:
    """The groups the entry's children are in as last read, each once with the children in it, the
    one Aula's portal shows first marked default."""
    found = runtime.contacts_coordinator.data
    groups: dict[int, dict[str, Any]] = {}
    for child in runtime.data_coordinator.data.children:
        for group in found.get(child.id, []):
            item = groups.setdefault(group.id, {"id": group.id, "name": group.name, "default": False, "child_ids": []})
            item["child_ids"].append(child.id)
            item["default"] = item["default"] or group.default
    return {"contact_groups": list(groups.values())}


async def contacts(hass: HomeAssistant, runtime: AulaRuntimeData, contact_group_id: int, again: bool = False) -> dict[str, Any]:
    """The children of a group of the entry's children, by name, each with its guardians, what each
    is to the child and what they let Aula show of how to reach them, as Aula's portal lists a
    contact list first, the household's own marked `own`, with the `contact_group` they are of. It is kept
    in memory a week at the most, never on disk; with `again`, it is read anew.

    Raises:
        NotFoundError: None of the entry's children is in the group.
    """
    coordinator = runtime.contacts_coordinator
    if coordinator.read_at is None:
        await coordinator.async_refresh()
        if coordinator.read_at is None:
            text = error_text(coordinator.last_exception) if coordinator.last_exception is not None else ""
            raise AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text})
    group = next((group for group in contact_groups(runtime)["contact_groups"] if group["id"] == contact_group_id), None)
    if group is None:
        raise NotFoundError("contact_group_not_found", "None of the children is in that group", {"contact_group_id": str(contact_group_id)})
    found = await _aula(hass, runtime, lambda: coordinator.async_contacts(contact_group_id, again))
    own = {child.id for each in loaded_entries(hass) for child in each.runtime_data.data_coordinator.data.children}
    return {
        "contact_group": {"id": group["id"], "name": group["name"]},
        "children": [
            {
                "id": child.id,
                "own": child.id in own,
                "name": child.name,
                "first_name": child.first_name,
                "picture": child.picture_url,
                "guardians": [
                    {
                        "id": guardian.id,
                        "name": guardian.name,
                        "first_name": guardian.first_name,
                        "relation": guardian.relation,
                        "address": guardian.address,
                        "home_phone": guardian.home_phone,
                        "mobile_phone": guardian.mobile_phone,
                        "work_phone": guardian.work_phone,
                        "email": guardian.email,
                        "picture": guardian.picture_url,
                    }
                    for guardian in child.guardians
                ],
            }
            for child in found
        ],
    }


def unread_items(runtime: AulaRuntimeData) -> dict[str, Any]:
    """What is unread to the entry's guardian, by kind: each item of Aula's notifications by what
    its badge and alert share, with its event type and Aula's ids of what it is about; the threads
    by their own read mark, each by its id; and how many of each kind are unread."""
    data = runtime.data_coordinator.data
    found = {
        kind.value: [
            {"key": key, "event_type": item_event_type(notes[0]), **ids_answer(ids_of(notes))}
            for key, notes in unread(data.notifications, kind).items()
        ]
        for kind in AREAS
    }
    unread_ids = unread_threads(data.message_threads)
    found[Kind.MESSAGES.value] = [
        {"key": str(thread.id), "event_type": None, **ids_answer(NotifiedIds(thread_id=thread.id))}
        for thread in data.message_threads
        if thread.id in unread_ids
    ]
    return {"unread": found, "counts": unread_counts(data.notifications, data.message_threads)}


def ids_answer(ids: NotifiedIds) -> dict[str, Any]:
    """Aula's ids of what an item is about, each None, or empty, where none is named."""
    return {
        "child_id": ids.child_id,
        "event_id": ids.event_id,
        "vacation_request_id": ids.vacation_request_id,
        "post_id": ids.post_id,
        "thread_id": ids.thread_id,
        "album_id": ids.album_id,
        "media_ids": list(ids.media_ids),
        "common_file_id": ids.common_file_id,
        "document_id": ids.document_id,
    }


def all_day_dates(start: datetime, end: datetime) -> tuple[date, date]:
    """The local days an all-day event covers: the first, and the day after the last."""
    first = start.astimezone(INSTITUTION_ZONE).date()
    last = end.astimezone(INSTITUTION_ZONE)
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
    return {
        "max": detail.max_participants or None,
        "taken": detail.actual_participants,
        "max_answer": _room(detail, invitation),
        "adult_count": None if invitation is None else invitation.adults,
        "child_count": None if invitation is None else invitation.children,
    }


def _series(detail: AulaEventDetail) -> dict[str, Any] | None:
    """The occurrence of a repeating event read, by the day Aula's portal answers it by, and
    whether the whole series may be answered at once; None for an event that does not repeat."""
    if detail.occurrence is None:
        return None
    return {"occurrence": detail.occurrence.isoformat(), "can_answer_series": detail.can_answer_for_series}


def _books(invitation: AulaEventInvitation | None) -> bool:
    """Whether the guardian invited so may book a meeting's time: invited, and not as a child."""
    return invitation is not None and invitation.role != "child"


def _unbooked(detail: AulaEventDetail, invitation: AulaEventInvitation | None, child_id: int) -> bool:
    """Whether the event is a meeting, not deleted, in which the guardian books a time for the
    child invited and none is booked for it, whether its deadline has passed or not."""
    return detail.has_time_slots and not detail.deleted and _books(invitation) and detail.booking_for(child_id) is None


def _meeting(detail: AulaEventDetail, invitation: AulaEventInvitation | None, child: AulaChildProfile | None) -> dict[str, Any] | None:
    """A meeting's times, each as it concerns `child`, and whether the guardian may book one for
    it; None for an event that is no meeting."""
    if not detail.has_time_slots:
        return None
    can_book = child is not None and _books(invitation) and _open(detail) and detail.invitation_of([child.id]) is not None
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
                "bookable": can_book and child is not None and each.free > 0 and not each.blocked and child.id not in each.booked_for,
            }
            for slot in detail.time_slots
            for each in slot.times
        ],
    }


UNNAMED_ROLES = frozenset({"guardian", "child", "daycare", "early-student", "middle-late-student"})
"""Aula's roles of the creators whose names Aula's portal does not show: guardians and children."""


def event_details(detail: AulaEventDetail, children: Sequence[AulaChildProfile], own: list[int], child: AulaChildProfile | None) -> dict[str, Any]:
    """What the event tells, as it concerns the guardian's institution profiles `own`, the
    `children` it invites, each with the time booked for it, and `child` where one is asked.

    Of those invited, only how many there are and how many answered are told, not who; a child
    is invited where Aula lists it among those invited, and none is taken to be otherwise. The
    guardian may answer an invitation to an event that is no meeting while its deadline has not
    passed, and book a meeting's time for `child` where both are invited, the guardian not as a
    child; a child invited needs booking while the guardian may still book a time for it and none
    is booked. It is overdue where Aula says its deadline has passed while the guardian is still
    asked: an invitation not answered, or a meeting a child invited has no time booked in that
    the guardian books. The creator is not named where Aula's portal does not name it.
    """
    first, after = all_day_dates(detail.start_datetime, detail.end_datetime) if detail.all_day else (detail.start_datetime, detail.end_datetime)
    invitation = detail.invitation_of(own)
    answer = mapped(EVENT_ANSWER, invitation.response) if invitation else None
    can_answer = invitation is not None and not detail.has_time_slots and _open(detail)
    invited = [each for each in children if detail.invitation_of([each.id]) is not None]
    unbooked = [each.id for each in invited if _unbooked(detail, invitation, each.id)]
    asked = answer == "waiting" and not detail.has_time_slots or bool(unbooked)
    return {
        "id": detail.id,
        "title": detail.title,
        "type": mapped(CALENDAR_EVENT_TYPE, detail.type),
        "all_day": detail.all_day,
        "start": first.isoformat(),
        "end": after.isoformat(),
        "description": detail.description_html,
        "location": detail.location,
        "institution_name": detail.institution_name,
        "creator": {"name": detail.creator_name, "role": detail.creator_role} if detail.creator_name and detail.creator_role not in UNNAMED_ROLES else None,
        "co_organizers": detail.co_organizer_names,
        "invited_groups": detail.invited_group_names,
        "invited_count": len(detail.invitations),
        "answered_count": sum(1 for invitation in detail.invitations if isinstance(invitation.response, AulaEventResponse) and invitation.response is not AulaEventResponse.WAITING),
        "response_required": detail.response_required,
        "deadline": detail.response_deadline.isoformat() if detail.response_deadline else None,
        "deadline_passed": detail.deadline_exceeded,
        "overdue": detail.deadline_exceeded and not detail.deleted and asked,
        "answer": answer,
        "answered_at": invitation.answered_at.isoformat() if invitation and invitation.answered_at else None,
        "answered": answer in ("accepted", "declined"),
        "can_answer": can_answer,
        "awaits_answer": can_answer and answer == "waiting",
        "answer_options": list(EVENT_ANSWERS),
        "participants": _participants(detail, invitation),
        "series": _series(detail),
        "meeting": _meeting(detail, invitation, child),
        "booked": None if child is None else _booked(detail, child.id),
        "children": [
            {"child_id": each.id, "booked": _booked(detail, each.id), "needs_booking": each.id in unbooked and not detail.deadline_exceeded}
            for each in invited
        ],
        "attachment_count": detail.attachment_count,
        "private": detail.private,
        "deleted": detail.deleted,
    }


def _guardian(runtime: AulaRuntimeData) -> list[int]:
    """The institution profile ids of the entry's guardian."""
    data = runtime.data_coordinator.data
    return [institution.id for profile in data.profiles for institution in profile.institution_profiles]


async def _read_event(hass: HomeAssistant, runtime: AulaRuntimeData, event_id: int, occurrence: date | None) -> AulaEventDetail:
    """The event `event_id` as Aula tells it alone, read now, of the occurrence on `occurrence`.

    Raises:
        NotFoundError: Aula has no such event.
    """
    detail = await _aula(hass, runtime, lambda: runtime.client.get_event(event_id, occurrence))
    if detail is None:
        raise NotFoundError("event_not_found", "No such event", {"event_id": str(event_id)})
    return detail


async def event(
    hass: HomeAssistant, runtime: AulaRuntimeData, event_id: int, child: AulaChildProfile | None, occurrence: date | None = None
) -> dict[str, Any]:
    """What Aula tells of the event `event_id` alone, of the occurrence on `occurrence` where it
    repeats, read now, as it concerns the guardian, the entry's children it invites whose device is
    enabled, and `child` where one is asked.

    Raises:
        NotFoundError: Aula has no such event.
    """
    detail = await _read_event(hass, runtime, event_id, occurrence)
    return event_details(detail, enabled_children(hass, runtime), _guardian(runtime), child)


def _event_read(runtime: AulaRuntimeData, event_id: int) -> Callable[[Changed[Any]], None]:
    """What forgets the event `event_id` kept for the unread items, so that it is read anew, and reads
    the calendar's events and the notifications again, in the background."""

    def after(_: Changed[Any]) -> None:
        for key in [key for key in runtime.unread_events if key[0] == event_id]:
            del runtime.unread_events[key]
        runtime.calendar_coordinator.async_read_events_soon()
        runtime.data_coordinator.async_read_soon(NOTIFICATIONS)

    return after


async def prepare_answer_event(
    hass: HomeAssistant,
    runtime: AulaRuntimeData,
    event_id: int,
    answer: str,
    occurrence: date | None,
    adults: int | None,
    children: int | None,
) -> Prepared[None]:
    """Answer the guardian's invitation to the event `event_id`, once, as Aula's portal does: for
    the occurrence on `occurrence` of a repeating event, or for the whole event, with how many
    adults and children come where it asks. The event is read first; it is refused where Aula has
    no such event (`NotFoundError`), or where `check_event_answer` refuses the answer
    (`RefusedError`).

    Raises:
        RefusedError: The event cannot be answered so by another of Aula's rules
            (`event_not_answerable`); nothing was sent.
    """
    refused: FamilyActionError | None = None
    try:
        detail = await _read_event(hass, runtime, event_id, occurrence)
        check_event_answer(detail, detail.invitation_of(_guardian(runtime)), answer, occurrence, adults, children)
    except (NotFoundError, RefusedError) as err:
        refused = err
    return Prepared(
        event_answered(hass, runtime, event_id, answer, occurrence, adults, children),
        lambda: runtime.client.answer_event(event_id, answer, occurrence, adults, children),
        _answering(),
        refused=refused,
        after=_event_read(runtime, event_id),
        refusal="event_not_answerable",
    )


def check_event_answer(
    detail: AulaEventDetail, invitation: AulaEventInvitation | None, answer: str, occurrence: date | None, adults: int | None, children: int | None
) -> None:
    """Check an answer to an event the guardian is invited to, no meeting, as Aula's portal holds
    it: a repeating event Aula does not let be answered whole is answered for an occurrence, and
    where the event asks how many come, at least one comes to an acceptance, and no more than
    there is room for with the guardian's own earlier acceptance. Any other event is left to the
    library's rules.

    Raises:
        RefusedError: The first problem, in that order.
    """
    if detail.has_time_slots or invitation is None:
        return
    if occurrence is None and detail.repeating and not detail.can_answer_for_series:
        raise RefusedError("event_answer_scope_missing", "Not sent: the series cannot be answered at once; answer an occurrence", {})
    if not detail.asks_participants or answer != "accepted":
        return
    coming = (adults or 0) + (children or 0)
    if coming == 0:
        raise RefusedError("event_participants_none", "Not sent: at least one comes to an acceptance", {})
    room = _room(detail, invitation)
    if room is not None and coming > room:
        raise RefusedError("event_participants_too_many", f"Not sent: there is room for {room}", {"room": str(room)})


def _room(detail: AulaEventDetail, invitation: AulaEventInvitation | None) -> int | None:
    """How many the guardian may answer come, their own earlier acceptance counted as room; None where there is no limit."""
    most = detail.max_participants or None
    if most is None:
        return None
    earlier = 0
    if invitation is not None and invitation.response is AulaEventResponse.ACCEPTED:
        earlier = (invitation.adults or 0) + (invitation.children or 0)
    return max(min(most, most - (detail.actual_participants or 0) + earlier), 0)


def event_answered(
    hass: HomeAssistant,
    runtime: AulaRuntimeData,
    event_id: int,
    answer: str,
    occurrence: date | None,
    adults: int | None,
    children: int | None,
) -> Check:
    """Whether the guardian's answer to the event, of the occurrence on `occurrence` where
    given, is `answer`, with as many adults and children as given."""

    async def check() -> bool:
        invitation = (await _read_event(hass, runtime, event_id, occurrence)).invitation_of(_guardian(runtime))
        return (
            invitation is not None
            and invitation.response == answer
            and (adults is None or invitation.adults == adults)
            and (children is None or invitation.children == children)
        )

    return check


def meeting_booked(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, event_id: int, slot_id: int, index: int) -> Check:
    """Whether the child's time booked in the meeting is the time `index` of the slot `slot_id`."""

    async def check() -> bool:
        booked = (await _read_event(hass, runtime, event_id, None)).booked_time(child.id)
        return booked is not None and (booked[0].id, booked[1].index) == (slot_id, index)

    return check


def meeting_declined(hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, event_id: int) -> Check:
    """Whether no time is booked for the child in the meeting."""

    async def check() -> bool:
        return (await _read_event(hass, runtime, event_id, None)).booked_time(child.id) is None

    return check


async def prepare_book_meeting_time(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, event_id: int, slot_id: int, index: int
) -> Prepared[None]:
    """Book the time `index` of the slot `slot_id` of the meeting `event_id` for the child, once.

    Raises:
        RefusedError: The time cannot be booked for the child, as Aula's portal holds it.
        SlotTakenError: The time is taken.
    """
    return Prepared(
        meeting_booked(hass, runtime, child, event_id, slot_id, index),
        lambda: runtime.client.book_meeting_time(event_id, child, slot_id, index),
        _answering(),
        after=_event_read(runtime, event_id),
    )


async def prepare_move_meeting_time(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, event_id: int, slot_id: int, index: int
) -> Prepared[None]:
    """Move the child's time booked in the meeting `event_id` to the time `index` of the slot
    `slot_id`, once.

    Raises:
        RefusedError: The child has no time booked, or the time cannot be booked, as Aula's portal holds it.
        SlotTakenError: The time is taken.
    """
    return Prepared(
        meeting_booked(hass, runtime, child, event_id, slot_id, index),
        lambda: runtime.client.move_meeting_time(event_id, child, slot_id, index),
        _answering(),
        after=_event_read(runtime, event_id),
    )


async def prepare_decline_meeting(
    hass: HomeAssistant, runtime: AulaRuntimeData, child: AulaChildProfile, event_id: int, slot_id: int | None, index: int | None
) -> Prepared[None]:
    """Decline the meeting `event_id` for the child, by the time booked for it, once, as Aula's
    portal's "decline the meeting for my child" does: for every guardian of the child, after which
    no time can be booked. Where `slot_id` or `index` is given, the meeting is read first, and it is
    refused where Aula has no such event (`NotFoundError`), or they do not name the time booked
    (`RefusedError`).
    """
    check = meeting_declined(hass, runtime, child, event_id)
    finish = _answering()
    after = _event_read(runtime, event_id)
    if slot_id is not None or index is not None:
        try:
            detail = await _read_event(hass, runtime, event_id, None)
        except NotFoundError as err:
            return Prepared(check, None, finish, refused=err, after=after)
        booked = detail.booked_time(child.id)
        named = booked is not None and slot_id in (None, booked[0].id) and index in (None, booked[1].index)
        if not named:
            other = RefusedError("meeting_time_not_booked", "Not sent: the time named is not the one booked for the child")
            return Prepared(check, None, finish, refused=other, after=after)
    return Prepared(check, lambda: runtime.client.decline_meeting(event_id, child), finish, after=after)
