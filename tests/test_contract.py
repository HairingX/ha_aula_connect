"""Tests that the integration keeps the public API its contract, `api/aula_connect.api.json`, states:
the commands and actions it registers, what they take, answer and refuse with, the entities, the
translations of the errors, the generated reference, and the compatibility of each revision."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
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
from aula_connect.api.models.module import EVENT_ANSWERS, PARTICIPANTS_MAX
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.websocket_api.const import DOMAIN as WEBSOCKET_API
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from jsonschema import Draft202012Validator
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.aula_connect import websocket_api
from custom_components.aula_connect.clash import KINDS
from custom_components.aula_connect.const import DOMAIN, RIGHTS
from custom_components.aula_connect.family_actions import MAX_HOURS_DAYS
from custom_components.aula_connect.notifications import EVENT_TYPES, Kind
from custom_components.aula_connect.packing import CHANGE_KINDS, MAX_PACK_CHANGES, WHERE_KINDS
from custom_components.aula_connect.presence_plans import PLAN_DAYS, PLAN_TYPES, REPEATS
from scripts import api_doc

from . import contract
from .contract import CONTRACT, PENDING
from .fake_aula import CHILD, FakeAula
from .test_calendars import set_up
from .test_readme import README, ROW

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
        for code, key in spec["errors"]:
            assert code in codes, (name, code)
            owners.setdefault(key, set()).add(code)
        if spec["kind"] == "change":
            assert "request_key" in spec["request"]["required"], name
    assert {key: found for key, found in owners.items() if len(found) > 1} == {}
    assert set(COMMANDS["aula_connect/refresh"]["right_by_kind"]) == set(CONTRACT["$defs"]["refresh_kind"]["enum"])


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
    """The overlap of a plan is registered taking `repeat_to`, which the contract names `repeat_end`."""
    await set_up(hass, freezer)
    registered = contract.request_of(_handlers(hass)["aula_connect/plan/overlap"][1])
    assert "repeat_to" in registered["properties"]
    assert contract.normalized(registered) != contract.normalized(COMMANDS["aula_connect/plan/overlap/get"]["request"])
    renamed = {**registered, "properties": {("repeat_end" if name == "repeat_to" else name): value for name, value in registered["properties"].items()}}
    assert contract.normalized(renamed) != contract.normalized(registered)
    assert contract.request_of(False) == {"type": "object", "properties": {}, "additionalProperties": False}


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
    week = "aula_connect/week/subscribe"
    assert contract.answer_problems(week, {"type": "result", "success": True, "result": None}) == []
    assert contract.answer_problems(week, {"type": "event", "event": {"ended": True}}) == []
    assert contract.answer_problems(week, {"type": "event", "event": {"lessons": []}}) != []
    assert contract.answer_problems("aula_connect/unsettled/subscribe", {"type": "event", "event": {"ended": True}}) != []
    assert contract.answer_problems("aula_connect/unsettled/subscribe", {"type": "event", "event": {"changes": []}}) == []


async def test_a_command_held_to_the_contract_is_caught_answering_otherwise(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    monkeypatch: pytest.MonkeyPatch,
    answers_held_to_the_contract: contract.Exchanges,
) -> None:
    """The sick check answers what it would send, which the contract leaves out."""
    client = await hass_ws_client(hass)
    await set_up(hass, freezer)
    monkeypatch.delitem(PENDING, "aula_connect/sick/check")
    [entry] = hass.config_entries.async_entries(DOMAIN)
    await client.send_json_auto_id({"type": "aula_connect/sick/check", "entry_id": entry.entry_id, "child_id": CHILD.id})
    assert (await client.receive_json())["success"]
    await client.send_json_auto_id({"type": "aula_connect/sick/check", "entry_id": "nope", "child_id": CHILD.id})
    assert not (await client.receive_json())["success"]
    found = list(answers_held_to_the_contract.problems)
    answers_held_to_the_contract.problems.clear()
    assert len(found) == 1 and "would_send" in found[0]
    [exchanges] = answers_held_to_the_contract.transcript()["aula_connect/sick/check"][1:]
    assert exchanges["request"] == {"entry_id": "nope", "child_id": CHILD.id}
    assert [answer["error"]["translation_key"] for answer in exchanges["answers"]] == ["entry_not_loaded"]


async def test_an_action_held_to_the_contract_is_caught_answering_otherwise(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    actions_held_to_the_contract: list[str],
) -> None:
    await set_up(hass, freezer)
    monkeypatch.delitem(contract.PENDING_ACTIONS, "check_sick_report")
    [entry] = hass.config_entries.async_entries(DOMAIN)
    child = {"config_entry_id": entry.entry_id, "child_id": CHILD.id}
    await hass.services.async_call(DOMAIN, "check_sick_report", child, blocking=True, return_response=True)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "check_sick_report", {**child, "child_id": 99}, blocking=True, return_response=True)
    found = list(actions_held_to_the_contract)
    actions_held_to_the_contract.clear()
    assert len(found) == 1 and "would_send" in found[0]
    assert contract.action_error_problems("check_sick_report", "child_not_found") == []
    assert contract.action_error_problems("check_sick_report", "slot_taken") != []
    assert contract.action_error_problems("check_sick_report", None) == []


async def test_every_action_registered_is_the_contracts_or_pending(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    assert set(hass.services.async_services_for_domain(DOMAIN)) == contract.expected_actions()
    assert set(contract.PENDING_ACTIONS) <= set(ACTIONS)
    assert set(SERVICES) == contract.expected_actions()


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
        assert set(spec["keys"]) <= {key for _, key in command["errors"]} | {"child_not_found"}, name


def test_every_error_key_a_held_command_or_action_lists_is_translated() -> None:
    keys = {key for name, spec in COMMANDS.items() if name not in PENDING for _, key in spec["errors"]}
    keys |= {key for name, spec in ACTIONS.items() if contract.held_action(name) for key in spec["keys"]}
    for language in ("en", "da"):
        translations = json.loads((contract.ROOT / "custom_components" / DOMAIN / "translations" / f"{language}.json").read_text("utf-8"))
        assert keys - set(translations["exceptions"]) == set(), language


def test_the_groups_of_the_changes_are_those_the_clash_table_holds() -> None:
    registered = {name: contract.registered_name(f"{contract.PREFIX}{name}") for name in CONTRACT["groups"]}
    assert {name: sorted(KINDS[str(now).removeprefix(contract.PREFIX)]) for name, now in registered.items()} == CONTRACT["groups"]
    kept = {f"{contract.PREFIX}{name}" for name, kinds in KINDS.items() if kinds}
    assert {now for now in registered.values()} == kept - contract.RETIRING
    changes = {name.removeprefix(contract.PREFIX) for name, spec in COMMANDS.items() if spec["kind"] == "change" and "/pack/" not in name}
    assert set(CONTRACT["groups"]) == changes


async def test_info_answers_the_contracts_api_and_revision(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    assert ("aula_connect/info" in PENDING) == ("aula_connect/info" not in _handlers(hass))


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


def test_every_enum_is_one_the_code_has_and_says_whether_a_client_sends_it() -> None:
    defs = CONTRACT["$defs"]
    for name, spec in CONTRACT["enums"].items():
        values = defs[name]["enum"]
        assert len(values) == len(set(values)), name
        assert all(re.fullmatch(r"[a-z0-9_]+", value) for value in values), name
        assert spec.get("fallback") == (None if spec["closed"] or "other" not in values else "other"), name
    assert defs["event_type"]["enum"] == [*EVENT_TYPES, "other"]
    assert defs["unread_kind"]["enum"] == defs["notification_clear_kind"]["enum"] == [kind.value for kind in Kind]
    assert set(defs["right"]["enum"]) == set(RIGHTS) - contract.RETIRING_RIGHTS
    assert defs["repeat"]["enum"] == REPEATS
    assert defs["exit_type"]["enum"] == list(PLAN_TYPES)
    assert defs["event_answer"]["enum"] == list(EVENT_ANSWERS)
    assert (defs["pack_change_kind"]["enum"], defs["where_kind"]["enum"]) == (CHANGE_KINDS, WHERE_KINDS)
    assert set(defs["change_group"]["enum"]) == {group for groups in KINDS.values() for group in groups}


def test_the_contract_names_the_entities_and_attributes_the_readme_does() -> None:
    listed = {entity["entity_id"]: set(entity["attributes"]) for entity in CONTRACT["entities"]["list"]}
    pending = {name: attributes - contract.PENDING_EVENT_DATA if name.startswith("event.") else attributes for name, attributes in listed.items()}
    documented = {row["entity"]: set(re.findall(r"`([a-z_]+)`", row["attributes"])) for row in ROW.finditer(README.read_text("utf-8"))}
    assert pending == documented
    data = set(CONTRACT["entities"]["event"]["data"]["properties"])
    assert all(attributes - {"event_type"} == data for name, attributes in listed.items() if name.startswith("event."))


def test_the_websocket_reference_is_generated_from_the_contract() -> None:
    assert (contract.ROOT / "docs" / "websocket-api.md").read_text("utf-8") == api_doc.render(CONTRACT)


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
    (lambda c: c["actions"].pop("get_event"), "action get_event is gone"),
    (lambda c: c["actions"]["get_event"]["fields"]["required"].append("event_type"), "requires event_type"),
    (lambda c: c["entities"]["list"].pop(0), "is gone"),
    (lambda c: c["entities"]["list"][0]["attributes"].pop(0), "lost"),
    (lambda c: c["entities"]["event"]["data"]["properties"].pop("title"), "sends no title"),
    (lambda c: c["commands"]["aula_connect/sick/check"]["result"]["properties"].update(route={"type": "integer"}), "route changed its type"),
]


@pytest.mark.parametrize(("change", "said"), BREAKING)
def test_a_change_that_breaks_a_released_revision_is_caught(change: Change, said: str) -> None:
    broken = _broken(change)
    assert broken and any(said in found for found in broken), broken


ADDING: list[Change] = [
    lambda c: c["commands"].update({"aula_connect/new/get": c["commands"]["aula_connect/task/tick"]}),
    lambda c: c["commands"]["aula_connect/event/get"]["request"]["properties"].update(extra={"type": "string"}),
    lambda c: c["$defs"]["album"]["properties"].update(extra={"type": "string"}),
    lambda c: c["$defs"]["locked"]["enum"].append("holiday"),
    lambda c: c["entities"]["list"][0]["attributes"].append("extra"),
    lambda c: c.update(api=2, commands={}),
]


@pytest.mark.parametrize("change", ADDING)
def test_an_addition_breaks_no_released_revision(change: Change) -> None:
    assert _broken(change) == []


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


def test_every_transcript_kept_is_of_a_command_of_the_contract() -> None:
    names = {contract.Transcripts(contract.TRANSCRIPTS).path(name).name for name in COMMANDS}
    assert {path.name for path in contract.TRANSCRIPTS.glob("*.json")} <= names
