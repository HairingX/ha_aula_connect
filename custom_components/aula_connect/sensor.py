"""The sensors of an Aula login: each child's presence state and phase and time present today,
and when its school starts and ends today, by the institutions' today."""

from datetime import date, datetime, time
from typing import Any, List
import logging

from aula_connect.api.models.aula_profile_models import AulaChildProfile
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor.const import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change

from .aula_data import AulaConfigEntry
from .child_day import PHASE, UNKNOWN, DayInputs, child_day
from .const import INSTITUTION_ZONE, institution_now
from .entity import AulaChildPresenceEntity, AulaChildSchoolEntity, async_add_child_entities

_LOGGER = logging.getLogger(__name__)

# The entities read what the coordinators fetched, so updating them never waits on Aula.
PARALLEL_UPDATES = 0

PRESENCE_STATES = [state for state in PHASE if state != UNKNOWN]
"""The states of the status sensor: every presence state but unknown, which is Home Assistant's own."""
PRESENCE_PHASES = sorted({phase for phase in PHASE.values() if phase != UNKNOWN})
"""The states of the presence sensor."""


async def async_setup_entry(hass: HomeAssistant, entry: AulaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Add the status, presence and presence duration sensors of each child, and its school's start and end today."""
    runtime = entry.runtime_data

    def create(child: AulaChildProfile) -> List[SensorEntity]:
        return [
            AulaStatusSensor(runtime, "status", child),
            AulaPresenceSensor(runtime, "presence", child),
            AulaPresenceDurationSensor(runtime, "presence_duration", child),
            AulaSchoolTimeSensor(runtime, "school_start", child),
            AulaSchoolTimeSensor(runtime, "school_end", child),
        ]

    async_add_child_entities(entry, async_add_entities, create)


def _time(value: str | None) -> time | None:
    return None if value is None else time.fromisoformat(value)


def _known(value: str | None) -> str | None:
    """`value`, but none where it is unknown, as Home Assistant shows its own unknown."""
    return None if value == UNKNOWN else value


class AulaSchoolTimeSensor(AulaChildSchoolEntity, SensorEntity):
    """When a child's first lesson today starts, or its last ends; unknown on a day of any other kind."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def _set_values(self, inputs: DayInputs) -> None:
        day = child_day(inputs, inputs.today)
        school = day["school"]
        value = None if day["kind"] != "school" or school is None else school["start" if self.translation_key == "school_start" else "end"]
        self._attr_native_value = None if value is None else datetime.fromisoformat(value)


class _PresenceSensor(AulaChildPresenceEntity, SensorEntity):
    """A sensor of a child's presence today."""

    _attr_device_class = SensorDeviceClass.ENUM

    def _times(self, inputs: DayInputs) -> dict[str, Any]:
        """When the child came and went today, and was planned to, by whom it goes home, and where it is cared for."""
        day = child_day(inputs, inputs.today)
        presence = day["presence"]
        planned = day["planned"]
        record = inputs.records.get(inputs.today)
        exit_with = None if planned is None else planned["exit_with"]
        return {
            # The record holds the seconds Aula tells; the presence says whether they are today's.
            "check_in_time": record.check_in if record is not None and presence["check_in"] is not None else None,
            "check_out_time": record.check_out if record is not None and presence["check_out"] is not None else None,
            "check_in_time_expected": _time(None if planned is None else planned["entry"]),
            "check_out_time_expected": _time(None if planned is None else planned["leaves_by"]),
            "exit_with": None if exit_with is None else exit_with["text"],
            "institution_name": inputs.child.institution_profile.institution_name,
            "main_group": inputs.child.main_group.name,
        }


class AulaStatusSensor(_PresenceSensor):
    """A child's presence state today, and the facts of it."""

    _attr_options = PRESENCE_STATES

    def _set_values(self, inputs: DayInputs) -> None:
        presence = child_day(inputs, inputs.today)["presence"]
        location = presence["location"]
        self._attr_native_value = _known(presence["state"])
        self._attr_extra_state_attributes = {
            **self._times(inputs),
            "location_name": None if location is None else location["name"],
            "location_description": None if location is None else location["description"],
            "location_icon": None if location is None else location["icon"],
            "date": inputs.today.isoformat(),
            "phase": _known(presence["phase"]),
            "since": None if presence["since"] is None else date.fromisoformat(presence["since"]),
        }


class AulaPresenceSensor(_PresenceSensor):
    """The phase of a child's presence today."""

    _attr_options = PRESENCE_PHASES

    def _set_values(self, inputs: DayInputs) -> None:
        self._attr_native_value = _known(child_day(inputs, inputs.today)["presence"]["phase"])
        self._attr_extra_state_attributes = self._times(inputs)


class AulaPresenceDurationSensor(AulaChildPresenceEntity, SensorEntity):
    """How many minutes a child was present today, from its check-in to its check-out, or to now
    while it is in care, counted on each minute then; unknown otherwise."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _counting = False

    async def async_added_to_hass(self) -> None:
        """Count on each minute while the entity is in Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._minute_passed, second=0))

    @callback
    def _minute_passed(self, _: datetime) -> None:
        if self._counting:
            self._handle_update()

    def _set_values(self, inputs: DayInputs) -> None:
        presence = child_day(inputs, inputs.today)["presence"]
        record = inputs.records.get(inputs.today)
        check_in = record.check_in if record is not None and presence["check_in"] is not None else None
        check_out = record.check_out if record is not None and presence["check_out"] is not None else None
        self._counting = check_in is not None and check_out is None and presence["phase"] == "in_care"
        self._attr_extra_state_attributes = {
            "check_in_time": check_in,
            "check_out_time": check_out,
            "main_group": inputs.child.main_group.name,
        }
        if check_in is None or (check_out is None and not self._counting):
            self._attr_native_value = None
            return
        came = datetime.combine(inputs.today, check_in, INSTITUTION_ZONE)
        went = institution_now() if check_out is None else datetime.combine(inputs.today, check_out, INSTITUTION_ZONE)
        self._attr_native_value = max(round((went - came).total_seconds() / 60), 0)
