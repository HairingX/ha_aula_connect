"""The links of Aula's that an entry's pictures are read from, and the addresses given them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field


@dataclass
class PictureLink:
    """Aula's link to a picture as last read, and how to read it again."""

    url: str
    read: float
    """When it was read from Aula, by the monotonic clock."""
    given: float
    """When its address was last given, by the monotonic clock."""
    media_id: int | None
    """The picture's id, or None for an album's cover, read again with the albums."""
    size: str
    """The field of the picture's answer it is, or the cover's place."""


@dataclass
class Pictures:
    """The links of an entry's pictures by the key of their address, and the addresses signed."""

    links: dict[str, PictureLink] = field(default_factory=lambda: dict[str, PictureLink]())
    signed: dict[tuple[str | None, str], tuple[str, float]] = field(default_factory=lambda: dict[tuple[str | None, str], tuple[str, float]]())
    """Each address signed, by the refresh token and the path, with when its signature runs out."""
    reading: dict[int | None, asyncio.Task[bool]] = field(default_factory=lambda: dict[int | None, asyncio.Task[bool]]())
    """The links being read again from Aula, by the picture's id, or None for the albums' covers."""
    failing: bool = False
    """Whether the last picture asked for could not be read."""
