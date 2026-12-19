"""The entities of an Aula login, kept up to date by its coordinators."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Iterable
from typing import Generic, TypeVar

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from aula_connect.api.models.module import AulaChildProfile, AulaInstitutionProfile

from .rights import shares
from .aula_data import AulaConfigEntry, AulaRuntimeData
from .aula_calendar_coordinator import AulaCalendarCoordinator, AulaCalendarCoordinatorData
from .aula_data_coordinator import AulaDataCoordinator, AulaDataCoordinatorData
from .child_day import DayInputs
from .const import CONF_ENTITY_PREFIX, DOMAIN, IMPORTANT, MANUFACTURER
from .day_facts import day_inputs
from .devices import child_device_name, child_identifier

CONTEXT_TYPE = TypeVar("CONTEXT_TYPE")


def device_info(coordinator: AulaDataCoordinator | AulaCalendarCoordinator) -> DeviceInfo:
    """The device an Aula login's entities belong to."""
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.device_id)},
        name=coordinator.device_id,
        manufacturer=MANUFACTURER,
        sw_version=f"{coordinator.aula_version}",
    )


def child_device_info(coordinator: AulaDataCoordinator | AulaCalendarCoordinator, child: AulaChildProfile) -> ChildDeviceInfo:
    """The device of a child at its institution, a part of the login's device."""
    entry: AulaConfigEntry | None = coordinator.config_entry
    assert entry is not None
    login = dr.async_get(coordinator.hass).async_get_device_by_identifier((DOMAIN, coordinator.device_id), entry.entry_id)
    assert login is not None
    return ChildDeviceInfo(
        identifiers={child_identifier(entry.entry_id, child)},
        name=child_device_name(child),
        parent_device_id=login.id,
    )


def async_add_child_entities(
    entry: AulaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    create: Callable[[AulaChildProfile], Iterable[Entity]],
) -> None:
    """Add the entities `create` makes for each child, and for each child a later read finds."""
    coordinator = entry.runtime_data.data_coordinator
    added = set[int]()

    @callback
    def add_new() -> None:
        children = coordinator.data.children
        # A child no longer read has lost its entities with its device, or by its disabling.
        added.intersection_update(child.id for child in children)
        new = [child for child in children if child.id not in added]
        if new:
            added.update(child.id for child in new)
            async_add_entities([entity for child in new for entity in create(child)])

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


def unique_id(coordinator: AulaDataCoordinator | AulaCalendarCoordinator, key: str) -> str:
    """The unique id of an entity of the login: the name the entry was set up under and the key."""
    entry = coordinator.config_entry
    assert entry is not None
    return f"{entry.data[CONF_ENTITY_PREFIX]}_{key}"


CHILD_KEYS = frozenset(
    {
        "birthdays",
        "easyiq_weekplan",
        "events",
        IMPORTANT,
        "newsletter",
        "picture",
        "presence",
        "presence_duration",
        "school_end",
        "school_start",
        "school_today",
        "school_tomorrow",
        "status",
        "vacation_request",
        "weekly_plan",
    }
)
"""The keys of a child's entities."""


def keyed_on_child(entity_prefix: str, key: str, child_id: int) -> str:
    """The unique id of the entity `key` of the child `child_id`, of the entry set up under `entity_prefix`."""
    assert key in CHILD_KEYS
    return f"{entity_prefix}_{key}_{child_id}"


def child_unique_id(coordinator: AulaDataCoordinator | AulaCalendarCoordinator, key: str, child: AulaChildProfile) -> str:
    """The unique id of a child's entity: the name the entry was set up under, the key and the
    child's Aula id, which stays as the child or its institution is renamed."""
    entry = coordinator.config_entry
    assert entry is not None
    return keyed_on_child(entry.data[CONF_ENTITY_PREFIX], key, child.id)


def keyed_on_parent(entity_prefix: str, key: str, institution_profile_id: int) -> str:
    """The unique id of the entity `key` of the parent whose profile at an institution is
    `institution_profile_id`, of the entry set up under `entity_prefix`."""
    return f"{entity_prefix}_{key}_{institution_profile_id}"


def parent_unique_id(coordinator: AulaDataCoordinator | AulaCalendarCoordinator, key: str, institution: AulaInstitutionProfile) -> str:
    """The unique id of an entity of a parent at an institution: the name the entry was set up
    under, the key and the Aula id of the parent's profile at the institution, which stays as the
    parent or the institution is renamed."""
    entry = coordinator.config_entry
    assert entry is not None
    return keyed_on_parent(entry.data[CONF_ENTITY_PREFIX], key, institution.id)


def told(coordinator: AulaDataCoordinator, read: str) -> bool:
    """Whether an entity of the login may tell `read`, as every user reads an entity."""
    entry: AulaConfigEntry | None = coordinator.config_entry
    assert entry is not None
    return shares(entry, read)


class AulaEntityBase(Entity, Generic[CONTEXT_TYPE]):
    """An entity of the login that shows what the data coordinator read."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _reads: str | None = None
    """The part of the coordinator's data the entity shows; it is unavailable while that is unreadable."""

    def __init__(self, coordinator: AulaDataCoordinator, name: str, context: CONTEXT_TYPE) -> None:
        self.coordinator = coordinator
        self.coordinator_context = context
        self._attr_translation_key = name
        self._attr_unique_id = unique_id(coordinator, name)
        self._attr_device_info = device_info(coordinator)

    async def async_added_to_hass(self) -> None:
        """Follow the coordinator's updates while the entity is in Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update, self.coordinator_context)
        )

    def _shares(self, read: str) -> bool:
        """Whether every user may be told `read` of the login, as every user reads an entity."""
        return told(self.coordinator, read)

    async def async_update(self) -> None:
        """Ask the coordinator to read Aula again."""
        await self.coordinator.async_request_refresh()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Show what the coordinator read."""
        self._init_data()
        self.async_write_ha_state()

    def _init_data(self) -> None:
        self._set_values(self.coordinator.data, self.coordinator_context)
        self._attr_available = self.coordinator.last_update_success and self._readable(self.coordinator.data)

    def _readable(self, data: AulaDataCoordinatorData) -> bool:
        """Whether the data the coordinator read holds what the entity shows."""
        return self._reads not in data.unreadable

    def _set_values(self, data: AulaDataCoordinatorData, context: CONTEXT_TYPE) -> None:
        """Set the entity's values from the data the coordinator read."""


class AulaCalendarEntityBase(Entity):
    """A calendar entity that shows what the calendar coordinator read, of the login or of `child`."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _reads: str
    """The kind of calendar the entity shows; it is unavailable while that is unreadable."""

    def __init__(self, coordinator: AulaCalendarCoordinator, name: str, child: AulaChildProfile | None = None) -> None:
        self.coordinator = coordinator
        self._attr_translation_key = name
        if child is not None:
            self._attr_unique_id = child_unique_id(coordinator, name, child)
            self._attr_device_info = child_device_info(coordinator, child)
        else:
            self._attr_unique_id = unique_id(coordinator, name)
            self._attr_device_info = device_info(coordinator)
        self._attr_available = self._available()

    def _available(self) -> bool:
        data = self.coordinator.data
        return self.coordinator.last_update_success and self._reads not in data.unreadable

    async def async_added_to_hass(self) -> None:
        """Follow the coordinator's updates while the entity is in Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    async def async_update(self) -> None:
        """Ask the coordinator to read Aula again."""
        await self.coordinator.async_request_refresh()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Show what the coordinator read, if it changed anything for the entity."""
        changed = self._handle_data_updated(self.coordinator.data)
        available = self._available()
        if changed or available != self._attr_available:
            self._attr_available = available
            self.async_write_ha_state()

    @abstractmethod
    def _handle_data_updated(self, data: AulaCalendarCoordinatorData) -> bool:
        """Take in what the coordinator read; True if it changed anything for the entity."""


class AulaChildDayEntity(Entity):
    """An entity of a child that shows a fact of its days, by the institutions' today.

    It takes in every read that may change the fact - of the data and calendar coordinators, of
    the child's coming and going, of the memory - and each of the institutions' midnights.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime: AulaRuntimeData, key: str, child: AulaChildProfile) -> None:
        self.runtime = runtime
        self._child = child
        self._attr_translation_key = key
        self._attr_unique_id = child_unique_id(runtime.data_coordinator, key, child)
        self._attr_device_info = child_device_info(runtime.data_coordinator, child)
        self._update()

    async def async_added_to_hass(self) -> None:
        """Follow every read that may change the fact while the entity is in Home Assistant."""
        await super().async_added_to_hass()
        runtime = self.runtime
        self.async_on_remove(runtime.data_coordinator.async_add_listener(self._handle_update, self._child))
        self.async_on_remove(runtime.calendar_coordinator.async_add_listener(self._handle_update))
        self.async_on_remove(runtime.plans.async_listen(self._child.id, self._handle_update))
        self.async_on_remove(runtime.memory.async_listen(self._handle_update))
        self.async_on_remove(runtime.data_coordinator.async_listen_days(self._handle_update))

    async def async_update(self) -> None:
        """Ask the data coordinator to read Aula again."""
        await self.runtime.data_coordinator.async_request_refresh()

    @callback
    def _handle_update(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        children = self.runtime.data_coordinator.data.children
        child = next((found for found in children if found.id == self._child.id), self._child)
        inputs = day_inputs(self.runtime, child)
        self._attr_available = self._available(inputs)
        self._set_values(inputs)

    def _available(self, inputs: DayInputs) -> bool:
        """Whether the source of the fact can be read now."""
        return True

    @abstractmethod
    def _set_values(self, inputs: DayInputs) -> None:
        """Set the entity's values from the child's inputs."""


class AulaChildSchoolEntity(AulaChildDayEntity):
    """An entity of a child's school day, a fact of its calendar."""

    async def async_update(self) -> None:
        """Ask the calendar coordinator to read Aula's calendar again."""
        await self.runtime.calendar_coordinator.async_request_refresh()


class AulaChildPresenceEntity(AulaChildDayEntity):
    """An entity of a child's presence today: unavailable while its daily overview cannot be read."""

    def _available(self, inputs: DayInputs) -> bool:
        return not inputs.overview_failed
