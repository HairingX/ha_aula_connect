"""The values of the API's enums, each mapped from the library's by a table keyed by the library's
own enum, so that a name changed in the library, or a value Aula adds, changes nothing a client
reads.

A value from Aula that the library does not know is read as `AulaUnknown`, and sent as `unknown`.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from pathlib import PurePosixPath
import re
from typing import Any

from aula_connect import AulaUnknown
from aula_connect.api.models.aula_message_thread_models import AulaAttachmentKind, AulaMessageType
from aula_connect.api.models.constants import AulaCalendarEventType, AulaWeeklyPlanTaskType
from aula_connect.api.models.module import (
    AulaEventResponse,
    AulaLessonStatus,
    AulaMediaType,
    AulaOpeningHoursType,
    AulaPresenceActivityType,
    AulaRepeatPattern,
    AulaSickReportRoute,
    NotificationEventType,
)
from yarl import URL

UNKNOWN = "unknown"
"""What a value from Aula that Aula Connect does not know is sent as."""

LESSON_STATUS: Mapping[AulaLessonStatus, str] = {
    AulaLessonStatus.NORMAL: "normal",
    AulaLessonStatus.SUBSTITUTE: "substitute",
    AulaLessonStatus.CANCELLED: "cancelled",
    AulaLessonStatus.ABSENT: "absent",
    AulaLessonStatus.TO_BE_DELETED: "to_be_deleted",
    AulaLessonStatus.WILL_BE_UPDATED: "will_be_updated",
}
"""Aula's lesson statuses, as the API names them."""

HOURS_KIND: Mapping[AulaOpeningHoursType, str] = {
    AulaOpeningHoursType.GENERAL_OPENING_HOURS: "general",
    AulaOpeningHoursType.SPECIFIC_OPENING_HOURS: "specific",
    AulaOpeningHoursType.DEFAULT_OPENING_HOURS: "default",
}
"""Aula's kinds of opening hours, as the API names them; a closed day is a closure."""

SICK_ROUTE: Mapping[AulaSickReportRoute, str] = {
    AulaSickReportRoute.AULA: "aula",
    AulaSickReportRoute.TABULEX: "tabulex",
    AulaSickReportRoute.NONE: "none",
}
"""Where a child is reported sick, by the library's value."""

TASK_TYPE: Mapping[AulaWeeklyPlanTaskType, str] = {AulaWeeklyPlanTaskType.TASK: "task", AulaWeeklyPlanTaskType.COMMENT: "comment"}
"""A weekly plan task's kind, by Aula's value."""

CALENDAR_EVENT_TYPE: Mapping[AulaCalendarEventType, str] = {
    AulaCalendarEventType.EVENT: "event",
    AulaCalendarEventType.LESSON: "lesson",
    AulaCalendarEventType.HOLIDAY: "holiday",
    AulaCalendarEventType.PRESENCE_HOLIDAY: "presence_holiday",
    AulaCalendarEventType.BIRTHDAY: "birthday",
    AulaCalendarEventType.OTHER: "other",
    AulaCalendarEventType.EXCURSION: "excursion",
    AulaCalendarEventType.SCHOOL_HOME_MEETING: "school_home_meeting",
    AulaCalendarEventType.PARENTAL_MEETING: "parental_meeting",
    AulaCalendarEventType.PERFORMANCE_MEETING: "performance_meeting",
    AulaCalendarEventType.VACATION_REGISTRATION: "vacation_registration",
}
"""A calendar event's kind, by Aula's value; `other` is a kind of Aula's own."""

EVENT_ANSWER: Mapping[AulaEventResponse, str] = {
    AulaEventResponse.WAITING: "waiting",
    AulaEventResponse.ACCEPTED: "accepted",
    AulaEventResponse.DECLINED: "declined",
    AulaEventResponse.TENTATIVE: "tentative",
    AulaEventResponse.BLOCKED: "blocked",
}
"""A guardian's answer to an invitation as read, by Aula's value."""

MESSAGE_KIND: Mapping[AulaMessageType, str] = {
    AulaMessageType.MESSAGE: "message",
    AulaMessageType.MESSAGE_EDITED: "message_edited",
    AulaMessageType.MESSAGE_DELETED: "message_deleted",
    AulaMessageType.AUTO_REPLY: "auto_reply",
    AulaMessageType.RECIPIENTS_ADDED: "recipients_added",
    AulaMessageType.RECIPIENTS_REMOVED: "recipients_removed",
}
"""What a message in a thread is, by Aula's value."""

ATTACHMENT_KIND: Mapping[AulaAttachmentKind, str] = {
    AulaAttachmentKind.FILE: "file",
    AulaAttachmentKind.MEDIA: "media",
    AulaAttachmentKind.LINK: "link",
    AulaAttachmentKind.DOCUMENT: "document",
}
"""What is attached to a message, by the library's value."""

ATTACHMENT_FORMAT: Mapping[AulaMediaType, str] = {
    AulaMediaType.IMAGE: "picture",
    AulaMediaType.VIDEO: "video",
    AulaMediaType.SOUND: "sound",
    AulaMediaType.LINK: "file",
}
"""What a medium attached can be shown as, by Aula's value."""

FORMAT_OF_ENDING: Mapping[str, str] = {
    **dict.fromkeys((".jpg", ".jpeg", ".png", ".gif", ".webp"), "picture"),
    **dict.fromkeys((".mp4", ".m4v", ".mov", ".webm"), "video"),
    **dict.fromkeys((".mp3", ".m4a", ".aac", ".wav"), "sound"),
    ".pdf": "pdf",
}
"""What a file can be shown as, by the ending of its name; any other can only be saved."""


def snake_case(name: str) -> str:
    """Aula's name of an event type in snake case, such as `new_media` for `NewMedia`."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


EVENT_TYPE: Mapping[NotificationEventType, str] = {event_type: snake_case(event_type.value) for event_type in NotificationEventType}
"""What a notification tells of, by Aula's value, in snake case."""

EXIT_TYPE: Mapping[str, AulaPresenceActivityType] = {
    "picked_up_by": AulaPresenceActivityType.PICKED_UP_BY,
    "self_decider": AulaPresenceActivityType.SELF_DECIDER,
    "send_home": AulaPresenceActivityType.SEND_HOME,
    "go_home_with": AulaPresenceActivityType.GO_HOME_WITH,
}
"""Each way home a plan can name, a value a client sends, with the library's."""

EXIT_TYPE_OF: Mapping[AulaPresenceActivityType, str] = {kind: name for name, kind in EXIT_TYPE.items()}
"""Each way home the library tells, by the name the API gives it."""

REPEAT: Mapping[str, AulaRepeatPattern] = {
    "never": AulaRepeatPattern.NEVER,
    "weekly": AulaRepeatPattern.WEEKLY,
    "every_2_weeks": AulaRepeatPattern.EVERY_2_WEEKS,
}
"""Each way a plan can repeat, a value a client sends, with the library's."""

REPEAT_OF: Mapping[AulaRepeatPattern, str] = {pattern: name for name, pattern in REPEAT.items()}
"""Each way a plan repeats the library tells, by the name the API gives it."""

READ: Mapping[str, tuple[type[Enum], Mapping[Any, str]]] = {
    "lesson_status": (AulaLessonStatus, LESSON_STATUS),
    "hours_kind": (AulaOpeningHoursType, HOURS_KIND),
    "exit_type_read": (AulaPresenceActivityType, EXIT_TYPE_OF),
    "repeat_read": (AulaRepeatPattern, REPEAT_OF),
    "sick_route": (AulaSickReportRoute, SICK_ROUTE),
    "task_type": (AulaWeeklyPlanTaskType, TASK_TYPE),
    "calendar_event_type": (AulaCalendarEventType, CALENDAR_EVENT_TYPE),
    "event_type": (NotificationEventType, EVENT_TYPE),
    "event_answer_read": (AulaEventResponse, EVENT_ANSWER),
    "message_kind": (AulaMessageType, MESSAGE_KIND),
    "attachment_kind": (AulaAttachmentKind, ATTACHMENT_KIND),
    "attachment_format": (AulaMediaType, ATTACHMENT_FORMAT),
}
"""Each API enum read from the library, by its name, with the library's enum and its table."""


def mapped[E](table: Mapping[E, str], value: E | AulaUnknown) -> str:
    """`value` as the API names it in `table`; `unknown` for a value the library does not know."""
    return UNKNOWN if isinstance(value, AulaUnknown) else table.get(value, UNKNOWN)


def attachment_format(name: str, link: str | None, media_type: AulaMediaType | AulaUnknown | None) -> str:
    """What an attachment named `name` at Aula's `link` can be shown as: by what Aula tells the
    medium is, else by the ending of its name or of the link."""
    if media_type is not None:
        return mapped(ATTACHMENT_FORMAT, media_type)
    endings = (PurePosixPath(name).suffix.lower(), PurePosixPath(URL(link or "").path).suffix.lower())
    return next((FORMAT_OF_ENDING[ending] for ending in endings if ending in FORMAT_OF_ENDING), "file")


def lesson_status(status: AulaLessonStatus | AulaUnknown | None) -> str:
    """Aula's status of a lesson as the API names it: a lesson without one is normal."""
    return "normal" if status is None else mapped(LESSON_STATUS, status)


def lesson_held(status: str) -> bool | None:
    """Whether a lesson of the API's `status` is held: all are but a cancelled one, as Aula's web
    app draws only that one as deleted; None for an unknown status."""
    return None if status == UNKNOWN else status != "cancelled"
