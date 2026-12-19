"""Tests of the unique ids of a child's entities, keyed on the child's Aula id."""

from __future__ import annotations

from dataclasses import replace
from collections.abc import Mapping
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.aula_connect.const import DOMAIN, account_id

from .fake_aula import CHILD, PARENT, PARENT_AT_SCHOOL, SCHOOL, FakeAula
from .test_calendars import ALL_ALLOWED, NOW, set_up
from .test_init import DATA

RELEASED_CHILD = {
    "sensor.{}_status_alma_school": "status",
    "sensor.{}_presence_alma_school": "presence",
    "sensor.{}_present_duration_alma_school": "presence_duration",
    "sensor.{}_school_start_alma_school": "school_start",
    "sensor.{}_school_end_alma_school": "school_end",
    "binary_sensor.{}_school_today_alma_school": "school_today",
    "binary_sensor.{}_school_tomorrow_alma_school": "school_tomorrow",
    "binary_sensor.{}_vacation_request_alma_school": "vacation_request",
    "calendar.{}_events_alma_school": "events",
    "calendar.{}_weekly_plans_alma_school": "weekly_plan",
    "calendar.{}_birthdays_alma_school": "birthdays",
    "calendar.{}_easyiq_weekly_plans_alma_school": "easyiq_weekplan",
    "calendar.{}_newsletter_alma_school": "newsletter",
    "image.{}_picture_alma_school": "picture",
    "todo.{}_important_alma_school": "important",
}
"""Each entity of the child an installation of the last release had, by its entity id, with its key."""


RELEASED_LOGIN = {
    "binary_sensor.{}_unread_message": "{}_unread_message",
    "binary_sensor.{}_unread_post": "{}_unread_post",
    "binary_sensor.{}_unread_calendar": "{}_unread_calendar",
    "binary_sensor.{}_unread_gallery": "{}_unread_gallery",
    "binary_sensor.{}_unread_presence": "{}_unread_presence",
}
"""Each entity of the login but the parent's calendar an installation of the last release had, by
its entity id, with its unique id."""

PARENT_EVENTS = "calendar.{}_events_pat_school"
"""The entity id of the parent's calendar of events."""


def keyed(prefix: str, child_keys: Mapping[str, str] = RELEASED_CHILD) -> dict[str, str]:
    """The entity ids of an installation of the last release under `prefix`, with the unique ids
    they are keyed on once it is up to date."""
    named = prefix.lower()
    return {
        **{entity_id.format(named): f"{prefix}_{key}_{CHILD.id}" for entity_id, key in child_keys.items()},
        **{entity_id.format(named): unique_id.format(prefix) for entity_id, unique_id in RELEASED_LOGIN.items()},
        PARENT_EVENTS.format(named): f"{prefix}_events_{PARENT_AT_SCHOOL.id}",
    }


def released(
    hass: HomeAssistant,
    prefix: str,
    minor_version: int = 9,
    options: dict[str, Any] | None = None,
    child_keys: Mapping[str, str] = RELEASED_CHILD,
    child_device: bool = True,
) -> MockConfigEntry:
    """An entry of the last release set up under `prefix`, with the login's device and entities,
    the parent's calendar and the child's entities of `child_keys` keyed on their first names and
    their institution's name; the child's on a device of its own where `child_device`, as a
    release with the children's devices had them, and on the login's as a release before."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=account_id(prefix.lower()),
        title=prefix,
        data={**DATA, "entity_prefix": prefix},
        options=ALL_ALLOWED if options is None else options,
        version=2,
        minor_version=minor_version,
    )
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    login = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, prefix)}, name=prefix)
    child = (
        devices.async_get_or_create_child(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_{CHILD.id}")},
            name="Alma · School",
            parent_device_id=login.id,
        )
        if child_device
        else login
    )
    registry = er.async_get(hass)
    named = prefix.lower()
    for entity_id, key in child_keys.items():
        domain, object_id = entity_id.format(named).split(".")
        registry.async_get_or_create(
            domain, DOMAIN, f"{prefix}_{key}_Alma_School", suggested_object_id=object_id, config_entry=entry, device_id=child.id
        )
    login_entities = {**RELEASED_LOGIN, PARENT_EVENTS: "{}_events_Pat_School"}
    for entity_id, unique_id in login_entities.items():
        domain, object_id = entity_id.format(named).split(".")
        registry.async_get_or_create(
            domain, DOMAIN, unique_id.format(prefix), suggested_object_id=object_id, config_entry=entry, device_id=login.id
        )
    return entry


async def set_up_entries(hass: HomeAssistant, freezer: FrozenDateTimeFactory, *entries: MockConfigEntry) -> None:
    """Set up `entries` at a Monday morning in Copenhagen."""
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(NOW)
    for entry in entries:
        if entry.state is not ConfigEntryState.LOADED:
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()


def _child_device(hass: HomeAssistant, entry: MockConfigEntry) -> dr.ChildDeviceEntry:
    device = dr.async_get(hass).async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_{CHILD.id}"), entry.entry_id)
    assert device is not None
    return device


def _entities(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """The entry's entities, by their entity id, with their unique id."""
    return {entity.entity_id: entity.unique_id for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


@pytest.mark.fresh_install
async def test_a_childs_entities_are_keyed_on_the_childs_aula_id(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    device = dr.async_get(hass).async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_{CHILD.id}"), entry.entry_id)
    assert device is not None
    on_child = sorted(entity.unique_id for entity in er.async_entries_for_device(er.async_get(hass), device.id))
    assert on_child == sorted(f"Aula_{key}_{CHILD.id}" for key in RELEASED_CHILD.values())
    parent = er.async_get(hass).async_get("calendar.aula_events_pat_school")
    assert parent is not None and parent.unique_id == f"Aula_events_{PARENT_AT_SCHOOL.id}"


def _assert_keyed(hass: HomeAssistant, entry: MockConfigEntry, expected: Mapping[str, str]) -> None:
    """Assert that `entry` has the entities of `expected` alone with their unique ids, each with a
    state, the child's on the child's device."""
    entities = _entities(hass, entry)
    assert {entity_id: entities.get(entity_id) for entity_id in expected} == dict(expected)
    on_child = er.async_entries_for_device(er.async_get(hass), _child_device(hass, entry).id)
    child_ids = {entity_id for entity_id, unique_id in expected.items() if unique_id.endswith(f"_{CHILD.id}")}
    assert {entity.entity_id for entity in on_child} == child_ids
    for entity_id in expected:
        assert hass.states.get(entity_id) is not None, entity_id


@pytest.mark.fresh_install
async def test_an_installation_of_two_logins_sharing_a_child_keeps_every_entity_keyed_anew_on_the_childs_aula_id(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    far, mor = released(hass, "Far"), released(hass, "Mor")
    registry = er.async_get(hass)
    kitchen = ar.async_get(hass).async_create("Kitchen")
    registry.async_update_entity("sensor.far_status_alma_school", name="Alma at school", icon="mdi:school", area_id=kitchen.id)
    registry.async_update_entity_options("sensor.far_status_alma_school", "sensor", {"display_precision": 1})
    registry.async_update_entity("calendar.mor_events_alma_school", new_entity_id="calendar.alma")

    await set_up_entries(hass, freezer, far, mor)

    for entry, prefix in ((far, "Far"), (mor, "Mor")):
        assert (entry.state, entry.minor_version) == (ConfigEntryState.LOADED, 10)
        expected = keyed(prefix)
        if prefix == "Mor":
            expected["calendar.alma"] = expected.pop("calendar.mor_events_alma_school")
        _assert_keyed(hass, entry, expected)
    status = registry.async_get("sensor.far_status_alma_school")
    assert status is not None
    assert (status.name, status.icon, status.area_id) == ("Alma at school", "mdi:school", kitchen.id)
    assert status.options["sensor"] == {"display_precision": 1}


@pytest.mark.fresh_install
async def test_an_installation_from_before_the_childrens_devices_keeps_every_entity_keyed_anew_on_the_child_s_device(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    far = released(hass, "Far", minor_version=2, child_device=False)
    registry = er.async_get(hass)
    registry.async_update_entity("sensor.far_status_alma_school", name="Alma at school", icon="mdi:school")
    registry.async_update_entity("calendar.far_events_alma_school", new_entity_id="calendar.alma")

    await set_up_entries(hass, freezer, far)

    assert (far.state, far.minor_version) == (ConfigEntryState.LOADED, 10)
    expected = keyed("Far")
    expected["calendar.alma"] = expected.pop("calendar.far_events_alma_school")
    _assert_keyed(hass, far, expected)
    status = registry.async_get("sensor.far_status_alma_school")
    assert status is not None and (status.name, status.icon) == ("Alma at school", "mdi:school")


@pytest.mark.fresh_install
async def test_a_child_and_a_parent_whose_institution_is_renamed_in_aula_keep_their_entities(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    far = released(hass, "Far")
    await set_up_entries(hass, freezer, far)
    before = _entities(hass, far)

    child_school = replace(SCHOOL, institution_name="New School")
    parent_school = replace(PARENT_AT_SCHOOL, institution_name="New School")
    aula.parent = replace(PARENT, children=[replace(CHILD, institution_profile=child_school)], institution_profiles=[parent_school])
    assert await hass.config_entries.async_reload(far.entry_id)
    await hass.async_block_till_done()

    assert _entities(hass, far) == before
    assert hass.states.get("sensor.far_status_alma_school") is not None
    parent = hass.states.get("calendar.far_events_pat_school")
    assert parent is not None and parent.attributes["friendly_name"] == "Far Events Pat New School"


@pytest.mark.fresh_install
async def test_keying_entities_anew_twice_changes_and_logs_nothing_the_first_did_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    far = released(hass, "Far")
    await set_up_entries(hass, freezer, far)
    migrated = _entities(hass, far)
    assert await hass.config_entries.async_unload(far.entry_id)
    hass.config_entries.async_update_entry(far, minor_version=9)
    caplog.clear()

    await set_up_entries(hass, freezer, far)

    assert far.minor_version == 10
    assert _entities(hass, far) == migrated
    assert [record.getMessage() for record in caplog.records if "unique id" in record.getMessage()] == []


@pytest.mark.fresh_install
async def test_an_entity_that_cannot_be_keyed_anew_is_left_as_it_is_and_logged_once_across_reloads(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    far = released(hass, "Far")
    registry = er.async_get(hass)
    child = _child_device(hass, far)
    unknown = registry.async_get_or_create(
        "sensor", DOMAIN, "Far_mood_Alma_School", suggested_object_id="far_mood_alma_school", config_entry=far, device_id=child.id
    )
    taken = registry.async_get_or_create(
        "sensor", DOMAIN, f"Far_status_{CHILD.id}", suggested_object_id="far_alma_status", config_entry=far, device_id=child.id
    )
    unlisted = registry.async_get_or_create(
        "sensor", DOMAIN, "Far_status_Bo_School", suggested_object_id="far_status_bo_school", config_entry=far
    )

    await set_up_entries(hass, freezer, far)
    assert await hass.config_entries.async_reload(far.entry_id)
    await hass.async_block_till_done()

    entities = _entities(hass, far)
    assert entities[unknown.entity_id] == "Far_mood_Alma_School"
    assert entities[taken.entity_id] == f"Far_status_{CHILD.id}"
    assert entities[unlisted.entity_id] == "Far_status_Bo_School"
    assert entities["sensor.far_status_alma_school"] == "Far_status_Alma_School"
    assert entities["sensor.far_presence_alma_school"] == f"Far_presence_{CHILD.id}"
    logged = [record.getMessage() for record in caplog.records if "unique id" in record.getMessage()]
    assert len(logged) == 1
    for entity_id in ("sensor.far_mood_alma_school", "sensor.far_status_alma_school", "sensor.far_status_bo_school"):
        assert entity_id in logged[0]
    assert "unread" not in logged[0] and "far_alma_status" not in logged[0]
