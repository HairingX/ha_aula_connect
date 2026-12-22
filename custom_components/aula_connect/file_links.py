"""The links of Aula's that an entry's files are read from, and the addresses given them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from .addresses import Signed


@dataclass(frozen=True)
class Source:
    """Where a link is read from again: the news feed, a thread or a video of the gallery."""

    right: str
    """The right that lets a user read it."""
    thread_id: int | None = None
    page: int | None = None
    """The page of threads the thread was listed on, where known."""
    media_id: int | None = None


NEWS = Source("news_read")


@dataclass
class FileLink:
    """Aula's link to a file as last read, and how to read it again."""

    url: str
    read: float
    """When it was read from Aula, by the monotonic clock."""
    given: float
    """When its address was last given, by the monotonic clock."""
    source: Source
    name: str
    format: str


@dataclass
class Files:
    """The links of an entry's files by the key of their address, and the addresses signed."""

    links: dict[str, FileLink] = field(default_factory=lambda: dict[str, FileLink]())
    signed: Signed = field(default_factory=lambda: Signed())
    reading: dict[Source, asyncio.Task[bool]] = field(default_factory=lambda: dict[Source, asyncio.Task[bool]]())
    """The links being read again from Aula, by where they are read from."""
    failing: bool = False
    """Whether the last file asked for could not be read."""
