"""Write the reference of Aula Connect's public API, `docs/websocket-api.md`, from its contract,
`api/aula_connect.api.json`.

Run `python scripts/api_doc.py` to write it, or `python scripts/api_doc.py --check` to fail where
what is committed differs from what the contract gives.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).parents[1]
CONTRACT = ROOT / "api" / "aula_connect.api.json"
OUTPUT = ROOT / "docs" / "websocket-api.md"
DEFS = "#/$defs/"
EVENT_DATA = "#/entities/event/data/properties/"
ENDINGS = {"entry_unloaded": "when the login is unloaded", "device_disabled": "when the child's device is disabled"}
"""Each reason a subscription ends for, in words."""

INTRODUCTION = """\
Every client of Aula Connect - a frontend, a script, another integration - uses the same API: the
websocket commands below, the actions, and the entities. This reference is generated from the
contract in `api/aula_connect.api.json`, a JSON Schema (draft 2020-12) that the tests hold the
integration to; the contract is the authority, and this page says the same in words.

## How the commands work

- A command is a websocket message with `id` and `type`, the command's name, and the fields its
  request lists; a field not listed is refused with `invalid_format`.
- A **command** answers once with its result. A **subscription** answers with a `null` result
  once it is set up, then sends its data as events: at once, then only when it changed, never the
  same twice. Where a subscription ends, it sends `{"ended": true}` once, when the login is
  unloaded, or for a subscription about a child when the child's device is disabled, and nothing
  after; the client subscribes again.
- A **change** acts in Aula, or in what Aula Connect keeps, on a user's explicit act. It takes
  `request_key`, a key of the client's own, new for every act. A change Aula answered with an
  error is read back: found done, it answers as done with `after_error: true`; otherwise it is
  refused, and a change that cannot be told is listed by `aula_connect/unsettled/subscribe` until
  it is.
- A `request_key` is the Home Assistant user's own: two users' keys never meet. What became of
  the change sent with it is kept a day (`request_kept_seconds`): the same key sent again with the
  same command and arguments answers as the first did - done, refused or failed alike - and sends
  nothing again, so a retry meant to send anew takes a new key. Arguments are the same once every
  field that is null or at its default is left out, at any depth. The key sent with another
  command or other arguments is refused with `request_conflict`, and while the first call is
  still made ready, with `in_progress`. `aula_connect/request/get` tells what became of a key.
- An error has a `code`, a `message` in English for logs, and, where Aula Connect raises it, a
  `translation_key`, the stable identifier to act on, with `translation_domain` and
  `translation_placeholders`. Errors Home Assistant raises by itself carry only `code` and
  `message`.
- An enum is **closed** where a client sends it: a value is added only with a new major API. An
  **open** enum is one Aula Connect sends, and it may gain values. A client reads a value of an
  open enum it does not know as `unknown`.
- An open enum whose fallback is `unknown` is one where Aula Connect sends `unknown` for a value
  from Aula it does not know, and raises a repair issue naming that value. An open enum without a
  fallback is computed by Aula Connect: it never sends `unknown`, and may gain values in a later
  revision.
- `null` and an empty list are always sent as such: a field listed is always present.
- A client ignores a field of an answer or an event it does not know, and reads an unknown error
  key by its `code`.
- Within major API 1, a revision only adds: a command, an action, an optional request field, an
  answer field, an event's or an event entity's data field, an open enum's value, an error key
  under an existing code, a placeholder, an entity or an attribute.
"""


def _escaped(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _type(schema: Any) -> str:
    """`schema` in a few words, linking the types it names."""
    node = cast(dict[str, Any], schema)
    if isinstance(reference := node.get("$ref"), str):
        if reference.startswith(DEFS):
            name = reference.removeprefix(DEFS)
            return f"[{name}](#{name})"
        command = reference.removeprefix("#/commands/").split("/")[0].replace("~1", "/").replace("~0", "~")
        return f"as `{command}` answers"
    if "anyOf" in node:
        variants = cast(list[Any], node["anyOf"])
        named = [_type(variant) for variant in variants if cast(dict[str, Any], variant).get("type") != "null"]
        nullable = len(named) < len(variants)
        return " or ".join(named) + (" or null" if nullable else "")
    if "const" in node:
        return f"`{json.dumps(node['const'])}`"
    if "enum" in node:
        return "one of " + ", ".join(f"`{value}`" for value in cast(list[Any], node["enum"]))
    kind = node.get("type")
    if kind == "array":
        sized = _bounds(node.get("minItems"), node.get("maxItems"), "item")
        return f"list of {_type(node.get('items', {}))}{sized}"
    if kind == "object":
        if isinstance(values := node.get("additionalProperties"), dict):
            return f"map of text to {_type(values)}"
        return "object"
    if kind == "string":
        text = "text"
        if "format" in node:
            text += f" ({node['format']})"
        elif "pattern" in node:
            text += f" matching `{node['pattern']}`"
        return text + _bounds(node.get("minLength"), node.get("maxLength"), "character")
    if kind == "integer":
        return "integer" + _bounds(node.get("minimum"), node.get("maximum"), None)
    if kind in ("boolean", "number", "null"):
        return str(kind)
    return "any value"


def _bounds(low: Any, high: Any, unit: str | None) -> str:
    if low is None and high is None:
        return ""
    units = f" {unit}s" if unit else ""
    if low is not None and high is not None:
        return f", {low} to {high}{units}"
    if low is not None:
        return f", at least {low}{units}"
    return f", at most {high}{units}"


def _object(schema: Any) -> dict[str, Any] | None:
    """The object `schema` describes inline, with its fields; None where it is anything else."""
    node = cast(dict[str, Any], schema)
    if "anyOf" in node:
        objects = [found for variant in cast(list[Any], node["anyOf"]) if (found := _object(variant)) is not None]
        return objects[0] if len(objects) == 1 else None
    if node.get("type") == "array":
        return _object(node.get("items", {}))
    return node if node.get("type") == "object" and "properties" in node else None


def _rows(schema: Any, prefix: str = "") -> list[str]:
    """A table's rows for every field of the object `schema`, the fields of inline objects within
    it named after it."""
    node = _object(schema)
    if node is None:
        return []
    required = set(cast(list[str], node.get("required", [])))
    rows: list[str] = []
    for name, field in cast(dict[str, Any], node["properties"]).items():
        field_node = cast(dict[str, Any], field)
        nested = _object(field_node)
        kind = "object" if nested is field_node else _type(field_node)
        notes = [str(field_node.get("description", ""))]
        if "default" in field_node:
            notes.append(f"Default `{json.dumps(field_node['default'])}`.")
        path = f"{prefix}{name}"
        rows.append(f"| `{path}` | {_escaped(kind)} | {'yes' if name in required else 'no'} | {_escaped(' '.join(n for n in notes if n))} |")
        if nested is not None and "$ref" not in field_node:
            inner = "[]" if field_node.get("type") == "array" or any(
                cast(dict[str, Any], variant).get("type") == "array" for variant in cast(list[Any], field_node.get("anyOf", []))
            ) else ""
            rows += _rows(nested, f"{path}{inner}.")
    return rows


def _attribute(name: str, schema: Any) -> str:
    """A state attribute with its type, but where it is a field of the event data, described there."""
    reference = cast(dict[str, Any], schema).get("$ref")
    if isinstance(reference, str) and reference.startswith(EVENT_DATA):
        return f"`{name}`"
    return f"`{name}`: {_type(schema)}"


def _fields(schema: Any, required_header: str = "Required") -> list[str]:
    """`schema` as a table of its fields, or in words where it is no object with fields."""
    rows = _rows(schema)
    if not rows:
        node = cast(dict[str, Any], schema)
        if node.get("type") == "object" and not node.get("properties") and node.get("additionalProperties") is False:
            return ["An empty object.", ""]
        return [f"{_type(schema)}.", ""]
    return [f"| Field | Type | {required_header} | Description |", "| --- | --- | --- | --- |", *rows, ""]


def _command(name: str, spec: dict[str, Any], placeholders: dict[str, dict[str, str]]) -> list[str]:
    lines = [f"### `{name}`", "", str(spec["description"]), ""]
    facts = [f"A {spec['kind']}, since revision {spec['since']}."]
    if spec.get("right_by_kind"):
        rights = ", ".join(f"`{kind}`: `{right}`" for kind, right in cast(dict[str, str], spec["right_by_kind"]).items())
        facts.append(f"The right it takes, by kind: {rights}.")
    elif spec["right"]:
        facts.append(f"It takes the right `{spec['right']}`.")
    if spec["action"]:
        facts.append(f"The action `{spec['action']}` does the same.")
    lines += [" ".join(facts), "", "**Request**", "", *_fields(spec["request"])]
    if spec["kind"] == "subscription":
        lines += ["**Answer**: `null`, then the events.", "", "**Event**", "", *_fields(spec["event"], "Always")]
        if ends := cast(list[str], spec["ends"]):
            lines += ['It ends with `{"ended": true}` ' + ", or ".join(ENDINGS[reason] for reason in ends) + ".", ""]
        else:
            lines += ["It never ends.", ""]
    else:
        lines += ["**Answer**", "", *_fields(spec["result"], "Always")]
    lines += ["**Errors**", "", "| Code | Translation key | Placeholders |", "| --- | --- | --- |"]
    lines += [f"| `{code}` | `{key}` | {_names(placeholders[key])} |" for code, key in cast(list[list[str]], spec["errors"])]
    example = cast(list[Any], spec["examples"]["valid"])[0]
    message = json.dumps({"id": 1, "type": name, **cast(dict[str, Any], example)}, ensure_ascii=False)
    return [*lines, "", "**Example**", "", "```json", message, "```", ""]


def _names(placeholders: dict[str, str]) -> str:
    return ", ".join(f"`{name}`" for name in placeholders)


def _placeholders(placeholders: dict[str, dict[str, str]]) -> list[str]:
    lines = [
        "## Errors",
        "",
        "The placeholders each translation key's errors carry in `translation_placeholders`, always all of them, each a text.",
        "",
        "| Translation key | Placeholders |",
        "| --- | --- |",
    ]
    for key, names in placeholders.items():
        told = "; ".join(f"`{name}`: {_escaped(text)}" for name, text in names.items()) or "none"
        lines.append(f"| `{key}` | {told} |")
    return [*lines, ""]


def _definition(name: str, schema: dict[str, Any], enums: dict[str, Any]) -> list[str]:
    lines = [f"### {name}", ""]
    if "description" in schema:
        lines += [str(schema["description"]), ""]
    if name in enums:
        spec = cast(dict[str, Any], enums[name])
        kind = "A closed enum: a client sends it." if spec["closed"] else "An open enum: it may gain values."
        if "fallback" in spec:
            kind += f" A value Aula Connect does not know is sent as `{spec['fallback']}`."
        lines += [kind, "", ", ".join(f"`{value}`" for value in cast(list[Any], schema["enum"])), ""]
        return lines
    return lines + _fields(schema, "Always")


def _action(name: str, spec: dict[str, Any]) -> list[str]:
    lines = [f"### `aula_connect.{name}`", "", str(spec["description"]), ""]
    facts = ["It only answers." if spec["response"] == "only" else "It answers where asked to."]
    if spec["admin"]:
        facts.append("For an administrator.")
    if spec["right"]:
        facts.append(f"It takes the right `{spec['right']}`.")
    for field, right in cast(dict[str, str], spec.get("right_by_field", {})).items():
        facts.append(f"Given `{field}`, it takes the right `{right}` in its place.")
    if spec["command"]:
        facts.append(f"It does what `aula_connect/{spec['command']}` does.")
    lines += [" ".join(facts), "", "**Fields**", "", *_fields(spec["fields"])]
    if spec["result"] is not None:
        lines += ["**Response**", "", *_fields(spec["result"], "Always")]
    keys = cast(list[str], spec["keys"])
    if keys:
        lines += ["**Errors**: " + ", ".join(f"`{key}`" for key in keys) + ".", ""]
    return lines


def _deprecations(deprecations: list[Any]) -> list[str]:
    if not deprecations:
        return []
    items = cast(list[dict[str, Any]], deprecations)
    lines = [f"- The {item['kind']} `{item['name']}`, since revision {item['since']}." for item in items]
    return ["## Deprecated", "", "Removed with the next major API:", "", *lines, ""]


def render(contract: dict[str, Any]) -> str:
    """The reference of the API `contract` states, as Markdown."""
    commands = cast(dict[str, dict[str, Any]], contract["commands"])
    actions = cast(dict[str, dict[str, Any]], contract["actions"])
    lines = [
        f"# {contract['title']}",
        "",
        f"{contract['description']} API {contract['api']}, revision {contract['revision']}.",
        "",
        INTRODUCTION,
        "## Limits",
        "",
        "A limit whose name ends in `_min` is the least a request may give; every other is the most.",
        "",
        "| Limit | Value |",
        "| --- | --- |",
        *(f"| `{name}` | {value} |" for name, value in cast(dict[str, Any], contract["limits"]).items()),
        "",
        *_deprecations(cast(list[Any], contract["deprecations"])),
        "## Groups of changes",
        "",
        "Two changes of the same group can clash: one is held back while the other is not yet known done.",
        "",
        "| Change | Groups |",
        "| --- | --- |",
        *(f"| `{name}` | {', '.join(f'`{group}`' for group in groups)} |" for name, groups in cast(dict[str, list[str]], contract["groups"]).items()),
        "",
        *_placeholders(cast(dict[str, dict[str, str]], contract["placeholders"])),
        "## Commands",
        "",
        "| Command | Kind | Right | Action |",
        "| --- | --- | --- | --- |",
    ]
    for name, spec in commands.items():
        right = "by kind" if spec.get("right_by_kind") else f"`{spec['right']}`" if spec["right"] else ""
        action = f"`{spec['action']}`" if spec["action"] else ""
        lines.append(f"| `{name}` | {spec['kind']} | {right} | {action} |")
    lines.append("")
    placeholders = cast(dict[str, dict[str, str]], contract["placeholders"])
    for name, spec in commands.items():
        lines += _command(name, spec, placeholders)
    lines += ["## Types", ""]
    for name, schema in cast(dict[str, dict[str, Any]], contract["$defs"]).items():
        lines += _definition(name, schema, cast(dict[str, Any], contract["enums"]))
    lines += ["## Actions", "", "| Action | Response | Right |", "| --- | --- | --- |"]
    for name, spec in actions.items():
        right = "administrator" if spec["admin"] else f"`{spec['right']}`" if spec["right"] else ""
        if spec.get("right_by_field"):
            right += " or by field"
        lines.append(f"| `aula_connect.{name}` | {spec['response']} | {right} |")
    lines.append("")
    for name, spec in actions.items():
        lines += _action(name, spec)
    entities = cast(dict[str, Any], contract["entities"])
    lines += ["## Entities", "", "| Entity | One per | States | Attributes |", "| --- | --- | --- | --- |"]
    for entity in cast(list[dict[str, Any]], entities["list"]):
        states = ", ".join(f"`{state}`" for state in cast(list[str], entity.get("options", [])))
        if "description" in entity:
            states = f"{states}. {entity['description']}" if states else str(entity["description"])
        attributes = "; ".join(_attribute(name, schema) for name, schema in cast(dict[str, Any], entity["attributes"]).items())
        lines.append(f"| `{entity['entity_id']}` | {entity['scope']} | {states} | {attributes} |")
    lines += ["", "### Event data", "", "The event entities fire these event types:", ""]
    lines += [_type(entities["event"]["event_types"]) + ".", "", "Each with this data:", "", *_fields(entities["event"]["data"], "Always")]
    lines += ["### To-do items", ""]
    lines += [f"- `{name}`: {text}" for name, text in cast(dict[str, str], entities["todo"]).items()]
    return "\n".join(lines).rstrip("\n") + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write the reference, or with `--check` tell whether it is up to date; 1 where it is not."""
    parser = argparse.ArgumentParser(description="Write the reference of Aula Connect's API from its contract.")
    parser.add_argument("--check", action="store_true", help="fail where the reference is not up to date")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    arguments = parser.parse_args(argv)
    output = cast(Path, arguments.output)
    text = render(json.loads(CONTRACT.read_text("utf-8")))
    if arguments.check:
        if not output.exists() or output.read_text("utf-8") != text:
            print(f"{output} is not up to date: run python scripts/api_doc.py", file=sys.stderr)
            return 1
        return 0
    output.write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
