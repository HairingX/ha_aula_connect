"""Tests of the texts the login shows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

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
