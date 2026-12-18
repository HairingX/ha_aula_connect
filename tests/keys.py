"""The keys a client sends each change with, one per call of the user's."""

from __future__ import annotations

from collections.abc import Coroutine
from itertools import count
from typing import Any

from pytest_homeassistant.typing import MockHAClientWebSocket

from .contract import CONTRACT

KEYED = frozenset(name for name, spec in CONTRACT["commands"].items() if "request_key" in spec["request"].get("required", []))
"""The commands that take a key of the user's call."""

_CALLS = count(1)


def keyed(message: dict[str, Any]) -> dict[str, Any]:
    """`message` with a key of a call of its own, where its command takes one and it has none."""
    if message.get("type") in KEYED and "request_key" not in message:
        return {**message, "request_key": f"call-{next(_CALLS)}"}
    return message


def send_keyed(client: MockHAClientWebSocket, message: dict[str, Any]) -> Coroutine[Any, Any, None]:
    """Send `message` on `client`, as `keyed` makes it."""
    return client.send_json_auto_id(keyed(message))
