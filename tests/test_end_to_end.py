"""Tests of the integration on the real Aula library, against the library's simulated Aula: the
MitID login of the setup, and the entities read from Aula's API."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from functools import partial
from typing import Any, cast
from unittest.mock import patch

import aiohttp
import pytest
from aula_connect.client import AulaClient
from aula_connect.login import AulaLoginClient
from aula_connect.testing import SimulatedAulaApi, SimulatedAulaLogin
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.aula_connect.auth_session import auth_session
from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.diagnostics import async_get_config_entry_diagnostics

from .test_login_flow import a_minute_later, run_flow
from .targets import targeted


PSEUDONYM_KEYS = ["5e" * 32, "ff99ae670797bcdd057ad3c3778310d987af37ac4ecbba2d5a6dbfb937d30331"]
"""Secrets the diagnostics replace who someone is with, fixed so that what each value becomes is
the same in every run: the second makes a guardian's relation to a child the name of another."""


CONTACT_FIELDS = {
    "id", "profileId", "fullName", "firstName", "guardian.id", "guardian.fullName", "guardian.firstName", "guardian.relation",
    "guardian.homePhoneNumber", "guardian.mobilePhoneNumber", "guardian.workPhoneNumber", "guardian.email", "street", "postalCode",
    "postalDistrict",
}
"""The fields of a child in a contact list that tell who someone is, as `_contact_fields` names them."""


def _contact_fields(contact: Any) -> dict[str, Any]:
    """The fields of a child in Aula's contact list that tell who someone is, its first guardian's
    and that guardian's address's among them."""
    guardian = contact["relations"][0]
    address = guardian["address"]
    return {
        **{name: contact[name] for name in ("id", "profileId", "fullName", "firstName")},
        **{
            f"guardian.{name}": guardian[name]
            for name in ("id", "fullName", "firstName", "relation", "homePhoneNumber", "mobilePhoneNumber", "workPhoneNumber", "email")
        },
        **{name: address[name] for name in ("street", "postalCode", "postalDistrict")},
    }


@pytest.fixture
def local_cookies() -> Iterator[None]:
    """Keep the cookies of the simulated Aula on 127.0.0.1, which aiohttp drops by default."""
    with patch("aiohttp.CookieJar", partial(aiohttp.CookieJar, unsafe=True)):
        yield


def open_every_day() -> list[dict[str, object]]:
    """Aula's opening hours from 6 to 18 on each day from yesterday to seven weeks ahead, past every
    day the tests ask, so that what they read is the same whatever day they run on."""
    today = dt_util.now().date()
    return [
        {"date": (today + timedelta(days=ahead)).isoformat(), "type": "general_opening_hours", "openTime": "06:00", "closeTime": "18:00"}
        for ahead in range(-1, 50)
    ]


@asynccontextmanager
async def set_up(
    hass: HomeAssistant, arrange: Callable[[SimulatedAulaApi], None]
) -> AsyncGenerator[tuple[SimulatedAulaLogin, SimulatedAulaApi]]:
    """Set up an entry through the MitID login against the simulated Aula that `arrange` fills."""
    async with SimulatedAulaLogin() as login, SimulatedAulaApi() as api:
        api.opening_hours = open_every_day()
        api.closed_days = []
        arrange(api)

        def login_client(session: aiohttp.ClientSession, **kwargs: Any) -> AulaLoginClient:
            return login.point(AulaLoginClient(session, **kwargs))

        def client(session: aiohttp.ClientSession, **kwargs: Any) -> AulaClient:
            aula = AulaClient(session, **kwargs)
            api.access_token = str(kwargs["access_token"])
            api.point(aula.api)
            return aula

        assert await async_setup_component(hass, "http", {})
        with (
            patch("custom_components.aula_connect.config_flow.AulaLoginClient", login_client),
            patch("custom_components.aula_connect.AulaClient", client),
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            flow_id = str(result["flow_id"])
            flows: Any = hass.config_entries.flow
            step = await flows.async_configure(flow_id, {"id": "Aula", "mitid_username": "parent"})
            assert step["type"] is FlowResultType.EXTERNAL_STEP
            session = auth_session(hass, flow_id)
            assert session is not None and session.task is not None
            async with asyncio.timeout(30):
                await session.task
            assert session.error is None
            assert (await run_flow(hass, flow_id, shared=RIGHTS))["type"] is FlowResultType.CREATE_ENTRY
            await hass.async_block_till_done()
            try:
                yield login, api
            finally:
                [entry] = hass.config_entries.async_entries(DOMAIN)
                assert await hass.config_entries.async_unload(entry.entry_id)
                a_minute_later(hass)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
@pytest.mark.parametrize("key", PSEUDONYM_KEYS)
async def test_a_setup_logs_in_with_mitid_and_reads_aula(hass: HomeAssistant, key: str) -> None:
    def arrange(api: SimulatedAulaApi) -> None:
        api.daily_overviews = [
            {"id": 1, "institutionProfile": {"id": 11, "institutionCode": "S1", "institutionName": "School"}, "status": 3}
        ]
        [child] = api.classmates[61]
        [guardian, _] = cast(list[dict[str, object]], child["relations"])
        api.classmates[62] = [
            {
                **child,
                "id": 53,
                "profileId": 403,
                "fullName": "Noa Sample",
                "firstName": "Noa",
                "relations": [{**guardian, "id": 43, "fullName": "Eli Sample", "email": "eli@example.org", "homePhoneNumber": "87 65 43 21"}],
            }
        ]
        thread = {
            "creator": {"answerDirectlyName": "Lærer", "fullName": "Lærer", "metadata": "Skole"},
            "regardingChildren": [{"displayName": "Alma", "profileId": 101, "shortName": "AE"}],
            "recipients": [],
            "latestMessage": {"id": "m1", "sendDateTime": "2026-11-02T08:00:00+00:00", "text": {"html": "<p>Hej</p>"}},
        }
        api.threads = [{**thread, "id": 7, "subject": "Læst", "read": True}, {**thread, "id": 8, "subject": "Ulæst", "read": False}]

    async with set_up(hass, arrange) as (login, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        assert entry.data["access_token"] in login.refresh_tokens.values()
        presence = hass.states.get("sensor.aula_presence_alma_school")
        assert presence is not None
        assert presence.state == "in_care"
        assert hass.states.get("calendar.aula_weekly_plans_alma_school") is not None
        assert "presence.getDailyOverview" in api.requests

        with patch("custom_components.aula_connect.diagnostics.secrets.token_hex", return_value=key):
            diagnostics: Any = await async_get_config_entry_diagnostics(hass, entry)
        aula = diagnostics["aula"]
        assert aula["aula_api_version"] == SimulatedAulaApi.VERSION
        assert [line for line in aula["not_read"] if ": not asked, as " not in line] == []
        assert "search.findGroups: not asked, as it searches for a text" in aula["not_read"]
        assert [(mark["method"], mark["moved"]) for mark in aula["read_marks"]] == [
            ("posts.getAllPosts", 0),
            ("messaging.getThreads", 0),
            ("notifications.getNotificationsForActiveProfile", 0),
        ]
        endpoints = {exchange["endpoint"] for exchange in aula["exchanges"]}
        assert {
            "profiles.getProfilesByLogin",
            "presence.getDailyOverview",
            "/aulaapi/relatedweekplan/all",
            "posts.getAllPosts",
            "gallery.getAlbums",
        } <= endpoints
        assert "posts.getById" not in endpoints
        assert [exchange["endpoint"] for exchange in aula["exchanges"]].count("profiles.getContactlist") == 3
        assert api.requests.count("messaging.getMessagesForThread") == 1
        text = json.dumps(diagnostics)
        username = entry.data["mitid_username"]
        secrets = (f'"{username}"', f"={username}", entry.data["access_token"], entry.data["refresh_token"])
        for value in ("Alma", "Example", "School", '"alma"', '"pat"', *secrets):
            assert value not in text, value
        told = [
            _contact_fields(contact)
            for exchange in aula["exchanges"]
            if exchange["endpoint"] == "profiles.getContactlist"
            for contact in exchange["response"]["data"]
        ]
        originals = [_contact_fields(contact) for contacts in api.classmates.values() for contact in contacts]
        assert told and all(fields.keys() == CONTACT_FIELDS for fields in told)
        for fields in told:
            for original in originals:
                for name, value in fields.items():
                    assert value is None or value != original[name], name


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_childs_birthday_calendar_holds_only_the_birthdays_aula_ties_to_it(hass: HomeAssistant) -> None:
    def arrange(api: SimulatedAulaApi) -> None:
        birthday = {"institutionProfileId": 31, "birthday": "2017-12-03", "institutionCode": "S1", "mainGroupName": "3A"}
        api.birthdays = [
            {**birthday, "name": "Bo", "relatedChildrenIds": [11]},
            {**birthday, "institutionProfileId": 32, "name": "Liv", "mainGroupName": "0P", "relatedChildrenIds": [12]},
        ]

    async with set_up(hass, arrange):
        start = dt_util.now()
        response: Any = await hass.services.async_call(
            "calendar",
            "get_events",
            {
                "entity_id": "calendar.aula_birthdays_alma_school",
                "start_date_time": start.isoformat(),
                "end_date_time": (start + timedelta(days=366)).isoformat(),
            },
            blocking=True,
            return_response=True,
        )
        summaries = [event["summary"] for event in response["calendar.aula_birthdays_alma_school"]["events"]]
        assert [summary for summary in summaries if "Bo" in summary or "Liv" in summary] == [
            summary for summary in summaries if "Bo" in summary
        ]
        assert any("Bo" in summary for summary in summaries)


def next_monday(weeks: int) -> date:
    today = dt_util.now().date()
    return today + timedelta(days=7 * weeks - today.weekday())


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_guardian_reports_sick_registers_a_vacation_answers_a_request_and_replies_in_aula(
    hass: HomeAssistant,
) -> None:
    monday = next_monday(2)

    def arrange(api: SimulatedAulaApi) -> None:
        school = {"id": 11, "institutionCode": "S1", "institutionName": "School"}
        api.daily_overviews = [{"id": 1, "institutionProfile": school, "status": 0}]
        api.vacation_requests = [
            {
                "responseId": 501,
                "vacationRegistrationId": 50,
                "childId": 11,
                "title": "Juleferie",
                "startDate": monday.isoformat(),
                "endDate": (monday + timedelta(days=1)).isoformat(),
                "responseDeadline": (monday - timedelta(days=1)).isoformat(),
                "noteToGuardian": "Sig til",
                "isEditable": True,
                "isPresenceTimesRequired": True,
            }
        ]
        api.threads = [
            {
                "id": 7,
                "creator": {"answerDirectlyName": "Lærer", "fullName": "Lærer", "metadata": "Skole"},
                "subject": "Klassen",
                "regardingChildren": [{"displayName": "Alma", "profileId": 101, "shortName": "AE"}],
                "recipients": [],
                "latestMessage": {"id": "m7", "sendDateTime": "2026-11-02T08:00:00+00:00", "text": {"html": "<p>Hej</p>"}},
            }
        ]

    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        state = hass.states.get("binary_sensor.aula_vacation_request_alma_school")
        assert state is not None and state.state == "on" and state.attributes["count"] == 1
        child = {"config_entry_id": entry.entry_id, "child_id": 11}
        assert await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", child), blocking=True, return_response=True) == {"after_error": False, "route": "aula"}
        assert api.presence_statuses == {11: 1}
        await hass.async_block_till_done(wait_background_tasks=True)
        status = hass.states.get("sensor.aula_status_alma_school")
        assert status is not None and status.state == "sick"
        await hass.services.async_call(DOMAIN, "undo_sick", targeted(hass, "undo_sick", child), blocking=True)
        assert api.presence_statuses == {11: 0}

        options: Any = hass.config_entries.options
        form = await options.async_init(entry.entry_id)
        assert (form["type"], form["step_id"]) == (FlowResultType.FORM, "init")
        sharing = await options.async_configure(form["flow_id"], {})
        assert sharing["step_id"] == "everyone"
        defaults = {str(key): key.default() for key in sharing["data_schema"].schema if callable(key.default)}
        assert defaults == {"shared_rights": RIGHTS}
        chosen = [right for right in RIGHTS if right != "sick_reports"]
        development = await options.async_configure(sharing["flow_id"], {"shared_rights": chosen})
        assert development["step_id"] == "development"
        saved = await options.async_configure(sharing["flow_id"], {})
        assert saved["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        [entry] = hass.config_entries.async_entries(DOMAIN)
        assert entry.state is ConfigEntryState.LOADED and entry.options == {"shared_rights": chosen}
        with pytest.raises(ServiceValidationError) as off:
            await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", child), blocking=True, return_response=True)
        assert off.value.translation_key == "right_missing" and api.presence_statuses == {11: 0}

        start, end = next_monday(6), next_monday(6) + timedelta(days=2)
        await hass.services.async_call(
            DOMAIN, "add_vacation", targeted(hass, "add_vacation", {"config_entry_id": entry.entry_id, "child_ids": [11], "start": start.isoformat(), "end": (end + timedelta(days=1)).isoformat(), "comment": "Fri"}), blocking=True
        )
        [vacation] = api.vacations
        assert (vacation["startDate"], vacation["endDate"], vacation["description"]) == (start.isoformat(), end.isoformat(), "Fri")
        await hass.services.async_call(DOMAIN, "delete_vacation", targeted(hass, "delete_vacation", {"config_entry_id": entry.entry_id, "vacation_id": vacation["vacationId"]}), blocking=True)
        assert api.vacations == []

        days = [
            {"date": monday.isoformat(), "is_coming": True, "entry": "08:00", "exit": "15:30"},
            {"date": (monday + timedelta(days=1)).isoformat(), "is_coming": False},
        ]
        await hass.services.async_call(DOMAIN, "answer_vacation_request", targeted(hass, "answer_vacation_request", {**child, "vacation_request_id": 501, "days": days}), blocking=True)
        # Reading again after a write waits out the coordinator's cooldown; this test does not.
        await entry.runtime_data.data_coordinator.async_read_everything()
        assert api.vacation_answers[501]["days"] == [
            {"date": monday.isoformat(), "isComing": True, "entryTime": "08:00", "exitTime": "15:30"},
            {"date": (monday + timedelta(days=1)).isoformat(), "isComing": False, "entryTime": "", "exitTime": ""},
        ]
        state = hass.states.get("binary_sensor.aula_vacation_request_alma_school")
        assert state is not None and state.state == "off"

        await hass.services.async_call(DOMAIN, "reply_to_thread", targeted(hass, "reply_to_thread", {**child, "thread_id": 7, "text": "Alma er syg"}), blocking=True)
        assert api.messages[7][-1]["text"] == {"html": "<p>Alma er syg</p>"}
        assert entry.runtime_data.memory.thread(11) is not None

        diagnostics: Any = await async_get_config_entry_diagnostics(hass, entry)
        assert "Alma er syg" not in json.dumps(diagnostics)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_the_threads_further_back_are_read_from_aula_a_page_at_a_time(hass: HomeAssistant) -> None:
    def arrange(api: SimulatedAulaApi) -> None:
        api.threads_per_page = 2
        api.threads = [
            {
                "id": thread_id,
                "creator": {"answerDirectlyName": "Lærer", "fullName": "Lærer", "metadata": "Skole"},
                "subject": f"Tråd {thread_id}",
                "regardingChildren": [{"displayName": "Alma", "profileId": 101, "shortName": "AE"}],
                "recipients": [],
                "latestMessage": {"id": f"m{thread_id}", "sendDateTime": f"2026-11-{10 - thread_id:02}T08:00:00+00:00", "text": {"html": "<p>Hej</p>"}},
            }
            for thread_id in range(1, 6)
        ]

    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        newest: Any = await hass.services.async_call(DOMAIN, "get_threads", targeted(hass, "get_threads", {"config_entry_id": entry.entry_id}), blocking=True, return_response=True)
        assert ([thread["id"] for thread in newest["threads"]], newest["more"]) == ([1, 2], True)
        reads = api.requests.count("messaging.getThreads")
        pages: list[Any] = [
            await hass.services.async_call(DOMAIN, "get_threads", targeted(hass, "get_threads", {"config_entry_id": entry.entry_id, "page": page}), blocking=True, return_response=True)
            for page in (1, 2)
        ]
        assert [([thread["id"] for thread in page["threads"]], page["more"]) for page in pages] == [([3, 4], True), ([5], False)]
        assert api.requests.count("messaging.getThreads") == reads + 2
        assert pages[0]["threads"][0]["child_ids"] == [11]


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_thread_further_back_than_aula_is_searched_is_read_by_the_page_it_was_listed_on(hass: HomeAssistant) -> None:
    def arrange(api: SimulatedAulaApi) -> None:
        api.threads_per_page = 2
        api.threads = [
            {
                "id": thread_id,
                "creator": {"answerDirectlyName": "Lærer", "fullName": "Lærer", "metadata": "Skole"},
                "subject": f"Tråd {thread_id}",
                "regardingChildren": [{"displayName": "Alma", "profileId": 101, "shortName": "AE"}],
                "recipients": [],
                "latestMessage": {"id": f"m{thread_id}", "sendDateTime": (dt_util.utcnow() - timedelta(hours=thread_id)).isoformat(), "text": {"html": "<p>Hej</p>"}},
            }
            for thread_id in range(1, 31)
        ]

    async with set_up(hass, arrange):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        asked = {"config_entry_id": entry.entry_id, "thread_id": 25}
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "get_thread", targeted(hass, "get_thread", asked), blocking=True, return_response=True)
        found: Any = await hass.services.async_call(DOMAIN, "get_thread", targeted(hass, "get_thread", {**asked, "page": 12}), blocking=True, return_response=True)
        assert found["thread"]["id"] == 25


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_guardian_plans_coming_and_going_and_who_fetches_the_child_in_aula(hass: HomeAssistant) -> None:
    wednesday = next_monday(2) + timedelta(days=2)

    days = [next_monday(2) + timedelta(days=offset) for offset in range(7)]

    def arrange(api: SimulatedAulaApi) -> None:
        api.presence_modules = {"drop_off_time": "editable", "pickup_times": "editable"}
        api.daily_overviews = [{"id": 1, "institutionProfile": {"id": 11, "institutionCode": "S1", "institutionName": "School"}, "status": 0}]
        asked = {day.isoformat() for day in days}
        api.opening_hours = [hours for hours in api.opening_hours if hours["date"] not in asked] + [
            {"date": day.isoformat(), "type": "general_opening_hours", "openTime": "06:00", "closeTime": "18:00"} for day in days[:5]
        ]

    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        child = {"config_entry_id": entry.entry_id, "child_id": 11}
        week = {**child, "start": next_monday(2).isoformat(), "end": next_monday(3).isoformat()}

        async def call(service: str, data: dict[str, Any]) -> Any:
            return await hass.services.async_call(DOMAIN, service, targeted(hass, service, data), blocking=True, return_response=True)

        plans = await call("get_plans", week)
        nothing = {"id": None, "entry": None, "exit": None, "leaves_by": None, "exit_type": None, "exit_with": None,
                   "self_decider": None, "spare_time": None, "comment": None, "outside_opening_hours": False, "series": None}
        assert [day["plan"] for day in plans["days"]] == [nothing] * 5 + [None] * 2
        assert (plans["types"], plans["fields"], plans["custody"]) == (
            ["picked_up_by", "self_decider", "send_home", "go_home_with"],
            {"entry": True, "exit": True, "spare_time": False},
            True,
        )
        assert plans["pickup"] == {"parents": [{"name": "Pat Example", "relation": "Mor", "key": "pat example", "text": "Pat Example (Mor)"}], "others": []}

        assert await call("add_pickup", {"config_entry_id": entry.entry_id, "child_ids": [11], "name": "Kim Sample"}) == {"after_error": False}
        [suggestion] = api.pickup_suggestions
        plan = {"date": wednesday.isoformat(), "exit_type": "picked_up_by", "entry": "08:00", "exit": "15:30", "exit_with": "Kim Sample"}
        saved = await call("save_plan", {**child, **plan, "comment": "Tandlæge", "repeat": "weekly"})
        assert saved == {"after_error": False}
        await hass.async_block_till_done(wait_background_tasks=True)
        plans = await call("get_plans", week)
        day = plans["days"][2]["plan"]
        assert (day["exit_type"], day["entry"], day["exit"], day["exit_with"]["text"], day["exit_with"]["kind"], day["comment"], day["series"]["repeat"]) == (
            "picked_up_by", "08:00", "15:30", "Kim Sample", "pickup_name", "Tandlæge", "weekly"
        )
        assert plans["pickup"]["others"] == [{"id": suggestion["id"], "name": "Kim Sample", "key": "kim sample"}]
        assert await call("get_go_home_with", child) == {"children": [{"name": "Bo Sample", "group": "3A"}]}

        later = wednesday + timedelta(days=7)
        assert await call("delete_plan_repeat", {**child, "plan_id": day["id"], "date": later.isoformat()}) == {"after_error": False}
        [kept] = api.presence_plans
        assert kept["repeatToDate"] == (later - timedelta(days=1)).isoformat()
        assert await call("delete_pickup", {"config_entry_id": entry.entry_id, "pickup_id": suggestion["id"]}) == {"after_error": False}
        assert api.pickup_suggestions == []

        diagnostics = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
        for told in ("Kim Sample", "Tandlæge", "Bo Sample"):
            assert told not in diagnostics


def invitee(institution_profile_id: int, role: str) -> dict[str, object]:
    profile = {"id": institution_profile_id, "profileId": institution_profile_id + 100, "fullName": f"Person {institution_profile_id}", "role": role}
    return {"instProfile": profile, "responseType": "waiting", "responseDateTime": None}


def meeting_times(day: date, *starts: str) -> list[dict[str, str]]:
    return [
        {"startTime": f"{day.isoformat()}T{start}:00+00:00", "endTime": f"{day.isoformat()}T{start[:3]}{int(start[3:]) + 15:02d}:00+00:00"}
        for start in starts
    ]


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_guardian_answers_an_invitation_and_books_moves_and_declines_a_meeting_s_time_in_aula(hass: HomeAssistant) -> None:
    day = next_monday(2) + timedelta(days=3)
    other = {"id": 12, "profileId": 112, "fullName": "Child 12", "role": "child"}

    def arrange(api: SimulatedAulaApi) -> None:
        start, end = f"{day.isoformat()}T13:00:00+00:00", f"{day.isoformat()}T16:00:00+00:00"
        api.events = [
            {"id": 51, "title": "Juleklip", "type": "event", "startDateTime": start, "endDateTime": end},
            {"id": 53, "title": "Skole-hjem-samtale", "type": "school_home_meeting", "startDateTime": start, "endDateTime": end},
        ]
        api.event_details = {
            51: {
                "invitees": [invitee(21, "guardian")],
                "responseRequired": True,
                "doRequestNumberOfParticipants": True,
                "maximumNumberOfParticipants": 10,
                "actualNumberOfParticipants": 7,
            },
            53: {
                "invitees": [invitee(21, "guardian"), invitee(11, "child"), invitee(12, "child")],
                "responseRequired": True,
                "timeSlot": {
                    "numberOfParticipantsPerTimeSlot": None,
                    "timeSlots": [
                        {
                            "id": 61,
                            "primaryResource": None,
                            "primaryResourceText": "Klassen",
                            "timeSlotIndexes": meeting_times(day, "14:00", "14:20"),
                            "answers": [{"id": 1, "selectedTimeSlotIndex": 0, "concerningProfile": other, "instProfile": None}],
                        },
                        {"id": 62, "primaryResource": None, "primaryResourceText": None, "timeSlotIndexes": meeting_times(day, "15:00"), "answers": []},
                    ],
                },
            },
        }

    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        child = {"config_entry_id": entry.entry_id, "child_id": 11}

        async def call(service: str, data: dict[str, Any]) -> Any:
            return await hass.services.async_call(DOMAIN, service, targeted(hass, service, {"config_entry_id": entry.entry_id, **data}), blocking=True, return_response=True)

        invitation = (await call("get_event", {"event_id": 51}))["event"]
        assert (invitation["can_answer"], invitation["participants"]) == (True, {"max": 10, "taken": 7, "max_answer": 3, "adult_count": None, "child_count": None})
        assert await call("answer_event", {"event_id": 51, "answer": "accepted", "adult_count": 2, "child_count": 1}) == {"after_error": False}
        invitation = (await call("get_event", {"event_id": 51}))["event"]
        assert (invitation["answer"], invitation["participants"]) == ("accepted", {"max": 10, "taken": 10, "max_answer": 3, "adult_count": 2, "child_count": 1})

        meeting = (await call("get_event", {**child, "event_id": 53}))["event"]["meeting"]
        assert meeting["can_book"] is True
        assert [(time["slot_id"], time["index"], time["free"], time["location"], time["own"]) for time in meeting["times"]] == [
            (61, 0, 0, "Klassen", False), (61, 1, 1, "Klassen", False), (62, 0, 1, None, False)
        ]
        assert await call("book_meeting_time", {**child, "event_id": 53, "slot_id": 61, "index": 1}) == {"after_error": False}
        with pytest.raises(ServiceValidationError) as taken:
            await call("move_meeting_time", {**child, "event_id": 53, "slot_id": 61, "index": 0})
        assert taken.value.translation_key == "slot_taken"
        assert await call("move_meeting_time", {**child, "event_id": 53, "slot_id": 62, "index": 0}) == {"after_error": False}
        meeting = (await call("get_event", {**child, "event_id": 53}))["event"]["meeting"]
        assert [(time["slot_id"], time["index"]) for time in meeting["times"] if time["own"]] == [(62, 0)]
        with pytest.raises(ServiceValidationError) as named:
            await call("decline_meeting", {**child, "event_id": 53, "slot_id": 61, "index": 1})
        assert named.value.translation_key == "meeting_time_not_booked"
        assert await call("decline_meeting", {**child, "event_id": 53, "slot_id": 62, "index": 0}) == {"after_error": False}
        assert api.declined_meetings == {(53, 11)}
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_an_occurrence_starting_near_midnight_is_its_local_day_listed_read_and_answered(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    day = next_monday(2) + timedelta(days=1)
    local = day + timedelta(days=1)

    def arrange(api: SimulatedAulaApi) -> None:
        weekly = {"id": 52, "title": "Natløb", "type": "event", "repeating": {"pattern": "weekly"}}
        api.events = [{**weekly, "startDateTime": f"{day.isoformat()}T23:30:00+00:00", "endDateTime": f"{local.isoformat()}T01:00:00+00:00"}]
        api.event_details = {52: {"invitees": [invitee(21, "guardian")], "responseRequired": True, "repeating": {"pattern": "weekly"}}}

    async with set_up(hass, arrange) as (_, api):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        week = {"type": "aula_connect/week/subscribe", "entry_id": entry.entry_id, "child_id": 11, "start": next_monday(2).isoformat(), "end": next_monday(3).isoformat()}
        await client.send_json_auto_id(week)
        assert (await client.receive_json())["success"]
        [shown] = (await client.receive_json())["event"]["events"]
        assert shown["occurrence"] == local.isoformat()

        async def call(service: str, data: dict[str, Any]) -> Any:
            return await hass.services.async_call(DOMAIN, service, targeted(hass, service, {"config_entry_id": entry.entry_id, **data}), blocking=True, return_response=True)

        invitation = (await call("get_event", {"event_id": 52, "occurrence": shown["occurrence"]}))["event"]
        assert invitation["series"]["occurrence"] == local.isoformat()
        assert await call("answer_event", {"event_id": 52, "answer": "declined", "occurrence": shown["occurrence"]}) == {"after_error": False}
        sent = cast(list[dict[str, Any]], api.bodies["calendar.respondToSimpleEvent"])
        assert [body["occurrenceDateTime"] for body in sent] == [local.isoformat()]
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("local_cookies", "socket_enabled")
async def test_a_guardian_reads_and_answers_one_occurrence_of_a_repeating_event_in_aula(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    day = next_monday(2) + timedelta(days=1)
    later = day + timedelta(days=7)

    def arrange(api: SimulatedAulaApi) -> None:
        weekly = {"id": 52, "title": "Lektiecafé", "type": "event", "repeating": {"pattern": "weekly"}}
        api.events = [
            {**weekly, "startDateTime": f"{on.isoformat()}T13:00:00+00:00", "endDateTime": f"{on.isoformat()}T14:00:00+00:00"} for on in (day, later)
        ]
        api.events.append({"id": 51, "title": "Juleklip", "type": "event", "startDateTime": f"{day.isoformat()}T08:00:00+00:00", "endDateTime": f"{day.isoformat()}T09:00:00+00:00"})
        api.event_details = {
            52: {"invitees": [invitee(21, "guardian")], "responseRequired": True, "repeating": {"pattern": "weekly"}},
        }

    async with set_up(hass, arrange):
        [entry] = hass.config_entries.async_entries(DOMAIN)
        client = await hass_ws_client(hass)
        week = {"type": "aula_connect/week/subscribe", "entry_id": entry.entry_id, "child_id": 11, "start": next_monday(2).isoformat(), "end": next_monday(4).isoformat()}
        await client.send_json_auto_id(week)
        assert (await client.receive_json())["success"]
        shown = (await client.receive_json())["event"]
        assert [(event["id"], event["occurrence"]) for event in shown["events"]] == [(51, None), (52, day.isoformat()), (52, later.isoformat())]

        async def call(service: str, data: dict[str, Any]) -> Any:
            return await hass.services.async_call(DOMAIN, service, targeted(hass, service, {"config_entry_id": entry.entry_id, **data}), blocking=True, return_response=True)

        occurrence = shown["events"][2]["occurrence"]
        invitation = (await call("get_event", {"event_id": 52, "occurrence": occurrence}))["event"]
        assert (invitation["can_answer"], invitation["series"]) == (True, {"occurrence": later.isoformat(), "can_answer_series": False})
        answer = {"event_id": 52, "answer": "declined", "occurrence": occurrence}
        assert await call("answer_event", answer) == {"after_error": False}
        await hass.async_block_till_done(wait_background_tasks=True)
