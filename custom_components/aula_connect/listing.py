"""What a user is shown of the changes listed until they are settled.

A change is shown to every user it can hold back, by the rule the lock holds back by: through the
login that sent it, for a change of the login's own, or through any login with an enabled device
of one of its children, where the user has the right of the change, or of a change that can clash
with it. What only some may read - a thread's subject, a reply's text, a comment - is told only
to them, and named untold to the rest.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any, cast

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant

from . import access
from .aula_data import AulaConfigEntry
from .child_day import series_days
from .clash import KINDS, clashing
from .const import DOMAIN
from .devices import entry_children
from .family_actions import counted
from .presence_plans import PLAN_DAYS
from .unsettled import Unsettled, declared, unsettled_of

THREADS = frozenset({"thread/reply", "thread/mark_read", "thread/mark_unread"})
"""The changes of a thread, whose subject and text are told only to a user who reads the messages."""


TIMES = "plan"
"""The group of the changes of a child's times."""


def _covers(about: Mapping[str, Any], first: date, after: date) -> list[date]:
    """The dates from `first` to the day before `after` that a change of the times `about` covers."""
    start = date.fromisoformat(about["start"])
    end = None if about["end"] is None else date.fromisoformat(about["end"])
    return series_days(about["repeat"], start, end, first, after)


def days_of(command: str, about: Mapping[str, Any]) -> list[str]:
    """The dates within PLAN_DAYS of its start that a change `command` of a child's times, `about`
    what it is about, covers, a series on each date it repeats on; none for any other change."""
    if TIMES not in KINDS.get(command, frozenset()) or about["start"] is None:
        return []
    start = date.fromisoformat(about["start"])
    return [day.isoformat() for day in _covers(about, start, start + timedelta(days=PLAN_DAYS))]


def needed(command: str) -> set[str]:
    """The rights any of which shows a change `command`: its own, and those of the changes that
    can clash with it."""
    return {declared(other).right for other in clashing(command) | {command}} - {""}


def _entry(hass: HomeAssistant, entry_id: Any) -> AulaConfigEntry | None:
    found = hass.config_entries.async_get_entry(str(entry_id))
    return None if found is None or found.domain != DOMAIN else cast(AulaConfigEntry, found)


def _may(hass: HomeAssistant, config: AulaConfigEntry, user: User | None, rights: set[str]) -> bool:
    return bool(rights & set(access.rights(hass, config, user)))


def shown_children(hass: HomeAssistant, user: User | None, listed: Unsettled) -> list[int] | None:
    """The children of the listed change the user is shown it for, none for a change of the
    login's own or one without children; None where it is not shown to them."""
    rights = needed(listed["command"])
    if not listed["children"]:
        sender = _entry(hass, listed["arguments"].get("entry_id"))
        return [] if sender is not None and _may(hass, sender, user, rights) else None
    children = set[int]()
    for config in cast(list[AulaConfigEntry], hass.config_entries.async_entries(DOMAIN)):
        if _may(hass, config, user, rights):
            children |= {child for child, enabled in entry_children(hass, config.entry_id).items() if enabled}
    shown = sorted(children & set(listed["children"]))
    return shown or None


def shown(hass: HomeAssistant, user: User | None, listed: Unsettled) -> dict[str, Any] | None:
    """The listed change as the user is told it, None where it is not shown to them: `id`,
    `command`, `groups`, the groups the change belongs to, which meet those of a change it clashes
    with, the login it went through as `entry_id`, `status`, `sent`, `about`, `fingerprint`, equal for
    two changes that do the same, `child_ids` they are shown it for, `found`, what a read back found of
    each of those, in their order, and `title`, `comment` and `text`, each null where there is none
    or where the user may not read it, then named in `untold`."""
    children = shown_children(hass, user, listed)
    if children is None:
        return None
    arguments = listed["arguments"]
    sender = _entry(hass, arguments.get("entry_id"))
    reads = sender is not None and "messages_read" in access.rights(hass, sender, user)
    told: dict[str, Any] = {"title": listed["title"], "comment": arguments.get("comment"), "text": arguments.get("text")}
    withheld = {
        "title": listed["command"] in THREADS and not reads,
        "comment": not counted(hass, listed) <= set(children),
        "text": not reads,
    }
    untold = [name for name, value in told.items() if value not in (None, "") and withheld[name]]
    return {
        "id": listed["id"],
        "command": listed["command"],
        "groups": sorted(KINDS.get(listed["command"], frozenset())),
        "entry_id": arguments.get("entry_id"),
        "status": listed["status"],
        "sent": listed["sent"],
        "about": {**listed["about"], "days": days_of(listed["command"], listed["about"])},
        "fingerprint": hashlib.sha256(listed["same"].encode()).hexdigest()[:16],
        "child_ids": children,
        "found": found(listed, children),
        **{name: None if name in untold else value for name, value in told.items()},
        "untold": untold,
    }


def found(listed: Unsettled, children: list[int]) -> list[dict[str, Any]]:
    """What a read back of the listed change found of each of `children` so far, each `child_id`
    with its `status`, in their order."""
    parts = listed["parts"]
    return [{"child_id": child, "status": parts[str(child)]} for child in children if str(child) in parts]


def times_listed(hass: HomeAssistant, user: User | None, child_id: int) -> Callable[[date], list[str]]:
    """The ids of the listed changes of the child's times shown to the user that cover a date, a
    series on each date it repeats on, as they are listed now."""
    found = [
        (change["id"], change["about"])
        for change in changes_for(hass, user)["changes"]
        if TIMES in change["groups"] and child_id in change["child_ids"] and change["about"]["start"] is not None
    ]

    def on(day: date) -> list[str]:
        return [listed_id for listed_id, about in found if _covers(about, day, day + timedelta(days=1))]

    return on


def changes_for(hass: HomeAssistant, user: User | None) -> dict[str, Any]:
    """The listed changes shown to the user, as `shown` tells each, the oldest first."""
    listed = (shown(hass, user, change) for change in unsettled_of(hass).changes)
    return {"changes": [change for change in listed if change is not None]}
