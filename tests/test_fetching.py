"""Tests of when the data coordinator reads each part of Aula: the notifications at each refresh,
the rest when it is due or the notifications of it change."""

from __future__ import annotations

from aula_connect.api.models.module import AulaOpeningHoursType
import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.aula_errors import AulaCredentialError
from aula_connect.api.models.aula_notification_models import AulaVacationResponseRequiredNotification
from aula_connect.api.models.module import (
    AulaChildProfile,
    AulaDailyOverview,
    AulaMessageNotification,
    AulaOpeningDay,
    AulaPresenceActivityType,
    AulaPresencePlan,
    AulaPresenceStatus,
    AulaRepeatPattern,
    AulaPresenceConfiguration,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.aula_connect.const import DOMAIN

from .fake_aula import SCHOOL, FakeAula
from .test_calendars import at, set_up
from .test_entities import notification, thread


async def _at(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: datetime) -> list[str]:
    """What is read from Aula at the refresh due at `when`."""
    [entry] = hass.config_entries.async_entries(DOMAIN)
    aula: Any = entry.runtime_data.client
    aula.reads.clear()
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    return list(aula.reads)


def message_note(thread_id: int) -> AulaMessageNotification:
    return notification(
        AulaMessageNotification,
        notification_id=f"m{thread_id}",
        folder_id=None,
        message_text="",
        related_institution="",
        sender_name="",
        thread_id=thread_id,
    )


def request_note(response_id: int) -> AulaVacationResponseRequiredNotification:
    return notification(
        AulaVacationResponseRequiredNotification,
        notification_area="Presence",
        notification_id=f"p{response_id}",
        end_datetime=at(31, 0),
        is_presence_times_required=False,
        message_text="",
        related_child_institution_profile_id=11,
        related_child_name="Alma",
        response_deadline=at(29, 12),
        start_datetime=at(30, 0),
        vacation_registration_response_id=response_id,
        vacation_request_name="Christmas",
    )


def _overview(status: AulaPresenceStatus, **fields: Any) -> AulaDailyOverview:
    return AulaDailyOverview(id=1, institution_profile=SCHOOL, status=status, **fields)


async def test_the_notifications_are_read_at_each_refresh_and_the_threads_and_requests_once_an_hour(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    reads = await _at(hass, freezer, at(28, 10, 5))
    assert "get_notifications" in reads
    assert not {"get_message_thread_page", "get_vacation_requests"} & set(reads)
    reads = await _at(hass, freezer, at(28, 11, 0))
    assert {"get_notifications", "get_message_thread_page", "get_vacation_requests"} <= set(reads)


async def test_the_threads_are_read_when_a_notification_of_a_message_comes_or_goes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    aula.notifications = [message_note(2)]
    aula.message_threads = [thread("Trip", id=2, read=False)]
    assert "get_message_thread_page" in await _at(hass, freezer, at(28, 10, 5))
    assert "get_message_thread_page" not in await _at(hass, freezer, at(28, 10, 10))
    aula.notifications = []
    aula.message_threads = [thread("Trip", id=2, read=True)]
    assert "get_message_thread_page" in await _at(hass, freezer, at(28, 10, 15))
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.runtime_data.data_coordinator.mismatches == 0


async def test_unread_threads_no_notification_tells_of_are_counted_for_the_diagnostics(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.message_threads = [thread("Trip", id=3, read=False)]
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.runtime_data.data_coordinator.mismatches == 1


async def test_the_vacation_requests_are_read_when_a_notification_of_one_comes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    aula.notifications = [request_note(7)]
    assert "get_vacation_requests" in await _at(hass, freezer, at(28, 10, 5))
    assert "get_vacation_requests" not in await _at(hass, freezer, at(28, 10, 10))


async def test_the_threads_are_never_read_where_no_one_may_see_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options={"shared_rights": []})
    aula.notifications = [message_note(2)]
    assert "get_message_thread_page" not in await _at(hass, freezer, at(28, 11, 5))


async def test_updating_an_entity_reads_everything_at_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [_overview(AulaPresenceStatus.CHECKED_OUT)]
    await set_up(hass, freezer)
    aula.reads.clear()
    await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": ["sensor.aula_presence_alma_school"]}, blocking=True
    )
    await hass.async_block_till_done()
    assert {"get_notifications", "get_message_thread_page", "get_vacation_requests", "get_daily_overviews"} <= set(aula.reads)


async def test_a_child_gone_home_is_read_next_at_its_institutions_opening_and_never_at_midnight(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    """A read at midnight would date the status carried from the day before to the new date."""
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 29), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17, 0))]
    aula.daily_overviews = [_overview(AulaPresenceStatus.CHECKED_OUT)]
    await set_up(hass, freezer)
    for when in (at(28, 10, 5), at(28, 16, 0), at(29, 0, 0), at(29, 6, 25)):
        assert "get_daily_overviews" not in await _at(hass, freezer, when), when
    assert "get_daily_overviews" in await _at(hass, freezer, at(29, 6, 30))


async def test_a_child_expected_soon_is_read_every_five_minutes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [_overview(AulaPresenceStatus.NOT_PRESENT)]
    aula.presence_plans = [
        AulaPresencePlan(5, SCHOOL.id, date(2026, 12, 28), AulaPresenceActivityType.PICKED_UP_BY, time(10, 15), time(15), "Mor",
                         None, None, None, None, AulaRepeatPattern.NEVER, date(2026, 12, 28), None, False, False, False, False)
    ]
    await set_up(hass, freezer)
    assert "get_daily_overviews" in await _at(hass, freezer, at(28, 10, 5))


async def test_the_opening_hours_that_cannot_be_read_are_tried_again_an_hour_later_and_the_fallback_hours_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [_overview(AulaPresenceStatus.CHECKED_OUT)]
    with patch.object(aula, "get_opening_hours", side_effect=ConnectionError("down")) as failing:
        await set_up(hass, freezer)
        assert failing.call_count == 2
        assert "get_daily_overviews" not in await _at(hass, freezer, at(28, 10, 30))
        assert failing.call_count == 2
        assert "get_daily_overviews" not in await _at(hass, freezer, at(28, 11, 0))
        assert failing.call_count == 4
        assert "get_daily_overviews" in await _at(hass, freezer, at(29, 6, 0))


async def test_the_minutes_present_count_on_between_reads_of_aula(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [_overview(AulaPresenceStatus.PRESENT, check_in_time=time(8, 0))]
    await set_up(hass, freezer)
    state = hass.states.get("sensor.aula_present_duration_alma_school")
    assert state is not None and state.state == "120"
    freezer.move_to(at(28, 10, 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.aula_present_duration_alma_school")
    assert state is not None and state.state == "121"


async def test_the_minutes_present_stand_still_once_the_child_is_checked_out(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [_overview(AulaPresenceStatus.CHECKED_OUT, check_in_time=time(8, 0), check_out_time=time(9, 0))]
    await set_up(hass, freezer)
    freezer.move_to(at(28, 10, 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.aula_present_duration_alma_school")
    assert state is not None and state.state == "60"



@pytest.mark.parametrize("read", ["get_opening_hours", "get_closed_days"])
async def test_opening_hours_whose_login_aula_no_longer_accepts_ask_to_log_in_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, read: str
) -> None:
    with patch.object(aula, read, side_effect=AulaCredentialError("expired")):
        await set_up(hass, freezer, loads=False)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow.get("context", {}).get("source") for flow in flows] == ["reauth"]


async def test_a_round_that_times_out_leaves_what_it_read_to_be_read_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    aula.notifications = [message_note(3)]
    aula.message_threads = [thread("Trip", id=3, read=False)]

    async def hanging(children: list[AulaChildProfile]) -> list[AulaPresenceConfiguration]:
        freezer.tick(timedelta(minutes=5))
        await asyncio.sleep(3600)
        return []

    freezer.move_to(at(28, 11, 5))
    with patch.object(aula, "get_presence_configurations", hanging):
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.data.message_threads == []

    freezer.move_to(at(28, 11, 15))
    await coordinator.async_refresh()
    assert [found.id for found in coordinator.data.message_threads] == [3]


async def test_a_round_that_times_out_counts_no_mismatch_of_the_threads_it_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry.runtime_data.data_coordinator
    aula.notifications = [message_note(3)]
    aula.message_threads = [thread("Trip", id=3, read=False), thread("Party", id=4, read=False)]

    async def hanging(children: list[AulaChildProfile]) -> list[AulaPresenceConfiguration]:
        freezer.tick(timedelta(minutes=5))
        await asyncio.sleep(3600)
        return []

    freezer.move_to(at(28, 11, 5))
    with patch.object(aula, "get_presence_configurations", hanging):
        await coordinator.async_refresh()
    assert not coordinator.last_update_success

    freezer.move_to(at(28, 11, 15))
    await coordinator.async_refresh()
    assert {found.id for found in coordinator.data.message_threads} == {3, 4}
    assert coordinator.mismatches == 1
