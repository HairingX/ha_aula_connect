"""Tests of reading one method of Aula's API through the action, and of asking for the diagnostics
when Aula sends what the integration does not know."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import probatio
import pytest
import yaml
from aula_connect import Anomaly, AnomalyKind
from aula_connect.api.aula_errors import MethodRefusedError, ParseError
from aula_connect.methods import METHODS
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, MockUser

from custom_components.aula_connect.services import ACTIONS, CHANGING
from custom_components.aula_connect.websocket_api import CHANGES, change_arguments
from custom_components.aula_connect.const import ANOMALY_HELP, CONTRIBUTING_URL, DOMAIN, RIGHTS

from .fake_aula import FakeAula
from .test_calendars import ALL_ALLOWED, set_up
from .test_init import DATA
from .targets import targeted


async def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="account", data={**DATA, "entity_prefix": "Aula"}, options={"shared_rights": RIGHTS}, version=2, minor_version=5
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _read(
    hass: HomeAssistant, entry_id: str, method: str = "profiles.getProfileContext", context: Context | None = None
) -> Any:
    return await hass.services.async_call(
        DOMAIN,
        "read",
        targeted(hass, "read", {"config_entry_id": entry_id, "method": method, "params": {"portalrole": "guardian"}}),
        blocking=True,
        return_response=True,
        context=context,
    )


@pytest.mark.usefixtures("aula_without_children")
async def test_the_action_reads_a_method_and_answers_as_the_diagnostics_do(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    client: Any = entry.runtime_data.client

    assert await _read(hass, entry.entry_id) == {"endpoint": "profiles.getProfileContext"}
    method, params, key, reveal, body = client.read.call_args.args
    assert (method, params, len(key), reveal, body) == ("profiles.getProfileContext", {"portalrole": "guardian"}, 32, False, None)


@pytest.mark.usefixtures("aula_without_children")
async def test_the_action_posts_a_body_for_a_method_aula_asks_by_post(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    client: Any = entry.runtime_data.client
    body = {"instProfileIds": [1234567], "resourceIds": [], "start": "2026-11-16 00:00:00.0000+01:00"}
    await hass.services.async_call(
        DOMAIN,
        "read",
        targeted(hass, "read", {"config_entry_id": entry.entry_id, "method": "calendar.getEventsByProfileIdsAndResourceIds", "body": body}),
        blocking=True,
        return_response=True,
    )
    assert client.read.call_args.args[4] == body


@pytest.mark.usefixtures("aula_without_children")
@pytest.mark.parametrize("reveal", [True, ["widgetCategory"]])
async def test_the_action_reveals_the_keys_asked_for_or_the_whole_answer(hass: HomeAssistant, reveal: Any) -> None:
    entry = await _entry(hass)
    client: Any = entry.runtime_data.client
    await hass.services.async_call(
        DOMAIN,
        "read",
        targeted(hass, "read", {"config_entry_id": entry.entry_id, "method": "profiles.getProfileContext", "reveal": reveal}),
        blocking=True,
        return_response=True,
    )
    assert client.read.call_args.args[3] == reveal


@pytest.mark.usefixtures("aula_without_children")
async def test_the_action_refuses_an_entry_not_loaded_and_a_method_that_does_not_only_get(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    client: Any = entry.runtime_data.client
    other = MockConfigEntry(domain="other", state=ConfigEntryState.LOADED)
    other.add_to_hass(hass)
    for entry_id, key in (("no-such-entry", "service_config_entry_not_found"), (other.entry_id, "service_config_entry_wrong_domain")):
        with pytest.raises(ServiceValidationError) as unknown:
            await _read(hass, entry_id)
        assert (unknown.value.translation_domain, unknown.value.translation_key) == ("homeassistant", key)
    client.read.side_effect = MethodRefusedError("not a get")
    with pytest.raises(ServiceValidationError) as refused:
        await _read(hass, entry.entry_id, "messaging.deleteThread")
    assert refused.value.translation_placeholders == {"method": "messaging.deleteThread", "reason": "not a get"}
    assert refused.value.__cause__ is None and refused.value.__suppress_context__
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError) as unloaded:
        await _read(hass, entry.entry_id)
    assert (unloaded.value.translation_domain, unloaded.value.translation_key) == ("homeassistant", "service_config_entry_not_loaded")


@pytest.mark.usefixtures("aula_without_children")
@pytest.mark.parametrize(("action", "data"), [("read", {"method": "profiles.getProfileContext"}), ("probe_widgets", {})])
async def test_a_user_who_is_no_administrator_may_not_read_aula_as_it_answers_nor_probe_its_widgets(
    hass: HomeAssistant, hass_read_only_user: MockUser, action: str, data: dict[str, Any]
) -> None:
    entry = await _entry(hass)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, action, targeted(hass, action, {"config_entry_id": entry.entry_id, **data}), blocking=True, return_response=True, context=Context(user_id=hass_read_only_user.id)
        )
    client: Any = entry.runtime_data.client
    client.read.assert_not_called()


@pytest.mark.usefixtures("aula_without_children")
@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("read", {"method": "profiles.getProfileContext"}),
        ("probe_widgets", {}),
        ("report_sick", {"child_id": 1}),
    ],
)
async def test_an_action_called_by_a_user_home_assistant_does_not_know_is_refused(
    hass: HomeAssistant, action: str, data: dict[str, Any]
) -> None:
    entry = await _entry(hass)
    with pytest.raises(UnknownUser):
        await hass.services.async_call(
            DOMAIN, action, targeted(hass, action, {"config_entry_id": entry.entry_id, **data}), blocking=True, return_response=True, context=Context(user_id="no-such-user")
        )
    client: Any = entry.runtime_data.client
    client.read.assert_not_called()


@pytest.mark.usefixtures("aula_without_children")
async def test_an_administrator_reads_aula_as_it_answers_whatever_the_login_shares(hass: HomeAssistant, hass_admin_user: MockUser) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="account", data={**DATA, "entity_prefix": "Aula"}, options={"shared_rights": []}, version=2, minor_version=5
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await _read(hass, entry.entry_id, context=Context(user_id=hass_admin_user.id)) is not None


@pytest.mark.usefixtures("aula_without_children")
async def test_the_action_says_why_aula_could_not_be_read_without_its_token(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    client: Any = entry.runtime_data.client
    client.read.side_effect = ConnectionError("url: /api?access_token=s3cr3t")
    with pytest.raises(HomeAssistantError) as failed:
        await _read(hass, entry.entry_id)
    assert failed.value.translation_placeholders == {"error": "url: /api?access_token=REDACTED"}
    client.read.side_effect = ValueError("not a URL")
    with pytest.raises(HomeAssistantError) as invalid:
        await _read(hass, entry.entry_id)
    assert not isinstance(invalid.value, ServiceValidationError)


REPORTING = {**ALL_ALLOWED, "report_new": True}


async def test_what_aula_sends_that_is_not_known_is_only_logged_unless_the_options_ask_to_be_told(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula, caplog: pytest.LogCaptureFixture
) -> None:
    issues = ir.async_get(hass)
    await set_up(hass, freezer, options=REPORTING)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    aula.found = [Anomaly(AnomalyKind.UNKNOWN_SHAPE, "GET calendar.x: data.new (bool)", dt_util.utcnow())]
    await entry.runtime_data.data_coordinator.async_refresh()
    issue = f"unknown_shape_{entry.entry_id}"
    assert issues.async_get_issue(DOMAIN, issue) is not None
    hass.config_entries.async_update_entry(entry, options=ALL_ALLOWED)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    caplog.set_level("DEBUG", "custom_components.aula_connect")
    await entry.runtime_data.data_coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue) is None
    assert "Aula sent what is not known (unknown_shape): GET calendar.x: data.new (bool)" in caplog.text


async def test_aula_sending_what_is_not_known_asks_for_the_diagnostics_a_kind_an_issue_until_it_stops(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula
) -> None:
    await set_up(hass, freezer, options=REPORTING)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    issues = ir.async_get(hass)
    unknown = f"unknown_notification_area_{entry.entry_id}"
    version = f"api_version_changed_{entry.entry_id}"
    seen = dt_util.utcnow()
    aula.found = [
        Anomaly(AnomalyKind.UNKNOWN_NOTIFICATION_AREA, "Homework", seen),
        Anomaly(AnomalyKind.UNKNOWN_NOTIFICATION_AREA, "Absence", seen),
        Anomaly(AnomalyKind.API_VERSION_CHANGED, "24", seen - timedelta(days=2)),
    ]
    await coordinator.async_refresh()
    issue = issues.async_get_issue(DOMAIN, unknown)
    assert issue is not None and issue.translation_key == "unknown_notification_area"
    assert issue.translation_placeholders == {"details": "Absence, Homework"}
    assert issue.learn_more_url == ANOMALY_HELP[AnomalyKind.UNKNOWN_NOTIFICATION_AREA]
    assert issues.async_get_issue(DOMAIN, version) is None

    freezer.tick(timedelta(days=1, seconds=1))
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, unknown) is None


async def _ignored_issue_after_a_reload(hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula) -> str:
    await set_up(hass, freezer, options=REPORTING)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    aula.found = [Anomaly(AnomalyKind.UNREADABLE_RESPONSE, "weekly plans", dt_util.utcnow())]
    await entry.runtime_data.data_coordinator.async_refresh()
    issue = f"unreadable_response_{entry.entry_id}"
    ir.async_ignore_issue(hass, DOMAIN, issue, True)
    aula.found = []
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await entry.runtime_data.data_coordinator.async_refresh()
    return issue


async def test_an_ignored_issue_stays_ignored_through_a_reload_and_goes_with_the_entry(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula
) -> None:
    issue = await _ignored_issue_after_a_reload(hass, freezer, aula)
    found = ir.async_get(hass).async_get_issue(DOMAIN, issue)
    assert found is not None and found.dismissed_version is not None
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is None


async def test_an_issue_from_before_a_reload_goes_once_a_whole_window_passed_without_it(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula
) -> None:
    issue = await _ignored_issue_after_a_reload(hass, freezer, aula)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    freezer.tick(timedelta(days=1))
    await entry.runtime_data.data_coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is None


async def test_an_issue_names_ten_details_and_how_many_more(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula
) -> None:
    await set_up(hass, freezer, options=REPORTING)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    aula.found = [Anomaly(AnomalyKind.UNKNOWN_NOTIFICATION_AREA, f"Area{n:02}", dt_util.utcnow()) for n in range(12)]
    await entry.runtime_data.data_coordinator.async_refresh()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"unknown_notification_area_{entry.entry_id}")
    assert issue is not None and issue.translation_placeholders is not None
    assert issue.translation_placeholders["details"] == ", ".join(f"Area{n:02}" for n in range(10)) + " +2"


async def test_what_aula_sent_is_reported_when_the_login_fails_too(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, aula: FakeAula
) -> None:
    await set_up(hass, freezer, options=REPORTING)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    aula.found = [Anomaly(AnomalyKind.UNREADABLE_RESPONSE, "profiles", dt_util.utcnow())]
    aula.login_error = ParseError("Aula's answer of profiles could not be read")
    await entry.runtime_data.data_coordinator.async_refresh()
    assert not entry.runtime_data.data_coordinator.last_update_success
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"unreadable_response_{entry.entry_id}") is not None


def _anchor(heading: str) -> str:
    return re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-")


def test_every_issue_learns_more_at_the_section_of_its_own_title() -> None:
    root = Path(__file__).parent.parent
    sections = {_anchor(line.lstrip("#").strip()) for line in (root / "CONTRIBUTING.md").read_text().splitlines() if line.startswith("#")}
    titles = json.loads((root / "custom_components/aula_connect/translations/en.json").read_text())["issues"]
    for kind in AnomalyKind:
        anchor = _anchor(titles[kind.value]["title"])
        assert ANOMALY_HELP[kind] == f"{CONTRIBUTING_URL}#{anchor}" and anchor in sections


def test_the_action_offers_every_method_known_to_exist_that_it_reads() -> None:
    services = yaml.safe_load((Path(__file__).parent.parent / "custom_components" / DOMAIN / "services.yaml").read_text(encoding="utf-8"))
    selector = services["read"]["fields"]["method"]["selector"]["select"]
    readable = [method.name for method in METHODS.values() if method.readable]
    assert selector["custom_value"] is True
    assert selector["options"] == sorted(readable, key=str.lower)


FOR_CHILDREN = {
    "add_vacation": {"start": "2027-02-15", "end": "2027-02-16"},
    "add_pickup": {"name": "Mormor"},
}
"""The fields but the children of each action that sends a change for children."""


def test_every_action_that_sends_a_change_for_children_is_tried_without_one() -> None:
    assert sorted(service for service, command in CHANGING.items() if "child_ids" in CHANGES[command].schema) == sorted(FOR_CHILDREN)


@pytest.mark.parametrize("service", sorted(FOR_CHILDREN))
def test_a_change_for_children_is_refused_without_one_by_the_action_and_the_websocket_alike(service: str) -> None:
    command = CHANGING[service]
    schema = ACTIONS[service].schema
    fields = FOR_CHILDREN[service]
    schema({"device_id": ["device"], **fields})
    change_arguments(command, {"entry_id": "entry", "child_ids": [11], **fields})
    with pytest.raises(probatio.Invalid):
        schema({"device_id": [], **fields})
    with pytest.raises(probatio.Invalid):
        change_arguments(command, {"entry_id": "entry", "child_ids": [], **fields})


def test_the_action_that_checks_a_change_takes_the_id_its_unknown_error_gives() -> None:
    services = yaml.safe_load((Path(__file__).parent.parent / "custom_components" / DOMAIN / "services.yaml").read_text(encoding="utf-8"))
    assert services["check_change"]["fields"]["unsettled_id"]["required"] is True
