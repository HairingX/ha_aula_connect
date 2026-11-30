"""What an entry's options let be done through its login: its owner's rights, the shared ones,
and what of them it must read Aula for or tell in its entities."""

from __future__ import annotations

from typing import cast

from homeassistant.config_entries import ConfigEntry

from .const import CONF_OWNER_RIGHTS, CONF_PERSON, CONF_SHARED_RIGHTS, DEFAULT_SHARED_RIGHTS, RIGHTS


def owner_rights(entry: ConfigEntry) -> list[str]:
    """What the user the login belongs to may do through it."""
    return [right for right in RIGHTS if right in cast(list[str], entry.options.get(CONF_OWNER_RIGHTS, RIGHTS))]


def shared_rights(entry: ConfigEntry) -> list[str]:
    """What everyone but the login's owner may do through it, and what of it becomes entities:
    all of it, until the options say otherwise, where it belongs to no one."""
    default = DEFAULT_SHARED_RIGHTS if entry.options.get(CONF_PERSON) else RIGHTS
    return [right for right in RIGHTS if right in cast(list[str], entry.options.get(CONF_SHARED_RIGHTS, default))]


def used(entry: ConfigEntry) -> set[str]:
    """What anyone may do through the entry: what it must read Aula for."""
    return {*shared_rights(entry), *(owner_rights(entry) if entry.options.get(CONF_PERSON) else [])}


def shares(entry: ConfigEntry, right: str) -> bool:
    """Whether everyone may `right` through the entry, so that an entity may tell it."""
    return right in shared_rights(entry)
