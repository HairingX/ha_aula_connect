"""Tests of what a change sent to Aula touches there, and which changes clash."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from custom_components.aula_connect.clash import ABOUT, ABOUT_IDS, KINDS, TOUCHES, PlanTouch, Touch, about, clash, clashing, first_day, one_line, past, touches
from custom_components.aula_connect.unsettled import DECLARED, children_of, same_change

DAY = date(2027, 2, 15)
"""A Monday the changes are sent on."""

type Sent = tuple[str, dict[str, Any], dict[str, Any], list[int] | None]
"""A change: its command, its arguments as kept, what making it ready read, and its children read."""


def _change(command: str, arguments: dict[str, Any], read: dict[str, Any] | None = None, children: list[int] | None = None) -> Sent:
    return command, {"entry_id": "a", **arguments}, read or {}, children


def _identity(change: Sent) -> tuple[str, list[Any]]:
    command, arguments, read, known = change
    children = children_of(command, arguments, known)
    return same_change(command, arguments, DAY), touches(command, arguments, read, children, DAY)


def _verdict(one: Sent, other: Sent) -> str:
    """`same`, `clash` or `apart`, as the lock tells the two changes apart."""
    (same, ours), (their_same, theirs) = _identity(one), _identity(other)
    if same == their_same:
        return "same"
    return "clash" if clash(ours, theirs) else "apart"


SICK = _change("sick/report", {"child_id": 1})
VACATION = _change("vacation/create", {"child_ids": [1, 2], "start": "2027-02-15", "end": "2027-02-19", "comment": ""})
SAVE = _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "repeat_end": None, "comment": None}, {"plan_id": None})
SERIES = _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "weekly", "repeat_end": None, "comment": None}, {"plan_id": None})
REPLY = _change("thread/reply", {"thread_id": 5, "text": "Hej\n  med dig"})

ROWS: list[tuple[str, Sent, Sent, str]] = [
    ("sick same", SICK, _change("sick/report", {"child_id": 1}), "same"),
    ("sick and its undo clash", SICK, _change("sick/undo", {"child_id": 1}), "clash"),
    ("sick of another child", SICK, _change("sick/report", {"child_id": 2}), "apart"),
    ("vacation same", VACATION, _change("vacation/create", {"child_ids": [2, 1], "start": "2027-02-15", "end": "2027-02-19", "comment": " "}), "same"),
    ("vacation overlapping", VACATION, _change("vacation/create", {"child_ids": [2], "start": "2027-02-18", "end": "2027-02-22"}), "clash"),
    ("vacation other days", VACATION, _change("vacation/create", {"child_ids": [1], "start": "2027-02-20", "end": "2027-02-22"}), "apart"),
    ("vacation deleted on its days", VACATION, _change("vacation/delete", {"vacation_id": 7}, {"start": "2027-02-10", "end": "2027-02-15"}, [1]), "clash"),
    ("vacation deleted not read", VACATION, _change("vacation/delete", {"vacation_id": 7}, {}, [2]), "clash"),
    ("vacation deleted of another child", VACATION, _change("vacation/delete", {"vacation_id": 7}, {"start": "2027-02-15", "end": "2027-02-15"}, [3]), "apart"),
    (
        "request answered alike",
        _change("vacation_request/answer", {"child_id": 1, "vacation_request_id": 9, "days": [], "comment": ""}),
        _change("vacation_request/answer", {"child_id": 1, "vacation_request_id": 9, "days": [], "comment": ""}),
        "same",
    ),
    (
        "request answered otherwise",
        _change("vacation_request/answer", {"child_id": 1, "vacation_request_id": 9, "days": [], "comment": ""}),
        _change("vacation_request/answer", {"child_id": 1, "vacation_request_id": 9, "days": [], "comment": "Fri"}),
        "clash",
    ),
    (
        "request of another child",
        _change("vacation_request/answer", {"child_id": 1, "vacation_request_id": 9, "days": []}),
        _change("vacation_request/answer", {"child_id": 2, "vacation_request_id": 9, "days": []}),
        "apart",
    ),
    (
        "answer of one time and of the whole",
        _change("event/answer", {"event_id": 3, "answer": "accepted", "occurrence": "2027-02-15"}),
        _change("event/answer", {"event_id": 3, "answer": "declined", "occurrence": None}),
        "clash",
    ),
    (
        "answers of two times",
        _change("event/answer", {"event_id": 3, "answer": "accepted", "occurrence": "2027-02-15"}),
        _change("event/answer", {"event_id": 3, "answer": "accepted", "occurrence": "2027-02-22"}),
        "apart",
    ),
    (
        "answers through two logins",
        _change("event/answer", {"event_id": 3, "answer": "accepted"}),
        ("event/answer", {"entry_id": "b", "event_id": 3, "answer": "declined"}, {}, None),
        "apart",
    ),
    (
        "meeting booked and declined",
        _change("meeting/book", {"event_id": 3, "child_id": 1, "slot_id": 4, "index": 0}),
        _change("meeting/decline", {"event_id": 3, "child_id": 1}),
        "clash",
    ),
    (
        "meeting of another child",
        _change("meeting/book", {"event_id": 3, "child_id": 1, "slot_id": 4, "index": 0}),
        _change("meeting/move", {"event_id": 3, "child_id": 2, "slot_id": 4, "index": 0}),
        "apart",
    ),
    ("reply on one line", REPLY, _change("thread/reply", {"child_id": 1, "thread_id": 5, "text": "Hej med dig"}), "clash"),
    ("reply of another text", REPLY, _change("thread/reply", {"thread_id": 5, "text": "Farvel"}), "apart"),
    ("reply and the thread marked read", REPLY, _change("thread/mark_read", {"thread_id": 5}), "clash"),
    ("thread marked read and unread", _change("thread/mark_read", {"thread_id": 5}), _change("thread/mark_unread", {"thread_id": 5}), "clash"),
    ("threads apart", _change("thread/mark_read", {"thread_id": 5}), _change("thread/mark_read", {"thread_id": 6}), "apart"),
    ("post seen twice", _change("post/mark_seen", {"post_id": 2}), _change("post/mark_seen", {"post_id": 2}), "same"),
    ("posts apart", _change("post/mark_seen", {"post_id": 2}), _change("post/mark_seen", {"post_id": 3}), "apart"),
    ("album seen twice", _change("album/mark_seen", {"album_id": 2}), _change("album/mark_seen", {"album_id": 2}), "same"),
    ("albums apart", _change("album/mark_seen", {"album_id": 2}), _change("album/mark_seen", {"album_id": 3}), "apart"),
    ("overview cleared both ways", _change("notification/clear", {"kind": "posts"}), _change("notification/clear", {"kind": "file_scanning"}), "clash"),
    ("all cleared and one", _change("notification/clear", {"kind": None}), _change("notification/clear", {"kind": "pictures"}), "clash"),
    ("two parts cleared", _change("notification/clear", {"kind": "calendar"}), _change("notification/clear", {"kind": "pictures"}), "apart"),
    ("a day saved twice otherwise", SAVE, _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "comment": "x"}), "clash"),
    ("two days", SAVE, _change("plan/save", {"child_id": 1, "date": "2027-02-16", "repeat": "never"}), "apart"),
    ("a series and a day it covers", SERIES, _change("plan/save", {"child_id": 1, "date": "2027-03-01", "repeat": "never"}), "clash"),
    ("a series and a day it does not cover", SERIES, _change("plan/save", {"child_id": 1, "date": "2027-03-02", "repeat": "never"}), "apart"),
    ("a series and a day before it", SERIES, _change("plan/save", {"child_id": 1, "date": "2027-02-08", "repeat": "never"}), "apart"),
    (
        "a series and a day past its end",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "weekly", "repeat_end": "2027-02-23"}),
        _change("plan/save", {"child_id": 1, "date": "2027-03-01", "repeat": "never"}),
        "apart",
    ),
    (
        "every other week and the week between",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "every_2_weeks"}),
        _change("plan/save", {"child_id": 1, "date": "2027-02-22", "repeat": "never"}),
        "apart",
    ),
    (
        "two series every other week, a week apart",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "every_2_weeks"}),
        _change("plan/save", {"child_id": 1, "date": "2027-02-22", "repeat": "every_2_weeks"}),
        "apart",
    ),
    (
        "a weekly series and one every other week",
        _change("plan/save", {"child_id": 1, "date": "2027-02-22", "repeat": "every_2_weeks"}),
        SERIES,
        "clash",
    ),
    (
        "a day of the same plan elsewhere",
        _change("plan/save", {"child_id": 1, "date": "2027-02-16", "repeat": "never"}, {"plan_id": 8}),
        _change("plan/repeat/delete", {"child_id": 1, "plan_id": 8, "date": "2027-03-02"}, {"repeat": "weekly", "repeat_to": None}),
        "clash",
    ),
    (
        "a series deleted and a day before it",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never"}, {"plan_id": 9}),
        _change("plan/repeat/delete", {"child_id": 1, "plan_id": 8, "date": "2027-02-22"}, {"repeat": "weekly", "repeat_to": None}),
        "apart",
    ),
    (
        "a series deleted not read is weekly and open",
        _change("plan/save", {"child_id": 1, "date": "2027-06-07", "repeat": "never"}, {"plan_id": 9}),
        _change("plan/repeat/delete", {"child_id": 1, "plan_id": 8, "date": "2027-02-15"}),
        "clash",
    ),
    ("plans of two children", SAVE, _change("plan/save", {"child_id": 2, "date": "2027-02-15", "repeat": "never"}), "apart"),
    (
        "a name added twice its spacing aside",
        _change("pickup/create", {"child_ids": [1], "name": "Far mor"}),
        _change("pickup/create", {"child_ids": [1], "name": " Far  mor "}),
        "same",
    ),
    (
        "a name added and deleted",
        _change("pickup/create", {"child_ids": [1, 2], "name": "Farmor"}),
        _change("pickup/delete", {"pickup_id": 4}, {"name": "farmor "}, [2]),
        "clash",
    ),
    (
        "a name deleted not read",
        _change("pickup/create", {"child_ids": [1], "name": "Farmor"}),
        _change("pickup/delete", {"pickup_id": 4}, {}, [1]),
        "clash",
    ),
    (
        "two names",
        _change("pickup/create", {"child_ids": [1], "name": "Farmor"}),
        _change("pickup/create", {"child_ids": [1], "name": "Morfar"}),
        "apart",
    ),
    (
        "names through two logins",
        _change("pickup/create", {"child_ids": [1], "name": "Farmor"}),
        ("pickup/delete", {"entry_id": "b", "pickup_id": 4}, {"name": "Farmor"}, [1]),
        "apart",
    ),
    (
        "a day naming who fetches and that name added",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "exit_type": "picked_up_by", "exit_with": "Farmor"}),
        _change("pickup/create", {"child_ids": [1, 2], "name": " farmor"}),
        "clash",
    ),
    (
        "a day naming who fetches and that name deleted",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "exit_type": "picked_up_by", "exit_with": "Farmor"}),
        _change("pickup/delete", {"pickup_id": 4}, {"name": "Farmor"}, [1]),
        "clash",
    ),
    (
        "a day naming who fetches and another name added",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "exit_type": "picked_up_by", "exit_with": "Farmor"}),
        _change("pickup/create", {"child_ids": [1], "name": "Morfar"}),
        "apart",
    ),
    (
        "a day naming who fetches and that name added for another child",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "exit_type": "picked_up_by", "exit_with": "Farmor"}),
        _change("pickup/create", {"child_ids": [2], "name": "Farmor"}),
        "apart",
    ),
    (
        "two days naming the same who fetches",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "exit_type": "picked_up_by", "exit_with": "Farmor"}),
        _change("plan/save", {"child_id": 1, "date": "2027-02-16", "repeat": "never", "exit_type": "picked_up_by", "exit_with": "Farmor"}),
        "apart",
    ),
    (
        "a day going home alone and a name added",
        _change("plan/save", {"child_id": 1, "date": "2027-02-15", "repeat": "never", "exit_type": "send_home", "exit_with": None}),
        _change("pickup/create", {"child_ids": [1], "name": "Farmor"}),
        "apart",
    ),
    ("an album opened clashes with nothing", _change("album/mark_opened", {"album_id": 2}), _change("album/mark_seen", {"album_id": 2}), "apart"),
    ("a picture shown clashes with nothing", _change("media/mark_seen", {"media_id": 2}), _change("media/mark_seen", {"media_id": 3}), "apart"),
]


@pytest.mark.parametrize(("one", "other", "verdict"), [row[1:] for row in ROWS], ids=[row[0] for row in ROWS])
def test_two_changes_are_the_same_clash_or_stand_apart_as_the_table_tells(one: Sent, other: Sent, verdict: str) -> None:
    assert (_verdict(one, other), _verdict(other, one)) == (verdict, verdict)


def test_every_change_declared_has_a_row_of_what_it_touches() -> None:
    assert set(TOUCHES) == set(KINDS) == set(DECLARED)


def test_the_commands_that_can_clash_share_a_kind_of_thing_touched() -> None:
    assert clashing("thread/mark_read") == {"thread/reply", "thread/reply", "thread/mark_read", "thread/mark_unread"}
    assert clashing("pickup/create") == {"pickup/create", "pickup/delete", "plan/save"}
    assert clashing("album/mark_opened") == set()
    assert clashing("not/a/change") == set()


def test_a_reply_s_text_is_compared_on_one_line() -> None:
    assert one_line("  Hej\r\n\n  med dig \n") == "Hej med dig"


def test_a_series_touches_its_next_day_from_today_until_its_end() -> None:
    series = PlanTouch(day="2027-02-01", series=True, repeat="every_2_weeks", to=None, plan_id=None)
    assert first_day(series, DAY) == date(2027, 2, 15)
    assert first_day(series, date(2027, 2, 16)) == date(2027, 3, 1)
    ended = PlanTouch(day="2027-02-01", series=True, repeat="every_2_weeks", to="2027-02-14", plan_id=None)
    assert first_day(ended, DAY) == date(2027, 2, 1)
    assert past([Touch(key="plan:1", child=1, part=None, start=None, end=None, plan=ended)], DAY)
    assert not past([Touch(key="plan:1", child=1, part=None, start=None, end=None, plan=series)], DAY)
    assert not past([], DAY)


def _about(**told: Any) -> dict[str, Any]:
    """What a change is about, every key told, null where `told` names none."""
    return {"start": None, "end": None, "repeat": None, **dict.fromkeys(ABOUT_IDS), **told}


def test_a_change_is_about_its_days_and_what_else_it_concerns() -> None:
    assert about("sick/report", {"child_id": 1}, {}, DAY) == _about(start="2027-02-15", end="2027-02-16")
    assert about("vacation/create", {"start": "2027-02-15", "end": "2027-02-17"}, {}, DAY) == _about(start="2027-02-15", end="2027-02-17")
    assert about("vacation/delete", {"vacation_id": 7}, {"start": "2027-02-01", "end": "2027-02-02"}, DAY) == _about(start="2027-02-01", end="2027-02-03")
    assert about("vacation/delete", {"vacation_id": 7}, {}, DAY) == _about()
    assert about("plan/save", {"date": "2027-02-15", "repeat": "weekly", "repeat_end": "2027-03-02"}, {}, DAY) == _about(
        start="2027-02-15", end="2027-03-02", repeat="weekly"
    )
    assert about("plan/repeat/delete", {"date": "2027-02-15"}, {"repeat_to": None}, DAY) == _about(start="2027-02-15", repeat="weekly")
    assert about("plan/repeat/delete", {"date": "2027-02-15"}, {"repeat_to": "2027-03-01"}, DAY)["end"] == "2027-03-02"
    assert about("plan/save", {"date": "2027-02-15"}, {}, DAY) == _about(start="2027-02-15", end="2027-02-16", repeat="never")
    assert about("plan/repeat/delete", {"date": "2027-02-15"}, {"repeat": "every_2_weeks", "repeat_to": None}, DAY)["repeat"] == "every_2_weeks"
    assert about("event/answer", {"event_id": 3, "occurrence": None}, {}, DAY) == _about(event_id=3)
    assert about("vacation_request/answer", {"vacation_request_id": 9}, {"start": "2027-02-15", "end": "2027-02-15"}, DAY) == _about(
        start="2027-02-15", end="2027-02-16", vacation_request_id=9
    )
    assert about("notification/clear", {"kind": "posts"}, {}, DAY) == _about(kind="posts")
    assert about("not/a/change", {}, {}, DAY) == _about()
    assert touches("not/a/change", {}, {}, [], DAY) == []


def test_a_change_is_about_no_key_but_those_every_change_is_told_by() -> None:
    assert {name for names in ABOUT.values() for name in names} <= set(ABOUT_IDS)
