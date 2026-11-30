"""Who may read and do what through an entry.

A login that belongs to no one is everyone's: every user reads and does what its options allow. A
login that belongs to a person is theirs: their user reads and does what its options allow, and
every other user reads only what it shares, of the children it does not hide, and does nothing.
Home Assistant itself, as an automation or a script, acts as the login's own.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, cast

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant

from .aula_data import AulaConfigEntry
from .const import (
    CONF_ALLOW_CONTACTS,
    CONF_ALLOW_READ_MESSAGES,
    CONF_HIDDEN_CHILDREN,
    CONF_PERSON,
    CONF_SHARED_READS,
    DEFAULT_SHARED_READS,
    READS,
)
from .family_actions import NotAllowedError, allowed

_READ_OPTIONS = {"messages": CONF_ALLOW_READ_MESSAGES, "contacts": CONF_ALLOW_CONTACTS}


def owner(hass: HomeAssistant, entry: AulaConfigEntry) -> str | None:
    """The id of the user the entry's login belongs to; None where it belongs to no one, or to a
    person who is no user."""
    person = entry.options.get(CONF_PERSON)
    state = hass.states.get(person) if isinstance(person, str) and person else None
    user = state.attributes.get("user_id") if state is not None else None
    return user if isinstance(user, str) else None


def shares(entry: AulaConfigEntry, read: str) -> bool:
    """Whether every user may read `read` through the entry: where its login belongs to no one, or
    shares it."""
    return not entry.options.get(CONF_PERSON) or read in cast(list[str], entry.options.get(CONF_SHARED_READS, DEFAULT_SHARED_READS))


def is_own(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> bool:
    """Whether `user` reads and acts as the login's own: the user it belongs to, any user where it
    belongs to no one, and Home Assistant itself.

    A login whose person is gone, or no user, is no one's own but Home Assistant's: it fails closed.
    """
    if user is None or not entry.options.get(CONF_PERSON):
        return True
    return owner(hass, entry) == user.id


def hidden(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> set[int]:
    """The ids of the children `user` is shown nothing of through the entry: none for its own."""
    if is_own(hass, entry, user):
        return set()
    return {int(child) for child in cast(list[str], entry.options.get(CONF_HIDDEN_CHILDREN) or [])}


def reads(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None, child_id: int | None = None) -> list[str]:
    """What `user` may read through the entry, by the cards' names; of a child, nothing where it is
    hidden from them."""
    enabled = [read for read in READS if read not in _READ_OPTIONS or entry.options.get(_READ_OPTIONS[read], True) is True]
    if is_own(hass, entry, user):
        return enabled
    if child_id is not None and child_id in hidden(hass, entry, user):
        return []
    shared = cast(list[str], entry.options.get(CONF_SHARED_READS, DEFAULT_SHARED_READS))
    return [read for read in enabled if read in shared]


def changes(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> list[str]:
    """What `user` may change in Aula through the entry, by the cards' names: what its options
    allow, for its own alone."""
    return allowed(entry) if is_own(hass, entry, user) else []


def require_read(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None, read: str, child_id: int | None = None) -> None:
    """Refuse a read `user` may not make through the entry.

    Raises:
        NotAllowedError: The login belongs to another, and does not share it, or hides the child.
    """
    if read not in reads(hass, entry, user, child_id):
        raise NotAllowedError("not_shared", f"The login belongs to another, and does not share its {read}")


def require_change(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> None:
    """Refuse a change `user` may not make through the entry, whatever its options allow.

    Raises:
        NotAllowedError: The login belongs to another.
    """
    if not is_own(hass, entry, user):
        raise NotAllowedError("not_own", "The login belongs to another, who alone acts through it")


def _about(item: dict[str, Any], hidden_children: set[int]) -> bool:
    """Whether an item about children is about one not hidden; one about none is about all."""
    children = cast(list[int], item.get("children") or [])
    return not children or any(child not in hidden_children for child in children)


def shown(items: Iterable[dict[str, Any]], own: bool, hidden_children: set[int], personal: dict[str, Any]) -> list[dict[str, Any]]:
    """The items as a user is shown them: those about a hidden child left out, and where the login is
    not the user's own, what is its guardian's alone - what is new or unread to them - as `personal`
    sets it."""
    return [item if own else {**item, **personal} for item in items if _about(item, hidden_children)]
