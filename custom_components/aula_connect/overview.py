"""The overview of what Aula's notifications leave unread: a kind's unread items one by one, each
with what is needed to list it and open it, and clearing the notifications of a part of Aula.

An item is told from its notifications and from what the entry already holds; an event alone is
read from Aula, by the id its notification names. A post is never read alone here, as reading one
may tell Aula it was read: it is told by its notification's title.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aula_connect.api.models.aula_notification_models import MODULE_AREAS, NotificationModule, NotificationType
from aula_connect.api.models.module import AulaAlbum, AulaNotification, AulaVacationRequest
from homeassistant.core import HomeAssistant

from . import family_actions
from .aula_data import AulaConfigEntry
from .aula_data_coordinator import NOTIFICATIONS
from .family_actions import AulaError, FamilyActionError, NotSupportedError, album_answer, ids_answer
from .notifications import Kind, NotifiedIds, event_type_of, ids_of, title_of, unread, unread_pictures, unread_threads

MODULES: Mapping[Kind, NotificationModule] = {
    Kind.CALENDAR: NotificationModule.CALENDAR,
    Kind.PRESENCE: NotificationModule.PRESENCE,
    Kind.MESSAGES: NotificationModule.MESSAGES,
    Kind.POSTS: NotificationModule.OVERVIEW,
    Kind.FILE_SCANNING: NotificationModule.OVERVIEW,
    Kind.PICTURES: NotificationModule.GALLERY,
    Kind.DOCUMENTS: NotificationModule.DOCUMENTS,
}
"""The part of Aula whose notifications Aula clears at once with those of each kind; a kind not
here Aula clears with none."""


def _request(request: AulaVacationRequest) -> dict[str, Any]:
    return {
        "id": request.response_id,
        "child_id": request.child_id,
        "title": request.title,
        "start": request.start_date.isoformat(),
        "end": request.end_date.isoformat(),
        "deadline": None if request.response_deadline is None else request.response_deadline.isoformat(),
        "missing_answer": request.missing_answer,
    }


def _time(notes: list[AulaNotification]) -> str | None:
    triggered = notes[0].triggered
    return None if triggered is None else triggered.isoformat()


async def items(hass: HomeAssistant, entry: AulaConfigEntry, kind: Kind, rights: list[str]) -> dict[str, Any]:
    """The items of `kind` unread to the entry's guardian, in Aula's order, each told as far as
    `rights`, the user's, let it be: whether Aula clears the kind's notifications at once, and of
    each item its key, event type, time, Aula's ids and title, and the event, thread, album or
    vacation request it is about.

    An event is read from Aula once for every item naming it; one that cannot be read is told as
    None. The albums are read where showing them would read them; where they cannot be, none is
    told.
    """
    runtime = entry.runtime_data
    data = runtime.data_coordinator.data
    found = list[dict[str, Any]]()
    if kind is Kind.MESSAGES:
        threads = {thread.id: thread for thread in data.message_threads}
        for thread_id in sorted(unread_threads(data.message_threads)):
            thread = family_actions.thread_answer(entry, threads[thread_id], True)
            found.append({
                "id": thread_id,
                "event_type": None,
                "time": thread["time"],
                **ids_answer(NotifiedIds(thread_id=thread_id)),
                "title": None,
                "thread": thread if "messages_read" in rights else None,
            })
        return {"kind": kind.value, "clearable": kind in MODULES, "items": found}
    albums: dict[int, AulaAlbum] = {}
    unread_items = unread(data.notifications, kind)
    if kind is Kind.PICTURES and unread_items and "gallery_read" in rights:
        try:
            albums = {album.id: album for album in await family_actions.fresh(runtime.albums_coordinator)}
        except AulaError:
            albums = {}
    unseen = unread_pictures(data.notifications)
    events: dict[int, dict[str, Any] | None] = {}
    for key, notes in unread_items.items():
        ids = ids_of(notes)
        item: dict[str, Any] = {
            "id": key,
            "event_type": event_type_of(notes[0]),
            "time": _time(notes),
            **ids_answer(ids),
            "title": title_of(notes),
        }
        if ids.event_id is not None:
            if ids.event_id not in events:
                try:
                    events[ids.event_id] = await family_actions.event(hass, entry, ids.event_id, None)
                except FamilyActionError:
                    events[ids.event_id] = None
            item["event"] = events[ids.event_id]
        if kind is Kind.POSTS and "news_read" not in rights:
            item["title"] = None
        if kind is Kind.PICTURES:
            if "gallery_read" not in rights:
                item["title"] = None
            album = albums.get(ids.album_id) if ids.album_id is not None else None
            item["album"] = None if album is None else album_answer(album, len(unseen.albums.get(album.id, frozenset[int]())))
        if kind is Kind.PRESENCE:
            request = next((each for each in data.vacation_requests if each.response_id == ids.response_id), None)
            item["request"] = None if request is None else _request(request)
        found.append(item)
    return {"kind": kind.value, "clearable": kind in MODULES, "items": found}


async def clear(hass: HomeAssistant, entry: AulaConfigEntry, kind: Kind | None) -> dict[str, Any]:
    """Tell Aula to clear the guardian's badge notifications of the part of Aula `kind` is in, or
    of every part, as Aula's "Ryd notifikationer fra" does, once; how many unread items of each
    kind that cleared, among the notifications last read. The entry reads its notifications again
    after.

    Raises:
        NotSupportedError: Aula clears the notifications of `kind` with none of its parts.
    """
    if kind is not None and kind not in MODULES:
        raise NotSupportedError("not_cleared", f"Aula clears no notifications of {kind.value} at once", {"kind": kind.value})
    modules = list(NotificationModule) if kind is None else [MODULES[kind]]
    areas = {area for module in modules for area in MODULE_AREAS[module]}
    notes = entry.runtime_data.data_coordinator.data.notifications
    cleared = {
        each.value: sum(
            1
            for item in unread(notes, each).values()
            if any(note.notification_type == NotificationType.BADGE and note.area in areas for note in item)
        )
        for each in Kind
    }
    client = entry.runtime_data.client
    await family_actions.call_aula(hass, entry, lambda: client.clear_notifications(modules), write=True)
    entry.runtime_data.data_coordinator.async_read_soon(NOTIFICATIONS)
    return {"cleared": {name: count for name, count in cleared.items() if count}}
