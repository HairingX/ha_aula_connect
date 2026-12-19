"""The binary sensors of an Aula login: what is unread of messages, pictures, the calendar, posts and presence,
and for each child whether it has school today and tomorrow, and a vacation request to answer."""

from datetime import datetime, timedelta

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.core import HomeAssistant
from typing import Any, List
import logging

from .child_day import UNKNOWN, DayInputs, child_day, pending_requests
from .entity import AulaChildDayEntity, AulaChildSchoolEntity, AulaEntityBase, async_add_child_entities
from .aula_data_coordinator import MESSAGE_THREADS, NOTIFICATIONS, AulaDataCoordinator, AulaDataCoordinatorData
from .rights import shares
from .aula_data import AulaConfigEntry, AulaRuntimeData
from .notifications import (
    EventNotified,
    Kind,
    alerted,
    event_notified,
    first_of,
    first_thing,
    post_title,
    unread,
    unread_post_items,
    unread_posts,
    unread_threads,
    vacation_request,
)
from aula_connect.api.module import AulaChildProfile, AulaMessageThread

_LOGGER = logging.getLogger(__name__)

# The entities read what the coordinators fetched, so updating them never waits on Aula.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: AulaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Add the login's unread message, gallery, calendar, post and presence binary sensors where the
    login shares what is unread, and each child's school day and vacation request."""
    coordinator = entry.runtime_data.data_coordinator
    if shares(entry, "unread"):
        async_add_entities([
            AulaUnreadMessageBinarySensor(coordinator),
            AulaUnreadGalleryBinarySensor(coordinator),
            AulaUnreadCalendarEventBinarySensor(coordinator),
            AulaUnreadPostBinarySensor(coordinator),
            AulaUnreadPresenceBinarySensor(coordinator),
        ])
    runtime = entry.runtime_data

    def create(child: AulaChildProfile) -> List[BinarySensorEntity]:
        return [
            AulaSchoolDayBinarySensor(runtime, child, days_ahead=0),
            AulaSchoolDayBinarySensor(runtime, child, days_ahead=1),
            AulaVacationRequestBinarySensor(runtime, "vacation_request", child),
        ]

    async_add_child_entities(entry, async_add_entities, create)


class AulaSchoolDayBinarySensor(AulaChildSchoolEntity, BinarySensorEntity):
    """Whether a child's date today, or tomorrow, is a school day, and when its lessons start and
    end; unknown where the kind of the date is not known."""

    def __init__(self, runtime: AulaRuntimeData, child: AulaChildProfile, days_ahead: int) -> None:
        self._days_ahead = days_ahead
        super().__init__(runtime, "school_tomorrow" if days_ahead else "school_today", child)

    def _set_values(self, inputs: DayInputs) -> None:
        day = child_day(inputs, inputs.today + timedelta(days=self._days_ahead))
        kind = day["kind"]
        school = day["school"]
        self._attr_is_on = None if kind in (None, UNKNOWN) else kind == "school"
        start = end = None
        if kind == "school" and school is not None:
            start, end = school["start"], school["end"]
        self._attr_extra_state_attributes = {
            "start": None if start is None else datetime.fromisoformat(start),
            "end": None if end is None else datetime.fromisoformat(end),
        }


class AulaVacationRequestBinarySensor(AulaChildDayEntity, BinarySensorEntity):
    """Whether a child's institution waits for an answer to a vacation request, with how many and the first deadline."""

    def _set_values(self, inputs: DayInputs) -> None:
        pending = pending_requests(inputs)
        waiting = [
            read.request
            for read in inputs.requests or ()
            if read.request.child_id == inputs.child.id and read.request.missing_answer and read.request.answerable(inputs.today)
        ]
        deadlines = [request.response_deadline for request in waiting if request.response_deadline is not None]
        self._attr_is_on = None if pending is None else pending > 0
        self._attr_extra_state_attributes = {
            "count": pending,
            "deadline": min(deadlines) if deadlines else None,
        }


class AulaUnreadGalleryBinarySensor(AulaEntityBase[None], BinarySensorEntity):
    """Whether Aula's gallery and albums have anything unseen, with how many albums, and pictures
    outside one, have."""

    _reads = NOTIFICATIONS

    def __init__(self, coordinator: AulaDataCoordinator):
        super().__init__(coordinator, name="unread_gallery", context=None)
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: None) -> None:
        total = len(unread(data.notifications, Kind.PICTURES))
        self._attr_is_on = total > 0
        self._attr_icon = "mdi:image-album"
        self._attr_extra_state_attributes = {"total": total}


class AulaUnreadCalendarEventBinarySensor(AulaEntityBase[None], BinarySensorEntity):
    """Whether Aula's calendar has anything unread, with how much and the first unread, one with an alert before others."""

    _reads = NOTIFICATIONS

    def __init__(self, coordinator: AulaDataCoordinator):
        super().__init__(coordinator, name="unread_calendar", context=None)
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: None) -> None:
        total = len(unread(data.notifications, Kind.CALENDAR))
        first = first_thing(data.notifications, Kind.CALENDAR)
        told = event_notified(first) if first else EventNotified()
        self._attr_is_on = total > 0
        self._attr_icon = "mdi:calendar-badge"
        self._attr_extra_state_attributes = {
            "total": total,
            "alert": alerted(first or []),
            "all_day": told.all_day,
            "end_datetime": told.end,
            "start_datetime": told.start,
            "title": told.title,
        }


class AulaUnreadMessageBinarySensor(AulaEntityBase[None], BinarySensorEntity):
    """Whether the login has unread message threads, with the first, an unmuted one before others."""

    _reads = MESSAGE_THREADS
    _unrecorded_attributes = frozenset({"text"})

    def __init__(self, coordinator: AulaDataCoordinator):
        super().__init__(coordinator, name="unread_message", context=None)
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context:None) -> None:
        self._attr_is_on = False
        unread_ids = unread_threads(data.message_threads)
        total = len(unread_ids)
        first: AulaMessageThread|None = None
        for thread in data.message_threads:
            if thread.id in unread_ids:
                if not first: first = thread
                elif first.muted and not thread.muted: first = thread

        self._attr_is_on = first is not None
        self._attr_icon = 'mdi:message-badge'
        attributes = dict[str, Any]()
        attributes["total"] = total
        attributes["subject"] = None
        attributes["sensitive"] = False
        attributes["muted"] = False
        attributes["marked"] = False
        attributes["recipients"] = None
        attributes["timestamp"] = None
        attributes["text"] = None
        if first is not None and self._shares("messages_read"):
            attributes["subject"] = first.subject
            attributes["sensitive"] = first.sensitive
            attributes["muted"] = first.muted
            attributes["marked"] = first.marked
            recipients = [rec.answer_directly_name for rec in first.recipients]
            if first.extra_recipients_count > 0:
                recipients.append(f"+{first.extra_recipients_count}")
            attributes["recipients"] = ", ".join(recipients)
            latestmsg = first.latest_message
            if latestmsg is not None:
                attributes["timestamp"] = latestmsg.send_datetime
                text = latestmsg.text
                html = None if text is None else text.html
                attributes["text"] = html
            # Aula gives a sensitive message no subject and no text.
            if first.sensitive:

                attributes["subject"] = "Sensitive"
                attributes["text"] = "This message is sensitive. Please log into Aula to read it."
        self._attr_extra_state_attributes = attributes

class AulaUnreadPostBinarySensor(AulaEntityBase[None], BinarySensorEntity):
    """Whether posts are unread, with how many and the first unread, one with an alert before others."""

    _reads = NOTIFICATIONS

    def __init__(self, coordinator: AulaDataCoordinator):
        super().__init__(coordinator, name="unread_post", context=None)
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: None) -> None:
        total = len(unread_posts(data.notifications))
        first = first_of(unread_post_items(data.notifications))
        shown = first is not None and self._shares("news_read")
        self._attr_is_on = total > 0
        self._attr_icon = "mdi:bulletin-board"
        self._attr_extra_state_attributes = {
            "total": total,
            "alert": alerted(first) if first and shown else False,
            "title": post_title(first) if first and shown else None,
        }


class AulaUnreadPresenceBinarySensor(AulaEntityBase[None], BinarySensorEntity):
    """Whether Aula's presence has anything unread, such as a vacation request, with how much and
    the first unread, one with an alert before others."""

    _reads = NOTIFICATIONS

    def __init__(self, coordinator: AulaDataCoordinator):
        super().__init__(coordinator, name="unread_presence", context=None)
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: None) -> None:
        total = len(unread(data.notifications, Kind.PRESENCE))
        first = first_thing(data.notifications, Kind.PRESENCE)
        request = vacation_request(first) if first else None
        self._attr_is_on = total > 0
        self._attr_icon = "mdi:calendar-multiselect"
        self._attr_extra_state_attributes = {
            "total": total,
            "alert": alerted(first or []),
            "title": request.vacation_request_name if request else None,
            "text": request.message_text if request else None,
            "start_datetime": request.start_datetime if request else None,
            "end_datetime": request.end_datetime if request else None,
        }
