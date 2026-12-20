"""Tests of the changes sent to Aula that are not yet settled, kept by Aula Connect in one list and
shown to every user they can hold back."""

from __future__ import annotations

from aula_connect.api.models.module import AulaMessageType
import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.aula_errors import WriteUnconfirmedError
from aula_connect.api.models.aula_message_thread_models import AulaMessagePreview, AulaThreadRecipient
from aula_connect.api.models.module import AulaMessage, AulaMessageText, AulaVacation
from aula_connect.api.models.module import AulaSickReportRoute
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant.common import MockConfigEntry, MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import family_actions
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.devices import child_identifier
from custom_components.aula_connect.services import CHANGING
from custom_components.aula_connect.unsettled import DECLARED, SETTLED_STAY, UNLISTED, async_set_up as async_set_up_unsettled, migrated, same_change, unlisted, unsettled_of
from custom_components.aula_connect.clash import KINDS
from custom_components.aula_connect.websocket_api import CHANGES as REGISTERED, change_arguments, send_change

from .fake_aula import CHILD, PARENT, PARENT_AT_SCHOOL, FakeAula
from .test_calendars import ALL_ALLOWED, NOW, at, set_up
from .test_family_entities import message_thread
from .test_init import DATA
from .test_presence_plans import PLAN, SAVE
from .keys import send_keyed
from .targets import targeted

SENT = dt_util.as_utc(NOW).isoformat()
TODAY = NOW.date().isoformat()
TOMORROW = (NOW.date() + timedelta(days=1)).isoformat()


def _status(status: str, **told: Any) -> dict[str, Any]:
    """What `request/get` answers: every field, null but those given."""
    return {"status": status, "result": None, "error": None, "unsettled_id": None, "same": None, "change": None, **told}


def _about(start: str | None = None, end: str | None = None, **told: Any) -> dict[str, Any]:
    """What a listed change is about, as it is told: every key, null but those given."""
    ids = ("event_id", "occurrence", "thread_id", "post_id", "album_id", "vacation_request_id", "kind")
    return {"start": start, "end": end, "repeat": None, **dict.fromkeys(ids), "days": [], **told}


def _about_kept(start: str | None = None, end: str | None = None, **told: Any) -> dict[str, Any]:
    """What a listed change is about, as it is kept."""
    return {key: value for key, value in _about(start, end, **told).items() if key != "days"}


SHOWN = {"id", "command", "groups", "entry_id", "status", "sent", "about", "fingerprint", "child_ids", "found", "title", "comment", "text", "untold"}
"""What a user is told of each listed change."""


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client of the administrator, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


@pytest.fixture
async def watcher(hass: HomeAssistant, client: MockHAClientWebSocket, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A second websocket client of the administrator, connected before a test moves the clock on."""
    return await hass_ws_client(hass)


@pytest.fixture
async def reader(
    hass: HomeAssistant, client: MockHAClientWebSocket, hass_ws_client: WebSocketGenerator, hass_read_only_access_token: str
) -> MockHAClientWebSocket:
    """A websocket client of a user who is no administrator, connected before a test moves the clock on."""
    return await hass_ws_client(hass, hass_read_only_access_token)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await send_keyed(client, message)
    return await client.receive_json()


async def _subscribe(client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    """Subscribe to the changes shown to the client's user: what is sent at once."""
    answer = await _ask(client, {"type": "aula_connect/unsettled/subscribe"})
    assert answer["success"] and answer["result"] is None, answer
    return await _next(client)


async def _next(client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    message = await client.receive_json()
    assert message["type"] == "event", message
    return message["event"]["changes"]


async def _after_checking(client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    """What is sent once the change is checked no more."""
    while "checking" in _statuses(changes := await _next(client)):
        pass
    return changes


async def _check(client: MockHAClientWebSocket, listed_id: str) -> dict[str, Any]:
    return await _ask(client, {"type": "aula_connect/unsettled/check", "unsettled_id": listed_id})


def _sick(hass: HomeAssistant, command: str = "sick/report", **fields: Any) -> dict[str, Any]:
    return {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "child_id": CHILD.id, **fields}


def _statuses(changes: Sequence[Mapping[str, Any]]) -> list[str]:
    return [change["status"] for change in changes]


def _unanswered(aula: FakeAula, method: str) -> None:
    """Have Aula take the write `method` without an answer, and answer nothing after it."""

    async def write(*_: Any) -> None:
        aula.error = WriteUnconfirmedError("Aula gave no answer")
        raise aula.error

    setattr(aula, method, write)


async def _listed_unknown(hass: HomeAssistant, aula: FakeAula, client: MockHAClientWebSocket, message: dict[str, Any], method: str) -> str:
    """Send `message`, whose write `method` Aula takes without an answer, Aula answering again
    after; the change's listed id."""
    original = getattr(aula, method)
    _unanswered(aula, method)
    answer = await _ask(client, message)
    assert answer["error"]["code"] == "outcome_unknown", answer
    aula.error = None
    setattr(aula, method, original)
    return answer["error"]["translation_placeholders"]["unsettled_id"]


async def _a_minute_later(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=SETTLED_STAY + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _held(aula: FakeAula, method: str) -> asyncio.Event:
    """Hold the call `method` until the event returned is set."""
    gate = asyncio.Event()
    call = getattr(aula, method)

    async def held(*arguments: Any) -> Any:
        await gate.wait()
        return await call(*arguments)

    setattr(aula, method, held)
    return gate


def _held_unanswered(aula: FakeAula, method: str) -> asyncio.Event:
    """Hold the write `method` until the event returned is set, then have it go out without an answer."""
    gate = asyncio.Event()
    write = getattr(aula, method)

    async def held(*arguments: Any) -> Any:
        await gate.wait()
        await write(*arguments)
        raise WriteUnconfirmedError("Aula gave no answer")

    setattr(aula, method, held)
    return gate


async def _spin() -> None:
    for _ in range(30):
        await asyncio.sleep(0)


async def _out(hass: HomeAssistant, sender: MockHAClientWebSocket, message: dict[str, Any]) -> None:
    """Send `message`, and wait until its change is out."""
    await send_keyed(sender, message)
    await _spin()
    assert _statuses(unsettled_of(hass).changes) == ["sending"]


async def second_login(hass: HomeAssistant, name: str = "other", title: str = "Aula 2", options: dict[str, Any] | None = None) -> str:
    other = MockConfigEntry(
        domain=DOMAIN,
        unique_id=name,
        title=title,
        data={**DATA, "entity_prefix": title},
        options=ALL_ALLOWED if options is None else options,
        version=2,
        minor_version=2,
    )
    other.add_to_hass(hass)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    return other.entry_id


PRIVATE: dict[str, Any] = {"person": "person.pat", "shared_rights": []}
"""The options of a login of the person `person.pat` alone."""


def _pat(hass: HomeAssistant, user: MockUser) -> None:
    """Make `user` the person `person.pat`."""
    hass.states.async_set("person.pat", "home", {"user_id": user.id})


SIBLING = replace(CHILD, id=12, profile_id=102, first_name="Bo", name="Bo Example", short_name="BE", user_id="bo")
"""A second child, of the first login alone."""


async def _two_logins_apart(hass: HomeAssistant, freezer: FrozenDateTimeFactory, options: dict[str, Any] | None = None) -> tuple[FakeAula, str, str]:
    """A first login with Alma and Bo, with `options`, and a second with Alma alone, everyone
    allowed all, each its own Aula account: the first's account, and the two entries' ids."""
    first = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", side_effect=[first, FakeAula(PARENT)]):
        await set_up(hass, freezer, options=options)
        other = await second_login(hass)
    return first, _entry_id(hass), other


async def _two_children(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> FakeAula:
    """One login with Alma and Bo; its Aula account."""
    fake = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", return_value=fake):
        await set_up(hass, freezer)
    return fake


def _switch(hass: HomeAssistant, entry_id: str, child: Any, enabled: bool) -> None:
    """Enable or disable the device of the entry's child."""
    registry = dr.async_get(hass)
    device: Any = registry.async_get_child_device_by_identifier(child_identifier(entry_id, child), entry_id)
    registry.async_update_child_device(device.id, disabled_by=None if enabled else dr.DeviceEntryDisabler.USER)


def _vacation(entry_id: str, *children: int, comment: str = "") -> dict[str, Any]:
    return {"type": "aula_connect/vacation/create", "entry_id": entry_id, "child_ids": list(children), "start": "2027-02-15", "end": "2027-02-16", "comment": comment}


STORE = f"{DOMAIN}.unsettled"
"""The store of the unsettled changes of every entry."""

ENTRY_ID = "entry"


def _kept(listed_id: str, change: str, arguments: dict[str, Any], status: str, **fields: Any) -> dict[str, Any]:
    """A change as a version before kept it on disk, by its command as `change`."""
    return {
        "id": listed_id,
        "change": change,
        "arguments": {"entry_id": ENTRY_ID, **arguments},
        "user_id": None,
        "sent": SENT,
        "status": status,
        "children": [],
        "baseline": None,
        **fields,
    }


async def started_with(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    kept: list[dict[str, Any]],
    version: tuple[int, int] = (1, 1),
    **saved: Any,
) -> None:
    """Start Aula Connect with `kept` and `saved` on disk, by the store's `version`, and set up the entry ENTRY_ID."""
    major, minor = version
    hass_storage[STORE] = {"version": major, "minor_version": minor, "key": STORE, "data": {"changes": kept, **saved}}
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(NOW)
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=ENTRY_ID, unique_id="account", title="Aula", data={**DATA, "entity_prefix": "Aula"}, options=ALL_ALLOWED, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_a_change_is_listed_while_it_is_out_and_gone_once_aula_answers(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(client) == []
    gate = _held(aula, "report_sick")
    await send_keyed(watcher, _sick(hass))
    [sending] = await _next(client)
    assert set(sending) == SHOWN
    assert {name: sending[name] for name in ("command", "entry_id", "status", "sent", "child_ids", "found", "untold")} == {
        "command": "sick/report",
        "entry_id": _entry_id(hass),
        "status": "sending",
        "sent": SENT,
        "child_ids": [CHILD.id],
        "found": [],
        "untold": [],
    }
    assert sending["about"] == _about(TODAY, TOMORROW)
    assert sending["groups"] == ["sick"]
    assert (sending["title"], sending["comment"], sending["text"]) == (None, None, None)
    assert isinstance(sending["id"], str) and sending["id"]
    checked = await _check(client, sending["id"])
    assert checked["result"] == {"result": "sending", "found": []}
    gate.set()
    assert (await watcher.receive_json())["success"]
    assert await _next(client) == []


async def test_a_change_not_known_done_stays_listed_until_a_check_tells_and_then_a_minute_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(watcher) == []
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    error = (await _ask(client, _sick(hass)))["error"]
    assert error["code"] == "outcome_unknown"
    assert _statuses(await _next(watcher)) == ["sending"]
    [unknown] = await _next(watcher)
    assert (unknown["id"], unknown["status"]) == (error["translation_placeholders"]["unsettled_id"], "unknown")
    assert (await _check(client, unknown["id"]))["result"] == {"result": "unknown", "found": []}
    assert _statuses(await _next(watcher)) == ["checking"]
    assert await _next(watcher) == [unknown]
    aula.error = None
    writes = list(aula.writes)
    assert (await _check(client, unknown["id"]))["result"] == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    [settled] = await _after_checking(watcher)
    assert (settled["status"], settled["found"]) == ("not_done", [{"child_id": CHILD.id, "status": "not_done"}])
    reads = list(aula.reads)
    assert (await _check(client, unknown["id"]))["result"] == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert aula.reads == reads
    await _a_minute_later(hass, freezer)
    assert await _next(watcher) == []
    assert aula.writes == writes
    assert (await _check(client, unknown["id"]))["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("error", "failing", "code", "stays"),
    [(None, None, None, None), (None, True, None, "done"), (None, False, "not_done", "not_done"), (ConnectionError("down"), None, "not_sent", None)],
    ids=["done", "done_after_an_error", "not_done", "not_sent"],
)
async def test_a_change_settled_as_it_is_sent_is_listed_no_more_or_a_minute_where_it_was_read_back(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
    error: Exception | None,
    failing: bool | None,
    code: str | None,
    stays: str | None,
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(watcher) == []
    aula.error = error
    if failing is not None:
        aula.failing = {"report_sick": failing}
    answer = await _ask(client, _sick(hass))
    assert answer["success"] if code is None else answer["error"]["code"] == code
    assert _statuses(await _next(watcher)) == ["sending"]
    if stays is not None:
        assert _statuses(await _next(watcher)) == [stays]
        assert [change["settled"] is not None for change in unsettled_of(hass).changes] == [True]
        await _a_minute_later(hass, freezer)
    assert await _next(watcher) == []


async def test_the_same_change_or_one_that_clashes_is_not_sent_while_one_is_unsettled_but_another_is(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    listed = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    writes = len(aula.writes)
    same = (await _ask(client, _sick(hass)))["error"]
    assert same == {
        "code": "unsettled",
        "message": "Not sent: a change not yet known done or not holds it back",
        "translation_key": "unsettled",
        "translation_domain": DOMAIN,
        "translation_placeholders": {"unsettled_id": listed, "same": "true"},
    }
    clash = (await _ask(client, _sick(hass, "sick/undo")))["error"]
    assert (clash["code"], clash["translation_placeholders"]) == ("unsettled", {"unsettled_id": listed, "same": "false"})
    assert len(aula.writes) == writes
    assert (await _ask(client, _vacation(_entry_id(hass), CHILD.id)))["success"]
    assert len(aula.writes) == writes + 1


@pytest.mark.parametrize(("other", "same"), [({}, "true"), ({"exit": "16:00"}, "false")], ids=["same", "clashing"])
async def test_two_sends_at_once_of_the_same_or_clashing_changes_go_out_once(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
    other: dict[str, Any],
    same: str,
) -> None:
    await set_up(hass, freezer)
    plan = {"type": "aula_connect/plan/save", "entry_id": _entry_id(hass), "child_id": CHILD.id, **SAVE}
    read = _held(aula, "get_presence_plans")
    write = _held(aula, "save_presence_plan")
    await send_keyed(client, plan)
    await send_keyed(watcher, {**plan, **other})
    await _spin()
    read.set()
    held = await watcher.receive_json()
    assert (held["error"]["code"], held["error"]["translation_placeholders"]["same"]) == ("unsettled", same)
    write.set()
    assert (await client.receive_json())["success"]
    assert [write for write, _ in aula.writes].count("save_presence_plan") == 1


async def test_an_action_s_change_is_kept_with_its_user_and_checked_by_the_id_its_error_gives(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_read_only_user: MockUser
) -> None:
    await set_up(hass, freezer)
    data = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    context = Context(user_id=hass_read_only_user.id)
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    with pytest.raises(HomeAssistantError) as unknown:
        await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", data), blocking=True, context=context)
    assert unknown.value.translation_key == "outcome_unknown"
    placeholders = unknown.value.translation_placeholders or {}
    [shown] = await _subscribe(client)
    assert (shown["id"], shown["status"]) == (placeholders["unsettled_id"], "unknown")
    assert [change["user_id"] for change in unsettled_of(hass).changes] == [hass_read_only_user.id]
    with pytest.raises(ServiceValidationError) as again:
        await hass.services.async_call(DOMAIN, "report_sick", targeted(hass, "report_sick", data), blocking=True)
    assert (again.value.translation_domain, again.value.translation_key) == (DOMAIN, "unsettled")
    aula.error = None
    checked = await hass.services.async_call(DOMAIN, "check_change", targeted(hass, "check_change", placeholders), blocking=True, return_response=True)
    assert checked == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert _statuses(await _after_checking(client)) == ["not_done"]


async def test_the_list_is_subscribed_to_and_checked_by_its_own_fields_alone(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    assert (await _ask(client, {"type": "aula_connect/unsettled/subscribe", "entry_id": _entry_id(hass)}))["error"]["code"] == "invalid_format"
    assert (await _ask(client, {"type": "aula_connect/unsettled/check", "entry_id": _entry_id(hass)}))["error"]["code"] == "invalid_format"
    assert (await _check(client, "nope"))["error"]["code"] == "not_found"


async def test_a_change_that_cannot_be_written_down_before_it_is_sent_is_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    writes = len(aula.writes)
    with patch("homeassistant.helpers.storage._FileStoreIO.async_write", side_effect=WriteError("The disk is full")):
        answer = await _ask(client, _sick(hass))
    assert (answer["error"]["code"], answer["error"]["translation_key"]) == ("not_sent", "not_written")
    assert len(aula.writes) == writes
    assert unsettled_of(hass).changes == []


async def test_a_change_listed_is_kept_on_disk_before_it_is_sent_and_the_list_removed_with_the_last_entry(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    on_disk: list[Any] = []

    async def report_sick(child: Any) -> AulaSickReportRoute:
        on_disk.extend(change["status"] for change in hass_storage[STORE]["data"]["changes"])
        raise WriteUnconfirmedError("Aula gave no answer")

    setattr(aula, "report_sick", report_sick)
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "not_done"
    assert on_disk == ["sending"]
    await _a_minute_later(hass, freezer)
    _unanswered(aula, "report_sick")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "outcome_unknown"
    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert STORE not in hass_storage


@pytest.mark.parametrize("time_zone", ["Europe/Copenhagen", "America/New_York"])
async def test_a_sick_report_leaves_the_list_at_the_end_of_its_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket, time_zone: str
) -> None:
    """Its day is Copenhagen's, whatever Home Assistant's zone."""
    await set_up(hass, freezer, time_zone=time_zone)
    listed = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    assert _statuses(await _subscribe(watcher)) == ["unknown"]
    freezer.move_to(NOW.replace(hour=0) + timedelta(days=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []
    assert await _next(watcher) == []
    assert (await _check(client, listed))["error"]["code"] == "not_found"


async def test_a_plan_leaves_the_list_once_its_days_are_over_and_a_series_open_stays(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    day = {"type": "aula_connect/plan/save", "entry_id": _entry_id(hass), "child_id": CHILD.id, **SAVE}
    await _listed_unknown(hass, aula, client, day, "save_presence_plan")
    series = {**day, "date": (date.fromisoformat(SAVE["date"]) + timedelta(days=1)).isoformat(), "repeat": "weekly"}
    open_series = await _listed_unknown(hass, aula, client, series, "save_presence_plan")
    freezer.move_to(dt_util.start_of_local_day(date.fromisoformat(SAVE["date"]) + timedelta(days=3)))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [change["id"] for change in unsettled_of(hass).changes] == [open_series]


async def test_a_sick_report_whose_answer_fails_after_midnight_cannot_be_told_done_or_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    report_sick = aula.report_sick

    async def past_midnight(child: Any) -> AulaSickReportRoute:
        await report_sick(child)
        freezer.move_to(NOW.replace(hour=0) + timedelta(days=1))
        raise WriteUnconfirmedError("Aula gave no answer")

    setattr(aula, "report_sick", past_midnight)
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "outcome_unknown"


async def test_two_checks_of_one_listed_change_read_it_once_and_both_answer_what_was_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    listed = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    gate = _held(aula, "check_sick_report")
    reads = aula.reads.count("check_sick_report")
    await watcher.send_json_auto_id({"type": "aula_connect/unsettled/check", "unsettled_id": listed})
    await client.send_json_auto_id({"type": "aula_connect/unsettled/check", "unsettled_id": listed})
    await _spin()
    gate.set()
    told = {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert (await watcher.receive_json())["result"] == told
    assert (await client.receive_json())["result"] == told
    assert aula.reads.count("check_sick_report") == reads + 1
    assert (await _ask(client, _sick(hass)))["success"]


def test_every_change_sent_to_aula_is_declared_a_change_of_the_child_s_or_of_the_login_s_own() -> None:
    assert set(REGISTERED) <= set(DECLARED)
    assert set(CHANGING.values()) <= set(DECLARED)


async def test_the_unsettled_changes_are_kept_across_a_restart_one_out_becomes_unknown_and_an_old_one_goes(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    old = (NOW - timedelta(days=8)).astimezone(dt_util.UTC).isoformat()
    kept = [
        _kept("a", "sick/report", {"child_id": CHILD.id}, "sending", children=[CHILD.id]),
        _kept("b", "sick/undo", {"child_id": CHILD.id}, "checking", children=[CHILD.id]),
        _kept("c", "thread/reply", {"thread_id": 1, "text": "Hemmelig"}, "unknown", sent=old),
    ]
    await started_with(hass, freezer, hass_storage, kept)
    shown = await _subscribe(client)
    assert [(change["id"], change["command"], change["status"]) for change in shown] == [("a", "sick/report", "unknown"), ("b", "sick/undo", "unknown")]
    assert shown[0]["about"] == _about(TODAY, TOMORROW)
    assert "thread/reply" in caplog.text and "Hemmelig" not in caplog.text
    writes = len(aula.writes)
    refused = (await _ask(client, _sick(hass)))["error"]
    assert (refused["code"], refused["translation_placeholders"]) == ("unsettled", {"unsettled_id": "a", "same": "true"})
    assert len(aula.writes) == writes
    freezer.move_to(NOW.replace(hour=0) + timedelta(days=9))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await _next(client) == []


async def test_a_change_settled_before_a_restart_stays_for_what_is_left_of_its_minute(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
) -> None:
    settled = [
        _kept("a", "sick/report", {"child_id": CHILD.id}, "done", children=[CHILD.id], settled=SENT),
        _kept("b", "sick/undo", {"child_id": CHILD.id}, "not_done", children=[CHILD.id], settled=(NOW - timedelta(minutes=2)).isoformat()),
        _kept("c", "thread/mark_read", {"thread_id": 1}, "done", settled="never"),
    ]
    await started_with(hass, freezer, hass_storage, settled)
    assert [(change["id"], change["status"]) for change in await _subscribe(watcher)] == [("a", "done"), ("c", "done")]
    assert (await _ask(client, _sick(hass)))["success"]
    await _a_minute_later(hass, freezer)
    assert unsettled_of(hass).changes == []


async def test_a_reply_not_known_done_before_a_restart_is_read_back_by_what_was_read_before_it_was_sent(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
) -> None:
    aula.threads = [message_thread(1, "m1")]
    guardian = PARENT_AT_SCHOOL.id
    reply = AulaMessage("m2", AulaMessageType.MESSAGE, NOW, sender=AulaThreadRecipient("Pat", "Pat", "", "guardian", guardian), text=AulaMessageText("<p>Alma er syg</p>"))
    aula.thread_messages = {1: [reply]}
    newest = {"message_id": "m1", "sent": at(28, 9).isoformat()}
    await started_with(hass, freezer, hass_storage, [_kept("a", "thread/reply", {"thread_id": 1, "text": "Alma er syg"}, "unknown", baseline=newest)])
    [listed] = await _subscribe(watcher)
    assert (listed["command"], listed["text"], listed["child_ids"]) == ("thread/reply", "Alma er syg", [])
    assert (await _check(client, "a"))["result"] == {"result": "done", "found": []}
    assert "reply" not in [write for write, _ in aula.writes]


async def test_a_reply_not_known_done_is_read_back_after_its_entry_reloads_and_then_may_be_sent_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    reply = {"type": "aula_connect/thread/reply", "entry_id": entry_id, "thread_id": 1, "text": "Alma er syg"}
    listed = await _listed_unknown(hass, aula, client, reply, "reply")
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    assert (await _check(client, listed))["result"] == {"result": "not_done", "found": []}
    assert _statuses(unsettled_of(hass).changes) == ["not_done"]
    assert (await _ask(client, reply))["success"]


def _taken_without_an_answer(aula: FakeAula, method: str, also: Callable[[], object] | None = None) -> None:
    """Have Aula do the write `method`, then answer nothing, and nothing after it until
    `aula.error` is cleared; `also` is called once it is done."""
    write = getattr(aula, method)

    async def taken(*arguments: Any) -> Any:
        await write(*arguments)
        if also is not None:
            also()
        aula.error = WriteUnconfirmedError("Aula gave no answer")
        raise aula.error

    setattr(aula, method, taken)


async def test_a_sick_report_taken_back_and_found_done_by_a_check_is_forgotten_as_one_aula_answered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    memory = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.memory
    assert (await _ask(client, _sick(hass)))["success"]
    assert memory.was_sick(CHILD.id, NOW.date())
    _taken_without_an_answer(aula, "undo_sick")
    error = (await _ask(client, _sick(hass, "sick/undo")))["error"]
    assert error["code"] == "outcome_unknown"
    aula.error = None
    assert (await _check(client, error["translation_placeholders"]["unsettled_id"]))["result"]["result"] == "done"
    assert not memory.was_sick(CHILD.id, NOW.date())


@pytest.mark.parametrize("for_child", [True, False])
async def test_a_reply_found_done_by_a_check_marks_its_thread_read_and_is_remembered_as_one_aula_answered(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, for_child: bool
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    memory = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.memory
    guardian = PARENT_AT_SCHOOL.id
    sent = AulaMessage("r1", AulaMessageType.MESSAGE, NOW, sender=AulaThreadRecipient("Pat", "Pat", "", "guardian", guardian), text=AulaMessageText("<p>Alma er syg</p>"))
    _taken_without_an_answer(aula, "reply", lambda: aula.thread_messages.setdefault(1, []).append(sent))
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 1, "text": "Alma er syg"}
    if for_child:
        reply["child_id"] = CHILD.id
    error = (await _ask(client, reply))["error"]
    assert error["code"] == "outcome_unknown"
    aula.error = None
    assert (await _check(client, error["translation_placeholders"]["unsettled_id"]))["result"]["result"] == "done"
    await hass.async_block_till_done()
    assert ("mark_read_to", (1, "r1")) in aula.writes
    assert memory.wrote_on(CHILD.id, NOW.date()) is for_child


@pytest.mark.parametrize(
    ("newest", "result"),
    [
        ((AulaMessagePreview("m1", at(28, 9)),), "not_done"),
        ((AulaMessagePreview("r1", at(28, 10), AulaMessageText("<p>Alma  er syg</p>")),), "done"),
        ((AulaMessagePreview("r1", at(28, 10)),), "unknown"),
        ((AulaMessagePreview("r1", at(28, 10), AulaMessageText("<p>Hej</p>")),), "unknown"),
        ((None,), "unknown"),
        ((), "unknown"),
    ],
    ids=["nothing_newer", "newest_is_the_reply", "newest_without_text", "newest_another", "none_listed", "thread_gone"],
)
async def test_a_reply_in_a_sensitive_thread_is_read_back_from_the_list_of_threads_never_from_its_messages(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    newest: tuple[AulaMessagePreview | None, ...],
    result: str,
) -> None:
    """The newest message as the list tells it, or the thread no longer listed where none is given."""
    thread = message_thread(1, "m1", sensitive=True)
    aula.threads = [thread]
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 1, "text": "Alma er syg"}
    unsettled_id = await _listed_unknown(hass, aula, client, reply, "reply")
    aula.threads = [replace(thread, latest_message=message) for message in newest]
    assert (await _check(client, unsettled_id))["result"]["result"] == result
    assert "get_messages" not in aula.reads
    if result == "not_done":
        assert (await _ask(client, reply))["success"]


async def test_a_reply_in_a_sensitive_thread_holds_back_no_mark_of_the_thread_it_never_marks(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1", sensitive=True)]
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 1, "text": "Alma er syg"}
    await _listed_unknown(hass, aula, client, reply, "reply")
    for command in ("thread/mark_read", "thread/mark_unread"):
        marked = (await _ask(client, {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "thread_id": 1}))["error"]
        assert marked["code"] == "not_supported", marked
    assert (await _ask(client, reply))["error"]["code"] == "unsettled"


async def test_a_listed_change_whose_kept_arguments_are_not_a_change_s_cannot_be_told_done_or_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await started_with(hass, freezer, hass_storage, [_kept("a", "post/mark_seen", {"post_id": "many"}, "unknown")])
    assert (await _check(client, "a"))["result"] == {"result": "unknown", "found": []}
    assert aula.writes == []


async def test_the_unsettled_changes_a_login_kept_on_its_own_are_not_taken_over_and_are_removed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    own = f"{DOMAIN}.unsettled.{ENTRY_ID}"
    kept = [_kept("a", "sick/report", {"child_id": CHILD.id}, "unknown", children=[CHILD.id])]
    hass_storage[own] = {"version": 1, "minor_version": 1, "key": own, "data": {"changes": kept}}
    await started_with(hass, freezer, hass_storage, [])
    assert own not in hass_storage
    assert await _subscribe(client) == []


async def test_a_change_of_a_child_no_login_has_is_listed_no_more_from_the_start(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    gone = {"entry_id": "removed"}
    kept = [
        _kept("a", "sick/report", {**gone, "child_id": 99}, "unknown", children=[99]),
        _kept("b", "sick/report", {**gone, "child_id": CHILD.id}, "unknown", children=[CHILD.id]),
        _kept("c", "thread/read", {**gone, "thread_id": 1}, "unknown"),
        _kept("d", "thread/read", {"thread_id": 1}, "unknown"),
    ]
    hass_storage[STORE] = {"version": 1, "minor_version": 1, "key": STORE, "data": {"changes": kept}}
    freezer.move_to(NOW)
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=ENTRY_ID, unique_id="account", title="Aula", data={**DATA, "entity_prefix": "Aula"}, options=ALL_ALLOWED, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    # The devices are kept from before, as they are at a restart.
    registry = dr.async_get(hass)
    login = registry.async_get_or_create(config_entry_id=ENTRY_ID, identifiers={(DOMAIN, "login")})
    registry.async_get_or_create_child(config_entry_id=ENTRY_ID, identifiers={child_identifier(ENTRY_ID, CHILD)}, parent_device_id=login.id)
    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    assert [change["id"] for change in unsettled_of(hass).changes] == ["b", "d"]


async def test_a_change_done_while_its_entry_reloads_is_listed_no_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    gate = _held(aula, "report_sick")
    await _out(hass, watcher, _sick(hass))
    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    gate.set()
    assert (await watcher.receive_json())["success"]
    assert unsettled_of(hass).changes == []
    assert (await _ask(client, _sick(hass, "sick/undo")))["success"]


async def test_a_change_out_while_the_last_entry_is_removed_leaves_no_list_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    gate = _held(aula, "report_sick")
    await _out(hass, watcher, _sick(hass))
    assert await hass.config_entries.async_remove(_entry_id(hass))
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []
    assert STORE not in hass_storage
    gate.set()
    await watcher.receive_json()
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert STORE not in hass_storage


async def test_a_change_whose_entry_is_unloaded_while_it_is_made_ready_is_not_found_and_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    gate = _held(aula, "threads_about")
    reply = {"type": "aula_connect/thread/reply", "entry_id": entry_id, "child_id": CHILD.id, "thread_id": 1, "text": "Alma er syg"}
    await send_keyed(watcher, reply)
    await _spin()
    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    gate.set()
    assert (await watcher.receive_json())["error"]["code"] == "not_found"
    assert aula.writes == []
    assert unsettled_of(hass).changes == []


async def test_a_check_whose_entry_is_unloaded_while_it_is_made_ready_cannot_tell_and_keeps_the_change_listed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    reply = {"type": "aula_connect/thread/reply", "entry_id": entry_id, "child_id": CHILD.id, "thread_id": 1, "text": "Hej"}
    listed = await _listed_unknown(hass, aula, client, reply, "reply")
    gate = _held(aula, "threads_about")
    await watcher.send_json_auto_id({"type": "aula_connect/unsettled/check", "unsettled_id": listed})
    await _spin()
    assert await hass.config_entries.async_unload(entry_id)
    gate.set()
    assert (await watcher.receive_json())["result"] == {"result": "unknown", "found": []}
    assert _statuses(unsettled_of(hass).changes) == ["unknown"]


@pytest.mark.parametrize(
    ("method", "message"),
    [
        ("report_sick", {"type": "aula_connect/sick/report", "child_id": CHILD.id}),
        ("delete_vacation", {"type": "aula_connect/vacation/delete", "vacation_id": 7}),
        ("clear_notifications", {"type": "aula_connect/notification/clear", "kind": "calendar"}),
    ],
    ids=["sick", "vacation-delete", "notifications-clear"],
)
async def test_a_change_out_without_an_answer_after_its_entry_is_unloaded_is_told_unknown_and_stays_listed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, method: str, message: dict[str, Any]
) -> None:
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    await set_up(hass, freezer)
    gate = _held_unanswered(aula, method)
    await send_keyed(client, {**message, "entry_id": _entry_id(hass)})
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    await hass.async_block_till_done()
    gate.set()
    assert (await client.receive_json())["error"]["code"] == "outcome_unknown"
    assert _statuses(unsettled_of(hass).changes) == ["unknown"]


async def test_a_sick_report_aula_answers_after_its_entry_is_unloaded_is_told_done(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    gate = _held(aula, "report_sick")
    await send_keyed(client, _sick(hass))
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    await hass.async_block_till_done()
    gate.set()
    assert (await client.receive_json())["success"]
    assert unsettled_of(hass).changes == []


async def test_a_reply_aula_answers_after_its_entry_is_unloaded_is_told_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    gate = _held(aula, "reply")
    await send_keyed(client, {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": "Alma er syg"})
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    gate.set()
    assert (await client.receive_json())["success"]
    assert [write for write, _ in aula.writes].count("reply") == 1


async def test_a_sick_report_out_while_its_entry_is_removed_leaves_no_memory_of_the_family(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    gate = _held(aula, "report_sick")
    await _out(hass, watcher, _sick(hass))
    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    gate.set()
    assert (await watcher.receive_json())["success"]
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.family.{entry_id}" not in hass_storage


async def test_a_sick_report_aula_answers_while_its_entry_reloads_is_remembered_by_the_entry_reloaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    gate = _held(aula, "report_sick")
    await _out(hass, watcher, _sick(hass))
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    gate.set()
    assert (await watcher.receive_json())["success"]
    entry: Any = hass.config_entries.async_get_entry(entry_id)
    assert entry.runtime_data.memory.was_sick(CHILD.id, NOW.date())
    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    assert hass_storage[f"{DOMAIN}.family.{entry_id}"]["data"]["children"][str(CHILD.id)]["sick"]


async def test_a_change_of_the_child_s_listed_through_a_login_not_loaded_is_not_sent_again_through_another(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    listed = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    assert [change["id"] for change in await _subscribe(watcher)] == [listed]
    assert await hass.config_entries.async_unload(first)
    await hass.async_block_till_done()
    writes = len(aula.writes)
    answer = await _ask(client, {"type": "aula_connect/sick/report", "entry_id": other, "child_id": CHILD.id})
    assert answer["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"


@pytest.mark.parametrize(
    ("message", "method"),
    [
        (_vacation("", CHILD.id, comment="Fri"), "add_vacation"),
        ({"type": "aula_connect/pickup/create", "child_ids": [CHILD.id], "name": "Farmor"}, "add_pickup_name"),
        ({"type": "aula_connect/plan/save", "child_id": CHILD.id, **SAVE}, "save_presence_plan"),
    ],
    ids=["vacation-add", "pickup-add", "plan-save"],
)
async def test_a_change_of_the_child_s_listed_through_one_login_is_not_sent_again_through_another(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, message: dict[str, Any], method: str
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    await _listed_unknown(hass, aula, client, {**message, "entry_id": first}, method)
    writes = len(aula.writes)
    assert (await _ask(client, {**message, "entry_id": other}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


async def test_a_reply_sent_again_on_another_page_with_its_text_trimmed_is_not_sent_twice(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 1, "text": "Alma er syg"}
    await _listed_unknown(hass, aula, client, reply, "reply")
    writes = len(aula.writes)
    again = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": " Alma er syg "}
    assert (await _ask(client, again))["error"]["code"] == "unsettled"
    assert (await _ask(client, {**reply, "page": 2}))["error"]["code"] == "unsettled"
    marked = (await _ask(client, {"type": "aula_connect/thread/mark_read", "entry_id": _entry_id(hass), "thread_id": 1}))["error"]
    assert (marked["code"], marked["translation_placeholders"]["same"]) == ("unsettled", "false")
    assert len(aula.writes) == writes


async def test_a_vacation_deleted_through_one_login_is_the_change_of_its_own_child_alone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    first, first_id, other_id = await _two_logins_apart(hass, freezer)
    first.vacations = [AulaVacation(7, SIBLING.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    listed = await _listed_unknown(hass, first, client, {"type": "aula_connect/vacation/delete", "entry_id": first_id, "vacation_id": 7}, "delete_vacation")
    [kept] = unsettled_of(hass).changes
    assert (kept["children"], kept["about"]) == ([SIBLING.id], _about_kept("2027-02-15", "2027-02-17"))
    [shown] = await _subscribe(watcher)
    assert (shown["id"], shown["child_ids"]) == (listed, [SIBLING.id])
    missing = await _ask(client, {"type": "aula_connect/vacation/delete", "entry_id": other_id, "vacation_id": 8})
    assert (missing["error"]["code"], missing["error"]["translation_placeholders"]) == ("not_found", {"vacation_id": "8"})
    assert [change["id"] for change in unsettled_of(hass).changes] == [listed]


async def test_a_vacation_deleted_whose_children_are_left_out_everywhere_is_not_sent(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    fake = await _two_children(hass, freezer)
    fake.vacations = [AulaVacation(7, SIBLING.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    _switch(hass, _entry_id(hass), SIBLING, False)
    await hass.async_block_till_done()
    answer = await _ask(client, {"type": "aula_connect/vacation/delete", "entry_id": _entry_id(hass), "vacation_id": 7})
    assert answer["error"]["translation_key"] == "vacation_not_found"
    assert fake.writes == []


async def test_a_vacation_deleted_through_a_login_that_leaves_its_child_out_is_not_sent(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    """Every change through a login is asked for its own children shown, as a vacation added is,
    though another login shows the child."""
    first, first_id, _ = await _two_logins_apart(hass, freezer)
    first.vacations = [AulaVacation(7, CHILD.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    _switch(hass, first_id, CHILD, False)
    await hass.async_block_till_done()
    answer = await _ask(client, {"type": "aula_connect/vacation/delete", "entry_id": first_id, "vacation_id": 7})
    assert answer["error"]["translation_key"] == "vacation_not_found"
    assert first.writes == []
    added = await _ask(client, _vacation(first_id, CHILD.id))
    assert added["error"]["code"] == "not_found"


async def test_a_vacation_deleted_for_a_child_shown_is_the_change_of_every_child_it_reaches_shown_anywhere(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    first, first_id, _ = await _two_logins_apart(hass, freezer)
    first.vacations = [AulaVacation(7, child.id, date(2027, 2, 15), date(2027, 2, 16), None, True) for child in (CHILD, SIBLING)]
    _switch(hass, first_id, CHILD, False)
    await hass.async_block_till_done()
    await _listed_unknown(hass, first, client, {"type": "aula_connect/vacation/delete", "entry_id": first_id, "vacation_id": 7}, "delete_vacation")
    [kept] = unsettled_of(hass).changes
    assert kept["children"] == sorted([CHILD.id, SIBLING.id])


async def _vacation_unanswered(hass: HomeAssistant, aula: FakeAula, client: MockHAClientWebSocket, entry_id: str) -> tuple[dict[str, Any], str]:
    """Delete Alma's vacation 7 through the entry without an answer from Aula; the message, and
    the change's listed id."""
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    delete = {"type": "aula_connect/vacation/delete", "entry_id": entry_id, "vacation_id": 7}
    return delete, await _listed_unknown(hass, aula, client, delete, "delete_vacation")


async def test_a_vacation_deleted_without_an_answer_and_gone_since_is_settled_by_a_check_and_not_sent_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    delete, listed = await _vacation_unanswered(hass, aula, client, _entry_id(hass))
    aula.vacations = []
    writes = len(aula.writes)
    assert (await _ask(client, delete))["error"]["code"] == "unsettled"
    assert (await _check(client, listed))["result"] == {"result": "done", "found": [{"child_id": CHILD.id, "status": "done"}]}
    assert _statuses(unsettled_of(hass).changes) == ["done"]
    assert len(aula.writes) == writes


async def test_a_name_deleted_without_an_answer_is_settled_by_a_check_once_it_is_gone(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    delete = aula.delete_pickup_suggestion

    async def gone_unanswered(suggestion_id: int) -> None:
        await delete(suggestion_id)
        aula.error = WriteUnconfirmedError("Aula gave no answer")
        raise aula.error

    setattr(aula, "delete_pickup_suggestion", gone_unanswered)
    answer = await _ask(client, {"type": "aula_connect/pickup/delete", "entry_id": _entry_id(hass), "pickup_id": 31})
    assert answer["error"]["code"] == "outcome_unknown"
    aula.error = None
    [listed] = unsettled_of(hass).changes
    assert listed["children"] == [CHILD.id]
    [shown] = await _subscribe(watcher)
    assert (shown["title"], shown["about"]) == (listed["title"], _about())
    assert listed["title"]
    assert (await _check(client, listed["id"]))["result"] == {"result": "done", "found": [{"child_id": CHILD.id, "status": "done"}]}


async def test_a_name_deleted_whose_entry_is_unloaded_while_it_is_made_ready_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    gate = _held(aula, "get_pickup_responsibles")
    await send_keyed(client, {"type": "aula_connect/pickup/delete", "entry_id": _entry_id(hass), "pickup_id": 31})
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    gate.set()
    assert (await client.receive_json())["error"]["code"] == "not_found"
    assert "delete_pickup_suggestion" not in [write for write, _ in aula.writes]


async def test_a_check_reads_each_child_through_the_sending_login_first_and_else_through_another(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    _, listed = await _vacation_unanswered(hass, aula, client, first)
    gate = _held(aula, "get_vacations")
    await client.send_json_auto_id({"type": "aula_connect/unsettled/check", "unsettled_id": listed})
    await _spin()
    assert await hass.config_entries.async_unload(first)
    gate.set()
    assert (await client.receive_json())["result"] == {"result": "unknown", "found": []}
    assert (await _check(client, listed))["result"] == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert hass.config_entries.async_get_entry(other) is not None


async def test_a_change_of_a_child_left_out_everywhere_is_read_back_and_settled_by_the_rest(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    fake = await _two_children(hass, freezer)
    listed = await _listed_unknown(hass, fake, client, _vacation(_entry_id(hass), CHILD.id, SIBLING.id, comment="Fri"), "add_vacation")
    _switch(hass, _entry_id(hass), SIBLING, False)
    await hass.async_block_till_done()
    [shown] = await _subscribe(watcher)
    assert (shown["child_ids"], shown["comment"], shown["untold"]) == ([CHILD.id], "Fri", [])
    assert (await _check(client, listed))["result"] == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert _statuses(unsettled_of(hass).changes) == ["not_done"]


async def _vacation_of_both_through_the_first(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, options: dict[str, Any] | None = None
) -> tuple[FakeAula, str, str, str]:
    """A vacation of Alma and Bo, told nothing of, through a first login with both, with
    `options`, beside a second with Alma alone; the first's account, the change's listed id, and
    the logins' ids."""
    first, first_id, other_id = await _two_logins_apart(hass, freezer, options)
    message = _vacation(first_id, CHILD.id, SIBLING.id, comment="Bo til tandlæge")
    return first, await _listed_unknown(hass, first, client, message, "add_vacation"), first_id, other_id


async def test_a_check_with_a_child_no_loaded_login_reads_says_so_and_keeps_the_part_found(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    _, listed, first_id, _ = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    assert (await _check(client, listed))["result"] == {"result": "unknown", "found": [{"child_id": CHILD.id, "status": "not_done"}]}
    assert [(change["id"], change["parts"]) for change in unsettled_of(hass).changes] == [(listed, {str(CHILD.id): "not_done"})]
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [change["parts"] for change in hass_storage[STORE]["data"]["changes"]] == [{str(CHILD.id): "not_done"}]


async def test_a_child_read_back_is_free_though_another_child_of_the_change_is_not_yet(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    first, listed, first_id, other_id = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    assert (await _check(client, listed))["result"]["result"] == "unknown"
    assert (await _ask(client, _vacation(other_id, CHILD.id)))["success"]
    with patch("custom_components.aula_connect.AulaClient", return_value=first):
        assert await hass.config_entries.async_setup(first_id)
        await hass.async_block_till_done()
    held = (await _ask(client, _vacation(first_id, SIBLING.id)))["error"]
    assert (held["code"], held["translation_placeholders"]["unsettled_id"]) == ("unsettled", listed)
    assert [method for method, _ in first.writes].count("add_vacation") == 0


async def test_one_check_reads_each_child_through_a_login_with_it_and_settles_the_change(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    first = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    third = FakeAula(replace(PARENT, children=[SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", side_effect=[first, FakeAula(PARENT), third]):
        await set_up(hass, freezer)
        await second_login(hass)
        await second_login(hass, "third", "Aula 3")
    first_id = _entry_id(hass)
    listed = await _listed_unknown(hass, first, client, _vacation(first_id, CHILD.id, SIBLING.id), "add_vacation")
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    told = {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}, {"child_id": SIBLING.id, "status": "not_done"}]}
    vacations = third.reads.count("get_vacations")
    assert (await _check(client, listed))["result"] == told
    assert (third.reads.count("get_vacations") - vacations, _statuses(unsettled_of(hass).changes)) == (1, ["not_done"])


async def test_a_change_whose_other_children_are_left_out_after_a_part_was_found_is_settled(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    _, listed, first_id, _ = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    assert (await _check(client, listed))["result"]["result"] == "unknown"
    _switch(hass, first_id, SIBLING, False)
    await hass.async_block_till_done()
    assert _statuses(unsettled_of(hass).changes) == ["not_done"]
    await _a_minute_later(hass, freezer)
    assert unsettled_of(hass).changes == []


async def test_a_child_s_change_stays_listed_through_another_login_when_the_login_it_went_through_is_removed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    reply = {"type": "aula_connect/thread/reply", "entry_id": first, "thread_id": 1, "text": "Alma er syg"}
    await _listed_unknown(hass, aula, client, reply, "reply")
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert [change["command"] for change in unsettled_of(hass).changes] == ["sick/report"]
    writes = len(aula.writes)
    assert (await _ask(client, {**_sick(hass), "entry_id": other}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


@pytest.mark.parametrize("disabled", [False, True], ids=["not-loaded", "child-disabled"])
async def test_removing_the_sending_login_keeps_a_child_s_change_for_another_login_whatever_its_state(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, disabled: bool
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    if disabled:
        _switch(hass, other, CHILD, False)
    else:
        assert await hass.config_entries.async_unload(other)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    if disabled:
        _switch(hass, other, CHILD, True)
    else:
        assert await hass.config_entries.async_setup(other)
    await hass.async_block_till_done()
    # A child enabled anew is among the login's children once it has read Aula again.
    freezer.tick(timedelta(seconds=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    writes = len(aula.writes)
    assert (await _ask(client, {**_sick(hass), "entry_id": other}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


async def test_a_child_s_change_kept_for_another_login_goes_with_the_list_once_that_login_is_removed_too(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    await _listed_unknown(hass, aula, client, _vacation(first, CHILD.id, comment="Hos farmor"), "add_vacation")
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert len(unsettled_of(hass).changes) == 1
    assert await hass.config_entries.async_remove(other)
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []
    assert STORE not in hass_storage


async def test_a_send_out_while_its_entry_is_removed_settles_the_change_kept_for_another_login(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    await second_login(hass)
    gate = _held(aula, "report_sick")
    await _out(hass, watcher, {**_sick(hass), "entry_id": first})
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert _statuses(unsettled_of(hass).changes) == ["sending"]
    gate.set()
    assert (await watcher.receive_json())["success"]
    assert unsettled_of(hass).changes == []


async def test_a_user_is_shown_a_child_s_change_through_any_login_with_its_right_and_a_login_s_own_through_that_login_alone(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    reader: MockHAClientWebSocket,
    hass_admin_user: MockUser,
) -> None:
    aula.threads = [message_thread(1, "m1")]
    _pat(hass, hass_admin_user)
    await set_up(hass, freezer, options=PRIVATE)
    first = _entry_id(hass)
    await second_login(hass)
    reply = {"type": "aula_connect/thread/reply", "entry_id": first, "thread_id": 1, "text": "Alma er syg"}
    own = await _listed_unknown(hass, aula, client, reply, "reply")
    sick = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    assert [change["id"] for change in await _subscribe(client)] == [own, sick]
    [shown] = await _subscribe(reader)
    assert (shown["id"], shown["entry_id"], shown["child_ids"]) == (sick, first, [CHILD.id])
    assert (await _check(reader, own))["error"]["code"] == "not_found"
    await reader.send_json_auto_id({"type": "aula_connect/unsettled/check", "unsettled_id": sick})
    while (checked := await reader.receive_json())["type"] == "event":
        pass
    assert checked["result"] == {"result": "not_done", "found": [{"child_id": CHILD.id, "status": "not_done"}]}


async def test_a_thread_s_change_is_shown_with_either_right_of_the_thread_and_its_subject_and_text_with_the_messages_read(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    reply = {"type": "aula_connect/thread/reply", "entry_id": entry.entry_id, "thread_id": 1, "text": "Alma er syg"}
    replied = await _listed_unknown(hass, aula, client, reply, "reply")
    [listed] = unsettled_of(hass).changes
    assert listed["title"]
    [shown] = await _subscribe(watcher)
    assert (shown["id"], shown["title"], shown["text"], shown["untold"]) == (replied, listed["title"], "Alma er syg", [])

    async def options(*rights: str) -> None:
        hass.config_entries.async_update_entry(entry, options={"shared_rights": [right for right in ALL_ALLOWED["shared_rights"] if right not in rights]})
        await hass.async_block_till_done()

    await options("messages_read")
    [untold] = await _next(watcher)
    assert (untold["title"], untold["text"], untold["untold"]) == (None, None, ["title", "text"])
    # Shown still, with marking the thread read alone, so nothing is sent until that goes too.
    await options("messages_read", "messages_reply")
    await options("messages_read", "messages_reply", "messages_mark_read")
    assert await _next(watcher) == []
    await options()
    assert await _next(watcher) == [shown]


async def test_a_user_is_told_a_comment_only_where_every_child_of_the_change_is_theirs(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, reader: MockHAClientWebSocket, hass_admin_user: MockUser
) -> None:
    _pat(hass, hass_admin_user)
    first, both, first_id, _ = await _vacation_of_both_through_the_first(hass, freezer, client, PRIVATE)
    later = {**_vacation(first_id, CHILD.id, comment="Fri"), "start": "2027-03-01", "end": "2027-03-02"}
    alma = await _listed_unknown(hass, first, client, later, "add_vacation")
    told = [(change["id"], change["child_ids"], change["comment"], change["untold"]) for change in await _subscribe(reader)]
    assert told == [(both, [CHILD.id], None, ["comment"]), (alma, [CHILD.id], "Fri", [])]
    told = [(change["id"], change["child_ids"], change["comment"], change["untold"]) for change in await _subscribe(client)]
    assert told == [(both, [CHILD.id, SIBLING.id], "Bo til tandlæge", []), (alma, [CHILD.id], "Fri", [])]


async def test_a_user_is_shown_a_child_s_change_once_its_device_is_enabled_and_no_more_once_disabled(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    reader: MockHAClientWebSocket,
    hass_admin_user: MockUser,
) -> None:
    _pat(hass, hass_admin_user)
    await set_up(hass, freezer, options=PRIVATE)
    other = await second_login(hass)
    _switch(hass, other, CHILD, False)
    await hass.async_block_till_done()
    listed = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    assert await _subscribe(reader) == []
    _switch(hass, other, CHILD, True)
    await hass.async_block_till_done()
    [shown] = await _next(reader)
    assert (shown["id"], shown["child_ids"]) == (listed, [CHILD.id])
    _switch(hass, other, CHILD, False)
    await hass.async_block_till_done()
    assert await _next(reader) == []
    assert (await _check(reader, listed))["error"]["code"] == "not_found"


async def test_a_user_is_shown_a_change_as_soon_as_a_login_or_a_person_gives_them_its_right(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    reader: MockHAClientWebSocket,
    hass_admin_user: MockUser,
    hass_read_only_user: MockUser,
) -> None:
    aula.threads = [message_thread(1, "m1")]
    _pat(hass, hass_admin_user)
    await set_up(hass, freezer, options=PRIVATE)
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 1, "text": "Alma er syg"}
    own = await _listed_unknown(hass, aula, client, reply, "reply")
    sick = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    assert await _subscribe(reader) == []
    await second_login(hass)
    assert [change["id"] for change in await _next(reader)] == [sick]
    _pat(hass, hass_read_only_user)
    await hass.async_block_till_done()
    assert [change["id"] for change in await _next(reader)] == [own, sick]


async def test_the_list_is_not_ended_by_an_entry_unloaded_and_still_shows_its_changes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    listed = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    [shown] = await _subscribe(watcher)
    assert await hass.config_entries.async_unload(_entry_id(hass))
    await hass.async_block_till_done()
    assert (await _check(client, listed))["result"] == {"result": "unknown", "found": []}
    assert _statuses(await _next(watcher)) == ["checking"]
    assert await _next(watcher) == [shown]


async def test_a_request_answered_is_told_to_its_user_alone_and_answered_again_without_sending(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, reader: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    sick = _sick(hass, request_key="key-1")
    assert (await _ask(client, sick))["result"] == {"after_error": False, "route": "aula"}
    writes = len(aula.writes)
    assert (await _ask(client, sick))["result"] == {"after_error": False, "route": "aula"}
    assert len(aula.writes) == writes
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-1", "age": 1}))["result"] == _status("done", result={"after_error": False, "route": "aula"})
    assert (await _ask(reader, {"type": "aula_connect/request/get", "request_key": "key-1", "age": 1}))["result"] == _status("not_sent")
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-2", "age": 1}))["result"] == _status("not_sent")
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "", "age": 1}))["error"]["code"] == "invalid_format"


async def test_a_request_older_than_what_is_kept_is_told_forgotten_where_nothing_is_kept_of_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    assert (await _ask(client, _sick(hass, request_key="key-1")))["result"] == {"after_error": False, "route": "aula"}
    day = 24 * 60 * 60
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-1", "age": day + 1}))["result"]["status"] == "done"
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-2", "age": day}))["result"] == _status("not_sent")
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-2", "age": day + 0.5}))["result"] == _status("forgotten")
    assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-2", "age": -1}))["error"]["code"] == "invalid_format"
    for age in (True, "1"):
        assert (await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-2", "age": age}))["error"]["code"] == "invalid_format"


async def test_a_request_that_failed_surely_is_told_so_and_not_sent_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = ConnectionError("down")
    sick = _sick(hass, request_key="key-1")
    failed = (await _ask(client, sick))["error"]
    aula.error = None
    writes = len(aula.writes)
    assert (await _ask(client, sick))["error"] == failed
    assert len(aula.writes) == writes
    told = await _ask(client, {"type": "aula_connect/request/get", "request_key": "key-1", "age": 1})
    assert told["result"] == {
        **_status("failed"),
        "error": {
            "code": "not_sent",
            "message": failed["message"],
            "translation_key": failed["translation_key"],
            "translation_domain": DOMAIN,
            "translation_placeholders": failed.get("translation_placeholders", {}),
        },
    }


async def test_a_request_whose_change_is_listed_or_held_back_is_told_by_that_change_until_it_is_settled_and_after(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    listed = await _listed_unknown(hass, aula, client, _sick(hass, request_key="key-1"), "report_sick")
    held = (await _ask(client, _sick(hass, "sick/undo", request_key="key-2")))["error"]
    assert held["translation_placeholders"] == {"unsettled_id": listed, "same": "false"}

    async def told(request: str) -> dict[str, Any]:
        return (await _ask(client, {"type": "aula_connect/request/get", "request_key": request, "age": 1}))["result"]

    assert await told("key-1") == _status("unsettled", unsettled_id=listed, same=True, change="unknown")
    assert await told("key-2") == _status("unsettled", unsettled_id=listed, same=False, change="unknown")
    writes = len(aula.writes)
    assert (await _ask(client, _sick(hass, request_key="key-1")))["error"]["code"] == "outcome_unknown"
    assert len(aula.writes) == writes
    assert (await _check(client, listed))["result"]["result"] == "not_done"
    assert await told("key-1") == _status("unsettled", unsettled_id=listed, same=True, change="not_done")
    await _a_minute_later(hass, freezer)
    assert await told("key-2") == _status("unsettled", unsettled_id=listed, same=False, change="not_done")


async def test_a_request_held_back_by_a_change_sent_meanwhile_is_told_what_aula_answered_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)

    async def told(request: str) -> dict[str, Any]:
        return (await _ask(client, {"type": "aula_connect/request/get", "request_key": request, "age": 1}))["result"]

    gate = _held(aula, "report_sick")
    await _out(hass, watcher, _sick(hass, request_key="key-1"))
    held = (await _ask(client, _sick(hass, request_key="key-2")))["error"]
    listed = held["translation_placeholders"]["unsettled_id"]
    gate.set()
    assert (await watcher.receive_json())["success"]
    assert unsettled_of(hass).changes == []
    assert await told("key-2") == _status("unsettled", unsettled_id=listed, same=True, change="done")

    gate = _held(aula, "undo_sick")
    await _out(hass, watcher, _sick(hass, "sick/undo", request_key="key-3"))
    held = (await _ask(client, _sick(hass, "sick/undo", request_key="key-4")))["error"]
    aula.error = ConnectionError("down")
    gate.set()
    assert not (await watcher.receive_json())["success"]
    told_again = await told("key-4")
    assert (told_again["unsettled_id"], told_again["change"]) == (held["translation_placeholders"]["unsettled_id"], "not_done")


async def test_a_request_being_made_ready_is_told_so_and_refused_a_second_send(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    gate = _held(aula, "threads_about")
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": "Hej", "request_key": "key-1"}
    await send_keyed(watcher, reply)
    await _spin()
    assert (await _ask(watcher, {"type": "aula_connect/request/get", "request_key": "key-1", "age": 1}))["result"] == _status("preparing")
    again = (await _ask(client, reply))["error"]
    assert (again["code"], again["translation_key"]) == ("in_progress", "in_progress")
    gate.set()
    assert (await watcher.receive_json())["success"]
    assert [write for write, _ in aula.writes].count("reply") == 1


async def test_a_request_is_kept_a_day_across_a_restart_and_one_whose_answer_was_lost_is_told_by_its_change(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any], hass_admin_user: MockUser
) -> None:
    def key(request: str) -> str:
        return f"{hass_admin_user.id}\n{request}"

    recent, old = (NOW - timedelta(hours=23)).isoformat(), (NOW - timedelta(hours=25)).isoformat()
    requests = {
        key("lost"): {"at": recent, "result": None, "error": None, "unsettled_id": "a", "same": True},
        key("done"): {"at": recent, "result": {"route": "aula"}, "error": None, "unsettled_id": None, "same": False},
        key("old"): {"at": old, "result": {"route": "aula"}, "error": None, "unsettled_id": None, "same": False},
        key("settled"): {"at": recent, "result": None, "error": None, "unsettled_id": "b", "same": True},
    }
    settled = {"b": {"at": recent, "result": "done"}, "c": {"at": old, "result": "done"}}
    kept = [_kept("a", "sick/report", {"child_id": CHILD.id}, "sending", children=[CHILD.id], request=key("lost"))]
    await started_with(hass, freezer, hass_storage, kept, requests=requests, settled=settled)

    async def told(request: str) -> dict[str, Any]:
        return (await _ask(client, {"type": "aula_connect/request/get", "request_key": request, "age": 1}))["result"]

    assert await told("lost") == _status("unsettled", unsettled_id="a", same=True, change="unknown")
    assert await told("done") == _status("done", result={"after_error": False, "route": "aula"})
    assert await told("old") == _status("not_sent")
    assert await told("settled") == _status("unsettled", unsettled_id="b", same=True, change="done")
    again = (await _ask(client, _sick(hass, request_key="lost")))["error"]
    assert (again["code"], again["translation_placeholders"]) == ("unsettled", {"unsettled_id": "a", "same": "true"})
    await unsettled_of(hass).async_save()
    assert hass_storage[STORE]["data"]["settled"] == {"b": settled["b"]}


SAME: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
    ("thread/reply", {"child_id": 11, "thread_id": 1, "text": "Hej "}, "thread/reply", {"thread_id": 1, "text": " Hej", "page": 2}),
    ("thread/mark_read", {"thread_id": 1}, "thread/mark_read", {"thread_id": 1, "page": 3}),
    ("sick/report", {"entry_id": "a", "child_id": 11}, "sick/report", {"entry_id": "b", "child_id": 11}),
    ("vacation/create", {"child_ids": [11, 12], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}, "vacation/create", {"child_ids": [12, 11], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri "}),
    ("vacation/delete", {"vacation_id": 4}, "vacation/delete", {"vacation_id": 4}),
    ("vacation_request/answer", {"vacation_request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}], "comment": ""}, "vacation_request/answer", {"vacation_request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}),
    ("event/answer", {"event_id": 5, "answer": "declined", "adult_count": None}, "event/answer", {"event_id": 5, "answer": "declined"}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}, "meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}),
    ("meeting/decline", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, "meeting/decline", {"event_id": 3, "child_id": 11}),
    ("notification/clear", {"kind": "posts"}, "notification/clear", {"kind": "posts"}),
    ("post/mark_seen", {"post_id": 7}, "post/mark_seen", {"post_id": 7}),
    ("album/mark_seen", {"album_id": 7}, "album/mark_seen", {"album_id": 7}),
    ("plan/save", {"child_id": 11, **SAVE, "comment": "Mor henter"}, "plan/save", {"child_id": 11, **SAVE, "comment": " Mor henter "}),
    ("plan/save", {"child_id": 11, **SAVE, "repeat": "weekly", "repeat_end": "2027-03-01", "scope": "day"}, "plan/save", {"child_id": 11, **SAVE, "scope": "day"}),
    ("plan/repeat/delete", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}, "plan/repeat/delete", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}),
    ("pickup/create", {"child_ids": [11, 12], "name": "Liv  Sample"}, "pickup/create", {"child_ids": [12, 11], "name": " Liv Sample"}),
]
"""Changes that do the same in Aula, though sent apart."""

NOT_SAME: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
    ("thread/reply", {"thread_id": 1, "text": "Hej"}, "thread/reply", {"thread_id": 2, "text": "Hej"}),
    ("thread/reply", {"thread_id": 1, "text": "Hej"}, "thread/reply", {"thread_id": 1, "text": "Hej igen"}),
    ("thread/mark_read", {"thread_id": 1}, "thread/mark_unread", {"thread_id": 1}),
    ("sick/report", {"child_id": 11}, "sick/undo", {"child_id": 11}),
    ("vacation/create", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-16"}, "vacation/create", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-17"}),
    ("vacation_request/answer", {"vacation_request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}, "vacation_request/answer", {"vacation_request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": True}]}),
    ("event/answer", {"event_id": 5, "answer": "accepted"}, "event/answer", {"event_id": 5, "answer": "accepted", "occurrence": "2027-01-04"}),
    ("event/answer", {"event_id": 5, "answer": "accepted", "adult_count": 1, "child_count": 0}, "event/answer", {"event_id": 5, "answer": "accepted", "adult_count": 2, "child_count": 0}),
    ("event/answer", {"event_id": 5, "answer": "accepted", "adult_count": 1, "child_count": 0}, "event/answer", {"event_id": 5, "answer": "accepted", "adult_count": 1, "child_count": 1}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4}, "meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4}),
    ("meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}, "meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 2}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}, "meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 5, "index": 1}),
    ("notification/clear", {"kind": "posts"}, "notification/clear", {}),
    ("post/mark_seen", {"post_id": 7}, "album/mark_seen", {"album_id": 7}),
    ("plan/save", {"child_id": 11, **SAVE}, "plan/save", {"child_id": 11, **SAVE, "exit": "16:00"}),
    ("plan/save", {"child_id": 11, **SAVE}, "plan/save", {"child_id": 11, **SAVE, "repeat": "weekly"}),
    ("plan/save", {"child_id": 11, **SAVE}, "plan/save", {"child_id": 12, **SAVE}),
    ("plan/save", {"child_id": 11, **SAVE, "repeat": "weekly", "scope": "day"}, "plan/save", {"child_id": 11, **SAVE, "repeat": "weekly", "scope": "series"}),
    ("plan/repeat/delete", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}, "plan/repeat/delete", {"child_id": 11, "plan_id": 3, "date": "2027-01-13"}),
    ("pickup/create", {"child_ids": [11], "name": "Liv Sample"}, "pickup/create", {"child_ids": [11, 12], "name": "Liv Sample"}),
]
"""Changes that do different things in Aula."""


@pytest.mark.parametrize(("command", "arguments", "other", "others"), SAME, ids=[f"{one}-{other}" for one, _, other, _ in SAME])
def test_changes_that_do_the_same_in_aula_are_the_same_change(command: str, arguments: dict[str, Any], other: str, others: dict[str, Any]) -> None:
    day = NOW.date()
    assert same_change(command, {"entry_id": "a", **arguments}, day) == same_change(other, {"entry_id": "a", **others}, day)


@pytest.mark.parametrize(("command", "arguments", "other", "others"), NOT_SAME, ids=[f"{one}-{other}-{index}" for index, (one, _, other, _) in enumerate(NOT_SAME)])
def test_changes_that_do_different_things_in_aula_are_not_the_same_change(
    command: str, arguments: dict[str, Any], other: str, others: dict[str, Any]
) -> None:
    day = NOW.date()
    assert same_change(command, {"entry_id": "a", **arguments}, day) != same_change(other, {"entry_id": "a", **others}, day)


def test_a_sick_report_of_another_day_is_not_the_same_change() -> None:
    day = NOW.date()
    assert same_change("sick/report", {"child_id": 11}, day) != same_change("sick/report", {"child_id": 11}, day + timedelta(days=1))


THROUGH_TWO_LOGINS: list[tuple[str, dict[str, Any], bool]] = [
    ("sick/report", {"child_id": 11}, True),
    ("sick/undo", {"child_id": 11}, True),
    ("vacation/create", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}, True),
    ("vacation/delete", {"vacation_id": 4}, True),
    ("plan/save", {"child_id": 11, **SAVE}, True),
    ("plan/repeat/delete", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}, True),
    ("pickup/create", {"child_ids": [11], "name": "Liv Sample"}, True),
    ("pickup/delete", {"pickup_id": 31}, True),
    ("vacation_request/answer", {"vacation_request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}, True),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, True),
    ("meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, True),
    ("meeting/decline", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, True),
    ("thread/reply", {"child_id": 11, "thread_id": 1, "text": "Hej"}, False),
    ("thread/reply", {"thread_id": 1, "text": "Hej"}, False),
    ("thread/mark_read", {"thread_id": 1}, False),
    ("thread/mark_unread", {"thread_id": 1}, False),
    ("notification/clear", {"kind": "posts"}, False),
    ("post/mark_seen", {"post_id": 7}, False),
    ("album/mark_seen", {"album_id": 7}, False),
    ("event/answer", {"event_id": 5, "answer": "accepted"}, False),
]
"""Each change sent through two logins, and whether it is then the same: a change of the child's
in Aula is, whoever sent it, a delete by its id alone; a login's own is not."""


@pytest.mark.parametrize(("command", "arguments", "same"), THROUGH_TWO_LOGINS, ids=[command for command, _, _ in THROUGH_TWO_LOGINS])
def test_a_change_of_the_child_s_is_the_same_through_any_login_and_a_login_s_own_is_not(
    command: str, arguments: dict[str, Any], same: bool
) -> None:
    day = NOW.date()
    through = [same_change(command, {"entry_id": entry_id, **arguments}, day) for entry_id in ("a", "b")]
    assert (through[0] == through[1]) is same


async def test_a_send_cancelled_once_out_is_listed_unknown_and_one_cancelled_before_is_listed_no_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    entry: Any = hass.config_entries.async_entries(DOMAIN)[0]
    message = {"entry_id": entry.entry_id, "child_id": CHILD.id}
    gate = _held(aula, "report_sick")
    sending = hass.async_create_task(send_change(hass, entry, "sick/report", message, None))
    await _spin()
    sending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sending
    assert _statuses(unsettled_of(hass).changes) == ["unknown"]
    gate.set()
    with patch.object(unsettled_of(hass), "async_write", side_effect=asyncio.CancelledError), pytest.raises(asyncio.CancelledError):
        await send_change(hass, entry, "vacation/create", {"entry_id": entry.entry_id, "child_ids": [CHILD.id], "start": date(2027, 2, 15), "end": date(2027, 2, 16)}, None)
    assert [change["command"] for change in unsettled_of(hass).changes] == ["sick/report"]


async def test_a_request_cancelled_before_it_answers_is_told_by_what_it_listed_or_as_never_seen(hass: HomeAssistant) -> None:
    await async_set_up_unsettled(hass)

    async def cancelled() -> dict[str, Any]:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await family_actions.requested(hass, "user", "key-1", family_actions.digest({}), cancelled)
    assert family_actions.request_answer(hass, "user", "key-1", 1) == _status("not_sent")


async def test_a_change_staying_its_minute_goes_with_the_login_it_went_through_or_with_the_last_login(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await second_login(hass)
    aula.failing = {"mark_thread_read": False, "report_sick": True}
    marked = await _ask(client, {"type": "aula_connect/thread/mark_read", "entry_id": first, "thread_id": 1})
    assert marked["error"]["code"] == "not_done", marked
    assert (await _ask(client, _sick(hass)))["result"]["after_error"]
    assert _statuses(unsettled_of(hass).changes) == ["not_done", "done"]
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert [change["command"] for change in unsettled_of(hass).changes] == ["sick/report"]
    assert await hass.config_entries.async_remove(other)
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []
    await _a_minute_later(hass, freezer)
    assert unsettled_of(hass).changes == []


def _v1(listed_id: str, command: str, arguments: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """A change as version 1 of the store kept it, by the names and ranges its command had then."""
    return _kept(listed_id, command, arguments, "unknown", children=[CHILD.id], **fields)


V1_CHANGES = [
    _v1("vacation", "vacation/add", {"child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-19", "comment": ""}, about={"from": "2027-02-15", "to": "2027-02-19"}),
    _v1("series", "plan/save", {"child_id": CHILD.id, "date": "2027-02-15", "repeat": "weekly", "repeat_to": "2027-03-01", "exit_type": "picked_up_by", "exit_with": "Mor"}),
    _v1("day", "plan/save", {"child_id": CHILD.id, "date": "2027-02-15", "repeat": "never", "repeat_to": None}),
    _v1("repeat", "plan/delete_repeat", {"child_id": CHILD.id, "plan_id": 8, "date": "2027-02-22"}, about={"from": "2027-02-22", "to": None, "repeat": "weekly"}),
    _v1("pickup", "pickup/add", {"child_ids": [CHILD.id], "name": "Farmor"}),
    _v1("answer", "event/answer", {"event_id": 3, "answer": "accepted", "occurrence": None, "adults": 2, "children": 1}, about={"from": None, "to": None, "event_id": 3, "occurrence": None}),
    _v1(
        "request",
        "vacation_request/answer",
        {"child_id": CHILD.id, "request_id": 9, "comment": "", "days": [{"date": "2027-02-15", "is_coming": True, "entry_time": "08:00", "exit_time": None}]},
        about={"from": "2027-02-15", "to": "2027-02-15", "request_id": 9},
    ),
    _v1("short", "vacation/add", {"child_ids": [CHILD.id], "start": "2027-03-01", "end": "2027-03-05", "comment": ""}, about={"from": "2027-03-01", "to": "2027-03-05"}),
    _v1("sick", "sick/report", {"child_id": CHILD.id}),
    _v1("well", "sick/undo", {"child_id": CHILD.id}),
    _v1("away", "vacation/delete", {"vacation_id": 7}),
    _v1("gone", "pickup/delete", {"pickup_id": 4}),
    _v1("book", "meeting/book", {"child_id": CHILD.id, "event_id": 5, "slot_id": 6, "index": 0}),
    _v1("move", "meeting/move", {"child_id": CHILD.id, "event_id": 5, "slot_id": 6, "index": 1}),
    _v1("decline", "meeting/decline", {"child_id": CHILD.id, "event_id": 5, "slot_id": 6, "index": 1}),
    _v1("message", "message/reply", {"child_id": CHILD.id, "thread_id": 1, "text": "Tak"}),
    _v1("reply", "thread/reply", {"thread_id": 1, "text": "Tak"}),
    _v1("read", "thread/read", {"thread_id": 1}),
    _v1("unread", "thread/unread", {"thread_id": 2}),
    _v1("post", "post/seen", {"post_id": 3}),
    _v1("album", "album/seen", {"album_id": 4}),
    _v1("opened", "album/opened", {"album_id": 4}),
    _v1("shown", "media/shown", {"media_id": 5}),
    _v1("clear", "notifications/clear", {"kind": "calendar"}),
]
"""A change of every command, as version 1 of the store kept it."""


def test_a_store_kept_by_version_1_is_told_by_the_names_and_ranges_of_now() -> None:
    """Each command, argument, range and outcome is renamed as the API names it, and what a change
    is the same as is made anew from that."""
    told = unlisted(migrated({"changes": V1_CHANGES}))
    renamed = {change["id"]: change for change in told["changes"]}
    assert {command for command, _ in (_v1_command(change) for change in V1_CHANGES)} == set(DECLARED) | UNLISTED
    assert not {"opened", "shown"} & set(renamed)
    assert {listed: change["command"] for listed, change in renamed.items() if listed in V1_RENAMED} == {
        "vacation": "vacation/create",
        "series": "plan/save",
        "day": "plan/save",
        "repeat": "plan/repeat/delete",
        "pickup": "pickup/create",
        "answer": "event/answer",
        "request": "vacation_request/answer",
        "message": "thread/reply",
        "read": "thread/mark_read",
        "unread": "thread/mark_unread",
        "post": "post/mark_seen",
        "album": "album/mark_seen",
        "clear": "notification/clear",
    }
    assert renamed["message"]["arguments"] == {"entry_id": ENTRY_ID, "child_id": CHILD.id, "thread_id": 1, "text": "Tak"}
    assert renamed["message"]["about"] == _about_kept(thread_id=1)
    assert renamed["vacation"]["arguments"]["end"] == "2027-02-20"
    assert renamed["vacation"]["about"] == _about_kept("2027-02-15", "2027-02-20")
    assert (renamed["series"]["arguments"]["repeat_end"], "repeat_to" in renamed["series"]["arguments"]) == ("2027-03-02", False)
    assert renamed["series"]["about"] == _about_kept("2027-02-15", "2027-03-02", repeat="weekly")
    assert renamed["day"]["arguments"]["repeat_end"] is None
    assert renamed["day"]["about"] == _about_kept("2027-02-15", "2027-02-16", repeat="never")
    assert renamed["repeat"]["about"] == _about_kept("2027-02-22", None, repeat="weekly")
    assert {name: renamed["answer"]["arguments"][name] for name in ("adult_count", "child_count")} == {"adult_count": 2, "child_count": 1}
    assert renamed["answer"]["about"] == _about_kept(event_id=3)
    request = renamed["request"]
    assert (request["arguments"]["vacation_request_id"], "request_id" in request["arguments"]) == (9, False)
    assert request["arguments"]["days"] == [{"date": "2027-02-15", "is_coming": True, "entry": "08:00", "exit": None}]
    assert request["about"] == _about_kept("2027-02-15", "2027-02-16", vacation_request_id=9)
    for change in told["changes"]:
        assert change["same"] == same_change(change["command"], change["arguments"], NOW.date()), change["id"]
        assert bool(change["touches"]) == bool(KINDS[change["command"]]), change["id"]
        assert change_arguments(change["command"], change["arguments"]), change["id"]
    assert told["requests"] == {} and told["settled"] == {}


V1_RENAMED = frozenset(
    {"vacation", "series", "day", "repeat", "pickup", "answer", "request", "message", "read", "unread", "post", "album", "opened", "shown", "clear"}
)
"""The changes of V1_CHANGES whose command, arguments or ranges version 2 tells otherwise."""


def _v1_command(change: Mapping[str, Any]) -> tuple[str, str]:
    """The command a change of V1_CHANGES has now, and its id."""
    told = migrated({"changes": [change]})["changes"][0]
    return told["command"], told["id"]


async def test_a_change_kept_by_version_1_is_the_same_as_it_sent_now_and_read_back_by_its_days(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    """A vacation's and a series' last day was kept, where the day after it is sent now."""
    aula.vacations = [
        AulaVacation(7, CHILD.id, date(2027, 2, 15), date(2027, 2, 19), None, True),
        AulaVacation(8, CHILD.id, date(2027, 3, 1), date(2027, 3, 4), None, True),
    ]
    aula.presence_plans = [replace(PLAN, day=date(2027, 2, 15), comment=None, spare_time_activity=None, repeat_from=date(2027, 2, 15), repeat_to=date(2027, 3, 1))]
    await started_with(hass, freezer, hass_storage, V1_CHANGES)
    writes = len(aula.writes)
    vacation = {"type": "aula_connect/vacation/create", "entry_id": ENTRY_ID, "child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-20", "comment": ""}
    series = {
        "type": "aula_connect/plan/save",
        "entry_id": ENTRY_ID,
        "child_id": CHILD.id,
        "date": "2027-02-15",
        "repeat": "weekly",
        "repeat_end": "2027-03-02",
        "exit_type": "picked_up_by",
        "exit_with": "Mor",
    }
    for again, listed in ((vacation, "vacation"), (series, "series")):
        refused = (await _ask(client, again))["error"]
        assert (refused["code"], refused["translation_placeholders"]) == ("unsettled", {"unsettled_id": listed, "same": "true"}), refused
    assert len(aula.writes) == writes
    assert (await _check(client, "vacation"))["result"]["result"] == "done"
    assert (await _check(client, "series"))["result"]["result"] == "done"
    assert (await _check(client, "short"))["result"]["result"] == "not_done"


async def test_a_store_of_version_2_2_lists_no_picture_or_album_opened_and_keeps_each_calls_key(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
    hass_admin_user: MockUser,
) -> None:
    """Version 2.2 listed a picture and an album opened, which are listed no more."""
    key = family_actions.kept_key(hass_admin_user.id, "tap")
    sick, opened, shown = migrated(
        {
            "changes": [
                _kept("sick", "sick/report", {"child_id": CHILD.id}, "unknown", children=[CHILD.id], request=key),
                _kept("opened", "album/mark_opened", {"album_id": 4}, "unknown"),
                _kept("shown", "media/mark_seen", {"media_id": 5}, "done", settled=SENT),
            ]
        }
    )["changes"]
    lost = {"at": SENT, "result": None, "error": None, "unsettled_id": "opened", "same": True}
    sent = {"at": SENT, "result": None, "error": None, "unsettled_id": "sick", "same": True}
    requests = {key: sent, family_actions.kept_key(hass_admin_user.id, "opened"): lost}
    await started_with(hass, freezer, hass_storage, [sick, opened, shown], version=(2, 2), requests=requests, settled={"shown": {"at": SENT, "result": "done"}})
    [listed] = unsettled_of(hass).changes
    assert (listed["id"], listed["request_key"], "request" in listed) == ("sick", key, False)
    answer = await _ask(client, {"type": "aula_connect/request/get", "request_key": "tap", "age": 1})
    assert answer["result"] == _status("unsettled", unsettled_id="sick", same=True, change="unknown")
    answer = await _ask(client, {"type": "aula_connect/request/get", "request_key": "opened", "age": 1})
    assert answer["result"] == _status("not_sent")
    await unsettled_of(hass).async_save()
    saved = hass_storage[STORE]
    assert (saved["version"], saved["minor_version"], saved["data"]["settled"]) == (2, 3, {})


async def test_a_store_of_a_later_minor_version_of_version_2_is_kept_as_it_is(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    kept = unlisted(migrated({"changes": V1_CHANGES}))["changes"]
    await started_with(hass, freezer, hass_storage, kept, version=(2, 4))
    told = {change["id"]: change for change in unsettled_of(hass).changes}
    assert told["vacation"]["arguments"]["end"] == "2027-02-20"
    assert told["series"]["arguments"]["repeat_end"] == "2027-03-02"


async def test_a_store_of_version_2_1_keeps_its_changes_and_answers_by_the_commands_and_fields_named_now(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
    hass_admin_user: MockUser,
) -> None:
    aula.threads = [message_thread(1, "m1", read=True)]
    [marked, cleared, seen] = migrated(
        {
            "changes": [
                _kept("a", "thread/mark_read", {"thread_id": 1}, "unknown"),
                _kept("b", "notification/clear", {"kind": "posts"}, "unknown"),
                _kept("c", "post/mark_seen", {"post_id": 3}, "unknown"),
            ]
        }
    )["changes"]
    kept = [{**marked, "command": "thread/read", "same": "old"}, {**cleared, "command": "notifications/clear", "same": "old"}, seen]
    key = family_actions.kept_key(hass_admin_user.id, "tap")
    outcome = {"at": SENT, "result": {"after_error": False, "cleared": {"posts": 2}}, "error": None, "unsettled_id": None, "same": False}
    await started_with(hass, freezer, hass_storage, kept, version=(2, 1), requests={key: outcome})
    told = {change["id"]: change for change in unsettled_of(hass).changes}
    assert (told["a"]["command"], told["b"]["command"]) == ("thread/mark_read", "notification/clear")
    assert told["a"]["same"] == same_change("thread/mark_read", told["a"]["arguments"], NOW.date())
    assert (told["c"]["command"], told["c"]["same"], told["c"]["touches"]) == ("post/mark_seen", seen["same"], seen["touches"])
    assert (await _check(client, "a"))["result"]["result"] == "done"
    answer = await _ask(client, {"type": "aula_connect/request/get", "request_key": "tap", "age": 1})
    assert answer["result"]["result"] == {"after_error": False, "cleared": [{"kind": "posts", "count": 2}], "threads_unread": None}
    await hass.async_block_till_done()
    assert (hass_storage[STORE]["version"], hass_storage[STORE]["minor_version"]) == (2, 3)


def test_the_outcomes_kept_by_version_1_answer_as_the_api_answers_now() -> None:
    at = SENT
    error = {"message": "Failed"}
    kept: dict[str, dict[str, Any]] = {
        "done": {"at": at, "result": {"saved": True}, "error": None, "unsettled_id": None, "same": False, "digest": "old"},
        "marked": {"at": at, "result": {"marked": 2}, "error": None, "unsettled_id": None},
        "thread": {"at": at, "result": {"after_error": False, "marked": True}, "error": None, "unsettled_id": None},
        "cleared": {"at": at, "result": {"cleared": {"posts": 2, "messages": 1}, "threads_unread": 3}, "error": None, "unsettled_id": None},
        "cleared_no_messages": {"at": at, "result": {"cleared": {"calendar": 1}}, "error": None, "unsettled_id": None},
        "unknown": {"at": at, "result": None, "error": {**error, "code": "unknown", "translation_key": "unknown", "placeholders": {"unsettled_id": "a"}}, "unsettled_id": None},
        "right": {"at": at, "result": None, "error": {"code": "not_allowed", "translation_key": "not_allowed", "message": "The options do not allow sick reports for this user", "placeholders": {}}, "unsettled_id": None},
        "unnamed": {"at": at, "result": None, "error": {"code": "not_allowed", "translation_key": "not_allowed", "message": "No"}, "unsettled_id": None},
        "named": {"at": at, "result": None, "error": {**error, "code": "not_allowed", "translation_key": "right_missing", "placeholders": {"right": "vacations"}}, "unsettled_id": None},
        "day": {"at": at, "result": None, "error": {**error, "code": "invalid_format", "translation_key": "plan_day_closed", "placeholders": {}}, "unsettled_id": None},
        "request": {"at": at, "result": None, "error": {**error, "code": "not_found", "translation_key": "request_not_found", "placeholders": {"request_id": "9"}}, "unsettled_id": None},
        "listed": {"at": at, "result": None, "error": None, "unsettled_id": "a", "same": True},
    }
    told = migrated({"requests": kept, "settled": {"a": {"at": at, "result": "done"}}})["requests"]
    assert told["done"] == {"at": at, "result": {"after_error": False}, "error": None, "unsettled_id": None, "same": False}
    assert told["marked"]["result"] == {"after_error": False, "notifications_deleted": 2}
    assert told["thread"]["result"] == {"after_error": False, "changed": True}
    assert told["cleared"]["result"] == {"after_error": False, "cleared": [{"kind": "posts", "count": 2}, {"kind": "messages", "count": 1}], "threads_unread": 3}
    assert told["cleared_no_messages"]["result"] == {"after_error": False, "cleared": [{"kind": "calendar", "count": 1}], "threads_unread": None}
    assert {name: told[name]["error"]["code"] for name in ("unknown", "right", "named", "day", "request")} == {
        "unknown": "outcome_unknown",
        "right": "not_allowed",
        "named": "not_allowed",
        "day": "service_validation_error",
        "request": "not_found",
    }
    assert told["unknown"]["error"]["translation_key"] == "outcome_unknown"
    assert (told["right"]["error"]["translation_key"], told["right"]["error"]["placeholders"]) == ("right_missing", {"right": "sick_reports"})
    assert told["unnamed"]["error"]["placeholders"] == {"right": ""}
    assert told["named"]["error"]["placeholders"] == {"right": "vacations"}
    assert told["day"]["error"]["translation_key"] == "plan_day_closed"
    assert (told["request"]["error"]["translation_key"], told["request"]["error"]["placeholders"]) == ("vacation_request_not_found", {"vacation_request_id": "9"})
    assert (told["listed"]["unsettled_id"], told["listed"]["same"]) == ("a", True)


async def test_a_request_kept_by_version_1_is_answered_as_the_api_answers_now(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any], hass_admin_user: MockUser
) -> None:
    key = family_actions.kept_key(hass_admin_user.id, "tap")
    outcome = {"at": SENT, "result": {"deleted": True}, "error": None, "unsettled_id": None, "same": False, "digest": "old"}
    await started_with(hass, freezer, hass_storage, V1_CHANGES, requests={key: outcome})
    assert [change["command"] for change in unsettled_of(hass).changes] == [command for command, _ in map(_v1_command, V1_CHANGES) if command not in UNLISTED]
    answer = await _ask(client, {"type": "aula_connect/request/get", "request_key": "tap", "age": 1})
    assert answer["result"] == {"status": "done", "result": {"after_error": False}, "error": None, "unsettled_id": None, "same": None, "change": None}
    await hass.async_block_till_done()
    assert hass_storage[STORE]["version"] == 2


async def test_listed_changes_cover_every_browsed_day_of_their_series(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
    reader: MockHAClientWebSocket,
) -> None:
    await set_up(hass, freezer)
    plan = {"type": "aula_connect/plan/save", "entry_id": _entry_id(hass), "child_id": CHILD.id, **SAVE}
    series = await _listed_unknown(hass, aula, client, {**plan, "repeat": "weekly"}, "save_presence_plan")
    day = await _listed_unknown(hass, aula, client, {**plan, "date": "2027-01-08"}, "save_presence_plan")
    sick = await _listed_unknown(hass, aula, client, _sick(hass), "report_sick")
    shown = {change["id"]: change["about"]["days"] for change in await _subscribe(reader)}
    assert shown == {series: ["2026-12-30", "2027-01-06", "2027-01-13"], day: ["2027-01-08"], sick: []}
    await watcher.send_json_auto_id({"type": "aula_connect/plan/subscribe", "entry_id": _entry_id(hass), "child_id": CHILD.id, "start": "2027-01-04", "end": "2027-01-11"})
    assert (await watcher.receive_json())["success"]
    sent = (await watcher.receive_json())["event"]
    assert [(found["date"], found["listed"]) for found in sent["days"]] == [
        ("2027-01-04", []),
        ("2027-01-05", []),
        ("2027-01-06", [series]),
        ("2027-01-07", []),
        ("2027-01-08", [day]),
        ("2027-01-09", []),
        ("2027-01-10", []),
    ]
    tuesday = await _listed_unknown(hass, aula, client, {**plan, "date": "2027-01-05"}, "save_presence_plan")
    while not (event := (await watcher.receive_json())["event"])["days"][1]["listed"]:
        pass
    assert [found["listed"] for found in event["days"][1:3]] == [[tuesday], [series]]
