"""Tests of how the actions name what they act on - a child by its device, a login by its entry -
and of the actions that mirror the websocket commands for threads, albums, contact lists and what
is brought."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any
from unittest.mock import patch

import pytest
from aula_connect.api.models.aula_notification_models import AulaNewMediaNotification
from aula_connect.api.models.module import AulaGroup, AulaMessage, AulaVacation, AulaVacationRequestDetail
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_FRIENDLY_NAME, EVENT_STATE_CHANGED
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry, MockUser

from custom_components.aula_connect.const import DOMAIN
from custom_components.aula_connect.devices import child_device_id

from .fake_aula import CHILD, PARENT, FakeAula
from .targets import device_of, entry_id_of
from .test_calendars import at, set_up
from .test_family_actions import TRIP, album_note, contact_of, thread_of
from .test_family_entities import message_thread, note
from .test_unsettled import SIBLING, second_login


async def _act(hass: HomeAssistant, service: str, data: dict[str, Any], context: Context | None = None) -> Any:
    return await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=True, context=context)


async def _two_children(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> FakeAula:
    fake = FakeAula(replace(PARENT, children=[CHILD, SIBLING]))
    with patch("custom_components.aula_connect.AulaClient", return_value=fake):
        await set_up(hass, freezer)
    return fake


async def test_an_action_about_a_child_names_it_by_its_device(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    assert await _act(hass, "report_sick", {"device_id": device_of(hass, CHILD.id)}) == {"after_error": False, "route": "aula"}
    assert aula.writes == [("report_sick", (CHILD.id,))]


async def test_an_action_about_several_children_names_them_by_their_devices_all_of_one_login(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    fake = await _two_children(hass, freezer)
    devices = [device_of(hass, CHILD.id), device_of(hass, SIBLING.id)]
    answer = await _act(hass, "add_vacation", {"device_id": devices, "start": "2027-07-05", "end": "2027-07-07"})
    assert answer == {"after_error": False}
    assert [arguments[0] for method, arguments in fake.writes if method == "add_vacation"] == [[CHILD.id, SIBLING.id]]
    assert await _act(hass, "add_pickup", {"device_id": devices[0], "name": "Mormor"}) == {"after_error": False}


async def test_a_device_of_another_login_is_no_child_of_the_first(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    with patch("custom_components.aula_connect.AulaClient", side_effect=[FakeAula(replace(PARENT, children=[CHILD, SIBLING])), FakeAula(PARENT)]):
        await set_up(hass, freezer)
        other = await second_login(hass)
    first = entry_id_of(hass)
    devices = [device_of(hass, SIBLING.id, first), device_of(hass, CHILD.id, other)]
    with pytest.raises(ServiceValidationError) as refused:
        await _act(hass, "add_vacation", {"device_id": devices, "start": "2027-07-05", "end": "2027-07-07"})
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("child_not_found", {"child_id": str(CHILD.id)})
    with pytest.raises(ServiceValidationError) as elsewhere:
        await _act(hass, "get_event", {"config_entry_id": first, "device_id": device_of(hass, CHILD.id, other), "event_id": 3})
    assert elsewhere.value.translation_key == "child_not_found"


async def test_a_device_that_is_no_enabled_child_of_aula_connect_is_refused(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    entry_id = entry_id_of(hass)
    registry = dr.async_get(hass)
    child = registry.async_get_child_device_by_identifier((DOMAIN, f"{entry_id}_{CHILD.id}"), entry_id)
    assert child is not None
    login = registry.async_get(child.parent_device_id)
    assert login is not None
    other = MockConfigEntry(domain="other", state=ConfigEntryState.LOADED)
    other.add_to_hass(hass)
    foreign_login = registry.async_get_or_create(config_entry_id=other.entry_id, identifiers={("other", "x")})
    foreign = registry.async_get_or_create_child(config_entry_id=other.entry_id, identifiers={("other", "y")}, parent_device_id=foreign_login.id)
    stray = registry.async_get_or_create_child(config_entry_id=entry_id, identifiers={(DOMAIN, "stray")}, parent_device_id=login.id)
    refusals = [
        ("no-such-device", "homeassistant", "service_device_not_found"),
        (login.id, "homeassistant", "service_device_not_found"),
        (foreign.id, "homeassistant", "service_device_wrong_domain"),
    ]
    for device_id, domain, key in refusals:
        with pytest.raises(ServiceValidationError) as refused:
            await _act(hass, "get_vacations", {"device_id": device_id})
        assert (refused.value.translation_domain, refused.value.translation_key) == (domain, key), device_id
    with pytest.raises(ServiceValidationError) as no_child:
        await _act(hass, "get_vacations", {"device_id": stray.id})
    assert (no_child.value.translation_domain, no_child.value.translation_key) == (DOMAIN, "device_not_child")
    assert no_child.value.translation_placeholders == {"device_id": stray.id}
    device = device_of(hass, CHILD.id)
    registry.async_update_child_device(device, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as disabled:
        await _act(hass, "get_vacations", {"device_id": device})
    assert (disabled.value.translation_key, disabled.value.translation_placeholders) == ("child_not_found", {"child_id": str(CHILD.id)})
    assert aula.writes == []


async def test_a_reply_names_its_thread_and_the_child_it_is_remembered_for_where_given(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer)
    entry_id = entry_id_of(hass)
    answer = await _act(hass, "reply_to_thread", {"config_entry_id": entry_id, "device_id": device_of(hass, CHILD.id), "thread_id": 1, "text": "Hej"})
    assert answer == {"after_error": False, "read": True}
    assert await _act(hass, "reply_to_thread", {"config_entry_id": entry_id, "thread_id": 1, "text": "Igen"}) == {"after_error": False, "read": True}
    assert [write for write in aula.writes if write[0] == "reply"] == [("reply", (1, "Hej")), ("reply", (1, "Igen"))]
    assert "send_message" not in hass.services.async_services_for_domain(DOMAIN)


async def test_the_threads_about_a_child_are_read_with_the_right_to_reply(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_read_only_user: MockUser
) -> None:
    aula.threads = [message_thread(1, "m1")]
    await set_up(hass, freezer, options={"shared_rights": ["messages_read"]})
    asked = {"config_entry_id": entry_id_of(hass), "device_id": device_of(hass, CHILD.id)}
    with pytest.raises(ServiceValidationError) as refused:
        await _act(hass, "get_threads", asked, Context(user_id=hass_read_only_user.id))
    assert (refused.value.translation_key, refused.value.translation_placeholders) == ("right_missing", {"right": "messages_reply"})
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={"shared_rights": ["messages_reply"]})
    await hass.async_block_till_done()
    answer = await _act(hass, "get_threads", {**asked, "thread_ids": [1]})
    assert [thread["id"] for thread in answer["threads"]] == [1]
    assert aula.writes == []


async def test_the_threads_are_read_for_a_child_or_by_page_never_both(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer, options={"shared_rights": ["messages_read", "messages_reply"]})
    entry = {"config_entry_id": entry_id_of(hass)}
    for mixed in ({"device_id": device_of(hass, CHILD.id), "page": 0}, {"thread_ids": [1]}):
        with pytest.raises(ServiceValidationError) as refused:
            await _act(hass, "get_threads", {**entry, **mixed})
        assert (refused.value.translation_domain, refused.value.translation_key) == (DOMAIN, "threads_child_or_page"), mixed
    assert aula.writes == []


async def test_a_login_named_by_its_config_entry_is_refused_as_home_assistant_refuses_a_childs_device(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    entry_id, device = entry_id_of(hass), device_of(hass, CHILD.id)
    other = MockConfigEntry(domain="other", state=ConfigEntryState.LOADED)
    other.add_to_hass(hass)
    for named, key in (("no-such-entry", "service_config_entry_not_found"), (other.entry_id, "service_config_entry_wrong_domain")):
        with pytest.raises(ServiceValidationError) as refused:
            await _act(hass, "get_posts", {"config_entry_id": named})
        assert (refused.value.translation_domain, refused.value.translation_key) == ("homeassistant", key), named
    assert await hass.config_entries.async_unload(entry_id)
    for action, target in (("get_posts", {"config_entry_id": entry_id}), ("get_vacations", {"device_id": device})):
        with pytest.raises(ServiceValidationError) as unloaded:
            await _act(hass, action, target)
        assert (unloaded.value.translation_domain, unloaded.value.translation_key) == ("homeassistant", "service_config_entry_not_loaded"), action


async def test_threads_are_marked_read_and_unread_and_an_album_seen_by_action(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.message_threads = [thread_of(2), thread_of(4, read=True, subscription_id=40)]
    aula.thread_messages = {2: [AulaMessage("m2", "Message", at(27, 8))]}
    aula.albums = [TRIP]
    aula.notifications = [album_note(7, 71)]
    await set_up(hass, freezer)
    entry = {"config_entry_id": entry_id_of(hass)}
    assert await _act(hass, "mark_thread_read", {**entry, "thread_id": 2}) == {"after_error": False, "changed": True}
    assert await _act(hass, "mark_thread_unread", {**entry, "thread_id": 4}) == {"after_error": False, "changed": True}
    assert await _act(hass, "mark_album_seen", {**entry, "album_id": 7}) == {"after_error": False, "notifications_deleted": 1}
    assert [method for method, _ in aula.writes] == ["mark_thread_read", "mark_thread_unread", "mark_media_shown"]


async def test_the_contact_groups_and_a_group_s_contact_list_are_two_actions(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.groups = {CHILD.id: [AulaGroup(61, "3.B", "S1", True)]}
    aula.contacts = {61: [contact_of(41, "Sam Sample")]}
    await set_up(hass, freezer)
    entry = {"config_entry_id": entry_id_of(hass)}
    assert await _act(hass, "get_contact_groups", entry) == {"contact_groups": [{"id": 61, "name": "3.B", "default": True, "child_ids": [CHILD.id]}]}
    group = await _act(hass, "get_contact_group", {**entry, "contact_group_id": 61})
    assert (group["contact_group"], [child["name"] for child in group["children"]]) == ({"id": 61, "name": "3.B"}, ["Sam Sample"])
    with pytest.raises(ServiceValidationError) as unknown:
        await _act(hass, "get_contact_group", {**entry, "contact_group_id": 62})
    assert unknown.value.translation_key == "contact_group_not_found"
    assert "get_contacts" not in hass.services.async_services_for_domain(DOMAIN)


async def test_what_is_brought_is_changed_for_a_while_or_always_and_a_thing_given_an_icon_by_action(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_admin_user: MockUser
) -> None:
    await set_up(hass, freezer)
    device = device_of(hass, CHILD.id)
    shoes = {"kind": "add", "where": {"kind": "day"}, "thing": "Indesko"}
    made = await _act(hass, "add_pack_change", {"device_id": [device], "start": "2026-12-28", "end": "2026-12-30", "changes": [shoes]}, Context(user_id=hass_admin_user.id))
    [change] = made["changes"]
    assert (change["start"], change["end"], change["thing"], change["author"]) == ("2026-12-28", "2026-12-30", "Indesko", hass_admin_user.name)
    assert await _act(hass, "update_pack_standard", {"device_id": device, "changes": [{**shoes, "thing": "Madpakke"}]}) == {}
    packing = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing
    assert [rule["things"] for rule in packing.standard if rule["where"]["kind"] == "day"] == [["Madpakke"]]
    thing = await _act(hass, "set_pack_thing_icon", {"config_entry_id": entry_id_of(hass), "thing": "madpakke", "icon": "mdi:food"})
    assert thing == {"thing": {"name": "Madpakke", "icon": "mdi:food"}}
    assert await _act(hass, "delete_pack_change", {"config_entry_id": entry_id_of(hass), "change_id": change["id"]}) == {}
    with pytest.raises(ServiceValidationError) as unknown:
        await _act(hass, "set_pack_thing_icon", {"config_entry_id": entry_id_of(hass), "thing": "Ski", "icon": None})
    assert unknown.value.translation_key == "thing_not_found"
    plain = await _act(hass, "set_pack_thing_icon", {"config_entry_id": entry_id_of(hass), "thing": "madpakke"})
    assert plain == {"thing": {"name": "Madpakke", "icon": None}}
    assert aula.writes == []


@pytest.mark.parametrize(
    ("service", "data", "written"),
    [
        ("add_vacation", {"start": "2027-07-05", "end": "2027-07-07"}, "add_vacation"),
        ("delete_vacation", {"vacation_id": 7}, "delete_vacation"),
        ("answer_vacation_request", {"vacation_request_id": 1, "days": [{"date": "2027-02-15", "is_coming": False}]}, "answer_vacation_request"),
        ("delete_pack_change", {}, None),
    ],
)
async def test_a_change_responds_where_asked_and_is_done_all_the_same_where_not(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, service: str, data: dict[str, Any], written: str | None
) -> None:
    aula.vacations = [AulaVacation(7, CHILD.id, date(2027, 1, 1), date(2027, 1, 1), None, True)]
    aula.vacation_request_details = {1: AulaVacationRequestDetail(1, CHILD.id, date(2027, 2, 15), date(2027, 2, 19), None, False, True, None, [])}
    await set_up(hass, freezer)
    packing = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing
    if service == "delete_pack_change":
        [kept] = packing.async_add_many([CHILD.id], date(2026, 12, 28), None, [{"kind": "add", "where": {"kind": "day"}, "thing": "Indesko"}], None)
        data = {"change_id": kept["id"]}
    targets: dict[str, Any] = {
        "add_vacation": {"device_id": [device_of(hass, CHILD.id)]},
        "answer_vacation_request": {"device_id": device_of(hass, CHILD.id)},
    }.get(service, {"config_entry_id": entry_id_of(hass)})
    assert await hass.services.async_call(DOMAIN, service, {**targets, **data}, blocking=True) is None
    assert [method for method, _ in aula.writes] == ([] if written is None else [written])
    assert packing.changes == []
    assert await _act(hass, service, {**targets, **data}) is not None


async def test_an_event_tells_the_device_of_the_child_aula_names(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    fired: list[dict[str, Any]] = []

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        if (state := event.data["new_state"]) is not None and state.domain == "event" and state.state not in ("unknown", "unavailable"):
            fired.append({name: value for name, value in state.attributes.items() if name != ATTR_FRIENDLY_NAME})

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    aula.notifications = [
        note(AulaNewMediaNotification, "NewMedia", "Album", "1", album_id=7, media_id=71, related_child_institution_profile_id=CHILD.id),
        note(AulaNewMediaNotification, "NewMedia", "Album", "2", album_id=8, media_id=81),
    ]
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.async_read_everything()
    await hass.async_block_till_done()
    assert sorted((told["album_id"], told["child_id"], told["device_id"]) for told in fired) == [
        (7, CHILD.id, device_of(hass, CHILD.id)),
        (8, None, None),
    ]
    assert child_device_id(hass, entry_id_of(hass), 99) is None


async def test_a_notification_of_an_event_type_not_known_fires_as_other(hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory) -> None:
    await set_up(hass, freezer)
    fired: list[str] = []

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        if (state := event.data["new_state"]) is not None and state.domain == "event" and state.state not in ("unknown", "unavailable"):
            fired.append(state.attributes["event_type"])

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    aula.notifications = [note(AulaNewMediaNotification, "SomethingAulaAdds", "Album", "1", album_id=7, media_id=71)]
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data_coordinator.async_read_everything()
    await hass.async_block_till_done()
    assert fired == ["other"]
    state = hass.states.get("event.aula_pictures")
    assert state is not None and "other" in state.attributes["event_types"]
