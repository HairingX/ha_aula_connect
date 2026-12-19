"""Home Assistant with this integration loadable, a check that it uses nothing deprecated, and
made-up Aula accounts."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from aula_connect import read_marks
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import ServiceRegistry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.aula_connect.aula_calendar_coordinator import AulaCalendarCoordinatorData
from custom_components.aula_connect.aula_data_coordinator import AulaDataCoordinatorData

from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.family_actions import FamilyActionError

from . import contract
from .fake_aula import CHILD, PARENT, PARENT_AT_SCHOOL, FakeAula

INSTALLED = {
    "binary_sensor.aula_school_today_alma_school": "Aula_school_today_Alma_School",
    "binary_sensor.aula_school_tomorrow_alma_school": "Aula_school_tomorrow_Alma_School",
    "binary_sensor.aula_unread_calendar": "Aula_unread_calendar",
    "binary_sensor.aula_unread_gallery": "Aula_unread_gallery",
    "binary_sensor.aula_unread_message": "Aula_unread_message",
    "binary_sensor.aula_unread_post": "Aula_unread_post",
    "binary_sensor.aula_unread_presence": "Aula_unread_presence",
    "binary_sensor.aula_vacation_request_alma_school": "Aula_vacation_request_Alma_School",
    "calendar.aula_birthdays_alma_school": "Aula_birthdays_Alma_School",
    "calendar.aula_easyiq_weekly_plans_alma_school": "Aula_easyiq_weekplan_Alma_School",
    "calendar.aula_events_alma_school": "Aula_events_Alma_School",
    "calendar.aula_events_pat_school": "Aula_events_Pat_School",
    "calendar.aula_newsletter_alma_school": "Aula_newsletter_Alma_School",
    "calendar.aula_weekly_plans_alma_school": "Aula_weekly_plan_Alma_School",
    "event.aula_new_event": "Aula_new_event",
    "event.aula_new_message": "Aula_new_message",
    "event.aula_new_photo": "Aula_new_photo",
    "image.aula_picture_alma_school": "Aula_picture_Alma_School",
    "sensor.aula_presence_alma_school": "Aula_presence_Alma_School",
    "sensor.aula_present_duration_alma_school": "Aula_presence_duration_Alma_School",
    "sensor.aula_school_end_alma_school": "Aula_school_end_Alma_School",
    "sensor.aula_school_start_alma_school": "Aula_school_start_Alma_School",
    "sensor.aula_status_alma_school": "Aula_status_Alma_School",
    "todo.aula_homework_alma_school": "Aula_homework_Alma_School",
}
"""Every entity an installation of the made-up account had before each child got a device, by its entity id, with its unique id."""

INSTALLED_SECOND = {
    entity_id.replace(".aula_", ".aula_2_"): unique_id.replace("Aula_", "Aula 2_", 1) for entity_id, unique_id in INSTALLED.items()
}
"""The same, for a second login set up under the name `Aula 2`."""

MIGRATED = {
    entity_id.replace("_homework_", "_important_"): unique_id.replace("_homework_", "_important_")
    .replace("_Alma_School", f"_{CHILD.id}")
    .replace("_Pat_School", f"_{PARENT_AT_SCHOOL.id}")
    for entity_id, unique_id in INSTALLED.items()
}
"""Every entity of INSTALLED once the entry is up to date: the list of homework renamed to what is
important, and the child's and the parent's entities keyed on their Aula ids."""


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> Iterator[None]:
    """Let Home Assistant load the integration from custom_components/."""
    yield


@pytest.fixture(autouse=True)
def no_pause_before_reading_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read a part of Aula once more at once, so that the tests take no real pause."""
    monkeypatch.setattr("custom_components.aula_connect.retry.RETRY_DELAY", timedelta(0))


@pytest.fixture(autouse=True)
def no_deprecated_usage(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Fail a test in which Home Assistant reports this integration using something deprecated."""
    yield
    reports = [
        record.getMessage()
        for phase in ("setup", "call")
        for record in caplog.get_records(phase)
        if "Detected that custom integration 'aula_connect'" in record.getMessage()
        or " was used from aula_connect" in record.getMessage()
    ]
    assert reports == []


EXCEPTIONS = {
    language: json.loads(
        (Path(__file__).parents[1] / "custom_components" / "aula_connect" / "translations" / f"{language}.json").read_text("utf-8")
    )["exceptions"]
    for language in ("en", "da")
}
"""The integration's texts of its errors, by language and key."""


def untranslated(key: str, placeholders: Mapping[str, object]) -> list[str]:
    """What is missing for an error of the integration to be shown in each language: its key, or a value its text names."""
    missing: list[str] = []
    for language, texts in EXCEPTIONS.items():
        if key not in texts:
            missing.append(f"{language}: {key}")
            continue
        missing += [f"{language}: {key} {{{name}}}" for name in re.findall(r"\{(\w+)\}", texts[key]["message"]) if name not in placeholders]
    return missing


@pytest.fixture(autouse=True)
def every_error_raised_is_translated(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fail a test in which the integration makes an error whose text is missing in a language, or
    with other placeholders than the contract declares for its key."""
    made: list[tuple[str, Mapping[str, object]]] = []
    family_init = FamilyActionError.__init__
    home_assistant_init = HomeAssistantError.__init__

    def family_error(self: FamilyActionError, translation_key: str, message: str, placeholders: dict[str, str] | None = None) -> None:
        made.append((translation_key, placeholders or {}))
        family_init(self, translation_key, message, placeholders)

    def home_assistant_error(self: HomeAssistantError, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("translation_domain") == DOMAIN:
            made.append((kwargs["translation_key"], kwargs.get("translation_placeholders") or {}))
        home_assistant_init(self, *args, **kwargs)

    monkeypatch.setattr(FamilyActionError, "__init__", family_error)
    monkeypatch.setattr(HomeAssistantError, "__init__", home_assistant_error)
    yield
    assert [missing for key, placeholders in made for missing in untranslated(key, placeholders)] == []
    assert [problem for key, placeholders in made for problem in contract.placeholder_problems(key, placeholders)] == []


@pytest.fixture(autouse=True)
def installed_before(request: pytest.FixtureRequest) -> None:
    """Register the made-up account's entities as an installation from before had them, unless the test is a fresh installation."""
    if "hass" not in request.fixturenames or "fresh_install" in request.keywords:
        return
    registry = er.async_get(request.getfixturevalue("hass"))
    for entity_id, unique_id in {**INSTALLED, **INSTALLED_SECOND}.items():
        domain, object_id = entity_id.split(".")
        registry.async_get_or_create(domain, DOMAIN, unique_id, suggested_object_id=object_id)


@pytest.fixture(autouse=True)
def no_wait_to_read_marks_again() -> Iterator[None]:
    """Read Aula's marks of what was seen again at once in the diagnostics, not seconds later."""
    with patch.object(read_marks, "RECHECK_AFTER", timedelta(0)):
        yield


@pytest.fixture
def aula_without_children() -> Iterator[None]:
    """An Aula account with no children, no messages and no notifications."""
    data = AulaDataCoordinatorData("Aula", 23, [], [], [], [], [])
    calendar = AulaCalendarCoordinatorData([], [], [], [], [])
    client = MagicMock(
        connection_check=AsyncMock(),
        aula_version=23,
        has_widget=MagicMock(return_value=False),
        read_everything=AsyncMock(return_value=[]),
        anomalies=MagicMock(return_value=()),
        widget_probe=None,
        read=AsyncMock(return_value={"endpoint": "profiles.getProfileContext"}),
        responses=MagicMock(return_value={"aula_api_version": 23, "exchanges": [], "shapes": {}}),
    )
    with (
        patch("custom_components.aula_connect.AulaClient", return_value=client),
        patch("custom_components.aula_connect.AulaDataCoordinator._fetch_data", AsyncMock(return_value=data)),
        patch("custom_components.aula_connect.AulaCalendarCoordinator._fetch_data", AsyncMock(return_value=calendar)),
    ):
        yield


@pytest.fixture
def aula() -> Iterator[FakeAula]:
    """A made-up Aula account with one parent and one child, in place of the real client."""
    fake = FakeAula(PARENT)
    with patch("custom_components.aula_connect.AulaClient", return_value=fake):
        yield fake


@pytest.fixture(autouse=True)
def answers_held_to_the_contract(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[contract.Exchanges]:
    """Fail a test in which a websocket command held to the contract answers, sends or refuses
    with what the contract does not have; in a test marked `transcript`, compare its exchanges with
    the transcript of that name, those of the marker's `commands` alone where it names them."""
    exchanges = contract.Exchanges()
    handle = ActiveConnection.async_handle
    send = ActiveConnection.send_message

    def async_handle(self: ActiveConnection, msg: Any) -> None:
        exchanges.ask(self, msg)
        handle(self, msg)

    def send_message(self: ActiveConnection, msg: bytes | str | dict[str, Any]) -> None:
        exchanges.answer(self, msg)
        send(self, msg)

    monkeypatch.setattr(ActiveConnection, "async_handle", async_handle)
    monkeypatch.setattr(ActiveConnection, "send_message", send_message)
    yield exchanges
    if (marker := request.keywords.get("transcript")) is not None:
        record = os.environ.get(contract.RECORD) == "1"
        mark = cast(pytest.Mark, marker)
        recorded = exchanges.transcript()
        if (commands := mark.kwargs.get("commands")) is not None:
            recorded = {command: held for command, held in recorded.items() if command in commands}
        assert contract.Transcripts(contract.TRANSCRIPTS).differences(str(mark.args[0]), recorded, record) == []
    assert exchanges.problems == []


@pytest.fixture(autouse=True)
def actions_held_to_the_contract(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Fail a test in which an action held to the contract answers with what the contract does not
    have, or in which one held to it or pending raises an error that is not Home Assistant's own and
    that its keys do not list."""
    found: list[str] = []
    call = ServiceRegistry.async_call

    async def async_call(self: ServiceRegistry, domain: str, service: str, *args: Any, **kwargs: Any) -> Any:
        held = domain == DOMAIN and contract.held_action(service)
        named = service if held else contract.action_refusals_of(service) if domain == DOMAIN else None
        try:
            response = await call(self, domain, service, *args, **kwargs)
        except HomeAssistantError as err:
            if named is not None and not contract.raised_by_core(err):
                found.extend(contract.action_error_problems(named, err.translation_key if err.translation_domain == DOMAIN else None))
            raise
        if held and response is not None:
            found.extend(contract.action_problems(service, response))
        return response

    monkeypatch.setattr(ServiceRegistry, "async_call", async_call)
    yield found
    assert found == []
