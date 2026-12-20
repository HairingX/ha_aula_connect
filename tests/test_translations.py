"""Tests of the texts the login shows."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from .conftest import untranslated

TRANSLATIONS = Path(__file__).parents[1] / "custom_components" / "aula_connect" / "translations"


@pytest.mark.parametrize("language", ["en", "da"])
@pytest.mark.parametrize("step", ["user", "reconfigure"])
def test_every_field_of_the_login_is_explained(language: str, step: str) -> None:
    texts = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))["config"]["step"][step]
    assert set(texts["data_description"]) == set(texts["data"])


@pytest.mark.parametrize("language", ["en", "da"])
def test_the_login_names_no_hardware_token(language: str) -> None:
    """MitID calls the device a code display; "hardware token" names nothing a user knows."""
    text = (TRANSLATIONS / f"{language}.json").read_text("utf-8").lower()
    assert "hardware" not in text


SERVICES = Path(__file__).parents[1] / "custom_components" / "aula_connect" / "services.yaml"


@pytest.mark.parametrize("language", ["en", "da"])
def test_every_action_and_its_every_field_is_named_and_has_an_icon(language: str) -> None:
    actions: dict[str, Any] = yaml.safe_load(SERVICES.read_text("utf-8"))
    texts = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))["services"]
    icons = json.loads((TRANSLATIONS.parent / "icons.json").read_text("utf-8"))["services"]
    assert set(texts) == set(actions) == set(icons)
    for action, described in actions.items():
        assert set(texts[action]["fields"]) == set(described["fields"]), action


SETUP_STEPS = [
    ("config", "user"),
    ("config", "authenticate"),
    ("config", "owner"),
    ("config", "owner_rights"),
    ("config", "sharing"),
    ("config", "everyone"),
    ("options", "init"),
    ("options", "owner_rights"),
    ("options", "sharing"),
    ("options", "everyone"),
]


@pytest.mark.parametrize("language", ["en", "da"])
@pytest.mark.parametrize(("flow", "step"), SETUP_STEPS)
def test_each_page_of_the_setup_says_what_it_asks_in_one_or_two_sentences(language: str, flow: str, step: str) -> None:
    texts = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))[flow]["step"][step]
    assert texts["title"] and len(texts["description"].rstrip(".").split(". ")) <= 2


@pytest.mark.parametrize("language", ["en", "da"])
def test_the_options_ask_as_the_setup_does(language: str) -> None:
    texts = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))
    assert texts["options"]["step"]["init"] == texts["config"]["step"]["owner"]
    for step in ("owner_rights", "sharing", "everyone"):
        assert texts["options"]["step"][step] == texts["config"]["step"][step]


@pytest.mark.parametrize("language", ["en", "da"])
def test_the_setup_names_only_what_home_assistant_has_users_and_automations(language: str) -> None:
    """A wall screen is only a user of its own in Home Assistant."""
    text = (TRANSLATIONS / f"{language}.json").read_text("utf-8").lower()
    assert "wall screen" not in text and "vægskærm" not in text


@pytest.mark.parametrize("language", ["en", "da"])
def test_every_error_translated_is_one_the_integration_raises(language: str) -> None:
    code = "\n".join(path.read_text(encoding="utf-8") for path in TRANSLATIONS.parent.glob("*.py"))
    exceptions = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))["exceptions"]
    built = tuple(re.findall(r'f"([a-z_]+)\{', code))
    assert [key for key in exceptions if f'"{key}"' not in code and not key.startswith(built)] == []


def test_an_error_without_a_text_or_a_value_its_text_names_is_caught() -> None:
    assert untranslated("no_such_error", {}) == ["en: no_such_error", "da: no_such_error"]
    assert untranslated("not_sent", {}) == ["en: not_sent {error}", "da: not_sent {error}"]
    assert untranslated("not_sent", {"error": "Aula answered HTTP 403"}) == []


def _selector_keys(described: object) -> set[str]:
    if isinstance(described, dict):
        fields = cast(dict[str, object], described)
        own = {key} if isinstance(key := fields.get("translation_key"), str) else set[str]()
        return own.union(*(_selector_keys(value) for value in fields.values()))
    if isinstance(described, list):
        return set[str]().union(*(_selector_keys(value) for value in cast(list[object], described)))
    return set()


@pytest.mark.parametrize("language", ["en", "da"])
def test_every_selector_translated_is_one_an_action_or_the_setup_offers(language: str) -> None:
    flows = "\n".join(path.read_text(encoding="utf-8") for path in TRANSLATIONS.parent.glob("*flow*.py"))
    offered = _selector_keys(yaml.safe_load(SERVICES.read_text("utf-8"))) | set(re.findall(r'translation_key="([a-z_]+)"', flows))
    assert set(json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))["selector"]) == offered


PROPER = frozenset({"Aula", "EasyIQ", "ID", "IDs", "MitID"})
"""The words a name in sentence case starts with a capital letter in the middle of it."""


def _entity_names(language: str) -> list[str]:
    """Every name of an entity and of an attribute, and every state's."""
    entities = cast(dict[str, dict[str, dict[str, Any]]], _texts(language)["entity"])
    names: list[str] = []
    for platform in entities.values():
        for entity in platform.values():
            names += [entity["name"], *entity.get("state", {}).values()]
            for attribute in entity.get("state_attributes", {}).values():
                names += [attribute["name"], *attribute.get("state", {}).values()]
    return names


def _texts(language: str) -> dict[str, Any]:
    return json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))


@pytest.mark.parametrize("language", ["en", "da"])
def test_every_entity_attribute_and_state_is_named_in_sentence_case(language: str) -> None:
    for name in _entity_names(language):
        words = re.sub(r"\{\w+\}", "", name).replace("-", " ").split()
        assert all(word[0].islower() or word in PROPER or word[0].isdigit() for word in words[1:]), name


@pytest.mark.parametrize("language", ["en", "da"])
def test_every_event_entity_names_its_device_and_every_event_type_it_fires(language: str) -> None:
    from custom_components.aula_connect.enums import UNKNOWN
    from custom_components.aula_connect.notifications import EVENT_TYPES

    events = cast(dict[str, dict[str, Any]], _texts(language)["entity"]["event"])
    for key, entity in events.items():
        attributes = entity["state_attributes"]
        assert "device_id" in attributes, key
        assert set(attributes["event_type"]["state"]) == {*EVENT_TYPES, UNKNOWN}, key


def test_the_danish_entities_spell_present_one_way() -> None:
    spelled = {match.lower() for name in _entity_names("da") for match in re.findall(r"til ?stede", name, re.IGNORECASE)}
    assert spelled == {"tilstede"}
