"""The pictures of the people Aula names, at Home Assistant's own addresses."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.models.aula_gallery_models import AulaAlbumMedia
from aula_connect.api.models.aula_message_thread_models import AulaMessage, AulaMessageType, AulaThreadRecipient
from aula_connect.api.models.module import AulaPosts
from aula_connect.api.module import AulaGroup
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import CLIENT_ID, MockUser, async_fire_time_changed
from pytest_homeassistant.typing import MockHAClientWebSocket

from custom_components.aula_connect import access
from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import CHILD, FakeAula
from .targets import entry_id_of
from .test_calendars import at, set_up
from .test_family_actions import TRIP, contact_of, thread_of
from .test_files import ADDRESS, ClientFactory, Storage, client, storage
from .test_read_actions import JULEKLIP

__all__ = ["client", "storage"]


def _aula_has(aula: FakeAula, storage: Storage) -> None:
    """Have Aula name a teacher, a child and a guardian with their pictures, by the links it gives now."""
    karen = storage.link("karen", b"karen", "image/png")
    aula.posts = AulaPosts([replace(JULEKLIP, author="Karen Lund", author_picture_url=karen)], None, False)
    aula.albums = [replace(TRIP, creator="Karen Lund", creator_picture_url=karen)]
    aula.album_media = {7: AulaAlbumMedia(aula.albums[0], [], 0)}
    aula.message_threads = [thread_of(2)]
    sender = AulaThreadRecipient("Karen", "Karen Lund", "", "employee", 31, karen)
    aula.thread_messages = {2: [AulaMessage("m1", AulaMessageType.MESSAGE, at(26, 8), sender=sender), AulaMessage("m2", AulaMessageType.MESSAGE, at(26, 7))]}
    aula.groups = {CHILD.id: [AulaGroup(61, "3.B", "S1", True)]}
    ida = contact_of(52, "Ida B.Sample")
    [sam] = ida.guardians
    ida = replace(ida, picture_url=storage.link("ida", b"ida"), guardians=[replace(sam, picture_url=storage.link("sam", b"sam")), replace(sam, id=42)])
    aula.contacts = {61: [ida]}


async def _answer(hass: HomeAssistant, client: MockHAClientWebSocket, command: str, **data: Any) -> dict[str, Any]:
    """The answer of a command, or what a subscription sends at once."""
    await client.send_json_auto_id({"type": f"aula_connect/{command}", "entry_id": entry_id_of(hass), **data})
    answer = await client.receive_json()
    assert answer["success"], answer
    found: dict[str, Any] = answer["result"] if answer["result"] is not None else (await client.receive_json())["event"]
    return found


async def _pictures(hass: HomeAssistant, client: MockHAClientWebSocket) -> dict[str, Any]:
    """The address of the picture in each place Aula names someone."""
    [child] = (await _answer(hass, client, "contact_group/get", contact_group_id=61))["children"]
    return {
        "post": (await _answer(hass, client, "post/subscribe"))["posts"][0]["author_picture"],
        "albums": (await _answer(hass, client, "album/subscribe"))["albums"][0]["creator_picture"],
        "message": (await _answer(hass, client, "thread/get", thread_id=2))["messages"][0]["from"]["picture"],
        "child": child["picture"],
        "guardian": child["guardians"][0]["picture"],
    }


async def test_each_person_s_picture_is_home_assistant_s_own_and_named_after_them(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_client_no_auth: ClientFactory, storage: Storage
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    found = await _pictures(hass, client)
    assert all(ADDRESS.match(address) for address in found.values()), found
    http = await hass_client_no_auth()
    read = {place: await http.get(address) for place, address in found.items()}
    assert {place: await answer.read() for place, answer in read.items()} == {
        "post": b"karen", "albums": b"karen", "message": b"karen", "child": b"ida", "guardian": b"sam"
    }
    assert read["post"].headers["Content-Type"] == "image/png"
    assert read["post"].headers["Content-Disposition"] == "inline; filename*=UTF-8''Karen%20Lund.png"
    # A name with a full stop in it has no ending of a file's.
    assert read["child"].headers["Content-Type"] == "image/jpeg"
    assert read["child"].headers["Content-Disposition"] == "inline; filename*=UTF-8''Ida%20B.Sample.jpg"


async def test_a_person_without_a_picture_has_none(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, storage: Storage
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    [child] = (await _answer(hass, client, "contact_group/get", contact_group_id=61))["children"]
    assert child["guardians"][1]["picture"] is None
    # A message of Aula's own has no one who wrote it.
    assert (await _answer(hass, client, "thread/get", thread_id=2))["messages"][1]["from"]["picture"] is None


async def test_a_browser_keeps_the_pictures_of_a_contact_list_nowhere(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_client_no_auth: ClientFactory, storage: Storage
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    http = await hass_client_no_auth()
    kept = {place: (await http.get(address)).headers["Cache-Control"] for place, address in (await _pictures(hass, client)).items()}
    assert (kept.pop("child"), kept.pop("guardian")) == ("no-store", "no-store")
    assert set(kept.values()) == {"private, max-age=604800, immutable"}


async def test_the_same_person_s_picture_takes_the_right_of_the_place_it_was_given_in(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client: ClientFactory,
    hass_admin_user: MockUser,
    storage: Storage,
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    refresh = await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
    http = await hass_client(hass.auth.async_create_access_token(refresh))
    paths = {place: address.split("?")[0] for place, address in (await _pictures(hass, client)).items()}
    for missing, refused in (("messages_read", {"message"}), ("contacts", {"child", "guardian"}), ("news_read", {"post"}), ("gallery_read", {"albums"})):
        with patch.object(access, "rights", return_value=[right for right in RIGHTS if right != missing]):
            assert {place for place, path in paths.items() if (await http.get(path)).status == 403} == refused


@pytest.mark.parametrize(
    ("place", "read"),
    [("post", "get_posts"), ("albums", "get_albums"), ("message", "get_messages"), ("child", "get_contacts"), ("guardian", "get_contacts")],
)
async def test_a_picture_whose_link_has_grown_old_is_read_again_from_its_place(
    hass: HomeAssistant,
    aula: FakeAula,
    freezer: FrozenDateTimeFactory,
    client: MockHAClientWebSocket,
    hass_client_no_auth: ClientFactory,
    storage: Storage,
    place: str,
    read: str,
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    address = (await _pictures(hass, client))[place]
    http = await hass_client_no_auth()
    before = aula.reads.count(read)
    storage.signature = "b"
    _aula_has(aula, storage)
    freezer.tick(timedelta(hours=1))
    assert [(await http.get(address)).status for _ in range(2)] == [200, 200]
    assert aula.reads.count(read) == before + 1
    freezer.tick(timedelta(hours=1))
    with patch.object(aula, read, side_effect=ConnectionError("down")):
        assert (await http.get(address)).status == 502


async def test_the_picture_of_who_made_an_album_further_back_is_read_again_with_the_album(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, hass_client_no_auth: ClientFactory, storage: Storage
) -> None:
    _aula_has(aula, storage)
    aula.albums = []
    await set_up(hass, freezer)
    address = (await _answer(hass, client, "album/get", album_id=7, page=0))["album"]["creator_picture"]
    storage.signature = "b"
    _aula_has(aula, storage)
    http = await hass_client_no_auth()
    assert (await http.get(address)).status == 200
    aula.album_media = {7: AulaAlbumMedia(replace(TRIP, creator=None, creator_picture_url=None), [], 0)}
    freezer.tick(timedelta(hours=1))
    assert (await http.get(address)).status == 404


async def test_the_picture_of_who_made_an_album_no_one_is_subscribed_to_is_read_again_with_the_albums(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser, hass_client_no_auth: ClientFactory, storage: Storage
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
    http = await hass_client_no_auth()
    answer: Any = await hass.services.async_call(DOMAIN, "get_albums", {"config_entry_id": entry_id_of(hass)}, blocking=True, return_response=True)
    storage.signature = "b"
    _aula_has(aula, storage)
    freezer.tick(timedelta(hours=1))
    assert (await http.get(answer["albums"][0]["creator_picture"])).status == 200
    assert aula.reads.count("get_albums") == 2


async def test_the_pictures_of_a_contact_list_are_forgotten_with_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, client: MockHAClientWebSocket, storage: Storage
) -> None:
    _aula_has(aula, storage)
    await set_up(hass, freezer)
    links = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.files.links

    async def ask() -> list[str]:
        await _answer(hass, client, "contact_group/get", contact_group_id=61)
        return sorted(link.name for link in links.values())

    assert await ask() == ["Ida B.Sample", "Sam Sample"]
    await _answer(hass, client, "refresh", kind="contact_group")
    assert not links
    await ask()
    freezer.tick(timedelta(days=7, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert not links


async def test_the_actions_give_no_link_of_aula_s_to_a_person_s_picture(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser, storage: Storage
) -> None:
    """Home Assistant keeps an action's response in a trace on disk, where no link of Aula's may be."""
    _aula_has(aula, storage)
    aula.post = {2: aula.posts.posts[0]}
    await set_up(hass, freezer)
    await hass.auth.async_create_refresh_token(hass_admin_user, CLIENT_ID)
    for action, data in (("get_posts", {}), ("get_post", {"post_id": 2}), ("get_albums", {}), ("get_album", {"album_id": 7}), ("get_thread", {"thread_id": 2})):
        asked = {"config_entry_id": entry_id_of(hass), **data}
        answer = str(await hass.services.async_call(DOMAIN, action, asked, blocking=True, return_response=True))
        assert "/api/aula_connect/file/" in answer and storage.address not in answer, action
