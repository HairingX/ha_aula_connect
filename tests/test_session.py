"""Tests of the HTTP sessions Aula Connect talks to Aula with."""

from __future__ import annotations

import asyncio

import pytest
from aula_connect.http import HttpSession, NotResentError
from homeassistant.core import HomeAssistant

from custom_components.aula_connect.session import aula_session


@pytest.mark.usefixtures("socket_enabled")
async def test_a_write_whose_kept_alive_connection_drops_goes_out_once(hass: HomeAssistant) -> None:
    received: list[str] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while not reader.at_eof():
            try:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
            except asyncio.IncompleteReadError:
                break
            method, path, _ = head.split("\r\n")[0].split(" ")
            sizes = [int(line.split(":")[1]) for line in head.split("\r\n") if line.lower().startswith("content-length:")]
            await reader.readexactly(sizes[0] if sizes else 0)
            if path == "/drop":
                received.append(method)
                break
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        http = HttpSession(aula_session(hass))
        await http.get(f"http://127.0.0.1:{port}/ok")
        with pytest.raises(NotResentError):
            await http.request("PUT", f"http://127.0.0.1:{port}/drop", json={"id": 1})
    assert received == ["PUT"]
