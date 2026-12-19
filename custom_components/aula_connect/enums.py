"""The values of the API's enums, each mapped from the library's or Aula's by a table of its own,
so that a name changed in the library, or a value Aula adds, changes nothing a client reads.

A value a table lacks is `other` where only the integration sends it; a way home or a repeat a table
lacks is none, and the plan naming it is sent locked, so that no client saves over it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aula_connect.api.models.aula_message_thread_models import AulaAttachmentKind, AulaMessageType
from aula_connect.api.models.constants import AulaCalendarEventType, AulaWeeklyPlanTaskType
from aula_connect.api.models.module import AulaPresenceActivityType, AulaRepeatPattern, AulaSickReportRoute

OTHER = "other"
"""What a value an open enum's table lacks is sent as."""

UNKNOWN = "unknown"
"""What a value from Aula that Aula Connect does not know is sent as."""

LESSON_STATUS: Mapping[str, str] = {
    "": "normal",
    "normal": "normal",
    "substitute": "substitute",
    "cancelled": "cancelled",
    "absent": "absent",
    "tobedeleted": "to_be_deleted",
    "willbeupdated": "will_be_updated",
}
"""Aula's lesson statuses by their name without underscores, case-folded, as the API names them."""


def lesson_status(raw: str | None) -> str:
    """Aula's status of a lesson as the API names it; unknown for one it does not know."""
    return LESSON_STATUS.get((raw or "").replace("_", "").casefold(), UNKNOWN)


def lesson_held(status: str) -> bool | None:
    """Whether a lesson of the API's `status` is held: all are but a cancelled one, as Aula's web
    app draws only that one as deleted; None for an unknown status."""
    return None if status == UNKNOWN else status != "cancelled"


SICK_ROUTE: Mapping[str, str] = {
    AulaSickReportRoute.AULA: "aula",
    AulaSickReportRoute.TABULEX: "tabulex",
    AulaSickReportRoute.NONE: "none",
}
"""Where a child is reported sick, by the library's value."""

TASK_TYPE: Mapping[str, str] = {AulaWeeklyPlanTaskType.TASK: "task", AulaWeeklyPlanTaskType.COMMENT: "comment"}
"""A weekly plan task's kind, by Aula's value."""

CALENDAR_EVENT_TYPE: Mapping[str, str] = {
    AulaCalendarEventType.EVENT: "event",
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
"""A calendar event's kind, by Aula's value; a lesson is no event."""

EVENT_ANSWER: Mapping[str, str] = {"waiting": "waiting", "accepted": "accepted", "declined": "declined", "tentative": "tentative"}
"""A guardian's answer to an invitation as read, by Aula's value."""

MESSAGE_KIND: Mapping[str, str] = {
    AulaMessageType.MESSAGE: "message",
    AulaMessageType.MESSAGE_EDITED: "message_edited",
    AulaMessageType.MESSAGE_DELETED: "message_deleted",
    AulaMessageType.AUTO_REPLY: "auto_reply",
    AulaMessageType.RECIPIENTS_ADDED: "recipients_added",
    AulaMessageType.RECIPIENTS_REMOVED: "recipients_removed",
}
"""What a message in a thread is, by Aula's value."""

ATTACHMENT_KIND: Mapping[str, str] = {
    AulaAttachmentKind.FILE: "file",
    AulaAttachmentKind.MEDIA: "media",
    AulaAttachmentKind.LINK: "link",
    AulaAttachmentKind.DOCUMENT: "document",
}
"""What is attached to a message, by the library's value."""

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


def mapped(table: Mapping[Any, str], value: object) -> str:
    """`value` as the API names it in `table`; `other` where the table lacks it."""
    return table.get(value, OTHER)
