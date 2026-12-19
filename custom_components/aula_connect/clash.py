"""What a change sent to Aula touches there, which two such changes clash over, and what a change
is about, for placing it.

Every value is plain data, as kept in the store: days as ISO text, ids as Aula tells them.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any, NotRequired, TypedDict


class PlanTouch(TypedDict):
    """The days a change of a child's plans touches: `day` alone, or the series from it, repeating
    by `repeat` until `to`, open where None; `plan_id` the plan the day was part of, None for none."""

    day: str
    series: bool
    repeat: str
    to: str | None
    plan_id: int | None


class Touch(TypedDict):
    """A thing a change alters in Aula: `key` names it, `part` a part of it, None for the whole;
    `start` and `end` its days, both included, None for a thing without days; `plan` the days of a
    child's plans instead, where it is those; `child`, the child whose part of the change it
    is, None for a change of the login's own; and `uses`, true where the change only relies on the
    thing as it is, which two such changes may both do."""

    key: str
    child: int | None
    part: str | None
    start: str | None
    end: str | None
    plan: PlanTouch | None
    uses: NotRequired[bool]


def _touch(key: str, child: int | None = None, part: str | None = None, start: str | None = None, end: str | None = None) -> Touch:
    return Touch(key=key, child=child, part=part, start=start, end=end, plan=None)


def one_line(text: Any) -> str:
    """`text` on one line: each run of line breaks, with the spaces around it, made one space, and
    trimmed."""
    return re.sub(r"\s*\n+\s*", " ", str(text or "")).strip()


def name_part(name: Any) -> str:
    """A name as two changes of who fetches a child compare it: its words, one space apart, in
    lower case."""
    return " ".join(str(name or "").split()).lower()


AREAS = {"posts": "overview", "file_scanning": "overview", "pictures": "gallery"}
"""The part of Aula a kind of notification is cleared with, where it is not the kind's own name."""


type _Touches = Callable[[Mapping[str, Any], Mapping[str, Any], list[int], str], list[Touch]]
"""What a change touches, from its arguments as kept, with the entry's, what making it ready read,
its children, and the day it is sent, as ISO text."""


def _sick(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], day: str) -> list[Touch]:
    return [_touch(f"sick:{arguments.get('child_id')}", arguments.get("child_id"), day)]


def _last_day(end: Any) -> str | None:
    """The last day of a range whose `end`, as ISO text, is the day after it; None for none."""
    return None if end is None else (date.fromisoformat(str(end)) - timedelta(days=1)).isoformat()


def _day_after(last: Any) -> str | None:
    """The day after the day `last`, as ISO text, which ends a range it is the last day of; None for none."""
    return None if last is None else (date.fromisoformat(str(last)) + timedelta(days=1)).isoformat()


def _vacation_add(arguments: Mapping[str, Any], _: Mapping[str, Any], children: list[int], __: str) -> list[Touch]:
    return [_touch(f"vacation:{child}", child, None, arguments.get("start"), _last_day(arguments.get("end"))) for child in children]


def _vacation_delete(_: Mapping[str, Any], read: Mapping[str, Any], children: list[int], __: str) -> list[Touch]:
    return [_touch(f"vacation:{child}", child, None, read.get("start"), read.get("end")) for child in children]


def _request(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    child = arguments.get("child_id")
    return [_touch(f"request:{arguments.get('vacation_request_id')}", child, str(child))]


def _answer(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    return [_touch(f"answer:{arguments.get('entry_id')}:{arguments.get('event_id')}", None, arguments.get("occurrence"))]


def _meeting(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    child = arguments.get("child_id")
    return [_touch(f"meeting:{arguments.get('event_id')}:{child}", child)]


def _thread(arguments: Mapping[str, Any]) -> str:
    return f"{arguments.get('entry_id')}:{arguments.get('thread_id')}"


def _reply(arguments: Mapping[str, Any], read: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    text = one_line(arguments.get("text"))
    replied = _touch(f"reply:{_thread(arguments)}", None, text)
    # A reply marks its thread read, but a sensitive thread's, which is left as Aula has it.
    return [replied] if read.get("sensitive") else [replied, _touch(f"read:{_thread(arguments)}", None, f"reply:{text}")]


def _read(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    return [_touch(f"read:{_thread(arguments)}")]


def _post(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    return [_touch(f"post:{arguments.get('entry_id')}:{arguments.get('post_id')}")]


def _album(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    return [_touch(f"album:{arguments.get('entry_id')}:{arguments.get('album_id')}")]


def _clear(arguments: Mapping[str, Any], _: Mapping[str, Any], __: list[int], ___: str) -> list[Touch]:
    kind = arguments.get("kind")
    return [_touch(f"notifications:{arguments.get('entry_id')}", None, None if kind is None else AREAS.get(kind, kind))]


def _plan(child: Any, plan: PlanTouch) -> list[Touch]:
    return [Touch(key=f"plan:{child}", child=child, part=None, start=None, end=None, plan=plan)]


def _plan_repeat(arguments: Mapping[str, Any]) -> str:
    """How a plan saved with `arguments` repeats: never for a single day of a series."""
    return "never" if arguments.get("scope") == "day" else arguments.get("repeat") or "never"


def _plan_save(arguments: Mapping[str, Any], read: Mapping[str, Any], _: list[int], __: str) -> list[Touch]:
    repeat = _plan_repeat(arguments)
    plan = PlanTouch(day=arguments["date"], series=repeat != "never", repeat=repeat, to=_last_day(arguments.get("repeat_end")), plan_id=read.get("plan_id"))
    child = arguments.get("child_id")
    named = arguments.get("exit_with") if arguments.get("exit_type") == "picked_up_by" else None
    if not named:
        return _plan(child, plan)
    # A plan naming who fetches the child waits for a change of that name still unsettled, as
    # Aula takes the plan only with the name among those who may fetch the child.
    uses = Touch(key=f"pickup:{arguments.get('entry_id')}:{child}", child=child, part=name_part(named), start=None, end=None, plan=None, uses=True)
    return [*_plan(child, plan), uses]


def _plan_delete_repeat(arguments: Mapping[str, Any], read: Mapping[str, Any], _: list[int], __: str) -> list[Touch]:
    # A series not read is taken as the widest one: weekly, with no end.
    plan = PlanTouch(
        day=arguments["date"], series=True, repeat=read.get("repeat") or "weekly", to=read.get("repeat_to"), plan_id=arguments.get("plan_id")
    )
    return _plan(arguments.get("child_id"), plan)


def _pickup_add(arguments: Mapping[str, Any], _: Mapping[str, Any], children: list[int], __: str) -> list[Touch]:
    name = name_part(arguments.get("name"))
    return [_touch(f"pickup:{arguments.get('entry_id')}:{child}", child, name) for child in children]


def _pickup_delete(arguments: Mapping[str, Any], read: Mapping[str, Any], children: list[int], _: str) -> list[Touch]:
    name = read.get("name")
    return [_touch(f"pickup:{arguments.get('entry_id')}:{child}", child, None if name is None else name_part(name)) for child in children]


def _nothing(_: Mapping[str, Any], __: Mapping[str, Any], ___: list[int], ____: str) -> list[Touch]:
    return []


TOUCHES: dict[str, _Touches] = {
    "sick/report": _sick,
    "sick/undo": _sick,
    "vacation/create": _vacation_add,
    "vacation/delete": _vacation_delete,
    "vacation_request/answer": _request,
    "event/answer": _answer,
    "meeting/book": _meeting,
    "meeting/move": _meeting,
    "meeting/decline": _meeting,
    "thread/reply": _reply,
    "thread/mark_read": _read,
    "thread/mark_unread": _read,
    "post/mark_seen": _post,
    "album/mark_seen": _album,
    "notification/clear": _clear,
    "plan/save": _plan_save,
    "plan/repeat/delete": _plan_delete_repeat,
    "pickup/create": _pickup_add,
    "pickup/delete": _pickup_delete,
}
"""What each change sent to Aula touches, by its command without "aula_connect/"."""

KINDS: dict[str, frozenset[str]] = {
    "sick/report": frozenset({"sick"}),
    "sick/undo": frozenset({"sick"}),
    "vacation/create": frozenset({"vacation"}),
    "vacation/delete": frozenset({"vacation"}),
    "vacation_request/answer": frozenset({"request"}),
    "event/answer": frozenset({"answer"}),
    "meeting/book": frozenset({"meeting"}),
    "meeting/move": frozenset({"meeting"}),
    "meeting/decline": frozenset({"meeting"}),
    "thread/reply": frozenset({"reply", "read"}),
    "thread/mark_read": frozenset({"read"}),
    "thread/mark_unread": frozenset({"read"}),
    "post/mark_seen": frozenset({"post"}),
    "album/mark_seen": frozenset({"album"}),
    "notification/clear": frozenset({"notifications"}),
    "plan/save": frozenset({"plan", "pickup"}),
    "plan/repeat/delete": frozenset({"plan"}),
    "pickup/create": frozenset({"pickup"}),
    "pickup/delete": frozenset({"pickup"}),
}
"""The kinds of thing, the first word of a touch's key, each change can touch."""


def touches(command: str, arguments: Mapping[str, Any], read: Mapping[str, Any], children: list[int], day: date) -> list[Touch]:
    """What the change `command`, with `arguments` as kept, touches in Aula, from what making it
    ready `read`, its `children`, and the `day` it is sent; nothing for a command not known."""
    return TOUCHES.get(command, _nothing)(arguments, read, children, day.isoformat())


def clashing(command: str) -> set[str]:
    """The commands whose changes can clash with one of `command`, `command` among them where it
    touches anything."""
    kinds = KINDS.get(command, frozenset())
    return {other for other, theirs in KINDS.items() if kinds & theirs}


def _covers(plan: PlanTouch, day: date) -> bool:
    """Whether the plan's day, or its series, covers `day`."""
    first = date.fromisoformat(plan["day"])
    if day < first:
        return False
    if not plan["series"] or plan["repeat"] == "never" or (plan["to"] is not None and day > date.fromisoformat(plan["to"])):
        return day == first
    days = (day - first).days
    return days % 7 == 0 and (plan["repeat"] == "weekly" or days % 14 == 0)


def _plans_clash(a: PlanTouch, b: PlanTouch) -> bool:
    """Whether two changes of a child's plans touch a day alike: the same day; the same plan; two
    series that share a day; a series and a day it covers."""
    if not a["series"] and not b["series"]:
        return a["day"] == b["day"]
    if a["plan_id"] is not None and a["plan_id"] == b["plan_id"]:
        return True
    if a["series"] and b["series"]:
        # Every day of a series falls on its first day's weekday, a week or two apart: two series
        # share a day where they share the later first day or the week after it.
        first = max(date.fromisoformat(a["day"]), date.fromisoformat(b["day"]))
        return any(_covers(a, day) and _covers(b, day) for day in (first, first + timedelta(days=7)))
    return _covers(a, date.fromisoformat(b["day"])) or _covers(b, date.fromisoformat(a["day"]))


def collide(a: Touch, b: Touch) -> bool:
    """Whether two touches alter the same thing: the same key, not both only relying on it, parts
    alike or either the whole, and days that overlap or either without days."""
    if a["key"] != b["key"] or (a.get("uses") and b.get("uses")):
        return False
    if a["plan"] is not None and b["plan"] is not None:
        return _plans_clash(a["plan"], b["plan"])
    if a["part"] is not None and b["part"] is not None and a["part"] != b["part"]:
        return False
    if a["start"] is None or a["end"] is None or b["start"] is None or b["end"] is None:
        return True
    return a["start"] <= b["end"] and b["start"] <= a["end"]


def clash(ours: list[Touch], theirs: list[Touch]) -> bool:
    """Whether two changes, by what each touches, alter the same in Aula."""
    return any(collide(a, b) for a in ours for b in theirs)


def first_day(plan: PlanTouch, today: date) -> date:
    """The first day from `today` on that a change of a child's plans touches: its own day, or the
    next day of its series; a day before `today` where every day of it is gone by."""
    day = date.fromisoformat(plan["day"])
    if day >= today or not plan["series"] or plan["repeat"] == "never":
        return day
    step = 7 if plan["repeat"] == "weekly" else 14
    following = day + timedelta(days=math.ceil((today - day).days / step) * step)
    return day if plan["to"] is not None and following > date.fromisoformat(plan["to"]) else following


def past(listed: list[Touch], today: date) -> bool:
    """Whether every day the plans `listed` touches is gone by `today`; false where it touches no
    plan."""
    plans = [touch["plan"] for touch in listed if touch["plan"] is not None]
    return bool(plans) and all(first_day(plan, today) < today for plan in plans)


ABOUT_IDS = ("event_id", "occurrence", "thread_id", "post_id", "album_id", "vacation_request_id", "kind")
"""What else than its days a change can be about, each told for every change, null where it is not."""

ABOUT: dict[str, tuple[str, ...]] = {
    "vacation_request/answer": ("vacation_request_id",),
    "event/answer": ("event_id", "occurrence"),
    "meeting/book": ("event_id",),
    "meeting/move": ("event_id",),
    "meeting/decline": ("event_id",),
    "thread/reply": ("thread_id",),
    "thread/mark_read": ("thread_id",),
    "thread/mark_unread": ("thread_id",),
    "post/mark_seen": ("post_id",),
    "album/mark_seen": ("album_id",),
    "notification/clear": ("kind",),
}
"""What else than its days each change is about, by the names of its arguments."""


def _days(command: str, arguments: Mapping[str, Any], read: Mapping[str, Any], day: date) -> tuple[str | None, str | None]:
    """The first day a change concerns and the day after its last, None where it concerns none, or
    has no end."""
    match command:
        case "sick/report" | "sick/undo":
            return day.isoformat(), _day_after(day.isoformat())
        case "vacation/create":
            return arguments.get("start"), arguments.get("end")
        case "vacation/delete" | "vacation_request/answer":
            return read.get("start"), _day_after(read.get("end"))
        case "plan/save":
            repeat = _plan_repeat(arguments)
            return arguments.get("date"), _day_after(arguments.get("date")) if repeat == "never" else arguments.get("repeat_end")
        case "plan/repeat/delete":
            return arguments.get("date"), _day_after(read.get("repeat_to"))
        case _:
            return None, None


def about(command: str, arguments: Mapping[str, Any], read: Mapping[str, Any], day: date) -> dict[str, Any]:
    """What the change `command`, with `arguments` as kept, is about, from what making it ready
    `read` and the `day` it is sent: `start` and `end`, its first day and the day after its last,
    `repeat` for a change of a child's plans, how its days repeat from `start`, and what else it
    concerns, every key told, null where it does not apply."""
    start, end = _days(command, arguments, read, day)
    told: dict[str, Any] = {"start": start, "end": end, "repeat": None, **dict.fromkeys(ABOUT_IDS)}
    told.update({name: arguments.get(name) for name in ABOUT.get(command, ())})
    match command:
        case "plan/save":
            told["repeat"] = _plan_repeat(arguments)
        case "plan/repeat/delete":
            told["repeat"] = read.get("repeat") or "weekly"
        case _:
            pass
    return told
