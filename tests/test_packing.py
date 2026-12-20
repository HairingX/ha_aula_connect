"""Tests of the standard of what to bring and its changes, worked out into what a child brings on a day."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from custom_components.aula_connect.packing import (
    Change,
    Lesson,
    Rule,
    Thing,
    covering,
    day_pack,
    ends,
    kept,
    last_day,
    named_things,
    standard_applied,
    standard_from_options,
    standard_things,
    subject_key,
    used_things,
)

ALMA = 11
BO = 12
MONDAY = date(2026, 11, 2)


def rule(subject: str, *items: str, reach: str = "all", children: list[int] | None = None, rule_id: str = "r") -> Rule:
    return {"id": rule_id, "where": {"kind": "subject", "name": subject}, "things": list(items), "reach": reach, "children": children or []}


def holder(name: str, *held: str, reach: str = "all", children: list[int] | None = None) -> Rule:
    return {"id": "h", "where": {"kind": "thing", "name": name}, "things": list(held), "reach": reach, "children": children or []}


def daily(*items: str, reach: str = "all", children: list[int] | None = None) -> Rule:
    return {"id": "d", "where": {"kind": "day", "name": None}, "things": list(items), "reach": reach, "children": children or []}


def change(
    kind: str,
    start: str,
    end: str | None,
    where: tuple[str, str | None],
    thing: str | None = None,
    replaces: str | None = None,
    children: list[int] | None = None,
    created: str = "2026-10-01T08:00:00+00:00",
    change_id: str = "c",
) -> Change:
    return {
        "id": change_id,
        "children": [ALMA] if children is None else children,
        "from": start,
        "to": end,
        "kind": kind,
        "where": {"kind": where[0], "name": where[1]},
        "thing": thing,
        "replaces": replaces,
        "author": None,
        "created": created,
    }


def names(things: list[Thing], rules: list[Rule], changes: list[Change], day: date, *titles: str, child: int = ALMA) -> list[str]:
    return [item["name"] for item in day_pack(things, rules, changes, child, day, [Lesson(title, "normal") for title in titles])]


def test_the_rules_of_the_days_subjects_say_what_to_bring_in_the_timetables_order() -> None:
    rules = [rule("Svømning", "Badetøj"), rule("Idræt", "Idrætstøj", "Håndklæde"), rule("Musik", "Fløjte")]
    assert names([], rules, [], MONDAY, "Idræt", "Dansk", "Svømning") == ["Idrætstøj", "Håndklæde", "Badetøj"]


def test_a_rule_matches_a_subject_by_any_of_its_names() -> None:
    assert subject_key("IDR") == subject_key("3.B IDR") == subject_key("Idræt") == subject_key(" (6.A) ID")
    assert subject_key("Natur/teknologi") == subject_key("N/T")
    assert subject_key("Skak") != subject_key("Idræt")
    assert names([], [rule("Idræt", "Idrætstøj")], [], MONDAY, "3.B IDR") == ["Idrætstøj"]


def test_a_cancelled_lesson_brings_nothing_and_one_of_a_status_not_known_is_held() -> None:
    lessons = [Lesson("Idræt", "cancelled"), Lesson("Musik", "normal"), Lesson("Svømning", "Aflyst")]
    pack = day_pack([], [rule("Idræt", "Idrætstøj"), rule("Musik", "Fløjte"), rule("Svømning", "Badetøj")], [], ALMA, MONDAY, lessons)
    assert [item["name"] for item in pack] == ["Fløjte", "Badetøj"]


def test_a_rule_is_for_every_child_only_some_or_all_but_some() -> None:
    rules = [rule("Idræt", "Idrætstøj"), rule("Idræt", "Bodysuit", reach="only", children=[BO]), rule("Idræt", "Voks", reach="except", children=[BO])]
    assert names([], rules, [], MONDAY, "Idræt", child=ALMA) == ["Idrætstøj", "Voks"]
    assert names([], rules, [], MONDAY, "Idræt", child=BO) == ["Idrætstøj", "Bodysuit"]


def test_a_thing_brought_for_two_subjects_is_shown_once_with_the_first() -> None:
    pack = day_pack([], [rule("Idræt", "Vand"), rule("Musik", "vand ")], [], ALMA, MONDAY, [Lesson("Musik", "normal"), Lesson("Idræt", "normal")])
    assert [(item["name"], item["subject"]) for item in pack] == [("vand", "Musik")]


def test_a_thing_is_named_and_shown_with_its_icon_as_the_things_have_it_wherever_it_is_brought() -> None:
    things: list[Thing] = [{"name": "Idrætstaske", "icon": "mdi:bag-personal"}, {"name": "Vand", "icon": None}]
    [bag, water] = day_pack(things, [rule("Idræt", "idrætstaske", "VAND")], [], ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert (bag["name"], bag["icon"], water["name"], water["icon"]) == ("Idrætstaske", "mdi:bag-personal", "Vand", None)
    added = [change("add", "2026-11-02", "2026-11-02", ("day", None), thing="IDRÆTSTASKE")]
    [bag] = day_pack(things, [], added, ALMA, MONDAY, [Lesson("Dansk", "normal")])
    assert (bag["name"], bag["icon"]) == ("Idrætstaske", "mdi:bag-personal")


def test_a_thing_shows_what_it_holds_for_the_child_one_level_deep() -> None:
    things: list[Thing] = [{"name": "Håndklæde", "icon": "mdi:shower-head"}, {"name": "Idrætstaske", "icon": "mdi:bag-personal"}]
    rules = [
        rule("Idræt", "idrætstaske"),
        holder("Håndklæde", "Klemme"),
        holder("Idrætstaske", "håndklæde"),
        holder("Idrætstaske", "Voks", reach="except", children=[BO]),
        holder("idrætstaske", "Hårelastik", reach="only", children=[BO]),
        holder("Idrætstaske", "Håndklæde"),
    ]
    [bag] = day_pack(things, rules, [], ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert bag == {
        "name": "Idrætstaske",
        "key": "idrætstaske",
        "icon": "mdi:bag-personal",
        "subject": "Idræt",
        "subject_key": "idræt",
        "contents": [{"name": "Håndklæde", "icon": "mdi:shower-head"}, {"name": "Voks", "icon": None}],
        "changed": False,
        "change_ids": [],
    }
    [bag] = day_pack(things, rules, [], BO, MONDAY, [Lesson("Idræt", "normal")])
    assert [content["name"] for content in bag["contents"]] == ["Håndklæde", "Hårelastik"]
    [plain] = day_pack(things, [rule("Idræt", "Bold")], [], BO, MONDAY, [Lesson("Idræt", "normal")])
    assert plain == {"name": "Bold", "key": "bold", "icon": None, "subject": "Idræt", "subject_key": "idræt", "contents": [], "changed": False, "change_ids": []}


def test_a_thing_reached_from_itself_at_any_depth_is_left_out() -> None:
    rules = [
        rule("Idræt", "Taske"),
        holder("Taske", "Pung", "Taske", "Tørklæde"),
        holder("Pung", "Lomme"),
        holder("Lomme", "Taske"),
        holder("Tørklæde", "Kam", "Hue"),
        holder("Hue", "Kam"),
    ]
    [bag] = day_pack([], rules, [], ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert [content["name"] for content in bag["contents"]] == ["Tørklæde"]


def test_the_standard_brings_its_days_things_after_the_subjects_on_a_day_with_lessons_held() -> None:
    rules = [daily("Madpakke", "Frugt"), rule("Idræt", "Sko"), daily("Bodysuit", reach="only", children=[BO])]
    pack = day_pack([], rules, [], ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert [(item["name"], item["subject"], item["changed"]) for item in pack] == [("Sko", "Idræt", False), ("Madpakke", None, False), ("Frugt", None, False)]
    assert names([], rules, [], MONDAY) == []
    assert names([], rules, [], MONDAY, "Dansk", child=BO) == ["Madpakke", "Frugt", "Bodysuit"]


def test_a_change_of_the_day_replaces_or_removes_a_thing_the_standard_brings_every_day() -> None:
    rules = [daily("Madpakke", "Frugt")]
    changes = [
        change("replace", "2026-11-02", "2026-11-02", ("day", None), thing="Kagemand", replaces="madpakke", change_id="1"),
        change("remove", "2026-11-02", "2026-11-02", ("day", None), replaces="Frugt", change_id="2"),
    ]
    pack = day_pack([], rules, changes, ALMA, MONDAY, [Lesson("Dansk", "normal")])
    assert [(item["name"], item["changed"]) for item in pack] == [("Kagemand", True)]
    assert names([], rules, changes, date(2026, 11, 3), "Dansk") == ["Madpakke", "Frugt"]


def test_a_change_puts_one_thing_in_place_of_another_on_its_days_only() -> None:
    rules = [rule("Idræt", "Sko", "Vand")]
    instead = [change("replace", "2026-11-02", "2026-11-02", ("subject", "IDR"), thing="Udesko", replaces="sko")]
    pack = day_pack([], rules, instead, ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert [(item["name"], item["changed"]) for item in pack] == [("Udesko", True), ("Vand", False)]
    assert names([], rules, instead, date(2026, 11, 3), "Idræt") == ["Sko", "Vand"]
    assert names([], rules, instead, MONDAY, "Idræt", child=BO) == ["Sko", "Vand"]


def test_a_change_for_one_day_inside_one_until_further_notice_wins_for_its_own_day_only() -> None:
    rules = [rule("Idræt", "Sko")]
    changes = [
        change("replace", "2026-11-01", None, ("day", None), thing="Indesko", replaces="Sko"),
        change("replace", "2026-11-06", "2026-11-06", ("day", None), thing="Udesko", replaces="Sko", created="2026-09-01T08:00:00+00:00"),
    ]
    assert names([], rules, changes, date(2026, 11, 5), "Idræt") == ["Indesko"]
    assert names([], rules, changes, date(2026, 11, 6), "Idræt") == ["Udesko"]
    assert names([], rules, changes, date(2026, 11, 9), "Idræt") == ["Indesko"]


def test_of_two_changes_starting_the_same_day_the_one_made_last_wins() -> None:
    rules = [rule("Idræt", "Sko")]
    first = change("replace", "2026-11-02", None, ("subject", "Idræt"), thing="Indesko", replaces="Sko", created="2026-10-02T08:00:00+00:00")
    second = change("remove", "2026-11-02", None, ("subject", "Idræt"), replaces="Sko", created="2026-10-01T08:00:00+00:00")
    assert names([], rules, [first, second], MONDAY, "Idræt") == ["Indesko"]
    assert names([], rules, [second, first], MONDAY, "Idræt") == ["Indesko"]
    third = change("add", "2026-11-02", None, ("subject", "Idræt"), thing="sko", created="2026-10-03T08:00:00+00:00")
    assert names([], rules, [first, third], MONDAY, "Idræt") == ["Sko"]


def test_of_a_subjects_change_and_the_days_the_later_decides_the_subjects_thing() -> None:
    rules = [rule("Idræt", "Sko")]
    subject = change("replace", "2026-11-01", None, ("subject", "Idræt"), thing="Indesko", replaces="Sko")
    day = change("remove", "2026-11-02", "2026-11-02", ("day", None), replaces="Sko")
    assert names([], rules, [subject, day], MONDAY, "Idræt") == []
    assert names([], rules, [subject, day], date(2026, 11, 3), "Idræt") == ["Indesko"]


def test_a_change_adds_to_and_removes_from_what_a_thing_holds() -> None:
    things: list[Thing] = [{"name": "Hue", "icon": "mdi:hat"}]
    changes = [
        change("remove", "2026-11-02", None, ("thing", "taske"), replaces="Voks", change_id="1"),
        change("add", "2026-11-02", None, ("thing", "Taske"), thing="hue", change_id="2"),
        change("add", "2026-11-02", None, ("thing", "Taske"), thing="Kam", change_id="3"),
        change("add", "2026-11-02", None, ("thing", "Taske"), thing="Taske", change_id="4"),
        change("replace", "2026-11-02", None, ("thing", "Taske"), thing="Børste", replaces="Kam", children=[BO], change_id="5"),
        change("remove", "2026-11-02", None, ("thing", "Pose"), replaces="Kam", change_id="6"),
    ]
    rules = [rule("Idræt", "Taske", "Pose"), holder("Taske", "Voks", "Kam")]
    bag, pouch = day_pack(things, rules, changes, ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert (bag["contents"], bag["changed"]) == ([{"name": "Kam", "icon": None}, {"name": "Hue", "icon": "mdi:hat"}], True)
    assert (pouch["name"], pouch["changed"]) == ("Pose", False)
    [bag, _] = day_pack(things, rules, changes, BO, MONDAY, [Lesson("Idræt", "normal")])
    assert [content["name"] for content in bag["contents"]] == ["Voks", "Børste"]
    [bag, _] = day_pack(things, rules, changes, ALMA, date(2026, 11, 1), [Lesson("Idræt", "normal")])
    assert bag["changed"] is False


def test_a_change_adds_to_a_subject_only_on_the_days_it_is_on_the_timetable() -> None:
    added = [change("add", "2026-11-01", None, ("subject", "Svømning"), thing="Badehætte")]
    pack = day_pack([], [rule("Svømning", "Badetøj")], added, ALMA, MONDAY, [Lesson("SVØ", "normal")])
    assert [(item["name"], item["subject"], item["changed"]) for item in pack] == [("Badetøj", "SVØ", False), ("Badehætte", "SVØ", True)]
    assert names([], [], added, MONDAY, "Idræt") == []


def test_the_days_own_additions_come_on_a_day_with_lessons_or_made_for_that_day_alone() -> None:
    lunch = change("add", "2026-11-01", None, ("day", None), thing="Madpakke", change_id="1")
    trip = change("add", "2026-11-07", "2026-11-07", ("day", None), thing="Regntøj", change_id="2")
    pack = day_pack([], [rule("Idræt", "Sko")], [lunch, trip], ALMA, MONDAY, [Lesson("Idræt", "normal")])
    assert [(item["name"], item["subject"], item["changed"]) for item in pack] == [("Sko", "Idræt", False), ("Madpakke", None, True)]
    assert names([], [], [lunch, trip], date(2026, 11, 7)) == ["Regntøj"]
    assert names([], [], [lunch, trip], date(2026, 11, 8)) == []


def test_an_open_ended_change_ends_the_day_before_a_later_one_of_its_part_takes_over_for_the_child() -> None:
    indoor = change("replace", "2026-11-01", None, ("subject", "Idræt"), thing="Indesko", replaces="Sko", children=[ALMA, BO], change_id="1")
    friday = change("replace", "2026-11-06", "2026-11-06", ("subject", "IDR"), thing="Udesko", replaces="Sko", change_id="2")
    outdoor = change("replace", "2026-12-01", None, ("subject", "IDR"), thing="Udesko", replaces="sko", change_id="3")
    other = change("add", "2026-11-15", None, ("subject", "Idræt"), thing="Vand", change_id="4")
    changes = [indoor, friday, outdoor, other]
    assert ends(changes, indoor, ALMA) == date(2026, 11, 30)
    assert ends(changes, indoor, BO) is None
    assert ends(changes, friday, ALMA) == date(2026, 11, 6)
    assert last_day(changes, indoor) is None
    assert last_day([indoor, friday, outdoor], friday) == date(2026, 11, 6)
    both = change("replace", "2026-12-01", None, ("subject", "Idræt"), thing="Udesko", replaces="Sko", children=[BO], change_id="5")
    assert last_day([*changes, both], indoor) == date(2026, 11, 30)
    same_day = change("remove", "2026-11-01", None, ("subject", "Idræt"), replaces="Sko", created="2026-10-02T08:00:00+00:00", change_id="6")
    assert ends([indoor, same_day], indoor, ALMA) == date(2026, 10, 31)
    back = change("add", "2026-11-15", None, ("subject", "Idræt"), thing="Sko", change_id="7")
    assert ends([indoor, back], indoor, ALMA) == date(2026, 11, 14)


def test_a_change_is_kept_until_14_days_after_its_last_day() -> None:
    dated = change("add", "2026-11-02", "2026-11-06", ("day", None), thing="Madpakke", change_id="1")
    open_ended = change("add", "2026-01-01", None, ("day", None), thing="Frugt", change_id="2")
    taken_over = change("remove", "2026-01-01", None, ("subject", "Idræt"), replaces="Sko", change_id="3")
    later = change("add", "2026-11-01", None, ("subject", "Idræt"), thing="Sko", change_id="4")
    changes = [dated, open_ended, taken_over, later]
    assert kept(changes, date(2026, 11, 14)) == changes
    assert kept(changes, date(2026, 11, 20)) == [dated, open_ended, later]
    assert kept(changes, date(2026, 11, 21)) == [open_ended, later]


def test_the_changes_covering_a_period_are_those_for_the_child_that_can_apply_in_it() -> None:
    before = change("add", "2026-10-01", "2026-10-31", ("day", None), thing="A", change_id="1")
    inside = change("add", "2026-11-03", "2026-11-03", ("day", None), thing="B", change_id="2")
    after = change("add", "2026-11-09", None, ("day", None), thing="C", change_id="3")
    open_ended = change("add", "2026-10-01", None, ("day", None), thing="D", change_id="4")
    other_child = change("add", "2026-11-03", None, ("day", None), thing="E", children=[BO], change_id="5")
    changes = [before, inside, after, open_ended, other_child]
    assert covering(changes, ALMA, MONDAY, date(2026, 11, 8)) == [inside, open_ended]
    taken_over = change("remove", "2026-10-01", None, ("subject", "Idræt"), replaces="Sko", change_id="6")
    later = change("add", "2026-11-01", None, ("subject", "Idræt"), thing="Sko", change_id="7")
    assert covering([taken_over, later], ALMA, MONDAY, date(2026, 11, 8)) == [later]


def _without_ids(rules: list[Rule]) -> list[dict[str, Any]]:
    return [{name: value for name, value in each.items() if name != "id"} for each in rules]


def test_the_standard_kept_in_the_options_becomes_its_things_and_rules_without_text() -> None:
    things: list[dict[str, Any]] = [
        {
            "name": "Idrætstaske",
            "icon": "mdi:bag-personal",
            "text": "Pakkes aftenen før.",
            "contents": [
                {"thing": "Håndklæde", "for": "only", "children": [11]},
                {"thing": "Sæbe", "for": "all", "children": []},
                {"thing": "Voks", "for": "only", "children": [11]},
            ],
        },
        {"name": "Håndklæde", "contents": []},
        {"name": " ", "contents": [{"thing": "Kam"}]},
    ]
    packing: list[dict[str, Any]] = [
        {"subject": "Idræt", "items": ["Idrætstaske", " ", "Vand"], "for": "except", "children": [12]},
        {"subject": "Musik", "items": ["Fløjte"]},
        {"subject": " ", "items": ["Fløjte"]},
        {"subject": "Dansk", "items": []},
    ]
    found_things, rules = standard_from_options(things, packing)
    assert found_things == [{"name": "Idrætstaske", "icon": "mdi:bag-personal"}, {"name": "Håndklæde", "icon": None}]
    assert _without_ids(rules) == [
        {"where": {"kind": "thing", "name": "Idrætstaske"}, "things": ["Håndklæde", "Voks"], "reach": "only", "children": [11]},
        {"where": {"kind": "thing", "name": "Idrætstaske"}, "things": ["Sæbe"], "reach": "all", "children": []},
        {"where": {"kind": "subject", "name": "Idræt"}, "things": ["Idrætstaske", "Vand"], "reach": "except", "children": [12]},
        {"where": {"kind": "subject", "name": "Musik"}, "things": ["Fløjte"], "reach": "all", "children": []},
    ]
    assert len({each["id"] for each in rules}) == 4
    assert standard_from_options([], []) == ([], [])


def test_the_standard_s_things_are_those_its_rules_name_in_the_things_order() -> None:
    things: list[Thing] = [{"name": "Hue", "icon": "mdi:hat"}, {"name": "Taske", "icon": None}, {"name": "Kam", "icon": None}, {"name": "Sko", "icon": None}]
    rules = [rule("Idræt", "sko", "Vand"), holder("TASKE", "Kam")]
    assert standard_things(things, rules) == [{"name": "Taske", "icon": None}, {"name": "Kam", "icon": None}, {"name": "Sko", "icon": None}]
    assert named_things(rules, [change("replace", "2026-11-02", None, ("thing", "Pose"), thing="Hue", replaces="Kasket")]) == {
        "sko", "vand", "taske", "kam", "pose", "hue", "kasket"
    }


def test_the_things_typed_in_the_changes_for_a_child_are_named_newest_first_once_with_their_icon() -> None:
    things: list[Thing] = [{"name": "Kostume", "icon": "mdi:party-popper"}, {"name": "Håndklæde", "icon": None}]
    changes = [
        change("add", "2026-11-02", None, ("day", None), thing="Kostume", created="2026-10-01T08:00:00+00:00"),
        change("replace", "2026-11-03", None, ("subject", "Idræt"), thing="Indesko", replaces="Sko", created="2026-10-03T08:00:00+00:00"),
        change("add", "2026-11-04", None, ("day", None), thing=" kostume ", created="2026-10-02T08:00:00+00:00"),
        change("add", "2026-11-04", None, ("day", None), thing="håndklæde", created="2026-10-04T08:00:00+00:00"),
        change("remove", "2026-11-04", None, ("day", None), replaces="Penalhus", created="2026-10-05T08:00:00+00:00"),
        change("add", "2026-11-04", None, ("day", None), thing="Madpakke", children=[BO], created="2026-10-06T08:00:00+00:00"),
    ]
    assert used_things(things, [rule("Idræt", "Håndklæde")], changes, ALMA) == [
        {"name": "Indesko", "icon": None, "last_used": "2026-10-03"},
        {"name": "Kostume", "icon": "mdi:party-popper", "last_used": "2026-10-02"},
    ]


def test_every_thing_typed_is_named_to_choose_from_again_however_many() -> None:
    changes = [change("add", "2026-11-02", None, ("day", None), thing=f"T{index}") for index in range(12)]
    assert len(used_things([], [], changes, ALMA)) == 12


def _applied(rules: list[Rule], child: int, kind: str, where: tuple[str, str | None], thing: str | None = None, replaces: str | None = None) -> list[dict[str, Any]]:
    return _without_ids(standard_applied(rules, child, kind, {"kind": where[0], "name": where[1]}, thing, replaces))


def _reach(rules: list[dict[str, Any]]) -> list[tuple[list[str], str, list[int]]]:
    return [(each["things"], each["reach"], each["children"]) for each in rules]


def test_adding_to_the_standard_for_a_child_makes_a_rule_for_it_and_merges_into_one_bringing_the_same() -> None:
    rules = [rule("Idræt", "Sko")]
    once = standard_applied(rules, ALMA, "add", {"kind": "subject", "name": "IDR"}, "Vand", None)
    assert _reach(_without_ids(once)) == [(["Sko"], "except", [ALMA]), (["Sko", "Vand"], "only", [ALMA])]
    assert (once[0]["id"], once[1]["where"]) == ("r", {"kind": "subject", "name": "IDR"}) and once[1]["id"] != "r"
    twice = standard_applied(once, BO, "add", {"kind": "subject", "name": "Idræt"}, "vand", None)
    assert _reach(_without_ids(twice)) == [(["Sko"], "except", [ALMA, BO]), (["Sko", "Vand"], "only", [ALMA, BO])]
    assert names([], twice, [], MONDAY, "Idræt", child=BO) == ["Sko", "Vand"]
    assert names([], twice, [], MONDAY, "Idræt", child=13) == ["Sko"]


def test_removing_from_the_standard_for_a_child_takes_it_out_of_the_rule_deleting_one_no_child_is_left_in() -> None:
    rules = [rule("Idræt", "Sko", reach="only", children=[ALMA])]
    assert _applied(rules, ALMA, "remove", ("subject", "Idræt"), replaces="sko") == []
    rules = [rule("Idræt", "Sko", "Vand", reach="only", children=[ALMA, BO])]
    assert _reach(_applied(rules, ALMA, "remove", ("subject", "Idræt"), replaces="Vand")) == [(["Sko", "Vand"], "only", [BO]), (["Sko"], "only", [ALMA])]


def test_a_replacement_in_the_standard_splits_the_rule_for_the_child() -> None:
    rules = [rule("Idræt", "Sko", "Vand")]
    assert _reach(_applied(rules, ALMA, "replace", ("subject", "Idræt"), thing="Indesko", replaces="SKO")) == [
        (["Sko", "Vand"], "except", [ALMA]),
        (["Indesko", "Vand"], "only", [ALMA]),
    ]
    assert _reach(_applied(rules, ALMA, "replace", ("subject", "Idræt"), thing="vand", replaces="Sko")) == [
        (["Sko", "Vand"], "except", [ALMA]),
        (["Vand"], "only", [ALMA]),
    ]


def test_a_child_whose_things_become_another_rules_joins_it() -> None:
    rules = [rule("Idræt", "Sko", rule_id="1"), rule("Idræt", "Vand", reach="only", children=[ALMA], rule_id="2")]
    assert _reach(_applied(rules, ALMA, "remove", ("subject", "Idræt"), replaces="Vand")) == [(["Sko"], "all", [])]
    rules = [rule("Idræt", "Sko", "Vand", reach="except", children=[ALMA, BO]), rule("Idræt", "Sko", reach="only", children=[ALMA, BO])]
    assert _reach(_applied(rules, ALMA, "add", ("subject", "Idræt"), thing="Vand")) == [(["Sko", "Vand"], "except", [BO]), (["Sko"], "only", [BO])]


def test_a_change_to_the_standard_that_changes_nothing_for_the_child_leaves_it_as_it_is() -> None:
    rules = [rule("Idræt", "Sko"), daily("Madpakke"), holder("Taske", "Kam")]
    for kind, where, thing, replaces in [
        ("add", ("subject", "IDR"), "sko", None),
        ("remove", ("subject", "Idræt"), None, "Vand"),
        ("replace", ("day", None), "Rugbrød", "Vand"),
        ("remove", ("thing", "Pose"), None, "Kam"),
    ]:
        assert standard_applied(rules, ALMA, kind, {"kind": where[0], "name": where[1]}, thing, replaces) == rules


def test_a_change_to_the_standard_changes_only_the_rules_of_its_part() -> None:
    rules = [rule("Idræt", "Sko"), daily("Madpakke"), holder("Taske", "Kam"), rule("Musik", "Fløjte")]
    applied = _applied(rules, ALMA, "add", ("day", None), thing="Frugt")
    assert applied == [
        *_without_ids([rules[0]]),
        {"where": {"kind": "day", "name": None}, "things": ["Madpakke"], "reach": "except", "children": [ALMA]},
        *_without_ids(rules[2:]),
        {"where": {"kind": "day", "name": None}, "things": ["Madpakke", "Frugt"], "reach": "only", "children": [ALMA]},
    ]
    assert _reach(_applied([], ALMA, "add", ("thing", "Taske"), thing="Kam")) == [(["Kam"], "only", [ALMA])]


@pytest.mark.parametrize("reach", ["all", "except"])
def test_a_child_put_back_into_a_rule_for_every_child_but_some_leaves_the_exceptions(reach: str) -> None:
    rules = [rule("Idræt", "Sko", reach=reach, children=[] if reach == "all" else [BO])]
    taken = standard_applied(rules, ALMA, "remove", {"kind": "subject", "name": "Idræt"}, None, "Sko")
    back = _applied(taken, ALMA, "add", ("subject", "Idræt"), thing="Sko")
    assert _reach(back) == [(["Sko"], reach, [] if reach == "all" else [BO])]
