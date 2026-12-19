"""What Aula's notifications leave unread, item by item: a kind's unread items in Aula's order,
each with Aula's ids of what it is about and, expanded inline, the event, the thread or the
vacation request it refers to; and clearing the notifications of a part of Aula.

An item is told from its notifications and from what the entry already holds; an event alone is
read from Aula, by the id its notification names. A post is never read alone here, as reading one
may tell Aula it was read: it is told by its notification's title.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from aula_connect.api.models.aula_notification_models import MODULE_AREAS, NotificationArea, NotificationModule, NotificationType
from aula_connect.api.models.module import AulaNotification, AulaVacationRequest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import family_actions
from .aula_data import AulaConfigEntry, AulaRuntimeData
from .aula_data_coordinator import NOTIFICATIONS
from .family_actions import FamilyActionError, NotSupportedError, ids_answer
from .notifications import AREAS, Kind, NotifiedIds, ids_of, item_event_type, occurrence_of, title_of, unread, unread_threads, unseen_count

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

CLEARED: Mapping[NotificationModule, frozenset[NotificationArea]] = {
    module: frozenset(MODULE_AREAS[module]).union(*(AREAS[kind] for kind, part in MODULES.items() if part is module))
    for module in NotificationModule
}
"""The areas whose badges Aula deletes when a part of it is cleared: those its portal counts under
the part, and those of each kind cleared with it, as clearing Aula's gallery deletes the badges
of the new pictures in the Album area too."""


def notification_kinds() -> dict[str, dict[str, Any]]:
    """Each kind of what is unread, by its name: whether Aula clears its notifications at once,
    and the kinds whose unread items clearing it clears with them, itself among them."""
    return {
        kind.value: {
            "clearable": kind in MODULES,
            "clears": [other.value for other in Kind if AREAS[other] & CLEARED[MODULES[kind]]] if kind in MODULES else [],
        }
        for kind in Kind
    }


def _request(request: AulaVacationRequest) -> dict[str, Any]:
    """A vacation request, its days to the day after the last."""
    return {
        "id": request.response_id,
        "child_id": request.child_id,
        "title": request.title,
        "start": request.start_date.isoformat(),
        "end": (request.end_date + timedelta(days=1)).isoformat(),
        "deadline": None if request.response_deadline is None else request.response_deadline.isoformat(),
        "missing_answer": request.missing_answer,
    }


def _time(notes: list[AulaNotification]) -> str | None:
    triggered = [note.triggered for note in notes if note.triggered is not None]
    return max(triggered).isoformat() if triggered else None


def _item(key: str, event_type: str | None, time: str | None, ids: NotifiedIds, title: str | None) -> dict[str, Any]:
    """An unread item, every part of what it is about none until told."""
    return {
        "key": key,
        "event_type": event_type,
        "time": time,
        **ids_answer(ids),
        "title": title,
        "event": None,
        "occurrence": None,
        "unseen_count": 0,
        "vacation_request": None,
        "thread": None,
    }


def _messages(hass: HomeAssistant, entry: AulaConfigEntry, rights: list[str]) -> dict[str, Any]:
    data = entry.runtime_data.data_coordinator.data
    unread_ids = unread_threads(data.message_threads)
    found = list[dict[str, Any]]()
    for listed in data.message_threads:
        if listed.id not in unread_ids:
            continue
        thread_id = listed.id
        readable = "messages_read" in rights
        thread = family_actions.thread_answer(hass, entry.runtime_data, listed, True, readable)
        if not readable:
            thread |= {"subject": None, "started_by": None, "participants": []}
        item = _item(str(thread_id), None, thread["time"], NotifiedIds(thread_id=thread_id), None)
        item["thread"] = thread
        found.append(item)
    return {
        "kind": Kind.MESSAGES.value,
        "notifications": found,
        "message_notification_count": len(unread(data.notifications, Kind.MESSAGES)),
    }


def _named(notes: list[AulaNotification]) -> tuple[int, date | None] | None:
    """The event an item's notifications name, by its id and the day of the occurrence they name."""
    event_id = ids_of(notes).event_id
    return None if event_id is None else (event_id, occurrence_of(notes))


async def _events(
    hass: HomeAssistant, entry: AulaConfigEntry, named: set[tuple[int, date | None]]
) -> dict[tuple[int, date | None], dict[str, Any]]:
    """The events `named`, each read alone from Aula, of the occurrence its notification names,
    only where it is not kept already; those kept that no unread notification names any more are
    forgotten, and one that cannot be read is left out, to be read again when asked."""
    kept = entry.runtime_data.unread_events
    notifications = entry.runtime_data.data_coordinator.data.notifications
    named_now = {_named(notes) for kind in Kind for notes in unread(notifications, kind).values()}
    for key in set(kept) - named_now:
        del kept[key]
    for event_id, occurrence in sorted(named - set(kept), key=lambda key: (key[0], key[1] or date.min)):
        try:
            kept[event_id, occurrence] = await family_actions.event(hass, entry.runtime_data, event_id, None, occurrence)
        except FamilyActionError:
            continue
    return kept


async def items(hass: HomeAssistant, entry: AulaConfigEntry, kind: Kind, rights: list[str]) -> dict[str, Any]:
    """The items of `kind` unread to the entry's guardian, in Aula's order, each told as far as
    `rights`, the user's, let it be: of each item its key, event type, time, Aula's ids and title, and the event, thread or vacation
    request it is about. The pictures of one album are one item, with how many are unseen and the
    album's title where the albums are held; the albums are never read for it. Of the messages,
    the threads are unread by their own read mark, and how many notifications of messages are
    unread is told apart.

    An event is read alone from Aula, of the occurrence its invitation names, once while an unread
    notification names it, and kept in memory until none does or it is changed through Aula
    Connect; one that cannot be read is told as None.
    """
    runtime = entry.runtime_data
    data = runtime.data_coordinator.data
    if kind is Kind.MESSAGES:
        return _messages(hass, entry, rights)
    unread_items = unread(data.notifications, kind)
    held = runtime.albums_coordinator
    albums = {album.id: album for album in held.data} if "gallery_read" in rights and held.read_at is not None else {}
    events = await _events(hass, entry, {key for notes in unread_items.values() if (key := _named(notes)) is not None})
    found = list[dict[str, Any]]()
    for key, notes in unread_items.items():
        ids = ids_of(notes)
        item = _item(key, item_event_type(notes[0]), _time(notes), ids, title_of(notes))
        if (named := _named(notes)) is not None:
            item["event"] = events.get(named)
            item["occurrence"] = None if named[1] is None else named[1].isoformat()
        if kind is Kind.POSTS and "news_read" not in rights:
            item["title"] = None
        if kind is Kind.PICTURES:
            album = albums.get(ids.album_id) if ids.album_id is not None else None
            item["title"] = None if album is None else album.title
            item["unseen_count"] = unseen_count(notes)
        if kind is Kind.PRESENCE:
            request = next((each for each in data.vacation_requests if each.response_id == ids.vacation_request_id), None)
            item["vacation_request"] = None if request is None else _request(request)
        found.append(item)
    return {"kind": kind.value, "notifications": found, "message_notification_count": None}


def _badged(notes: Sequence[AulaNotification], areas: set[NotificationArea], before: datetime | None = None) -> bool:
    """Whether a badge in `areas` is among `notes`; only one Aula notified before `before`, where given."""
    return any(
        note.notification_type == NotificationType.BADGE
        and note.area in areas
        and (before is None or note.triggered is None or dt_util.as_utc(note.triggered) < before)
        for note in notes
    )


def cleared(hass: HomeAssistant, runtime: AulaRuntimeData, modules: Sequence[NotificationModule], before: datetime) -> family_actions.Check:
    """Whether Aula's notifications, read anew, have no badge Aula notified before `before` in
    `modules`, parts of Aula."""
    areas = {area for module in modules for area in CLEARED[module]}

    async def check() -> bool:
        return not _badged(await family_actions.fresh_notifications(hass, runtime), areas, before)

    return check


async def prepare_clear(hass: HomeAssistant, runtime: AulaRuntimeData, kind: Kind | None) -> family_actions.Prepared[None]:
    """Tell Aula to clear the guardian's badge notifications of the part of Aula `kind` is in, or
    of every part that has one unread, as Aula's "clear notifications from" does, once; it answers
    how many unread items of each kind that cleared, among the notifications last read, and, where
    the messages were cleared, how many threads stay unread by their own read mark. Where every
    part is asked for and none has one unread, nothing is sent. The entry reads its notifications
    again after, through `runtime`, its runtime data, captured once.

    Raises:
        NotSupportedError: Aula clears the notifications of `kind` with none of its parts.
    """
    if kind is not None and kind not in MODULES:
        raise NotSupportedError("not_cleared", f"Aula clears no notifications of {kind.value} at once", {"kind": kind.value})
    data = runtime.data_coordinator.data
    every = {each: list(unread(data.notifications, each).values()) for each in Kind}
    if kind is None:
        modules = [module for module, areas in CLEARED.items() if any(_badged(item, set(areas)) for items in every.values() for item in items)]
    else:
        modules = [MODULES[kind]]
    areas = {area for module in modules for area in CLEARED[module]}
    counts = {each.value: sum(1 for item in items if _badged(item, areas)) for each, items in every.items()}
    answer: dict[str, Any] = {"cleared": [{"kind": name, "count": count} for name, count in counts.items() if count], "threads_unread": None}

    async def finish(changed: family_actions.Changed[None]) -> dict[str, Any]:
        if NotificationModule.MESSAGES not in modules:
            return changed.answer(**answer)
        return changed.answer(**{**answer, "threads_unread": len(unread_threads(data.message_threads))})

    def after(_: family_actions.Changed[None]) -> None:
        runtime.data_coordinator.async_read_soon(NOTIFICATIONS)

    send = (lambda: runtime.client.clear_notifications(modules)) if modules else None
    before = dt_util.utcnow()
    baseline = family_actions.Baseline[None](
        {"modules": [module.value for module in modules], "before": before.isoformat()},
        lambda kept: cleared(hass, runtime, [NotificationModule(module) for module in kept["modules"]], _utc(kept["before"])),
    )
    return family_actions.Prepared(cleared(hass, runtime, modules, before), send, finish, answer, baseline=baseline, after=after)


def _utc(value: str) -> datetime:
    """The time `value` tells in ISO text, kept as written."""
    return dt_util.as_utc(datetime.fromisoformat(value))
