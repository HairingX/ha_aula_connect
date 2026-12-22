"""Home Assistant's own addresses of what is read from Aula's links: each the same while Aula keeps
what it leads to, and signed for the user it is given to."""

from __future__ import annotations

import hashlib
import time
from datetime import timedelta

from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant
from yarl import URL

Signed = dict[tuple[str | None, str], tuple[str, float]]
"""Each address signed, by the refresh token and the path, with when its signature runs out."""

SIGNED_FOR = timedelta(days=8)
"""How long an address signed for a user lets them read what it leads to."""

SIGNED_AGAIN = timedelta(days=1)
"""How little is left of an address's signature when it is signed anew."""

FRESH = timedelta(minutes=40)
"""How long a link of Aula's is used before it is read again: Aula's expire within the hour."""

KEPT = timedelta(days=1)
"""How long a link not given again is kept."""

CACHE_CONTROL = f"private, max-age={int(timedelta(days=7).total_seconds())}, immutable"
"""What lets a browser alone keep what an address leads to, for a week."""


def key_of(entry_id: str, link: str) -> str:
    """What names a link of Aula's in its address: the link without the query that signs it."""
    return hashlib.sha256(f"{entry_id}\0{URL(link).with_query(None)}".encode()).hexdigest()[:32]


def sign(hass: HomeAssistant, signed: Signed, path: str, token: str | None) -> str:
    """The address of `path` signed for the refresh token `token`, the same, as `signed` keeps it,
    until a day of its signature is left."""
    now = time.time()
    found = signed.get((token, path))
    if found is not None and found[1] - now > SIGNED_AGAIN.total_seconds():
        return found[0]
    address = async_sign_path(hass, path, SIGNED_FOR, refresh_token_id=token)
    signed[(token, path)] = (address, now + SIGNED_FOR.total_seconds())
    return address


def forget_run_out(signed: Signed) -> None:
    """Forget the addresses whose signature ran out."""
    now = time.time()
    for at in [at for at, kept in signed.items() if kept[1] <= now]:
        del signed[at]
