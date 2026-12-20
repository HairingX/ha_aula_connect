"""Periods of dates read from Aula in parts: what a coordinator has read of them already, and
what is read of Aula now for the rest."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime

from homeassistant.exceptions import ConfigEntryAuthFailed

from .const import institution_midnight

type Days = tuple[date, date]
"""A first day and the day after the last."""


def split_days(days: Days, read: Days | None) -> tuple[Days | None, list[Days]]:
    """The part of `days` within `read`, and the parts of `days` outside it."""
    start, end = days
    if read is None or read[1] <= start or end <= read[0]:
        return None, [days]
    inside = (max(start, read[0]), min(end, read[1]))
    outside = [part for part in ((start, inside[0]), (inside[1], end)) if part[0] < part[1]]
    return inside, outside


async def async_sources[T](
    days: Days,
    read: Days | None,
    cached: Callable[[], list[T]],
    read_period: Callable[[datetime, datetime], Awaitable[list[T] | None]],
) -> list[tuple[Days, list[T]]] | None:
    """What the coordinator holds for the part of `days` it read, and what Aula says now for the
    rest, by part; None where Aula could not be read for a part."""
    inside, outside = split_days(days, read)
    sources = list[tuple[Days, list[T]]]()
    if inside is not None:
        sources.append((inside, cached()))
    for part in outside:
        try:
            items = await read_period(institution_midnight(part[0]), institution_midnight(part[1]))
        except ConfigEntryAuthFailed:
            # Logging in again is asked for already.
            items = None
        if items is None:
            return None
        sources.append((part, items))
    return sources
