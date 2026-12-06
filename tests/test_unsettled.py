"""Tests of the changes sent to Aula that are not yet settled, kept by Aula Connect and sent to every card."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from aula_connect.api.aula_errors import WriteUnconfirmedError
from aula_connect.api.models.module import AulaSickReportRoute
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.unsettled import same_change

from .fake_aula import CHILD, FakeAula
from .test_calendars import ALL_ALLOWED, NOW, set_up, without
from .test_family_entities import message_thread
from .test_init import DATA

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


def _listed(hass: HomeAssistant, user: MockUser | None, status: str, change: str = "sick/report", **arguments: Any) -> dict[str, Any]:
    """A listed change, but its id."""
    return {
        "change": change,
        "arguments": {"entry_id": _entry_id(hass), "child_id": CHILD.id, **arguments},
        "user_id": None if user is None else user.id,
        "sent": SENT,
        "status": status,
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
    watcher: MockHAClientWebSocket, hass_admin_user: MockUser,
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
    assert {name: value for name, value in sending.items() if name != "id"} == _listed(hass, hass_admin_user, "sending")
    assert isinstance(sending["id"], str) and sending["id"]
    gate.set()
    assert (await sender.receive_json())["success"]
    assert await _next(client) == []


async def test_a_change_not_known_done_stays_listed_until_a_check_tells_done_or_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    watcher: MockHAClientWebSocket, hass_admin_user: MockUser,
) -> None:
    await set_up(hass, freezer)
    assert await _subscribe(watcher, hass) == []
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unknown"
    assert _without_id(await _next(watcher)) == [_listed(hass, hass_admin_user, "sending")]
    [unknown] = await _next(watcher)
    assert {name: value for name, value in unknown.items() if name != "id"} == _listed(hass, hass_admin_user, "unknown")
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


async def test_an_action_s_change_is_listed_with_its_user_and_refused_again_while_unsettled(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_read_only_user: MockUser
) -> None:
    await set_up(hass, freezer)
    data = {"config_entry_id": _entry_id(hass), "child_id": CHILD.id}
    context = Context(user_id=hass_read_only_user.id)
    aula.error = WriteUnconfirmedError("Aula gave no answer")
    with pytest.raises(HomeAssistantError) as unknown:
        await hass.services.async_call(DOMAIN, "report_sick", data, blocking=True, context=context)
    assert unknown.value.translation_key == "unknown"
    assert _without_id(await _subscribe(client, hass)) == [_listed(hass, hass_read_only_user, "unknown")]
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
    assert [(change["change"], change["arguments"]["text"]) for change in await _subscribe(client, hass) if change["change"] == "thread/reply"] == [
        ("thread/reply", None)
    ]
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


async def test_the_unsettled_changes_are_kept_across_a_reload_one_sending_becomes_unknown_and_an_old_one_goes(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket,
    hass_storage: dict[str, Any], caplog: pytest.LogCaptureFixture,
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    assert await hass.config_entries.async_unload(entry_id)
    old = (NOW - timedelta(days=8)).astimezone(dt_util.UTC).isoformat()
    kept = [
        {"id": "a", "change": "sick/report", "arguments": {"entry_id": entry_id, "child_id": CHILD.id}, "user_id": None, "sent": SENT, "status": "sending"},
        {"id": "b", "change": "sick/undo", "arguments": {"entry_id": entry_id, "child_id": CHILD.id}, "user_id": None, "sent": SENT, "status": "checking"},
        {"id": "c", "change": "thread/reply", "arguments": {"entry_id": entry_id, "thread_id": 1, "text": "Hemmelig"}, "user_id": None, "sent": old, "status": "unknown"},
    ]
    hass_storage[f"{DOMAIN}.unsettled.{entry_id}"] = {"version": 1, "minor_version": 1, "key": f"{DOMAIN}.unsettled.{entry_id}", "data": {"changes": kept}}
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    assert [(change["id"], change["status"]) for change in await _subscribe(client, hass)] == [("a", "unknown"), ("b", "unknown")]
    assert "thread/reply" in caplog.text and "Hemmelig" not in caplog.text
    writes = len(aula.writes)
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "unsettled"
    assert len(aula.writes) == writes
    freezer.move_to(NOW.replace(hour=0) + timedelta(days=9))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await _next(client) == []


async def test_a_change_listed_is_kept_on_disk_before_it_is_sent_and_forgotten_with_the_entry(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer)
    entry_id = _entry_id(hass)
    key = f"{DOMAIN}.unsettled.{entry_id}"
    on_disk: list[Any] = []

    async def report_sick(child: Any) -> AulaSickReportRoute:
        on_disk.extend(change["status"] for change in hass_storage[key]["data"]["changes"])
        raise WriteUnconfirmedError("Aula gave no answer")

    setattr(aula, "report_sick", report_sick)
    aula.error = None
    assert (await _ask(client, _sick(hass)))["error"]["code"] == "not_done"
    assert on_disk == ["sending"]
    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage



SAME: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
    ("message/reply", {"child_id": 11, "thread_id": 1, "text": "Hej "}, "thread/reply", {"thread_id": 1, "text": " Hej", "page": 2}),
    ("thread/read", {"thread_id": 1}, "thread/read", {"thread_id": 1, "page": 3}),
    ("sick/report", {"entry_id": "a", "child_id": 11}, "sick/report", {"entry_id": "b", "child_id": 11}),
    ("vacation/add", {"child_ids": [11, 12], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}, "vacation/add", {"child_ids": [12, 11], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri "}),
    ("vacation/delete", {"vacation_id": 4}, "vacation/delete", {"vacation_id": 4}),
    ("vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}], "comment": ""}, "vacation_request/answer", {"request_id": 5, "child_id": 11, "days": [{"date": "2027-02-15", "is_coming": False}]}),
    ("event/answer", {"event_id": 5, "answer": "accepted", "adults": 1}, "event/answer", {"event_id": 5, "answer": "accepted", "adults": 2}),
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 0}, "meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4, "index": 1}),
    ("notifications/clear", {"kind": "posts"}, "notifications/clear", {"kind": "posts"}),
    ("post/seen", {"post_id": 7}, "post/seen", {"post_id": 7}),
    ("album/seen", {"album_id": 7}, "album/seen", {"album_id": 7}),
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
    ("meeting/book", {"event_id": 3, "child_id": 11, "slot_id": 4}, "meeting/move", {"event_id": 3, "child_id": 11, "slot_id": 4}),
    ("notifications/clear", {"kind": "posts"}, "notifications/clear", {}),
    ("post/seen", {"post_id": 7}, "album/seen", {"album_id": 7}),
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


async def test_a_sick_report_leaves_the_list_at_the_end_of_its_day_and_its_check_then_cannot_tell(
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
    entry: Any = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.runtime_data.unsettled.changes == []
    assert await _next(watcher) == []
    check = {"type": "aula_connect/check", "change": "sick/report", "entry_id": _entry_id(hass), "child_id": CHILD.id}
    assert (await _ask(client, check))["result"] == {"result": "unknown"}


THROUGH_TWO_LOGINS: list[tuple[str, dict[str, Any], bool]] = [
    ("sick/report", {"child_id": 11}, True),
    ("sick/undo", {"child_id": 11}, True),
    ("vacation/add", {"child_ids": [11], "start": "2027-02-15", "end": "2027-02-16", "comment": "Fri"}, True),
    ("vacation/delete", {"vacation_id": 4}, True),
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
in Aula is, whoever sent it; a login's own is not."""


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
