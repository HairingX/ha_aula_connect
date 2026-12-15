"""No name Home Assistant has deprecated is used, by the integration or by its tests."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from types import ModuleType

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "aula_connect"


def _dotted(node: ast.expr) -> str | None:
    """The dotted name an expression of names and attributes reads, such as `a.b.c`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (owner := _dotted(node.value)) is not None:
        return f"{owner}.{node.attr}"
    return None


def _module(name: str) -> ModuleType | None:
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


def _deprecated_names(path: Path) -> list[str]:
    """The names Home Assistant marks deprecated that a module imports or reads from one of its modules."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: dict[str, str] = {}
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("homeassistant"):
            source = importlib.import_module(node.module or "")
            for alias in node.names:
                if hasattr(source, f"_DEPRECATED_{alias.name}"):
                    found.append(f"{path.name}: {node.module}.{alias.name}")
                member = getattr(source, alias.name, None)
                if isinstance(member, ModuleType) or (member is None and _module(f"{node.module}.{alias.name}")):
                    modules[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("homeassistant"):
                    bound = alias.asname or alias.name.partition(".")[0]
                    modules[bound] = alias.name if alias.asname else bound
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or (owner := _dotted(node.value)) is None:
            continue
        head, _, rest = owner.partition(".")
        if head in modules and (module := _module(".".join(filter(None, (modules[head], rest))))) is not None:
            if hasattr(module, f"_DEPRECATED_{node.attr}"):
                found.append(f"{path.name}: {module.__name__}.{node.attr}")
    return found


def test_nothing_uses_a_name_home_assistant_has_deprecated() -> None:
    """Home Assistant reports a deprecated name once, when it is first imported: often before a test runs."""
    found = [name for path in [*INTEGRATION.rglob("*.py"), *Path(__file__).parent.rglob("*.py")] for name in _deprecated_names(path)]
    assert found == []
