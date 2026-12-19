"""What Aula's notifications leave unread, by kind, read from the library's model of each.

Unread is the only thing a notification tells: an item is unread while Aula has a badge of it, as
Aula counts only badges; an alert alone, which can outlive its badge, is not. A badge and an alert
of the same item - twins, which share the first two parts of their ids - are one item. A thread is
the one exception: it is unread by its own read mark.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from aula_connect.api.models.aula_notification_models import (
    AulaAdministrationNotification,
    AulaAlbumNotification,
    AulaAlbumSharedNotification,
    AulaDocumentNotification,
    AulaEventCancelledBySomeoneElseNotification,
    AulaEventCancelledNoReasonNotification,
    AulaEventChangedBySomeoneElseNotification,
    AulaEventChangedNoResponseRequiredNotification,
    AulaEventChangedResponseRequiredNotification,
    AulaFileScanFailedAlbumNotification,
    AulaFileScanFailedCommonFileNotification,
    AulaFileScanFailedCommonInboxMessageNotification,
    AulaFileScanFailedEventNotification,
    AulaFileScanFailedEventOccurrenceExceptionNotification,
    AulaFileScanFailedExternalSecureFileNotification,
    AulaFileScanFailedInternalSecureDocumentNotification,
    AulaFileScanFailedPostNotification,
    AulaFileScanFailedPrivateInboxMessageNotification,
    AulaGalleryNotification,
    AulaInvitedToEventResponseRequiredNotification,
    AulaInvitedToExceptionEventNotification,
    AulaInvitedToParentalMeetingNotification,
    AulaInvitedToPerformanceMeetingNotification,
    AulaInvitedToRepeatingEventNotification,
    AulaInvitedToSchoolHomeMeetingNotification,
    AulaInvitedToSingleOccurrenceOfEventNotification,
    AulaLessonNoteChangedNotification,
    AulaLostRoomBecauseOfExternalSchedulingNotification,
    AulaMediaWasReportedNotification,
    AulaMessageNotification,
    AulaNewOrUpdatedSecureDocumentNotification,
    AulaNotification,
    AulaPostNotification,
    AulaPostWasDeletedNotification,
    AulaPostWasRemovedFromGroupByAdminNotification,
    AulaPostWasReportedNotification,
    AulaResourceReservationDeclinedNotification,
    AulaSingleOccurrenceEventCancelledNoReasonNotification,
    AulaSomeoneElseRemovedYourResponseToEventNotification,
    AulaSomeoneElseRespondedToEventNotification,
    AulaSubstituteAddedNotification,
    AulaTaggedInMediaNotification,
    AulaVacationResponseRequiredNotification,
    NotificationArea,
    NotificationEventType,
    NotificationType,
)
from aula_connect.api.models.module import AulaMessageThread

from .const import INSTITUTION_ZONE
from .enums import OTHER


class Kind(StrEnum):
    """A kind of what Aula notifies of: one of Aula's areas, its Gallery and Album areas one kind."""

    CALENDAR = "calendar"
    SCHEDULE = "schedule"
    PRESENCE = "presence"
    MESSAGES = "messages"
    POSTS = "posts"
    PICTURES = "pictures"
    DOCUMENTS = "documents"
    ADMINISTRATION = "administration"
    FILE_SCANNING = "file_scanning"


AREAS: Mapping[Kind, frozenset[NotificationArea]] = {
    Kind.CALENDAR: frozenset({NotificationArea.CALENDAR}),
    Kind.SCHEDULE: frozenset({NotificationArea.SCHEDULE}),
    Kind.PRESENCE: frozenset({NotificationArea.PRESENCE}),
    Kind.MESSAGES: frozenset({NotificationArea.MESSAGES}),
    Kind.POSTS: frozenset({NotificationArea.POSTS}),
    Kind.PICTURES: frozenset({NotificationArea.GALLERY, NotificationArea.ALBUM}),
    Kind.DOCUMENTS: frozenset({NotificationArea.DOCUMENTS}),
    Kind.ADMINISTRATION: frozenset({NotificationArea.ADMINISTRATION}),
    Kind.FILE_SCANNING: frozenset({NotificationArea.FILE_SCANNING}),
}
"""The areas Aula sends the notifications of each kind from."""


def kind_of(notification: AulaNotification) -> Kind | None:
    """The kind of a notification, by the area Aula sent it from; None for an area not known."""
    area = notification.area
    return next((kind for kind, areas in AREAS.items() if area in areas), None)


def snake_case(name: str) -> str:
    """Aula's name of an event type in snake case, such as `new_media` for `NewMedia`."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


EVENT_TYPES: list[str] = list(dict.fromkeys(snake_case(event_type.value) for event_type in NotificationEventType))
"""Every event type Aula's web app knows, in snake case."""


def event_type_of(notification: AulaNotification) -> str | None:
    """The notification's event type in snake case; None for one not known."""
    event_type = notification.event_type
    return None if event_type is None else snake_case(event_type.value)


def item_event_type(notification: AulaNotification) -> str | None:
    """The notification's event type in snake case; `other` for one not known, None where Aula
    tells none."""
    if not notification.notification_event_type:
        return None
    return event_type_of(notification) or OTHER


def things(notifications: Iterable[AulaNotification], kind: Kind | None = None) -> dict[str, list[AulaNotification]]:
    """The items the notifications are about, of `kind` or of every kind, each by what its badge
    and its alert share, with its notifications, in Aula's order."""
    found: dict[str, list[AulaNotification]] = {}
    for notification in notifications:
        if kind is None or kind_of(notification) is kind:
            found.setdefault(notification.twin_key, []).append(notification)
    return found


def unread(notifications: Iterable[AulaNotification], kind: Kind) -> dict[str, list[AulaNotification]]:
    """The items of `kind` unread: those with a badge, as Aula counts only badges unread; an alert
    alone is not. The pictures of one album are one item, as Aula counts its gallery by album, by
    the key of the first; a picture whose notifications name no album is one alone."""
    found = {
        key: notes for key, notes in things(notifications, kind).items() if any(note.notification_type == NotificationType.BADGE for note in notes)
    }
    return _by_album(found) if kind is Kind.PICTURES else found


def _by_album(found: dict[str, list[AulaNotification]]) -> dict[str, list[AulaNotification]]:
    grouped: dict[str, list[AulaNotification]] = {}
    first: dict[int, str] = {}
    for key, notes in found.items():
        album_id = ids_of(notes).album_id
        if album_id is None:
            grouped[key] = list(notes)
        else:
            grouped.setdefault(first.setdefault(album_id, key), []).extend(notes)
    return grouped


_INVITATIONS = (
    AulaInvitedToEventResponseRequiredNotification,
    AulaInvitedToRepeatingEventNotification,
    AulaEventChangedResponseRequiredNotification,
    AulaInvitedToExceptionEventNotification,
    AulaInvitedToSingleOccurrenceOfEventNotification,
)
_MEETINGS = (
    AulaEventChangedNoResponseRequiredNotification,
    AulaInvitedToParentalMeetingNotification,
    AulaInvitedToSchoolHomeMeetingNotification,
    AulaInvitedToPerformanceMeetingNotification,
    AulaLostRoomBecauseOfExternalSchedulingNotification,
)
_CANCELLED = (
    AulaEventCancelledNoReasonNotification,
    AulaEventCancelledBySomeoneElseNotification,
    AulaSingleOccurrenceEventCancelledNoReasonNotification,
)
_ABOUT_AN_EVENT = (
    AulaSubstituteAddedNotification,
    AulaLessonNoteChangedNotification,
    AulaSomeoneElseRespondedToEventNotification,
    AulaSomeoneElseRemovedYourResponseToEventNotification,
    AulaEventChangedBySomeoneElseNotification,
    AulaResourceReservationDeclinedNotification,
    AulaFileScanFailedEventNotification,
    AulaFileScanFailedEventOccurrenceExceptionNotification,
)


@dataclass(frozen=True)
class NotifiedIds:
    """Aula's ids of what an item's notifications are about, each None where none of them names one."""

    child_id: int | None = None
    """The child's institution profile id."""
    event_id: int | None = None
    vacation_request_id: int | None = None
    """The vacation request's id, as Aula numbers the guardian's answer to it."""
    post_id: int | None = None
    thread_id: int | None = None
    album_id: int | None = None
    media_ids: tuple[int, ...] = field(default_factory=tuple[int, ...])
    common_file_id: int | None = None
    document_id: int | None = None


_OCCURRING = (
    *_INVITATIONS,
    AulaEventChangedNoResponseRequiredNotification,
    AulaInvitedToParentalMeetingNotification,
    AulaInvitedToSchoolHomeMeetingNotification,
    AulaInvitedToPerformanceMeetingNotification,
)
"""The notifications of an invitation, which name the occurrence of a repeating event they are about."""


def _occurrence(note: AulaNotification) -> datetime | None:
    return note.occurrence_datetime if isinstance(note, _OCCURRING) else None


def occurrence_of(notes: Sequence[AulaNotification]) -> date | None:
    """The local day of the occurrence of a repeating event an item's invitation is about, where
    its notifications name one."""
    found = _first(notes, _occurrence)
    return None if found is None else found.astimezone(INSTITUTION_ZONE).date()


def _event_id(note: AulaNotification) -> int | None:
    if isinstance(note, _INVITATIONS) or isinstance(note, _MEETINGS) or isinstance(note, _ABOUT_AN_EVENT):
        return note.event_id
    return None


def _post_id(note: AulaNotification) -> int | None:
    if isinstance(note, AulaPostNotification | AulaAdministrationNotification | AulaPostWasReportedNotification | AulaFileScanFailedPostNotification):
        return note.post_id
    return None


def _thread_id(note: AulaNotification) -> int | None:
    if isinstance(note, AulaMessageNotification | AulaFileScanFailedPrivateInboxMessageNotification | AulaFileScanFailedCommonInboxMessageNotification):
        return note.thread_id
    return None


def _album_id(note: AulaNotification) -> int | None:
    if isinstance(note, AulaAlbumNotification | AulaGalleryNotification | AulaAlbumSharedNotification | AulaFileScanFailedAlbumNotification):
        return note.album_id
    return None


def _media_ids(note: AulaNotification) -> list[int]:
    if isinstance(note, AulaGalleryNotification):
        return list(note.media_ids or [])
    media_id: int | None = None
    if isinstance(note, AulaTaggedInMediaNotification):
        media_id = note.tagged_media_id
    elif isinstance(note, AulaAlbumNotification | AulaAdministrationNotification | AulaMediaWasReportedNotification):
        media_id = note.media_id
    return [] if media_id is None else [media_id]


def _common_file_id(note: AulaNotification) -> int | None:
    if isinstance(note, AulaDocumentNotification | AulaFileScanFailedCommonFileNotification):
        return note.common_file_id
    return None


def _document_id(note: AulaNotification) -> int | None:
    if isinstance(
        note,
        AulaNewOrUpdatedSecureDocumentNotification
        | AulaFileScanFailedInternalSecureDocumentNotification
        | AulaFileScanFailedExternalSecureFileNotification,
    ):
        return note.document_id
    return None


def _vacation_request_id(note: AulaNotification) -> int | None:
    return note.vacation_registration_response_id if isinstance(note, AulaVacationResponseRequiredNotification) else None


def _first[T](notes: Sequence[AulaNotification], read: Callable[[AulaNotification], T | None]) -> T | None:
    return next((found for note in notes if (found := read(note)) is not None), None)


def _child_id(note: AulaNotification) -> int | None:
    return note.related_child_institution_profile_id


def ids_of(notes: Sequence[AulaNotification]) -> NotifiedIds:
    """Aula's ids of what the notifications of one or more items are about: of each kind the first
    any of them names, and every picture or video any of them names."""
    return NotifiedIds(
        child_id=_first(notes, _child_id),
        event_id=_first(notes, _event_id),
        vacation_request_id=_first(notes, _vacation_request_id),
        post_id=_first(notes, _post_id),
        thread_id=_first(notes, _thread_id),
        album_id=_first(notes, _album_id),
        media_ids=tuple(dict.fromkeys(media_id for note in notes for media_id in _media_ids(note))),
        common_file_id=_first(notes, _common_file_id),
        document_id=_first(notes, _document_id),
    )


def unread_post_items(notifications: Iterable[AulaNotification]) -> list[list[AulaNotification]]:
    """The notifications of each unread item of the posts that names a post."""
    return [notes for notes in unread(notifications, Kind.POSTS).values() if ids_of(notes).post_id is not None]


def unread_posts(notifications: Iterable[AulaNotification]) -> frozenset[int]:
    """The ids of the posts the notifications leave unread."""
    return frozenset(post_id for notes in unread_post_items(notifications) if (post_id := ids_of(notes).post_id) is not None)


@dataclass(frozen=True)
class UnreadPictures:
    """The pictures and videos the notifications leave unseen, and the albums they are in."""

    media: frozenset[int]
    """Every picture and video unseen, by its id."""
    albums: Mapping[int, frozenset[int]]
    """Each album the notifications name, with its pictures and videos unseen; an album notified
    without them has none."""


def unread_pictures(notifications: Iterable[AulaNotification]) -> UnreadPictures:
    """The pictures and videos the notifications of Aula's gallery and albums leave unseen."""
    media = set[int]()
    albums: dict[int, set[int]] = {}
    for notes in unread(notifications, Kind.PICTURES).values():
        ids = ids_of(notes)
        media.update(ids.media_ids)
        if ids.album_id is not None:
            albums.setdefault(ids.album_id, set[int]()).update(ids.media_ids)
    return UnreadPictures(frozenset(media), {album: frozenset(found) for album, found in albums.items()})


def unseen_count(notes: Iterable[AulaNotification]) -> int:
    """How many pictures and videos an item of the pictures leaves unseen: those its notifications
    name, and one where they name none."""
    return max(len(ids_of(list(notes)).media_ids), 1)


def unread_counts(notifications: Sequence[AulaNotification], threads: Iterable[AulaMessageThread]) -> dict[str, int]:
    """How many are unread of each kind, by its name: the posts once per post, an item naming no
    post not counted; the pictures by the pictures and videos unseen; the threads by their own read
    mark; every other kind per item."""
    counts = {kind.value: len(unread(notifications, kind)) for kind in Kind}
    counts[Kind.POSTS.value] = len(unread_posts(notifications))
    counts[Kind.PICTURES.value] = sum(unseen_count(notes) for notes in unread(notifications, Kind.PICTURES).values())
    counts[Kind.MESSAGES.value] = len(unread_threads(threads))
    return counts


def unread_vacation_requests(notifications: Iterable[AulaNotification]) -> frozenset[int]:
    """The ids of the guardian's answers to vacation requests the notifications leave unread."""
    return frozenset(
        request_id
        for notes in unread(notifications, Kind.PRESENCE).values()
        if (request_id := ids_of(notes).vacation_request_id) is not None
    )


def notified_threads(notifications: Iterable[AulaNotification]) -> frozenset[int]:
    """The ids of the threads Aula has a notification of a message in; whether a thread is unread is
    its own read mark's to tell."""
    return frozenset(
        thread_id for notes in unread(notifications, Kind.MESSAGES).values() if (thread_id := ids_of(notes).thread_id) is not None
    )


def unread_threads(threads: Iterable[AulaMessageThread]) -> frozenset[int]:
    """The ids of the threads unread by their own read mark."""
    return frozenset(thread.id for thread in threads if not thread.read)


def first_thing(notifications: Iterable[AulaNotification], kind: Kind) -> list[AulaNotification] | None:
    """The notifications of the first item of `kind` unread, as `first_of` picks it."""
    return first_of(unread(notifications, kind).values())


def first_of(items: Iterable[list[AulaNotification]]) -> list[AulaNotification] | None:
    """The notifications of the first of `items`, one that also has an alert before one that has
    none; None where there is none."""
    found = list(items)
    return next((notes for notes in found if alerted(notes)), found[0] if found else None)


def alerted(notes: Iterable[AulaNotification]) -> bool:
    """Whether any of an item's notifications is an alert."""
    return any(note.notification_type == NotificationType.ALERT for note in notes)


@dataclass(frozen=True)
class EventNotified:
    """What the notifications of a calendar event tell of it, each None where none of them does."""

    title: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    all_day: bool | None = None


def _event_notified(note: AulaNotification) -> EventNotified | None:
    if isinstance(note, _INVITATIONS):
        return EventNotified(note.title, note.start_datetime, note.end_datetime, note.is_all_day_event)
    if isinstance(note, _MEETINGS):
        return EventNotified(note.title, note.start_datetime, note.end_datetime)
    if isinstance(note, _CANCELLED) or isinstance(note, AulaResourceReservationDeclinedNotification):
        return EventNotified(note.title, note.start_datetime)
    if isinstance(note, _ABOUT_AN_EVENT):
        return EventNotified(note.title)
    return None


def event_notified(notes: Sequence[AulaNotification]) -> EventNotified:
    """What an item's notifications tell of the calendar event it is about."""
    return _first(notes, _event_notified) or EventNotified()


def _post_title(note: AulaNotification) -> str | None:
    if isinstance(note, AulaPostNotification):
        return note.title
    if isinstance(note, AulaPostWasDeletedNotification | AulaPostWasRemovedFromGroupByAdminNotification):
        return note.post_title
    return None


def post_title(notes: Sequence[AulaNotification]) -> str | None:
    """The title of the post an item's notifications are about, where Aula sent one."""
    return _first(notes, _post_title)


def _request_name(note: AulaNotification) -> str | None:
    return note.vacation_request_name if isinstance(note, AulaVacationResponseRequiredNotification) else None


def title_of(notes: Sequence[AulaNotification]) -> str | None:
    """What an item's notifications call what it is about, where Aula sent it: a post's or an
    event's title, or a vacation request's name."""
    return _first(notes, _post_title) or event_notified(notes).title or _first(notes, _request_name)


def vacation_request(notes: Sequence[AulaNotification]) -> AulaVacationResponseRequiredNotification | None:
    """The notification of a vacation request to answer among an item's; None where it is none."""
    return next((note for note in notes if isinstance(note, AulaVacationResponseRequiredNotification)), None)


def about_post(notifications: Iterable[AulaNotification], post_id: int) -> list[AulaNotification]:
    """The notifications that leave the post `post_id` unread."""
    return [note for notes in things(notifications, Kind.POSTS).values() if ids_of(notes).post_id == post_id for note in notes]


def about_thread(notifications: Iterable[AulaNotification], thread_id: int) -> list[AulaNotification]:
    """The notifications of messages in the thread `thread_id`."""
    return [note for notes in things(notifications, Kind.MESSAGES).values() if ids_of(notes).thread_id == thread_id for note in notes]
