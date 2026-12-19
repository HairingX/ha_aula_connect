"""Tests of the entities an entry sets up."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, get_type_hints

from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.aula_connect.aula_data import AulaRuntimeData
from custom_components.aula_connect.const import DOMAIN

from .test_init import DATA


@pytest.mark.usefixtures("aula_without_children")
async def test_an_account_without_children_has_only_its_unread_sensors(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="Aula", title="Aula", data=DATA, version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert sorted(entity.unique_id for entity in entities) == [
        "Aula_administration",
        "Aula_calendar",
        "Aula_documents",
        "Aula_file_scanning",
        "Aula_pictures",
        "Aula_posts",
        "Aula_presence",
        "Aula_schedule",
        "Aula_unread_calendar",
        "Aula_unread_gallery",
        "Aula_unread_message",
        "Aula_unread_post",
        "Aula_unread_presence",
    ]
    for entity in entities:
        state = hass.states.get(entity.entity_id)
        assert state is not None and state.state == ("unknown" if entity.domain == "event" else "off")
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [device.identifiers for device in devices] == [{(DOMAIN, "Aula")}]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.usefixtures("aula_without_children")
async def test_the_entry_keeps_its_client_and_coordinators_as_runtime_data(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="Aula", title="Aula", data=DATA, version=2)
    entry.add_to_hass(hass)
    sessions: list[aiohttp.ClientSession] = []

    def create(*args: Any, **kwargs: Any) -> aiohttp.ClientSession:
        sessions.append(async_create_clientsession(*args, **kwargs))
        return sessions[-1]

    with patch("custom_components.aula_connect.session.async_create_clientsession", side_effect=create):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    [session] = sessions
    runtime = entry.runtime_data
    assert isinstance(runtime, AulaRuntimeData)
    assert runtime.data_coordinator.config_entry is entry
    assert runtime.calendar_coordinator.config_entry is entry
    assert DOMAIN not in hass.data or entry.entry_id not in hass.data[DOMAIN]

    assert not session.closed
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert session.closed


@pytest.mark.usefixtures("aula_without_children")
async def test_the_entities_are_unavailable_while_aula_cannot_be_read(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="Aula", title="Aula", data=DATA, version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.data_coordinator
    entity_id = "binary_sensor.aula_unread_message"

    coordinator.async_set_update_error(Exception("Aula did not answer"))
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None and state.state == "unavailable"

    coordinator.async_set_updated_data(coordinator.data)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None and state.state == "off"


def test_the_platforms_update_their_entities_in_parallel() -> None:
    """The entities read what the coordinators fetched, so updating them never waits on Aula."""
    from custom_components.aula_connect import binary_sensor, calendar, event, sensor

    assert [module.PARALLEL_UPDATES for module in (sensor, binary_sensor, calendar, event)] == [0, 0, 0, 0]


def test_each_platform_is_set_up_with_the_callback_of_a_config_entry() -> None:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from custom_components.aula_connect import binary_sensor, calendar, entity, event, image, sensor, todo

    for module in (sensor, binary_sensor, calendar, event, image, todo):
        hints = get_type_hints(module.async_setup_entry)
        assert hints["async_add_entities"] is AddConfigEntryEntitiesCallback, module.__name__
        assert hints["return"] is type(None), module.__name__
    assert get_type_hints(entity.async_add_child_entities)["async_add_entities"] is AddConfigEntryEntitiesCallback


def test_every_constant_s_docstring_follows_the_constant() -> None:
    """Two strings in a row in the module means one documents nothing."""
    from custom_components.aula_connect import const

    body = ast.parse(Path(const.__file__).read_text("utf-8")).body
    for before, after in zip(body, body[1:]):
        documents = isinstance(after, ast.Expr) and isinstance(after.value, ast.Constant) and isinstance(after.value.value, str)
        assert not (documents and isinstance(before, ast.Expr)), f"line {after.lineno} documents nothing"
    names = {
        target.id: index
        for index, node in enumerate(body)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    following = body[names["CONF_ENTITY_PREFIX"] + 1]
    assert isinstance(following, ast.Expr) and isinstance(following.value, ast.Constant)
