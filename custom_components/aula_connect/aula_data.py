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
from .notification_events import NotificationEvents
from .presence_plans import PresencePlans
from .shown_coordinators import AulaAlbumsCoordinator, AulaContactsCoordinator, AulaPostsCoordinator
from .unsettled import UnsettledChanges

if TYPE_CHECKING:
    # Imported for the type check alone, as importing it here would be circular.
    from .family_actions import Kept
    from .packing_store import PackingStore


@dataclass
class AulaRuntimeData:
    """The Aula client of an entry, the coordinators that read Aula with it, those that read it only
    while it is shown, what it remembers, what Aula notified of anew, the family's standard of what
    to bring with its changes, the children's planned coming and going, the changes sent to Aula
    not yet settled, and the events of what is unread as Aula told them alone."""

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
    unsettled: UnsettledChanges
    unread_events: dict[tuple[int, date | None], dict[str, Any]] = field(
        default_factory=lambda: dict[tuple[int, date | None], dict[str, Any]]()
    )
    """Each event an unread notification names, by its id and the day of the occurrence it names, as
    read alone from Aula: kept in memory while a notification names it, so that it is read once."""
    kept_changes: dict[str, Kept] = field(default_factory=lambda: {})
    """What reads back each change that could not be told done or not, and what reads again what it
    touched, as made ready when it was sent, by what tells the change apart, the oldest first: kept
    in memory alone, so that it is read back as it was sent."""


type AulaConfigEntry = ConfigEntry[AulaRuntimeData]
"""An Aula Connect config entry, with its runtime data."""
