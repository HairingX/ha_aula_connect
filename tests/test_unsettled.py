"""Tests of the changes sent to Aula that are not yet settled, kept by Aula Connect and sent to every card."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.aula_errors import WriteUnconfirmedError
from aula_connect.api.models.aula_event_detail_models import AulaEventInvitation
from aula_connect.api.models.aula_message_thread_models import AulaThreadRecipient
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

from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.devices import child_identifier
from custom_components.aula_connect.services import CHANGING
from custom_components.aula_connect.unsettled import DECLARED, same_change, unsettled_of
from custom_components.aula_connect.websocket_api import CHANGES as REGISTERED

from .fake_aula import CHILD, PARENT, PARENT_AT_SCHOOL, FakeAula
from .test_calendars import ALL_ALLOWED, NOW, at, set_up, without
from .test_family_entities import message_thread
from .test_init import DATA
from .test_presence_plans import SAVE
from .test_websocket_api import event_detail

SENT = dt_util.as_utc(NOW).isoformat()


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


@pytest.fixture
async def watcher(hass: HomeAssistant, client: MockHAClientWebSocket, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A second websocket client, connected before a test moves the clock on."""
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def _subscribe(client: MockHAClientWebSocket, hass: HomeAssistant) -> list[dict[str, Any]]:
    """Subscribe to the entry's unsettled changes: what is sent at once."""
    answer = await _ask(client, {"type": "aula_connect/unsettled/subscribe", "entry_id": _entry_id(hass)})
    assert answer["success"] and answer["result"] is None, answer
    return await _next(client)


async def _next(client: MockHAClientWebSocket) -> list[dict[str, Any]]:
    message = await client.receive_json()
    assert message["type"] == "event", message
    return message["event"]["changes"]


def _sick(hass: HomeAssistant, command: str = "sick/report") -> dict[str, Any]:
    return {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "child_id": CHILD.id}


def _listed(hass: HomeAssistant, status: str) -> dict[str, Any]:
    """The child's sick report listed through the entry, but its id."""
    return {
        "change": "sick/report",
        "arguments": {"entry_id": _entry_id(hass), "child_id": CHILD.id},
        "sent": SENT,
        "status": status,
        "children": [CHILD.id],
        "whole": True,
        "untold": [],
    }


def _unanswered(aula: FakeAula, method: str) -> None:
    """Have Aula take the write `method` without an answer, and answer nothing after it."""

    async def write(*_: Any) -> None:
        aula.error = WriteUnconfirmedError("Aula gave no answer")
        raise aula.error

    setattr(aula, method, write)


def _without_id(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{name: value for name, value in change.items() if name != "id"} for change in changes]


async def test_a_change_is_listed_while_it_is_out_and_gone_once_aula_answers(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(client, hass) == []
    gate = asyncio.Event()
    report_sick = aula.report_sick

    async def held(child: Any) -> AulaSickReportRoute:
        await gate.wait()
        return await report_sick(child)

    setattr(aula, "report_sick", held)
    sender = watcher
    await sender.send_json_auto_id(_sick(hass))
    [sending] = await _next(client)
    assert {name: value for name, value in sending.items() if name != "id"} == _listed(hass, "sending")
    assert isinstance(sending["id"], str) and sending["id"]
    gate.set()
    assert (await sender.receive_json())["success"]
    assert await _next(client) == []


async def test_a_change_not_known_done_stays_listed_until_a_check_tells_done_or_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket,
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(watcher, hass) == []
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    assert _without_id(await _next(watcher)) == [_listed(hass, "sending")]
    [unknown] = await _next(watcher)
    assert {name: value for name, value in unknown.items() if name != "id"} == _listed(hass, "unknown")
    check = {"type": "aula_connect/check", "entry_id": _entry_id(hass), "unsettled_id": unknown["id"]}
    assert (await _ask(client, check))["result"] == {"result": "unknown"}
    assert [change["status"] for change in await _next(watcher)] == ["checking"]
    assert await _next(watcher) == [unknown]
    aula.error = None
    writes = list(aula.writes)
    assert (await _ask(client, check))["result"] == {"result": "not_done"}
    assert [change["status"] for change in await _next(watcher)] == ["checking"]
    assert await _next(watcher) == []
    assert aula.writes == writes
    assert (await _ask(client, check))["error"]["code"] == "not_found"


async def test_a_check_with_the_change_s_own_arguments_settles_the_listed_change(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    aula.error = None
    aula.sick.add(CHILD.id)
    [listed] = await _subscribe(watcher, hass)
    assert listed["status"] == "unknown"
    check = {"type": "aula_connect/check", "change": "sick/report", "entry_id": _entry_id(hass), "child_id": CHILD.id}
    assert (await _ask(client, check))["result"] == {"result": "done"}
    assert [change["status"] for change in await _next(watcher)] == ["checking"]
    assert await _next(watcher) == []


@pytest.mark.parametrize(
    ("error", "failing", "code"),
    [(None, None, None), (None, False, "not_done"), (ConnectionError("down"), None, "home_assistant_error")],
    ids=["done", "not_done", "not_sent"],
)
async def test_a_change_settled_as_it_is_sent_is_listed_no_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket, error: Exception | None, failing: bool | None, code: str | None,
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(watcher, hass) == []
    aula.error = error
    if failing is not None:
        aula.failing = {"report_sick": failing}
    answer = await _ask(client, _sick(hass))
    assert answer["success"] if code is None else answer["error"]["code"] == code
    assert [change["status"] for change in await _next(watcher)] == ["sending"]
    assert await _next(watcher) == []


async def test_the_same_change_is_not_sent_again_while_it_is_unsettled_but_another_is(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    aula.error = None
    writes = len(aula.writes)
    assert (await _ask(client, _sick(hass)))["error"] == {
        "code": "unsettled",
        "message": "Not sent: the same change was sent before, and whether it was done is not yet known",
    }
    assert len(aula.writes) == writes
    aula.sick.add(CHILD.id)
    assert (await _ask(client, _sick(hass, "sick/undo")))["success"]
    assert len(aula.writes) == writes + 1


async def test_an_action_s_change_is_kept_with_its_user_listed_without_it_and_refused_again_while_unsettled(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_read_only_user: MockUser
) -> None:
    await set_up(hass, freezer)
    data = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    context = Context(user_id=hass_read_only_user.id)
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    with pytest.raises(HomeAssistantError) as unknown:
        await hass.services.async_call(DOMAIN, "report_sick", data, blocking=True, context=context)
    assert unknown.value.translation_key == "unknown"
    assert _without_id(await _subscribe(client, hass)) == [_listed(hass, "unknown")]
    assert [change["user_id"] for change in unsettled_of(hass).changes] == [hass_read_only_user.id]
    with pytest.raises(ServiceValidationError) as again:
        await hass.services.async_call(DOMAIN, "report_sick", data, blocking=True)
    assert (again.value.translation_domain, again.value.translation_key) == (DOMAIN, "unsettled")
    aula.error = None
    checked = await hass.services.async_call(DOMAIN, "check_change", {**data, "change": "sick/report"}, blocking=True, return_response=True)
    assert checked == {"result": "not_done"}
    assert [change["status"] for change in await _next(client)] == ["checking"]
    assert await _next(client) == []


async def test_a_card_is_listed_only_the_changes_its_user_may_make_and_a_message_s_text_only_where_they_read_messages(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    _unanswered(aula, "reply")
    reply = {"type": "aula_connect/thread/reply", "entry_id": entry.entry_id, "thread_id": 1, "text": "Alma er syg"}
    assert (await _ask(client, reply))["error"]["code"] == "unknown"
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    assert [(change["change"], change["arguments"].get("text")) for change in await _subscribe(client, hass)] == [
        ("thread/reply", "Alma er syg"),
        ("sick/report", None),
    ]
    hass.config_entries.async_update_entry(entry, options=without("messages_read"))
    await hass.async_block_till_done()
    assert [
        (change["change"], change["arguments"]["text"], change["untold"]) for change in await _subscribe(client, hass) if change["change"] == "thread/reply"
    ] == [("thread/reply", None, ["text"])]
    hass.config_entries.async_update_entry(entry, options=without("messages_reply", "sick_reports"))
    await hass.async_block_till_done()
    assert await _subscribe(client, hass) == []


async def test_the_unsettled_changes_of_an_entry_not_loaded_are_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    answer = await _ask(client, {"type": "aula_connect/unsettled/subscribe", "entry_id": "nope"})
    assert answer["error"]["code"] == "not_found"
    check = {"type": "aula_connect/check", "entry_id": "nope", "unsettled_id": "x"}
    assert (await _ask(client, check))["error"]["code"] == "not_found"
    assert (await _ask(client, {"type": "aula_connect/check", "entry_id": _entry_id(hass)}))["error"]["code"] == "invalid_format"


STORE = f"{DOMAIN}.unsettled"
"""The store of every entry's unsettled changes."""

ENTRY_ID = "entry"


def _kept(listed_id: str, change: str, arguments: dict[str, Any], status: str, **fields: Any) -> dict[str, Any]:
    """A change as kept on disk."""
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


async def _started_with(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any], kept: list[dict[str, Any]]) -> None:
    """Start Aula Connect with `kept` on disk, and set up the entry ENTRY_ID."""
    hass_storage[STORE] = {"version": 1, "minor_version": 1, "key": STORE, "data": {"changes": kept}}
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(NOW)
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=ENTRY_ID, unique_id="account", title="Aula", data={**DATA, "entity_prefix": "Aula"}, options=ALL_ALLOWED, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_the_unsettled_changes_are_kept_across_a_restart_one_sending_becomes_unknown_and_an_old_one_goes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    hass_storage: dict[str, Any], caplog: pytest.LogCaptureFixture,
) -> None:
    old = (NOW - timedelta(days=8)).astimezone(dt_util.UTC).isoformat()
    kept = [
        _kept("a", "sick/report", {"child_id": CHILD.id}, "sending", children=[CHILD.id]),
        _kept("b", "sick/undo", {"child_id": CHILD.id}, "checking", children=[CHILD.id]),
        _kept("c", "thread/reply", {"thread_id": 1, "text": "Hemmelig"}, "unknown", sent=old),
    ]
    await _started_with(hass, freezer, hass_storage, kept)
    assert [(change["id"], change["status"]) for change in await _subscribe(client, hass)] == [("a", "unknown"), ("b", "unknown")]
    assert "thread/reply" in caplog.text and "Hemmelig" not in caplog.text
    writes = len(aula.writes)
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes
    freezer.move_to(NOW.replace(hour=0) + timedelta(days=9))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await _next(client) == []


async def test_a_reply_not_known_done_before_a_restart_is_read_back_by_what_was_read_before_it_was_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket, hass_storage: dict[str, Any],
) -> None:
    aula.threads = [message_thread(1, "m1")]
    guardian = PARENT_AT_SCHOOL.id
    reply = AulaMessage("m2", "Message", NOW, sender=AulaThreadRecipient("Pat", "Pat", "", "guardian", guardian), text=AulaMessageText("<p>Alma er syg</p>"))
    aula.thread_messages = {1: [reply]}
    newest = {"message_id": "m1", "sent": at(28, 9).isoformat()}
    await _started_with(hass, freezer, hass_storage, [_kept("a", "thread/reply", {"thread_id": 1, "text": "Alma er syg"}, "unknown", baseline=newest)])
    [listed] = await _subscribe(watcher, hass)
    assert set(listed) == {"id", "change", "arguments", "sent", "status", "children", "whole", "untold"}
    check = {"type": "aula_connect/check", "entry_id": ENTRY_ID, "unsettled_id": "a"}
    assert (await _ask(client, check))["result"] == {"result": "done"}
    assert "reply" not in [write for write, _ in aula.writes]


async def test_a_reply_not_known_done_is_read_back_after_its_entry_reloads_and_then_may_be_sent_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    _unanswered(aula, "reply")
    reply = {"type": "aula_connect/thread/reply", "entry_id": entry_id, "thread_id": 1, "text": "Alma er syg"}
    assert (await _ask(client, reply))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, "reply", FakeAula.reply.__get__(aula))
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    [listed] = unsettled_of(hass).changes
    checked = await _ask(client, {"type": "aula_connect/check", "entry_id": entry_id, "unsettled_id": listed["id"]})
    assert checked["result"] == {"result": "not_done"}
    assert unsettled_of(hass).changes == []
    assert (await _ask(client, reply))["success"]


def _held(aula: FakeAula, method: str) -> asyncio.Event:
    """Hold the write `method` until the event returned is set."""
    gate = asyncio.Event()
    write = getattr(aula, method)

    async def held(*arguments: Any) -> Any:
        await gate.wait()
        return await write(*arguments)

    setattr(aula, method, held)
    return gate


async def _out(hass: HomeAssistant, sender: MockHAClientWebSocket, message: dict[str, Any]) -> None:
    """Send `message`, and wait until its change is out."""
    await sender.send_json_auto_id(message)
    for _ in range(20):
        await asyncio.sleep(0)
    assert [change["status"] for change in unsettled_of(hass).changes] == ["sending"]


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


async def _second_login(hass: HomeAssistant, name: str = "other", title: str = "Aula 2") -> str:
    other = MockConfigEntry(
        domain=DOMAIN, unique_id=name, title=title, data={**DATA, "entity_prefix": title}, options=ALL_ALLOWED, version=2, minor_version=2
    )
    other.add_to_hass(hass)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    return other.entry_id


async def test_a_change_of_the_child_s_listed_through_a_login_not_loaded_is_not_sent_again_through_another(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    _unanswered(aula, "report_sick")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, "report_sick", FakeAula.report_sick.__get__(aula))
    assert await hass.config_entries.async_unload(first)
    await hass.async_block_till_done()
    writes = len(aula.writes)
    answer = await _ask(client, {"type": "aula_connect/sick/report", "entry_id": other, "child_id": CHILD.id})
    assert answer["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


async def test_a_card_of_another_login_is_listed_the_child_s_changes_and_may_check_them_but_not_the_login_s_own(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    _unanswered(aula, "reply")
    reply = {"type": "aula_connect/thread/reply", "entry_id": first, "thread_id": 1, "text": "Alma er syg"}
    assert (await _ask(client, reply))["error"]["code"] == "unknown"
    _unanswered(aula, "report_sick")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    aula.error = None
    answer = await _ask(watcher, {"type": "aula_connect/unsettled/subscribe", "entry_id": other})
    assert answer["success"]
    [sick] = await _next(watcher)
    assert (sick["change"], sick["arguments"]["entry_id"]) == ("sick/report", other)
    [own] = [change for change in unsettled_of(hass).changes if change["change"] == "thread/reply"]
    not_shown = await _ask(client, {"type": "aula_connect/check", "entry_id": other, "unsettled_id": own["id"]})
    assert not_shown["error"]["code"] == "not_found"
    checked = await _ask(client, {"type": "aula_connect/check", "entry_id": other, "unsettled_id": sick["id"]})
    assert checked["result"] == {"result": "not_done"}
    assert [change["status"] for change in await _next(watcher)] == ["checking"]
    assert await _next(watcher) == []
    assert [change["id"] for change in unsettled_of(hass).changes] == [own["id"]]


def _invited(response: str, **fields: Any) -> Any:
    """An invitation to an event asking how many come, as the guardian has answered it."""
    answered = AulaEventInvitation(PARENT_AT_SCHOOL.id, response, None, role="guardian", **fields)
    return event_detail(type="event", deadline_exceeded=False, invitations=[answered], asks_participants=True, max_participants=30, actual_participants=12)


async def test_a_check_of_another_answer_does_not_settle_the_answer_listed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[5] = _invited("waiting")
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)

    async def unanswered(*_: Any) -> None:
        aula.event_error = ConnectionError("down")
        raise WriteUnconfirmedError("Aula gave no answer")

    setattr(aula, "answer_event", unanswered)
    answer = {"type": "aula_connect/event/answer", "entry_id": entry_id, "event_id": 5, "answer": "accepted", "adults": 1, "children": 0}
    assert (await _ask(client, answer))["error"]["code"] == "unknown"
    aula.event_error = None
    aula.event_details[5] = _invited("accepted", adults=1, children=0)
    [listed] = unsettled_of(hass).changes
    check = {**answer, "type": "aula_connect/check", "change": "event/answer", "adults": 2}
    assert (await _ask(client, check))["result"] == {"result": "not_done"}
    assert unsettled_of(hass).changes == [listed]


async def test_a_change_that_cannot_be_written_down_before_it_is_sent_is_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    writes = len(aula.writes)
    with patch("homeassistant.helpers.storage._FileStoreIO.async_write", side_effect=WriteError("The disk is full")):
        answer = await _ask(client, _sick(hass))
    assert answer["error"]["code"] == "home_assistant_error"
    assert len(aula.writes) == writes
    assert unsettled_of(hass).changes == []


async def test_a_listed_change_whose_kept_arguments_are_not_a_change_s_is_checked_as_invalid(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    listed = unsettled_of(hass).async_add("sick/report", {"entry_id": _entry_id(hass), "child_id": "Alma"}, None, [CHILD.id], None)
    check = {"type": "aula_connect/check", "entry_id": _entry_id(hass), "unsettled_id": listed}
    assert (await _ask(client, check))["error"]["code"] == "invalid_format"


async def test_the_unsettled_changes_a_login_kept_on_its_own_are_not_taken_over_and_are_removed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    own = f"{DOMAIN}.unsettled.{ENTRY_ID}"
    kept = [_kept("a", "sick/report", {"child_id": CHILD.id}, "unknown", children=[CHILD.id])]
    hass_storage[own] = {"version": 1, "minor_version": 1, "key": own, "data": {"changes": kept}}
    await _started_with(hass, freezer, hass_storage, [])
    assert own not in hass_storage
    assert await _subscribe(client, hass) == []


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
    _unanswered(aula, "report_sick")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert STORE not in hass_storage


SAME: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
    ("message/reply", {"child_id": 11, "thread_id": 1, "text": "Hej "}, "thread/reply", {"thread_id": 1, "text": " Hej", "page": 2}),
    ("thread/read", {"thread_id": 1}, "thread/read", {"thread_id": 1, "page": 3}),
    ("sick/report", {"entry_id": "a", "child_id": 11}, "sick/report", {"entry_id": "b", "child_id": 11}),
    ("vacation/add", {"child_ids": [11, 12], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}, "vacation/add", {"child_ids": [12, 11], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri "}),
    ("vacation/delete", {"vacation_id": 4}, "vacation/delete", {"vacation_id": 4}),
    ("vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}], "comment": ""}, "vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}),
    ("event/answer", {"event_id": 5, "answer": "declined", "adults": None}, "event/answer", {"event_id": 5, "answer": "declined"}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}, "meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}),
    ("meeting/decline", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, "meeting/decline", {"event_id": 3, "child_id": 11}),
    ("notifications/clear", {"kind": "posts"}, "notifications/clear", {"kind": "posts"}),
    ("post/seen", {"post_id": 7}, "post/seen", {"post_id": 7}),
    ("album/seen", {"album_id": 7}, "album/seen", {"album_id": 7}),
    ("plan/save", {"child_id": 11, **SAVE, "comment": "Mor henter"}, "plan/save", {"child_id": 11, **SAVE, "comment": " Mor henter "}),
    ("plan/delete_repeat", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}, "plan/delete_repeat", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}),
    ("pickup/add", {"child_ids": [11, 12], "name": "Liv  Sample"}, "pickup/add", {"child_ids": [12, 11], "name": " Liv Sample"}),
]
"""Changes that do the same in Aula, though sent apart."""

NOT_SAME: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
    ("thread/reply", {"thread_id": 1, "text": "Hej"}, "thread/reply", {"thread_id": 2, "text": "Hej"}),
    ("thread/reply", {"thread_id": 1, "text": "Hej"}, "thread/reply", {"thread_id": 1, "text": "Hej igen"}),
    ("thread/read", {"thread_id": 1}, "thread/unread", {"thread_id": 1}),
    ("sick/report", {"child_id": 11}, "sick/undo", {"child_id": 11}),
    ("vacation/add", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-16"}, "vacation/add", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-17"}),
    ("vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}, "vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": True}]}),
    ("event/answer", {"event_id": 5, "answer": "accepted"}, "event/answer", {"event_id": 5, "answer": "accepted", "occurrence": "2027-01-04"}),
    ("event/answer", {"event_id": 5, "answer": "accepted", "adults": 1, "children": 0}, "event/answer", {"event_id": 5, "answer": "accepted", "adults": 2, "children": 0}),
    ("event/answer", {"event_id": 5, "answer": "accepted", "adults": 1, "children": 0}, "event/answer", {"event_id": 5, "answer": "accepted", "adults": 1, "children": 1}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4}, "meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4}),
    ("meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}, "meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 2}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}, "meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 5, "index": 1}),
    ("notifications/clear", {"kind": "posts"}, "notifications/clear", {}),
    ("post/seen", {"post_id": 7}, "album/seen", {"album_id": 7}),
    ("plan/save", {"child_id": 11, **SAVE}, "plan/save", {"child_id": 11, **SAVE, "exit": "16:00"}),
    ("plan/save", {"child_id": 11, **SAVE}, "plan/save", {"child_id": 11, **SAVE, "repeat": "weekly"}),
    ("plan/save", {"child_id": 11, **SAVE}, "plan/save", {"child_id": 12, **SAVE}),
    ("plan/delete_repeat", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}, "plan/delete_repeat", {"child_id": 11, "plan_id": 3, "date": "2027-01-13"}),
    ("pickup/add", {"child_ids": [11], "name": "Liv Sample"}, "pickup/add", {"child_ids": [11, 12], "name": "Liv Sample"}),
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


async def test_a_reply_sent_again_on_another_page_with_its_text_trimmed_is_not_sent_twice(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    _unanswered(aula, "reply")
    reply = {"type": "aula_connect/thread/reply", "entry_id": _entry_id(hass), "thread_id": 1, "text": "Alma er syg"}
    assert (await _ask(client, reply))["error"]["code"] == "unknown"
    aula.error = None
    writes = len(aula.writes)
    again = {"type": "aula_connect/message/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": " Alma er syg "}
    assert (await _ask(client, again))["error"]["code"] == "unsettled"
    assert (await _ask(client, {**reply, "page": 2}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


async def test_a_sick_report_leaves_the_list_at_the_end_of_its_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    _unanswered(aula, "report_sick")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    aula.error = None
    aula.sick.add(CHILD.id)
    [listed] = await _subscribe(watcher, hass)
    assert listed["status"] == "unknown"
    freezer.move_to(NOW.replace(hour=0) + timedelta(days=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []
    assert await _next(watcher) == []
    check = {"type": "aula_connect/check", "entry_id": _entry_id(hass), "unsettled_id": listed["id"]}
    assert (await _ask(client, check))["error"]["code"] == "not_found"


THROUGH_TWO_LOGINS: list[tuple[str, dict[str, Any], bool]] = [
    ("sick/report", {"child_id": 11}, True),
    ("sick/undo", {"child_id": 11}, True),
    ("vacation/add", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}, True),
    ("vacation/delete", {"vacation_id": 4}, True),
    ("plan/save", {"child_id": 11, **SAVE}, True),
    ("plan/delete_repeat", {"child_id": 11, "plan_id": 3, "date": "2027-01-06"}, True),
    ("pickup/add", {"child_ids": [11], "name": "Liv Sample"}, True),
    ("pickup/delete", {"pickup_id": 31}, True),
    ("vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}, True),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, True),
    ("meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, True),
    ("meeting/decline", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, True),
    ("message/reply", {"child_id": 11, "thread_id": 1, "text": "Hej"}, False),
    ("thread/reply", {"thread_id": 1, "text": "Hej"}, False),
    ("thread/read", {"thread_id": 1}, False),
    ("thread/unread", {"thread_id": 1}, False),
    ("notifications/clear", {"kind": "posts"}, False),
    ("post/seen", {"post_id": 7}, False),
    ("album/seen", {"album_id": 7}, False),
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


async def test_a_change_of_the_child_s_listed_through_one_login_is_not_sent_again_through_another(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = MockConfigEntry(
        domain=DOMAIN, unique_id="other", title="Aula 2", data={**DATA, "entity_prefix": "Aula 2"}, options=ALL_ALLOWED, version=2, minor_version=2
    )
    other.add_to_hass(hass)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    _unanswered(aula, "add_vacation")
    vacation = {"type": "aula_connect/vacation/add", "child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}
    assert (await _ask(client, {**vacation, "entry_id": first}))["error"]["code"] == "unknown"
    aula.error = None
    writes = len(aula.writes)
    assert (await _ask(client, {**vacation, "entry_id": other.entry_id}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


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
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"


SIBLING = replace(CHILD, id=12, profile_id=102, first_name="Bo", name="Bo Example", short_name="BE", user_id="bo")
"""A second child, of the first login alone."""


async def _two_logins_apart(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> tuple[FakeAula, str, str]:
    """A first login with Alma and Bo, and a second with Alma alone, each its own Aula account:
    the first's account, and the two entries' ids."""
    first = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", side_effect=[first, FakeAula(PARENT)]):
        await set_up(hass, freezer)
        other = await _second_login(hass)
    return first, _entry_id(hass), other


@pytest.mark.parametrize(
    ("message", "method"),
    [
        ({"type": "aula_connect/pickup/add", "child_ids": [CHILD.id], "name": "Farmor"}, "add_pickup_name"),
        ({"type": "aula_connect/plan/save", "child_id": CHILD.id, **SAVE}, "save_presence_plan"),
    ],
    ids=["pickup-add", "plan-save"],
)
async def test_a_change_of_the_child_s_presence_listed_through_one_login_is_not_sent_again_through_another(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, message: dict[str, Any], method: str
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    original = getattr(aula, method)
    _unanswered(aula, method)
    assert (await _ask(client, {**message, "entry_id": first}))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, method, original)
    writes = len(aula.writes)
    assert (await _ask(client, {**message, "entry_id": other}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


async def test_a_card_of_another_login_is_listed_a_name_added_to_fetch_the_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    _unanswered(aula, "add_pickup_name")
    add = {"type": "aula_connect/pickup/add", "entry_id": first, "child_ids": [CHILD.id], "name": "Farmor"}
    assert (await _ask(client, add))["error"]["code"] == "unknown"
    assert (await _ask(watcher, {"type": "aula_connect/unsettled/subscribe", "entry_id": other}))["success"]
    assert [(change["change"], change["arguments"]["entry_id"]) for change in await _next(watcher)] == [("pickup/add", other)]


async def test_a_change_whose_entry_is_unloaded_while_it_is_made_ready_is_not_found_and_not_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    gate = _held(aula, "threads_about")
    reply = {"type": "aula_connect/message/reply", "entry_id": entry_id, "child_id": CHILD.id, "thread_id": 1, "text": "Alma er syg"}
    await watcher.send_json_auto_id(reply)
    for _ in range(20):
        await asyncio.sleep(0)
    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    gate.set()
    assert (await watcher.receive_json())["error"]["code"] == "not_found"
    assert aula.writes == []
    assert unsettled_of(hass).changes == []


async def test_a_check_whose_entry_is_unloaded_while_it_is_made_ready_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    gate = _held(aula, "threads_about")
    check = {"type": "aula_connect/check", "change": "message/reply", "entry_id": entry_id, "child_id": CHILD.id, "thread_id": 1, "text": "Hej"}
    await watcher.send_json_auto_id(check)
    for _ in range(20):
        await asyncio.sleep(0)
    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    gate.set()
    assert (await watcher.receive_json())["error"]["code"] == "not_found"


async def test_a_vacation_deleted_through_one_login_is_the_change_of_its_own_child_alone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    first, first_id, other_id = await _two_logins_apart(hass, freezer)
    first.vacations = [AulaVacation(7, SIBLING.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    _unanswered(first, "delete_vacation")
    assert (await _ask(client, {"type": "aula_connect/vacation/delete", "entry_id": first_id, "vacation_id": 7}))["error"]["code"] == "unknown"
    first.error = None
    [listed] = unsettled_of(hass).changes
    assert listed["children"] == [SIBLING.id]
    assert (await _ask(watcher, {"type": "aula_connect/unsettled/subscribe", "entry_id": other_id}))["success"]
    assert await _next(watcher) == []
    by_id = await _ask(client, {"type": "aula_connect/check", "entry_id": other_id, "unsettled_id": listed["id"]})
    assert by_id["error"]["code"] == "not_found"
    by_arguments = await _ask(client, {"type": "aula_connect/check", "change": "vacation/delete", "entry_id": other_id, "vacation_id": 7})
    assert by_arguments["success"]
    assert unsettled_of(hass).changes == [listed]


async def test_a_card_of_another_login_is_told_a_change_with_its_own_children_alone_and_the_comment_only_where_all_are(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    first, first_id, other_id = await _two_logins_apart(hass, freezer)
    _unanswered(first, "add_vacation")
    vacation = {"type": "aula_connect/vacation/add", "child_ids": [CHILD.id, SIBLING.id], "start": "2027-02-15", "end": "2027-02-16"}
    assert (await _ask(client, {**vacation, "entry_id": first_id, "comment": "Bo til tandlæge"}))["error"]["code"] == "unknown"
    assert (await _ask(client, {**vacation, "entry_id": first_id, "child_ids": [CHILD.id], "comment": "Fri"}))["error"]["code"] == "unknown"
    first.error = None
    assert (await _ask(watcher, {"type": "aula_connect/unsettled/subscribe", "entry_id": other_id}))["success"]
    told = [(change["arguments"]["entry_id"], change["arguments"]["child_ids"], change["arguments"]["comment"]) for change in await _next(watcher)]
    assert told == [(other_id, [CHILD.id], None), (other_id, [CHILD.id], "Fri")]


async def test_a_check_through_a_login_with_some_of_a_change_s_children_answers_its_part_and_leaves_the_change_listed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    first, first_id, other_id = await _two_logins_apart(hass, freezer)
    _unanswered(first, "add_vacation")
    vacation = {"type": "aula_connect/vacation/add", "entry_id": first_id, "child_ids": [CHILD.id, SIBLING.id], "start": "2027-02-15", "end": "2027-02-16"}
    assert (await _ask(client, vacation))["error"]["code"] == "unknown"
    first.error = None
    [listed] = unsettled_of(hass).changes
    checked = await _ask(client, {"type": "aula_connect/check", "entry_id": other_id, "unsettled_id": listed["id"]})
    assert checked["result"] == {"result": "not_done"}
    assert unsettled_of(hass).changes == [{**listed, "parts": {str(CHILD.id): "not_done"}}]
    checked = await _ask(client, {"type": "aula_connect/check", "entry_id": first_id, "unsettled_id": listed["id"]})
    assert checked["result"] == {"result": "not_done"}
    assert unsettled_of(hass).changes == []


async def test_two_checks_of_one_listed_change_read_it_once_and_both_answer_what_was_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    report_sick = aula.report_sick
    _unanswered(aula, "report_sick")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, "report_sick", report_sick)
    [listed] = unsettled_of(hass).changes
    gate = _held(aula, "check_sick_report")
    reads = aula.reads.count("check_sick_report")
    by_id = {"type": "aula_connect/check", "entry_id": _entry_id(hass), "unsettled_id": listed["id"]}
    await watcher.send_json_auto_id(by_id)
    await client.send_json_auto_id({"type": "aula_connect/check", "change": "sick/report", "entry_id": _entry_id(hass), "child_id": CHILD.id})
    for _ in range(20):
        await asyncio.sleep(0)
    gate.set()
    assert (await watcher.receive_json())["result"] == {"result": "not_done"}
    assert (await client.receive_json())["result"] == {"result": "not_done"}
    assert aula.reads.count("check_sick_report") == reads + 1
    assert unsettled_of(hass).changes == []
    assert (await _ask(client, _sick(hass)))["success"]


def test_every_change_sent_to_aula_is_declared_a_change_of_the_child_s_or_of_the_login_s_own() -> None:
    assert set(REGISTERED) <= set(DECLARED)
    assert {command for command, _, _ in CHANGING.values()} <= set(DECLARED)


async def _vacation_unanswered(hass: HomeAssistant, aula: FakeAula, client: MockHAClientWebSocket, entry_id: str) -> dict[str, Any]:
    """Delete Alma's vacation 7 through the entry without an answer from Aula; the message."""
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    original = aula.delete_vacation
    _unanswered(aula, "delete_vacation")
    delete = {"type": "aula_connect/vacation/delete", "entry_id": entry_id, "vacation_id": 7}
    assert (await _ask(client, delete))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, "delete_vacation", original)
    return delete


async def test_a_vacation_deleted_without_an_answer_and_gone_since_is_settled_by_a_check_of_its_arguments(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    await _vacation_unanswered(hass, aula, client, _entry_id(hass))
    aula.vacations = []
    checked = await _ask(client, {"type": "aula_connect/check", "change": "vacation/delete", "entry_id": _entry_id(hass), "vacation_id": 7})
    assert checked["result"] == {"result": "done"}
    assert unsettled_of(hass).changes == []


async def test_a_vacation_deleted_without_an_answer_and_gone_since_is_not_sent_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    delete = await _vacation_unanswered(hass, aula, client, _entry_id(hass))
    aula.vacations = []
    writes = len(aula.writes)
    assert (await _ask(client, delete))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


async def test_a_name_deleted_without_an_answer_is_settled_by_a_check_of_its_arguments_once_it_is_gone(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    delete = aula.delete_pickup_suggestion

    async def gone_unanswered(suggestion_id: int) -> None:
        await delete(suggestion_id)
        aula.error = WriteUnconfirmedError("Aula gave no answer")
        raise aula.error

    setattr(aula, "delete_pickup_suggestion", gone_unanswered)
    assert (await _ask(client, {"type": "aula_connect/pickup/delete", "entry_id": _entry_id(hass), "pickup_id": 31}))["error"]["code"] == "unknown"
    aula.error = None
    [listed] = unsettled_of(hass).changes
    assert listed["children"] == [CHILD.id]
    checked = await _ask(client, {"type": "aula_connect/check", "change": "pickup/delete", "entry_id": _entry_id(hass), "pickup_id": 31})
    assert checked["result"] == {"result": "done"}
    assert unsettled_of(hass).changes == []


async def test_a_check_through_one_login_is_answered_though_another_checking_at_once_is_unloaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    await _vacation_unanswered(hass, aula, client, first)
    [listed] = unsettled_of(hass).changes
    gate = _held(aula, "get_vacations")
    await client.send_json_auto_id({"type": "aula_connect/check", "entry_id": first, "unsettled_id": listed["id"]})
    await _spin()
    await watcher.send_json_auto_id({"type": "aula_connect/check", "entry_id": other, "unsettled_id": listed["id"]})
    await _spin()
    assert await hass.config_entries.async_unload(first)
    gate.set()
    assert (await watcher.receive_json())["result"] == {"result": "not_done"}
    assert (await client.receive_json())["error"]["code"] == "not_found"
    assert unsettled_of(hass).changes == []


async def _spin() -> None:
    for _ in range(30):
        await asyncio.sleep(0)


async def test_a_sick_report_aula_answers_after_its_entry_is_unloaded_is_told_done(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    gate = _held(aula, "report_sick")
    await client.send_json_auto_id(_sick(hass))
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
    await client.send_json_auto_id({"type": "aula_connect/message/reply", "entry_id": _entry_id(hass), "child_id": CHILD.id, "thread_id": 1, "text": "Alma er syg"})
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    gate.set()
    assert (await client.receive_json())["success"]
    assert [write for write, _ in aula.writes].count("reply") == 1


async def _two_children(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> FakeAula:
    """One login with Alma and Bo; its Aula account."""
    fake = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", return_value=fake):
        await set_up(hass, freezer)
    return fake


async def _vacation_of_both_with_bo_left_out(hass: HomeAssistant, fake: FakeAula, client: MockHAClientWebSocket) -> None:
    """Register a vacation of Alma and Bo without an answer, then disable Bo's device."""
    _unanswered(fake, "add_vacation")
    add = {"type": "aula_connect/vacation/add", "entry_id": _entry_id(hass), "child_ids": [CHILD.id, SIBLING.id], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}
    assert (await _ask(client, add))["error"]["code"] == "unknown"
    fake.error = None
    registry = dr.async_get(hass)
    device: Any = registry.async_get_child_device_by_identifier(child_identifier(_entry_id(hass), SIBLING), _entry_id(hass))
    registry.async_update_child_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done()


async def test_a_change_of_a_child_left_out_everywhere_is_read_back_and_settled_by_the_rest(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    fake = await _two_children(hass, freezer)
    await _vacation_of_both_with_bo_left_out(hass, fake, client)
    [listed] = unsettled_of(hass).changes
    checked = await _ask(client, {"type": "aula_connect/check", "entry_id": _entry_id(hass), "unsettled_id": listed["id"]})
    assert checked["result"] == {"result": "not_done"}
    assert unsettled_of(hass).changes == []


async def test_the_sending_login_is_told_a_change_with_its_enabled_children_alone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    fake = await _two_children(hass, freezer)
    await _vacation_of_both_with_bo_left_out(hass, fake, client)
    [change] = await _subscribe(watcher, hass)
    assert (change["arguments"]["child_ids"], change["arguments"]["comment"]) == ([CHILD.id], "Fri")


async def test_a_child_s_change_stays_listed_through_another_login_when_the_login_it_went_through_is_removed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    report_sick = aula.report_sick
    _unanswered(aula, "report_sick")
    assert (await _ask(client, {**_sick(hass), "entry_id": first}))["error"]["code"] == "unknown"
    _unanswered(aula, "reply")
    reply = {"type": "aula_connect/thread/reply", "entry_id": first, "thread_id": 1, "text": "Alma er syg"}
    assert (await _ask(client, reply))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, "report_sick", report_sick)
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert [change["change"] for change in unsettled_of(hass).changes] == ["sick/report"]
    writes = len(aula.writes)
    assert (await _ask(client, {**_sick(hass), "entry_id": other}))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes


@pytest.mark.parametrize("command", ["pickup/delete", "check"])
async def test_a_name_deleted_or_checked_whose_entry_is_unloaded_while_it_is_made_ready_is_not_found(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, command: str
) -> None:
    await set_up(hass, freezer)
    gate = _held(aula, "get_pickup_responsibles")
    message = {"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "pickup_id": 31}
    await client.send_json_auto_id(message if command != "check" else {**message, "change": "pickup/delete"})
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    gate.set()
    assert (await client.receive_json())["error"]["code"] == "not_found"
    assert "delete_pickup_suggestion" not in [write for write, _ in aula.writes]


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


def _switch(hass: HomeAssistant, entry_id: str, child: Any, enabled: bool) -> None:
    """Enable or disable the device of the entry's child."""
    registry = dr.async_get(hass)
    device: Any = registry.async_get_child_device_by_identifier(child_identifier(entry_id, child), entry_id)
    registry.async_update_child_device(device.id, disabled_by=None if enabled else dr.DeviceEntryDisabler.USER)


async def _vacation_of_both_through_the_first(hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket) -> tuple[str, str, str]:
    """A vacation of Alma and Bo, told nothing of, through a first login with both, beside a
    second with Alma alone; its listed id, and the logins' ids."""
    first, first_id, other_id = await _two_logins_apart(hass, freezer)
    _unanswered(first, "add_vacation")
    vacation = {"type": "aula_connect/vacation/add", "entry_id": first_id, "child_ids": [CHILD.id, SIBLING.id], "start": "2027-02-15", "end": "2027-02-16", "comment": "Bo til tandlæge"}
    assert (await _ask(client, vacation))["error"]["code"] == "unknown"
    first.error = None
    [listed] = unsettled_of(hass).changes
    return listed["id"], first_id, other_id


async def test_a_login_lacking_a_child_of_a_change_is_told_neither_its_comment_nor_that_it_reads_it_whole_while_the_sender_is_unloaded(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    _, first_id, other_id = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    assert (await _ask(watcher, {"type": "aula_connect/unsettled/subscribe", "entry_id": other_id}))["success"]
    [change] = await _next(watcher)
    assert change["arguments"]["child_ids"] == [CHILD.id] and change["arguments"]["comment"] is None
    assert (change["children"], change["whole"], change["untold"]) == ([CHILD.id], False, ["comment"])


async def test_a_check_through_a_login_with_part_of_the_children_leaves_the_change_listed_while_the_sender_is_unloaded(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    listed_id, first_id, other_id = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    checked = await _ask(client, {"type": "aula_connect/check", "entry_id": other_id, "unsettled_id": listed_id})
    assert checked["result"] == {"result": "not_done"}
    assert [(change["id"], change["parts"]) for change in unsettled_of(hass).changes] == [(listed_id, {str(CHILD.id): "not_done"})]


async def test_the_part_a_check_found_is_kept_on_disk_with_the_change(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    listed_id, _, other_id = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert (await _ask(client, {"type": "aula_connect/check", "entry_id": other_id, "unsettled_id": listed_id}))["result"] == {"result": "not_done"}
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [change["parts"] for change in hass_storage[STORE]["data"]["changes"]] == [{str(CHILD.id): "not_done"}]


async def test_checks_through_logins_that_each_read_part_of_a_change_settle_it_together(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    first = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    third = FakeAula(replace(PARENT, children=[SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", side_effect=[first, FakeAula(PARENT), third]):
        await set_up(hass, freezer)
        other_id = await _second_login(hass)
        third_id = await _second_login(hass, "third", "Aula 3")
    first_id = _entry_id(hass)
    _unanswered(first, "add_vacation")
    vacation = {"type": "aula_connect/vacation/add", "entry_id": first_id, "child_ids": [CHILD.id, SIBLING.id], "start": "2027-02-15", "end": "2027-02-16"}
    assert (await _ask(client, vacation))["error"]["code"] == "unknown"
    [listed] = unsettled_of(hass).changes
    assert await hass.config_entries.async_unload(first_id)
    await hass.async_block_till_done()
    assert (await _ask(client, {"type": "aula_connect/check", "entry_id": other_id, "unsettled_id": listed["id"]}))["result"] == {"result": "not_done"}
    assert len(unsettled_of(hass).changes) == 1
    assert (await _ask(client, {"type": "aula_connect/check", "entry_id": third_id, "unsettled_id": listed["id"]}))["result"] == {"result": "not_done"}
    assert unsettled_of(hass).changes == []


async def test_a_change_whose_other_children_are_left_out_after_a_part_was_found_is_settled(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    listed_id, first_id, other_id = await _vacation_of_both_through_the_first(hass, freezer, client)
    assert (await _ask(client, {"type": "aula_connect/check", "entry_id": other_id, "unsettled_id": listed_id}))["result"] == {"result": "not_done"}
    assert len(unsettled_of(hass).changes) == 1
    _switch(hass, first_id, SIBLING, False)
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []


@pytest.mark.parametrize("disabled", [False, True], ids=["not-loaded", "child-disabled"])
async def test_removing_the_sending_login_keeps_a_child_s_change_for_another_login_whatever_its_state(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, disabled: bool
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    report_sick = aula.report_sick
    _unanswered(aula, "report_sick")
    assert (await _ask(client, {**_sick(hass), "entry_id": first}))["error"]["code"] == "unknown"
    aula.error = None
    setattr(aula, "report_sick", report_sick)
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
    other = await _second_login(hass)
    _unanswered(aula, "add_vacation")
    add = {"type": "aula_connect/vacation/add", "entry_id": first, "child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-16", "comment": "Hos farmor"}
    assert (await _ask(client, add))["error"]["code"] == "unknown"
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert len(unsettled_of(hass).changes) == 1
    assert await hass.config_entries.async_remove(other)
    await hass.async_block_till_done()
    assert unsettled_of(hass).changes == []
    assert STORE not in hass_storage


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


@pytest.mark.parametrize(
    ("method", "message"),
    [
        ("report_sick", {"type": "aula_connect/sick/report", "child_id": CHILD.id}),
        ("delete_vacation", {"type": "aula_connect/vacation/delete", "vacation_id": 7}),
        ("clear_notifications", {"type": "aula_connect/notifications/clear", "kind": "calendar"}),
    ],
    ids=["sick", "vacation-delete", "notifications-clear"],
)
async def test_a_change_out_without_an_answer_after_its_entry_is_unloaded_is_told_unknown_and_stays_listed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, method: str, message: dict[str, Any]
) -> None:
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 2, 15), date(2027, 2, 16), None, True)]
    await set_up(hass, freezer)
    gate = _held_unanswered(aula, method)
    await client.send_json_auto_id({**message, "entry_id": _entry_id(hass)})
    await _spin()
    assert await hass.config_entries.async_unload(_entry_id(hass))
    await hass.async_block_till_done()
    gate.set()
    assert (await client.receive_json())["error"]["code"] == "unknown"
    assert [change["status"] for change in unsettled_of(hass).changes] == ["unknown"]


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
    assert hass_storage[f"{DOMAIN}.family.{entry_id}"]["data"][str(CHILD.id)]["sick"]


async def test_a_login_is_told_a_child_s_listed_change_once_the_child_is_enabled_and_no_more_once_disabled(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    other = await _second_login(hass)
    _switch(hass, other, CHILD, False)
    await hass.async_block_till_done()
    _unanswered(aula, "report_sick")
    assert (await _ask(client, {**_sick(hass), "entry_id": first}))["error"]["code"] == "unknown"
    aula.error = None
    assert (await _ask(watcher, {"type": "aula_connect/unsettled/subscribe", "entry_id": other}))["success"]
    assert await _next(watcher) == []
    _switch(hass, other, CHILD, True)
    await hass.async_block_till_done()
    [shown] = await _next(watcher)
    assert (shown["children"], shown["whole"]) == ([CHILD.id], True)
    _switch(hass, other, CHILD, False)
    await hass.async_block_till_done()
    assert await _next(watcher) == []
    by_id = await _ask(client, {"type": "aula_connect/check", "entry_id": other, "unsettled_id": shown["id"]})
    assert by_id["error"]["code"] == "not_found"


async def test_a_send_out_while_its_entry_is_removed_settles_the_change_kept_for_another_login(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, watcher: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    first = _entry_id(hass)
    await _second_login(hass)
    gate = _held(aula, "report_sick")
    await _out(hass, watcher, {**_sick(hass), "entry_id": first})
    assert await hass.config_entries.async_remove(first)
    await hass.async_block_till_done()
    assert [change["status"] for change in unsettled_of(hass).changes] == ["sending"]
    gate.set()
    assert (await watcher.receive_json())["success"]
    assert unsettled_of(hass).changes == []
