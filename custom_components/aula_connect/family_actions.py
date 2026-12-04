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

from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
from typing import Any, cast

from aula_connect.api.aula_errors import (
    AulaCredentialError,
    NoSickReportRouteError,
    SickReportFinalError,
    TimeSlotTakenError,
)
from aula_connect.tabulex import TabulexError
from aula_connect.api.models.aula_notification_models import NotificationModule, opened_album, shown_media
from aula_connect.api.models.module import (
    AulaAlbum,
    AulaAlbumMedia,
    AulaChildProfile,
    AulaEventDetail,
    AulaEventInvitation,
    AulaMedia,
    AulaPost,
    AulaMessageThread,
    AulaNotification,
    AulaThreadRecipient,
    AulaPresenceActivityType,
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

from .aula_data import AulaConfigEntry
from .aula_data_coordinator import DAILY_OVERVIEWS, MESSAGE_THREADS, NOTIFICATIONS, VACATION_REQUESTS, pending_vacation_requests
from .const import DOMAIN
from .devices import disabled_children
from .family import previous_school_day, school_year_start
from .presence_plans import PLAN_DAYS, day_locked, fields_of, hours_of, weeks_of
from .redact import error_text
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


class AulaError(FamilyActionError):
    """Aula refused, or could not be reached; a write may or may not have been done."""


class SlotTakenError(FamilyActionError):
    """The meeting time chosen is taken, as read or as Aula answered; it was not booked."""


class NotDoneError(FamilyActionError):
    """Aula answered a change with an error, and where its result would be shows it was not done."""


class UnknownError(FamilyActionError):
    """Aula answered a change with an error, and whether it was done could not be read."""


DONE, NOT_DONE, UNKNOWN = "done", "not_done", "unknown"
"""What reading back after a change finds: done, not done, or not known."""

AFTER_ERROR = {"after_error": True}
"""What a change's answer adds where Aula answered with an error, and the change was found done."""

type Check = Callable[[], Awaitable[bool | None]]
"""Whether a change is found done where its result would be; None where that cannot be told."""

_UNCONFIRMED = frozenset({"write_failed", "sick_report_unconfirmed"})
"""The errors of a write Aula or Tabulex may have done."""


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


async def _aula[T](hass: HomeAssistant, entry: AulaConfigEntry, call: Callable[[], Awaitable[T]], write: bool) -> T:
    """What `call` gives, its errors told as the actions tell them.

    Raises:
        InvalidError: The library refused it before sending anything.
        NotSupportedError: Aula offers no way to report the child sick, or its report cannot be
            taken back.
        SlotTakenError: The meeting time chosen is taken, as read or as Aula answered.
        AulaError: Aula or Tabulex refused it or could not be reached; a login is asked for
            where Aula refused it.
    """
    try:
        return await call()
    except SickReportFinalError as err:
        raise NotSupportedError("sick_report_final", f"The child is reported sick through {err.route}, which takes no report back") from None
    except TabulexError as err:
        # What Tabulex answered is for the log: a user knows the report only as Aula's.
        text = error_text(err)
        _LOGGER.warning("A sick report through IST's Tabulex failed: %s", text)
        if write:
            raise AulaError("sick_report_unconfirmed", f"Tabulex did not confirm it, and may or may not have done it: {text}") from None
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
        if write:
            raise AulaError("write_failed", f"Aula did not confirm it, and may or may not have done it: {text}", {"error": text}) from None
        raise AulaError("cannot_connect", f"Aula could not be read: {text}", {"error": text}) from None


async def read_back(check: Check) -> str:
    """What `check` finds of a change: DONE, NOT_DONE, or UNKNOWN where it cannot be read."""
    try:
        found = await check()
    except Exception as err:
        _LOGGER.warning("Whether a change was done in Aula could not be read: %s", error_text(err))
        return UNKNOWN
    return UNKNOWN if found is None else DONE if found else NOT_DONE


async def read_back_from(make: Callable[[], Awaitable[Check]]) -> str:
    """What the check `make` gives finds of a change, as `read_back` tells it; UNKNOWN where Aula
    cannot be read to make it.

    Raises:
        FamilyActionError: `make` raises it, but for an error of Aula's.
    """
    try:
        check = await make()
    except AulaError as err:
        _LOGGER.warning("Whether a change was done in Aula could not be read: %s", err)
        return UNKNOWN
    return await read_back(check)


async def _change[T](hass: HomeAssistant, entry: AulaConfigEntry, call: Callable[[], Awaitable[T]], check: Check) -> tuple[T | None, bool]:
    """Send a change once: what `call` gives, and False; None and True where Aula answered it
    with an error and `check` finds it done.

    Raises:
        NotDoneError: Aula answered with an error, and `check` finds it not done.
        UnknownError: Aula answered with an error, and `check` cannot tell.
        FamilyActionError: As `_aula` raises, but for an error of Aula's after sending.
    """
    try:
        return await _aula(hass, entry, call, write=True), False
    except AulaError as err:
        if err.translation_key not in _UNCONFIRMED:
            raise
        _LOGGER.warning("Aula answered a change with an error; reading back whether it was done: %s", err)
    found = await read_back(check)
    if found == NOT_DONE:
        raise NotDoneError("not_done", "Aula answered with an error, and it was not done")
    if found == UNKNOWN:
        raise UnknownError("unknown", "Aula is not answering now, so whether it was done cannot be seen")
    return None, True


def _after(after_error: bool) -> dict[str, Any]:
    """What a change's answer adds where Aula answered it with an error and it was found done."""
    return dict(AFTER_ERROR) if after_error else {}


async def fresh_notifications(hass: HomeAssistant, entry: AulaConfigEntry) -> list[AulaNotification]:
    """Aula's notifications to the entry's guardian, read now."""
    coordinator = entry.runtime_data.data_coordinator
    children = coordinator.data.children if coordinator.data else []
    return await _aula(hass, entry, lambda: entry.runtime_data.client.get_notifications(children), write=False)


def _clock(value: time | None) -> str | None:
    return None if value is None else value.strftime("%H:%M")


def today(entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The child's presence today, whether it is sick and since when, and its vacation requests to answer."""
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
            "planned_in": _clock(overview.check_in_time_expected),
            "planned_out": _clock(overview.check_out_time_expected),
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


def sick_done(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, sick: bool, routes: list[AulaSickReportRoute] | None = None
) -> Check:
    """Whether the child is told as reported sick today where it is to be `sick`, or as not; the
    way it is reported along is added to `routes`, where given."""

    async def check() -> bool | None:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.check_sick_report(child), write=False)
        if routes is not None:
            routes.append(found.route)
        return None if found.sick_today is None else found.sick_today is sick

    return check


async def report_sick(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """Report the child sick today, the way Aula offers; the way it was reported."""
    runtime = entry.runtime_data
    routes: list[AulaSickReportRoute] = []
    route, after_error = await _change(hass, entry, lambda: runtime.client.report_sick(child), sick_done(hass, entry, child, True, routes))
    runtime.memory.note_sick(child.id, dt_util.now().date())
    runtime.data_coordinator.async_read_soon(DAILY_OVERVIEWS)
    return {"route": (route or routes[0]).value, **_after(after_error)}


async def check_sick_report(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """What reporting the child sick would do, found without sending anything."""
    check = await _aula(hass, entry, lambda: entry.runtime_data.client.check_sick_report(child), write=False)
    return {
        "route": check.route.value,
        "child_found": check.found,
        "same_institution": check.same_institution,
        "sick_today": check.sick_today,
        "would_send": check.request,
    }


async def undo_sick(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """Take back today's report that the child is sick; the way it was taken back."""
    runtime = entry.runtime_data
    _, after_error = await _change(hass, entry, lambda: runtime.client.undo_sick(child), sick_done(hass, entry, child, False))
    runtime.memory.forget_sick(child.id, dt_util.now().date())
    runtime.data_coordinator.async_read_soon(DAILY_OVERVIEWS)
    return {"route": AulaSickReportRoute.AULA.value, **_after(after_error)}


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
    return await _aula(hass, entry, lambda: entry.runtime_data.client.threads_about(child, wanted), write=False)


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


def replied(hass: HomeAssistant, entry: AulaConfigEntry, thread: AulaMessageThread, text: str) -> Check:
    """Whether the newest message of the guardian's in the thread holds `text`, as plain text."""

    async def check() -> bool | None:
        messages = await _aula(hass, entry, lambda: entry.runtime_data.client.get_messages(thread), write=False)
        guardian, _ = _own(entry)
        own = [message for message in messages if message.sender is not None and message.sender.institution_profile_id in guardian]
        newest = max(own, key=lambda message: _aware(message.send_datetime), default=None)
        return newest is not None and newest.text is not None and _plain(newest.text.html) == " ".join(text.split())

    return check


async def _thread_about(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, thread_id: int) -> AulaMessageThread:
    """The thread `thread_id` about the child that can be replied in.

    Raises:
        NotFoundError: There is no such thread about the child.
    """
    found = await _about(hass, entry, child, [thread_id])
    thread = next((thread for thread in found if thread.id == thread_id and _can_reply(thread)), None)
    if thread is None:
        raise NotFoundError("thread_not_found", "No thread about the child can be replied in with that id", {"thread_id": str(thread_id)})
    return thread


async def reply_check(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, thread_id: int, text: str) -> Check:
    """Whether a reply of `text` in the thread about the child is found there.

    Raises:
        NotFoundError: There is no such thread about the child.
    """
    return replied(hass, entry, await _thread_about(hass, entry, child, thread_id), text)


async def reply(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, thread_id: int, text: str) -> dict[str, Any]:
    """Reply in a thread about the child, and remember it as the child's.

    Raises:
        NotFoundError: The thread is not one about the child that can be replied in.
    """
    runtime = entry.runtime_data
    thread = await _thread_about(hass, entry, child, thread_id)
    sent, after_error = await _change(hass, entry, lambda: runtime.client.reply(thread_id, text), replied(hass, entry, thread, text))
    runtime.memory.note_wrote(child.id, thread_id, dt_util.now())
    await _read_after_reply(entry, thread, sent)
    return _after(after_error)


async def _read_after_reply(entry: AulaConfigEntry, thread: AulaMessageThread, sent: str | None) -> bool:
    """Mark a thread just replied in read to the reply, and delete Aula's notifications of its
    messages, as writing in it in Aula's portal leaves nothing in it unread; whether it was marked.

    The reply has gone: nothing here fails it, so that it is never sent again. The threads and the
    notifications are read again after, in the background.
    """
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    if thread.sensitive:
        coordinator.async_read_soon(MESSAGE_THREADS)
        return False
    try:
        if sent is not None:
            await client.mark_read_to(thread.id, sent)
        notes = about_thread(await client.get_notifications(coordinator.data.children), thread.id)
        if notes:
            await client.delete_notifications(list(notes))
    except Exception as err:
        _LOGGER.warning("A reply was sent, but its thread could not be marked read: %s", error_text(err))
        return False
    finally:
        coordinator.async_read_soon(NOTIFICATIONS, MESSAGE_THREADS)
    return sent is not None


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
    read = await _aula(hass, entry, lambda: entry.runtime_data.client.get_message_thread_page(page), write=False)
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
    read = await _aula(hass, entry, lambda: entry.runtime_data.client.get_message_thread_page(page), write=False)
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
        further = (await _aula(hass, entry, lambda: entry.runtime_data.client.find_threads([thread_id]), write=False)).get(thread_id)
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
    messages = await _aula(hass, entry, lambda: client.get_messages(thread), write=False)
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


async def reply_all(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, text: str, page: int | None = None) -> dict[str, Any]:
    """Reply to everyone in a thread, once, found further back than the newest page of threads
    too, and mark the thread read to the reply; whether it was marked. `page` is the page of
    threads it was listed on, where known.

    Raises:
        NotFoundError: Aula's list has no such thread, or it cannot be replied in.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    runtime = entry.runtime_data
    thread = await _repliable(hass, entry, thread_id, page)
    sent, after_error = await _change(hass, entry, lambda: runtime.client.reply(thread_id, text), replied(hass, entry, thread, text))
    return {"read": await _read_after_reply(entry, thread, sent), **_after(after_error)}


async def _repliable(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None) -> AulaMessageThread:
    """The thread `thread_id`, found as `_found_thread` finds it, where it can be replied in.

    Raises:
        NotFoundError: Aula's list has no such thread, or it cannot be replied in.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    thread = await _found_thread(hass, entry, thread_id, page)
    if not _can_reply(thread):
        raise NotFoundError("thread_not_found", "The thread cannot be replied in", {"thread_id": str(thread_id)})
    return thread


async def reply_all_check(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, text: str, page: int | None = None) -> Check:
    """Whether a reply of `text` to everyone in the thread is found there.

    Raises:
        NotFoundError: Aula's list has no such thread, or it cannot be replied in.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    return replied(hass, entry, await _repliable(hass, entry, thread_id, page), text)


async def mark_thread_read(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None = None) -> dict[str, Any]:
    """Tell Aula the guardian has read the thread to its newest message, as opening it in Aula
    does, once, found further back than the newest page of threads too; whether there was a
    message to read. The threads are read again after, in the background. `page` is the page of
    threads it was listed on, where known.

    Raises:
        NotFoundError: Aula's list has no such thread.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    runtime = entry.runtime_data
    thread = await _found_thread(hass, entry, thread_id, page)
    marked, after_error = await _change(
        hass, entry, lambda: runtime.client.mark_thread_read(thread), thread_marked(hass, entry, thread_id, page, True)
    )
    runtime.data_coordinator.async_read_soon(MESSAGE_THREADS)
    return {"marked": marked is not None or after_error, **_after(after_error)}


def thread_marked(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None, read: bool) -> Check:
    """Whether the thread `thread_id`, read anew as `_found_thread` reads it from further back,
    is read by its own read mark where it is to be `read`, or unread; None where it is not found."""

    async def check() -> bool | None:
        found = None if page is None else await _near(hass, entry, thread_id, page)
        if found is None:
            found = (await _aula(hass, entry, lambda: entry.runtime_data.client.find_threads([thread_id]), write=False)).get(thread_id)
        return None if found is None else found.read is read

    return check


async def mark_thread_unread(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, page: int | None = None) -> dict[str, Any]:
    """Tell Aula the guardian has not read the thread, as "Markér som ulæst" in Aula does, once,
    found further back than the newest page of threads too; whether it was sent, which it is not
    where Aula told no subscription to the thread. The threads and the notifications, to which
    Aula adds one of the thread, are read again after, in the background. `page` is the page of
    threads it was listed on, where known.

    Raises:
        NotFoundError: Aula's list has no such thread.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    runtime = entry.runtime_data
    thread = await _found_thread(hass, entry, thread_id, page)
    marked, after_error = await _change(
        hass, entry, lambda: runtime.client.mark_thread_unread(thread), thread_marked(hass, entry, thread_id, page, False)
    )
    runtime.data_coordinator.async_read_soon(MESSAGE_THREADS, NOTIFICATIONS)
    return {"marked": bool(marked) or after_error, **_after(after_error)}


async def clear_notifications(hass: HomeAssistant, entry: AulaConfigEntry, modules: Sequence[NotificationModule], check: Check) -> bool:
    """Tell Aula once to clear the guardian's badge notifications of `modules`, parts of Aula, as
    its "Ryd notifikationer fra" does; the entry reads its notifications again after. Whether Aula
    answered with an error and `check` found them cleared."""
    _, after_error = await _change(hass, entry, lambda: entry.runtime_data.client.clear_notifications(modules), check)
    entry.runtime_data.data_coordinator.async_read_soon(NOTIFICATIONS)
    return after_error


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
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_post(post_id), write=False)
    if found is None:
        raise NotFoundError("post_not_found", "No such post", {"post_id": str(post_id)})
    return {"post": _post(found, _unread_posts(entry, unread))}


async def mark_post_seen(hass: HomeAssistant, entry: AulaConfigEntry, post_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has seen the post, as opening it in Aula does, once.

    Aula's notifications of the post are deleted, read anew first; where there are none, nothing
    is sent. The entry reads its notifications again after.
    """
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    notes = await fresh_notifications(hass, entry)
    seen = about_post(notes, post_id)
    after_error = False
    if seen:
        _, after_error = await _change(hass, entry, lambda: client.delete_notifications(list(seen)), post_seen(hass, entry, post_id))
        coordinator.async_read_soon(NOTIFICATIONS)
    return {"marked": len(seen), **_after(after_error)}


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

    page = await _aula(hass, entry, read, write=False)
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
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_media(media_id), write=False)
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


async def mark_album_seen(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has seen every unseen picture and video of the album, as showing them
    in Aula does, once: the badges of those new and of those the guardian is tagged in are deleted.

    The notifications are read anew first. A notification that the guardian is tagged in a picture
    names no album, so where there is one, the album's pictures are read to know whether it is
    one of them. Where there is nothing to mark, nothing is sent. The entry reads its notifications
    again after.
    """
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    notes = await fresh_notifications(hass, entry)
    shown = await _unseen_of_album(hass, entry, album_id, notes)
    if not shown:
        return {"marked": 0}
    marked, after_error = await _change(hass, entry, lambda: client.mark_media_shown(sorted(shown), notes), album_seen(hass, entry, album_id))
    if marked is None:
        marked = shown_media(notes, sorted(shown))
    if marked:
        coordinator.async_read_soon(NOTIFICATIONS)
    return {"marked": len(marked), **_after(after_error)}


async def _unseen_of_album(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int, notes: Sequence[AulaNotification]) -> set[int]:
    """The ids of the album's pictures and videos `notes` tell as unseen.

    A notification that the guardian is tagged in a picture names no album, so where there is
    one, the album's pictures are read to know whether it is one of them.
    """
    unseen = unread_pictures(notes)
    shown = set(unseen.albums.get(album_id, frozenset[int]()))
    loose = unseen.media.difference(*unseen.albums.values())
    if loose:
        shown |= loose & await _aula(hass, entry, lambda: _album_media_ids(entry, album_id), write=False)
    return shown


def album_seen(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> Check:
    """Whether Aula's notifications, read anew, tell none of the album's pictures and videos as unseen."""

    async def check() -> bool:
        return not await _unseen_of_album(hass, entry, album_id, await fresh_notifications(hass, entry))

    return check


async def mark_media_shown(hass: HomeAssistant, entry: AulaConfigEntry, media_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has seen the picture or video `media_id`, as showing it in Aula does,
    once: the badges that it is new or that the guardian is tagged in it are deleted, found among
    the notifications last read. Where there are none, nothing is sent. The entry reads its
    notifications again after one is deleted."""
    coordinator = entry.runtime_data.data_coordinator
    notes = _notifications(entry)
    marked, after_error = await _change(
        hass, entry, lambda: entry.runtime_data.client.mark_media_shown([media_id], notes), media_seen(hass, entry, media_id)
    )
    if marked is None:
        marked = shown_media(notes, [media_id])
    if marked:
        coordinator.async_read_soon(NOTIFICATIONS)
    return {"marked": len(marked), **_after(after_error)}


def media_seen(hass: HomeAssistant, entry: AulaConfigEntry, media_id: int) -> Check:
    """Whether Aula's notifications, read anew, have no badge that the picture or video is new or
    that the guardian is tagged in it."""

    async def check() -> bool:
        return not shown_media(await fresh_notifications(hass, entry), [media_id])

    return check


async def mark_album_opened(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has opened the album `album_id`, as opening it in Aula does, once: the
    notifications that it was shared or had pictures added are deleted, found among the
    notifications last read. Where there are none, nothing is sent. The entry reads its
    notifications again after one is deleted."""
    coordinator = entry.runtime_data.data_coordinator
    notes = _notifications(entry)
    marked, after_error = await _change(
        hass, entry, lambda: entry.runtime_data.client.mark_album_opened(album_id, notes), album_opened(hass, entry, album_id)
    )
    if marked is None:
        marked = opened_album(notes, album_id)
    if marked:
        coordinator.async_read_soon(NOTIFICATIONS)
    return {"marked": len(marked), **_after(after_error)}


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
    closed = await _aula(hass, entry, lambda: client.get_closed_days([child]), write=False)
    days = await _aula(hass, entry, lambda: client.get_opening_hours([child], start, end), write=False)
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
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations([child]), write=False)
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


async def add_vacation(
    hass: HomeAssistant, entry: AulaConfigEntry, children: list[AulaChildProfile], start: date, end: date, comment: str
) -> dict[str, Any]:
    """Register a vacation for the children, `start` to `end` included; the children's plans are
    read again after, in the background."""
    _, after_error = await _change(
        hass,
        entry,
        lambda: entry.runtime_data.client.add_vacation(children, start, end, comment),
        vacation_added(hass, entry, children, start, end),
    )
    entry.runtime_data.plans.async_changed(child.id for child in children)
    return _after(after_error)


def vacation_added(hass: HomeAssistant, entry: AulaConfigEntry, children: Sequence[AulaChildProfile], start: date, end: date) -> Check:
    """Whether each of the children has a vacation registered from `start` to `end`."""

    async def check() -> bool:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations(list(children)), write=False)
        return all(
            any(vacation.child_id == child.id and (vacation.start_date, vacation.end_date) == (start, end) for vacation in found)
            for child in children
        )

    return check


async def delete_vacation(hass: HomeAssistant, entry: AulaConfigEntry, vacation_id: int) -> dict[str, Any]:
    """Delete a vacation of one of the entry's children; the children's plans are read again
    after, in the background."""
    _, after_error = await _change(
        hass, entry, lambda: entry.runtime_data.client.delete_vacation(vacation_id), vacation_deleted(hass, entry, vacation_id)
    )
    entry.runtime_data.plans.async_changed(child.id for child in entry.runtime_data.data_coordinator.data.children)
    return _after(after_error)


def vacation_deleted(hass: HomeAssistant, entry: AulaConfigEntry, vacation_id: int) -> Check:
    """Whether none of the entry's children has the vacation `vacation_id` registered."""

    async def check() -> bool:
        children = entry.runtime_data.data_coordinator.data.children
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacations(children), write=False)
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
        detail = await _aula(hass, entry, lambda: client.get_vacation_request(response_id), write=False)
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


async def answer_vacation_request(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    child: AulaChildProfile,
    response_id: int,
    days: Sequence[AulaVacationDay],
    comment: str,
) -> dict[str, Any]:
    """Answer the child's vacation request day by day.

    Raises:
        NotFoundError: The child has no such request.
    """
    client = entry.runtime_data.client
    detail = await _aula(hass, entry, lambda: client.get_vacation_request(response_id), write=False)
    if detail is None or detail.child_id != child.id:
        raise NotFoundError("request_not_found", "The child has no vacation request with that id", {"request_id": str(response_id)})
    _, after_error = await _change(
        hass, entry, lambda: client.answer_vacation_request(response_id, days, comment), vacation_request_answered(hass, entry, response_id, days)
    )
    entry.runtime_data.data_coordinator.async_read_soon(VACATION_REQUESTS, NOTIFICATIONS)
    return _after(after_error)


def vacation_request_answered(hass: HomeAssistant, entry: AulaConfigEntry, response_id: int, days: Sequence[AulaVacationDay]) -> Check:
    """Whether the vacation request's answer for each of `days` is as the day says; None where
    the request is gone."""

    async def check() -> bool | None:
        detail = await _aula(hass, entry, lambda: entry.runtime_data.client.get_vacation_request(response_id), write=False)
        if detail is None:
            return None
        answered = {day.day: (day.is_coming, day.entry_time, day.exit_time) for day in detail.days}
        return all(answered.get(day.day) == (day.is_coming, day.entry_time, day.exit_time) for day in days)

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


def _require_custody(child: AulaChildProfile) -> None:
    """Refuse a change to the child's coming and going where Aula says the guardian has no custody of it.

    Raises:
        NotAllowedError: The guardian has no custody of the child, nor extended access to it.
    """
    if child.has_custody_or_extended_access is False:
        raise NotAllowedError("no_custody", "Aula lets only a guardian with custody of the child plan its coming and going")


async def plan_overlap(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, day: date, repeat: AulaRepeatPattern, repeat_to: date | None
) -> dict[str, Any]:
    """The period of the child's plans saved before that a plan from `day`, repeating by `repeat`
    until `repeat_to`, would overwrite, as Aula tells it; None where it overlaps none, or does not
    repeat. It only reads."""
    if repeat is AulaRepeatPattern.NEVER:
        return {"overlap": None}
    client = entry.runtime_data.client
    found = await _aula(hass, entry, lambda: client.get_presence_plan_overlap(child, day, repeat, repeat_to), write=False)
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


async def save_plan(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, change: AulaPresencePlanChange) -> dict[str, Any]:
    """Save the child's plan for a day, and from it on where it repeats, once, as Aula's portal
    saves it; the child's plans are read again after, in the background.

    The child's institution's hours and closed days and the child's vacations are read first, as
    the library does not hold the day to them.

    Raises:
        NotAllowedError: The guardian has no custody of the child.
        InvalidError: The day cannot be planned, a time the guardian may set is outside the
            institution's hours that day, or the plan breaks another of Aula's rules.
    """
    _require_custody(child)
    client = entry.runtime_data.client
    day = change.day
    opening = await _aula(hass, entry, lambda: client.get_opening_hours([child], day, day), write=False)
    closed = await _aula(hass, entry, lambda: client.get_closed_days([child]), write=False)
    vacations = await _aula(hass, entry, lambda: client.get_vacations([child]), write=False)
    configurations = await _aula(hass, entry, lambda: client.get_presence_configurations([child]), write=False)
    code = child.institution_code
    hours = [found for found in opening if found.institution_code == code]
    locked = day_locked(
        day,
        dt_util.now().date(),
        hours,
        [found for found in closed if found.institution_code == code],
        [found for found in vacations if found.child_id == child.id],
    )
    if locked is not None:
        raise InvalidError(f"plan_day_{locked}", f"Not sent: {day.isoformat()} cannot be planned ({locked})", {"date": day.isoformat()})
    held = hours_of(day, hours)
    configuration = next((found for found in configurations if found.child_id == child.id), None)
    if held is not None and _outside(held, change, fields_of(configuration)):
        first, last = (at.strftime("%H:%M") for at in held)
        raise InvalidError("plan_outside_hours", f"Not sent: a time is outside the institution's hours, {first} to {last}", {"open": first, "close": last})
    _, after_error = await _change(hass, entry, lambda: client.save_presence_plan(child, change), plan_saved(hass, entry, child, change))
    entry.runtime_data.plans.async_changed([child.id])
    return {"saved": True, **_after(after_error)}


def plan_saved(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, change: AulaPresencePlanChange) -> Check:
    """Whether the child's plan for the change's day is as the change says: its type, its times
    and its repeat, and each other part the change gives."""

    async def check() -> bool:
        day = change.day
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_presence_plans([child], day, day), write=False)
        plan = next((plan for plan in found if plan.child_id == child.id and plan.day == day), None)
        if plan is None:
            return False
        given = {
            "exit_with": change.exit_with,
            "self_decider_start": change.self_decider_start,
            "self_decider_end": change.self_decider_end,
            "comment": change.comment,
            "spare_time_activity": change.spare_time_activity,
            "repeat_to": change.repeat_to,
        }
        return (
            (plan.activity_type, plan.entry_time, plan.exit_time) == (change.activity_type, change.entry_time, change.exit_time)
            and (plan.repeat_pattern or AulaRepeatPattern.NEVER) is change.repeat_pattern
            and all(getattr(plan, name) == value for name, value in given.items() if value is not None)
        )

    return check


async def delete_plan_repeat(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, plan_id: int, day: date) -> dict[str, Any]:
    """End the child's repeating plan `plan_id` the day before `day`, once, as Aula's portal's
    "Fjern denne gentagelse" does; the child's plans are read again after, in the background.

    Raises:
        NotAllowedError: The guardian has no custody of the child.
        InvalidError: The day has passed, or the child's plan that day is not a repeating plan of the id.
    """
    _require_custody(child)
    _, after_error = await _change(
        hass,
        entry,
        lambda: entry.runtime_data.client.delete_presence_plan_repeat(child, plan_id, day),
        plan_repeat_deleted(hass, entry, child, plan_id, day),
    )
    entry.runtime_data.plans.async_changed([child.id])
    return {"deleted": True, **_after(after_error)}


def plan_repeat_deleted(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, plan_id: int, day: date) -> Check:
    """Whether the child's repeating plan `plan_id` no longer holds on `day`."""

    async def check() -> bool:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_presence_plans([child], day, day), write=False)
        return not any(plan.id == plan_id and plan.child_id == child.id and plan.day == day for plan in found)

    return check


async def add_pickup(hass: HomeAssistant, entry: AulaConfigEntry, children: Sequence[AulaChildProfile], name: str) -> dict[str, Any]:
    """Save `name` as one who may fetch the children, once; who may fetch them is read again
    after, in the background.

    Raises:
        NotAllowedError: The guardian has no custody of one of the children.
        InvalidError: The name is shorter than 2 characters or longer than 100.
    """
    for child in children:
        _require_custody(child)
    _, after_error = await _change(
        hass, entry, lambda: entry.runtime_data.client.add_pickup_name(list(children), name), pickup_added(hass, entry, children, name)
    )
    entry.runtime_data.plans.async_changed(child.id for child in children)
    return {"added": True, **_after(after_error)}


def pickup_added(hass: HomeAssistant, entry: AulaConfigEntry, children: Sequence[AulaChildProfile], name: str) -> Check:
    """Whether `name` is among the others who may fetch each of the children."""

    async def check() -> bool:
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_pickup_responsibles(list(children)), write=False)
        named = {(each.child_id, other.name) for each in found for other in each.suggestions}
        return all((child.id, name) in named for child in children)

    return check


async def delete_pickup(hass: HomeAssistant, entry: AulaConfigEntry, pickup_id: int) -> dict[str, Any]:
    """Delete the name `pickup_id` saved as one who may fetch one of the entry's children, once;
    who may fetch it is read again after, in the background. The people Aula relates to a child
    are never deleted.

    Raises:
        NotFoundError: No name saved for a child of the entry whose device is enabled has the id.
        NotAllowedError: The guardian has no custody of its child.
    """
    store = entry.runtime_data.plans
    client = entry.runtime_data.client
    child_id = store.suggestion_child(pickup_id)
    if child_id is None:
        children = enabled_children(hass, entry)
        found = await _aula(hass, entry, lambda: client.get_pickup_responsibles(children), write=False)
        child_id = next((each.child_id for each in found for other in each.suggestions if other.id == pickup_id), None)
    if child_id is None:
        raise NotFoundError("pickup_not_found", "No name saved to fetch the children has that id", {"pickup_id": str(pickup_id)})
    child = entry_child(hass, entry, child_id)
    _require_custody(child)
    _, after_error = await _change(hass, entry, lambda: client.delete_pickup_suggestion(pickup_id), pickup_deleted(hass, entry, pickup_id))
    store.async_changed([child.id])
    return {"deleted": True, **_after(after_error)}


def pickup_deleted(hass: HomeAssistant, entry: AulaConfigEntry, pickup_id: int) -> Check:
    """Whether the name `pickup_id` is no longer among the others who may fetch the entry's children."""

    async def check() -> bool:
        children = enabled_children(hass, entry)
        found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_pickup_responsibles(children), write=False)
        return all(other.id != pickup_id for each in found for other in each.suggestions)

    return check


async def go_home_with(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The children the child may go home with, as Aula's portal lists them to choose from, each
    with its main group; read now, and kept nowhere."""
    found = await _aula(hass, entry, lambda: entry.runtime_data.client.get_go_home_with(child), write=False)
    return {"children": [{"name": other.name, "group": other.main_group} for other in found]}


async def probe_widgets(hass: HomeAssistant, entry: AulaConfigEntry, reads: list[str]) -> dict[str, Any]:
    """Follow once how each widget with a login of its own logs the guardian in, read what its service names and `reads`, and tell what was found; no value of a secret."""
    # The library follows each chain on a session of its own, closed after it: a service's cookies are not Aula's.
    report = await _aula(hass, entry, lambda: entry.runtime_data.client.probe_widgets(reads=reads), write=False)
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
    found = await _aula(hass, entry, lambda: coordinator.async_contacts(group_id), write=False)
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
    if not detail.repeating:
        return None
    return {"occurrence": detail.start_datetime.date().isoformat(), "can_answer_series": detail.can_answer_for_series}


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
    detail = await _aula(hass, entry, lambda: entry.runtime_data.client.get_event(event_id, occurrence), write=False)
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


def _event_changed(entry: AulaConfigEntry, event_id: int) -> None:
    """Forget the event `event_id` kept for the overview, so that it is read anew, and read the
    calendar's events and the notifications again, in the background."""
    runtime = entry.runtime_data
    for key in [key for key in runtime.unread_events if key[0] == event_id]:
        del runtime.unread_events[key]
    runtime.calendar_coordinator.async_read_events_soon()
    runtime.data_coordinator.async_read_soon(NOTIFICATIONS)


async def answer_event(
    hass: HomeAssistant,
    entry: AulaConfigEntry,
    event_id: int,
    answer: str,
    occurrence: date | None,
    adults: int | None,
    children: int | None,
) -> dict[str, Any]:
    """Answer the guardian's invitation to the event `event_id`, once, as Aula's portal does: for
    the occurrence on `occurrence` of a repeating event, or for the whole event, with how many
    adults and children come where it asks.

    Raises:
        InvalidError: The event cannot be answered so, as Aula's portal holds it; nothing was sent.
    """
    client = entry.runtime_data.client
    _, after_error = await _change(
        hass,
        entry,
        lambda: client.answer_event(event_id, answer, occurrence, adults, children),
        event_answered(hass, entry, event_id, answer, occurrence, adults, children),
    )
    _event_changed(entry, event_id)
    return {"answered": True, **_after(after_error)}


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


async def book_meeting_time(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int, index: int
) -> dict[str, Any]:
    """Book the time `index` of the slot `slot_id` of the meeting `event_id` for the child, once.

    Raises:
        InvalidError: The time cannot be booked for the child, as Aula's portal holds it.
        SlotTakenError: The time is taken.
    """
    client = entry.runtime_data.client
    _, after_error = await _change(
        hass,
        entry,
        lambda: client.book_meeting_time(event_id, child, slot_id, index),
        meeting_booked(hass, entry, child, event_id, slot_id, index),
    )
    _event_changed(entry, event_id)
    return {"booked": True, **_after(after_error)}


async def move_meeting_time(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int, index: int
) -> dict[str, Any]:
    """Move the child's time booked in the meeting `event_id` to the time `index` of the slot
    `slot_id`, once.

    Raises:
        InvalidError: The child has no time booked, or the time cannot be booked, as Aula's portal holds it.
        SlotTakenError: The time is taken.
    """
    client = entry.runtime_data.client
    _, after_error = await _change(
        hass,
        entry,
        lambda: client.move_meeting_time(event_id, child, slot_id, index),
        meeting_booked(hass, entry, child, event_id, slot_id, index),
    )
    _event_changed(entry, event_id)
    return {"moved": True, **_after(after_error)}


async def decline_meeting(
    hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, event_id: int, slot_id: int | None, index: int | None
) -> dict[str, Any]:
    """Decline the meeting `event_id` for the child, by the time booked for it, once, as Aula's
    portal's "Afslå samtale for mit barn" does: for every guardian of the child, after which no
    time can be booked. Where `slot_id` or `index` is given, the meeting is read first, and they
    must name the time booked.

    Raises:
        NotFoundError: Aula has no such event.
        InvalidError: The time named is not the child's time booked, or the meeting cannot be
            declined, as Aula's portal holds it.
    """
    client = entry.runtime_data.client
    if slot_id is not None or index is not None:
        booked = (await _read_event(hass, entry, event_id, None)).booked_time(child.id)
        named = booked is not None and slot_id in (None, booked[0].id) and index in (None, booked[1].index)
        if not named:
            raise InvalidError("meeting_time_not_booked", "Not sent: the time named is not the one booked for the child")
    _, after_error = await _change(hass, entry, lambda: client.decline_meeting(event_id, child), meeting_declined(hass, entry, child, event_id))
    _event_changed(entry, event_id)
    return {"declined": True, **_after(after_error)}
