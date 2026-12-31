"""The links of Aula's that an entry's files are read from, and the addresses given them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import NamedTuple

from .addresses import Signed


@dataclass(frozen=True)
class Source:
    """Where a link is read from again: the news feed, a thread, a video or an album of the gallery,
    the newest albums or a contact list."""

    right: str
    """The right that lets a user read it."""
    thread_id: int | None = None
    page: int | None = None
    """The page of threads the thread was listed on, where known."""
    media_id: int | None = None
    album_id: int | None = None
    contact_group_id: int | None = None


NEWS = Source("news_read")
ALBUMS = Source("gallery_read")


class Linked(NamedTuple):
    """A link of Aula's to a file, with the file's name and what it can be shown as."""

    url: str
    name: str
    format: str
    person: bool = False
    """Whether it is a person's picture, named after them."""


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
    person: bool


@dataclass
class Files:
    """The links of an entry's files by the key of their address, and the addresses signed."""

    links: dict[str, FileLink] = field(default_factory=lambda: dict[str, FileLink]())
    signed: Signed = field(default_factory=lambda: Signed())
    reading: dict[Source, asyncio.Task[bool]] = field(default_factory=lambda: dict[Source, asyncio.Task[bool]]())
    """The links being read again from Aula, by where they are read from."""
    failing: bool = False
    """Whether the last file asked for could not be read."""

    def forget(self, source: Source) -> None:
        """Forget the links of `source`."""
        for key in [key for key, link in self.links.items() if link.source == source]:
            del self.links[key]
