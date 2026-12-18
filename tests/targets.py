"""The devices the actions name a child by, and an action's fields as the contract names its targets."""

from __future__ import annotations

from typing import Any, cast

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.aula_connect.const import DOMAIN

from .contract import CONTRACT


def entry_id_of(hass: HomeAssistant) -> str:
    """The id of the first Aula Connect entry."""
    return hass.config_entries.async_entries(DOMAIN)[0].entry_id


def device_of(hass: HomeAssistant, child_id: int, entry_id: str | None = None) -> str:
    """The id of the device of the child `child_id` under the entry `entry_id`, the first entry's
    where None; an id of no device where the child has none."""
    entry = entry_id or entry_id_of(hass)
    device = dr.async_get(hass).async_get_child_device_by_identifier((DOMAIN, f"{entry}_{child_id}"), entry)
    return f"no device of child {child_id}" if device is None else device.id


def targeted(hass: HomeAssistant, service: str, data: dict[str, Any], entry_id: str | None = None) -> dict[str, Any]:
    """`data`, the fields of the action `service` with its login as `config_entry_id` and its
    children as `child_id` or `child_ids`, as the contract names them: the children by their
    devices, and the login only where the action takes it."""
    fields = CONTRACT["actions"][service]["fields"]["properties"]
    entry = data["config_entry_id"] if "config_entry_id" in data else entry_id or entry_id_of(hass)
    out = {name: value for name, value in data.items() if name not in ("config_entry_id", "child_id", "child_ids")}
    if "config_entry_id" in fields:
        out["config_entry_id"] = entry
    if "child_ids" in data:
        given: Any = data["child_ids"]
        children = cast(list[int], given if isinstance(given, list) else [given])
        out["device_id"] = [device_of(hass, child, entry) for child in children]
    elif data.get("child_id") is not None:
        out["device_id"] = device_of(hass, data["child_id"], entry)
    return out
