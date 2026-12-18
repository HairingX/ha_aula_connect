"""Tests of the family's standard of what to bring in the options: the things and the packing rules."""

from __future__ import annotations

from typing import Any, cast

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aula_connect.const import DOMAIN, RIGHTS

from .fake_aula import CHILD, SCHOOL, FakeAula
from .test_calendars import at, event, set_up

THINGS: list[dict[str, Any]] = [
    {"name": "Håndklæde", "contents": []},
    {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "only", "children": [11]}]},
]
FORM_THINGS: list[dict[str, Any]] = [
    {"name": "Håndklæde", "contents": []},
    {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "only", "children": ["11"]}]},
]
"""The things as the form gives them."""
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


async def _rules(hass: HomeAssistant, things: list[dict[str, Any]]) -> dict[str, Any]:
    """The second step, the packing rules, once `things` are given in the first."""
    return await _save(hass, await _packing(hass), {"things": things})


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


CHILDREN = {"options": [{"value": "11", "label": "Alma"}], "multiple": True, "mode": "dropdown", "custom_value": False, "sort": False}
REACH = {
    "options": [{"value": "all", "label": "Every child"}, {"value": "only", "label": "Only the children chosen"}, {"value": "except", "label": "Every child but those chosen"}],
    "mode": "dropdown",
    "multiple": False,
    "custom_value": False,
    "sort": False,
}


def _names(*names: str) -> dict[str, Any]:
    return {"options": list(names), "custom_value": True, "mode": "dropdown", "multiple": False, "sort": False}


async def test_the_things_are_chosen_first_from_the_childrens_names_and_the_things_saved(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    form = await _packing(hass)
    assert (form["type"], form["step_id"]) == (FlowResultType.FORM, "packing")
    fields = _fields(form)
    assert list(fields) == ["things"]
    assert fields["things"]["config"] == {
        "fields": {
            "name": {"selector": {"text": {"multiline": False, "multiple": False}}, "required": True, "label": "Name"},
            "icon": {"selector": {"icon": {}}, "label": "Icon"},
            "text": {"selector": {"text": {"multiline": True, "multiple": False}}, "label": "Text"},
            "contents": {
                "selector": {
                    "object": {
                        "fields": {
                            "thing": {"selector": {"select": _names("Håndklæde", "Idrætstaske")}, "required": True, "label": "Thing"},
                            "for": {"selector": {"select": REACH}, "default": "all", "label": "For"},
                            "children": {"selector": {"select": CHILDREN}, "label": "Children"},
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
    assert fields["things"]["suggested"] == [
        {"name": "Håndklæde", "contents": []},
        {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Håndklæde", "for": "only", "children": ["11"]}]},
    ]


async def test_the_rules_are_chosen_then_from_the_things_just_given_and_the_timetables_subjects(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    aula.events[SCHOOL.id] = [
        event(1, "IDR", at(28, 8), at(28, 9), type="lesson"),
        event(2, "3.B IDR", at(29, 8), at(29, 9), type="lesson"),
        event(3, "musik", at(29, 9), at(29, 10), type="lesson"),
        event(4, "Trip", at(30, 9), at(30, 10)),
    ]
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    form = await _rules(hass, [*FORM_THINGS, {"name": "Badetøj", "contents": [{"thing": "Sæbe"}]}])
    assert (form["type"], form["step_id"]) == (FlowResultType.FORM, "rules")
    fields = _fields(form)
    assert list(fields) == ["packing"]
    assert fields["packing"]["config"] == {
        "fields": {
            "subject": {
                "selector": {"select": {"options": ["IDR", "musik", "Svømning"], "custom_value": True, "mode": "dropdown", "multiple": False, "sort": False}},
                "required": True,
                "label": "Subject",
            },
            "items": {"selector": {"select": {**_names("Håndklæde", "Idrætstaske", "Badetøj"), "multiple": True}}, "required": True, "label": "Things"},
            "for": {"selector": {"select": REACH}, "default": "all", "label": "For"},
            "children": {"selector": {"select": CHILDREN}, "label": "Children"},
        },
        "multiple": True,
        "label_field": "subject",
        "translation_key": "packing",
    }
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
    rules = _fields(await _rules(hass, []))["packing"]["config"]["fields"]
    assert [rule["label"] for rule in rules.values()] == ["Fag", "Ting", "Gælder for", "Børn"]


async def test_the_things_to_bring_are_kept_after_the_rules_without_reading_aula_again(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options={"shared_rights": RIGHTS}, minor_version=8)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    runtime = entry.runtime_data
    reads = len(aula.reads)
    form = await _packing(hass)
    assert _fields(form)["things"]["suggested"] == []
    rules = await _save(
        hass,
        form,
        {
            "things": [
                {"name": " Idrætstaske ", "icon": "mdi:bag-personal", "text": "", "contents": [{"thing": "Håndklæde", "for": "only", "children": ["11"]}]},
                {"name": "Håndklæde"},
            ]
        },
    )
    assert _fields(rules)["packing"]["suggested"] == [] and dict(entry.options) == {"shared_rights": RIGHTS}
    saved = await _save(hass, rules, {"packing": [{"subject": "IDR", "items": ["Idrætstaske", "Vand"]}]})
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
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    form = await _packing(hass)
    refused = await _save(hass, form, {"things": [{"name": "Hue"}, {"name": "hue"}]})
    assert (refused["step_id"], refused["errors"], refused["description_placeholders"]) == ("packing", {"things": "thing_named_twice"}, {"row": "2", "name": "hue"})
    assert _fields(refused)["things"]["suggested"] == [{"name": "Hue"}, {"name": "hue"}]
    rules = await _save(hass, form, {"things": []})
    refused = await _save(hass, rules, {"packing": [{"subject": "Idræt", "items": []}]})
    assert (refused["step_id"], refused["errors"], refused["description_placeholders"]) == ("rules", {"packing": "rule_without_items"}, {"row": "1", "subject": "Idræt"})
    assert _fields(refused)["packing"]["suggested"] == [{"subject": "Idræt", "items": []}]
    assert hass.config_entries.async_entries(DOMAIN)[0].options == STANDARD


RENAMED: list[dict[str, Any]] = [
    {"name": "Badehåndklæde", "contents": []},
    {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "håndklæde", "for": "only", "children": ["11"]}]},
]


async def test_a_thing_renamed_is_renamed_where_the_rules_the_things_and_the_changes_name_it(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options={**STANDARD, "packing": [{"subject": "Idræt", "items": ["Idrætstaske", "HÅNDKLÆDE"], "for": "all", "children": []}]}, minor_version=8)
    packing = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.packing
    start = at(28, 0).date()
    added = packing.async_add([CHILD.id], start, None, "add", {"kind": "thing", "name": "håndklæde"}, "Sæbe", None, None)
    swapped = packing.async_add([CHILD.id], start, None, "replace", {"kind": "subject", "name": "Håndklæde"}, "Håndklæde", "Idrætstaske", None)
    removed = packing.async_add([CHILD.id], start, None, "remove", {"kind": "day"}, None, "Håndklæde", None)
    rules = await _rules(hass, RENAMED)
    assert _fields(rules)["packing"]["suggested"] == [{"subject": "Idræt", "items": ["Idrætstaske", "Badehåndklæde"], "for": "all", "children": []}]
    assert packing.changes == [added, swapped, removed]
    await _save(hass, rules, {"packing": [{"subject": "Idræt", "items": ["Idrætstaske", "håndklæde"]}]})
    options = hass.config_entries.async_entries(DOMAIN)[0].options
    assert options["things"] == [
        {"name": "Badehåndklæde", "contents": []},
        {"name": "Idrætstaske", "icon": "mdi:bag-personal", "text": "Pakkes aftenen før.", "contents": [{"thing": "Badehåndklæde", "for": "only", "children": [11]}]},
    ]
    assert options["packing"] == [{"subject": "Idræt", "items": ["Idrætstaske", "Badehåndklæde"], "for": "all", "children": []}]
    assert packing.changes == [
        {**added, "where": {"kind": "thing", "name": "Badehåndklæde"}},
        {**swapped, "thing": "Badehåndklæde"},
        {**removed, "replaces": "Badehåndklæde"},
    ]


async def test_things_moved_are_renamed_nowhere(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    rules = await _rules(hass, [FORM_THINGS[1], FORM_THINGS[0]])
    await _save(hass, rules, {"packing": [{"subject": "Idræt", "items": ["Håndklæde"]}]})
    options = hass.config_entries.async_entries(DOMAIN)[0].options
    assert [thing["name"] for thing in options["things"]] == ["Idrætstaske", "Håndklæde"]
    assert options["things"][0]["contents"] == [{"thing": "Håndklæde", "for": "only", "children": [11]}]
    assert options["packing"][0]["items"] == ["Håndklæde"]


async def test_a_thing_renamed_while_the_login_is_not_loaded_is_renamed_in_the_changes_kept(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    made = entry.runtime_data.packing.async_add([CHILD.id], at(28, 0).date(), None, "remove", {"kind": "day"}, None, "Håndklæde", None)
    other = entry.runtime_data.packing.async_add([CHILD.id], at(28, 0).date(), None, "remove", {"kind": "day"}, None, "Sæbe", None)
    assert await hass.config_entries.async_unload(entry.entry_id)
    kept = hass_storage[f"{DOMAIN}.pack.{entry.entry_id}"]["data"]
    assert [change["id"] for change in kept] == [made["id"], other["id"]]
    await _save(hass, await _rules(hass, RENAMED), {"packing": []})
    assert hass_storage[f"{DOMAIN}.pack.{entry.entry_id}"]["data"] == [{**kept[0], "replaces": "Badehåndklæde"}, kept[1]]


async def test_nothing_is_renamed_in_the_changes_of_a_login_not_loaded_where_none_names_the_thing(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory, hass_storage: dict[str, Any]
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _save(hass, await _rules(hass, RENAMED), {"packing": []})
    assert hass_storage[f"{DOMAIN}.pack.{entry.entry_id}"]["data"] == []


async def test_choosing_who_may_do_what_keeps_the_things_to_bring(
    hass: HomeAssistant, aula: FakeAula, freezer: FrozenDateTimeFactory
) -> None:
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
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
    await set_up(hass, freezer, options=STANDARD, minor_version=8)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    rules = _fields(await _rules(hass, FORM_THINGS))["packing"]["config"]["fields"]
    assert rules["children"]["selector"]["select"]["options"] == [{"value": "11", "label": "11"}]
    assert rules["subject"]["selector"]["select"]["options"] == ["Svømning"]
