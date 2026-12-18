"""Tests that the integration describes its API for any client, and names none but in the README's
quick start."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
PACKAGE = ROOT / "custom_components" / "aula_connect"
CLIENT = re.compile(
    r"(?<![\w:-])cards?(?![\w-])|dashboards?|ha_aula_connect_card|\b(?!forkort)\w*kort(?:et|ets|ene|enes)\b",
    re.IGNORECASE,
)
QUICK_START = re.compile(r"^\*\*Quick start:\*\*.*?(?:\n\n|\Z)", re.MULTILINE | re.DOTALL)


def _files() -> list[Path]:
    package = sorted(path for path in PACKAGE.rglob("*") if path.suffix in {".py", ".json", ".yaml"} and "__pycache__" not in path.parts)
    tests = sorted(path for path in (ROOT / "tests").glob("*.py") if path.name != Path(__file__).name)
    return [ROOT / "README.md", ROOT / "CLAUDE.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").glob("*.md")), *package, *tests]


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
