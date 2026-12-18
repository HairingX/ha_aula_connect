"""Tests of the standard of what to bring and its changes, worked out into what a child brings on a day."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from custom_components.aula_connect.packing import (
    Change,
    Lesson,
    Rule,
    StandardError,
    Thing,
    covering,
    day_pack,
    ends,
    kept,
    last_day,
    parse_standard,
    rename_changes,
    rename_rules,
    rename_things,
    renamed,
    subject_key,
    used_things,
)

ALMA = 11
BO = 12
MONDAY = date(2026, 11, 2)


def rule(subject: str, *items: str, reach: str = "all", children: list[int] | None = None) -> Rule:
    return {"subject": subject, "items": list(items), "for": reach, "children": children or []}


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
    icon: str | None = None,
) -> Change:
    return {
        "icon": icon,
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
    return [item["name"] for item in day_pack(things, rules, changes, child, day, [Lesson(title, None) for title in titles])]


def test_the_rules_of_the_days_subjects_say_what_to_bring_in_the_timetables_order() -> None:
    rules = [rule("Svømning", "Badetøj"), rule("Idræt", "Idrætstøj", "Håndklæde"), rule("Musik", "Fløjte")]
    assert names([], rules, [], MONDAY, "Idræt", "Dansk", "Svømning") == ["Idrætstøj", "Håndklæde", "Badetøj"]


def test_a_rule_matches_a_subject_by_any_of_its_names() -> None:
    assert subject_key("IDR") == subject_key("3.B IDR") == subject_key("Idræt") == subject_key(" (6.A) ID")
    assert subject_key("Natur/teknologi") == subject_key("N/T")
    assert subject_key("Skak") != subject_key("Idræt")
    assert names([], [rule("Idræt", "Idrætstøj")], [], MONDAY, "3.B IDR") == ["Idrætstøj"]


def test_a_cancelled_lesson_brings_nothing() -> None:
    lessons = [Lesson("Idræt", "Aflyst"), Lesson("Musik", "normal")]
    pack = day_pack([], [rule("Idræt", "Idrætstøj"), rule("Musik", "Fløjte")], [], ALMA, MONDAY, lessons)
    assert [item["name"] for item in pack] == ["Fløjte"]


def test_a_rule_is_for_every_child_only_some_or_all_but_some() -> None:
    rules = [rule("Idræt", "Idrætstøj"), rule("Idræt", "Bodysuit", reach="only", children=[BO]), rule("Idræt", "Voks", reach="except", children=[BO])]
    assert names([], rules, [], MONDAY, "Idræt", child=ALMA) == ["Idrætstøj", "Voks"]
    assert names([], rules, [], MONDAY, "Idræt", child=BO) == ["Idrætstøj", "Bodysuit"]


def test_a_thing_brought_for_two_subjects_is_shown_once_with_the_first() -> None:
    pack = day_pack([], [rule("Idræt", "Vand"), rule("Musik", "vand ")], [], ALMA, MONDAY, [Lesson("Musik", None), Lesson("Idræt", None)])
    assert [(item["name"], item["subject"]) for item in pack] == [("vand", "Musik")]


def test_a_thing_shows_its_icon_its_text_and_what_it_holds_for_the_child_one_level_deep() -> None:
    things: list[Thing] = [
        {"name": "Håndklæde", "icon": "mdi:shower-head", "contents": [{"thing": "Klemme", "for": "all", "children": []}]},
        {
            "name": "Idrætstaske",
            "icon": "mdi:bag-personal",
            "text": "Pakkes aftenen før.",
            "contents": [
                {"thing": "håndklæde", "for": "all", "children": []},
                {"thing": "Voks", "for": "except", "children": [BO]},
                {"thing": "Hårelastik", "for": "only", "children": [BO]},
                {"thing": "Håndklæde", "for": "all", "children": []},
            ],
        },
    ]
    [bag] = day_pack(things, [rule("Idræt", "idrætstaske")], [], ALMA, MONDAY, [Lesson("Idræt", None)])
    assert bag == {
        "name": "Idrætstaske",
        "icon": "mdi:bag-personal",
        "text": "Pakkes aftenen før.",
        "subject": "Idræt",
        "contents": [{"name": "Håndklæde", "icon": "mdi:shower-head"}, {"name": "Voks", "icon": None}],
        "changed": False,
    }
    [bag] = day_pack(things, [rule("Idræt", "Idrætstaske")], [], BO, MONDAY, [Lesson("Idræt", None)])
    assert [content["name"] for content in bag["contents"]] == ["Håndklæde", "Hårelastik"]
    [plain] = day_pack(things, [rule("Idræt", "Bold")], [], BO, MONDAY, [Lesson("Idræt", None)])
    assert plain == {"name": "Bold", "icon": None, "text": None, "subject": "Idræt", "contents": [], "changed": False}


def test_a_thing_reached_from_itself_at_any_depth_is_left_out() -> None:
    def holding(name: str, *held: str) -> Thing:
        return {"name": name, "contents": [{"thing": thing, "for": "all", "children": []} for thing in held]}

    things = [
        holding("Taske", "Pung", "Taske", "Tørklæde"),
        holding("Pung", "Lomme"),
        holding("Lomme", "Taske"),
        holding("Tørklæde", "Kam", "Hue"),
        holding("Hue", "Kam"),
    ]
    [bag] = day_pack(things, [rule("Idræt", "Taske")], [], ALMA, MONDAY, [Lesson("Idræt", None)])
    assert [content["name"] for content in bag["contents"]] == ["Tørklæde"]


def test_a_change_puts_one_thing_in_place_of_another_on_its_days_only() -> None:
    rules = [rule("Idræt", "Sko", "Vand")]
    instead = [change("replace", "2026-11-02", "2026-11-02", ("subject", "IDR"), thing="Udesko", replaces="sko")]
    pack = day_pack([], rules, instead, ALMA, MONDAY, [Lesson("Idræt", None)])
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
    things: list[Thing] = [
        {"name": "Taske", "contents": [{"thing": "Voks", "for": "all", "children": []}, {"thing": "Kam", "for": "all", "children": []}]},
        {"name": "Hue", "icon": "mdi:hat", "contents": []},
    ]
    changes = [
        change("remove", "2026-11-02", None, ("thing", "taske"), replaces="Voks", change_id="1"),
        change("add", "2026-11-02", None, ("thing", "Taske"), thing="hue", change_id="2"),
        change("add", "2026-11-02", None, ("thing", "Taske"), thing="Kam", change_id="3"),
        change("add", "2026-11-02", None, ("thing", "Taske"), thing="Taske", change_id="4"),
        change("replace", "2026-11-02", None, ("thing", "Taske"), thing="Børste", replaces="Kam", children=[BO], change_id="5"),
        change("remove", "2026-11-02", None, ("thing", "Pose"), replaces="Kam", change_id="6"),
    ]
    rules = [rule("Idræt", "Taske", "Pose")]
    bag, pouch = day_pack(things, rules, changes, ALMA, MONDAY, [Lesson("Idræt", None)])
    assert (bag["contents"], bag["changed"]) == ([{"name": "Kam", "icon": None}, {"name": "Hue", "icon": "mdi:hat"}], True)
    assert (pouch["name"], pouch["changed"]) == ("Pose", False)
    [bag, _] = day_pack(things, rules, changes, BO, MONDAY, [Lesson("Idræt", None)])
    assert [content["name"] for content in bag["contents"]] == ["Voks", "Børste"]
    [bag, _] = day_pack(things, rules, changes, ALMA, date(2026, 11, 1), [Lesson("Idræt", None)])
    assert bag["changed"] is False


def test_a_change_adds_to_a_subject_only_on_the_days_it_is_on_the_timetable() -> None:
    added = [change("add", "2026-11-01", None, ("subject", "Svømning"), thing="Badehætte")]
    pack = day_pack([], [rule("Svømning", "Badetøj")], added, ALMA, MONDAY, [Lesson("SVØ", None)])
    assert [(item["name"], item["subject"], item["changed"]) for item in pack] == [("Badetøj", "SVØ", False), ("Badehætte", "SVØ", True)]
    assert names([], [], added, MONDAY, "Idræt") == []


def test_the_days_own_additions_come_on_a_day_with_lessons_or_made_for_that_day_alone() -> None:
    lunch = change("add", "2026-11-01", None, ("day", None), thing="Madpakke", change_id="1")
    trip = change("add", "2026-11-07", "2026-11-07", ("day", None), thing="Regntøj", change_id="2")
    pack = day_pack([], [rule("Idræt", "Sko")], [lunch, trip], ALMA, MONDAY, [Lesson("Idræt", None)])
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


def test_the_standard_is_kept_trimmed_with_children_as_ids_and_blanks_left_out() -> None:
    things: list[dict[str, Any]] = [
        {"name": " Idrætstaske ", "icon": "mdi:bag-personal", "text": " Pakkes aftenen før. ", "contents": [{"thing": " Håndklæde", "for": "only", "children": ["11"]}]},
        {"name": "Håndklæde", "icon": "", "text": "", "contents": [{"thing": "Klemme"}]},
        {"name": "Hue"},
    ]
    packing: list[dict[str, Any]] = [{"subject": " Idræt ", "items": ["Idrætstaske", " ", "Vand "], "for": "except", "children": [12]}, {"subject": "Musik", "items": ["Fløjte"]}]
    assert parse_standard(things, packing) == (
        [
            {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "only", "children": [11]}]},
            {"name": "Håndklæde", "contents": [{"thing": "Klemme", "for": "all", "children": []}]},
            {"name": "Hue", "contents": []},
        ],
        [
            {"subject": "Idræt", "items": ["Idrætstaske", "Vand"], "for": "except", "children": [12]},
            {"subject": "Musik", "items": ["Fløjte"], "for": "all", "children": []},
        ],
    )


@pytest.mark.parametrize(
    ("things", "packing", "field", "key", "placeholders"),
    [
        ([{"name": "Hue"}, {"name": " "}], [], "things", "thing_without_name", {"row": "2"}),
        ([{"name": "Hue"}, {"name": "hue "}], [], "things", "thing_named_twice", {"row": "2", "name": "hue"}),
        ([{"name": "Hue", "icon": "hat"}], [], "things", "thing_icon", {"row": "1", "name": "Hue"}),
        ([{"name": "Hue", "contents": [{"thing": "Kam"}, {"thing": ""}]}], [], "things", "part_without_thing", {"row": "1", "name": "Hue", "part": "2"}),
        ([], [{"subject": "", "items": ["Hue"]}], "packing", "rule_without_subject", {"row": "1"}),
        ([], [{"subject": "Idræt", "items": ["Hue"]}, {"subject": "Musik", "items": [" "]}], "packing", "rule_without_items", {"row": "2", "subject": "Musik"}),
    ],
)
def test_a_standard_that_cannot_be_kept_names_the_list_and_the_row(
    things: list[dict[str, Any]], packing: list[dict[str, Any]], field: str, key: str, placeholders: dict[str, str]
) -> None:
    with pytest.raises(StandardError) as refused:
        parse_standard(things, packing)
    assert (refused.value.field, refused.value.key, refused.value.placeholders) == (field, key, placeholders)


def _things(*named: str) -> list[Thing]:
    return [{"name": name, "contents": []} for name in named]


@pytest.mark.parametrize(
    ("submitted", "found"),
    [
        (["Badehåndklæde", "Taske"], ("Håndklæde", "Badehåndklæde")),
        (["håndklæde", "Taske"], ("Håndklæde", "håndklæde")),
        (["Håndklæde", "Taske"], None),
        (["Taske", "Håndklæde"], None),
        (["Badehåndklæde", "Sportstaske"], None),
        (["Badehåndklæde", "Taske", "Sæbe"], None),
        (["Taske"], None),
    ],
    ids=["renamed", "capitals", "unchanged", "moved", "several", "added", "removed"],
)
def test_a_thing_is_renamed_only_where_it_alone_changes_name_in_its_place(submitted: list[str], found: tuple[str, str] | None) -> None:
    assert renamed(_things("Håndklæde", "Taske"), _things(*submitted)) == found


def test_a_thing_is_not_renamed_where_another_keeps_its_old_name() -> None:
    assert renamed(_things("Håndklæde", "Taske", "Sæbe"), _things("Badehåndklæde", "Taske", "håndklæde")) is None


def test_a_rename_rewrites_what_names_the_old_name_whatever_its_capitals() -> None:
    things: list[Thing] = [
        {"name": "Taske", "icon": "mdi:bag-personal", "contents": [{"thing": "HÅNDKLÆDE", "for": "only", "children": [ALMA]}, {"thing": "Sæbe", "for": "all", "children": []}]},
        {"name": "Badehåndklæde", "contents": []},
    ]
    assert rename_things(things, "Håndklæde", "Badehåndklæde") == [
        {"name": "Taske", "icon": "mdi:bag-personal", "contents": [{"thing": "Badehåndklæde", "for": "only", "children": [ALMA]}, {"thing": "Sæbe", "for": "all", "children": []}]},
        {"name": "Badehåndklæde", "contents": []},
    ]
    assert rename_rules([rule("Idræt", "Taske", "håndklæde"), rule("Svømning", "Sæbe")], "Håndklæde", "Badehåndklæde") == [
        rule("Idræt", "Taske", "Badehåndklæde"),
        rule("Svømning", "Sæbe"),
    ]
    changes = [
        change("add", "2026-11-02", None, ("thing", "håndklæde"), thing="Sæbe"),
        change("replace", "2026-11-02", None, ("subject", "Håndklæde"), thing="Håndklæde", replaces="Taske"),
        change("remove", "2026-11-02", None, ("day", None), replaces="HÅNDKLÆDE"),
    ]
    assert rename_changes(changes, "Håndklæde", "Badehåndklæde") == [
        change("add", "2026-11-02", None, ("thing", "Badehåndklæde"), thing="Sæbe"),
        change("replace", "2026-11-02", None, ("subject", "Håndklæde"), thing="Badehåndklæde", replaces="Taske"),
        change("remove", "2026-11-02", None, ("day", None), replaces="Badehåndklæde"),
    ]


def test_a_thing_a_change_brings_has_the_change_s_icon_and_a_thing_of_the_standard_its_own() -> None:
    things: list[Thing] = [
        {"name": "Idrætstaske", "icon": "mdi:bag-personal", "contents": []},
        {"name": "Håndklæde", "contents": []},
    ]
    changes = [
        change("add", "2026-11-02", "2026-11-02", ("day", None), thing="Kostume", icon="mdi:drama-masks"),
        change("add", "2026-11-02", "2026-11-02", ("subject", "Idræt"), thing="idrætstaske", icon="mdi:shoe-sneaker", change_id="d"),
        change("add", "2026-11-02", "2026-11-02", ("subject", "Idræt"), thing="Håndklæde", icon="mdi:shower", change_id="e"),
        change("add", "2026-11-02", "2026-11-02", ("thing", "Idrætstaske"), thing="Hue", icon="mdi:hat-fedora", change_id="f"),
    ]
    found = day_pack(things, [], changes, ALMA, MONDAY, [Lesson("Idræt", None)])
    assert [(item["name"], item["icon"]) for item in found] == [
        ("Idrætstaske", "mdi:bag-personal"),
        ("Håndklæde", "mdi:shower"),
        ("Kostume", "mdi:drama-masks"),
    ]
    assert found[0]["contents"] == [{"name": "Hue", "icon": "mdi:hat-fedora"}]


def test_a_thing_two_changes_bring_has_the_icon_of_the_one_that_decides_last_and_none_without() -> None:
    changes = [
        change("add", "2026-11-02", "2026-11-02", ("day", None), thing="Kostume", icon="mdi:drama-masks"),
        change("add", "2026-11-02", "2026-11-02", ("subject", "Idræt"), thing="kostume", icon="mdi:party-popper", created="2026-10-02T08:00:00+00:00"),
        change("add", "2026-11-02", "2026-11-02", ("day", None), thing="Seddel"),
    ]
    found = day_pack([], [], changes, ALMA, MONDAY, [Lesson("Idræt", None)])
    assert [(item["name"], item["icon"]) for item in found] == [("kostume", "mdi:party-popper"), ("Seddel", None)]


def test_the_things_typed_in_the_changes_for_a_child_are_named_newest_first_once_with_their_last_icon() -> None:
    things: list[Thing] = [{"name": "Håndklæde", "contents": []}]
    changes = [
        change("add", "2026-11-02", None, ("day", None), thing="Kostume", icon="mdi:drama-masks", created="2026-10-01T08:00:00+00:00"),
        change("replace", "2026-11-03", None, ("subject", "Idræt"), thing="Indesko", replaces="Sko", created="2026-10-03T08:00:00+00:00"),
        change("add", "2026-11-04", None, ("day", None), thing=" kostume ", icon="mdi:party-popper", created="2026-10-02T08:00:00+00:00"),
        change("add", "2026-11-04", None, ("day", None), thing="håndklæde", icon="mdi:shower", created="2026-10-04T08:00:00+00:00"),
        change("remove", "2026-11-04", None, ("day", None), replaces="Penalhus", created="2026-10-05T08:00:00+00:00"),
        change("add", "2026-11-04", None, ("day", None), thing="Madpakke", children=[BO], created="2026-10-06T08:00:00+00:00"),
    ]
    assert used_things(things, changes, ALMA) == [
        {"name": "Indesko", "icon": None, "last_used": "2026-10-03T08:00:00+00:00"},
        {"name": "kostume", "icon": "mdi:party-popper", "last_used": "2026-10-02T08:00:00+00:00"},
    ]


def test_every_thing_typed_is_named_to_choose_from_again_however_many() -> None:
    changes = [change("add", "2026-11-02", None, ("day", None), thing=f"T{index}") for index in range(12)]
    assert len(used_things([], changes, ALMA)) == 12
