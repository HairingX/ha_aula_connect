"""Tests of an entry being unique per MitID account while its entities keep their unique ids."""

from __future__ import annotations

from datetime import timedelta
import hashlib
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.aula_connect import async_migrate_entry
from custom_components.aula_connect.auth_session import AuthSession
from custom_components.aula_connect.config_flow import LOGIN_KEPT_FOR, AulaCustomConfigFlow
from custom_components.aula_connect.const import DOMAIN

from .test_init import DATA

TOKENS = {"access_token": "new-access", "refresh_token": "new-refresh", "expires_at": 2.0}


def account(username: str) -> str:
    return hashlib.sha256(username.encode()).hexdigest()


async def _logged_in(flow: AulaCustomConfigFlow, session: AuthSession) -> None:
    session.tokens = dict(TOKENS)
    session.completed = True
    manager: Any = flow.hass.config_entries.flow
    flow.hass.async_create_task(manager.async_configure(flow_id=flow.flow_id))


async def _finish_login(hass: HomeAssistant, flow_id: str) -> dict[str, Any]:
    """Go on after the login until the flow ends, as the frontend does after each step; the login
    belongs to no one."""
    flow: Any = hass.config_entries.flow
    result: dict[str, Any] = {}
    for _ in range(5):
        await hass.async_block_till_done()
        answered = result.get("step_id") in ("owner", "owner_rights", "sharing", "everyone")
        result = dict(await flow.async_configure(flow_id, {} if answered else None))
        if result["type"] in (FlowResultType.CREATE_ENTRY, FlowResultType.ABORT):
            break
    await hass.async_block_till_done()
    return result


@pytest.fixture
async def mitid_login(hass: HomeAssistant) -> Any:
    """A MitID login that succeeds at once."""
    with (
        patch("custom_components.aula_connect.config_flow.AulaLoginClient", MagicMock()),
        patch.object(AulaCustomConfigFlow, "_authenticate_async", _logged_in),
    ):
        yield
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=LOGIN_KEPT_FOR + 1))


@pytest.mark.usefixtures("aula_without_children")
async def test_an_entry_from_before_becomes_unique_per_account_and_keeps_its_entities(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="Aula", title="Aula", data=DATA, version=2, minor_version=1)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == 10
    assert entry.unique_id == account("parent")
    assert entry.data["entity_prefix"] == "Aula"
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert "Aula_unread_message" in {entity.unique_id for entity in entities}
    assert entry.options == {"shared_rights": ["news_read", "gallery_read", "contacts", "pack_changes", "unread"]}


@pytest.mark.usefixtures("aula_without_children")
@pytest.mark.parametrize("minor_version", [3, 4])
async def test_the_rights_a_test_build_chose_are_not_taken_over_but_chosen_again(hass: HomeAssistant, minor_version: int) -> None:
    options = {"person": "person.pat", "owner_rights": ["unread"], "shared_rights": ["unread"]}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=minor_version
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, dict(entry.options)) == (10, {})


@pytest.mark.usefixtures("aula_without_children")
async def test_an_entry_whose_rights_were_chosen_gets_the_right_to_change_what_is_packed_in_both_sets(hass: HomeAssistant) -> None:
    options = {"person": "person.pat", "owner_rights": ["unread"], "shared_rights": ["contacts", "pack_changes"]}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=5
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, dict(entry.options)) == (
        10,
        {"person": "person.pat", "owner_rights": ["unread", "pack_changes", "presence_plans", "event_answers"], "shared_rights": ["contacts", "pack_changes"]},
    )


@pytest.mark.usefixtures("aula_without_children")
async def test_an_entry_whose_rights_were_chosen_gets_the_right_to_plan_coming_and_going_for_its_owner_alone(hass: HomeAssistant) -> None:
    options = {"person": "person.pat", "owner_rights": ["unread"], "shared_rights": ["contacts"]}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=6
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, dict(entry.options)) == (
        10,
        {"person": "person.pat", "owner_rights": ["unread", "presence_plans", "event_answers"], "shared_rights": ["contacts"]},
    )


@pytest.mark.usefixtures("aula_without_children")
async def test_an_owner_who_already_plans_coming_and_going_is_given_it_once(hass: HomeAssistant) -> None:
    options = {"person": "person.pat", "owner_rights": ["presence_plans"], "shared_rights": []}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=6
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, entry.options["owner_rights"]) == (10, ["presence_plans", "event_answers"])


@pytest.mark.usefixtures("aula_without_children")
async def test_a_login_that_belongs_to_no_one_is_not_given_the_right_to_plan_coming_and_going_or_answer_invitations(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options={"shared_rights": ["contacts"]}, version=2, minor_version=6
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, dict(entry.options)) == (10, {"shared_rights": ["contacts"]})


@pytest.mark.usefixtures("aula_without_children")
async def test_an_entry_whose_rights_were_chosen_gets_the_right_to_answer_invitations_for_its_owner_alone(hass: HomeAssistant) -> None:
    options = {"person": "person.pat", "owner_rights": ["unread", "presence_plans"], "shared_rights": ["contacts"]}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=7
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, dict(entry.options)) == (
        10,
        {"person": "person.pat", "owner_rights": ["unread", "presence_plans", "event_answers"], "shared_rights": ["contacts"]},
    )


@pytest.mark.usefixtures("aula_without_children")
async def test_an_owner_who_already_answers_invitations_is_given_it_once(hass: HomeAssistant) -> None:
    options = {"person": "person.pat", "owner_rights": ["event_answers"], "shared_rights": []}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, options=options, version=2, minor_version=7
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.minor_version, entry.options["owner_rights"]) == (10, ["event_answers"])


async def test_two_entries_from_before_for_one_account_keep_the_second_as_it_was(hass: HomeAssistant) -> None:
    first = MockConfigEntry(domain=DOMAIN, unique_id="Aula", data=DATA, version=2, minor_version=1)
    second = MockConfigEntry(domain=DOMAIN, unique_id="Aula 2", data=DATA, version=2, minor_version=1)
    first.add_to_hass(hass)
    second.add_to_hass(hass)
    for entry in (first, second):
        assert await async_migrate_entry(hass, entry)
    assert first.unique_id == account("parent")
    assert second.unique_id == "Aula 2"
    assert second.data["entity_prefix"] == "Aula 2"


async def test_an_entry_from_a_later_version_is_not_migrated(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="Aula", data=DATA, version=3)
    entry.add_to_hass(hass)
    assert not await async_migrate_entry(hass, entry)


async def test_a_new_entry_is_unique_per_account_and_named_for_its_entities(
    hass: HomeAssistant, mitid_login: Any
) -> None:
    assert await async_setup_component(hass, "http", {})
    flow: Any = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    with patch("custom_components.aula_connect.async_setup_entry", return_value=True):
        await flow.async_configure(result["flow_id"], {"id": "Family", "mitid_username": "parent"})
        assert (await _finish_login(hass, result["flow_id"]))["type"] is FlowResultType.CREATE_ENTRY
    entries = hass.config_entries.async_entries(DOMAIN)
    assert [(entry.title, entry.unique_id, entry.data["entity_prefix"]) for entry in entries] == [
        ("Family", account("parent"), "Family")
    ]


async def test_a_mitid_account_already_set_up_is_refused(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    ).add_to_hass(hass)
    flow: Any = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    aborted = await flow.async_configure(result["flow_id"], {"id": "Other", "mitid_username": "parent"})
    assert aborted["type"] is FlowResultType.ABORT
    assert aborted["reason"] == "already_configured"


async def test_a_name_already_used_is_refused(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=account("other"), data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    ).add_to_hass(hass)
    flow: Any = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    form = await flow.async_configure(result["flow_id"], {"id": "Aula", "mitid_username": "parent"})
    assert form["errors"] == {"base": "id_already_in_use"}


def _entry(hass: HomeAssistant, unique_id: str, prefix: str, username: str = "parent") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=unique_id,
        data={**DATA, "mitid_username": username, "entity_prefix": prefix},
        version=2,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    return entry


async def test_reconfiguring_to_another_account_is_refused_before_a_login(hass: HomeAssistant) -> None:
    entry = _entry(hass, account("parent"), "Aula")
    result = await entry.start_reconfigure_flow(hass)
    flow: Any = hass.config_entries.flow
    aborted = await flow.async_configure(result["flow_id"], {"mitid_username": "other"})
    assert aborted["type"] is FlowResultType.ABORT
    assert aborted["reason"] == "wrong_account"
    assert entry.unique_id == account("parent")


async def test_reconfiguring_with_the_entry_s_own_user_id_in_another_case_logs_in_as_it(hass: HomeAssistant, mitid_login: Any) -> None:
    assert await async_setup_component(hass, "http", {})
    entry = _entry(hass, account("parent"), "Aula")
    result = await entry.start_reconfigure_flow(hass)
    flow: Any = hass.config_entries.flow
    with patch("custom_components.aula_connect.async_setup_entry", return_value=True):
        await flow.async_configure(result["flow_id"], {"mitid_username": " Parent "})
        assert (await _finish_login(hass, result["flow_id"]))["reason"] == "reconfigure_successful"
    assert (entry.unique_id, entry.data["mitid_username"]) == (account("parent"), "parent")


async def test_logging_in_again_as_another_account_is_refused_before_a_login(hass: HomeAssistant) -> None:
    entry = _entry(hass, account("parent"), "Aula", username="")
    result: dict[str, Any] = dict(await entry.start_reauth_flow(hass))
    flow: Any = hass.config_entries.flow
    aborted = await flow.async_configure(result["flow_id"], {"mitid_username": "other"})
    assert aborted["type"] is FlowResultType.ABORT
    assert aborted["reason"] == "wrong_account"


@pytest.mark.parametrize("start", ["reconfigure", "reauth"])
async def test_an_entry_from_before_refuses_an_account_set_up_elsewhere(hass: HomeAssistant, start: str) -> None:
    """An entry kept by its name, not yet by an account, takes the account it logs in with."""
    entry = _entry(hass, "Aula", "Aula", username="")
    _entry(hass, account("other"), "B")
    result: dict[str, Any] = dict(await (entry.start_reconfigure_flow(hass) if start == "reconfigure" else entry.start_reauth_flow(hass)))
    flow: Any = hass.config_entries.flow
    form = await flow.async_configure(result["flow_id"], {"mitid_username": "other"})
    assert form["errors"] == {"base": "account_in_use"}


@pytest.mark.parametrize("start", ["reconfigure", "reauth"])
async def test_an_entry_from_before_takes_the_account_it_logs_in_with(hass: HomeAssistant, mitid_login: Any, start: str) -> None:
    assert await async_setup_component(hass, "http", {})
    entry = _entry(hass, "Aula", "Aula", username="")
    result: dict[str, Any] = dict(await (entry.start_reconfigure_flow(hass) if start == "reconfigure" else entry.start_reauth_flow(hass)))
    flow: Any = hass.config_entries.flow
    with patch("custom_components.aula_connect.async_setup_entry", return_value=True):
        step = await flow.async_configure(result["flow_id"], {"mitid_username": "parent"})
        if step.get("step_id") == "reauth_confirm":
            await flow.async_configure(result["flow_id"], {})
        assert (await _finish_login(hass, result["flow_id"]))["reason"] == f"{start}_successful"
    assert entry.unique_id == account("parent")
    assert entry.data["entity_prefix"] == "Aula"


async def test_logging_in_again_an_entry_from_before_whose_account_is_set_up_elsewhere_is_refused(hass: HomeAssistant) -> None:
    entry = _entry(hass, "Aula", "Aula")
    _entry(hass, account("parent"), "B")
    result: dict[str, Any] = dict(await entry.start_reauth_flow(hass))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_logging_in_again_keeps_the_name_and_takes_the_new_tokens(
    hass: HomeAssistant, mitid_login: Any
) -> None:
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    flow: Any = hass.config_entries.flow
    with patch("custom_components.aula_connect.async_setup_entry", return_value=True):
        await flow.async_configure(result["flow_id"], {"mitid_username": "parent"})
        assert (await _finish_login(hass, result["flow_id"]))["reason"] == "reconfigure_successful"
    assert entry.data["entity_prefix"] == "Aula"
    assert entry.data["access_token"] == "new-access"
    assert entry.unique_id == account("parent")


@pytest.mark.fresh_install
@pytest.mark.usefixtures("aula_without_children")
async def test_an_entry_from_before_renames_each_list_of_homework_to_what_is_important(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=account("parent"), title="Aula", data={**DATA, "entity_prefix": "Aula"}, version=2, minor_version=2
    )
    other = MockConfigEntry(
        domain=DOMAIN, unique_id=account("other"), title="Aula 2", data={**DATA, "entity_prefix": "Aula 2"}, version=2, minor_version=3
    )
    entry.add_to_hass(hass)
    other.add_to_hass(hass)
    registry = er.async_get(hass)

    def installed(unique_id: str, object_id: str, config_entry: MockConfigEntry | None = entry) -> None:
        registry.async_get_or_create("todo", DOMAIN, unique_id, suggested_object_id=object_id, config_entry=config_entry)

    installed("Aula_homework_Alma_School", "aula_homework_alma_school")
    installed("Aula_homework_Alma_Club", "alma_club_lektier")
    installed("Aula_homework_Bo_School", "family_list")
    installed("Aula_homework_Cy_School", "cy_school_homework")
    installed("Aula_homework_Dan_School", "dan_school_homework", None)
    registry.async_get_or_create("todo", "local_todo", "cy", suggested_object_id="cy_school_important")
    installed("Aula 2_homework_Alma_School", "aula_2_homework_alma_school", other)
    registry.async_get_or_create("sensor", DOMAIN, "Aula_homework_count", suggested_object_id="aula_homework_count", config_entry=entry)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == 10

    def unique_id_of(entity_id: str) -> str | None:
        entity = registry.async_get(entity_id)
        return None if entity is None else entity.unique_id

    assert unique_id_of("todo.aula_important_alma_school") == "Aula_important_Alma_School"
    assert unique_id_of("todo.alma_club_vigtigt") == "Aula_important_Alma_Club"
    assert unique_id_of("todo.family_list") == "Aula_important_Bo_School"
    assert unique_id_of("todo.cy_school_homework") == "Aula_important_Cy_School"
    assert unique_id_of("todo.dan_school_important") == "Aula_important_Dan_School"
    assert unique_id_of("todo.aula_2_homework_alma_school") == "Aula 2_homework_Alma_School"
    assert unique_id_of("sensor.aula_homework_count") == "Aula_homework_count"
