"""Tests of what a child brings each day: the standard with its changes, kept in the entry's own
store, sent with the child's days, changed through the websocket API and by the actions."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import count
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect import family_actions
from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.packing import thing_key
from custom_components.aula_connect.packing_store import async_move_standard
from custom_components.aula_connect.unsettled import unsettled_of

from .fake_aula import CHILD, SCHOOL, FakeAula
from .test_calendars import at, event, set_up
from .test_init import DATA
from .targets import targeted

THINGS: list[dict[str, Any]] = [
    {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "all", "children": []}]},
    {"name": "Håndklæde", "contents": []},
]
PACKING: list[dict[str, Any]] = [{"subject": "Idræt", "items": ["Idrætstaske"], "for": "all", "children": []}]
STANDARD: dict[str, Any] = {"shared_rights": RIGHTS, "things": THINGS, "packing": PACKING}
"""The options of an entry of minor version 8, which kept the standard."""

BAG: dict[str, Any] = {
    "name": "Idrætstaske",
    "key": "idrætstaske",
    "icon": "mdi:bag-personal",
    "subject": "IDR",
    "subject_key": "idræt",
    "contents": [{"name": "Håndklæde", "icon": None}],
    "changed": False,
    "change_ids": [],
    "packed": False,
}
SHOES: dict[str, Any] = {
    "name": "Indesko",
    "key": "indesko",
    "icon": None,
    "subject": "IDR",
    "subject_key": "idræt",
    "contents": [],
    "changed": True,
    "change_ids": [],
    "packed": False,
}
KEYS = count(1)


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client of the admin user, Mock User."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


def _packing(hass: HomeAssistant) -> Any:
    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing


async def _set_up(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, options: dict[str, Any] = STANDARD, time_zone: str = "Europe/Copenhagen"
) -> None:
    """Set up the made-up account with gym on Monday and Danish on Tuesday, from an entry of
    minor version 8."""
    aula.events[SCHOOL.id] = [
        event(1, "IDR", at(28, 8), at(28, 9), type="lesson"),
        event(2, "Dansk", at(29, 8), at(29, 9), type="lesson"),
    ]
    await set_up(hass, freezer, options=options, minor_version=8, time_zone=time_zone)


def _change(hass: HomeAssistant, **fields: Any) -> dict[str, Any]:
    """The websocket command that replaces the gym bag with indoor shoes for Alma on Monday, but for `fields`."""
    period = {key: fields.pop(key) for key in ("start", "end", "request_key", "child_ids", "entry_id") if key in fields}
    return _changes(hass, [_item(**fields)], **period)


def _item(**fields: Any) -> dict[str, Any]:
    """One change of a command: the gym bag replaced with indoor shoes for gym, but for `fields`."""
    return {
        "kind": "replace",
        "where": {"kind": "subject", "name": "Idræt"},
        "thing": "Indesko",
        "replaces": "Idrætstaske",
        **fields,
    }


def _changes(hass: HomeAssistant, items: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """The websocket command that keeps `items` for Alma on Monday, with a key of its own, but for `fields`."""
    return {
        "type": "aula_connect/pack/change/create",
        "entry_id": _entry_id(hass),
        "child_ids": [CHILD.id],
        "start": "2026-12-28",
        "end": "2026-12-29",
        "changes": items,
        "request_key": f"tap-{next(KEYS)}",
        **fields,
    }


def _standard(hass: HomeAssistant, items: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """The websocket command that applies `items` to Alma's standard, with a key of its own, but for `fields`."""
    return {
        "type": "aula_connect/pack/standard/update",
        "entry_id": _entry_id(hass),
        "child_ids": [CHILD.id],
        "changes": items,
        "request_key": f"tap-{next(KEYS)}",
        **fields,
    }


def _icon(hass: HomeAssistant, thing: str, icon: str | None) -> dict[str, Any]:
    return {"type": "aula_connect/pack/thing/update", "entry_id": _entry_id(hass), "thing": thing, "icon": icon}


def _preview(hass: HomeAssistant, day: str, items: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """The websocket command that previews `items` for Alma on `day`, but for `fields`."""
    return {"type": "aula_connect/pack/preview", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "date": day, "changes": items, **fields}


async def _result(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    result = await client.receive_json()
    assert result["success"], result
    return result["result"]


async def _result_and_days(client: MockHAClientWebSocket, message: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The result of `message`, and the days the subscription sends again for it, whichever comes first."""
    await client.send_json_auto_id(message)
    received = [await client.receive_json(), await client.receive_json()]
    [result] = [found for found in received if found["type"] == "result"]
    [days] = [found["event"] for found in received if found["type"] == "event"]
    assert result["success"], result
    return result["result"], days


async def _refused(client: MockHAClientWebSocket, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    result = await client.receive_json()
    assert not result["success"]
    return result["error"]


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> str:
    return (await _refused(client, message))["code"]


async def _subscribe(client: MockHAClientWebSocket, entry_id: str, start: str, end: str) -> dict[str, Any]:
    await client.send_json_auto_id(
        {"type": "aula_connect/week/subscribe", "entry_id": entry_id, "child_id": CHILD.id, "start": start, "end": end}
    )
    assert (await client.receive_json())["success"]
    return (await client.receive_json())["event"]


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any], context: Context | None = None) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, targeted(hass, service, {"config_entry_id": _entry_id(hass), **data}), blocking=True, context=context, return_response=service != "delete_pack_change"
    )


def _store_key(hass: HomeAssistant) -> str:
    return f"{DOMAIN}.pack.{_entry_id(hass)}"


async def _saved_after_a_while(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]) -> Any:
    """What the entry's store holds once a change waiting to be written would have been, or None where nothing is written."""
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    saved = hass_storage.get(_store_key(hass))
    return None if saved is None else saved["data"]


async def _nothing_sent(client: MockHAClientWebSocket) -> None:
    """Fail where the client was sent anything before the answer to a ping."""
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"


def _key(name: str | None) -> str | None:
    return None if name is None else thing_key(name)


def _made(change: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """The change as it is kept, with the id and the time it was made as given."""
    return {
        "id": change["id"],
        "child_ids": [CHILD.id],
        "start": "2026-12-28",
        "end": "2026-12-29",
        "until": fields.get("end", "2026-12-29"),
        "kind": "replace",
        "where": {"kind": "subject", "name": "Idræt"},
        "thing": "Indesko",
        "thing_key": _key(fields.get("thing", "Indesko")),
        "replaces": "Idrætstaske",
        "replaces_key": _key(fields.get("replaces", "Idrætstaske")),
        "icon": None,
        "author": "Mock User",
        "created": change["created"],
        **fields,
    }


async def test_the_days_bring_what_the_standard_and_its_changes_say_sent_again_as_they_change_without_reading_aula(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-30")
    assert (days["pack"], days["changes"]) == ({"2026-12-28": [BAG], "2026-12-29": []}, [])
    reads = len(aula.reads)

    answer, days = await _result_and_days(client, _change(hass))
    made = answer["changes"][0]
    assert made == _made(made) and datetime.fromisoformat(made["created"]) == at(28, 10)
    assert (days["pack"], days["changes"]) == ({"2026-12-28": [{**SHOES, "change_ids": [made["id"]]}], "2026-12-29": []}, [made])

    pencils = _item(kind="add", where={"kind": "subject", "name": "Dansk"}, thing="Penalhus", replaces=None)
    answer, days = await _result_and_days(client, _standard(hass, [pencils]))
    penalhus: dict[str, Any] = {
        "name": "Penalhus",
        "key": "penalhus",
        "icon": None,
        "subject": "Dansk",
        "subject_key": "dansk",
        "contents": [],
        "changed": False,
        "change_ids": [],
        "packed": False,
    }
    assert answer == {}
    assert days["pack"] == {"2026-12-28": [{**SHOES, "change_ids": [made["id"]]}], "2026-12-29": [penalhus]}

    answer, days = await _result_and_days(client, {"type": "aula_connect/pack/change/delete", "entry_id": _entry_id(hass), "change_id": made["id"]})
    assert answer == {}
    assert (days["pack"], days["changes"]) == ({"2026-12-28": [BAG], "2026-12-29": [penalhus]}, [])
    assert len(aula.reads) == reads


async def test_the_days_name_the_standard_s_things_with_their_icons_in_order_sent_again_as_they_change(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    assert days["things"] == [
        {"name": "Idrætstaske", "key": "idrætstaske", "icon": "mdi:bag-personal", "icon_settable": False},
        {"name": "Håndklæde", "key": "håndklæde", "icon": None, "icon_settable": False},
    ]
    shoes = _item(kind="add", where={"kind": "day"}, thing="Indesko", replaces=None, icon="mdi:shoe-sneaker")
    _, days = await _result_and_days(client, _standard(hass, [shoes]))
    assert days["things"] == [
        {"name": "Idrætstaske", "key": "idrætstaske", "icon": "mdi:bag-personal", "icon_settable": False},
        {"name": "Håndklæde", "key": "håndklæde", "icon": None, "icon_settable": False},
        {"name": "Indesko", "key": "indesko", "icon": "mdi:shoe-sneaker", "icon_settable": False},
    ]
    assert days["pack"]["2026-12-28"][1] == {
        **SHOES,
        "icon": "mdi:shoe-sneaker",
        "subject": None,
        "subject_key": None,
        "changed": False,
    }


async def test_a_change_gives_the_thing_it_brings_its_icon_and_the_days_show_it_with_the_things_typed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    assert days["used"] == []
    answer, days = await _result_and_days(client, _change(hass, icon="mdi:shoe-sneaker"))
    made = answer["changes"][0]
    assert made == _made(made, icon="mdi:shoe-sneaker")
    assert days["pack"]["2026-12-28"] == [{**SHOES, "icon": "mdi:shoe-sneaker", "change_ids": [made["id"]]}]
    assert days["changes"] == [made]
    assert days["used"] == [{"name": "Indesko", "key": "indesko", "icon": "mdi:shoe-sneaker", "icon_settable": True, "last_used": "2026-12-28"}]
    freezer.tick(timedelta(days=1))
    later, days = await _result_and_days(client, _change(hass, start="2026-12-29", end="2026-12-30"))
    assert later["changes"][0]["created"].startswith("2026-12-29")
    assert days["used"] == [{"name": "Indesko", "key": "indesko", "icon": "mdi:shoe-sneaker", "icon_settable": True, "last_used": "2026-12-29"}]


async def test_a_thing_s_icon_is_set_and_taken_away_wherever_it_is_brought(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    made = (await _result_and_days(client, _change(hass, thing="Håndklæde", replaces="Idrætstaske")))[0]["changes"][0]
    answer, days = await _result_and_days(client, _icon(hass, "HÅNDKLÆDE", "mdi:shower"))
    assert answer == {"thing": {"name": "Håndklæde", "icon": "mdi:shower"}}
    assert days["pack"]["2026-12-28"][0]["icon"] == "mdi:shower"
    assert days["changes"][0] == {**made, "icon": "mdi:shower"}
    assert {"name": "Håndklæde", "icon": "mdi:shower"} in (await _saved_after_a_while(hass, freezer, hass_storage))["things"]
    assert await _result(client, _icon(hass, "håndklæde", "mdi:shower")) == answer
    await _nothing_sent(client)

    answer, days = await _result_and_days(client, _icon(hass, "Idrætstaske", None))
    assert answer == {"thing": {"name": "Idrætstaske", "icon": None}}
    assert days["things"][0] == {"name": "Idrætstaske", "key": "idrætstaske", "icon": None, "icon_settable": False}
    for icon, thing, code, key in (("mdi:Shower", "Håndklæde", "invalid_format", "pack_change_icon"), ("mdi:hat", "Hue", "not_found", "thing_not_found")):
        error = await _refused(client, _icon(hass, thing, icon))
        assert (error["code"], error["translation_key"]) == (code, key)


async def test_a_change_until_further_notice_ends_where_a_later_one_of_the_same_part_starts(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    first = (await _result(client, _change(hass, end=None)))["changes"][0]
    later = (await _result(client, _change(hass, end=None, start="2026-12-30", thing="Udesko")))["changes"][0]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-01")
    assert days["changes"] == [{**first, "until": "2026-12-30"}, later]


async def test_pack_change_until_is_the_first_day_it_no_longer_applies(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    monday = (await _result(client, _change(hass)))["changes"][0]
    first = (await _result(client, _change(hass, end=None, thing="Sko")))["changes"][0]
    assert (monday["until"], first["until"]) == ("2026-12-29", None)
    later = (await _result(client, _change(hass, end=None, start="2026-12-30", thing="Udesko")))["changes"][0]
    assert later["until"] is None
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-01")
    assert [(change["thing"], change["end"], change["until"]) for change in days["changes"]] == [
        ("Indesko", "2026-12-29", "2026-12-29"),
        ("Sko", None, "2026-12-30"),
        ("Udesko", None, None),
    ]
    assert all("ends" not in change for change in days["changes"])


async def test_pack_change_keys_match_things(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    answer, days = await _result_and_days(client, _change(hass, thing=" Indesko ", replaces="IDRÆTSTASKE"))
    made = answer["changes"][0]
    assert (made["thing_key"], made["replaces_key"]) == ("indesko", "idrætstaske")
    [shoes] = days["pack"]["2026-12-28"]
    assert (shoes["key"], shoes["subject_key"], shoes["change_ids"]) == ("indesko", "idræt", [made["id"]])
    assert days["things"] == [
        {"name": "Idrætstaske", "key": "idrætstaske", "icon": "mdi:bag-personal", "icon_settable": False},
        {"name": "Håndklæde", "key": "håndklæde", "icon": None, "icon_settable": False},
    ]
    assert [(used["key"], used["icon_settable"]) for used in days["used"]] == [("indesko", True)]
    socks = _item(kind="add", where={"kind": "thing", "name": "indesko"}, thing="Sokker", replaces=None)
    answer, days = await _result_and_days(client, _changes(hass, [socks]))
    added = answer["changes"][0]
    assert (added["thing_key"], added["replaces_key"]) == ("sokker", None)
    assert [(item["key"], item["change_ids"]) for item in days["pack"]["2026-12-28"]] == [("indesko", [made["id"], added["id"]])]
    removed = (await _result(client, _change(hass, kind="remove", thing=None, start="2026-12-29", end="2026-12-30")))["changes"][0]
    assert (removed["thing_key"], removed["replaces_key"]) == (None, "idrætstaske")


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"end": "2026-12-28"}, "invalid_format"),
        ({"where": {"kind": "subject", "name": " "}}, "invalid_format"),
        ({"where": {"kind": "day", "name": "Idræt"}}, "invalid_format"),
        ({"thing": None}, "invalid_format"),
        ({"kind": "remove"}, "invalid_format"),
        ({"kind": "add"}, "invalid_format"),
        ({"kind": "remove", "thing": None, "replaces": None}, "invalid_format"),
        ({"kind": "borrow"}, "invalid_format"),
        ({"child_ids": []}, "invalid_format"),
        ({"request_key": ""}, "invalid_format"),
        ({"request_key": "x" * 65}, "invalid_format"),
        ({"icon": "drama-masks"}, "invalid_format"),
        ({"icon": "mdi:Drama"}, "invalid_format"),
        ({"kind": "remove", "thing": None, "icon": "mdi:drama-masks"}, "invalid_format"),
        ({"child_ids": [99]}, "not_found"),
        ({"entry_id": "gone"}, "not_found"),
    ],
)
async def test_a_change_that_cannot_be_kept_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any], code: str
) -> None:
    await _set_up(hass, aula, freezer)
    assert await _error(client, _change(hass, **fields)) == code
    assert _packing(hass).changes == []


@pytest.mark.parametrize(
    ("fields", "item", "code"),
    [
        ({}, {"where": {"kind": "subject", "name": " "}}, "invalid_format"),
        ({}, {"kind": "add"}, "invalid_format"),
        ({}, {"icon": "mdi:Drama"}, "invalid_format"),
        ({"child_ids": []}, {}, "invalid_format"),
        ({"request_key": "x" * 65}, {}, "invalid_format"),
        ({"child_ids": [99]}, {}, "not_found"),
        ({"entry_id": "gone"}, {}, "not_found"),
    ],
)
async def test_a_change_to_the_standard_that_cannot_be_made_is_refused(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    fields: dict[str, Any],
    item: dict[str, Any],
    code: str,
) -> None:
    await _set_up(hass, aula, freezer)
    standard = _packing(hass).standard
    assert await _error(client, _standard(hass, [_item(**item)], **fields)) == code
    assert _packing(hass).standard == standard


async def test_a_change_without_its_request_key_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    for command in (_change(hass), _standard(hass, [_item()])):
        del command["request_key"]
        assert await _error(client, command) == "invalid_format"


async def test_several_changes_are_kept_together_in_their_order_and_told_once(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    umbrella = _item(kind="add", where={"kind": "day"}, thing="Paraply", replaces=None, icon="mdi:umbrella")
    answer, days = await _result_and_days(client, _changes(hass, [_item(), umbrella]))
    shoes, added = answer["changes"]
    assert shoes == _made(shoes)
    assert added == _made(added, kind="add", where={"kind": "day", "name": None}, thing="Paraply", replaces=None, icon="mdi:umbrella")
    assert shoes["id"] != added["id"]
    assert [change["id"] for change in days["changes"]] == [shoes["id"], added["id"]]
    await _nothing_sent(client)
    saved = (await _saved_after_a_while(hass, freezer, hass_storage))["rules"]
    assert [rule["id"] for rule in saved if rule["start"] is not None] == [shoes["id"], added["id"]]


@pytest.mark.parametrize("items", [[_item(), _item(kind="remove")], [_item(), _item(icon="shoe")], []])
async def test_changes_of_which_one_cannot_be_kept_are_refused_keeping_saving_and_telling_none(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
    items: list[dict[str, Any]],
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    standard = _packing(hass).standard
    saved = hass_storage[_store_key(hass)]
    assert await _error(client, _changes(hass, items)) == "invalid_format"
    assert await _error(client, _standard(hass, items)) == "invalid_format"
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) == saved["data"]
    assert (_packing(hass).changes, _packing(hass).standard) == ([], standard)


async def test_a_change_sent_again_with_its_request_key_answers_as_it_did_keeping_saving_and_telling_nothing_more(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
    hass_admin_user: MockUser,
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    command = _change(hass, request_key="gem-1")
    made = (await _result_and_days(client, command))[0]["changes"][0]
    saved = await _saved_after_a_while(hass, freezer, hass_storage)
    assert [(request["key"], request["result"]) for request in saved["requests"]] == [
        (family_actions.kept_key(hass_admin_user.id, "gem-1"), {"changes": [made]})
    ]
    del hass_storage[_store_key(hass)]

    assert await _result(client, command) == {"changes": [made]}
    standard = _standard(hass, [_item(kind="remove", thing=None)], request_key="gem-2")
    answer, _ = await _result_and_days(client, standard)
    assert answer == {}
    rules = _packing(hass).standard
    assert await _result(client, standard) == {}
    await _nothing_sent(client)
    assert (_packing(hass).changes, _packing(hass).standard) == ([made], rules)
    assert len((await _saved_after_a_while(hass, freezer, hass_storage))["requests"]) == 2


async def test_changes_sent_again_with_null_for_a_field_left_out_at_any_depth_answer_as_they_did(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    first = await _result(client, _change(hass, request_key="gem-1"))
    assert await _result(client, _change(hass, request_key="gem-1", icon=None)) == first
    standard = await _result(client, _standard(hass, [_item()], request_key="gem-2"))
    assert await _result(client, _standard(hass, [_item(icon=None)], request_key="gem-2")) == standard
    assert len(_packing(hass).changes) == 1


async def test_a_request_key_sent_again_with_other_arguments_or_for_another_change_is_a_conflict(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _result(client, _change(hass, request_key="gem-1"))
    for command in (
        _change(hass, request_key="gem-1", thing="Sandaler"),
        _change(hass, request_key="gem-1", end="2026-12-27"),
        _standard(hass, [_item()], request_key="gem-1"),
        {"type": "aula_connect/sick/report", "entry_id": _entry_id(hass), "child_id": CHILD.id, "request_key": "gem-1"},
    ):
        error = await _refused(client, command)
        assert (error["code"], error["translation_key"]) == ("request_conflict", "request_conflict")
    assert len(_packing(hass).changes) == 1


async def test_a_request_key_of_a_change_sent_to_aula_is_a_conflict_or_in_progress_for_a_change_of_what_is_brought(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_admin_user: MockUser
) -> None:
    await _set_up(hass, aula, freezer)
    await _result(client, {"type": "aula_connect/sick/report", "entry_id": _entry_id(hass), "child_id": CHILD.id, "request_key": "sick"})
    error = await _refused(client, _change(hass, request_key="sick"))
    assert (error["code"], error["translation_key"]) == ("request_conflict", "request_conflict")
    unsettled_of(hass).async_begin(family_actions.kept_key(hass_admin_user.id, "busy"))
    error = await _refused(client, _standard(hass, [_item()], request_key="busy"))
    assert (error["code"], error["translation_key"]) == ("in_progress", "in_progress")
    assert _packing(hass).changes == []


async def test_what_became_of_a_change_of_what_is_brought_is_told_by_its_request_key(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, request_key="gem-1")))["changes"]
    await _result(client, _standard(hass, [_item()], request_key="gem-2"))
    none: dict[str, Any] = {"error": None, "unsettled_id": None, "same": None, "change": None}
    told: list[tuple[str, dict[str, Any]]] = [
        ("gem-1", {**none, "status": "done", "result": {"changes": made}}),
        ("gem-2", {**none, "status": "done", "result": {}}),
        ("gem-3", {**none, "status": "not_sent", "result": None}),
    ]
    for key, answer in told:
        assert await _result(client, {"type": "aula_connect/request/get", "request_key": key, "age": 1}) == answer


async def test_a_request_key_is_kept_across_a_reload_and_forgotten_after_a_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    command = _change(hass, request_key="gem-1")
    made = (await _result(client, command))["changes"][0]
    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    assert await _result(client, command) == {"changes": [made]}
    assert _packing(hass).changes == [made]
    freezer.tick(timedelta(hours=25))
    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    again = (await _result(client, command))["changes"][0]
    assert again["id"] != made["id"]


async def test_a_request_key_is_forgotten_after_a_day_while_home_assistant_keeps_running(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    command = _change(hass, request_key="gem-1")
    made = (await _result(client, command))["changes"][0]
    freezer.tick(timedelta(hours=25))
    told = await _result(client, {"type": "aula_connect/request/get", "request_key": "gem-1", "age": 25 * 3600})
    assert (told["status"], told["result"]) == ("forgotten", None)
    freezer.move_to(at(30, 0))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert (await _saved_after_a_while(hass, freezer, hass_storage))["requests"] == []
    again = (await _result(client, command))["changes"][0]
    assert again["id"] != made["id"]
    assert _packing(hass).changes == [made, again]


@pytest.mark.transcript("request_key replayed")
async def test_a_change_sent_again_with_its_request_key_is_answered_with_the_change_it_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    command = _change(hass, request_key="gem-1")
    made = await _result(client, command)
    assert await _result(client, command) == made
    told = await _result(client, {"type": "aula_connect/request/get", "request_key": "gem-1", "age": 1})
    assert (told["status"], told["result"]) == ("done", made)


async def test_the_same_change_with_another_request_key_is_kept_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass)))["changes"][0]
    again = (await _result(client, _change(hass)))["changes"][0]
    assert again["id"] != made["id"]
    assert _packing(hass).changes == [made, again]


async def test_no_answer_or_subscription_carries_the_request_key(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, request_key="gem-1")))["changes"][0]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    monday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-28"})
    for change in (made, days["changes"][0], monday["changes"][0], _packing(hass).changes[0]):
        assert "request" not in change and "request_key" not in change


RIGHTFUL: dict[str, Callable[[HomeAssistant], dict[str, Any]]] = {
    "create": _change,
    "standard": lambda hass: _standard(hass, [_item()]),
    "thing": lambda hass: _icon(hass, "Håndklæde", None),
    "delete": lambda hass: {"type": "aula_connect/pack/change/delete", "entry_id": _entry_id(hass), "change_id": "x"},
    "preview": lambda hass: _preview(hass, "2026-12-28", [_item()]),
}
"""Each command that changes what is brought, or previews it, made for an entry."""


@pytest.mark.parametrize("command", RIGHTFUL)
async def test_what_is_brought_is_changed_only_with_the_right_to_change_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, command: str
) -> None:
    await _set_up(hass, aula, freezer, {**STANDARD, "shared_rights": [right for right in RIGHTS if right != "pack_changes"]})
    error = await _refused(client, RIGHTFUL[command](hass))
    assert (error["code"], error["translation_key"], error["translation_placeholders"]) == ("not_allowed", "right_missing", {"right": "pack_changes"})


async def test_a_change_is_deleted_by_the_action_only_with_the_right_to_change_what_is_packed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await _set_up(hass, aula, freezer, {**STANDARD, "shared_rights": [right for right in RIGHTS if right != "pack_changes"]})
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "delete_pack_change", {"change_id": "x"})
    assert refused.value.translation_key == "right_missing"


async def test_a_change_not_kept_is_deleted_without_error_saving_and_telling_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    entry_id = _entry_id(hass)
    await _subscribe(client, entry_id, "2026-12-28", "2026-12-29")
    made = (await _result_and_days(client, _change(hass)))[0]["changes"][0]
    delete = {"type": "aula_connect/pack/change/delete", "entry_id": entry_id, "change_id": made["id"]}
    await _result_and_days(client, delete)
    assert all(rule["start"] is None for rule in (await _saved_after_a_while(hass, freezer, hass_storage))["rules"])
    del hass_storage[_store_key(hass)]

    for change_id in (made["id"], "never-kept"):
        assert await _result(client, {**delete, "change_id": change_id}) == {}
        assert await _call(hass, "delete_pack_change", {"change_id": change_id}) is None
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) is None
    assert _packing(hass).changes == []


async def test_a_change_made_again_after_a_later_one_decides_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass)))["changes"][0]
    other = (await _result(client, _change(hass, thing="Udesko")))["changes"][0]
    again = (await _result(client, _change(hass)))["changes"][0]
    assert _packing(hass).changes == [made, other, again]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    assert days["pack"]["2026-12-28"] == [{**SHOES, "change_ids": [again["id"]]}]


async def test_the_actions_change_what_is_packed_as_the_user_calling_and_tell_a_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser
) -> None:
    await _set_up(hass, aula, freezer)
    replace_bag = {"kind": "replace", "where": {"kind": "subject", "name": "Idræt"}, "thing": "Indesko", "replaces": "Idrætstaske"}
    change = {"child_ids": [CHILD.id], "start": "2026-12-28", "end": "2026-12-29", "changes": [replace_bag]}
    [made] = (await _call(hass, "add_pack_change", change, Context(user_id=hass_admin_user.id)))["changes"]
    assert made == _made(made)
    water_change = {"kind": "add", "where": {"kind": "subject", "name": "Idræt"}, "thing": "Vand", "icon": "mdi:cup-water"}
    [automated] = (await _call(hass, "add_pack_change", {**change, "changes": [water_change]}))["changes"]
    assert automated == _made(automated, kind="add", thing="Vand", replaces=None, author=None, icon="mdi:cup-water")
    water: dict[str, Any] = {**SHOES, "name": "Vand", "key": "vand", "icon": "mdi:cup-water", "change_ids": [automated["id"]]}

    monday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-28"})
    assert monday == {
        "date": "2026-12-28",
        "pack": [{**SHOES, "change_ids": [made["id"]]}, water],
        "changes": [made, automated],
    }
    await _call(hass, "delete_pack_change", {"change_id": made["id"]})
    tuesday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-29"})
    assert tuesday == {"date": "2026-12-29", "pack": [], "changes": []}
    monday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-28"})
    assert monday["pack"] == [BAG, water]

    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "add_pack_change", {**change, "end": "2026-12-01"})
    assert refused.value.translation_key == "pack_change_period"
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "get_packing", {"child_id": 99, "date": "2026-12-28"})
    assert refused.value.translation_key == "service_device_not_found"


async def test_the_rules_are_kept_across_a_reload_and_forgotten_with_the_entry(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass)))["changes"][0]
    standard = _packing(hass).standard
    entry_id = _entry_id(hass)
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    assert (_packing(hass).changes, _packing(hass).standard) == ([made], standard)
    assert [rule["id"] for rule in hass_storage[_store_key(hass)]["data"]["rules"]] == [*(rule["id"] for rule in standard), made["id"]]

    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.pack.{entry_id}" not in hass_storage


@pytest.mark.parametrize("time_zone", ["Europe/Copenhagen", "America/New_York"])
async def test_a_change_is_forgotten_two_weeks_after_its_last_day_with_the_things_only_it_named(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, time_zone: str
) -> None:
    """Its days are Copenhagen's, whatever Home Assistant's zone."""
    await _set_up(hass, aula, freezer, time_zone=time_zone)
    made = (await _result(client, _change(hass, thing="Sandaler", icon="mdi:shoe-formal")))["changes"][0]
    kept = (await _result(client, _change(hass, end=None, thing="Udesko")))["changes"][0]
    packing = _packing(hass)
    for day, hour, changes in ((11, 0, [made, kept]), (11, 12, [made, kept]), (12, 0, [kept])):
        freezer.move_to(at(day, hour, month=1, year=2027))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert packing.changes == changes
    assert [thing["name"] for thing in packing.things] == ["Idrætstaske", "Håndklæde", "Udesko"]


async def test_a_version_1_store_is_brought_up_to_date_each_change_s_icon_given_its_thing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer, {"shared_rights": RIGHTS})
    entry_id = _entry_id(hass)
    old = {
        "id": "old",
        "children": [CHILD.id],
        "from": "2026-12-01",
        "to": "2026-12-13",
        "kind": "remove",
        "where": {"kind": "day", "name": None},
        "thing": None,
        "replaces": "Madpakke",
        "author": None,
        "created": "2026-11-01T08:00:00+00:00",
    }
    recent = {**old, "id": "recent", "to": "2026-12-14"}
    costume = {**old, "id": "costume", "to": None, "kind": "add", "thing": "Kostume", "replaces": None, "icon": "mdi:drama-masks", "request": "gem-1"}
    drama = {"kind": "subject", "name": "Drama"}
    plain = {**costume, "id": "plain", "where": drama, "thing": "kostume", "icon": None, "created": "2026-11-02T08:00:00+00:00"}
    assert await hass.config_entries.async_unload(entry_id)
    hass_storage[_store_key(hass)] = {"version": 1, "minor_version": 1, "key": _store_key(hass), "data": [old, recent, costume, plain]}
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    shown = {"child_ids": [CHILD.id], "start": "2026-12-01", "where": {"kind": "day", "name": None}, "author": None, "created": "2026-11-01T08:00:00+00:00"}
    added = {"kind": "add", "replaces": None, "replaces_key": None, "icon": "mdi:drama-masks"}
    assert _packing(hass).changes == [
        {**shown, "id": "recent", "end": "2026-12-15", "until": "2026-12-15", "kind": "remove", "thing": None, "thing_key": None, "replaces": "Madpakke", "replaces_key": "madpakke", "icon": None},
        {**shown, **added, "id": "costume", "end": None, "until": None, "thing": "Kostume", "thing_key": "kostume"},
        {**shown, **added, "id": "plain", "end": None, "until": None, "where": drama, "thing": "kostume", "thing_key": "kostume", "created": "2026-11-02T08:00:00+00:00"},
    ]
    await _packing(hass).async_save()
    saved = hass_storage[_store_key(hass)]
    assert (saved["version"], saved["data"]["requests"]) == (2, [])
    assert saved["data"]["rules"][0] == {
        "id": "recent",
        "start": "2026-12-01",
        "end": "2026-12-15",
        "children": [CHILD.id],
        "kind": "remove",
        "where": {"kind": "day", "name": None},
        "thing": None,
        "replaces": "Madpakke",
        "author": None,
        "created": "2026-11-01T08:00:00+00:00",
    }


async def test_an_entry_of_minor_version_8_moves_its_standard_to_its_store_before_its_changes_without_the_things_no_rule_names(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    aula.events[SCHOOL.id] = [event(1, "IDR", at(28, 8), at(28, 9), type="lesson")]
    change = {
        "id": "made",
        "children": [CHILD.id],
        "from": "2026-12-28",
        "to": None,
        "kind": "add",
        "where": {"kind": "thing", "name": "Idrætstaske"},
        "thing": "Sæbe",
        "replaces": None,
        "icon": "mdi:hand-wash",
        "author": None,
        "created": "2026-11-01T08:00:00+00:00",
    }
    towel = {**change, "id": "towel", "thing": "håndklæde", "icon": "mdi:shower"}
    unused: dict[str, Any] = {"name": "Regntøj", "icon": "mdi:umbrella", "text": "", "contents": []}
    options: dict[str, Any] = {
        "person": "person.pat",
        "owner_rights": [*RIGHTS, "tools"],
        "shared_rights": ["contacts", "tools"],
        "things": [*THINGS, unused],
        "packing": PACKING,
        "report_new": True,
    }
    hass_storage["aula_connect.pack.migrated"] = {"version": 1, "minor_version": 1, "key": "aula_connect.pack.migrated", "data": [change, towel]}
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(at(28, 10))
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id="migrated", unique_id="account", title="Aula", data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=8
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, dict(entry.options)) == (10, {"person": "person.pat", "owner_rights": RIGHTS, "shared_rights": ["contacts"], "report_new": True})
    packing = _packing(hass)
    assert packing.things == [{"name": "Idrætstaske", "icon": "mdi:bag-personal"}, {"name": "Håndklæde", "icon": "mdi:shower"}, {"name": "Sæbe", "icon": "mdi:hand-wash"}]
    assert [(rule["where"], rule["things"], rule["reach"]) for rule in packing.standard] == [
        ({"kind": "thing", "name": "Idrætstaske"}, ["Håndklæde"], "all"),
        ({"kind": "subject", "name": "Idræt"}, ["Idrætstaske"], "all"),
    ]
    assert [change["id"] for change in packing.changes] == ["made", "towel"]
    [bag] = packing.days(CHILD.id, at(28, 0).date(), at(29, 0).date(), [{"start": at(28, 8).isoformat(), "title": "IDR", "status": None}])["pack"]["2026-12-28"]
    assert bag["contents"] == [{"name": "Håndklæde", "icon": "mdi:shower"}, {"name": "Sæbe", "icon": "mdi:hand-wash"}]


async def test_the_standard_is_moved_from_the_options_once_however_often_the_migration_runs(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    await async_move_standard(hass, "twice", THINGS, PACKING)
    moved = hass_storage["aula_connect.pack.twice"]["data"]
    await async_move_standard(hass, "twice", THINGS, PACKING)
    assert hass_storage["aula_connect.pack.twice"]["data"] == moved
    assert len(moved["rules"]) == 2


async def test_a_store_of_an_older_minor_version_of_version_2_is_read_as_it_is(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer, {"shared_rights": RIGHTS})
    entry_id = _entry_id(hass)
    rule = {"id": "bag", "start": None, "end": None, "where": {"kind": "subject", "name": "Idræt"}, "things": ["Idrætstaske"], "reach": "all", "children": []}
    data = {"rules": [rule], "things": [{"name": "Idrætstaske", "icon": "mdi:bag-personal"}], "requests": []}
    assert await hass.config_entries.async_unload(entry_id)
    hass_storage[_store_key(hass)] = {"version": 2, "minor_version": 0, "key": _store_key(hass), "data": data}
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    assert _packing(hass).standard == [{"id": "bag", "where": {"kind": "subject", "name": "Idræt"}, "things": ["Idrætstaske"], "reach": "all", "children": []}]
    assert _packing(hass).things == data["things"]


async def test_an_entry_of_minor_version_8_without_a_standard_or_changes_keeps_none(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer, {"shared_rights": [*RIGHTS, "tools"]})
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert dict(entry.options) == {"shared_rights": RIGHTS}
    assert hass_storage[_store_key(hass)]["data"] == {"rules": [], "things": [], "requests": []}
    assert (_packing(hass).standard, _packing(hass).things, _packing(hass).changes) == ([], [], [])


async def test_the_options_no_longer_offer_the_things_to_bring(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await _set_up(hass, aula, freezer)
    options: Any = hass.config_entries.options
    form = await options.async_init(_entry_id(hass))
    assert (form["step_id"], [str(key) for key in form["data_schema"].schema]) == ("init", ["person"])


async def test_the_standard_is_changed_for_each_child_chosen_rule_by_rule_leaving_the_changes_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    later = (await _result(client, _change(hass, end=None, start="2026-12-29", kind="add", replaces=None, thing="Vand")))["changes"][0]
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-31")
    towel = _item(kind="replace", where={"kind": "thing", "name": "idrætstaske"}, thing="Badehåndklæde", replaces="Håndklæde", icon="mdi:shower")
    water = _item(kind="remove", thing=None, replaces="Vand")
    answer, days = await _result_and_days(client, _standard(hass, [towel, water]))
    assert answer == {}
    [bag] = days["pack"]["2026-12-28"]
    assert bag["contents"] == [{"name": "Badehåndklæde", "icon": "mdi:shower"}]
    assert days["changes"] == [later]
    assert [(rule["where"]["name"], rule["things"], rule["reach"], rule["children"]) for rule in _packing(hass).standard] == [
        ("Idrætstaske", ["Håndklæde"], "except", [CHILD.id]),
        ("Idræt", ["Idrætstaske"], "all", []),
        ("idrætstaske", ["Badehåndklæde"], "only", [CHILD.id]),
    ]


async def test_an_open_ended_change_still_wins_over_the_standard_changed_after_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    _, days = await _result_and_days(client, _change(hass, end=None, kind="remove", thing=None))
    assert days["pack"]["2026-12-28"] == []
    _, days = await _result_and_days(client, _standard(hass, [_item(kind="add", replaces=None, thing="Vand")]))
    assert [item["name"] for item in days["pack"]["2026-12-28"]] == ["Vand"]
    assert [rule["things"] for rule in _packing(hass).standard if rule["where"]["kind"] == "subject"] == [["Idrætstaske"], ["Idrætstaske", "Vand"]]


async def test_a_preview_shows_a_thing_added_with_what_it_holds_and_the_changes_to_it_keeping_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-30")
    saved = hass_storage[_store_key(hass)]["data"]
    bag = _item(kind="add", where={"kind": "day"}, thing="Idrætstaske", replaces=None)
    soap = _item(kind="add", where={"kind": "thing", "name": "Idrætstaske"}, thing="Sæbe", replaces=None, icon="mdi:hand-wash")
    answer = await _result(client, _preview(hass, "2026-12-29", [bag, soap]))
    contents = [{"name": "Håndklæde", "icon": None}, {"name": "Sæbe", "icon": "mdi:hand-wash"}]
    assert answer == {"children": [{"child_id": CHILD.id, "pack": [{**BAG, "subject": None, "subject_key": None, "contents": contents, "changed": True}], "idle": []}]}
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) == saved
    assert (_packing(hass).changes, [thing["name"] for thing in _packing(hass).things]) == ([], ["Idrætstaske", "Håndklæde"])


async def test_a_preview_of_the_standard_applies_the_changes_to_it_for_each_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    await _result(client, _change(hass, end=None, start="2026-12-29", kind="add", where={"kind": "day"}, replaces=None, thing="Vand"))
    lunch = _item(kind="add", where={"kind": "day"}, thing="Madpakke", replaces=None)
    water = _item(kind="remove", where={"kind": "day"}, thing=None, replaces="Vand")
    answer = await _result(client, _preview(hass, "2026-12-29", [lunch, water], standard=True))
    names = [item["name"] for item in answer["children"][0]["pack"]]
    assert (names, answer["children"][0]["idle"]) == (["Madpakke", "Vand"], [1])
    dated = await _result(client, _preview(hass, "2026-12-29", [lunch, water]))
    assert [item["name"] for item in dated["children"][0]["pack"]] == ["Madpakke"]
    standard = _packing(hass).standard
    assert (await _result(client, _preview(hass, "2026-12-29", [], standard=True)))["children"][0]["idle"] == []
    assert _packing(hass).standard == standard


async def test_a_preview_of_a_day_aula_cannot_be_read_for_says_so(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    with patch.object(aula, "get_calendar_events", side_effect=ConnectionError("down")):
        await client.send_json_auto_id(_preview(hass, "2027-03-02", []))
        error = (await client.receive_json())["error"]
    assert (error["code"], error["translation_key"]) == ("home_assistant_error", "cannot_connect")


async def test_a_preview_without_changes_shows_the_day_as_it_is(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    assert await _result(client, _preview(hass, "2026-12-28", [])) == {"children": [{"child_id": CHILD.id, "pack": [BAG], "idle": []}]}


async def test_a_preview_tells_the_changes_that_change_nothing_for_a_child(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    umbrella = _item(kind="remove", where={"kind": "day"}, thing=None, replaces="Paraply")
    answer = await _result(client, _preview(hass, "2026-12-28", [_item(), umbrella]))
    assert answer == {"children": [{"child_id": CHILD.id, "pack": [SHOES], "idle": [1]}]}


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"changes": [{"kind": "remove", "where": {"kind": "day"}, "thing": None, "replaces": None}]}, "invalid_format"),
        ({"changes": [_item()] * 51}, "invalid_format"),
        ({"child_ids": []}, "invalid_format"),
        ({"standard": "yes"}, "invalid_format"),
        ({"child_ids": [99]}, "not_found"),
        ({"entry_id": "gone"}, "not_found"),
    ],
)
async def test_a_preview_that_cannot_be_made_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any], code: str
) -> None:
    await _set_up(hass, aula, freezer)
    assert await _error(client, _preview(hass, "2026-12-28", [_item()], **fields)) == code
