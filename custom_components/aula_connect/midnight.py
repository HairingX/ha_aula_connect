"""The institutions' midnight, as a moment to act at."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_time

from .const import institution_midnight, institution_today


@callback
def async_track_midnight(hass: HomeAssistant, action: Callable[[datetime], Any]) -> CALLBACK_TYPE:
    """Run `action` at each of the institutions' midnights, whatever Home Assistant's time zone,
    until the returned callback is called."""
    job = HassJob(action, cancel_on_shutdown=True)
    stop: list[CALLBACK_TYPE] = []

    @callback
    def arm() -> None:
        stop[:] = [async_track_point_in_time(hass, fired, institution_midnight(institution_today() + timedelta(days=1)))]

    @callback
    def fired(now: datetime) -> None:
        arm()
        hass.async_run_hass_job(job, now)

    arm()
    return lambda: stop[0]()
