"""What a set-up entry holds while it runs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from aula_connect.client import AulaClient
from homeassistant.config_entries import ConfigEntry

from .aula_calendar_coordinator import AulaCalendarCoordinator
from .aula_data_coordinator import AulaDataCoordinator
from .family import FamilyMemory
from .file_links import Files
from .notification_events import NotificationEvents
from .picture_links import Pictures
from .presence_plans import PresencePlans
from .subscribed_coordinators import AulaAlbumsCoordinator, AulaContactsCoordinator, AulaPostsCoordinator

if TYPE_CHECKING:
    # Imported for the type check alone, as importing it here would be circular.
    from .packing_store import PackingStore


@dataclass
class AulaRuntimeData:
    """The Aula client of an entry, the coordinators that read Aula with it, those that read it only
    while it is subscribed to, what it remembers, what Aula notified of anew, the family's standard of what
    to bring with its changes, the children's planned coming and going, and the events of what is
    unread as Aula told them alone; the id of its entry, and whether the entry is loaded with it still."""

    client: AulaClient
    data_coordinator: AulaDataCoordinator
    calendar_coordinator: AulaCalendarCoordinator
    memory: FamilyMemory
    notification_events: NotificationEvents
    posts_coordinator: AulaPostsCoordinator
    albums_coordinator: AulaAlbumsCoordinator
    contacts_coordinator: AulaContactsCoordinator
    packing: PackingStore
    plans: PresencePlans
    entry_id: str
    """The id of the entry whose runtime data it is."""
    unread_events: dict[tuple[int, date | None], dict[str, Any]] = field(
        default_factory=lambda: dict[tuple[int, date | None], dict[str, Any]]()
    )
    """Each event an unread notification names, by its id and the day of the occurrence it names, as
    read alone from Aula: kept in memory while a notification names it, so that it is read once."""
    files: Files = field(default_factory=Files)
    """Aula's links to the files given at Home Assistant's own addresses, kept in memory alone."""
    pictures: Pictures = field(default_factory=Pictures)
    """The links of Aula's to the gallery's pictures given at Home Assistant's own addresses, kept in memory alone."""
    loaded: bool = True
    """Whether the entry is loaded with it still: false from the moment it begins to unload, as it
    is unloaded, reloaded or removed, never true again."""


type AulaConfigEntry = ConfigEntry[AulaRuntimeData]
"""An Aula Connect config entry, with its runtime data."""
