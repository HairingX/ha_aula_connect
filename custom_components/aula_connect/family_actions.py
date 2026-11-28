"""What a guardian does in Aula through Home Assistant - report a child sick, register a vacation,
answer a vacation request, reply in a thread - and what is read for it.

Each write is sent once, on the user's explicit action only, and never again by itself: where it
fails, it may or may not have been done, and the error says so.
"""

from __future__ import annotations

import logging

from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, cast

from aula_connect.api.aula_errors import (
    AulaCredentialError,
    NoSickReportRouteError,
    SickReportFinalError,
)
from aula_connect.tabulex import TabulexError
from aula_connect.api.models.module import (
    AulaAlbum,
    AulaAlbumMedia,
    AulaAlbumNotification,
    AulaChildProfile,
    AulaMessageNotification,
    AulaMessageThread,
    AulaThreadRecipient,
    AulaPostNotification,
    AulaPosts,
    AulaPresenceStatus,
    AulaSickReportRoute,
    AulaVacationDay,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .aula_data import AulaConfigEntry
from .aula_data_coordinator import pending_vacation_requests
from .const import (
    ALLOWED_CHANGES,
    CONF_ALLOW_MESSAGES,
    CONF_ALLOW_SICK_REPORTS,
    CONF_ALLOW_VACATION_REQUESTS,
    CONF_ALLOW_MARK_SEEN,
    CONF_ALLOW_CONTACTS,
    CONF_LOCKED,
    CONF_SHARED,
    DEFAULT_LOCKED,
    CONF_ALLOW_READ_MESSAGES,
    CONF_ALLOW_VACATIONS,
    DOMAIN,
)
from .family import previous_school_day, school_year_start
from .redact import error_text


_LOGGER = logging.getLogger(__name__)

POSTS = 20
"""How many of the news feed's newest posts are read."""

ALBUMS = 20
"""How many of the gallery's newest albums are read."""

MEDIA = 60
"""How many of an album's pictures and videos are read at a time."""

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
    """What was asked changes Aula in a way the entry's options do not allow."""


class AulaError(FamilyActionError):
    """Aula refused, or could not be reached; a write may or may not have been done."""


def allowed(entry: AulaConfigEntry) -> list[str]:
    """The kinds of change in Aula the entry's options allow, by the names the cards know them by."""
    return [name for option, name in ALLOWED_CHANGES.items() if entry.options.get(option) is True]


def locked(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> list[str]:
    """What the entry keeps from `user`, by the cards' names: what its options lock for the users
    shared by the family, where the user is one of theirs; nothing for the owner, an administrator,
    or a call from Home Assistant itself."""
    if user is None or user.is_owner or user.is_admin:
        return []
    shared = cast(list[str], entry.options.get(CONF_SHARED) or [])
    users = {state.attributes.get("user_id") for person in shared if (state := hass.states.get(person)) is not None}
    if user.id not in users:
        return []
    kept = cast(list[str], entry.options.get(CONF_LOCKED, DEFAULT_LOCKED))
    return [name for name in ALLOWED_CHANGES.values() if name in kept]


def require_unlocked(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None, change: str) -> None:
    """Refuse what the entry keeps from `user`.

    Raises:
        NotAllowedError: The options lock it for the users shared by the family, and the user is one.
    """
    if change in locked(hass, entry, user):
        raise NotAllowedError("locked_for_shared", f"The entry's options keep {change.replace('_', ' ')} from the users shared by the family")


def _require(entry: AulaConfigEntry, option: str) -> None:
    """Refuse a change of the kind `option` allows where the entry's options do not allow it.

    Raises:
        NotAllowedError: The option is off.
    """
    if entry.options.get(option) is not True:
        raise NotAllowedError(f"{ALLOWED_CHANGES[option]}_not_allowed", f"The entry's options do not allow {ALLOWED_CHANGES[option].replace('_', ' ')}")


def loaded_entry(hass: HomeAssistant, entry_id: str) -> AulaConfigEntry:
    """The loaded Aula Connect entry `entry_id`.

    Raises:
        NotFoundError: No such entry is loaded.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise NotFoundError("entry_not_loaded", "The Aula Connect entry is not loaded")
    return cast(AulaConfigEntry, entry)


def entry_child(entry: AulaConfigEntry, child_id: int) -> AulaChildProfile:
    """The entry's child `child_id`.

    Raises:
        NotFoundError: The entry has no such child.
    """
    for child in entry.runtime_data.data_coordinator.data.children:
        if child.id == child_id:
            return child
    raise NotFoundError("child_not_found", "No such child", {"child_id": str(child_id)})


async def _aula[T](hass: HomeAssistant, entry: AulaConfigEntry, call: Callable[[], Awaitable[T]], write: bool) -> T:
    """What `call` gives, its errors told as the actions tell them.

    Raises:
        InvalidError: The library refused it before sending anything.
        NotSupportedError: Aula offers no way to report the child sick, or its report cannot be
            taken back.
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


def _clock(value: time | None) -> str | None:
    return None if value is None else value.strftime("%H:%M")


def today(entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The child's presence today, whether it is sick and since when, and its vacation requests to answer."""
    runtime = entry.runtime_data
    data = runtime.data_coordinator.data
    overview = next((found for found in data.daily_overviews if found.institution_profile.id == child.id), None)
    day = dt_util.now().date()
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


async def report_sick(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> str:
    """Report the child sick today, the way Aula offers; the way it was reported."""
    _require(entry, CONF_ALLOW_SICK_REPORTS)
    runtime = entry.runtime_data
    route = await _aula(hass, entry, lambda: runtime.client.report_sick(child), write=True)
    runtime.memory.note_sick(child.id, dt_util.now().date())
    await runtime.data_coordinator.async_request_refresh()
    return route.value


async def check_sick_report(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """What reporting the child sick would do, found without sending anything, whatever the options allow."""
    check = await _aula(hass, entry, lambda: entry.runtime_data.client.check_sick_report(child), write=False)
    return {
        "route": check.route.value,
        "child_found": check.found,
        "same_institution": check.same_institution,
        "sick_today": check.sick_today,
        "would_send": check.request,
    }


async def undo_sick(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> str:
    """Take back today's report that the child is sick; the way it was taken back."""
    _require(entry, CONF_ALLOW_SICK_REPORTS)
    runtime = entry.runtime_data
    await _aula(hass, entry, lambda: runtime.client.undo_sick(child), write=True)
    runtime.memory.forget_sick(child.id, dt_util.now().date())
    await runtime.data_coordinator.async_request_refresh()
    return AulaSickReportRoute.AULA.value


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
    """The threads of the newest page about the child, and those `wanted` about it from further back."""
    client = entry.runtime_data.client
    found = await _aula(hass, entry, lambda: client.threads_about(child), write=False)
    for thread_id in dict.fromkeys(wanted):
        if any(thread.id == thread_id for thread in found):
            continue
        further = await _aula(hass, entry, lambda: client.find_thread(thread_id), write=False)
        if further is not None and any(about.profile_id == child.profile_id for about in further.regarding_children):
            found.append(further)
    return found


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


async def reply(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, thread_id: int, text: str) -> None:
    """Reply in a thread about the child, and remember it as the child's.

    Raises:
        NotFoundError: The thread is not one about the child that can be replied in.
    """
    _require(entry, CONF_ALLOW_MESSAGES)
    runtime = entry.runtime_data
    found = await _about(hass, entry, child, [thread_id])
    thread = next((thread for thread in found if thread.id == thread_id and _can_reply(thread)), None)
    if thread is None:
        raise NotFoundError("thread_not_found", "No thread about the child can be replied in with that id", {"thread_id": str(thread_id)})
    sent = await _aula(hass, entry, lambda: runtime.client.reply(thread_id, text), write=True)
    runtime.memory.note_wrote(child.id, thread_id, dt_util.now())
    runtime.data_coordinator.note_own_reply(thread_id)
    await _read_after_reply(entry, thread, sent)


async def _read_after_reply(entry: AulaConfigEntry, thread: AulaMessageThread, sent: str | None) -> bool:
    """Mark a thread just replied in read to the reply, and delete Aula's notifications of its
    messages, as writing in it in Aula's portal leaves nothing in it unread; whether it was marked.

    The reply has gone: nothing here fails it, so that it is never sent again.
    """
    if thread.sensitive:
        return False
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    try:
        if sent is not None:
            await client.mark_read_to(thread.id, sent)
        children = coordinator.data.children if coordinator.data else []
        notes = [note for note in await client.get_notifications(children) if isinstance(note, AulaMessageNotification) and note.thread_id == thread.id]
        if notes:
            await client.delete_notifications(list(notes))
    except Exception as err:
        _LOGGER.warning("A reply was sent, but its thread could not be marked read: %s", error_text(err))
        return False
    await coordinator.async_request_refresh()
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


async def _thread(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int) -> AulaMessageThread:
    """The thread `thread_id` among the newest page of the entry's threads.

    Raises:
        NotFoundError: It is not there.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    client = entry.runtime_data.client
    found = await _aula(hass, entry, client.get_message_threads, write=False)
    thread = next((item for item in found if item.id == thread_id), None)
    if thread is None:
        raise NotFoundError("thread_not_found", "No such thread among the newest", {"thread_id": str(thread_id)})
    if thread.sensitive:
        raise NotSupportedError("thread_sensitive", "The thread is marked sensitive; read it in Aula")
    return thread


async def message_threads(hass: HomeAssistant, entry: AulaConfigEntry) -> dict[str, Any]:
    """The newest page of the entry's message threads, the one with the newest message first,
    where the options allow reading messages. A thread marked sensitive says so, and nothing of
    what it holds."""
    _require(entry, CONF_ALLOW_READ_MESSAGES)
    client = entry.runtime_data.client
    found = await _aula(hass, entry, client.get_message_threads, write=False)
    guardian, children = _own(entry)
    return {
        "threads": [
            {
                "id": thread.id,
                "subject": thread.subject,
                "time": _last_activity(thread).isoformat(),
                "text": None if thread.sensitive or thread.latest_message is None or thread.latest_message.text is None else thread.latest_message.text.html,
                "read": thread.read,
                "sensitive": thread.sensitive,
                "children": [children[child.profile_id] for child in thread.regarding_children if child.profile_id in children],
                "from": _sender(thread.creator, guardian)["name"],
            }
            for thread in sorted(found, key=_last_activity, reverse=True)
        ],
    }


async def thread_messages(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int) -> dict[str, Any]:
    """A thread's newest page of messages, the newest first, where the options allow reading
    messages. Reading them leaves the thread as Aula has it, read or not."""
    _require(entry, CONF_ALLOW_READ_MESSAGES)
    client = entry.runtime_data.client
    thread = await _thread(hass, entry, thread_id)
    messages = await _aula(hass, entry, lambda: client.get_messages(thread), write=False)
    guardian, _ = _own(entry)
    return {
        "thread": {"id": thread.id, "subject": thread.subject, "read": thread.read},
        "messages": [
            {
                "id": message.id,
                "kind": message.message_type,
                "time": _aware(message.send_datetime).isoformat(),
                "html": message.text.html if message.text else "",
                "from": _sender(message.sender, guardian),
            }
            for message in messages
        ],
    }


async def reply_all(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int, text: str) -> dict[str, Any]:
    """Reply to everyone in a thread of the newest page, once, where the options allow replying,
    and mark the thread read to the reply; whether it was marked.

    Raises:
        NotFoundError: The thread is not there, or cannot be replied in.
        NotSupportedError: It is marked sensitive, to be read in Aula alone.
    """
    _require(entry, CONF_ALLOW_MESSAGES)
    runtime = entry.runtime_data
    thread = await _thread(hass, entry, thread_id)
    if not _can_reply(thread):
        raise NotFoundError("thread_not_found", "The thread cannot be replied in", {"thread_id": str(thread_id)})
    sent = await _aula(hass, entry, lambda: runtime.client.reply(thread_id, text), write=True)
    runtime.data_coordinator.note_own_reply(thread_id)
    return {"read": await _read_after_reply(entry, thread, sent)}


async def mark_thread_read(hass: HomeAssistant, entry: AulaConfigEntry, thread_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has read the thread to its newest message, as opening it in Aula
    does, once, where the options allow reading messages; whether there was a message to read."""
    _require(entry, CONF_ALLOW_READ_MESSAGES)
    client = entry.runtime_data.client
    thread = await _thread(hass, entry, thread_id)
    marked = await _aula(hass, entry, lambda: client.mark_thread_read(thread), write=True)
    return {"marked": marked is not None}


def _post_notifications(entry: AulaConfigEntry) -> list[AulaPostNotification]:
    """The notifications of posts new to the guardian, as the entry read them last."""
    data = entry.runtime_data.data_coordinator.data
    return [note for note in (data.notifications if data else []) if isinstance(note, AulaPostNotification)]


async def posts(hass: HomeAssistant, entry: AulaConfigEntry) -> dict[str, Any]:
    """The newest posts of the entry's news feed, each saying whether it is new to the guardian.

    A post is new while Aula has a notification of it, as Aula counts it unread: reading the feed
    leaves that as it is.
    """
    client = entry.runtime_data.client

    async def read() -> AulaPosts:
        return await client.get_posts((await client.login()).profiles, POSTS)

    found = await _aula(hass, entry, read, write=False)
    new = {note.post_id for note in _post_notifications(entry)}
    return {
        "posts": [
            {
                "id": post.id,
                "title": post.title,
                "html": post.html,
                "time": post.timestamp.isoformat(),
                "new": post.id in new,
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
            for post in found.posts
        ],
    }


async def mark_post_seen(hass: HomeAssistant, entry: AulaConfigEntry, post_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has seen the post, as opening it in Aula does, once.

    Aula's notifications of the post are deleted, read anew first; where there are none, nothing
    is sent. The entry reads its notifications again after.
    """
    _require(entry, CONF_ALLOW_MARK_SEEN)
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    children = coordinator.data.children if coordinator.data else []
    notes = await _aula(hass, entry, lambda: client.get_notifications(children), write=False)
    seen = [note for note in notes if isinstance(note, AulaPostNotification) and note.post_id == post_id]
    if seen:
        await _aula(hass, entry, lambda: client.delete_notifications(list(seen)), write=True)
        await coordinator.async_request_refresh()
    return {"marked": len(seen)}


def _album_notifications(entry: AulaConfigEntry) -> list[AulaAlbumNotification]:
    """The notifications of pictures new to the guardian, as the entry read them last."""
    data = entry.runtime_data.data_coordinator.data
    return [note for note in (data.notifications if data else []) if isinstance(note, AulaAlbumNotification)]


def _album(album: AulaAlbum, new: int) -> dict[str, Any]:
    return {
        "id": album.id,
        "title": album.title,
        "description": album.description,
        "time": album.created.isoformat() if album.created else None,
        "creator": album.creator,
        "thumbnails": album.thumbnails,
        "new": new,
    }


async def albums(hass: HomeAssistant, entry: AulaConfigEntry) -> dict[str, Any]:
    """The newest albums of the entry's gallery, each with how many of its pictures are new.

    A picture is new while Aula has a notification of it, as Aula counts it unseen.
    """
    client = entry.runtime_data.client

    async def read() -> list[AulaAlbum]:
        return await client.get_albums((await client.login()).profiles, ALBUMS)

    found = await _aula(hass, entry, read, write=False)
    notes = _album_notifications(entry)
    return {
        "albums": [
            _album(album, len({note.media_id for note in notes if note.album_id == album.id}))
            for album in found
        ],
    }


async def album(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int, index: int) -> dict[str, Any]:
    """An album of the entry's gallery and its pictures and videos, the newest first, from the
    `index`th; each says the entry's children tagged in it, and whether it is new."""
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    own = {child.id for child in (coordinator.data.children if coordinator.data else [])}

    async def read() -> AulaAlbumMedia:
        return await client.get_album_media((await client.login()).profiles, album_id, index, MEDIA)

    page = await _aula(hass, entry, read, write=False)
    new = {note.media_id for note in _album_notifications(entry) if note.album_id == album_id}
    return {
        "album": _album(page.album, len(new)) if page.album else None,
        "total": page.total,
        "index": index,
        "media": [
            {
                "id": media.id,
                "video": media.is_video,
                "title": media.title,
                "description": media.description,
                "time": media.created.isoformat() if media.created else None,
                "thumbnail": media.thumbnail_url,
                "large": media.large_url,
                "url": media.url,
                "children": [child for child in media.children if child in own],
                "new": media.id in new,
                "by": media.creator,
                "tagged": media.tagged,
            }
            for media in page.media
        ],
    }


async def mark_album_seen(hass: HomeAssistant, entry: AulaConfigEntry, album_id: int) -> dict[str, Any]:
    """Tell Aula the guardian has seen the album's new pictures, as showing them in Aula does, once.

    Aula's notifications of the album are deleted, read anew first; where there are none, nothing
    is sent. The entry reads its notifications again after.
    """
    _require(entry, CONF_ALLOW_MARK_SEEN)
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.data_coordinator
    children = coordinator.data.children if coordinator.data else []
    notes = await _aula(hass, entry, lambda: client.get_notifications(children), write=False)
    seen = [note for note in notes if isinstance(note, AulaAlbumNotification) and note.album_id == album_id]
    if seen:
        await _aula(hass, entry, lambda: client.delete_notifications(list(seen)), write=True)
        await coordinator.async_request_refresh()
    return {"marked": len(seen)}


async def opening_hours(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile, start: date, end: date) -> dict[str, Any]:
    """The days the child's institution is closed, by name, and its hours from `start` to `end`."""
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
) -> None:
    """Register a vacation for the children, `start` to `end` included."""
    _require(entry, CONF_ALLOW_VACATIONS)
    await _aula(hass, entry, lambda: entry.runtime_data.client.add_vacation(children, start, end, comment), write=True)


async def delete_vacation(hass: HomeAssistant, entry: AulaConfigEntry, vacation_id: int) -> None:
    """Delete a vacation of one of the entry's children."""
    _require(entry, CONF_ALLOW_VACATIONS)
    await _aula(hass, entry, lambda: entry.runtime_data.client.delete_vacation(vacation_id), write=True)


def _weekdays(start: date, end: date) -> list[date]:
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    return [day for day in days if day.weekday() < 5]


async def vacation_requests(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """The child's vacation requests, each with every weekday of its period as answered, or not yet."""
    client = entry.runtime_data.client
    found = await _aula(hass, entry, lambda: client.get_vacation_requests([child]), write=False)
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
) -> None:
    """Answer the child's vacation request day by day.

    Raises:
        NotFoundError: The child has no such request.
    """
    _require(entry, CONF_ALLOW_VACATION_REQUESTS)
    client = entry.runtime_data.client
    detail = await _aula(hass, entry, lambda: client.get_vacation_request(response_id), write=False)
    if detail is None or detail.child_id != child.id:
        raise NotFoundError("request_not_found", "The child has no vacation request with that id", {"request_id": str(response_id)})
    await _aula(hass, entry, lambda: client.answer_vacation_request(response_id, days, comment), write=True)
    await entry.runtime_data.data_coordinator.async_request_refresh()


async def probe_widgets(hass: HomeAssistant, entry: AulaConfigEntry, reads: list[str]) -> dict[str, Any]:
    """Follow once how each widget with a login of its own logs the guardian in, read what its service names and `reads`, and tell what was found; no value of a secret."""
    # The library follows each chain on a session of its own, closed after it: a service's cookies are not Aula's.
    report = await _aula(hass, entry, lambda: entry.runtime_data.client.probe_widgets(reads=reads), write=False)
    return report.as_dict()


async def contact_groups(hass: HomeAssistant, entry: AulaConfigEntry) -> dict[str, Any]:
    """The groups the entry's children are in, each once with the children in it, the one Aula's
    portal shows first marked default, where the options allow the contact lists."""
    _require(entry, CONF_ALLOW_CONTACTS)
    client = entry.runtime_data.client
    children = entry.runtime_data.data_coordinator.data.children
    found = await _aula(hass, entry, lambda: client.get_groups(children), write=False)
    groups: dict[int, dict[str, Any]] = {}
    for child in children:
        for group in found.get(child.id, []):
            item = groups.setdefault(group.id, {"id": group.id, "name": group.name, "default": False, "children": []})
            item["children"].append(child.id)
            item["default"] = item["default"] or group.default
    return {"groups": list(groups.values())}


async def contacts(hass: HomeAssistant, entry: AulaConfigEntry, group_id: int) -> dict[str, Any]:
    """The guardians of a group of the entry's children, by name, with their children and what they
    let Aula show of how to reach them, where the options allow the contact lists. The household's
    own guardians are left out. Nothing of it is kept.

    Raises:
        NotFoundError: None of the entry's children is in the group.
    """
    groups = (await contact_groups(hass, entry))["groups"]
    if not any(group["id"] == group_id for group in groups):
        raise NotFoundError("group_not_found", "None of the children is in that group", {"group_id": str(group_id)})
    client = entry.runtime_data.client
    found = await _aula(hass, entry, lambda: client.get_contacts(group_id), write=False)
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
