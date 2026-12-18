"""The family's standard of what to bring - each thing once, and the rules of what to bring for a
subject - and its changes, worked out into what a child brings on a day."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from typing import Any, NotRequired, TypedDict, cast

from .const import CONF_PACKING, CONF_THINGS

REACH_KINDS = ["all", "only", "except"]
"""Which children something is for: every child, only those named, or every child but those."""

CHANGE_KINDS = ["replace", "add", "remove"]
"""What a change does: put one thing in place of another, add one, or remove one."""

MAX_PACK_CHANGES = 50
"""The most changes kept together at once."""

WHERE_KINDS = ["thing", "subject", "day"]
"""The part of the standard a change changes: what a thing holds, what a subject brings, or what
the day itself brings."""

KEPT_AFTER_END = timedelta(days=14)
"""How long a change is kept after the last day it applies."""

ICON = re.compile(r"^mdi:[a-z0-9-]+$")
"""An icon a thing or a change may name: one of Material Design Icons."""

Part = TypedDict("Part", {"thing": str, "for": str, "children": list[int]})
"""A thing held in another, by its name, for the children it is for."""


class Thing(TypedDict):
    """A thing, defined once by a name no other thing has, ignoring case."""

    name: str
    icon: NotRequired[str]
    text: NotRequired[str]
    contents: list[Part]


Rule = TypedDict("Rule", {"subject": str, "items": list[str], "for": str, "children": list[int]})
"""What to bring when a subject is on the timetable, for the children it is for."""


class Used(TypedDict):
    """A thing a change brought that the standard has not, with when the last change bringing it was made."""

    name: str
    icon: str | None
    last_used: str


class Where(TypedDict):
    """The part of the standard a change changes; `name` is None for the day itself."""

    kind: str
    name: str | None


Change = TypedDict(
    "Change",
    {
        "id": str,
        "children": list[int],
        "from": str,
        "to": str | None,
        "kind": str,
        "where": Where,
        "thing": str | None,
        "replaces": str | None,
        "icon": NotRequired[str | None],
        "author": str | None,
        "created": str,
        "request": NotRequired[str],
    },
)
"""A change to the standard for some children from one day, to another or until further notice;
dates as ISO days, `created` as an ISO time, `icon` the icon of the thing it brings where none of
the standard's things has it, and `request` the key of the request that made it, where one was
given."""


class Content(TypedDict):
    """A thing another holds, as shown."""

    name: str
    icon: str | None


class PackItem(TypedDict):
    """A thing a child brings on a day."""

    name: str
    icon: str | None
    text: str | None
    subject: str | None
    contents: list[Content]
    changed: bool


class StandardError(Exception):
    """A standard that cannot be kept, naming the list and the row that is wrong.

    Attributes:
        field: The list, `things` or `packing`.
        key: The key of the text that tells what is wrong.
        placeholders: The row, counted from 1, and what else the text names.
    """

    def __init__(self, field: str, key: str, **placeholders: str) -> None:
        super().__init__(f"{field}: {key} {placeholders}")
        self.field = field
        self.key = key
        self.placeholders = placeholders


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _rows(value: object) -> list[Any]:
    """The rows of a list a form gives; none where it gives none."""
    return cast(list[Any], value) if isinstance(value, list) else []


def _reach(row: Mapping[str, Any]) -> tuple[str, list[int]]:
    """The `for` and `children` of a row; every child where it says nothing."""
    return _text(row.get("for")) or "all", [int(child) for child in _rows(row.get("children"))]


def parse_standard(things: Sequence[Mapping[str, Any]], packing: Sequence[Mapping[str, Any]]) -> tuple[list[Thing], list[Rule]]:
    """The things and the rules as they are kept, from what a form gives: texts trimmed, children
    as ids, blanks left out.

    Raises:
        StandardError: A thing has no name, or one another has, or an icon that is no mdi icon;
            a part of a thing names no thing; a rule has no subject or names no thing.
    """
    kept_things = list[Thing]()
    named = set[str]()
    for index, row in enumerate(things, 1):
        name = _text(row.get("name"))
        if name is None:
            raise StandardError("things", "thing_without_name", row=str(index))
        if thing_key(name) in named:
            raise StandardError("things", "thing_named_twice", row=str(index), name=name)
        named.add(thing_key(name))
        thing: Thing = {"name": name, "contents": []}
        icon = _text(row.get("icon"))
        if icon is not None:
            if not ICON.match(icon):
                raise StandardError("things", "thing_icon", row=str(index), name=name)
            thing["icon"] = icon
        text = _text(row.get("text"))
        if text is not None:
            thing["text"] = text
        for part_index, part in enumerate(_rows(row.get("contents")), 1):
            held = _text(part.get("thing"))
            if held is None:
                raise StandardError("things", "part_without_thing", row=str(index), name=name, part=str(part_index))
            reach, children = _reach(part)
            thing["contents"].append({"thing": held, "for": reach, "children": children})
        kept_things.append(thing)
    rules = list[Rule]()
    for index, row in enumerate(packing, 1):
        subject = _text(row.get("subject"))
        if subject is None:
            raise StandardError("packing", "rule_without_subject", row=str(index))
        items = [item for item in (_text(item) for item in _rows(row.get("items"))) if item is not None]
        if not items:
            raise StandardError("packing", "rule_without_items", row=str(index), subject=subject)
        reach, children = _reach(row)
        rules.append({"subject": subject, "items": items, "for": reach, "children": children})
    return kept_things, rules


def stored_standard(options: Mapping[str, Any]) -> tuple[list[Thing], list[Rule]]:
    """The things and the rules an entry's options keep; none where they keep none."""
    return parse_standard(options.get(CONF_THINGS) or [], options.get(CONF_PACKING) or [])


def renamed(saved: Sequence[Thing], submitted: Sequence[Thing]) -> tuple[str, str] | None:
    """The old name and the new of the one thing renamed in its place from `saved` to
    `submitted`; None where the things were moved, added or removed, or several renamed.

    As the names saved differ, no other thing submitted then keeps the old name.
    """
    if len(saved) != len(submitted):
        return None
    changed = [index for index, (before, after) in enumerate(zip(saved, submitted)) if before["name"] != after["name"]]
    if len(changed) != 1:
        return None
    return saved[changed[0]]["name"], submitted[changed[0]]["name"]


def _rename(name: str | None, old: str, new: str) -> str | None:
    return new if name is not None and thing_key(name) == thing_key(old) else name


def rename_things(things: Sequence[Thing], old: str, new: str) -> list[Thing]:
    """`things`, with every part that names `old`, whatever its capitals, naming `new`."""
    kept_things = list[Thing]()
    for thing in things:
        copy = thing.copy()
        copy["contents"] = [{**part, "thing": _rename(part["thing"], old, new) or ""} for part in thing["contents"]]
        kept_things.append(copy)
    return kept_things


def rename_rules(rules: Sequence[Rule], old: str, new: str) -> list[Rule]:
    """`rules`, with every item that names `old`, whatever its capitals, naming `new`."""
    return [{**rule, "items": [_rename(item, old, new) or "" for item in rule["items"]]} for rule in rules]


def rename_changes(changes: Sequence[Change], old: str, new: str) -> list[Change]:
    """`changes`, with every thing they bring, take away or change what it holds that names
    `old`, whatever its capitals, naming `new`."""
    kept_changes = list[Change]()
    for change in changes:
        where = change["where"]
        copy = change.copy()
        copy["thing"] = _rename(change["thing"], old, new)
        copy["replaces"] = _rename(change["replaces"], old, new)
        copy["where"] = {"kind": where["kind"], "name": _rename(where["name"], old, new) if where["kind"] == "thing" else where["name"]}
        kept_changes.append(copy)
    return kept_changes


def thing_key(name: str) -> str:
    """The key a thing is known by: its name ignoring case and the spaces around it."""
    return name.strip().lower()


def reaches(reach: str, children: Sequence[int], child: int) -> bool:
    """Whether something for `reach` and `children` is for `child`."""
    return reach == "all" or (child in children) == (reach == "only")


DANISH_SUBJECTS = (
    "Dansk,DAN,DA,DSK;Matematik,MAT,MA;Engelsk,ENG,EN;Tysk,TYS,TY;Fransk,FRA,FR;Spansk,SPA;Idræt,IDR,ID;"
    "Svømning,SVØ;Natur/teknologi,N/T,NT,NAT,Natur og teknologi;Historie,HIS,HI;"
    "Kristendomskundskab,KRI,KR,Kristendom;Samfundsfag,SAM;Geografi,GEO,GE;Biologi,BIO;"
    "Fysik/kemi,FYS,FK,Fysik-kemi;Musik,MUS,MU;Billedkunst,BIL,BK;Madkundskab,MAD,MK,Hjemkundskab;"
    "Håndværk og design,HÅN,HD,H&D,HDÅ;Klassens tid,KLT,KT,KLA;Understøttende undervisning,UUV,UU;"
    "Valgfag,VAL;Børnehaveklasse,BHK;Lektiecafé,LEK;Teknologiforståelse,TEK;2 lærere,2Lær"
)
"""Danish school subjects, each with the abbreviations Aula uses for it."""

# A class marker standing alone at the start or end of a title: "3.B", "3b", "0A", "(6.A)".
_CLASS_MARKER = re.compile(r"^\(?\d{1,2}\.?\s?[a-zæøå]\)?\s+|\s+\(?\d{1,2}\.?\s?[a-zæøå]\)?$", re.IGNORECASE)


def _plain(title: str) -> str:
    return _CLASS_MARKER.sub("", title.strip(), count=1)


def _title_key(title: str) -> str:
    return re.sub(r"[\s./-]", "", _plain(title).lower().replace("&", "og"))


_BUILT_IN = {
    _title_key(alias): names.split(",")[0] for names in DANISH_SUBJECTS.split(";") for alias in names.split(",")
}


def subject_key(title: str) -> str:
    """The key a subject is matched by, the same for each of its names: `IDR`, `3.B IDR` and
    `Idræt` alike."""
    return _title_key(_BUILT_IN.get(_title_key(title), _plain(title)))


CANCELLED = re.compile(r"\b(?:aflyst|cancell?ed)\b", re.IGNORECASE)
"""A lesson's status that says it is not held."""


@dataclass(frozen=True)
class _Dated:
    """A change with what it is compared by."""

    change: Change
    start: date
    end: date | None
    created: datetime
    index: int
    part: tuple[str, str, str]

    @property
    def order(self) -> tuple[date, datetime, int]:
        """What decides between two changes of one part: the later start, then the later made."""
        return self.start, self.created, self.index

    def covers(self, child: int, day: date) -> bool:
        """Whether the change is for `child` on `day`."""
        return child in self.change["children"] and self.start <= day and (self.end is None or day <= self.end)


def where_key(where: Where) -> str:
    """The key of the part of the standard `where` names."""
    name = where["name"] or ""
    if where["kind"] == "subject":
        return subject_key(name)
    return thing_key(name) if where["kind"] == "thing" else ""


def _dated(changes: Sequence[Change]) -> list[_Dated]:
    dated = list[_Dated]()
    for index, change in enumerate(changes):
        about = change["thing"] if change["kind"] == "add" else change["replaces"]
        dated.append(
            _Dated(
                change,
                date.fromisoformat(change["from"]),
                None if change["to"] is None else date.fromisoformat(change["to"]),
                datetime.fromisoformat(change["created"]),
                index,
                (change["where"]["kind"], where_key(change["where"]), thing_key(about or "")),
            )
        )
    return dated


def ends(changes: Sequence[Change], change: Change, child: int) -> date | None:
    """The last day `change` can apply to `child`: its `to`, or the day before a later change of
    the same part for the child takes over until further notice; None where nothing ends it."""
    dated = _dated(changes)
    own = next(item for item in dated if item.change is change)
    if own.end is not None:
        return own.end
    later = [
        other.start
        for other in dated
        if other.end is None and other.part == own.part and child in other.change["children"] and other.order > own.order
    ]
    return min(later) - timedelta(days=1) if later else None


def last_day(changes: Sequence[Change], change: Change) -> date | None:
    """The last day `change` can apply to any of its children; None while it can apply to one
    until further notice."""
    days = [ends(changes, change, child) for child in change["children"]]
    return None if any(day is None for day in days) else max(day for day in days if day is not None)


def kept(changes: Sequence[Change], today: date) -> list[Change]:
    """The changes still kept on `today`: those not ended more than KEPT_AFTER_END ago."""
    return [change for change in changes if (end := last_day(changes, change)) is None or today <= end + KEPT_AFTER_END]


def covering(changes: Sequence[Change], child: int, first: date, last: date) -> list[Change]:
    """The changes for `child` that can apply on a day from `first` to `last`, both included."""
    found = list[Change]()
    for change in changes:
        end = ends(changes, change, child)
        if child in change["children"] and date.fromisoformat(change["from"]) <= last and (end is None or first <= end):
            found.append(change)
    return found


@dataclass(frozen=True)
class Lesson:
    """A lesson of the day, as the timetable has it."""

    title: str
    status: str | None


class _Day:
    """Works out what one child brings on one day."""

    def __init__(self, things: Sequence[Thing], rules: Sequence[Rule], changes: Sequence[Change], child: int, day: date) -> None:
        self._book = {thing_key(thing["name"]): thing for thing in things}
        self._rules = [rule for rule in rules if reaches(rule["for"], rule["children"], child)]
        self._child = child
        won = dict[tuple[str, str, str], _Dated]()
        for item in _dated(changes):
            if item.covers(child, day) and (item.part not in won or item.order > won[item.part].order):
                won[item.part] = item
        self._won = won
        self._icons = {
            thing_key(item.change["thing"] or ""): icon
            for item in sorted(won.values(), key=lambda item: item.order)
            if (icon := item.change.get("icon")) is not None
        }
        self._added = sorted((item for item in won.values() if item.change["kind"] == "add"), key=lambda item: item.order)

    def _holds(self, start: str, target: str) -> bool:
        """Whether the thing `start` is `target` or holds it, however deep."""
        seen = set[str]()
        queue = [start]
        while queue:
            key = queue.pop()
            if key == target:
                return True
            if key in seen:
                continue
            seen.add(key)
            queue.extend(thing_key(part["thing"]) for part in self._book.get(key, {"contents": list[Part]()})["contents"])
        return False

    def _name(self, name: str) -> str:
        thing = self._book.get(thing_key(name))
        return thing["name"] if thing else name.strip()

    def _icon(self, name: str) -> str | None:
        """The icon of the standard's thing `name`, else of the change deciding last that brings it."""
        thing = self._book.get(thing_key(name))
        if thing is not None and "icon" in thing:
            return thing["icon"]
        return self._icons.get(thing_key(name))

    def _added_to(self, kind: str, key: str) -> list[str]:
        return [item.change["thing"] or "" for item in self._added if item.part[:2] == (kind, key)]

    def _contents(self, name: str) -> tuple[list[Content], bool]:
        """What the thing `name` holds for the child, one level deep, with the changes to it, and
        whether a change touched it."""
        key = thing_key(name)
        thing = self._book.get(key)
        held = dict[str, str]()
        touched = False

        def hold(part: str) -> None:
            part_key = thing_key(part)
            if part_key not in held and not self._holds(part_key, key):
                held[part_key] = self._name(part)

        for part in thing["contents"] if thing else []:
            if not reaches(part["for"], part["children"], self._child):
                continue
            change = self._won.get(("thing", key, thing_key(part["thing"])))
            if change is None or change.change["kind"] == "add":
                hold(part["thing"])
            else:
                touched = True
                if change.change["kind"] == "replace":
                    hold(change.change["thing"] or "")
        for added in self._added_to("thing", key):
            if thing_key(added) not in held:
                touched = True
                hold(added)
        return [{"name": name, "icon": self._icon(name)} for name in held.values()], touched

    def _instead(self, subject: str, item: str) -> _Dated | None:
        """The change that decides `item` of `subject`: the subject's own or the day's, the later."""
        found = [
            change
            for change in (self._won.get(("subject", subject, thing_key(item))), self._won.get(("day", "", thing_key(item))))
            if change is not None and change.change["kind"] != "add"
        ]
        return max(found, key=lambda change: change.order) if found else None

    def items(self, lessons: Iterable[Lesson]) -> list[PackItem]:
        """What the child brings for the `lessons` held, in their order, and for the day itself;
        the day's own additions only on a day with lessons held, or where one is made for that
        day alone."""
        held = dict[str, str]()
        for lesson in lessons:
            if not CANCELLED.search(lesson.status or ""):
                held.setdefault(subject_key(lesson.title), lesson.title)
        rows = list[tuple[str | None, str, bool]]()
        for subject, title in held.items():
            for rule in self._rules:
                if subject_key(rule["subject"]) != subject:
                    continue
                for item in rule["items"]:
                    change = self._instead(subject, item)
                    if change is None:
                        rows.append((title, item, False))
                    elif change.change["kind"] == "replace":
                        rows.append((title, change.change["thing"] or "", True))
            rows.extend((title, added, True) for added in self._added_to("subject", subject))
        rows.extend(
            (None, item.change["thing"] or "", True) for item in self._added if item.part[0] == "day" and (held or item.start == item.end)
        )
        shown = dict[str, PackItem]()
        for subject, name, changed in rows:
            if thing_key(name) in shown:
                continue
            thing = self._book.get(thing_key(name))
            contents, touched = self._contents(name)
            shown[thing_key(name)] = {
                "name": self._name(name),
                "icon": self._icon(name),
                "text": thing.get("text") if thing else None,
                "subject": subject,
                "contents": contents,
                "changed": changed or touched,
            }
        return list(shown.values())


def used_things(things: Sequence[Thing], changes: Sequence[Change], child: int) -> list[Used]:
    """The things the changes for `child` bring that the standard has not, each once by its last
    name and icon, with when the last change bringing it was made, the most recently made first."""
    book = {thing_key(thing["name"]) for thing in things}
    found = dict[str, Used]()
    for change in sorted(changes, key=lambda change: datetime.fromisoformat(change["created"]), reverse=True):
        name = (change["thing"] or "").strip()
        key = thing_key(name)
        if child in change["children"] and name and key not in book and key not in found:
            found[key] = {"name": name, "icon": change.get("icon"), "last_used": change["created"]}
    return list(found.values())


def day_pack(
    things: Sequence[Thing], rules: Sequence[Rule], changes: Sequence[Change], child: int, day: date, lessons: Iterable[Lesson]
) -> list[PackItem]:
    """What `child` brings on `day`: the rules for the subjects of its lessons held, in their
    order, each thing once with what it holds for the child, and the changes for the child that
    day applied; what is removed is left out.

    Of the changes of one part - a thing's or a subject's thing, or the day's - the one starting
    last wins, and of two starting the same day the one made last. A thing of a subject is
    decided by the later of the subject's change and the day's. The day's own additions apply on
    a day with lessons held, or where one is for that day alone.
    """
    return _Day(things, rules, changes, child, day).items(lessons)
