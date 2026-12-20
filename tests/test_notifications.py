"""Tests of what Aula's notifications leave unread, and the ids and times they name."""

from __future__ import annotations

from typing import Any

from aula_connect.api.models.aula_notification_models import (
    NotificationArea,
    NotificationType,
    AulaEventCancelledNoReasonNotification,
    AulaFileScanFailedExternalSecureFileNotification,
    AulaInvitedToParentalMeetingNotification,
    AulaMediaWasReportedNotification,
    AulaNewOrUpdatedSecureDocumentNotification,
    AulaPostWasDeletedNotification,
    AulaSubstituteAddedNotification,
    AulaTaggedInMediaNotification,
)

from custom_components.aula_connect.enums import snake_case
from custom_components.aula_connect.notifications import (
    EVENT_TYPES,
    EventNotified,
    event_notified,
    ids_of,
    title_of,
    unread_pictures,
)

from .test_calendars import at


def _note(kind: type[Any], notification_id: str, area: str = "", **fields: Any) -> Any:
    known = NotificationArea(area) if area else None
    return kind(notification_id=notification_id, notification_area=known, notification_type=NotificationType.BADGE, **fields)


def test_every_event_type_is_named_once_in_snake_case() -> None:
    assert snake_case("FileScanFailedOtpInboxMessage") == "file_scan_failed_otp_inbox_message"
    assert {"new_media", "invited_to_parental_meeting", "substitute_added", "vacation_response_required"} <= set(EVENT_TYPES)
    assert len(EVENT_TYPES) == len(set(EVENT_TYPES)) == 62


def test_a_picture_tagged_is_unseen_by_the_id_its_notification_names() -> None:
    tagged = _note(AulaTaggedInMediaNotification, "TaggedInMedia:12-345:Badge", "Gallery")
    assert unread_pictures([tagged]).media == frozenset({345})


def test_the_ids_of_documents_and_pictures_reported_are_read_from_their_models() -> None:
    document = _note(AulaNewOrUpdatedSecureDocumentNotification, "d:1", document_id=7)
    refused = _note(AulaFileScanFailedExternalSecureFileNotification, "d:2", document_id=8)
    reported = _note(AulaMediaWasReportedNotification, "m:1", media_id=9)
    assert (ids_of([document]).document_id, ids_of([refused, document]).document_id) == (7, 8)
    assert ids_of([reported]).media_ids == (9,)


def test_what_a_calendar_notification_tells_of_its_event_is_read_from_its_model() -> None:
    meeting = _note(AulaInvitedToParentalMeetingNotification, "c:1", title="Forældremøde", start_datetime=at(30, 17), end_datetime=at(30, 19))
    cancelled = _note(AulaEventCancelledNoReasonNotification, "c:2", title="Udflugt", start_datetime=at(29, 8))
    substitute = _note(AulaSubstituteAddedNotification, "c:3", title="Dansk")
    deleted = _note(AulaPostWasDeletedNotification, "p:1", title="Slettet")
    assert event_notified([meeting]) == EventNotified("Forældremøde", at(30, 17), at(30, 19))
    assert event_notified([cancelled]) == EventNotified("Udflugt", at(29, 8))
    assert event_notified([substitute]) == EventNotified("Dansk")
    assert event_notified([deleted]) == EventNotified()


def test_a_deleted_post_is_titled_by_the_post_s_title_its_notification_tells() -> None:
    deleted = _note(AulaPostWasDeletedNotification, "p:1", "Posts", title="Slettet", post_title="Juleklip")
    assert title_of([deleted]) == "Juleklip"
