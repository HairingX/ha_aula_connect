"""Tests of what a child brings each day: the standard with its changes, sent with the child's days,
changed through the websocket API and by the actions, and kept by the entry."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import CHILD, SCHOOL, FakeAula
from .test_calendars import at, event, set_up

THINGS: list[dict[str, Any]] = [
    {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "all", "children": []}]},
    {"name": "Håndklæde", "contents": []},
]
PACKING: list[dict[str, Any]] = [{"subject": "Idræt", "items": ["Idrætstaske"], "for": "all", "children": []}]
STANDARD: dict[str, Any] = {"shared_rights": RIGHTS, "things": THINGS, "packing": PACKING}

BAG: dict[str, Any] = {
    "name": "Idrætstaske",
    "icon": "mdi:bag-personal",
    "text": "Pakkes aftenen før.",
    "subject": "IDR",
    "contents": [{"name": "Håndklæde", "icon": None}],
    "changed": False,
    "packed": False,
}
SHOES: dict[str, Any] = {"name": "Indesko", "icon": None, "text": None, "subject": "IDR", "contents": [], "changed": True, "packed": False}


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client of the admin user, Mock User."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _set_up(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, options: dict[str, Any] = STANDARD) -> None:
    """Set up the made-up account with gym on Monday and Danish on Tuesday."""
    aula.events[SCHOOL.id] = [
        event(1, "IDR", at(28, 8), at(28, 9), type="lesson"),
        event(2, "Dansk", at(29, 8), at(29, 9), type="lesson"),
    ]
    await set_up(hass, freezer, options=options, minor_version=7)


def _change(hass: HomeAssistant, **fields: Any) -> dict[str, Any]:
    """The websocket command that replaces the gym bag with indoor shoes for Alma on Monday, but for `fields`."""
    period = {key: fields.pop(key) for key in ("from", "to", "request", "child_ids", "entry_id") if key in fields}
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
    """The websocket command that keeps `items` for Alma on Monday, but for `fields`."""
    return {
        "type": "aula_connect/pack/changes/add",
        "entry_id": _entry_id(hass),
        "child_ids": [CHILD.id],
        "from": "2026-12-28",
        "to": "2026-12-28",
        "changes": items,
        **fields,
    }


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


async def _error(client: MockHAClientWebSocket, message: dict[str, Any]) -> str:
    await client.send_json_auto_id(message)
    result = await client.receive_json()
    assert not result["success"]
    return result["error"]["code"]


async def _subscribe(client: MockHAClientWebSocket, entry_id: str, start: str, end: str) -> dict[str, Any]:
    await client.send_json_auto_id(
        {"type": "aula_connect/week/subscribe", "entry_id": entry_id, "child_id": CHILD.id, "start": start, "end": end}
    )
    assert (await client.receive_json())["success"]
    return (await client.receive_json())["event"]


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any], context: Context | None = None) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, {"config_entry_id": _entry_id(hass), **data}, blocking=True, context=context, return_response=service != "delete_pack_change"
    )


async def _saved_after_a_while(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]) -> Any:
    """What the entry's store holds once a change waiting to be written would have been, or None where nothing is written."""
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    saved = hass_storage.get(f"{DOMAIN}.pack.{_entry_id(hass)}")
    return None if saved is None else saved["data"]


async def _nothing_sent(client: MockHAClientWebSocket) -> None:
    """Fail where the client was sent anything before the answer to a ping."""
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"


def _made(change: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """The change as it is kept, with the id and the time it was made as given."""
    return {
        "id": change["id"],
        "child_ids": [CHILD.id],
        "start": "2026-12-28",
        "end": "2026-12-29",
        "ends": None,
        "kind": "replace",
        "where": {"kind": "subject", "name": "Idræt"},
        "thing": "Indesko",
        "replaces": "Idrætstaske",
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
    assert (days["pack"], days["changes"]) == ({"2026-12-28": [SHOES], "2026-12-29": []}, [{**made, "ends": "2026-12-29"}])

    options: Any = hass.config_entries.options
    menu = await options.async_init(_entry_id(hass))
    form = await options.async_configure(menu["flow_id"], {"next_step_id": "packing"})
    form = await options.async_configure(form["flow_id"], {"things": THINGS})
    rules = [{"subject": "Dansk", "items": ["Penalhus"]}]
    await options.async_configure(form["flow_id"], {"packing": [*PACKING, *rules]})
    days = (await client.receive_json())["event"]
    pencils: dict[str, Any] = {"name": "Penalhus", "icon": None, "text": None, "subject": "Dansk", "contents": [], "changed": False, "packed": False}
    assert days["pack"] == {"2026-12-28": [SHOES], "2026-12-29": [pencils]}

    answer, days = await _result_and_days(client, {"type": "aula_connect/pack/change/delete", "entry_id": _entry_id(hass), "change_id": made["id"]})
    assert answer == {}
    assert (days["pack"], days["changes"]) == ({"2026-12-28": [BAG], "2026-12-29": [pencils]}, [])
    assert len(aula.reads) == reads


async def test_the_days_name_the_standard_s_things_with_their_icons_in_order_sent_again_as_they_change(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    assert days["things"] == [{"name": "Idrætstaske", "icon": "mdi:bag-personal"}, {"name": "Håndklæde", "icon": None}]

    options: Any = hass.config_entries.options
    menu = await options.async_init(_entry_id(hass))
    form = await options.async_configure(menu["flow_id"], {"next_step_id": "packing"})
    form = await options.async_configure(form["flow_id"], {"things": [*THINGS, {"name": "Indesko", "icon": "mdi:shoe-sneaker"}]})
    await options.async_configure(form["flow_id"], {"packing": PACKING})
    days = (await client.receive_json())["event"]
    assert [thing["name"] for thing in days["things"]] == ["Idrætstaske", "Håndklæde", "Indesko"]
    assert days["things"][2]["icon"] == "mdi:shoe-sneaker"


async def test_a_change_keeps_the_icon_it_is_made_with_and_the_days_show_it_with_the_things_typed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    assert days["used"] == []
    answer, days = await _result_and_days(client, _change(hass, icon="mdi:shoe-sneaker"))
    made = answer["changes"][0]
    assert made == _made(made, icon="mdi:shoe-sneaker")
    assert days["pack"]["2026-12-28"] == [{**SHOES, "icon": "mdi:shoe-sneaker"}]
    assert days["changes"] == [{**made, "ends": "2026-12-29"}]
    assert days["used"] == [{"name": "Indesko", "icon": "mdi:shoe-sneaker", "last_used": made["created"]}]


async def test_a_change_s_icon_is_set_and_taken_away_with_the_right_to_change_what_is_packed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    entry_id = _entry_id(hass)
    await _subscribe(client, entry_id, "2026-12-28", "2026-12-29")
    made = (await _result_and_days(client, _change(hass)))[0]["changes"][0]
    icon = {"type": "aula_connect/pack/change/icon", "entry_id": entry_id, "change_id": made["id"], "icon": "mdi:shoe-sneaker"}
    answer, days = await _result_and_days(client, icon)
    assert answer == {"change": _made(made, icon="mdi:shoe-sneaker")}
    assert days["pack"]["2026-12-28"][0]["icon"] == "mdi:shoe-sneaker"
    assert (await _saved_after_a_while(hass, freezer, hass_storage))[0]["icon"] == "mdi:shoe-sneaker"
    assert await _result(client, icon) == answer
    await _nothing_sent(client)

    answer, days = await _result_and_days(client, {**icon, "icon": None})
    assert answer == {"change": _made(made)}
    assert days["pack"]["2026-12-28"][0]["icon"] is None
    assert await _error(client, {**icon, "icon": "shoe"}) == "invalid_format"
    assert await _error(client, {**icon, "change_id": "never-kept"}) == "not_found"
    removal = (await _result_and_days(client, _change(hass, kind="remove", thing=None)))[0]["changes"][0]
    assert await _error(client, {**icon, "change_id": removal["id"]}) == "invalid_format"


async def test_a_change_s_icon_is_set_only_with_the_right_to_change_what_is_packed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer, {**STANDARD, "shared_rights": [right for right in RIGHTS if right != "pack_changes"]})
    icon = {"type": "aula_connect/pack/change/icon", "entry_id": _entry_id(hass), "change_id": "x", "icon": "mdi:shoe-sneaker"}
    assert await _error(client, icon) == "not_allowed"


async def test_a_change_until_further_notice_ends_where_a_later_one_of_the_same_part_starts(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    first = (await _result(client, _change(hass, to=None)))["changes"][0]
    later = (await _result(client, _change(hass, to=None, **{"from": "2026-12-30"}, thing="Udesko")))["changes"][0]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2027-01-01")
    assert days["changes"] == [{**first, "ends": "2026-12-30"}, {**later, "ends": None}]


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"to": "2026-12-27"}, "invalid_format"),
        ({"where": {"kind": "subject", "name": " "}}, "invalid_format"),
        ({"where": {"kind": "day", "name": "Idræt"}}, "invalid_format"),
        ({"thing": None}, "invalid_format"),
        ({"kind": "remove"}, "invalid_format"),
        ({"kind": "add"}, "invalid_format"),
        ({"kind": "remove", "thing": None, "replaces": None}, "invalid_format"),
        ({"kind": "borrow"}, "invalid_format"),
        ({"child_ids": []}, "invalid_format"),
        ({"request": ""}, "invalid_format"),
        ({"request": "x" * 65}, "invalid_format"),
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
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == []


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
    assert [change["id"] for change in await _saved_after_a_while(hass, freezer, hass_storage)] == [shoes["id"], added["id"]]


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
    assert await _error(client, _changes(hass, items)) == "invalid_format"
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) is None
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == []


async def test_changes_sent_again_with_their_request_answer_all_those_kept_keeping_nothing_more(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    items = [_item(), _item(kind="remove", where={"kind": "day"}, thing=None, replaces="Penalhus")]
    made = (await _result(client, _changes(hass, items, request="gem-1")))["changes"]
    assert len(made) == 2
    assert await _result(client, _changes(hass, items[:1], request="gem-1")) == {"changes": made}
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == made


async def test_a_change_is_made_and_deleted_only_with_the_right_to_change_what_is_packed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer, {**STANDARD, "shared_rights": [right for right in RIGHTS if right != "pack_changes"]})
    assert await _error(client, _change(hass)) == "not_allowed"
    delete = {"type": "aula_connect/pack/change/delete", "entry_id": _entry_id(hass), "change_id": "x"}
    assert await _error(client, delete) == "not_allowed"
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
    assert await _saved_after_a_while(hass, freezer, hass_storage) == []
    del hass_storage[f"{DOMAIN}.pack.{entry_id}"]

    for change_id in (made["id"], "never-kept"):
        assert await _result(client, {**delete, "change_id": change_id}) == {}
        assert await _call(hass, "delete_pack_change", {"change_id": change_id}) is None
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) is None
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == []


@pytest.mark.parametrize(
    "before",
    [
        [],
        [{"from": "2027-01-04", "to": None, "thing": "Udesko", "request": "before"}],
        [{"from": "2027-01-04", "to": None, "where": {"kind": "day"}, "kind": "add", "thing": "Paraply", "replaces": None}],
    ],
)
async def test_a_change_sent_again_with_its_request_answers_the_one_kept_keeping_saving_and_telling_nothing_more(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_storage: dict[str, Any],
    before: list[dict[str, Any]],
) -> None:
    await _set_up(hass, aula, freezer)
    earlier = [(await _result(client, _change(hass, **fields)))["changes"][0] for fields in before]
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    made = (await _result_and_days(client, _change(hass, request="gem-1")))[0]["changes"][0]
    assert made == _made(made)
    stored = [(change["id"], fields.get("request")) for change, fields in zip(earlier, before, strict=True)]
    saved = await _saved_after_a_while(hass, freezer, hass_storage)
    assert [(change["id"], change.get("request")) for change in saved] == [*stored, (made["id"], "gem-1")]
    del hass_storage[f"{DOMAIN}.pack.{_entry_id(hass)}"]

    assert await _result(client, _change(hass, request="gem-1")) == {"changes": [made]}
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) is None
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [*earlier, made]


async def test_a_valid_change_sent_again_with_its_request_after_others_were_made_answers_the_one_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, request="gem-1")))["changes"][0]
    other = (await _result(client, _change(hass, thing="Udesko", request="gem-2")))["changes"][0]
    assert await _result(client, _change(hass, thing="Sandaler", request="gem-1")) == {"changes": [made]}
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [made, other]


async def test_no_answer_or_subscription_carries_the_request(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, request="gem-1")))["changes"][0]
    again = (await _result(client, _change(hass, request="gem-1")))["changes"][0]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    monday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-28"})
    kept = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes
    for change in (made, again, days["changes"][0], monday["changes"][0], kept[0]):
        assert "request" not in change


@pytest.mark.parametrize(("fields", "code"), [({"to": "2026-12-27"}, "invalid_format"), ({"child_ids": [99]}, "not_found")])
async def test_a_change_sent_again_with_its_request_is_refused_where_it_cannot_be_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any], code: str
) -> None:
    await _set_up(hass, aula, freezer)
    await _result(client, _change(hass, request="gem-1"))
    assert await _error(client, _change(hass, request="gem-1", **fields)) == code


async def test_a_request_is_kept_across_a_reload(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, request="gem-1")))["changes"][0]
    assert await hass.config_entries.async_reload(_entry_id(hass))
    await hass.async_block_till_done()
    assert await _result(client, _change(hass, request="gem-1")) == {"changes": [made]}
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [made]


@pytest.mark.parametrize(("first", "second"), [("gem-1", "gem-2"), ("gem-1", None), (None, "gem-1"), (None, None)])
async def test_the_same_change_with_another_request_or_none_is_kept_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, first: str | None, second: str | None
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, **({} if first is None else {"request": first}))))["changes"][0]
    again = (await _result(client, _change(hass, **({} if second is None else {"request": second}))))["changes"][0]
    assert again["id"] != made["id"]
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [made, again]


async def test_a_change_made_again_with_a_new_request_after_a_later_one_decides_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass, request="gem-1")))["changes"][0]
    other = (await _result(client, _change(hass, thing="Udesko", request="gem-2")))["changes"][0]
    again = (await _result(client, _change(hass, request="gem-3")))["changes"][0]
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [made, other, again]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    assert days["pack"]["2026-12-28"] == [SHOES]


async def test_the_actions_change_what_is_packed_as_the_user_calling_and_tell_a_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser
) -> None:
    await _set_up(hass, aula, freezer)
    change = {
        "child_ids": [CHILD.id],
        "from": "2026-12-28",
        "to": "2026-12-28",
        "kind": "replace",
        "where": {"kind": "subject", "name": "Idræt"},
        "thing": "Indesko",
        "replaces": "Idrætstaske",
    }
    made = (await _call(hass, "add_pack_change", change, Context(user_id=hass_admin_user.id)))["change"]
    assert made == _made(made)
    automated = (await _call(hass, "add_pack_change", {**change, "kind": "add", "replaces": None, "thing": "Vand", "icon": "mdi:cup-water"}))["change"]
    assert automated == _made(automated, kind="add", thing="Vand", replaces=None, author=None, icon="mdi:cup-water")
    water: dict[str, Any] = {"name": "Vand", "icon": "mdi:cup-water", "text": None, "subject": "IDR", "contents": [], "changed": True, "packed": False}

    monday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-28"})
    assert monday == {
        "date": "2026-12-28",
        "pack": [SHOES, water],
        "changes": [{**made, "ends": "2026-12-29"}, {**automated, "ends": "2026-12-29"}],
    }
    await _call(hass, "delete_pack_change", {"change_id": made["id"]})
    tuesday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-29"})
    assert tuesday == {"date": "2026-12-29", "pack": [], "changes": []}
    monday = await _call(hass, "get_packing", {"child_id": CHILD.id, "date": "2026-12-28"})
    assert monday["pack"] == [BAG, water]

    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "add_pack_change", {**change, "to": "2026-12-01"})
    assert refused.value.translation_key == "pack_change_period"
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "get_packing", {"child_id": 99, "date": "2026-12-28"})
    assert refused.value.translation_key == "child_not_found"


async def test_the_changes_are_kept_across_a_reload_and_forgotten_with_the_entry(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass)))["changes"][0]
    entry_id = _entry_id(hass)
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [made]
    assert [change["id"] for change in hass_storage[f"{DOMAIN}.pack.{entry_id}"]["data"]] == [made["id"]]

    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.pack.{entry_id}" not in hass_storage


async def test_a_change_is_forgotten_two_weeks_after_its_last_day(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    made = (await _result(client, _change(hass)))["changes"][0]
    kept = (await _result(client, _change(hass, to=None, thing="Udesko")))["changes"][0]
    packing = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing
    for day, changes in ((11, [made, kept]), (12, [kept])):
        freezer.move_to(at(day, 0, month=1, year=2027))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert packing.changes == changes


async def test_a_change_ended_long_ago_is_left_out_when_the_entry_loads(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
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
    assert await hass.config_entries.async_unload(entry_id)
    hass_storage[f"{DOMAIN}.pack.{entry_id}"] = {"version": 1, "minor_version": 1, "key": f"{DOMAIN}.pack.{entry_id}", "data": [old, recent]}
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == [
        {
            "id": "recent",
            "child_ids": [CHILD.id],
            "start": "2026-12-01",
            "end": "2026-12-15",
            "ends": None,
            "kind": "remove",
            "where": {"kind": "day", "name": None},
            "thing": None,
            "replaces": "Madpakke",
            "icon": None,
            "author": None,
            "created": "2026-11-01T08:00:00+00:00",
        }
    ]


async def test_a_thing_renamed_is_sent_again_with_the_changes_naming_it_still_applying(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer)
    soap = (await _result(client, _change(hass, to=None, kind="add", where={"kind": "thing", "name": "Idrætstaske"}, thing="Sæbe", replaces=None)))["changes"][0]
    days = await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-29")
    soaped = [{"name": "Håndklæde", "icon": None}, {"name": "Sæbe", "icon": None}]
    assert days["pack"] == {"2026-12-28": [{**BAG, "contents": soaped, "changed": True}]}

    options: Any = hass.config_entries.options
    menu = await options.async_init(_entry_id(hass))
    form = await options.async_configure(menu["flow_id"], {"next_step_id": "packing"})
    form = await options.async_configure(form["flow_id"], {"things": [{**THINGS[0], "name": "Sportstaske"}, THINGS[1]]})
    await options.async_configure(form["flow_id"], {"packing": PACKING})
    await hass.async_block_till_done()
    sent = [(await client.receive_json())["event"]]
    while sent[-1]["pack"]["2026-12-28"][0]["name"] != "Sportstaske" or sent[-1]["changes"][0]["where"]["name"] != "Sportstaske":
        sent.append((await client.receive_json())["event"])
    assert sent[-1]["pack"] == {"2026-12-28": [{**BAG, "name": "Sportstaske", "contents": soaped, "changed": True}]}
    assert sent[-1]["changes"] == [{**soap, "where": {"kind": "thing", "name": "Sportstaske"}, "ends": None}]


def _preview(hass: HomeAssistant, day: str, items: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """The websocket command that previews `items` for Alma on `day`, but for `fields`."""
    return {"type": "aula_connect/pack/preview", "entry_id": _entry_id(hass), "child_ids": [CHILD.id], "date": day, "changes": items, **fields}


async def test_a_preview_shows_a_thing_added_with_what_it_holds_and_the_changes_to_it_keeping_nothing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_storage: dict[str, Any]
) -> None:
    await _set_up(hass, aula, freezer)
    await _subscribe(client, _entry_id(hass), "2026-12-28", "2026-12-30")
    bag = _item(kind="add", where={"kind": "day"}, thing="Idrætstaske", replaces=None)
    soap = _item(kind="add", where={"kind": "thing", "name": "Idrætstaske"}, thing="Sæbe", replaces=None, icon="mdi:hand-wash")
    answer = await _result(client, _preview(hass, "2026-12-29", [bag, soap]))
    contents = [{"name": "Håndklæde", "icon": None}, {"name": "Sæbe", "icon": "mdi:hand-wash"}]
    assert answer == {"children": [{"child_id": CHILD.id, "pack": [{**BAG, "subject": None, "contents": contents, "changed": True}], "idle": []}]}
    await _nothing_sent(client)
    assert await _saved_after_a_while(hass, freezer, hass_storage) is None
    assert hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing.changes == []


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
        ({"child_ids": [99]}, "not_found"),
        ({"entry_id": "gone"}, "not_found"),
    ],
)
async def test_a_preview_that_cannot_be_made_is_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, fields: dict[str, Any], code: str
) -> None:
    await _set_up(hass, aula, freezer)
    assert await _error(client, _preview(hass, "2026-12-28", [_item()], **fields)) == code


async def test_a_preview_is_made_only_with_the_right_to_change_what_is_packed(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await _set_up(hass, aula, freezer, {**STANDARD, "shared_rights": [right for right in RIGHTS if right != "pack_changes"]})
    assert await _error(client, _preview(hass, "2026-12-28", [_item()])) == "not_allowed"
