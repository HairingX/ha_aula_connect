"""Tests of a value Aula sends that Aula Connect does not know: sent as `unknown`, every API name
read from a table keyed by the library's own enum, and one repair issue for every login together."""

from __future__ import annotations

from datetime import timedelta
from enum import Enum
import json
from typing import Any

import aula_connect.api.models.module as library
from aula_connect import Anomaly, AnomalyKind, AulaUnknown, known_value, unknown_values
from aula_connect.api.models.constants import AulaCalendarEventType
from aula_connect.api.models.module import AulaDailyOverview
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.aula_connect import enums
from custom_components.aula_connect.const import ANOMALY_HELP, DOMAIN
from custom_components.aula_connect.unknown_values import unknown_value_issue_id

from .contract import CONTRACT
from .fake_aula import SCHOOL, FakeAula
from .keys import send_keyed
from .test_calendars import set_up
from .test_unsettled import second_login
from .test_websocket_api import event_detail

STATUS = "presence.getDailyOverview status"
"""The field the library names an unknown status of a daily overview by."""

EVENT_TYPE = "calendar.getEventById type"
"""The field the library names an unknown type of an event read alone by."""

COMPUTED = {"day_kind", "presence_state", "presence_phase"}
"""The enums with the fallback `unknown` that Aula Connect computes rather than reads from a table."""

NAMED_BY_AULA_CONNECT = {"attachment_format": {"pdf"}}
"""The values that Aula Connect tells by more than Aula's own value."""

OTHERWISE_NAMED: dict[str, set[Enum]] = {"hours_kind": {library.AulaOpeningHoursType.CLOSED_DAY}}
"""The library's values that an enum leaves to another: a closed day is a closure's reason."""


def _issues(hass: HomeAssistant) -> dict[str, ir.IssueEntry]:
    return {issue_id: issue for (domain, issue_id), issue in ir.async_get(hass).issues.items() if domain == DOMAIN and issue_id.startswith("unknown_value_")}


def _unknown_status(value: Any = 25) -> Anomaly:
    return Anomaly(AnomalyKind.UNKNOWN_VALUE, STATUS, dt_util.utcnow(), field=STATUS, value=value)


def test_every_library_value_has_an_api_name() -> None:
    for name, (kind, table) in enums.READ.items():
        assert set(table) | OTHERWISE_NAMED.get(name, set()) == set(kind), name
        assert enums.UNKNOWN not in table.values(), name


def test_every_unknown_fallback_enum_is_keyed_by_a_library_enum() -> None:
    defs = CONTRACT["$defs"]
    fallbacks = {name for name, spec in CONTRACT["enums"].items() if "fallback" in spec}
    assert all(CONTRACT["enums"][name]["fallback"] == "unknown" for name in fallbacks)
    assert set(enums.READ) == fallbacks - COMPUTED
    for name, (kind, table) in enums.READ.items():
        assert issubclass(kind, Enum) and kind.__module__.startswith("aula_connect."), name
        assert all(isinstance(key, kind) for key in table), name
        assert {*table.values(), *NAMED_BY_AULA_CONNECT.get(name, set()), "unknown"} == set(defs[name]["enum"]), name
        assert enums.mapped(table, AulaUnknown("a field", "a value Aula adds")) == "unknown", name
    assert "other" not in {value for name in fallbacks - {"calendar_event_type"} for value in defs[name]["enum"]}


async def test_an_unknown_value_is_unknown_and_raises_one_repair_issue(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaUnknown(STATUS, 25))]
    aula.found = [_unknown_status(), _unknown_status()]
    await set_up(hass, freezer)
    status = hass.states.get("sensor.aula_status_alma_school")
    assert status is not None and status.state == "unknown"
    issue_id = unknown_value_issue_id(STATUS, 25)
    assert list(_issues(hass)) == [issue_id]
    issue = _issues(hass)[issue_id]
    assert (issue.translation_key, issue.translation_placeholders, issue.data) == ("unknown_value", {"field": STATUS, "value": "25"}, {"field": STATUS, "value": "25"})
    assert issue.is_persistent and not issue.is_fixable and issue.severity is ir.IssueSeverity.WARNING
    assert issue.learn_more_url == ANOMALY_HELP[AnomalyKind.UNKNOWN_VALUE]
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"unknown_value_{entry.entry_id}") is None


def test_the_issue_of_an_unknown_value_is_named_by_its_field_and_value_alone() -> None:
    assert unknown_value_issue_id(STATUS, 25) == unknown_value_issue_id(STATUS, 25)
    assert len({unknown_value_issue_id(STATUS, 25), unknown_value_issue_id(STATUS, "25"), unknown_value_issue_id("other field", 25)}) == 3
    assert unknown_value_issue_id(STATUS, 25).removeprefix("unknown_value_").isalnum()


async def test_one_issue_for_a_value_met_by_two_logins(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    aula.found = [_unknown_status()]
    await set_up(hass, freezer)
    await second_login(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        await entry.runtime_data.data_coordinator.async_refresh()
    assert list(_issues(hass)) == [unknown_value_issue_id(STATUS, 25)]


async def test_the_unknown_value_issue_survives_a_restart_and_goes_once_known(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    for value in (25, 3):
        ir.async_create_issue(
            hass,
            DOMAIN,
            unknown_value_issue_id(STATUS, value),
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="unknown_value",
            translation_placeholders={"field": STATUS, "value": json.dumps(value)},
            data={"field": STATUS, "value": json.dumps(value)},
        )
    ir.async_create_issue(
        hass,
        DOMAIN,
        unknown_value_issue_id("a field the library reads no more", 1),
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="unknown_value",
        data={"field": "a field the library reads no more", "value": "1"},
    )
    ir.async_create_issue(
        hass, DOMAIN, unknown_value_issue_id(STATUS, "untold"), is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key="unknown_value"
    )
    await set_up(hass, freezer)
    assert list(_issues(hass)) == [unknown_value_issue_id(STATUS, 25)]
    [entry] = hass.config_entries.async_entries(DOMAIN)
    freezer.tick(timedelta(days=3))
    await entry.runtime_data.data_coordinator.async_refresh()
    assert list(_issues(hass)) == [unknown_value_issue_id(STATUS, 25)]


async def test_the_last_login_removed_takes_the_unknown_value_issues_with_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.found = [_unknown_status()]
    await set_up(hass, freezer)
    other = await second_login(hass)
    assert await hass.config_entries.async_remove(other)
    assert list(_issues(hass)) == [unknown_value_issue_id(STATUS, 25)]
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert _issues(hass) == {}


async def test_an_unknown_value_is_raised_whatever_the_option_to_report_what_is_new(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.found = [_unknown_status(), Anomaly(AnomalyKind.UNKNOWN_SHAPE, "GET calendar.x: data.new (bool)", dt_util.utcnow())]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert list(_issues(hass)) == [unknown_value_issue_id(STATUS, 25)]
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"unknown_shape_{entry.entry_id}") is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"unknown_value_{entry.entry_id}") is None


async def test_aulas_other_event_type_is_other_and_raises_no_issue(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    assert await async_setup_component(hass, "calendar", {})
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    found: list[str] = []
    for kind in (AulaCalendarEventType.OTHER, AulaUnknown(EVENT_TYPE, "brand_new")):
        aula.event_details[3] = event_detail(type=kind)
        await send_keyed(client, {"type": "aula_connect/event/get", "entry_id": entry.entry_id, "event_id": 3})
        answer = await client.receive_json()
        assert answer["success"], answer
        found.append(answer["result"]["event"]["type"])
    assert found == ["other", "unknown"]
    assert known_value(EVENT_TYPE, "other") and not known_value(EVENT_TYPE, "brand_new")
    assert unknown_values(event_detail(type=AulaCalendarEventType.OTHER)) == []
