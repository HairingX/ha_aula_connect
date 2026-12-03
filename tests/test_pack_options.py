"""Tests of the family's standard of what to bring in the options: the things and the packing rules."""

from __future__ import annotations

from typing import Any, cast

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import SCHOOL, FakeAula
from .test_calendars import at, event, set_up

THINGS: list[dict[str, Any]] = [
    {"name": "Håndklæde", "contents": []},
    {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "only", "children": [11]}]},
]
PACKING: list[dict[str, Any]] = [{"subject": "Svømning", "items": ["Badetøj"], "for": "except", "children": [11]}]
STANDARD: dict[str, Any] = {"shared_rights": RIGHTS, "things": THINGS, "packing": PACKING}


async def _menu(hass: HomeAssistant) -> dict[str, Any]:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    options: Any = hass.config_entries.options
    return await options.async_init(entry.entry_id)


async def _packing(hass: HomeAssistant) -> dict[str, Any]:
    menu = await _menu(hass)
    options: Any = hass.config_entries.options
    return await options.async_configure(menu["flow_id"], {"next_step_id": "packing"})


async def _save(hass: HomeAssistant, form: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    options: Any = hass.config_entries.options
    result = await options.async_configure(form["flow_id"], values)
    await hass.async_block_till_done()
    return result


def _fields(form: dict[str, Any]) -> dict[str, Any]:
    """Each field of the form by its name, with its selector's configuration and its suggested value."""
    return {
        str(key): {"config": value.config, "suggested": cast(dict[str, Any], key.description or {}).get("suggested_value")}
        for key, value in form["data_schema"].schema.items()
    }


async def test_the_options_offer_who_may_do_what_and_the_things_to_bring(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer)
    menu = await _menu(hass)
    assert (menu["type"], menu["step_id"], list(menu["menu_options"])) == (FlowResultType.MENU, "init", ["rights", "packing"])


async def test_the_things_to_bring_are_chosen_from_the_childrens_names_the_things_and_the_timetables_subjects(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.events[SCHOOL.id] = [
        event(1, "IDR", at(28, 8), at(28, 9), type="lesson"),
        event(2, "3.B IDR", at(29, 8), at(29, 9), type="lesson"),
        event(3, "musik", at(29, 9), at(29, 10), type="lesson"),
        event(4, "Trip", at(30, 9), at(30, 10)),
    ]
    await set_up(hass, freezer, options=STANDARD, minor_version=6)
    form = await _packing(hass)
    assert (form["type"], form["step_id"]) == (FlowResultType.FORM, "packing")
    fields = _fields(form)
    assert list(fields) == ["things", "packing"]
    children = {"options": [{"value": "11", "label": "Alma"}], "multiple": True, "mode": "dropdown", "custom_value": False, "sort": False}
    reach = {
        "options": [{"value": "all", "label": "Every child"}, {"value": "only", "label": "Only the children chosen"}, {"value": "except", "label": "Every child but those chosen"}],
        "mode": "dropdown",
        "multiple": False,
        "custom_value": False,
        "sort": False,
    }
    things = {"options": ["Håndklæde", "Idrætstaske"], "custom_value": True, "mode": "dropdown", "multiple": False, "sort": False}
    assert fields["things"]["config"] == {
        "fields": {
            "name": {"selector": {"text": {"multiline": False, "multiple": False}}, "required": True, "label": "Name"},
            "icon": {"selector": {"icon": {}}, "label": "Icon"},
            "text": {"selector": {"text": {"multiline": True, "multiple": False}}, "label": "Text"},
            "contents": {
                "selector": {
                    "object": {
                        "fields": {
                            "thing": {"selector": {"select": things}, "required": True, "label": "Thing"},
                            "for": {"selector": {"select": reach}, "default": "all", "label": "For"},
                            "children": {"selector": {"select": children}, "label": "Children"},
                        },
                        "multiple": True,
                        "label_field": "thing",
                        "translation_key": "parts",
                    }
                },
                "label": "What it holds",
            },
        },
        "multiple": True,
        "label_field": "name",
        "description_field": "text",
        "translation_key": "things",
    }
    assert fields["packing"]["config"] == {
        "fields": {
            "subject": {
                "selector": {"select": {"options": ["IDR", "musik", "Svømning"], "custom_value": True, "mode": "dropdown", "multiple": False, "sort": False}},
                "required": True,
                "label": "Subject",
            },
            "items": {"selector": {"select": {**things, "multiple": True}}, "required": True, "label": "Things"},
            "for": {"selector": {"select": reach}, "default": "all", "label": "For"},
            "children": {"selector": {"select": children}, "label": "Children"},
        },
        "multiple": True,
        "label_field": "subject",
        "translation_key": "packing",
    }
    assert fields["things"]["suggested"] == [
        {"name": "Håndklæde", "contents": []},
        {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "only", "children": ["11"]}]},
    ]
    assert fields["packing"]["suggested"] == [{"subject": "Svømning", "items": ["Badetøj"], "for": "except", "children": ["11"]}]


async def test_the_forms_windows_are_labelled_in_home_assistants_language(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    """The frontend translates no field or choice inside the windows an object selector opens."""
    await set_up(hass, freezer)
    hass.config.language = "da"
    fields = _fields(await _packing(hass))
    parts = fields["things"]["config"]["fields"]["contents"]["selector"]["object"]["fields"]
    assert [part["label"] for part in parts.values()] == ["Ting", "Gælder for", "Børn"]
    assert [choice["label"] for choice in parts["for"]["selector"]["select"]["options"]] == ["Alle børn", "Kun de valgte børn", "Alle børn undtagen de valgte"]


async def test_the_things_to_bring_are_kept_in_the_options_without_reading_aula_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options={"shared_rights": RIGHTS}, minor_version=6)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    runtime = entry.runtime_data
    reads = len(aula.reads)
    form = await _packing(hass)
    assert _fields(form)["things"]["suggested"] == [] and _fields(form)["packing"]["suggested"] == []
    saved = await _save(
        hass,
        form,
        {
            "things": [
                {"name": " Idrætstaske ", "icon": "mdi:bag-personal", "text": "", "contents": [{"thing": "Håndklæde", "for": "only", "children": ["11"]}]},
                {"name": "Håndklæde"},
            ],
            "packing": [{"subject": "IDR", "items": ["Idrætstaske", "Vand"]}],
        },
    )
    assert saved["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {
        "shared_rights": RIGHTS,
        "things": [
            {"name": "Idrætstaske", "icon": "mdi:bag-personal", "contents": [{"thing": "Håndklæde", "for": "only", "children": [11]}]},
            {"name": "Håndklæde", "contents": []},
        ],
        "packing": [{"subject": "IDR", "items": ["Idrætstaske", "Vand"], "for": "all", "children": []}],
    }
    assert entry.runtime_data is runtime and len(aula.reads) == reads


async def test_a_standard_that_cannot_be_kept_is_refused_naming_the_list_and_the_row(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=6)
    form = await _packing(hass)
    refused = await _save(hass, form, {"things": [{"name": "Hue"}, {"name": "hue"}], "packing": []})
    assert (refused["step_id"], refused["errors"], refused["description_placeholders"]) == ("packing", {"things": "thing_named_twice"}, {"row": "2", "name": "hue"})
    assert _fields(refused)["things"]["suggested"] == [{"name": "Hue"}, {"name": "hue"}]
    refused = await _save(hass, form, {"things": [], "packing": [{"subject": "Idræt", "items": []}]})
    assert (refused["errors"], refused["description_placeholders"]) == ({"packing": "rule_without_items"}, {"row": "1", "subject": "Idræt"})
    assert hass.config_entries.async_entries(DOMAIN)[0].options == STANDARD


async def test_choosing_who_may_do_what_keeps_the_things_to_bring(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=6)
    menu = await _menu(hass)
    options: Any = hass.config_entries.options
    owner = await options.async_configure(menu["flow_id"], {"next_step_id": "rights"})
    assert (owner["step_id"], [str(key) for key in owner["data_schema"].schema]) == ("rights", ["person"])
    everyone = await options.async_configure(menu["flow_id"], {})
    development = await options.async_configure(everyone["flow_id"], {"shared_rights": ["contacts"]})
    await _save(hass, development, {})
    assert dict(hass.config_entries.async_entries(DOMAIN)[0].options) == {"shared_rights": ["contacts"], "things": THINGS, "packing": PACKING}


async def test_the_things_to_bring_can_be_chosen_while_the_login_is_not_loaded(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    """Without the login, the children and the subjects are those the standard names."""
    await set_up(hass, freezer, options=STANDARD, minor_version=6)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    fields = _fields(await _packing(hass))
    rules = fields["packing"]["config"]["fields"]
    assert rules["children"]["selector"]["select"]["options"] == [{"value": "11", "label": "11"}]
    assert rules["subject"]["selector"]["select"]["options"] == ["Svømning"]
