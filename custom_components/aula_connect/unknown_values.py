"""One repair issue for each value Aula sends that Aula Connect does not know, shared by every login.

An issue is named by the field and the value alone, so that every login meeting the value raises
the same one. It is persistent, and goes only once the library knows the value, or with the last
login.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from hashlib import sha256
import json

from aula_connect import Anomaly, AnomalyKind, known_value
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import ANOMALY_HELP, DOMAIN

PREFIX = "unknown_value_"
"""What the id of every issue of an unknown value starts with."""


def unknown_value_issue_id(field: str, value: str | int | float | bool) -> str:
    """The id of the repair issue of `value` met in `field`."""
    return PREFIX + sha256(f"{field}\n{json.dumps(value, sort_keys=True)}".encode()).hexdigest()[:8]


@callback
def report_unknown_values(hass: HomeAssistant, anomalies: Iterable[Anomaly]) -> None:
    """Raise the repair issue of each value among `anomalies` that the library does not know."""
    for anomaly in anomalies:
        if anomaly.kind is not AnomalyKind.UNKNOWN_VALUE or anomaly.field is None or anomaly.value is None:
            continue
        told = {"field": anomaly.field, "value": json.dumps(anomaly.value, sort_keys=True)}
        ir.async_create_issue(
            hass,
            DOMAIN,
            unknown_value_issue_id(anomaly.field, anomaly.value),
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=AnomalyKind.UNKNOWN_VALUE.value,
            translation_placeholders=told,
            data=dict(told),
            learn_more_url=ANOMALY_HELP[AnomalyKind.UNKNOWN_VALUE],
        )


def _known(data: Mapping[str, str | int | float | None]) -> bool:
    """Whether the value an issue's `data` names is one the library knows, or is read no more."""
    try:
        return known_value(str(data["field"]), json.loads(str(data["value"])))
    except (KeyError, ValueError):
        return True


@callback
def forget_known_values(hass: HomeAssistant) -> None:
    """Delete the issue of each value the library now knows, or of a field it reads no more."""
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        issue = registry.issues[domain, issue_id]
        if domain == DOMAIN and issue_id.startswith(PREFIX) and _known(issue.data or {}):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


@callback
def forget_unknown_values(hass: HomeAssistant) -> None:
    """Delete the issue of every unknown value."""
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(PREFIX):
            ir.async_delete_issue(hass, DOMAIN, issue_id)
