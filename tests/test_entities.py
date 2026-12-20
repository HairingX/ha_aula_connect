"""Tests of the sensors and binary sensors of an Aula login, read from a made-up Aula account."""

from __future__ import annotations

from aula_connect.api.models.aula_open_enums import DAILY_OVERVIEW_STATUS
from aula_connect.api.models.module import AulaPresenceStatus
import itertools
import json
from datetime import date, time
from pathlib import Path
from typing import Any, TypeVar
from unittest.mock import patch

import pytest
from aula_connect.api.models.aula_notification_models import (
    AulaAlbumSharedNotification,
    AulaInvitedToEventResponseRequiredNotification,
    AulaMediaAddedToAlbumNotification,
    AulaNewMediaNotification,
    AulaPostWasDeletedNotification,
    AulaVacationResponseRequiredNotification,
)
from aula_connect.api.models.module import (
    AulaNotification,
    AulaDailyOverview,
    AulaPresenceActivityType,
    AulaPresencePlan,
    AulaRepeatPattern,
    AulaLocation,
    AulaMessageText,
    AulaMessageThread,
    AulaPostNotification,
    AulaThreadRecipient,
    NotificationType,
)
from aula_connect.api.models.aula_message_thread_models import AulaMessagePreview
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_fire_time_changed


from .contract import CONTRACT
from .fake_aula import SCHOOL, FakeAula
from .test_calendars import at, event, set_up

NOTIFICATION = TypeVar("NOTIFICATION", bound=AulaNotification)
_NOTIFICATION_IDS = itertools.count(1)

TRANSLATIONS = Path(__file__).parent.parent / "custom_components" / "aula_connect" / "translations"
COMMON_ATTRIBUTES = {"friendly_name", "icon", "device_class", "unit_of_measurement", "state_class", "options"}


@pytest.mark.parametrize(
    ("status", "phase", "state"),
    [
        (0, "expected", "not_arrived"),
        (1, "not_coming", "sick"),
        (2, "not_coming", "absent"),
        (3, "in_care", "present"),
        (8, "gone", "gone"),
        (12, "unknown", "unknown"),
    ],
    ids=["not arrived", "sick", "absent", "present", "gone", "unknown"],
)
async def test_the_presence_is_the_phase_of_the_state_the_status_names_as_the_api_does(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, status: int, phase: str, state: str
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=DAILY_OVERVIEW_STATUS.read(status))]
    await set_up(hass, freezer)
    presence = hass.states.get("sensor.aula_presence_alma_school")
    assert presence is not None and presence.state == phase
    status_state = hass.states.get("sensor.aula_status_alma_school")
    assert status_state is not None and status_state.state == state
    assert status_state.attributes["phase"] == (None if phase == "unknown" else phase)
    assert status_state.attributes["date"] == "2026-12-28"


@pytest.mark.parametrize("language", ["en", "da"])
async def test_the_status_s_and_the_presence_s_states_are_the_api_s_each_translated(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, language: str
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PRESENT)]
    await set_up(hass, freezer)
    translated = json.loads((TRANSLATIONS / f"{language}.json").read_text())["entity"]["sensor"]
    for key, enum in (("status", "presence_state"), ("presence", "presence_phase")):
        state = hass.states.get(f"sensor.aula_{key}_alma_school")
        assert state is not None
        assert set(state.attributes["options"]) == set(CONTRACT["$defs"][enum]["enum"]) - {"unknown"}
        assert set(translated[key]["state"]) == set(state.attributes["options"])


@pytest.mark.parametrize("language", ["en", "da"])
async def test_every_attribute_has_a_name(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, language: str
) -> None:
    await set_up(hass, freezer)
    translations = json.loads((TRANSLATIONS / f"{language}.json").read_text())["entity"]
    registry = er.async_get(hass)
    for state in hass.states.async_all(["sensor", "binary_sensor"]):
        entry = registry.async_get(state.entity_id)
        assert entry is not None and entry.translation_key is not None
        named = translations[state.domain][entry.translation_key].get("state_attributes", {})
        assert set(state.attributes) - COMMON_ATTRIBUTES <= set(named), state.entity_id


async def test_the_status_shows_where_the_child_is_and_the_comment_of_the_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    location = AulaLocation(description="By the lake", id=4, name="Forest", icon="tree")
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PHYSICAL_PLACEMENT, location=location, check_in_time=time(8))]
    await set_up(hass, freezer)
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None
    assert state.state == "physical_placement"
    assert state.attributes["location_name"] == "Forest"
    assert state.attributes["location_description"] == "By the lake"
    assert state.attributes["location_icon"] == "tree"
    assert state.attributes["institution_name"] == "School"
    assert state.attributes["check_in_time"] == time(8)


async def test_the_status_is_of_the_new_day_from_midnight_unknown_until_its_overview_is_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.CHECKED_OUT, check_in_time=time(8), check_out_time=time(14))]
    await set_up(hass, freezer)
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "gone"
    reads = aula.reads.count("get_daily_overviews")
    freezer.move_to(at(29, 0, 0))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.aula_status_alma_school")
    assert state is not None and state.state == "unknown"
    assert state.attributes["check_in_time"] is None and state.attributes["date"] == "2026-12-29"
    assert aula.reads.count("get_daily_overviews") == reads


@pytest.mark.parametrize(
    ("status", "check_in", "check_out", "minutes"),
    [
        (8, time(8, 0), time(14, 30), "390"),
        (3, time(8, 0), None, "120"),
        (0, time(11, 0), None, "unknown"),
        (1, None, None, "unknown"),
        (12, None, None, "unknown"),
    ],
    ids=["gone", "checked in", "before arrival", "sick", "unknown"],
)
async def test_presence_duration_stops_at_check_out_or_leaving_care(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    status: int,
    check_in: time | None,
    check_out: time | None,
    minutes: str,
) -> None:
    aula.daily_overviews = [
        AulaDailyOverview(
            id=1, institution_profile=SCHOOL, status=DAILY_OVERVIEW_STATUS.read(status), check_in_time=check_in, check_out_time=check_out
        )
    ]
    await set_up(hass, freezer)
    state = hass.states.get("sensor.aula_present_duration_alma_school")
    assert state is not None
    assert state.state == minutes
    assert state.attributes["check_in_time"] == (check_in if status in (3, 8) else None)
    assert state.attributes["check_out_time"] == check_out


async def test_presence_duration_counts_on_each_minute_while_in_care(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PRESENT, check_in_time=time(8))]
    await set_up(hass, freezer)
    freezer.move_to(at(28, 10, 5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.aula_present_duration_alma_school")
    assert state is not None and state.state == "125"


@pytest.mark.parametrize(
    ("entry", "exit_time", "expected"),
    [
        (None, None, (None, None)),
        (time(8, 0), time(15, 30), (time(8, 0), time(15, 30))),
    ],
    ids=["default", "planned"],
)
async def test_default_times_are_never_planned(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    entry: time | None,
    exit_time: time | None,
    expected: tuple[time | None, time | None],
) -> None:
    default = entry is None
    aula.presence_plans = [
        AulaPresencePlan(5, 11, date(2026, 12, 28), AulaPresenceActivityType.PICKED_UP_BY, entry or time(5), exit_time or time(23, 59), "Kim Sample",
                         None, None, None, None, AulaRepeatPattern.NEVER, date(2026, 12, 28), None, False, default, default, False)
    ]
    await set_up(hass, freezer)
    for entity_id in ("sensor.aula_status_alma_school", "sensor.aula_presence_alma_school"):
        state = hass.states.get(entity_id)
        assert state is not None
        assert (state.attributes["check_in_time_expected"], state.attributes["check_out_time_expected"]) == expected
        assert state.attributes["exit_with"] == "Kim Sample"


async def test_a_failed_overview_read_makes_todays_state_null_and_the_entities_unavailable(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.daily_overviews = [
        AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.CHECKED_OUT, check_in_time=time(8), check_out_time=time(9))
    ]
    await set_up(hass, freezer)
    with patch.object(aula, "get_daily_overviews", side_effect=RuntimeError("down")):
        await async_setup_component(hass, "homeassistant", {})
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": "sensor.aula_present_duration_alma_school"}, blocking=True
        )
        await hass.async_block_till_done()
    for key in ("status", "presence", "present_duration"):
        state = hass.states.get(f"sensor.aula_{key}_alma_school")
        assert state is not None and state.state == "unavailable", key
    school = hass.states.get("binary_sensor.aula_school_today_alma_school")
    assert school is not None and school.state != "unavailable"


async def test_a_daily_overview_missing_from_one_read_is_read_again_and_the_presence_stays(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    overview = AulaDailyOverview(id=1, institution_profile=SCHOOL, status=AulaPresenceStatus.PRESENT)
    aula.daily_overviews = [overview]
    await set_up(hass, freezer)
    with patch.object(aula, "get_daily_overviews", side_effect=[[], [overview]]):
        await async_setup_component(hass, "homeassistant", {})
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": "sensor.aula_presence_alma_school"}, blocking=True
        )
        await hass.async_block_till_done()
    state = hass.states.get("sensor.aula_presence_alma_school")
    assert state is not None and state.state != "unavailable"


def thread(subject: str, **fields: Any) -> AulaMessageThread:
    values: dict[str, Any] = {
        "extra_recipients_count": 0,
        "id": len(subject),
        "institution_code": "S1",
        "is_archived": False,
        "is_thread_or_subscription_deleted": False,
        "marked": False,
        "muted": False,
        "read": False,
        "recipients": [],
        "regarding_children": [],
        "sensitive": False,
        "started_datetime": at(27, 9),
        "subject": subject,
    }
    values.update(fields)
    return AulaMessageThread(**values)


def recipient(name: str) -> AulaThreadRecipient:
    return AulaThreadRecipient(answer_directly_name=name, full_name=f"{name} Example", metadata="")


def notification(kind: type[NOTIFICATION], badge: bool = True, **fields: Any) -> NOTIFICATION:
    values: dict[str, Any] = {
        "notification_area": str(kind.NOTIFICATION_AREA or ""),
        "notification_event_type": "",
        "notification_id": f"{kind.__name__}:{next(_NOTIFICATION_IDS)}",
        "notification_type": NotificationType.BADGE if badge else NotificationType.ALERT,
        "expires": at(31, 9),
        "triggered": at(27, 9),
        "institution_code": "S1",
        "institution_profile_id": 11,
    }
    values.update(fields)
    return kind(**values)


def _attributes(hass: HomeAssistant, entity_id: str, *names: str) -> tuple[str, dict[str, Any]]:
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state, {name: state.attributes[name] for name in names}


async def test_the_unread_message_describes_the_first_thread_not_muted(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    latest = AulaMessagePreview(id="m1", send_datetime=at(27, 9, 30), text=AulaMessageText(html="<p>Bring boots</p>"))
    aula.message_threads = [
        thread("Read", id=1, read=True),
        thread("Muted", id=2, muted=True),
        thread(
            "Trip",
            recipients=[recipient("Jane"), recipient("John")],
            extra_recipients_count=2,
            marked=True,
            latest_message=latest,
        ),
        thread("Later", id=5),
    ]
    await set_up(hass, freezer)
    assert _attributes(
        hass, "binary_sensor.aula_unread_message", "total", "subject", "text", "timestamp", "recipients", "muted", "marked"
    ) == (
        "on",
        {
            "total": 3,
            "subject": "Trip",
            "text": "<p>Bring boots</p>",
            "timestamp": at(27, 9, 30),
            "recipients": "Jane, John, +2",
            "muted": False,
            "marked": True,
        },
    )


async def test_the_unread_message_says_nothing_of_a_thread_where_its_login_belongs_to_someone_and_does_not_share_its_messages(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    latest = AulaMessagePreview(id="m1", send_datetime=at(27, 9, 30), text=AulaMessageText(html="<p>Bring boots</p>"))
    aula.message_threads = [thread("Trip", recipients=[recipient("Jane")], latest_message=latest)]
    aula.notifications = [
        notification(AulaPostNotification, title="Juleklip"),
        notification(
            AulaVacationResponseRequiredNotification,
            notification_area="Presence",
            end_datetime=at(31, 0),
            is_presence_times_required=False,
            message_text="Will Alma be there?",
            related_child_institution_profile_id=11,
            related_child_name="Alma",
            response_deadline=at(29, 12),
            start_datetime=at(30, 0),
            vacation_registration_response_id=1,
            vacation_request_name="Christmas",
        ),
        notification(
            AulaInvitedToEventResponseRequiredNotification, notification_area="Calendar", event_id=1, title="Meeting", is_all_day_event=True, start_datetime=at(30, 0), end_datetime=at(31, 0)
        ),
    ]
    await set_up(hass, freezer, options={"person": "person.pat", "shared_rights": ["day", "unread"]})
    assert _attributes(hass, "binary_sensor.aula_unread_message", "total", "subject", "text", "recipients") == (
        "on",
        {"total": 1, "subject": None, "text": None, "recipients": None},
    )
    assert _attributes(hass, "binary_sensor.aula_unread_post", "title")[1] == {"title": None}
    assert _attributes(hass, "binary_sensor.aula_unread_presence", "title")[1] == {"title": "Christmas"}
    assert _attributes(hass, "binary_sensor.aula_unread_calendar", "title")[1]["title"] is not None


async def test_only_muted_unread_messages_describe_the_first_of_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    preview = AulaMessagePreview(id="m1", send_datetime=at(27, 9, 30))
    aula.message_threads = [thread("Muted", muted=True, latest_message=preview), thread("Also muted", muted=True)]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_message", "total", "subject", "text", "timestamp", "muted") == (
        "on",
        {"total": 2, "subject": "Muted", "text": None, "timestamp": at(27, 9, 30), "muted": True},
    )


async def test_a_sensitive_message_shows_neither_its_subject_nor_its_text(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    latest = AulaMessagePreview(id="m1", send_datetime=at(27, 9, 30), text=AulaMessageText(html="<p>Private</p>"))
    aula.message_threads = [thread("Private matter", sensitive=True, latest_message=latest)]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_message", "subject", "text", "sensitive") == (
        "on",
        {
            "subject": "Sensitive",
            "text": "This message is sensitive. Please log into Aula to read it.",
            "sensitive": True,
        },
    )


async def test_recipients_aula_does_not_name_are_counted(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.message_threads = [thread("To many", extra_recipients_count=3)]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_message", "recipients") == ("on", {"recipients": "+3"})


async def test_the_unseen_pictures_are_counted_by_album(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [
        notification(AulaMediaAddedToAlbumNotification, album_id=1, media_ids=[1, 2, 3]),
        notification(AulaNewMediaNotification, album_id=1, media_id=3),
        notification(AulaNewMediaNotification, album_id=2, media_id=4),
        notification(AulaPostNotification, title="Not a photo"),
    ]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_gallery", "total") == ("on", {"total": 2})


async def test_an_album_shared_without_pictures_is_counted_as_one_unseen(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [notification(AulaAlbumSharedNotification, notification_area="Gallery", album_id=1)]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_gallery", "total") == ("on", {"total": 1})


async def test_the_unread_calendar_counts_each_item_with_a_badge_and_describes_the_first_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    def invitation(title: str, badge: bool) -> AulaInvitedToEventResponseRequiredNotification:
        return notification(
            AulaInvitedToEventResponseRequiredNotification,
            badge,
            notification_area="Calendar",
            event_id=len(title),
            title=title,
            is_all_day_event=True,
            start_datetime=at(30, 0),
            end_datetime=at(31, 0),
        )

    aula.notifications = [invitation("Badge", True), invitation("Alert", False), invitation("Second alert", False)]
    await set_up(hass, freezer)
    assert _attributes(
        hass, "binary_sensor.aula_unread_calendar", "total", "alert", "title", "all_day", "start_datetime", "end_datetime"
    ) == (
        "on",
        {
            "total": 1,
            "alert": False,
            "title": "Badge",
            "all_day": True,
            "start_datetime": at(30, 0),
            "end_datetime": at(31, 0),
        },
    )


async def test_the_unread_posts_count_each_post_with_a_badge_once_and_describe_the_first_unread_with_an_alert(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [
        notification(AulaPostNotification, True, title="First", post_id=1),
        notification(AulaPostNotification, True, title="First", post_id=1, notification_id="PostSharedWithMe:1:Badge"),
        notification(AulaPostNotification, False, title="First", post_id=1, notification_id="PostSharedWithMe:1:Alert"),
        notification(AulaPostNotification, True, title="Second", post_id=2),
        notification(AulaPostNotification, False, title="Alert", post_id=3),
    ]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_post", "total", "alert", "title") == (
        "on",
        {"total": 2, "alert": True, "title": "First"},
    )


async def test_an_unread_notification_of_the_posts_that_names_no_post_is_neither_counted_nor_described(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.notifications = [
        notification(AulaPostWasDeletedNotification, notification_area="Posts", title="Slettet", post_title="Juleklip"),
        notification(AulaPostNotification, True, title="Second", post_id=2),
    ]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_post", "total", "alert", "title") == (
        "on",
        {"total": 1, "alert": False, "title": "Second"},
    )


async def test_the_unread_presence_counts_each_request_with_a_badge_and_describes_the_first_unread_with_an_alert(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    def request(name: str, badge: bool) -> AulaVacationResponseRequiredNotification:
        return notification(
            AulaVacationResponseRequiredNotification,
            badge,
            notification_id=f"VacationRequest:{name}:{'Badge' if badge else 'Alert'}",
            notification_area="Presence",
            end_datetime=at(31, 0),
            is_presence_times_required=False,
            message_text=f"Will {name} be there?",
            related_child_institution_profile_id=11,
            related_child_name="Alma",
            response_deadline=at(29, 12),
            start_datetime=at(30, 0),
            vacation_registration_response_id=len(name),
            vacation_request_name=name,
        )

    aula.notifications = [request("Easter", False), request("Christmas", True), request("Winter", True), request("Winter", False)]
    await set_up(hass, freezer)
    assert _attributes(
        hass, "binary_sensor.aula_unread_presence", "total", "alert", "title", "text", "start_datetime", "end_datetime"
    ) == (
        "on",
        {
            "total": 2,
            "alert": True,
            "title": "Winter",
            "text": "Will Winter be there?",
            "start_datetime": at(30, 0),
            "end_datetime": at(31, 0),
        },
    )


async def test_an_alert_alone_is_neither_counted_nor_described_as_unread(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    """Aula counts only badges unread, and an alert can outlive its badge."""
    aula.notifications = [notification(AulaPostNotification, False, title="Alert", post_id=1)]
    await set_up(hass, freezer)
    assert _attributes(hass, "binary_sensor.aula_unread_post", "total", "alert", "title") == (
        "off",
        {"total": 0, "alert": False, "title": None},
    )


async def test_updating_an_entity_reads_aula_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    aula.message_threads = [thread("New")]
    aula.events[SCHOOL.id] = [event(1, "Trip", at(28, 15), at(28, 16))]
    freezer.move_to(at(28, 12, 1))
    await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant",
        "update_entity",
        {"entity_id": ["binary_sensor.aula_unread_message", "calendar.aula_events_alma_school"]},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert _attributes(hass, "binary_sensor.aula_unread_message", "subject") == ("on", {"subject": "New"})
    assert _attributes(hass, "calendar.aula_events_alma_school", "message") == ("off", {"message": "⭐ Trip"})
