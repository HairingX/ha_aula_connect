"""The events of an Aula login: one entity for each of Aula's areas, which fires once for each item
Aula notifies of, by Aula's own event type."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aula_data import AulaConfigEntry
from .aula_data_coordinator import NOTIFICATIONS, AulaDataCoordinator
from .devices import child_device_id
from .entity import device_info, told, unique_id
from .notification_events import NotificationEvents, Notified
from .enums import UNKNOWN
from .notifications import EVENT_TYPES, Kind, ids_of, post_title
from .rights import shares

# The entities read what the coordinators fetched, so updating them never waits on Aula.
PARALLEL_UPDATES = 0

READS = {Kind.MESSAGES: "messages_read", Kind.POSTS: "news_read", Kind.PICTURES: "gallery_read"}
"""The right to read each kind that has one of its own, which its events need shared."""


def has_events(entry: AulaConfigEntry, kind: Kind) -> bool:
    """Whether the entry tells the events of `kind`: where it shares what is unread, and reading
    the kind where that is a right of its own."""
    return shares(entry, "unread") and (kind not in READS or shares(entry, READS[kind]))


async def async_setup_entry(hass: HomeAssistant, entry: AulaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Add the login's event entity of each kind of Aula's notifications it tells."""
    runtime = entry.runtime_data
    async_add_entities(
        AulaNotificationEvent(runtime.data_coordinator, runtime.notification_events, kind) for kind in Kind if has_events(entry, kind)
    )


class AulaNotificationEvent(EventEntity):
    """Fires once for each item of one kind Aula notifies of, the badge and the alert of it as one,
    and once for the new pictures and videos of one album at a read.

    It tells Aula's ids of what it is about, and of a message only the thread's subject, of a post
    only its title: never a text.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_event_types = [*EVENT_TYPES, UNKNOWN]

    def __init__(self, coordinator: AulaDataCoordinator, events: NotificationEvents, kind: Kind) -> None:
        self.coordinator = coordinator
        self._events = events
        self._kind = kind
        self._attr_translation_key = kind.value
        self._attr_unique_id = unique_id(coordinator, kind.value)
        self._attr_device_info = device_info(coordinator)
        self._attr_available = self._readable()

    async def async_added_to_hass(self) -> None:
        """Follow the coordinator's reads and the items notified while the entity is in Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))
        self.async_on_remove(self._events.async_listen(self._kind, self._async_notified))

    def _readable(self) -> bool:
        return self.coordinator.last_update_success and NOTIFICATIONS not in self.coordinator.data.unreadable

    @callback
    def _handle_coordinator_update(self) -> None:
        available = self._readable()
        if available != self._attr_available:
            self._attr_available = available
            self.async_write_ha_state()

    @callback
    def _async_notified(self, items: list[Notified]) -> None:
        for item in items:
            self._trigger_event(item.event_type, self._told(item))
            self.async_write_ha_state()

    def _told(self, item: Notified) -> dict[str, Any]:
        """What is told of an item: Aula's ids, the device of the child it names, and the subject or
        title only where they are shared."""
        ids = ids_of(item.notifications)
        entry = self.coordinator.config_entry
        assert entry is not None
        thread = next((found for found in self.coordinator.data.message_threads if found.id == ids.thread_id), None)
        # Aula gives a sensitive message no subject; every user reads an entity.
        subject = thread.subject if thread and not thread.sensitive and told(self.coordinator, "messages_read") else None
        title = post_title(item.notifications) if told(self.coordinator, "news_read") else None
        device = None if ids.child_id is None else child_device_id(self.hass, entry.entry_id, ids.child_id)
        return {
            "config_entry_id": entry.entry_id,
            "device_id": device,
            "child_id": ids.child_id,
            "event_id": ids.event_id,
            "vacation_request_id": ids.vacation_request_id,
            "post_id": ids.post_id,
            "thread_id": ids.thread_id,
            "album_id": ids.album_id,
            "media_ids": list(ids.media_ids),
            "common_file_id": ids.common_file_id,
            "document_id": ids.document_id,
            "subject": subject if self._kind is Kind.MESSAGES else None,
            "title": title if self._kind is Kind.POSTS else None,
        }
