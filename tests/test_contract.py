"""Tests that the integration keeps the public API its contract, `api/aula_connect.api.json`, states:
the commands and actions it registers, what they take, answer and refuse with, the entities, the
translations of the errors, the generated reference, and the compatibility of each revision."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any, cast

import probatio
import pytest
import yaml
from aula_connect.api.aula_proxy_client import (
    MESSAGE_MAX_LENGTH,
    PICKUP_NAME_MAX_LENGTH,
    PICKUP_NAME_MIN_LENGTH,
    PLAN_COMMENT_MAX_LENGTH,
    VACATION_COMMENT_MAX_LENGTH,
)
from aula_connect.api.models.aula_notification_models import AulaPostSharedWithMeNotification
from aula_connect.api.models.module import EVENT_ANSWERS, PARTICIPANTS_MAX, AulaPosts, AulaRepeatPattern, AulaUnknown
from freezegun.api import FrozenDateTimeFactory
from homeassistant.auth.models import User
from homeassistant.components.event import ATTR_EVENT_TYPE, ATTR_EVENT_TYPES
from homeassistant.components.websocket_api.const import DOMAIN as WEBSOCKET_API
from homeassistant.const import ATTR_FRIENDLY_NAME, EVENT_STATE_CHANGED
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers.json import json_dumps
from homeassistant.loader import async_get_integration
from jsonschema import Draft202012Validator
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.aula_connect import const, enums, family_actions, websocket_api
from custom_components.aula_connect.aula_data import AulaRuntimeData
from custom_components.aula_connect.child_day import PHASE, YEARS_AHEAD
from custom_components.aula_connect.clash import KINDS
from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.family_actions import MAX_HOURS_DAYS
from custom_components.aula_connect.notifications import EVENT_TYPES, Kind
from custom_components.aula_connect.packing import CHANGE_KINDS, MAX_PACK_CHANGES, WHERE_KINDS
from custom_components.aula_connect.presence_plans import PLAN_DAYS, PLAN_SCOPES, PLAN_TYPES
from custom_components.aula_connect.unsettled import OUTCOMES_KEPT
from scripts import api_doc

from . import contract
from .contract import CONTRACT, PENDING
from .fake_aula import CHILD, FakeAula
from .test_calendars import set_up
from .test_family_entities import note, photo_and_event
from .test_read_actions import JULEKLIP
from .test_readme import README, ROW, created_entities

COMMANDS: dict[str, Any] = CONTRACT["commands"]
ACTIONS: dict[str, Any] = CONTRACT["actions"]
SERVICES = yaml.safe_load((contract.ROOT / "custom_components" / DOMAIN / "services.yaml").read_text("utf-8"))


def _handlers(hass: HomeAssistant) -> dict[str, tuple[Any, Any]]:
    handlers = cast(dict[str, tuple[Any, Any]], hass.data[WEBSOCKET_API])
    return {name: handler for name, handler in handlers.items() if name.startswith(contract.PREFIX)}


def _schemas() -> list[tuple[str, Any]]:
    """Every schema the contract holds, by where it is."""
    found: list[tuple[str, Any]] = [(f"$defs/{name}", schema) for name, schema in CONTRACT["$defs"].items()]
    for name, spec in COMMANDS.items():
        found += [(f"{name} {part}", spec[part]) for part in ("request", "result", "event") if spec[part] is not None]
    for name, spec in ACTIONS.items():
        found += [(f"{name} {part}", spec[part]) for part in ("fields", "result") if spec[part] is not None]
    return [*found, ("event data", CONTRACT["entities"]["event"]["data"])]


def test_the_contract_is_json_schema_whose_every_reference_resolves() -> None:
    Draft202012Validator.check_schema(CONTRACT)
    for _, schema in _schemas():
        Draft202012Validator.check_schema(schema)
    references = {reference for _, schema in _schemas() for reference in contract.every_reference(schema)}
    assert [reference for reference in references if not contract.resolves(reference)] == []
    assert not contract.resolves("#/$defs/nothing")


def test_every_object_of_the_contract_refuses_what_it_does_not_name() -> None:
    def open_objects(node: Any, where: str) -> list[str]:
        if isinstance(node, list):
            return [found for item in cast(list[Any], node) for found in open_objects(item, where)]
        if not isinstance(node, dict):
            return []
        schema = cast(dict[str, Any], node)
        here = [where] if "properties" in schema and schema.get("additionalProperties") is not False else []
        return here + [found for value in schema.values() for found in open_objects(value, where)]

    assert [found for where, schema in _schemas() for found in open_objects(schema, where)] == []


def test_every_command_says_what_it_is_and_what_it_refuses_with() -> None:
    rights = set(CONTRACT["$defs"]["right"]["enum"])
    codes = {"not_found", "invalid_format", "not_allowed", "not_supported", "service_validation_error", "home_assistant_error"}
    codes |= {"not_sent", "not_done", "outcome_unknown", "unsettled", "slot_taken", "request_conflict", "in_progress"}
    owners: dict[str, set[str]] = {}
    for name, spec in COMMANDS.items():
        assert spec["kind"] in ("command", "subscription", "change"), name
        assert 1 <= spec["since"] <= CONTRACT["revision"], name
        assert spec["right"] is None or spec["right"] in rights, name
        assert (spec["event"] is not None) == (spec["kind"] == "subscription"), name
        assert spec["action"] is None or spec["action"] in ACTIONS, name
        assert set(spec["ends"]) <= set(api_doc.ENDINGS) and (not spec["ends"] or spec["kind"] == "subscription"), name
        about_a_child = spec["kind"] == "subscription" and "child_id" in spec["request"].get("required", [])
        assert ("device_disabled" in spec["ends"]) == about_a_child, name
        for code, key in spec["errors"]:
            assert code in codes, (name, code)
            owners.setdefault(key, set()).add(code)
        if spec["kind"] == "change":
            assert "request_key" in spec["request"]["required"], name
    assert {key: found for key, found in owners.items() if len(found) > 1} == {}
    assert set(COMMANDS["aula_connect/refresh"]["right_by_kind"]) == set(CONTRACT["$defs"]["refresh_kind"]["enum"])


def test_a_command_and_its_action_name_each_other() -> None:
    for name, spec in ACTIONS.items():
        if spec["command"] is not None:
            assert COMMANDS[f"{contract.PREFIX}{spec['command']}"]["action"] == name, name
    for name, spec in COMMANDS.items():
        if spec["action"] is not None:
            assert ACTIONS[spec["action"]]["command"] is not None, name


def test_an_action_whose_right_follows_a_field_states_it() -> None:
    rights = set(CONTRACT["$defs"]["right"]["enum"])
    for name, spec in ACTIONS.items():
        for field, right in spec.get("right_by_field", {}).items():
            assert field in spec["fields"]["properties"] and field not in spec["fields"]["required"], name
            assert right in rights and right != spec["right"], name
    assert ACTIONS["get_threads"]["right_by_field"] == {"device_id": COMMANDS["aula_connect/child/thread/list"]["right"]}


async def test_every_command_registered_is_the_contracts_or_pending(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    assert set(_handlers(hass)) == contract.expected_commands()
    assert set(PENDING) <= set(COMMANDS)
    assert not contract.RETIRING & set(COMMANDS)


async def test_every_command_registered_converts_to_json_schema_with_nothing_left_open(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    for name, (_, schema) in _handlers(hass).items():
        assert contract.request_of(schema)["type"] == "object", name


async def test_every_command_held_to_the_contract_takes_what_it_states(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    differ = [
        name
        for name, (_, schema) in _handlers(hass).items()
        if contract.held(name) and contract.normalized(contract.request_of(schema)) != contract.normalized(COMMANDS[name]["request"])
    ]
    assert differ == []


async def test_a_request_that_takes_otherwise_than_its_contract_is_told_apart(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    registered = contract.request_of(_handlers(hass)["aula_connect/pack/change/create"][1])
    assert contract.normalized(registered) == contract.normalized(COMMANDS["aula_connect/pack/change/create"]["request"])
    renamed = {**registered, "properties": {("request" if name == "request_key" else name): value for name, value in registered["properties"].items()}}
    assert contract.normalized(renamed) != contract.normalized(registered)
    assert contract.request_of(False) == {"type": "object", "properties": {}, "additionalProperties": False}


def test_a_field_named_as_a_word_that_documents_a_schema_is_compared() -> None:
    request = {"type": "object", "title": "A request", "properties": {"title": {"type": "string", "description": "Its title."}}}
    assert contract.normalized(request) == {"type": "object", "properties": {"title": {"type": "string"}}}
    assert contract.normalized({"const": {"title": "kept"}, "default": {"description": "kept"}}) == {"const": {"title": "kept"}, "default": {"description": "kept"}}


def test_every_example_request_is_taken_or_refused_as_it_says() -> None:
    for name, spec in COMMANDS.items():
        pointer = f"/commands/{contract.escaped(name)}/request"
        assert spec["examples"]["valid"] and spec["examples"]["invalid"], name
        for example in spec["examples"]["valid"]:
            assert contract.problems(pointer, example) == [], (name, example)
        for example in spec["examples"]["invalid"]:
            assert contract.problems(pointer, example) != [], (name, example)


async def test_every_example_request_of_a_command_held_to_the_contract_is_taken_or_refused_by_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    for name, (_, schema) in _handlers(hass).items():
        if not contract.held(name) or schema is False:
            continue
        for example in COMMANDS[name]["examples"]["valid"]:
            schema({"id": 1, "type": name, **example})
        for example in COMMANDS[name]["examples"]["invalid"]:
            with pytest.raises(probatio.Invalid):
                schema({"id": 1, "type": name, **example})


def test_an_answer_that_breaks_the_contract_is_caught() -> None:
    tick = "aula_connect/task/tick"
    assert contract.answer_problems(tick, {"type": "result", "success": True, "result": {}}) == []
    assert contract.answer_problems(tick, {"type": "result", "success": True, "result": {"saved": True}}) != []
    error = {"code": "not_found", "message": "No such task", "translation_key": "task_not_found", "translation_domain": DOMAIN, "translation_placeholders": {"task_id": "1"}}
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": error}) == []
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": {**error, "code": "not_allowed"}}) != []
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": {**error, "translation_placeholders": {"task_id": 1}}}) != []
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": {"code": "invalid_format", "message": "extra keys"}}) == []
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": {"code": "not_found", "message": "untold"}}) != []
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": {**error, "translation_placeholders": None}}) != []
    unloaded = {**error, "translation_key": "entry_not_loaded", "translation_placeholders": None}
    assert contract.answer_problems(tick, {"type": "result", "success": False, "error": unloaded}) == []
    week = "aula_connect/week/subscribe"
    assert contract.answer_problems(week, {"type": "result", "success": True, "result": None}) == []
    assert contract.answer_problems(week, {"type": "event", "event": {"ended": True}}) == []
    assert contract.answer_problems(week, {"type": "event", "event": {"lessons": []}}) != []
    assert contract.answer_problems("aula_connect/unsettled/subscribe", {"type": "event", "event": {"ended": True}}) != []
    assert contract.answer_problems("aula_connect/unsettled/subscribe", {"type": "event", "event": {"changes": []}}) == []


def test_an_error_without_a_translation_is_the_integrations_where_the_contract_takes_the_request() -> None:
    tick = "aula_connect/task/tick"
    taken = COMMANDS[tick]["examples"]["valid"][0]
    refused = COMMANDS[tick]["examples"]["invalid"][0]
    untold = {"type": "result", "success": False, "error": {"code": "invalid_format", "message": "end must be after start"}}
    assert contract.answer_problems(tick, untold, refused) == []
    assert contract.answer_problems(tick, untold, taken) == [f"{tick} refused a request its contract takes with invalid_format and no translation"]
    for code in contract.UNTRANSLATED:
        assert contract.answer_problems(tick, {**untold, "error": {"code": code, "message": "core's"}}, taken) == [], code


def test_a_text_the_contract_counts_after_stripping_is_refused_without_a_translation_by_its_stripped_length() -> None:
    reply = "aula_connect/thread/reply"
    request = {"entry_id": "entry", "thread_id": 1, "request_key": "k"}
    untold = {"type": "result", "success": False, "error": {"code": "invalid_format", "message": "length of value must be at least 1"}}
    assert contract.answer_problems(reply, untold, {**request, "text": "  "}) == []
    assert contract.answer_problems(reply, untold, {**request, "text": "Hi"}) == [f"{reply} refused a request its contract takes with invalid_format and no translation"]


def test_what_the_integration_sends_is_held_to_the_contract_as_a_client_reads_it(monkeypatch: pytest.MonkeyPatch) -> None:
    album = {"id": 1, "title": "Trip", "description": None, "time": datetime(2026, 12, 18, 9, tzinfo=UTC), "creator": None, "creator_picture": None, "thumbnails": ("a",), "unseen_count": 0}
    exchanges = contract.Exchanges()
    connection = object()
    monkeypatch.setitem(PENDING, "aula_connect/album/subscribe", "aula_connect/albums/subscribe")
    exchanges.ask(connection, {"id": 1, "type": "aula_connect/album/subscribe", "entry_id": "entry"})
    assert exchanges.asked == {}
    monkeypatch.delitem(PENDING, "aula_connect/album/subscribe")
    exchanges.ask(connection, {"id": 1, "type": "aula_connect/album/subscribe", "entry_id": "entry"})
    exchanges.answer(connection, {"id": 1, "type": "event", "event": {"albums": (album,)}})
    assert exchanges.problems == []
    [answer] = exchanges.transcript()["aula_connect/album/subscribe"][0]["answers"]
    assert answer["event"]["albums"][0]["time"] == "2026-12-18T09:00:00+00:00"
    assert contract.wire({"day": date(2026, 12, 18), "set": {1}}) == {"day": "2026-12-18", "set": [1]}


def test_an_impossible_instant_or_day_is_refused() -> None:
    assert contract.problems("/$defs/instant", "2026-12-18T09:00:00+01:00") == []
    assert contract.problems("/$defs/instant", "2026-13-45T99:99:99Z") != []
    assert contract.problems("/$defs/day", "2026-02-30") != []


async def test_a_command_held_to_the_contract_is_caught_answering_otherwise(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    monkeypatch: pytest.MonkeyPatch,
    answers_held_to_the_contract: contract.Exchanges,
) -> None:
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    told = websocket_api.children_for

    def renamed(hass: HomeAssistant, user: User | None) -> dict[str, Any]:
        answer = told(hass, user)
        return {"children": [{"allowed" if name == "rights" else name: value for name, value in child.items()} for child in answer["children"]]}

    monkeypatch.setattr(websocket_api, "children_for", renamed)
    await client.send_json_auto_id({"type": "aula_connect/child/subscribe"})
    assert (await client.receive_json())["success"]
    assert (await client.receive_json())["type"] == "event"
    await client.send_json_auto_id({"type": "aula_connect/sick/check", "entry_id": "nope", "child_id": CHILD.id})
    assert not (await client.receive_json())["success"]
    found = list(answers_held_to_the_contract.problems)
    answers_held_to_the_contract.problems.clear()
    assert found and any("'rights' is a required property" in problem for problem in found), found
    [exchanges] = answers_held_to_the_contract.transcript()["aula_connect/sick/check"]
    assert exchanges["request"] == {"entry_id": "nope", "child_id": CHILD.id}
    assert [answer["error"]["translation_key"] for answer in exchanges["answers"]] == ["entry_not_loaded"]


async def test_an_action_held_to_the_contract_is_caught_answering_otherwise(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    actions_held_to_the_contract: list[str],
) -> None:
    aula.posts = AulaPosts([JULEKLIP], None, False)
    await set_up(hass, freezer)
    told = family_actions.posts

    def renamed(runtime: AulaRuntimeData, unread: bool) -> dict[str, Any]:
        answer = told(runtime, unread)
        return {"posts": [{"children" if name == "child_ids" else name: value for name, value in post.items()} for post in answer["posts"]]}

    monkeypatch.setattr(family_actions, "posts", renamed)
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await hass.services.async_call(DOMAIN, "get_posts", {"config_entry_id": entry.entry_id}, blocking=True, return_response=True)
    found = list(actions_held_to_the_contract)
    actions_held_to_the_contract.clear()
    assert any("'child_ids' is a required property" in problem for problem in found), found
    assert contract.action_error_problems("check_sick_report", "child_not_found") == []
    assert contract.action_error_problems("check_sick_report", "slot_taken") != []
    assert contract.action_error_problems("check_sick_report", None) != []
    assert contract.raised_by_core(Unauthorized())
    assert contract.raised_by_core(ServiceValidationError(translation_domain="homeassistant", translation_key="service_not_found"))
    assert not contract.raised_by_core(HomeAssistantError("Aula could not be read"))


async def test_every_action_registered_is_the_contracts_or_pending(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    assert set(hass.services.async_services_for_domain(DOMAIN)) == contract.expected_actions()
    assert set(contract.PENDING_ACTIONS) <= set(ACTIONS)
    assert set(SERVICES) == contract.expected_actions()


async def test_a_pending_command_or_action_is_caught_refusing_with_what_its_contract_does_not_list(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    monkeypatch: pytest.MonkeyPatch,
    answers_held_to_the_contract: contract.Exchanges,
    actions_held_to_the_contract: list[str],
) -> None:
    """Only its translated errors are held to the contract, by the name it has there."""
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    monkeypatch.setitem(contract.PENDING, "aula_connect/pack/preview", "aula_connect/pack/preview")
    monkeypatch.setitem(CONTRACT["commands"]["aula_connect/pack/preview"], "errors", [])
    monkeypatch.setitem(contract.PENDING_ACTIONS, "delete_vacation", "delete_vacation")
    monkeypatch.setitem(CONTRACT["actions"]["delete_vacation"], "keys", [])
    [entry] = hass.config_entries.async_entries(DOMAIN)
    for entry_id, child_id, success in ((entry.entry_id, CHILD.id, True), (entry.entry_id, True, False), ("nope", CHILD.id, False)):
        preview = {"type": "aula_connect/pack/preview", "entry_id": entry_id, "child_ids": [child_id], "date": "2026-12-01", "changes": []}
        await client.send_json_auto_id(preview)
        assert (await client.receive_json())["success"] is success
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "delete_vacation", {"config_entry_id": entry.entry_id, "vacation_id": 1}, blocking=True)
    found = [*answers_held_to_the_contract.problems, *actions_held_to_the_contract]
    answers_held_to_the_contract.problems.clear()
    actions_held_to_the_contract.clear()
    assert found == [
        "aula_connect/pack/preview answered (not_found, entry_not_loaded), which its errors do not list",
        "delete_vacation raised vacation_not_found, which its keys do not list",
    ]
    assert "aula_connect/pack/preview" not in answers_held_to_the_contract.transcript()


async def test_every_action_held_to_the_contract_answers_as_the_contract_says(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_up(hass, freezer)
    modes = {"optional": SupportsResponse.OPTIONAL, "only": SupportsResponse.ONLY}
    registered = hass.services.async_services_for_domain(DOMAIN)

    def differ() -> list[str]:
        return [name for name, spec in ACTIONS.items() if contract.held_action(name) and registered[name].supports_response is not modes[spec["response"]]]

    assert differ() == []
    monkeypatch.setitem(ACTIONS["delete_vacation"], "response", "only")
    assert differ() == ["delete_vacation"]


def test_every_action_held_to_the_contract_offers_the_fields_it_states() -> None:
    differ = [name for name in ACTIONS if contract.held_action(name) and set(SERVICES[name].get("fields", {})) != set(ACTIONS[name]["fields"]["properties"])]
    assert differ == []


def test_every_action_takes_its_commands_fields_but_for_the_targets() -> None:
    for name, spec in ACTIONS.items():
        assert spec["response"] in ("optional", "only"), name
        if spec["command"] is None:
            continue
        command = COMMANDS[f"{contract.PREFIX}{spec['command']}"]
        taken = set(command["request"]["properties"]) - {"entry_id", "child_id", "child_ids", "request_key"}
        assert taken <= set(spec["fields"]["properties"]) - contract.TARGETS, name
        assert set(spec["keys"]) <= {key for _, key in command["errors"]} | {"child_not_found", "device_not_child", "threads_child_or_page"}, name
        assert not {"in_progress", "request_conflict"} & set(spec["keys"]), name


def test_every_error_key_a_held_command_or_action_lists_is_translated() -> None:
    keys = {key for name, spec in COMMANDS.items() if name not in PENDING for _, key in spec["errors"]}
    keys |= {key for name, spec in ACTIONS.items() if contract.held_action(name) for key in spec["keys"]}
    for language in ("en", "da"):
        translations = json.loads((contract.ROOT / "custom_components" / DOMAIN / "translations" / f"{language}.json").read_text("utf-8"))
        assert keys - set(translations["exceptions"]) == set(), language


def test_the_contract_declares_the_placeholders_of_every_error_key_and_of_no_other() -> None:
    keys = {key for spec in COMMANDS.values() for _, key in spec["errors"]} | {key for spec in ACTIONS.values() for key in spec["keys"]}
    assert set(CONTRACT["placeholders"]) == keys
    for language in ("en", "da"):
        texts = json.loads((contract.ROOT / "custom_components" / DOMAIN / "translations" / f"{language}.json").read_text("utf-8"))["exceptions"]
        for key, names in CONTRACT["placeholders"].items():
            assert set(re.findall(r"\{(\w+)\}", texts[key]["message"])) <= set(names), (language, key)


def test_an_error_carrying_other_placeholders_than_the_contract_declares_breaks_it() -> None:
    assert contract.placeholder_problems("unsettled", {"unsettled_id": "1", "same": "true"}) == []
    assert contract.placeholder_problems("unsettled", {"unsettled_id": "1"}) != []
    assert contract.placeholder_problems("entry_not_loaded", {"entry_id": "1"}) != []
    assert contract.placeholder_problems("unconfirmed", {"error": "x"}) == []


def test_the_groups_of_the_changes_are_those_the_clash_table_holds() -> None:
    registered = {name: contract.registered_name(f"{contract.PREFIX}{name}") for name in CONTRACT["groups"]}
    assert {name: sorted(KINDS[str(now).removeprefix(contract.PREFIX)]) for name, now in registered.items()} == CONTRACT["groups"]
    kept = {f"{contract.PREFIX}{name}" for name, kinds in KINDS.items() if kinds}
    assert {now for now in registered.values()} == kept - contract.RETIRING
    changes = {name.removeprefix(contract.PREFIX) for name, spec in COMMANDS.items() if spec["kind"] == "change" and "/pack/" not in name}
    assert set(CONTRACT["groups"]) == changes


async def test_info_answers_the_contracts_api_and_revision(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    # Connected before the clock is moved on past the access token's expiry.
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    assert "aula_connect/info" not in PENDING
    assert (const.API, const.API_REVISION) == (CONTRACT["api"], CONTRACT["revision"])
    await client.send_json_auto_id({"type": "aula_connect/info"})
    info = (await client.receive_json())["result"]
    assert (info["api"], info["revision"], info["deprecated"]) == (CONTRACT["api"], CONTRACT["revision"], CONTRACT["deprecations"])
    assert [dict(item) for item in const.DEPRECATED] == CONTRACT["deprecations"]
    assert info["version"] == (await async_get_integration(hass, DOMAIN)).version
    told = {name: groups for name, groups in info["change_groups"].items() if f"{contract.PREFIX}{name}" not in contract.RETIRING}
    assert all("/" in name and not name.startswith(contract.PREFIX) for name in told)
    assert told == {_registered_bare(name): groups for name, groups in CONTRACT["groups"].items()}


async def test_info_names_the_time_zone_limits_and_notification_kinds(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_ws_client: WebSocketGenerator
) -> None:
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    await client.send_json_auto_id({"type": "aula_connect/info"})
    info = (await client.receive_json())["result"]
    assert info["time_zone"] == "Europe/Copenhagen"
    assert info["limits"] == CONTRACT["limits"]
    assert (info["limits"]["day_days"], info["limits"]["plan_ahead_years"]) == (21, 1)
    assert info["notification_kinds"] == {
        "calendar": {"clearable": True, "clears": ["calendar"]},
        "schedule": {"clearable": False, "clears": []},
        "presence": {"clearable": True, "clears": ["presence"]},
        "messages": {"clearable": True, "clears": ["messages"]},
        "posts": {"clearable": True, "clears": ["posts", "file_scanning"]},
        "pictures": {"clearable": True, "clears": ["pictures"]},
        "documents": {"clearable": True, "clears": ["documents"]},
        "administration": {"clearable": False, "clears": []},
        "file_scanning": {"clearable": True, "clears": ["posts", "file_scanning"]},
    }


async def test_info_names_each_deprecation_by_its_kind_name_and_revision(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    monkeypatch: pytest.MonkeyPatch,
    answers_held_to_the_contract: contract.Exchanges,
) -> None:
    deprecated = ({"kind": "field", "name": "aula_connect/week/subscribe#days/notes", "since": 1},)
    monkeypatch.setattr(websocket_api, "DEPRECATED", deprecated)
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    await client.send_json_auto_id({"type": "aula_connect/info"})
    assert (await client.receive_json())["result"]["deprecated"] == list(deprecated)
    assert answers_held_to_the_contract.problems == []


def _registered_bare(command: str) -> str:
    registered = contract.registered_name(f"{contract.PREFIX}{command}")
    assert registered is not None
    return registered.removeprefix(contract.PREFIX)


def test_the_limits_are_those_the_code_and_the_library_hold() -> None:
    limits = CONTRACT["limits"]
    assert limits["week_days"] == websocket_api.MAX_DAYS
    assert limits["plan_days"] == PLAN_DAYS
    assert limits["opening_hours_days"] == MAX_HOURS_DAYS
    assert limits["pack_changes"] == MAX_PACK_CHANGES
    assert limits["comment"] == VACATION_COMMENT_MAX_LENGTH == PLAN_COMMENT_MAX_LENGTH
    assert (limits["pickup_name_min"], limits["pickup_name_max"]) == (PICKUP_NAME_MIN_LENGTH, PICKUP_NAME_MAX_LENGTH)
    assert limits["reply_text"] == MESSAGE_MAX_LENGTH
    assert limits["participants"] == PARTICIPANTS_MAX
    assert limits["vacation_request_comment"] == websocket_api.VACATION_REQUEST_COMMENT_MAX_LENGTH
    assert limits["exit_with"] == websocket_api.EXIT_WITH_MAX_LENGTH
    assert (limits["pack_text"], limits["icon"]) == (websocket_api.PACK_TEXT_MAX_LENGTH, websocket_api.ICON_MAX_LENGTH)
    assert limits["text_id"] == websocket_api.ID_MAX_LENGTH
    assert limits["day_days"] == websocket_api.MAX_DAYS
    assert limits["vacation_years"] == limits["plan_ahead_years"] == YEARS_AHEAD
    assert (limits["child_ids"], limits["thread_ids"], limits["vacation_request_days"]) == (
        websocket_api.MAX_CHILDREN, websocket_api.MAX_THREADS, websocket_api.MAX_ANSWERED_DAYS
    )
    assert limits["request_key"] == websocket_api.REQUEST_KEY_MAX_LENGTH
    assert dict(websocket_api.LIMITS) == limits
    assert limits["request_kept_seconds"] == OUTCOMES_KEPT.total_seconds()


def test_every_enum_is_one_the_code_has_and_says_whether_a_client_sends_it() -> None:
    defs = CONTRACT["$defs"]
    for name, spec in CONTRACT["enums"].items():
        values = defs[name]["enum"]
        assert len(values) == len(set(values)), name
        assert all(re.fullmatch(r"[a-z0-9_]+", value) for value in values), name
        fallback = spec.get("fallback")
        assert "other" not in values or name == "calendar_event_type", name
        if fallback is not None:
            assert not spec["closed"] and fallback == "unknown" and fallback in values, name
    for name in ("day_kind", "presence_state", "presence_phase", "hours_kind", "exit_type_read", "repeat_read"):
        assert CONTRACT["enums"][name]["fallback"] == "unknown", name
    assert defs["event_type"]["enum"] == [*EVENT_TYPES, "unknown"]
    assert defs["unread_kind"]["enum"] == [kind.value for kind in Kind]
    assert set(defs["notification_clear_kind"]["enum"]) <= set(defs["unread_kind"]["enum"])
    assert set(defs["right"]["enum"]) == set(RIGHTS) - contract.RETIRING_RIGHTS
    assert defs["repeat"]["enum"] == list(enums.REPEAT)
    assert set(enums.REPEAT.values()) == set(AulaRepeatPattern)
    assert {pattern: name for name, pattern in enums.REPEAT.items()} == enums.REPEAT_OF
    assert defs["exit_type"]["enum"] == list(PLAN_TYPES)
    assert defs["plan_scope"]["enum"] == list(PLAN_SCOPES)
    assert defs["event_answer"]["enum"] == list(EVENT_ANSWERS)
    assert (defs["pack_change_kind"]["enum"], defs["where_kind"]["enum"]) == (CHANGE_KINDS, WHERE_KINDS)
    assert set(defs["change_group"]["enum"]) == {group for groups in KINDS.values() for group in groups}
    assert list(enums.EXIT_TYPE) == defs["exit_type"]["enum"]
    assert defs["exit_type_read"]["enum"] == [*defs["exit_type"]["enum"], "unknown"]
    assert defs["repeat_read"]["enum"] == [*defs["repeat"]["enum"], "unknown"]
    assert set(defs["presence_state"]["enum"]) == {*PHASE, "unknown"}
    assert set(defs["presence_phase"]["enum"]) == {*PHASE.values(), "unknown"}
    assert set(defs["hours_kind"]["enum"]) == {*enums.HOURS_KIND.values(), "unknown"}
    assert defs["lesson_status"]["enum"] == [*dict.fromkeys(enums.LESSON_STATUS.values()), "unknown"]
    assert CONTRACT["enums"]["lesson_status"]["fallback"] == enums.mapped(enums.LESSON_STATUS, AulaUnknown("a field", "a status Aula adds"))


def test_the_contract_names_the_entities_and_attributes_the_readme_does() -> None:
    listed = {entity["entity_id"]: set(entity["attributes"]) for entity in CONTRACT["entities"]["list"]}
    pending = {name: attributes - contract.PENDING_EVENT_DATA if name.startswith("event.") else attributes for name, attributes in listed.items()}
    documented = {row["entity"]: set(re.findall(r"`([a-z_]+)`", row["attributes"])) for row in ROW.finditer(README.read_text("utf-8"))}
    assert pending == documented
    data = set(CONTRACT["entities"]["event"]["data"]["properties"])
    assert all(attributes - {"event_type"} == data for name, attributes in listed.items() if name.startswith("event."))


@pytest.mark.fresh_install
async def test_the_contract_names_the_entities_and_attributes_the_integration_creates(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    listed = {entity["entity_id"]: set(entity["attributes"]) for entity in CONTRACT["entities"]["list"]}
    assert listed == await created_entities(hass, aula, freezer)


@pytest.mark.fresh_install
async def test_each_entity_s_states_and_attributes_are_of_the_types_the_contract_states(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await created_entities(hass, aula, freezer)
    listed = {entity["entity_id"]: (index, entity) for index, entity in enumerate(CONTRACT["entities"]["list"])}
    found: list[str] = []
    for state in hass.states.async_all():
        name = state.entity_id.replace("alma_school", "<child>_<institution>").replace("pat_school", "<parent>_<institution>")
        if name not in listed:
            continue
        index, entity = listed[name]
        attributes = json.loads(json_dumps(state.attributes))
        if "options" in entity:
            assert attributes.get("options") == entity["options"], (name, state.state, attributes)
            assert state.state in entity["options"], name
        else:
            assert "options" not in attributes, name
        for attribute in entity["attributes"]:
            found += contract.problems(f"/entities/list/{index}/attributes/{attribute}", attributes[attribute])
    assert found == []
    assert {state.attributes["check_in_time"] for state in hass.states.async_all("sensor") if "check_in_time" in state.attributes} == {time(8, 5)}


def test_an_attribute_of_another_type_than_the_contract_states_is_caught() -> None:
    [index] = [index for index, entity in enumerate(CONTRACT["entities"]["list"]) if entity["entity_id"].endswith("_status")]
    assert contract.problems(f"/entities/list/{index}/attributes/check_in_time", "08:05:00") == []
    assert contract.problems(f"/entities/list/{index}/attributes/check_in_time", "8:05") != []
    assert contract.problems(f"/entities/list/{index}/attributes/main_group", None) != []


async def test_the_event_entities_fire_the_event_types_and_data_the_contract_states(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    types = [value for value in CONTRACT["$defs"]["event_type"]["enum"] if value not in contract.PENDING_EVENT_TYPES]
    states = hass.states.async_all("event")
    assert states and all(state.attributes[ATTR_EVENT_TYPES] == types for state in states)
    assert contract.PENDING_EVENT_TYPES <= set(CONTRACT["$defs"]["event_type"]["enum"])

    fired: list[dict[str, Any]] = []

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        if (state := event.data["new_state"]) is not None and state.domain == "event" and state.state not in ("unknown", "unavailable"):
            fired.append(dict(state.attributes))

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    aula.notifications = [*photo_and_event(), note(AulaPostSharedWithMeNotification, "PostSharedWithMe", "Posts", "2", post_id=2, title="Juleklip")]
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await entry.runtime_data.data_coordinator.async_read_everything()
    await hass.async_block_till_done()
    assert {attributes[ATTR_EVENT_TYPE] for attributes in fired} == {"media_added_to_album", "new_media", "invited_to_event_response_required", "post_shared_with_me"}
    for attributes in fired:
        data = {name: value for name, value in attributes.items() if name not in (ATTR_EVENT_TYPE, ATTR_EVENT_TYPES, ATTR_FRIENDLY_NAME)}
        assert contract.event_data_problems(data) == [], attributes[ATTR_EVENT_TYPE]
    assert contract.event_data_problems({}) != []


def test_the_websocket_reference_is_generated_from_the_contract() -> None:
    assert (contract.ROOT / "docs" / "websocket-api.md").read_text("utf-8") == api_doc.render(CONTRACT)


def test_the_reference_names_each_deprecation_by_its_kind_and_revision() -> None:
    deprecated = {"kind": "command", "name": "aula_connect/week/subscribe", "since": 1}
    assert contract.problems("/$defs/deprecation", deprecated) == []
    assert all(contract.problems("/$defs/deprecation", item) == [] for item in CONTRACT["deprecations"])
    text = api_doc.render({**CONTRACT, "deprecations": [deprecated]})
    assert "- The command `aula_connect/week/subscribe`, since revision 1." in text


def test_the_reference_is_written_and_checked_from_the_command_line(tmp_path: Path) -> None:
    target = tmp_path / "websocket-api.md"
    assert api_doc.main(["--output", str(target)]) == 0
    assert target.read_text("utf-8") == api_doc.render(CONTRACT)
    assert api_doc.main(["--check", "--output", str(target)]) == 0
    target.write_text("stale", "utf-8")
    assert api_doc.main(["--check", "--output", str(target)]) == 1


def test_the_contract_breaks_none_of_its_released_revisions() -> None:
    for path in sorted(contract.RELEASED.glob("1.*.json")):
        assert contract.incompatibilities(json.loads(path.read_text("utf-8")), CONTRACT) == [], path.name


def test_days_off_is_added_to_a_child_s_day_without_breaking_revision_1() -> None:
    revision_1 = json.loads((contract.RELEASED / "1.1.json").read_text("utf-8"))
    assert "days_off" not in revision_1["$defs"] and "days_off" in CONTRACT["$defs"]["child_day"]["required"]
    assert contract.incompatibilities(revision_1, CONTRACT) == []


def test_school_day_is_added_to_a_child_s_day_without_breaking_revision_3() -> None:
    revision_3 = json.loads((contract.RELEASED / "1.3.json").read_text("utf-8"))
    child_day = CONTRACT["$defs"]["child_day"]
    assert "school_day" not in revision_3["$defs"]["child_day"]["properties"] and "school_day" in child_day["required"]
    assert contract.incompatibilities(revision_3, CONTRACT) == []


def test_the_pictures_of_people_are_added_without_breaking_revision_4() -> None:
    revision_4 = json.loads((contract.RELEASED / "1.4.json").read_text("utf-8"))
    for kind, picture in (("post", "author_picture"), ("album", "creator_picture")):
        assert picture not in revision_4["$defs"][kind]["properties"] and picture in CONTRACT["$defs"][kind]["required"]
    assert contract.incompatibilities(revision_4, CONTRACT) == []


def test_the_contract_revision_has_its_snapshot_once_nothing_is_pending() -> None:
    snapshot = contract.RELEASED / f"{CONTRACT['api']}.{CONTRACT['revision']}.json"
    if PENDING or contract.PENDING_ACTIONS:
        assert not snapshot.exists()
    else:
        assert json.loads(snapshot.read_text("utf-8")) == CONTRACT


type Change = Callable[[dict[str, Any]], object]


def _broken(change: Change) -> list[str]:
    changed = contract.copied()
    change(changed)
    return contract.incompatibilities(CONTRACT, changed)


BREAKING: list[tuple[Change, str]] = [
    (lambda c: c["commands"].pop("aula_connect/task/tick"), "is gone"),
    (lambda c: c["commands"]["aula_connect/event/get"]["request"]["required"].append("child_id"), "requires child_id"),
    (lambda c: c["commands"]["aula_connect/event/get"]["request"]["properties"].pop("occurrence"), "takes no occurrence"),
    (lambda c: c["$defs"]["album"]["properties"].pop("creator"), "sends no creator"),
    (lambda c: c["$defs"]["album"]["properties"].update(time={"$ref": "#/$defs/instant"}), "album.time changed its type"),
    (lambda c: c["$defs"]["album"]["properties"].update(title={"anyOf": [{"type": "null"}, {"type": "string"}]}), "may be null now"),
    (lambda c: c["$defs"]["repeat"]["enum"].append("daily"), "closed enum repeat"),
    (lambda c: c["$defs"]["locked"]["enum"].remove("weekend"), "lost ['weekend']"),
    (lambda c: c["limits"].update(comment=200), "limit comment"),
    (lambda c: c["placeholders"]["unsettled"].pop("same"), "unsettled carries same no more"),
    (lambda c: c["actions"]["get_event"].update(response="optional"), "action get_event answers optional now"),
    (lambda c: c["commands"]["aula_connect/unsettled/subscribe"]["ends"].append("entry_unloaded"), "ends entry_unloaded now"),
    (lambda c: c["$defs"]["day"].update(pattern="^.+$"), "changed its pattern"),
    (lambda c: c["$defs"]["day"].pop("format"), "changed its format"),
    (lambda c: c["commands"]["aula_connect/info"]["result"]["properties"]["revision"].update(minimum=0), "revision lowered its minimum"),
    (lambda c: c["actions"].pop("get_event"), "action get_event is gone"),
    (lambda c: c["actions"]["get_event"]["fields"]["required"].append("event_type"), "requires event_type"),
    (lambda c: c["entities"]["list"].pop(0), "is gone"),
    (lambda c: c["entities"]["list"][0]["attributes"].pop("main_group"), "lost main_group"),
    (lambda c: c["entities"]["list"][0]["attributes"].update(check_in_time={"anyOf": [{"type": "null"}, {"type": "integer"}]}), "check_in_time changed its type"),
    (lambda c: c["entities"]["list"][0]["attributes"].update(main_group={"anyOf": [{"type": "null"}, {"type": "string"}]}), "main_group may be null now"),
    (lambda c: c["entities"]["list"][0]["options"].remove("gone"), "lost the states ['gone']"),
    (lambda c: c["entities"]["event"]["data"]["properties"].pop("title"), "sends no title"),
    (lambda c: c["commands"]["aula_connect/sick/check"]["result"]["properties"].update(route={"type": "integer"}), "route changed its type"),
    (lambda c: c["$defs"]["pack_change_request"]["properties"].pop("icon"), "changes[] takes no icon"),
    (lambda c: _spare_time(c)["properties"].pop("comment"), "spare_time takes no comment"),
    (lambda c: _spare_time(c).update(required=["comment"]), "spare_time requires comment"),
    (lambda c: _plan_save(c)["properties"]["repeat"].update(default="weekly"), "repeat changed its default"),
    (lambda c: _plan_save(c)["properties"].update(comment={"type": "string", "maxLength": 250}), "comment takes no null"),
    (lambda c: c["commands"]["aula_connect/vacation/create"]["request"]["properties"]["comment"]["anyOf"][1].update(maxLength=200), "maxLength 200"),
    (lambda c: c["commands"]["aula_connect/task/tick"]["request"]["properties"].update(child_id={"type": "string"}), "child_id changed its type"),
    (lambda c: c["commands"]["aula_connect/pack/change/create"]["request"]["properties"]["changes"].update(minItems=2), "minItems 2"),
    (lambda c: c["$defs"]["album"]["required"].remove("creator"), "may leave out creator"),
    (lambda c: c["actions"]["get_packing"]["result"]["properties"].pop("date"), "action get_packing result sends no date"),
    (lambda c: c["actions"]["get_packing"].update(result=None), "action get_packing result is sent no more"),
    (lambda c: c["$defs"]["pack_item"]["properties"].pop("packed"), "week/subscribe event.pack{}[] sends no packed"),
    (lambda c: c["commands"]["aula_connect/task/tick"].update(right="news_read"), "takes the right news_read"),
    (lambda c: c["actions"]["get_threads"]["right_by_field"].update(device_id="messages_read"), "takes the right messages_read for device_id"),
    (lambda c: c["actions"]["get_post"].update(admin=True), "for an administrator"),
    (lambda c: c["commands"]["aula_connect/task/tick"]["errors"].pop(), "no more"),
    (lambda c: c["commands"]["aula_connect/task/tick"]["errors"][-1].__setitem__(0, "not_allowed"), "as not_allowed now"),
    (lambda c: c["actions"]["get_event"]["keys"].pop(), "raises"),
    (lambda c: c["$defs"]["error"]["properties"].update(translation_domain={"const": "other"}), "error.translation_domain changed its value"),
    (lambda c: c["$defs"]["core_error"]["properties"].pop("message"), "core error sends no message"),
    (lambda c: c["limits"].update(pickup_name_min=3), "limit pickup_name_min"),
]


def _plan_save(contract_: dict[str, Any]) -> dict[str, Any]:
    """What `plan/save` takes."""
    return contract_["commands"]["aula_connect/plan/save"]["request"]


def _spare_time(contract_: dict[str, Any]) -> dict[str, Any]:
    """The activity after school `plan/save` takes."""
    return _plan_save(contract_)["properties"]["spare_time"]["anyOf"][1]


@pytest.mark.parametrize(("change", "said"), BREAKING)
def test_a_change_that_breaks_a_released_revision_is_caught(change: Change, said: str) -> None:
    broken = _broken(change)
    assert broken and any(said in found for found in broken), broken


def test_an_answer_bound_loosened_or_dropped_breaks_a_released_revision() -> None:
    bounded = contract.copied()
    bounded["commands"]["aula_connect/info"]["result"]["properties"]["version"].update(maxLength=40)
    loosened = contract.copied()
    loosened["commands"]["aula_connect/info"]["result"]["properties"]["version"].update(maxLength=80)
    assert contract.incompatibilities(bounded, CONTRACT) == ["aula_connect/info result.version raised its maxLength"]
    assert contract.incompatibilities(bounded, loosened) == ["aula_connect/info result.version raised its maxLength"]
    assert contract.incompatibilities(loosened, bounded) == []


ADDING: list[Change] = [
    lambda c: c["commands"].update({"aula_connect/new/get": c["commands"]["aula_connect/task/tick"]}),
    lambda c: c["commands"]["aula_connect/event/get"]["request"]["properties"].update(extra={"type": "string"}),
    lambda c: c["$defs"]["album"]["properties"].update(extra={"type": "string"}),
    lambda c: c["$defs"]["locked"]["enum"].append("holiday"),
    lambda c: c["entities"]["list"][0]["attributes"].update(extra={"type": "string"}),
    lambda c: c["entities"]["list"][0]["options"].append("extra"),
    lambda c: c.update(api=2, commands={}),
    lambda c: c["limits"].update(comment=300, pickup_name_min=1),
    lambda c: c["$defs"]["repeat"]["enum"].reverse(),
    lambda c: c["commands"]["aula_connect/thread/get"].update(right=None),
    lambda c: c["commands"]["aula_connect/task/tick"]["errors"].append(["not_found", "nothing_here"]),
    lambda c: c["$defs"]["album"]["properties"].update(extra={"type": "string"}) or c["$defs"]["album"]["required"].append("extra"),
]


@pytest.mark.parametrize("change", ADDING)
def test_an_addition_breaks_no_released_revision(change: Change) -> None:
    assert _broken(change) == []


def test_an_enum_of_its_own_breaks_a_released_revision_where_it_takes_less_or_sends_otherwise() -> None:
    def enum(values: list[str]) -> dict[str, Any]:
        written = contract.copied()
        written["$defs"]["album"]["properties"]["title"] = {"type": "string", "enum": values}
        written["commands"]["aula_connect/task/tick"]["request"]["properties"]["task_id"] = {"type": "string", "enum": values}
        return written

    released = enum(["a", "b"])
    assert contract.incompatibilities(released, enum(["b", "a"])) == []
    assert any("title changed its values" in found for found in contract.incompatibilities(released, enum(["a", "b", "c"])))
    assert any("task_id takes no ['b']" in found for found in contract.incompatibilities(released, enum(["a"])))
    assert any("task_id takes only ['a', 'b'] now" in found for found in contract.incompatibilities(CONTRACT, released))


def test_a_transcript_is_recorded_once_and_then_held_to(tmp_path: Path) -> None:
    transcripts = contract.Transcripts(tmp_path)
    recorded: dict[str, list[dict[str, Any]]] = {"aula_connect/task/tick": [{"request": {"done": True}, "answers": [{"type": "result", "success": True, "result": {}}]}]}
    assert transcripts.differences("ticked", recorded, record=False) == [f"task.tick.json has no case ticked: record it with {contract.RECORD}=1"]
    assert transcripts.differences("ticked", recorded, record=True) == []
    assert json.loads((tmp_path / "task.tick.json").read_text("utf-8")) == {"ticked": recorded["aula_connect/task/tick"]}
    assert transcripts.differences("ticked", recorded, record=False) == []
    assert transcripts.differences("other", recorded, record=True) == []
    assert set(json.loads((tmp_path / "task.tick.json").read_text("utf-8"))) == {"ticked", "other"}
    changed: dict[str, list[dict[str, Any]]] = {"aula_connect/task/tick": [{"request": {"done": False}, "answers": []}]}
    assert transcripts.differences("ticked", changed, record=False) == ["task.tick.json, case ticked, differs from what was recorded"]


def test_the_ids_made_anew_at_each_run_are_written_the_same_at_every_run() -> None:
    entry, change = "01KCN3VZ3Q8S5Y2W1E0R9T8X7A", "01KCN3VZ3Q8S5Y2W1E0R9T8X7B"
    ids: dict[str, str] = {}
    told = {"entry_id": entry, "answers": [{"unsettled_id": change, change: f"entry {entry}"}], "child_id": 2}
    assert contract.stable(told, ids) == {"entry_id": "<id:0>", "answers": [{"unsettled_id": "<id:1>", "<id:1>": "entry <id:0>"}], "child_id": 2}
    assert contract.stable("01kcn3vz3q8s5y2w1e0r9t8x7a and NOT0AN0ID", ids) == "01kcn3vz3q8s5y2w1e0r9t8x7a and NOT0AN0ID"


@pytest.mark.transcript("unknown task")
async def test_a_transcript_recorded_on_one_set_up_holds_on_another(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    answers_held_to_the_contract: contract.Exchanges,
) -> None:
    """Recorded once, the exchanges of a second entry, of another id, are compared when the test ends."""
    monkeypatch.setattr(contract, "TRANSCRIPTS", tmp_path)
    monkeypatch.delenv(contract.RECORD, raising=False)
    client = await hass_ws_client(hass)

    async def tick() -> None:
        [entry] = hass.config_entries.async_entries(DOMAIN)
        tick = {"type": "aula_connect/task/tick", "entry_id": entry.entry_id, "child_id": CHILD.id, "task_id": "9", "date": "2026-12-28", "done": True}
        await client.send_json_auto_id(tick)
        assert not (await client.receive_json())["success"]

    await set_up(hass, freezer)
    await tick()
    first = answers_held_to_the_contract.transcript()
    assert first["aula_connect/task/tick"][0]["request"]["entry_id"] == "<id:0>"
    assert contract.Transcripts(tmp_path).differences("unknown task", first, record=True) == []
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await hass.config_entries.async_remove(entry.entry_id)
    answers_held_to_the_contract.asked.clear()
    await set_up(hass, freezer)
    assert hass.config_entries.async_entries(DOMAIN)[0].entry_id != entry.entry_id
    await tick()


def test_every_transcript_kept_is_of_a_command_of_the_contract() -> None:
    names = {contract.Transcripts(contract.TRANSCRIPTS).path(name).name for name in COMMANDS}
    assert {path.name for path in contract.TRANSCRIPTS.glob("*.json")} <= names
