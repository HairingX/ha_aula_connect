"""Tests that the README names the entities and attributes the integration has, and no others."""

from __future__ import annotations

from aula_connect.api.models.module import AulaPresenceStatus
import re
from datetime import time
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from aula_connect.api.models.aula_notification_models import (
    AulaFileScanFailedPostNotification,
    AulaNewCommonFileNotification,
    AulaNewMessagePrivateInboxNotification,
    AulaPostSharedWithMeNotification,
    AulaPostWasReportedNotification,
    AulaSubstituteAddedNotification,
    AulaVacationResponseRequiredNotification,
)
from aula_connect.api.models.module import AulaDailyOverview, AulaLocation

from custom_components.aula_connect.const import DOMAIN

from .fake_aula import SCHOOL, FakeAula
from .test_calendars import set_up
from .test_family_entities import message_thread, note, photo_and_event

README = Path(__file__).parent.parent / "README.md"
ROW = re.compile(r"^\| `(?P<entity>[a-z_]+\.[a-z_<>]+)` \|[^|]*\|(?P<attributes>[^|]*)\|$", re.MULTILINE)
ENTITY_ATTRIBUTES = {
    "friendly_name",
    "icon",
    "device_class",
    "unit_of_measurement",
    "state_class",
    "options",
    "supported_features",
    "event_types",
    "access_token",
    "entity_picture",
}
CALENDAR_ATTRIBUTES = {"message", "all_day", "start_time", "end_time", "location", "description", "offset_reached"}


def _documented() -> dict[str, set[str]]:
    return {
        row["entity"]: set(re.findall(r"`([a-z_]+)`", row["attributes"])) for row in ROW.finditer(README.read_text())
    }


async def created_entities(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> dict[str, set[str]]:
    """The entities set up for the made-up account, each Aula told something of, by their entity
    id with the child, the parent and the institution as placeholders, with their own attributes."""
    aula.daily_overviews = [
        AulaDailyOverview(
            id=1,
            institution_profile=SCHOOL,
            status=AulaPresenceStatus.PHYSICAL_PLACEMENT,
            check_in_time=time(8, 5),
            check_in_time_expected=time(8, 0),
            is_default_check_in_time_expected=False,
            check_out_time_expected=time(15, 30),
            is_default_check_out_time_expected=False,
            exit_with="Pat",
            location=AulaLocation(description="By the window", id=1, name="Library", icon="book"),
        )
    ]
    await set_up(hass, freezer)
    aula.message_threads = [message_thread(1, "m1")]
    aula.notifications = [
        *photo_and_event(),
        note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "2", title="Juleklip", post_id=2),
        note(AulaSubstituteAddedNotification, "SubstituteAdded", "Schedule", "3", event_id=3),
        note(AulaVacationResponseRequiredNotification, "VacationResponseRequired", "Presence", "4", vacation_registration_response_id=4),
        note(AulaNewMessagePrivateInboxNotification, "NewMessagePrivateInbox", "Messages", "1", thread_id=1),
        note(AulaNewCommonFileNotification, "NewCommonFile", "Documents", "5", common_file_id=5),
        note(AulaPostWasReportedNotification, "PostWasReported", "Administration", "6", post_id=6),
        note(AulaFileScanFailedPostNotification, "FileScanFailedPost", "FileScanning", "7", post_id=7),
    ]
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_read_everything()
    await hass.async_block_till_done()
    return {
        state.entity_id.replace("alma_school", "<child>_<institution>").replace(
            "pat_school", "<parent>_<institution>"
        ): set(state.attributes) - ENTITY_ATTRIBUTES - (CALENDAR_ATTRIBUTES if state.domain == "calendar" else set())
        for state in hass.states.async_all()
        if state.entity_id.split(".")[1].startswith("aula_")
    }


@pytest.mark.fresh_install
async def test_the_readme_lists_every_entity_with_its_attributes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    assert _documented() == await created_entities(hass, aula, freezer)
