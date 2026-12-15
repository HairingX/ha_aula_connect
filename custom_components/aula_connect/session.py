"""The HTTP sessions Aula Connect talks to Aula and MitID with."""

from __future__ import annotations

import aiohttp
from aula_connect.http import sent_once
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession


def aula_session(hass: HomeAssistant, auto_cleanup: bool = True) -> aiohttp.ClientSession:
    """A session of its own, as a login's cookies are its own, on which a request that changes
    something goes out at most once: aiohttp never sends it again by itself. Home Assistant closes
    it with the entry, where `auto_cleanup`."""
    return async_create_clientsession(hass, auto_cleanup=auto_cleanup, cookie_jar=aiohttp.CookieJar(), middlewares=(sent_once,))
