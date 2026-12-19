"""The family's standard of what to bring - rules of what a subject, the day or a thing brings, for
the children they reach - and its dated changes, worked out into what a child brings on a day."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from typing import Any, TypedDict, cast

from homeassistant.util.ulid import ulid_now

from .const import INSTITUTION_ZONE
from .enums import lesson_held, lesson_status

REACH_KINDS = ["all", "only", "except"]
"""Which children a rule is for: every child, only those named, or every child but those."""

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
"""An icon a thing may have: one of Material Design Icons."""


class Thing(TypedDict):
    """A thing, known by its name ignoring case, with its icon or None."""

    name: str
    icon: str | None


class Used(TypedDict):
    """A thing a change brought that the standard has not, with the local day the last change bringing it was made."""

    name: str
    icon: str | None
    last_used: str


class Where(TypedDict):
    """The part of the standard a rule or a change is of; `name` is None for the day itself."""

    kind: str
    name: str | None


class Rule(TypedDict):
    """A rule of the standard: the things always brought where it names, for the children it reaches."""

    id: str
    where: Where
    things: list[str]
    reach: str
    children: list[int]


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
        "author": str | None,
        "created": str,
    },
)
"""A change to the standard for some children from one day to another, both included, or until
further notice; dates as ISO days, `created` as an ISO time."""


class Content(TypedDict):
    """A thing another holds, as shown."""

    name: str
    icon: str | None


class PackItem(TypedDict):
    """A thing a child brings on a day, with the ids of the changes of the day that touch it."""

    name: str
    key: str
    icon: str | None
    subject: str | None
    subject_key: str | None
    contents: list[Content]
    changed: bool
    change_ids: list[str]


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _rows(value: object) -> list[Any]:
    """The rows of a list kept; none where there are none."""
    return cast(list[Any], value) if isinstance(value, list) else []


def _reach(row: Mapping[str, Any]) -> tuple[str, list[int]]:
    """The `for` and `children` of a row; every child where it says nothing."""
    return _text(row.get("for")) or "all", [int(child) for child in _rows(row.get("children"))]


def standard_from_options(things: Sequence[Mapping[str, Any]], packing: Sequence[Mapping[str, Any]]) -> tuple[list[Thing], list[Rule]]:
    """The things and the rules of a standard as an entry's options kept it: each thing with its
    icon, its text left out; what it held as a rule of the thing for each set of children, in the
    order first named; and each packing rule as a rule of its subject. Rows without a name, a
    subject or things are left out."""
    kept_things = list[Thing]()
    rules = list[Rule]()
    for row in things:
        name = _text(row.get("name"))
        if name is None:
            continue
        kept_things.append({"name": name, "icon": _text(row.get("icon"))})
        held: dict[tuple[str, tuple[int, ...]], list[str]] = {}
        for part in _rows(row.get("contents")):
            if (thing := _text(part.get("thing"))) is not None:
                reach, children = _reach(part)
                held.setdefault((reach, tuple(children)), []).append(thing)
        for (reach, children), items in held.items():
            held_rule: Rule = {"id": ulid_now(), "where": {"kind": "thing", "name": name}, "things": items, "reach": reach, "children": list(children)}
            rules.append(held_rule)
    for row in packing:
        subject = _text(row.get("subject"))
        items = [item for item in (_text(item) for item in _rows(row.get("items"))) if item is not None]
        if subject is not None and items:
            reach, children = _reach(row)
            subject_rule: Rule = {"id": ulid_now(), "where": {"kind": "subject", "name": subject}, "things": items, "reach": reach, "children": children}
            rules.append(subject_rule)
    return kept_things, rules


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


def _part(where: Where) -> tuple[str, str]:
    return where["kind"], where_key(where)


def _distinct(names: Iterable[str]) -> list[str]:
    """`names`, each once by its key, in the order first named."""
    found: dict[str, str] = {}
    for name in names:
        found.setdefault(thing_key(name), name)
    return list(found.values())


def _without(rule: Rule, child: int) -> Rule | None:
    """`rule` no longer for `child`; None where it is then for no child."""
    if rule["reach"] == "only":
        children = [other for other in rule["children"] if other != child]
        return {**rule, "children": children} if children else None
    return {**rule, "reach": "except", "children": [*rule["children"], child]}


def _with(rule: Rule, child: int) -> Rule:
    """`rule` for `child` too."""
    if rule["reach"] == "only":
        return {**rule, "children": [*rule["children"], child]}
    children = [other for other in rule["children"] if other != child]
    return {**rule, "reach": "except" if children else "all", "children": children}


def standard_applied(rules: Sequence[Rule], child: int, kind: str, where: Where, thing: str | None, replaces: str | None) -> list[Rule]:
    """`rules`, the standard, with the change `kind` of `where` applied for `child` alone: `thing`
    added, `replaces` removed, or `replaces` replaced with `thing`.

    Where the things the child brings there change, the child is taken out of the rules of that
    part reaching it, a rule left for no child deleted, and put in the rule of that part bringing
    just the things it brings then, or a new rule for it alone; where they do not, `rules` are
    returned as they are.
    """
    part = _part(where)
    reaching = {index for index, rule in enumerate(rules) if _part(rule["where"]) == part and reaches(rule["reach"], rule["children"], child)}
    now = _distinct(name for index in sorted(reaching) for name in rules[index]["things"])
    keys = [thing_key(name) for name in now]
    if kind == "add":
        if thing_key(thing or "") in keys:
            return list(rules)
        after = [*now, thing or ""]
    else:
        if thing_key(replaces or "") not in keys:
            return list(rules)
        at = keys.index(thing_key(replaces or ""))
        after = [*now[:at], *now[at + 1 :]]
        if kind == "replace" and thing_key(thing or "") not in {thing_key(name) for name in after}:
            after.insert(at, thing or "")
    changed = list[Rule]()
    for index, rule in enumerate(rules):
        left = _without(rule, child) if index in reaching else rule
        if left is not None:
            changed.append(left)
    if after:
        wanted = {thing_key(name) for name in after}
        same = next(
            (index for index, rule in enumerate(changed) if _part(rule["where"]) == part and {thing_key(name) for name in rule["things"]} == wanted),
            None,
        )
        if same is None:
            changed.append({"id": ulid_now(), "where": {"kind": where["kind"], "name": where["name"]}, "things": after, "reach": "only", "children": [child]})
        else:
            changed[same] = _with(changed[same], child)
    return changed


def named_things(rules: Iterable[Rule], changes: Iterable[Change]) -> set[str]:
    """The keys of every thing `rules` and `changes` name: brought, taken away or holding others."""
    found = set[str]()
    for rule in rules:
        found.update(thing_key(name) for name in rule["things"])
        if rule["where"]["kind"] == "thing":
            found.add(where_key(rule["where"]))
    for change in changes:
        found.update(thing_key(name) for name in (change["thing"], change["replaces"]) if name is not None)
        if change["where"]["kind"] == "thing":
            found.add(where_key(change["where"]))
    return found


def standard_things(things: Sequence[Thing], rules: Sequence[Rule]) -> list[Thing]:
    """The things the standard `rules` name, in the order of `things`."""
    named = named_things(rules, [])
    return [thing for thing in things if thing_key(thing["name"]) in named]


class _Day:
    """Works out what one child brings on one day."""

    def __init__(self, things: Sequence[Thing], rules: Sequence[Rule], changes: Sequence[Change], child: int, day: date) -> None:
        self._book = {thing_key(thing["name"]): thing for thing in things}
        self._holders = [rule for rule in rules if rule["where"]["kind"] == "thing"]
        self._rules = [rule for rule in rules if reaches(rule["reach"], rule["children"], child)]
        won = dict[tuple[str, str, str], _Dated]()
        for item in _dated(changes):
            if item.covers(child, day) and (item.part not in won or item.order > won[item.part].order):
                won[item.part] = item
        self._won = won
        self._added = sorted((item for item in won.values() if item.change["kind"] == "add"), key=lambda item: item.order)

    def _standard(self, kind: str, key: str) -> list[str]:
        """What the child's rules of the part `kind` and `key` bring, each once."""
        return _distinct(name for rule in self._rules if _part(rule["where"]) == (kind, key) for name in rule["things"])

    def _holds(self, start: str, target: str) -> bool:
        """Whether the thing `start` is `target` or holds it, however deep, for any child."""
        seen = set[str]()
        queue = [start]
        while queue:
            key = queue.pop()
            if key == target:
                return True
            if key in seen:
                continue
            seen.add(key)
            queue.extend(thing_key(name) for rule in self._holders if where_key(rule["where"]) == key for name in rule["things"])
        return False

    def _name(self, name: str) -> str:
        thing = self._book.get(thing_key(name))
        return thing["name"] if thing else name.strip()

    def _icon(self, name: str) -> str | None:
        thing = self._book.get(thing_key(name))
        return thing["icon"] if thing else None

    def _added_to(self, kind: str, key: str) -> list[str]:
        return [item.change["thing"] or "" for item in self._added if item.part[:2] == (kind, key)]

    def _contents(self, name: str) -> tuple[list[Content], bool]:
        """What the thing `name` holds for the child, one level deep, with the changes to it, and
        whether a change touched it."""
        key = thing_key(name)
        held = dict[str, str]()
        touched = False

        def hold(part: str) -> None:
            part_key = thing_key(part)
            if part_key not in held and not self._holds(part_key, key):
                held[part_key] = self._name(part)

        for part in self._standard("thing", key):
            change = self._won.get(("thing", key, thing_key(part)))
            if change is None or change.change["kind"] == "add":
                hold(part)
            else:
                touched = True
                if change.change["kind"] == "replace":
                    hold(change.change["thing"] or "")
        for added in self._added_to("thing", key):
            if thing_key(added) not in held:
                touched = True
                hold(added)
        return [{"name": name, "icon": self._icon(name)} for name in held.values()], touched

    def _instead(self, subject: str | None, item: str) -> _Dated | None:
        """The change that decides `item` of `subject`, or of the day itself where None: the
        subject's own or the day's, the later."""
        found = [
            change
            for change in (
                None if subject is None else self._won.get(("subject", subject, thing_key(item))),
                self._won.get(("day", "", thing_key(item))),
            )
            if change is not None and change.change["kind"] != "add"
        ]
        return max(found, key=lambda change: change.order) if found else None

    def _touching(self, key: str, held: Mapping[str, str]) -> list[str]:
        """The ids of the changes of the day that touch the thing `key`: that bring it where they
        apply, or change what it holds."""
        found = list[_Dated]()
        for item in sorted(self._won.values(), key=lambda item: item.order):
            kind, part = item.part[0], item.part[1]
            applies = kind == "thing" or (part in held if kind == "subject" else bool(held) or item.start == item.end)
            brings = item.change["kind"] != "remove" and thing_key(item.change["thing"] or "") == key and applies
            if brings or (kind == "thing" and part == key):
                found.append(item)
        return [item.change["id"] for item in found]

    def _decided(self, subject: str | None, title: str | None, items: Iterable[str]) -> list[tuple[str | None, str, bool]]:
        rows = list[tuple[str | None, str, bool]]()
        for item in items:
            change = self._instead(subject, item)
            if change is None:
                rows.append((title, item, False))
            elif change.change["kind"] == "replace":
                rows.append((title, change.change["thing"] or "", True))
        return rows

    def items(self, lessons: Iterable[Lesson]) -> list[PackItem]:
        """What the child brings for the `lessons` held, in their order, and for the day itself;
        the day's own things only on a day with lessons held, or where a change adds one for that
        day alone."""
        held = dict[str, str]()
        for lesson in lessons:
            # What is brought for a lesson of a status not known is brought all the same.
            if lesson_held(lesson_status(lesson.status)) is not False:
                held.setdefault(subject_key(lesson.title), lesson.title)
        rows = list[tuple[str | None, str, bool]]()
        for subject, title in held.items():
            rows += self._decided(subject, title, self._standard("subject", subject))
            rows.extend((title, added, True) for added in self._added_to("subject", subject))
        if held:
            rows += self._decided(None, None, self._standard("day", ""))
        rows.extend(
            (None, item.change["thing"] or "", True) for item in self._added if item.part[0] == "day" and (held or item.start == item.end)
        )
        shown = dict[str, PackItem]()
        for subject, name, changed in rows:
            if thing_key(name) in shown:
                continue
            contents, touched = self._contents(name)
            shown[thing_key(name)] = {
                "name": self._name(name),
                "key": thing_key(name),
                "icon": self._icon(name),
                "subject": subject,
                "subject_key": None if subject is None else subject_key(subject),
                "contents": contents,
                "changed": changed or touched,
                "change_ids": self._touching(thing_key(name), held),
            }
        return list(shown.values())


def used_things(things: Sequence[Thing], rules: Sequence[Rule], changes: Sequence[Change], child: int) -> list[Used]:
    """The things the changes for `child` bring that the standard `rules` name not, each once by
    its name and icon in `things`, with the local day the last change bringing it was made, the
    most recently made first."""
    book = {thing_key(thing["name"]): thing for thing in things}
    standard = named_things(rules, [])
    found = dict[str, Used]()
    for change in sorted(changes, key=lambda change: datetime.fromisoformat(change["created"]), reverse=True):
        name = (change["thing"] or "").strip()
        key = thing_key(name)
        if child in change["children"] and name and key not in standard and key not in found:
            thing = book.get(key)
            day = datetime.fromisoformat(change["created"]).astimezone(INSTITUTION_ZONE).date().isoformat()
            found[key] = {"name": thing["name"] if thing else name, "icon": thing["icon"] if thing else None, "last_used": day}
    return list(found.values())


def day_pack(
    things: Sequence[Thing], rules: Sequence[Rule], changes: Sequence[Change], child: int, day: date, lessons: Iterable[Lesson]
) -> list[PackItem]:
    """What `child` brings on `day`: what the standard's rules reaching it bring for the subjects
    of its lessons held, in their order, and for the day itself, each thing once, named and shown
    as `things` have it, with what it holds for the child, and the changes for the child that day
    applied; what is removed is left out.

    Of the changes of one part - a thing's or a subject's thing, or the day's - the one starting
    last wins, and of two starting the same day the one made last. A thing of a subject is
    decided by the later of the subject's change and the day's. The day's own things apply on a
    day with lessons held, or where a change adds one for that day alone.
    """
    return _Day(things, rules, changes, child, day).items(lessons)
