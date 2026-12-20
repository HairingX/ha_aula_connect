"""Tests of the changes refused before anything is sent: each by its translation key and exactly
its placeholders, through the websocket schema as a client sends it, and what a plan, a name who
fetches and an answer send where they are taken."""

from __future__ import annotations

from aula_connect.api.models.module import AulaOpeningHoursType
import ast
from dataclasses import replace
from datetime import date, time
from pathlib import Path
from typing import Any

import pytest
from aula_connect.api.models.module import (
    AulaGoHomeWithChild,
    AulaOpeningDay,
    AulaPickupResponsibles,
    AulaPickupSuggestion,
    AulaPresenceActivityType,
    AulaPresenceConfiguration,
    AulaPresencePermission,
    AulaPresencePlan,
    AulaPresencePlanChange,
    AulaRelatedPerson,
    AulaRepeatPattern,
    AulaSpareTimeActivity,
    AulaVacationDay,
    AulaVacationRequest,
    AulaVacationRequestDetail,
)
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from custom_components.aula_connect.clash import about, touches
from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.family_actions import check_event_answer, going_with, picking_up

from .contract import CONTRACT, ROOT
from .fake_aula import CHILD, FakeAula
from .test_calendars import set_up
from .test_invitations import party

WEDNESDAY = "2026-12-30"
"""A day the made-up child's institution plans, two days after the tests' today."""

PLANNED: dict[str, Any] = {"date": WEDNESDAY, "exit_type": "picked_up_by", "entry": "08:00", "exit": "15:30", "exit_with": "Kim Sample"}
"""A plan the made-up child's institution takes, fetched by a name saved for the child."""

SELF: dict[str, Any] = {**PLANNED, "exit_type": "self_decider", "exit": None, "exit_with": None, "self_decider_start": "14:00", "self_decider_end": "15:00"}
"""A plan of a child that goes when it decides, within an interval."""

SERIES = AulaPresencePlan(
    5, CHILD.id, date(2026, 12, 30), AulaPresenceActivityType.PICKED_UP_BY, time(8), time(15, 30), "Kim Sample", None, None, None, None,
    AulaRepeatPattern.WEEKLY, date(2026, 12, 23), date(2027, 3, 31), False, False, False, False,
)
"""The child's plan on WEDNESDAY, a day of a weekly series that ends on the 31st of March."""

GENERAL = [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17))]

SPARE = [
    AulaPresenceConfiguration(
        CHILD.id,
        {
            "drop_off_time": AulaPresencePermission.EDITABLE,
            "pickup_times": AulaPresencePermission.EDITABLE,
            "spare_time_activity": AulaPresencePermission.EDITABLE,
        },
        pickup=True,
        self_decider=True,
    )
]
"""A child whose guardian sets its times and its spare time activity."""

REQUEST = AulaVacationRequest(None, 1, CHILD.id, "Vinterferie", date(2027, 2, 15), date(2027, 2, 19), None, None, True, True, True)
"""A vacation request of a week of February, asking for the times the child comes."""

DETAIL = AulaVacationRequestDetail(1, CHILD.id, date(2027, 2, 15), date(2027, 2, 19), None, True, True, None, [])

WEEK = [f"2027-02-{day}" for day in range(15, 20)]


def _away(*days: str) -> list[dict[str, Any]]:
    return [{"date": day, "is_coming": False} for day in days]


def _plans(aula: FakeAula) -> None:
    aula.presence_plans = [SERIES]


def _hours(aula: FakeAula) -> None:
    aula.opening_days = list(GENERAL)


def _spare(aula: FakeAula) -> None:
    aula.presence_configurations = list(SPARE)


def _request(aula: FakeAula, deadline: date | None = None) -> None:
    aula.vacation_requests = [replace(REQUEST, response_deadline=deadline)]
    aula.vacation_request_details = {1: replace(DETAIL, response_deadline=deadline)}


def _request_hours(aula: FakeAula) -> None:
    _request(aula)
    aula.opening_days = [AulaOpeningDay("S1", date(2027, 2, 15), AulaOpeningHoursType.GENERAL_OPENING_HOURS, time(6, 30), time(17))]


def _request_closed(aula: FakeAula) -> None:
    _request(aula)
    aula.opening_days = [AulaOpeningDay("S1", date(2027, 2, 17), AulaOpeningHoursType.CLOSED_DAY, None, None)]


def _deadline(aula: FakeAula) -> None:
    _request(aula, date(2026, 12, 27))


def _event(aula: FakeAula, **fields: Any) -> None:
    aula.event_details[3] = party(**fields)


def _occurrences_only(aula: FakeAula) -> None:
    _event(aula, can_answer_for_series=False)


def _nothing(_: FakeAula) -> None:
    return None


def _plan(**fields: Any) -> dict[str, Any]:
    return {"child_id": CHILD.id, **PLANNED, **fields}


def _answer(days: list[dict[str, Any]]) -> dict[str, Any]:
    return {"child_id": CHILD.id, "vacation_request_id": 1, "days": days}


def _coming(day: str, entry: str | None, leave: str | None) -> dict[str, Any]:
    return {"date": day, "is_coming": True, "entry": entry, "exit": leave}


REFUSALS: list[tuple[Any, str, dict[str, Any], str, dict[str, str]]] = [
    (_nothing, "plan/save", _plan(exit_type=None), "plan_field_missing", {"field": "exit_type"}),
    (_nothing, "plan/save", _plan(exit=None), "plan_field_missing", {"field": "exit"}),
    (_nothing, "plan/save", _plan(exit_with="  "), "plan_field_missing", {"field": "exit_with"}),
    (_nothing, "plan/save", _plan(exit_with=" L "), "pickup_name_length", {"min": "2", "max": "100"}),
    (_nothing, "plan/save", _plan(exit_with="x" * 101), "pickup_name_length", {"min": "2", "max": "100"}),
    (_nothing, "plan/save", _plan(exit_type="go_home_with", exit_with=None), "plan_field_missing", {"field": "exit_with"}),
    (_nothing, "plan/save", _plan(exit_type="go_home_with", exit_with="Dan Sample"), "plan_go_home_with_unknown", {"name": "Dan Sample"}),
    (_nothing, "plan/save", {**_plan(), **SELF, "self_decider_start": None}, "plan_field_missing", {"field": "self_decider_start"}),
    (_nothing, "plan/save", {**_plan(), **SELF, "self_decider_end": None}, "plan_field_missing", {"field": "self_decider_end"}),
    (
        _nothing,
        "plan/save",
        {**_plan(), **SELF, "self_decider_start": "15:00", "self_decider_end": "14:00"},
        "plan_times_order",
        {"first": "self_decider_start", "then": "self_decider_end", "date": WEDNESDAY},
    ),
    (_nothing, "plan/save", _plan(entry=None), "plan_field_missing", {"field": "entry"}),
    (_nothing, "plan/save", _plan(entry="16:00"), "plan_times_order", {"first": "entry", "then": "exit", "date": WEDNESDAY}),
    (
        _nothing,
        "plan/save",
        {**_plan(), **SELF, "entry": "14:30"},
        "plan_times_order",
        {"first": "entry", "then": "self_decider_start", "date": WEDNESDAY},
    ),
    (_hours, "plan/save", _plan(entry="06:29"), "plan_outside_hours", {"open": "06:30", "close": "17:00", "field": "entry", "date": WEDNESDAY}),
    (_spare, "plan/save", _plan(spare_time={"start": None, "end": "15:00"}), "plan_field_missing", {"field": "spare_time"}),
    (_spare, "plan/save", _plan(spare_time={"end": "15:00"}), "plan_field_missing", {"field": "spare_time"}),
    (
        _spare,
        "plan/save",
        _plan(spare_time={"start": "15:00", "end": "14:00"}),
        "plan_times_order",
        {"first": "spare_time.start", "then": "spare_time.end", "date": WEDNESDAY},
    ),
    (_nothing, "plan/save", _plan(repeat="weekly", repeat_end=WEDNESDAY), "plan_repeat_end", {"reason": "before_day", "day": "2026-12-31"}),
    (_nothing, "plan/save", _plan(repeat="weekly", repeat_end="2027-12-30"), "plan_repeat_end", {"reason": "too_far", "day": "2027-12-29"}),
    (_plans, "plan/save", _plan(), "plan_field_missing", {"field": "scope"}),
    (_nothing, "pickup/create", {"child_ids": [CHILD.id], "name": " L "}, "pickup_name_length", {"min": "2", "max": "100"}),
    (_nothing, "vacation/create", {"child_ids": [CHILD.id], "start": "2026-12-27", "end": "2026-12-29"}, "vacation_period", {"reason": "start_past"}),
    (_nothing, "vacation/create", {"child_ids": [CHILD.id], "start": "2027-02-15", "end": "2027-02-15"}, "vacation_period", {"reason": "end_before_start"}),
    (_nothing, "vacation/create", {"child_ids": [CHILD.id], "start": "2027-02-15", "end": "2028-02-17"}, "vacation_period", {"reason": "end_too_far"}),
    (_request, "vacation_request/answer", _answer(_away(*WEEK[:4])), "vacation_request_day_unanswered", {"date": "2027-02-19"}),
    (
        _request,
        "vacation_request/answer",
        _answer([_coming(WEEK[0], "08:00", None), *_away(*WEEK[1:])]),
        "vacation_request_times_missing",
        {"date": WEEK[0]},
    ),
    (
        _request,
        "vacation_request/answer",
        _answer([_coming(WEEK[0], "15:00", "08:00"), *_away(*WEEK[1:])]),
        "plan_times_order",
        {"first": "entry", "then": "exit", "date": WEEK[0]},
    ),
    (
        _request_hours,
        "vacation_request/answer",
        _answer([_coming(WEEK[0], "06:00", "15:00"), *_away(*WEEK[1:])]),
        "plan_outside_hours",
        {"open": "06:30", "close": "17:00", "field": "entry", "date": WEEK[0]},
    ),
    (_request_closed, "vacation_request/answer", _answer(_away(*WEEK)), "vacation_request_day_locked", {"date": WEEK[2], "reason": "closed"}),
    (_deadline, "vacation_request/answer", _answer(_away(*WEEK)), "vacation_request_day_locked", {"date": WEEK[0], "reason": "deadline"}),
    (_occurrences_only, "event/answer", {"event_id": 3, "answer": "declined"}, "event_answer_scope_missing", {}),
    (_event, "event/answer", {"event_id": 3, "answer": "accepted", "adult_count": 0, "child_count": 0}, "event_participants_none", {}),
    (_event, "event/answer", {"event_id": 3, "answer": "accepted", "adult_count": 20, "child_count": 2}, "event_participants_too_many", {"room": "21"}),
]
"""Each refusal of a change a client would otherwise check itself: what Aula holds, the command,
what it is sent with, and the key and placeholders it is refused with."""


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> MockHAClientWebSocket:
    """A websocket client, connected before a test moves the clock on."""
    assert await async_setup_component(hass, "calendar", {})
    return await hass_ws_client(hass)


def _entry_id(hass: HomeAssistant) -> str:
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


async def _ask(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, key: str, **fields: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": f"aula_connect/{command}", "entry_id": _entry_id(hass), "request_key": key, **fields})
    return await client.receive_json()


async def _result(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, key: str, **fields: Any) -> Any:
    answer = await _ask(client, hass, command, key, **fields)
    assert answer["success"], answer
    return answer["result"]


async def _error(client: MockHAClientWebSocket, hass: HomeAssistant, command: str, key: str, **fields: Any) -> dict[str, Any]:
    answer = await _ask(client, hass, command, key, **fields)
    assert not answer["success"], answer
    return answer["error"]


async def _status(client: MockHAClientWebSocket, key: str) -> str:
    await client.send_json_auto_id({"type": "aula_connect/request/get", "request_key": key, "age": 1})
    answer = await client.receive_json()
    assert answer["success"], answer
    return answer["result"]["status"]


@pytest.mark.parametrize(("given", "command", "fields", "key", "placeholders"), REFUSALS)
async def test_each_client_check_has_a_refusal_before_sending(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    given: Any,
    command: str,
    fields: dict[str, Any],
    key: str,
    placeholders: dict[str, str],
) -> None:
    given(aula)
    await set_up(hass, freezer)
    error = await _error(client, hass, command, "refused-1", **fields)
    assert (error["code"], error["translation_key"], error["translation_placeholders"]) == ("service_validation_error", key, placeholders)
    assert aula.writes == []
    assert await _status(client, "refused-1") == "failed"


def test_every_refusal_of_the_api_is_tested_before_sending() -> None:
    keys = {
        "plan_field_missing", "plan_times_order", "plan_outside_hours", "plan_repeat_end", "pickup_name_length", "plan_go_home_with_unknown",
        "vacation_request_day_unanswered", "vacation_request_times_missing", "vacation_request_day_locked", "event_answer_scope_missing",
        "event_participants_none", "event_participants_too_many", "vacation_period",
    }
    assert {key for *_, key, _ in REFUSALS} == keys
    fields = {placeholders["field"] for *_, key, placeholders in REFUSALS if key == "plan_field_missing"}
    assert fields == {"exit_type", "exit", "exit_with", "entry", "self_decider_start", "self_decider_end", "spare_time", "scope"}


def _raised(tree: ast.AST) -> list[tuple[str, int, str, set[str] | None]]:
    """Each error made in `tree` with a translation key it names: the key, or the start of one
    formed, with `*` after it, and the names of the placeholders, None where they are not written
    out. A vacation request's refusal carries its date and the names given to it."""
    found = list[tuple[str, int, str, set[str] | None]]()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or not node.args:
            continue
        first = node.args[0]
        if node.func.id == "_request_refusal":
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.append((first.value, node.lineno, "RefusedError", {"date", *(word.arg for word in node.keywords if word.arg is not None)}))
            continue
        if not node.func.id.endswith("Error"):
            continue
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            key = first.value
        elif isinstance(first, ast.JoinedStr) and isinstance(start := first.values[0], ast.Constant):
            key = f"{start.value}*"
        else:
            continue
        given = node.args[2] if len(node.args) > 2 else next((word.value for word in node.keywords if word.arg == "placeholders"), None)
        names: set[str] | None = set()
        if isinstance(given, ast.Dict):
            names = {name.value for name in given.keys if isinstance(name, ast.Constant) and isinstance(name.value, str)}
        elif given is not None:
            names = None
        found.append((key, node.lineno, node.func.id, names))
    return found


def test_every_raise_of_a_key_carries_exactly_its_placeholders() -> None:
    declared: dict[str, dict[str, str]] = CONTRACT["placeholders"]
    checked = set[str]()
    for path in sorted((ROOT / "custom_components" / DOMAIN).glob("*.py")):
        for key, line, kind, names in _raised(ast.parse(Path(path).read_text("utf-8"))):
            keys = [name for name in declared if name.startswith(key[:-1])] if key.endswith("*") else [key]
            for each in keys:
                if each not in declared or kind == "KeptError":
                    continue
                checked.add(each)
                if names is not None:
                    assert names == set(declared[each]), f"{path.name}:{line} {each} carries {sorted(names)}, not {sorted(declared[each])}"
    assert {key for *_, key, _ in REFUSALS} | {"plan_day_past"} <= checked


def test_a_raise_whose_placeholders_differ_from_its_keys_is_caught() -> None:
    code = (
        'RefusedError("vacation_period", "x", {"why": y})\nRefusedError(f"plan_day_{z}", "x", {"date": d})\nRefusedError("a", "b", given)\nf(1)\n'
        '_request_refusal("vacation_request_day_locked", "x", d, why=w)\n_request_refusal(key, "x", d)'
    )
    assert _raised(ast.parse(code)) == [
        ("vacation_period", 1, "RefusedError", {"why"}),
        ("plan_day_*", 2, "RefusedError", {"date"}),
        ("a", 3, "RefusedError", None),
        ("vacation_request_day_locked", 5, "RefusedError", {"date", "why"}),
    ]


async def test_picked_up_by_save_adds_a_new_name_and_go_home_with_refuses_an_unknown_one(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    assert await _result(client, hass, "plan/save", "new", **_plan(exit_with="  Farmor ")) == {"after_error": False}
    [(added, (children, name)), (saved, (_, change))] = aula.writes
    assert (added, children, name, saved, change.exit_with) == ("add_pickup_name", [CHILD.id], "Farmor", "save_presence_plan", "Farmor")
    aula.writes.clear()
    for known in ("Pat Example (Mor)", "kim  SAMPLE", "farmor"):
        await _result(client, hass, "plan/save", f"known-{known}", **_plan(exit_with=known))
    assert [method for method, _ in aula.writes] == ["save_presence_plan"] * 3
    aula.writes.clear()
    await _result(client, hass, "plan/save", "with", **_plan(exit_type="go_home_with", exit_with="bo  sample"))
    [(_, (_, change))] = aula.writes
    assert (change.activity_type, change.exit_with) == (AulaPresenceActivityType.GO_HOME_WITH, "Bo Sample (3A)")
    aula.writes.clear()
    error = await _error(client, hass, "plan/save", "unknown", **_plan(exit_type="go_home_with", exit_with="Farmor"))
    assert (error["translation_key"], error["translation_placeholders"]) == ("plan_go_home_with_unknown", {"name": "Farmor"})
    assert aula.writes == []


def test_one_who_collects_is_named_as_aula_names_them_where_one_alone_matches() -> None:
    pickup = AulaPickupResponsibles(
        11,
        [AulaRelatedPerson("Pat Example", "Mor", 21), AulaRelatedPerson("Lu Example", None, 22), AulaRelatedPerson("Bo Twin", "Far", 23)],
        [AulaPickupSuggestion(31, "Kim Sample", 11), AulaPickupSuggestion(32, "Bo Twin", 11)],
    )
    names = ("pat  example", "Pat Example (Far)", "lu example", "KIM sample", "Bo Twin", "Farmor")
    assert [picking_up(name, pickup) for name in names] == ["Pat Example (Mor)", "Pat Example (Mor)", "Lu Example", "Kim Sample", None, None]


async def test_picked_up_by_a_guardian_named_alone_is_sent_as_aula_names_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    await _result(client, hass, "plan/save", "guardian", **_plan(exit_with="pat example"))
    await _result(client, hass, "plan/save", "saved", **_plan(exit_with="kim  SAMPLE"))
    assert [(method, args[1].exit_with) for method, args in aula.writes] == [
        ("save_presence_plan", "Pat Example (Mor)"),
        ("save_presence_plan", "Kim Sample"),
    ]


def test_a_child_to_go_home_with_is_named_by_its_group_where_two_share_a_name() -> None:
    listed = [AulaGoHomeWithChild("Bo Sample", "3A"), AulaGoHomeWithChild("Bo Sample", "5B"), AulaGoHomeWithChild("Cy Sample", "2C")]
    assert [going_with(name, listed) for name in ("bo sample (5b)", "Bo  Sample (3A)", "cy sample", "Bo Sample", "Bo Sample (9Z)")] == [
        listed[1], listed[0], listed[2], None, None
    ]


async def test_a_child_to_go_home_with_of_a_shared_name_is_sent_as_named_or_refused(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.go_home_with = [AulaGoHomeWithChild("Bo Sample", "3A"), AulaGoHomeWithChild("Bo Sample", "5B")]
    await set_up(hass, freezer)
    await _result(client, hass, "plan/save", "group", **_plan(exit_type="go_home_with", exit_with="Bo Sample (5B)"))
    [(_, (_, change))] = aula.writes
    assert change.exit_with == "Bo Sample (5B)"
    aula.writes.clear()
    error = await _error(client, hass, "plan/save", "either", **_plan(exit_type="go_home_with", exit_with="Bo Sample"))
    assert (error["translation_key"], error["translation_placeholders"]) == ("plan_go_home_with_unknown", {"name": "Bo Sample"})
    assert aula.writes == []


async def test_a_new_name_aula_did_not_confirm_is_read_back_by_the_plan(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    aula.failing = {"add_pickup_name": False}
    assert (await _error(client, hass, "plan/save", "new", **_plan(exit_with="Farmor")))["code"] == "not_done"
    assert [method for method, _ in aula.writes] == ["add_pickup_name"]


@pytest.mark.parametrize("kind", ["general_opening_hours", "specific_opening_hours"])
async def test_bounds_are_general_or_specific_hours_inclusive(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, kind: str
) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType(kind), time(6, 30), time(17))]
    await set_up(hass, freezer)
    for key, plan in (("early", {"entry": "06:29"}), ("late", {"exit": "17:01"}), ("self", {**SELF, "self_decider_end": "17:01"})):
        error = await _error(client, hass, "plan/save", key, **_plan(**plan))
        assert error["translation_key"] == "plan_outside_hours", key
    for key, plan in (("open", {"entry": "06:30", "exit": "17:00"}), ("self-edge", {**SELF, "self_decider_end": "17:00"})):
        await _result(client, hass, "plan/save", key, **_plan(**plan))
    assert len(aula.writes) == 2


async def test_default_hours_hold_no_time(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket) -> None:
    aula.opening_days = [AulaOpeningDay("S1", date(2026, 12, 30), AulaOpeningHoursType.DEFAULT_OPENING_HOURS, time(6, 30), time(17))]
    await set_up(hass, freezer)
    await _result(client, hass, "plan/save", "early", **_plan(entry="05:00"))
    assert len(aula.writes) == 1


async def test_a_single_day_of_a_series_is_saved_as_aulas_portal_saves_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.presence_plans = [SERIES]
    await set_up(hass, freezer)
    await _result(client, hass, "plan/save", "day", **_plan(scope="day", repeat="weekly", repeat_end="2027-02-01", exit="14:00"))
    [(_, (_, change))] = aula.writes
    assert (change.repeat_pattern, change.repeat_to, change.exit_time) == (AulaRepeatPattern.NEVER, date(2027, 3, 31), time(14))
    aula.presence_plans = [SERIES]
    aula.writes.clear()
    await _result(client, hass, "plan/save", "series", **_plan(scope="series", repeat="every_2_weeks", repeat_end="2027-02-01"))
    [(_, (_, change))] = aula.writes
    assert (change.repeat_pattern, change.repeat_to) == (AulaRepeatPattern.EVERY_2_WEEKS, date(2027, 1, 31))
    aula.presence_plans = []
    aula.writes.clear()
    await _result(client, hass, "plan/save", "alone", **_plan(scope="day", repeat="weekly"))
    [(_, (_, change))] = aula.writes
    assert (change.repeat_pattern, change.repeat_to) == (AulaRepeatPattern.NEVER, None)


def test_a_single_day_of_a_series_is_about_that_day_alone() -> None:
    told = about("plan/save", {"date": WEDNESDAY, "repeat": "weekly", "repeat_end": None, "scope": "day"}, {"plan_id": 5}, date(2026, 12, 28))
    assert (told["start"], told["end"], told["repeat"]) == (WEDNESDAY, "2026-12-31", "never")
    [plan, *_] = touches("plan/save", {"date": WEDNESDAY, "repeat": "weekly", "scope": "day", "child_id": CHILD.id}, {"plan_id": 5}, [CHILD.id], date(2026, 12, 28))
    assert plan["plan"] is not None and (plan["plan"]["series"], plan["plan"]["repeat"]) == (False, "never")


async def test_fields_the_institution_does_not_offer_are_left_out(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.presence_configurations = [
        AulaPresenceConfiguration(
            CHILD.id,
            {"drop_off_time": AulaPresencePermission.READABLE, "pickup_times": AulaPresencePermission.READABLE},
            pickup=True,
            self_decider=True,
            send_home=True,
        )
    ]
    await set_up(hass, freezer)
    spare = {"start": "14:00", "end": "15:00", "comment": "Fodbold"}
    await _result(client, hass, "plan/save", "times", **_plan(entry="05:00", exit=None, spare_time=spare, self_decider_start="14:00"))
    await _result(client, hass, "plan/save", "send", **_plan(exit_type="send_home", entry=None, exit_with="Kim Sample"))
    await _result(client, hass, "plan/save", "self", **{**_plan(), **SELF, "entry": None, "exit": "15:30", "exit_with": "Kim Sample"})
    changes = [change for _, (_, change) in aula.writes]
    assert changes == [
        AulaPresencePlanChange(date(2026, 12, 30), AulaPresenceActivityType.PICKED_UP_BY, exit_with="Kim Sample"),
        AulaPresencePlanChange(date(2026, 12, 30), AulaPresenceActivityType.SEND_HOME),
        AulaPresencePlanChange(date(2026, 12, 30), AulaPresenceActivityType.SELF_DECIDER, self_decider_start=time(14), self_decider_end=time(15)),
    ]


async def test_a_spare_time_activity_offered_is_sent_with_its_times(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.presence_configurations = list(SPARE)
    await set_up(hass, freezer)
    await _result(client, hass, "plan/save", "spare", **_plan(spare_time={"start": "14:00", "end": "15:00"}))
    [(_, (_, change))] = aula.writes
    assert change.spare_time_activity == AulaSpareTimeActivity(time(14), time(15), None)


async def test_an_existing_pickup_name_is_done_without_sending(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    for key, name in (("saved", " kim   SAMPLE "), ("guardian", "Pat Example")):
        assert await _result(client, hass, "pickup/create", key, child_ids=[CHILD.id], name=name) == {"after_error": False}
        assert await _status(client, key) == "done"
    assert aula.writes == []
    await _result(client, hass, "pickup/create", "new", child_ids=[CHILD.id], name=" Farmor ")
    assert aula.writes == [("add_pickup_name", ([CHILD.id], "Farmor"))]


@pytest.mark.parametrize(
    ("start", "end", "reason"),
    [
        ("2026-12-27", "2026-12-29", "start_past"),
        ("2027-02-15", "2027-02-15", "end_before_start"),
        ("2027-02-15", "2027-02-14", "end_before_start"),
        ("2027-02-15", "2028-02-17", "end_too_far"),
        ("2028-02-29", "2029-03-02", "end_too_far"),
        ("2026-12-28", "2026-12-29", None),
        ("2027-02-15", "2028-02-16", None),
        ("2028-02-29", "2029-03-01", None),
    ],
)
async def test_vacation_period_reasons(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, start: str, end: str, reason: str | None
) -> None:
    await set_up(hass, freezer)
    answer = await _ask(client, hass, "vacation/create", "vacation", child_ids=[CHILD.id], start=start, end=end)
    if reason is None:
        assert answer["success"], answer
        assert [method for method, _ in aula.writes] == ["add_vacation"]
        return
    assert (answer["error"]["translation_key"], answer["error"]["translation_placeholders"]) == ("vacation_period", {"reason": reason})
    assert aula.writes == []


async def test_event_participants_refusals(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    aula.event_details[3] = party()
    await set_up(hass, freezer)
    error = await _error(client, hass, "event/answer", "none", event_id=3, answer="accepted", occurrence=None)
    assert error["translation_key"] == "event_participants_none"
    error = await _error(client, hass, "event/answer", "many", event_id=3, answer="accepted", adult_count=20, child_count=2)
    assert (error["translation_key"], error["translation_placeholders"]) == ("event_participants_too_many", {"room": "21"})
    assert aula.writes == []
    await _result(client, hass, "event/answer", "room", event_id=3, answer="accepted", adult_count=20, child_count=1)
    await _result(client, hass, "event/answer", "away", event_id=3, answer="declined")
    aula.event_details[3] = party(max_participants=0)
    await _result(client, hass, "event/answer", "open", event_id=3, answer="accepted", adult_count=20, child_count=20)
    aula.event_details[3] = party(asks_participants=False)
    await _result(client, hass, "event/answer", "uncounted", event_id=3, answer="accepted")
    assert [method for method, _ in aula.writes] == ["answer_event"] * 4


def test_a_meeting_or_an_event_the_guardian_is_not_invited_to_is_left_to_the_librarys_rules() -> None:
    series = party(can_answer_for_series=False)
    [invited] = series.invitations
    assert check_event_answer(replace(series, has_time_slots=True), invited, "accepted", None, 0, 0) is None
    assert check_event_answer(series, None, "accepted", None, 0, 0) is None


async def test_an_event_aula_does_not_tell_of_is_not_found_before_its_answer_is_sent(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    await set_up(hass, freezer)
    error = await _error(client, hass, "event/answer", "gone", event_id=3, answer="accepted")
    assert (error["code"], error["translation_key"]) == ("not_found", "event_not_found")
    assert aula.writes == []


async def test_a_vacation_request_answered_whole_is_sent_with_the_times_where_asked(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket
) -> None:
    _request_hours(aula)
    await set_up(hass, freezer)
    days = [_coming(WEEK[0], "06:30", "17:00"), *_away(*WEEK[1:])]
    await _result(client, hass, "vacation_request/answer", "whole", **_answer(days))
    [(_, (_, sent, _))] = aula.writes
    assert sent[0] == AulaVacationDay(date(2027, 2, 15), True, time(6, 30), time(17))
