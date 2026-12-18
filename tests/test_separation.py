"""Tests that the integration describes its API for any client, and names none but in the README's
quick start."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
PACKAGE = ROOT / "custom_components" / "aula_connect"
CLIENT = re.compile(
    r"(?<![\w:-])cards?(?![\w-])|dashboards?(?!_was_updated)|ha_aula_connect_card|lovelace|custom:aula-connect"
    r"|\b(?!(?:for|af)kort)\w+kort(?:et|ets|ene|enes)?\b|\bets? kort\b|\bkort(?:et|ets|ene|enes)\b",
    re.IGNORECASE,
)
QUICK_START = re.compile(r"^\*\*Quick start:\*\*.*?(?:\n\n|\Z)", re.MULTILINE | re.DOTALL)


def _files() -> list[Path]:
    package = sorted(path for path in PACKAGE.rglob("*") if path.suffix in {".py", ".json", ".yaml"} and "__pycache__" not in path.parts)
    tests = sorted(path for path in (ROOT / "tests").rglob("*.py") if path.name != Path(__file__).name)
    project = [ROOT / "README.md", ROOT / "CLAUDE.md", ROOT / "CONTRIBUTING.md", ROOT / "hacs.json", ROOT / "pyproject.toml"]
    issue_templates = sorted((ROOT / ".github" / "ISSUE_TEMPLATE").glob("*.yml"))
    scripts = sorted(path for path in (ROOT / "scripts").iterdir() if path.is_file())
    api = sorted((ROOT / "api").rglob("*.json"))
    return [*project, *sorted((ROOT / "docs").glob("*.md")), *issue_templates, *scripts, *api, *package, *tests]


def _readme_without_quick_start() -> str:
    return QUICK_START.sub("", (ROOT / "README.md").read_text("utf-8"))


def test_the_integration_names_no_client_of_its_api() -> None:
    texts = {path: _readme_without_quick_start() if path.name == "README.md" else path.read_text("utf-8") for path in _files()}
    named = [
        f"{path.relative_to(ROOT)}:{text.count(chr(10), 0, match.start()) + 1}: {match.group()}"
        for path, text in texts.items()
        for match in CLIENT.finditer(text)
    ]
    assert named == []


def test_the_readme_names_a_client_only_in_its_quick_start_under_the_title() -> None:
    """A ready-made client is offered once, at the top, and the API is described for any."""
    readme = (ROOT / "README.md").read_text("utf-8")
    [quick_start] = QUICK_START.findall(readme)
    title, _, rest = readme.partition("\n\n")
    assert title.startswith("# ") and rest.startswith(quick_start)
    assert "](https://github.com/HairingX/ha_aula_connect_card)" in quick_start


@pytest.mark.parametrize(
    "text",
    ["the card", "et billedkort", "som nyhedskort viser", "ets kort", "kortene", "custom:aula-connect", "Lovelace", "the dashboard"],
)
def test_a_client_named_in_any_form_is_found(text: str) -> None:
    assert CLIENT.search(text)


@pytest.mark.parametrize("text", ["mdi:card-account-phone-outline", "forkortet", "afkorte", "kortere", "aula_connect", "dashboard_was_updated"])
def test_words_that_name_no_client_are_not_found(text: str) -> None:
    assert not CLIENT.search(text)


def test_every_file_a_user_or_contributor_reads_is_searched() -> None:
    searched = {path.relative_to(ROOT).as_posix() for path in _files()}
    assert {".github/ISSUE_TEMPLATE/problem.yml", "hacs.json", "pyproject.toml", "scripts/setup.sh", "scripts/api_doc.py", "api/aula_connect.api.json", "tests/__init__.py"} <= searched
