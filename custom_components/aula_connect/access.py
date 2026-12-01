"""Who may do what through an entry.

A login that belongs to a person has two sets of rights: its owner's, for that person's user, and
the shared ones, for everyone else - other users, wall screens, and an automation, which Home
Assistant runs without a user. A script or an assistant acts with the context, and so the rights,
of the user who starts it or speaks to it. A login that belongs to no one has the shared ones
alone, for everyone. What becomes an entity, which every user reads, is what is shared.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant

from .aula_data import AulaConfigEntry
from .const import CONF_PERSON
from .family_actions import NotAllowedError
from .rights import owner_rights, shared_rights


def owner(hass: HomeAssistant, entry: AulaConfigEntry) -> str | None:
    """The id of the user the entry's login belongs to; None where it belongs to no one, or to a
    person who is no user."""
    person = entry.options.get(CONF_PERSON)
    state = hass.states.get(person) if isinstance(person, str) and person else None
    user = state.attributes.get("user_id") if state is not None else None
    return user if isinstance(user, str) else None


def is_own(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> bool:
    """Whether the login is `user`'s own: theirs, or no one's.

    A login whose person is gone, or no user, is no one's own: it fails closed.
    """
    if not entry.options.get(CONF_PERSON):
        return True
    return user is not None and owner(hass, entry) == user.id


def rights(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> list[str]:
    """What `user` may do through the entry; None is no user, as in an automation."""
    if entry.options.get(CONF_PERSON) and is_own(hass, entry, user):
        return owner_rights(entry)
    return shared_rights(entry)


def sees_unread(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None) -> bool:
    """Whether `user` is shown what is unread to the login's guardian."""
    return "unread" in rights(hass, entry, user)


def require(hass: HomeAssistant, entry: AulaConfigEntry, user: User | None, right: str) -> None:
    """Refuse what `user` may not do through the entry.

    Raises:
        NotAllowedError: The entry's options do not let them.
    """
    if right not in rights(hass, entry, user):
        raise NotAllowedError("not_allowed", f"The login's options do not allow {right.replace('_', ' ')} for this user")


def shown(items: Iterable[dict[str, Any]], unread: bool, personal: dict[str, Any]) -> list[dict[str, Any]]:
    """The items as a user is shown them: without the right to see what is unread, nothing is
    unread to them, as `personal` sets it."""
    return [item if unread else {**item, **personal} for item in items]
