"""The latest failure of each kind of read of Aula, with when it failed."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .redact import error_text


@dataclass(frozen=True)
class _Failure:
    what: str
    error: str
    at: datetime


class ReadFailures:
    """The latest failure of each kind of read, forgotten once that kind is read again.

    A kind may be read for several items apart, each told by a key of its own that is never
    handed out.
    """

    def __init__(self) -> None:
        self._latest = dict[tuple[str, object], _Failure]()

    def failed(self, what: str, error: BaseException, key: object = None) -> str:
        """Note that reading `what` failed with `error` now; returns the error's text, with every
        token, code and password in it redacted."""
        text = error_text(error)
        self._latest[(what, key)] = _Failure(what, text, dt_util.utcnow())
        return text

    def error(self, what: str, key: object = None) -> str | None:
        """The text of the error reading `what` last failed with, None where it did not."""
        failure = self._latest.get((what, key))
        return None if failure is None else failure.error

    def read(self, what: str, key: object = None) -> None:
        """Note that `what` was read."""
        self._latest.pop((what, key), None)

    def as_list(self) -> list[dict[str, Any]]:
        """Each read whose latest attempt failed, the oldest first: what it read, the error and when."""
        return [
            {"read": failure.what, "error": failure.error, "at": failure.at.isoformat()}
            for failure in sorted(self._latest.values(), key=lambda failure: failure.at)
        ]
