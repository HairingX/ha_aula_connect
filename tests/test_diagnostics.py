"""Tests of the diagnostics of an Aula login."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aula_connect import Anomaly, AnomalyKind
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from homeassistant.setup import async_setup_component
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.aula_data_coordinator import MESSAGE_THREADS
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.diagnostics import async_get_config_entry_diagnostics

from .fake_aula import CHILD, FakeAula
from .test_calendars import set_up
from .test_init import DATA
from .test_presence_plans import WEEK


@pytest.mark.usefixtures("aula_without_children")
async def test_the_diagnostics_name_what_aula_sent_that_is_not_known(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="account", data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    seen = datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    status = "presence.getDailyOverview status"
    entry.runtime_data.client.anomalies.return_value = (
        Anomaly(AnomalyKind.UNKNOWN_NOTIFICATION_AREA, "Homework", seen),
        Anomaly(AnomalyKind.UNKNOWN_VALUE, status, seen, field=status, value=25),
    )

    diagnostics: Any = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["anomalies"] == [
        {"kind": "unknown_notification_area", "detail": "Homework", "field": None, "value": None, "last_seen": "2026-12-28T08:00:00+00:00"},
        {"kind": "unknown_value", "detail": status, "field": status, "value": 25, "last_seen": "2026-12-28T08:00:00+00:00"},
    ]


@pytest.mark.usefixtures("aula_without_children")
async def test_the_diagnostics_hold_no_credentials_and_no_childrens_data(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="account",
        title="Family",
        data={**DATA, "entity_prefix": "Family"},
        version=2,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diagnostics: Any = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["data"] == {
        "last_update_success": True,
        "last_exception": None,
        "profiles": 0,
        "children": 0,
        "daily_overviews": 0,
        "message_threads": 0,
        "notifications": 0,
        "threads_not_as_notified": 0,
    }
    assert diagnostics["calendar"]["last_update_success"] is True
    assert diagnostics["anomalies"] == []
    assert diagnostics["aula"] == {"not_read": [], "aula_api_version": 23, "exchanges": [], "shapes": {}}
    text = json.dumps(diagnostics)
    for secret in ("parent", "access", "refresh", "Family", "account"):
        assert secret not in text


@pytest.mark.usefixtures("aula_without_children")
async def test_the_diagnostics_show_the_last_error_without_its_token(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="account", data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.data_coordinator.last_exception = ConnectionError("url: /api?access_token=s3cr3t")

    diagnostics: Any = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["data"]["last_exception"] == "url: /api?access_token=REDACTED"


@pytest.mark.usefixtures("aula_without_children")
async def test_the_diagnostics_read_this_week_and_two_more_and_say_what_they_could_not(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="account", data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client: Any = entry.runtime_data.client
    client.read_everything.side_effect = ConnectionError("url: /api?access_token=s3cr3t")

    diagnostics: Any = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["aula"]["not_read"] == ["url: /api?access_token=REDACTED"]
    start, end = client.read_everything.call_args.args
    assert (start.weekday(), start.hour, (end - start).days) == (0, 0, 21)


@pytest.mark.usefixtures("aula_without_children")
async def test_the_diagnostics_replace_with_one_key_made_once_and_kept_private(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="account", data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client: Any = entry.runtime_data.client

    await async_get_config_entry_diagnostics(hass, entry)
    await async_get_config_entry_diagnostics(hass, entry)

    [first], [second] = (call.args for call in client.responses.call_args_list)
    assert first == second and len(first) == 32
    assert hass_storage["aula_connect.pseudonym_key"]["data"] == {"key": first.hex()}


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def _diagnostics(hass: HomeAssistant, aula: FakeAula) -> Any:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    with (
        patch.object(aula, "read_everything", AsyncMock(return_value=[]), create=True),
        patch.object(aula, "responses", Mock(return_value={}), create=True),
    ):
        return await async_get_config_entry_diagnostics(hass, entry)


@pytest.mark.parametrize(
    ("kind", "method", "read"), [("post", "get_posts", "posts"), ("album", "get_albums", "albums"), ("contact_group", "get_groups", "contact groups")]
)
async def test_the_diagnostics_say_when_what_is_read_only_while_subscribed_to_last_failed_and_why_without_its_token(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, kind: str, method: str, read: str
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, method, side_effect=ConnectionError("HTTP 400 url: /api?access_token=s3cr3t")):
        answer = await _ask(client, {"type": f"aula_connect/{kind}/subscribe", "entry_id": _entry_id(hass)})
    assert not answer["success"]

    failures = (await _diagnostics(hass, aula))["read_failures"]

    assert failures == [{"read": read, "error": "HTTP 400 url: /api?access_token=REDACTED", "at": dt_util.utcnow().isoformat()}]
    assert (await _ask(client, {"type": f"aula_connect/{kind}/subscribe", "entry_id": _entry_id(hass)}))["success"]
    assert (await _diagnostics(hass, aula))["read_failures"] == []


async def test_the_diagnostics_say_when_a_contact_list_last_failed_and_why(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    with patch.object(aula, "get_contacts", side_effect=ConnectionError("HTTP 400")), pytest.raises(ConnectionError):
        await entry.runtime_data.contacts_coordinator.async_contacts(61)

    assert (await _diagnostics(hass, aula))["read_failures"] == [{"read": "contact list", "error": "HTTP 400", "at": dt_util.utcnow().isoformat()}]


async def test_the_diagnostics_say_when_the_messages_last_failed_to_be_read_and_forget_it_once_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    with patch.object(aula, "get_message_thread_page", side_effect=ConnectionError("HTTP 400")):
        await entry.runtime_data.data_coordinator.async_read(MESSAGE_THREADS)
        failures = (await _diagnostics(hass, aula))["read_failures"]
    assert failures == [{"read": MESSAGE_THREADS, "error": "HTTP 400", "at": dt_util.utcnow().isoformat()}]
    await entry.runtime_data.data_coordinator.async_read(MESSAGE_THREADS)
    assert (await _diagnostics(hass, aula))["read_failures"] == []


async def test_the_diagnostics_say_when_a_child_s_coming_and_going_last_failed_without_naming_the_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    with patch.object(aula, "get_presence_configurations", side_effect=ConnectionError("HTTP 400")):
        answer = await _ask(client, {"type": "aula_connect/plan/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, **WEEK})
    assert not answer["success"]

    diagnostics = await _diagnostics(hass, aula)

    assert diagnostics["read_failures"] == [{"read": "coming and going", "error": "HTTP 400", "at": dt_util.utcnow().isoformat()}]
    assert str(CHILD.id) not in json.dumps(diagnostics["read_failures"])
