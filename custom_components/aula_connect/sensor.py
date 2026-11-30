"""The sensors of an Aula login: each child's status, presence and time present today, and when
its school starts and ends today."""

from dataclasses import dataclass
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor.const import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.dt import now
from typing import Any, List
import datetime
import logging

from .aula_calendar_coordinator import AulaCalendarCoordinator
from .aula_data import AulaConfigEntry
from .aula_data_coordinator import DAILY_OVERVIEWS, AulaDataCoordinator, AulaDataCoordinatorData
from aula_connect.api.models.aula_profile_models import AulaChildProfile, AulaDailyOverview
from .entity import AulaChildEventsEntity, AulaEntityBase, async_add_child_entities
from .school_day import school_day

_LOGGER = logging.getLogger(__name__)

# The entities read what the coordinators fetched, so updating them never waits on Aula.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: AulaConfigEntry, async_add_entities: AddEntitiesCallback):
    """Add the status, presence and presence duration sensors of each child, and its school's start and end today."""
    coordinator = entry.runtime_data.data_coordinator
    calendar_coordinator = entry.runtime_data.calendar_coordinator

    def create(child: AulaChildProfile) -> List[SensorEntity]:
        return [
            AulaStatusSensor(coordinator, child),
            AulaPresenceSensor(coordinator, child),
            AulaPresenceDurationSensor(coordinator, child),
            AulaSchoolTimeSensor(calendar_coordinator, child, start=True),
            AulaSchoolTimeSensor(calendar_coordinator, child, start=False),
        ]

    async_add_child_entities(entry, async_add_entities, create)


class AulaSchoolTimeSensor(AulaChildEventsEntity, SensorEntity):
    """When a child's first lesson today starts, or its last ends; nothing on a day off."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: AulaCalendarCoordinator, child: AulaChildProfile, start: bool) -> None:
        super().__init__(coordinator, "school_start" if start else "school_end", child)
        self._start = start

    def _set_values(self) -> None:
        day = school_day(self.coordinator, self._child, now().date())
        self._attr_native_value = None if day is None else day.start if self._start else day.end

class _ChildPresenceSensor(AulaEntityBase[AulaChildProfile], SensorEntity):
    """A sensor of a child's daily overview, unavailable while Aula gives none for the child."""

    _reads = DAILY_OVERVIEWS

    def _readable(self, data: AulaDataCoordinatorData) -> bool:
        child = self.coordinator_context
        return super()._readable(data) and any(item.institution_profile.id == child.id for item in data.daily_overviews)


class AulaStatusSensor(_ChildPresenceSensor):
    """A child's presence status at the institution today, as Aula states it."""

    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: AulaDataCoordinator, profile: AulaChildProfile) -> None:
        super().__init__(coordinator, context=profile, name="status")
        self._attr_options = [str(val) for val in StateMetaParser.state_options]
        self._profile = profile
        first_name = profile.first_name
        institution_name = profile.institution_profile.institution_name
        self._attr_unique_id = f"{self._attr_unique_id}_{first_name}_{institution_name}"
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: AulaChildProfile) -> None:
        attributes = dict[str, Any]()
        daily_overview: AulaDailyOverview | None = None
        for item in data.daily_overviews:
            if item.institution_profile.id == context.id:
                daily_overview = item

        self._attr_icon = "mdi:map-marker-off"
        attributes["check_in_time"] = None
        attributes["check_out_time"] = None
        attributes["check_in_time_expected"] = None
        attributes["check_out_time_expected"] = None
        attributes["exit_with"] = None
        attributes["institution_name"] = None
        attributes["location_description"] = None
        attributes["location_icon"] = None
        attributes["location_name"] = None
        attributes["main_group"] = self._profile.main_group.name
        self._attr_native_value = None

        if daily_overview is not None:
            # A status outside the options would keep Home Assistant from adding the entity at all.
            known = daily_overview.status in StateMetaParser.state_options
            self._attr_native_value = str(daily_overview.status) if known else None
            statemeta = StateMetaParser.parse_presence(daily_overview.status)
            self._attr_icon = statemeta.icon
            attributes["check_in_time"] = daily_overview.check_in_time
            attributes["check_out_time"] = daily_overview.check_out_time
            attributes["check_in_time_expected"] = daily_overview.check_in_time_expected
            attributes["check_out_time_expected"] = daily_overview.check_out_time_expected
            attributes["exit_with"] = daily_overview.exit_with
            attributes["institution_name"] = daily_overview.institution_profile.institution_name
            if daily_overview.location is not None:
                attributes["location_description"] = daily_overview.location.description
                attributes["location_name"] = daily_overview.location.name
                attributes["location_icon"] = daily_overview.location.icon
        self._attr_extra_state_attributes = attributes

class AulaPresenceSensor(_ChildPresenceSensor):
    """Whether a child is present at the institution now."""

    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: AulaDataCoordinator, profile: AulaChildProfile) -> None:
        super().__init__(coordinator, context=profile, name="presence")
        self._attr_options = [str(val) for val in StateMetaParser.precense_options]
        self._profile = profile
        first_name = profile.first_name
        institution_name = profile.institution_profile.institution_name
        self._attr_unique_id = f"{self._attr_unique_id}_{first_name}_{institution_name}"
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: AulaChildProfile) -> None:
        attributes = dict[str, Any]()
        daily_overview: AulaDailyOverview | None = None
        for item in data.daily_overviews:
            if item.institution_profile.id == context.id:
                daily_overview = item

        self._attr_icon = "mdi:map-marker-off"
        attributes["check_in_time"] = None
        attributes["check_out_time"] = None
        attributes["check_in_time_expected"] = None
        attributes["check_out_time_expected"] = None
        attributes["exit_with"] = None
        attributes["institution_name"] = None
        attributes["main_group"] = self._profile.main_group.name
        self._attr_native_value = None

        if daily_overview is not None:
            statemeta = StateMetaParser.parse_presence(daily_overview.status)
            self._attr_native_value = statemeta.presence
            self._attr_icon = statemeta.icon
            attributes["check_in_time"] = daily_overview.check_in_time
            attributes["check_out_time"] = daily_overview.check_out_time
            attributes["check_in_time_expected"] = daily_overview.check_in_time_expected
            attributes["check_out_time_expected"] = daily_overview.check_out_time_expected
            attributes["exit_with"] = daily_overview.exit_with
            attributes["institution_name"] = daily_overview.institution_profile.institution_name
        self._attr_extra_state_attributes = attributes

class AulaPresenceDurationSensor(_ChildPresenceSensor):
    """How many minutes a child has been, or was, present at the institution today; counted on
    each minute while it is checked in and not out, as Aula is not read that often."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _counting = False

    async def async_added_to_hass(self) -> None:
        """Count on each minute while the entity is in Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._minute_passed, second=0))

    @callback
    def _minute_passed(self, _: datetime.datetime) -> None:
        if self._counting:
            self._init_data()
            self.async_write_ha_state()

    def __init__(self, coordinator: AulaDataCoordinator, profile: AulaChildProfile) -> None:
        super().__init__(coordinator, name="presence_duration", context=profile)
        self._profile = profile
        first_name = profile.first_name
        institution_name = profile.institution_profile.institution_name
        self._attr_unique_id = f"{self._attr_unique_id}_{first_name}_{institution_name}"
        self._init_data()

    def _set_values(self, data: AulaDataCoordinatorData, context: AulaChildProfile) -> None:
        attributes = dict[str, Any]()
        daily_overview: AulaDailyOverview | None = None
        for item in data.daily_overviews:
            if item.institution_profile.id == context.id:
                daily_overview = item

        self._attr_icon = "mdi:timer"
        attributes["check_in_time"] = None
        attributes["check_out_time"] = None
        attributes["main_group"] = self._profile.main_group.name
        self._attr_native_value = None
        self._counting = False

        if daily_overview is not None:
            statemeta = StateMetaParser.parse_presencetimer(daily_overview.status)
            self._attr_icon = statemeta.icon
            intime: datetime.time|None = None
            outtime: datetime.time|None = None
            attributes["check_in_time"] = intime = daily_overview.check_in_time
            attributes["check_out_time"] = outtime = daily_overview.check_out_time
            timervalue = 0
            nowtime:datetime.time|None = None
            if intime is not None:
                if outtime is None:
                    self._counting = True
                    nowtime = now().time()
                    if intime > nowtime:
                        outtime = intime
                    else:
                        outtime = nowtime
                indatetime = datetime.datetime.today() + datetime.timedelta(hours=intime.hour, minutes=intime.minute, seconds=intime.second)
                outdatetime = datetime.datetime.today() + datetime.timedelta(hours=outtime.hour, minutes=outtime.minute, seconds=outtime.second)
                timervalue = (outdatetime - indatetime).total_seconds() / 60
                timervalue = round(timervalue)
            self._attr_native_value = timervalue
        self._attr_extra_state_attributes = attributes

@dataclass
class StateMeta:
    """The presence and the icon a status is shown with."""

    presence: str|None
    icon: str

class StateFlag:
    """The presence statuses Aula gives a child."""

    NOT_PRESENT = 0
    SICK = 1
    REPORTED_ABSCENT = 2
    PRESENT = 3
    FIELD_TRIP = 4
    SLEEPING = 5
    SPARE_TIME_ACTIVITY = 6
    PRESENT_AT_LOCATION = 7
    CHECKED_OUT = 8
    RESERVED_1 = 9
    RESERVED_2 = 10

class PresenceFlag:
    """The states of the presence sensor."""

    NOT_PRESENT = "not_present"
    PRESENT = "present"
    UNKNOWN = "unknown"

class StateMetaParser:
    """The options of the status and presence sensors, and how a status is shown."""

    state_options: List[int] = [
        StateFlag.NOT_PRESENT,
        StateFlag.SICK,
        StateFlag.REPORTED_ABSCENT,
        StateFlag.PRESENT,
        StateFlag.FIELD_TRIP,
        StateFlag.SLEEPING,
        StateFlag.SPARE_TIME_ACTIVITY,
        StateFlag.PRESENT_AT_LOCATION,
        StateFlag.CHECKED_OUT,
        StateFlag.RESERVED_1,
        StateFlag.RESERVED_2,
    ]

    precense_options: List[str] = [
        PresenceFlag.NOT_PRESENT,
        PresenceFlag.PRESENT,
        PresenceFlag.UNKNOWN,
    ]

    @staticmethod
    def parse_presence(status: int|None) -> StateMeta:
        """The presence a status means, and the icon of the status and presence sensors."""
        match status:
            case StateFlag.NOT_PRESENT:
                return StateMeta( presence = PresenceFlag.NOT_PRESENT, icon = "mdi:map-marker-question" )
            case StateFlag.SICK | StateFlag.REPORTED_ABSCENT:
                return StateMeta( presence = PresenceFlag.NOT_PRESENT, icon = "mdi:hospital-marker" )
            case StateFlag.SPARE_TIME_ACTIVITY | StateFlag.CHECKED_OUT:
                return StateMeta( presence = PresenceFlag.NOT_PRESENT, icon = "mdi:map-marker-check" )
            case StateFlag.PRESENT | StateFlag.FIELD_TRIP | StateFlag.SLEEPING | StateFlag.PRESENT_AT_LOCATION:
                return StateMeta( presence = PresenceFlag.PRESENT, icon = "mdi:map-marker" )
            case _:
                return StateMeta( presence = PresenceFlag.UNKNOWN, icon = "mdi:map-marker-off" )

    @staticmethod
    def parse_presencetimer(status: int|None) -> StateMeta:
        """The icon of the presence duration sensor for a status; no presence."""

        match status:
            case StateFlag.NOT_PRESENT:
                return StateMeta( presence = None, icon = "mdi:timer" )
            case StateFlag.SICK | StateFlag.REPORTED_ABSCENT:
                return StateMeta( presence = None, icon = "mdi:timer-remove" )
            case StateFlag.SPARE_TIME_ACTIVITY | StateFlag.CHECKED_OUT:
                return StateMeta( presence = None, icon = "mdi:timer-check" )
            case StateFlag.PRESENT | StateFlag.FIELD_TRIP | StateFlag.SLEEPING | StateFlag.PRESENT_AT_LOCATION:
                return StateMeta( presence = None, icon = "mdi:timer-play" )
            case _:
                return StateMeta( presence = None, icon = "mdi:timer-alert" )
