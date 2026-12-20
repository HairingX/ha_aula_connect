"""Diagnostics of an Aula login: how its reading goes, and Aula's answers with who someone is
replaced; no credentials."""

from __future__ import annotations

import asyncio
import secrets
from datetime import timedelta
from typing import Any

from aula_connect.api.models.module import AulaChildProfile
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from . import family_actions
from .aula_data import AulaConfigEntry
from .const import DOMAIN, institution_midnight, institution_today
from .redact import error_text

READ_DAYS = 21
"""The days from the start of this week that the answers cover: three weeks, the longest period
the week's subscription takes."""


_KEY_LOCK: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}.pseudonym_key_lock")


async def pseudonym_key(hass: HomeAssistant) -> bytes:
    """The secret that replaces each value in Aula's answers by the same one, made once and kept."""
    if _KEY_LOCK not in hass.data:
        hass.data[_KEY_LOCK] = asyncio.Lock()
    async with hass.data[_KEY_LOCK]:
        store: Store[dict[str, str]] = Store(hass, 1, f"{DOMAIN}.pseudonym_key", private=True)
        saved = await store.async_load()
        if saved is None or "key" not in saved:
            saved = {"key": secrets.token_hex(32)}
            await store.async_save(saved)
    return bytes.fromhex(saved["key"])


async def _check(hass: HomeAssistant, entry: AulaConfigEntry, child: AulaChildProfile) -> dict[str, Any]:
    """What reporting the child sick would do, as yes and no alone: none of the child's data."""
    try:
        check = await family_actions.check_sick_report(hass, entry.runtime_data, child)
    except family_actions.FamilyActionError as err:
        return {"error": err.translation_key}
    return {"route": check["route"], **check["sick_report"]}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: AulaConfigEntry) -> dict[str, Any]:
    """How the entry's reading of Aula goes, and everything Aula answers now, with who someone is
    replaced.

    The MitID user ID and the tokens are credentials, and are never included. Each read is made
    again first; every id, name, contact detail and link in the answers is replaced by another of
    its length, the same one each time. Each of the entry's own reads whose latest attempt failed
    is named with its error and when. The report of the latest probe of the widgets' services,
    where an administrator made one, is added as it is.
    """
    runtime = entry.runtime_data
    today = institution_today()
    start = institution_midnight(today - timedelta(days=today.weekday()))
    try:
        failed = await runtime.client.read_everything(start, start + timedelta(days=READ_DAYS))
    except Exception as error:
        failed = [error_text(error)]
    answers = runtime.client.responses(await pseudonym_key(hass))
    data_coordinator = runtime.data_coordinator
    calendar_coordinator = runtime.calendar_coordinator
    data = data_coordinator.data
    return {
        "entry": {"version": entry.version, "minor_version": entry.minor_version, "state": entry.state.value},
        "aula_api_version": data_coordinator.aula_version,
        "data": {
            "last_update_success": data_coordinator.last_update_success,
            "last_exception": error_text(data_coordinator.last_exception) if data_coordinator.last_exception else None,
            "profiles": len(data.profiles) if data else None,
            "children": len(data.children) if data else None,
            "daily_overviews": len(data.daily_overviews) if data else None,
            "message_threads": len(data.message_threads) if data else None,
            "notifications": len(data.notifications) if data else None,
            "threads_not_as_notified": data_coordinator.mismatches,
        },
        "widgets": {
            "weekly_plans": data_coordinator.weekly_plans_supported(),
            "easyiq_weekplan": data_coordinator.easyiq_weekplan_supported(),
            "reminders": data_coordinator.reminders_supported(),
            "newsletter": data_coordinator.newsletter_supported(),
            "assignments": data_coordinator.assignments_supported(),
        },
        "calendar": {
            "last_update_success": calendar_coordinator.last_update_success,
            "last_exception": (
                error_text(calendar_coordinator.last_exception) if calendar_coordinator.last_exception else None
            ),
        },
        "anomalies": [
            {
                "kind": anomaly.kind.value,
                "detail": anomaly.detail,
                "field": anomaly.field,
                "value": anomaly.value,
                "last_seen": anomaly.last_seen.isoformat(),
            }
            for anomaly in runtime.client.anomalies()
        ],
        "read_failures": sorted(
            (
                failure
                for failures in (
                    data_coordinator.failures,
                    runtime.posts_coordinator.failures,
                    runtime.albums_coordinator.failures,
                    runtime.contacts_coordinator.failures,
                    runtime.plans.failures,
                )
                for failure in failures.as_list()
            ),
            key=lambda failure: failure["at"],
        ),
        "aula": {"not_read": failed, **answers},
        "sick_report_checks": [await _check(hass, entry, child) for child in (data.children if data else [])],
        # The probe's report names steps, fields and cookies, never a value of one.
        "widget_probe": None if runtime.client.widget_probe is None else runtime.client.widget_probe.as_dict(),
    }
