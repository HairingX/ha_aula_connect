"""The integration's public API as `api/aula_connect.api.json` states it, and the checks that hold
the websocket commands and the actions to it: what each takes, answers and refuses with, and the
transcripts that hold what a schema cannot say."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, cast

from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_bytes
from homeassistant.util.json import json_loads
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from jsonschema.protocols import Validator
from probatio.codecs import UNSUPPORTED
from probatio.codecs.jsonschema import to_json_schema
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable

from custom_components.aula_connect.websocket_api import not_boolean

ROOT = Path(__file__).parents[1]
API = ROOT / "api"
CONTRACT_PATH = API / "aula_connect.api.json"
RELEASED = API / "released"
TRANSCRIPTS = API / "transcripts"
CONTRACT: dict[str, Any] = json.loads(CONTRACT_PATH.read_text("utf-8"))
URI = "urn:aula-connect:api"
PREFIX = "aula_connect/"
RECORD = "AULA_CONNECT_RECORD_TRANSCRIPTS"
"""The environment variable that, set to 1, writes the transcripts anew in place of comparing them."""

PENDING: dict[str, str | None] = {
    "aula_connect/info": None,
    "aula_connect/child/subscribe": "aula_connect/children",
    "aula_connect/week/subscribe": "aula_connect/week/subscribe",
    "aula_connect/today/subscribe": "aula_connect/today/subscribe",
    "aula_connect/plan/subscribe": "aula_connect/plans/subscribe",
    "aula_connect/plan/overlap/get": "aula_connect/plan/overlap",
    "aula_connect/plan/save": "aula_connect/plan/save",
    "aula_connect/plan/repeat/delete": "aula_connect/plan/delete_repeat",
    "aula_connect/pickup/create": "aula_connect/pickup/add",
    "aula_connect/pickup/delete": "aula_connect/pickup/delete",
    "aula_connect/go_home_with/list": "aula_connect/go_home_with",
    "aula_connect/opening_hours/get": "aula_connect/opening_hours",
    "aula_connect/sick/check": "aula_connect/sick/check",
    "aula_connect/sick/report": "aula_connect/sick/report",
    "aula_connect/sick/undo": "aula_connect/sick/undo",
    "aula_connect/vacation/list": "aula_connect/vacations",
    "aula_connect/vacation/create": "aula_connect/vacation/add",
    "aula_connect/vacation/delete": "aula_connect/vacation/delete",
    "aula_connect/vacation_request/list": "aula_connect/vacation_requests",
    "aula_connect/vacation_request/answer": "aula_connect/vacation_request/answer",
    "aula_connect/event/get": "aula_connect/event",
    "aula_connect/event/answer": "aula_connect/event/answer",
    "aula_connect/meeting/book": "aula_connect/meeting/book",
    "aula_connect/meeting/move": "aula_connect/meeting/move",
    "aula_connect/meeting/decline": "aula_connect/meeting/decline",
    "aula_connect/thread/subscribe": "aula_connect/messages/subscribe",
    "aula_connect/thread/list": "aula_connect/threads/page",
    "aula_connect/child/thread/list": "aula_connect/threads",
    "aula_connect/thread/get": "aula_connect/thread",
    "aula_connect/thread/reply": "aula_connect/thread/reply",
    "aula_connect/thread/mark_read": "aula_connect/thread/read",
    "aula_connect/thread/mark_unread": "aula_connect/thread/unread",
    "aula_connect/post/subscribe": "aula_connect/posts/subscribe",
    "aula_connect/post/mark_seen": "aula_connect/post/seen",
    "aula_connect/album/subscribe": "aula_connect/albums/subscribe",
    "aula_connect/album/get": "aula_connect/album",
    "aula_connect/album/mark_seen": "aula_connect/album/seen",
    "aula_connect/album/mark_opened": "aula_connect/album/opened",
    "aula_connect/media/mark_seen": "aula_connect/media/shown",
    "aula_connect/contact_group/subscribe": "aula_connect/contact_groups/subscribe",
    "aula_connect/contact_group/get": "aula_connect/contacts",
    "aula_connect/unread/subscribe": "aula_connect/unread/subscribe",
    "aula_connect/notification/list": "aula_connect/notifications/items",
    "aula_connect/notification/clear": "aula_connect/notifications/clear",
    "aula_connect/refresh": "aula_connect/refresh",
    "aula_connect/unsettled/subscribe": "aula_connect/unsettled/subscribe",
    "aula_connect/unsettled/check": "aula_connect/check",
    "aula_connect/request/get": "aula_connect/request",
    "aula_connect/pack/change/create": "aula_connect/pack/changes/add",
    "aula_connect/pack/standard/update": None,
    "aula_connect/pack/thing/update": None,
    "aula_connect/pack/preview": "aula_connect/pack/preview",
    "aula_connect/task/tick": "aula_connect/task/tick",
}
"""The commands not yet in their final shape, by their name in the contract, each with the name it
is registered under now, None where it is not there yet. A command leaves this once it is the
contract's; until then its request, answers and transcripts are not held to it."""

RETIRING = frozenset({"aula_connect/message/reply", "aula_connect/pack/change/icon"})
"""The commands registered now that the contract no longer has."""

PENDING_ACTIONS: dict[str, str | None] = {
    "add_pack_change": "add_pack_change",
    "add_pickup": "add_pickup",
    "add_vacation": "add_vacation",
    "answer_event": "answer_event",
    "answer_vacation_request": "answer_vacation_request",
    "book_meeting_time": "book_meeting_time",
    "check_change": "check_change",
    "check_sick_report": "check_sick_report",
    "clear_notifications": "clear_notifications",
    "decline_meeting": "decline_meeting",
    "delete_pack_change": "delete_pack_change",
    "delete_pickup": "delete_pickup",
    "delete_plan_repeat": "delete_plan_repeat",
    "delete_vacation": "delete_vacation",
    "get_album": "get_album",
    "get_albums": "get_albums",
    "get_contact_group": None,
    "get_contact_groups": "get_contacts",
    "get_event": "get_event",
    "get_go_home_with": "get_go_home_with",
    "get_media": "get_media",
    "get_notifications": "get_notifications",
    "get_opening_hours": "get_opening_hours",
    "get_packing": "get_packing",
    "get_plan_overlap": "get_plan_overlap",
    "get_plans": "get_plans",
    "get_post": "get_post",
    "get_posts": "get_posts",
    "get_thread": "get_thread",
    "get_threads": "get_threads",
    "get_vacation_requests": "get_vacation_requests",
    "get_vacations": "get_vacations",
    "mark_album_seen": None,
    "mark_post_seen": "mark_post_seen",
    "mark_thread_read": None,
    "mark_thread_unread": None,
    "move_meeting_time": "move_meeting_time",
    "probe_widgets": "probe_widgets",
    "read": "read",
    "reply_to_thread": "send_message",
    "report_sick": "report_sick",
    "save_plan": "save_plan",
    "set_pack_thing_icon": None,
    "undo_sick": "undo_sick",
    "update_pack_standard": None,
}
"""The actions not yet in their final shape, by their name in the contract, each with the name it is
registered under now, None where it is not there yet."""

LISTED_ERRORS = frozenset(
    {
        ("not_sent", "not_sent"),
        ("not_sent", "not_written"),
        ("not_done", "not_done"),
        ("outcome_unknown", "outcome_unknown"),
        ("unsettled", "unsettled"),
        ("request_conflict", "request_conflict"),
        ("in_progress", "in_progress"),
    }
)
"""The errors of a change listed and read back."""

PENDING_ERRORS: dict[str, frozenset[tuple[str, str]]] = {
    "aula_connect/album/mark_opened": LISTED_ERRORS,
    "aula_connect/media/mark_seen": LISTED_ERRORS,
}
"""The errors pending commands answer with now that their final shape does not have: the marks of
an album opened and a picture shown are listed and read back until they are not."""

PENDING_KEYS: dict[str, frozenset[str]] = {"read": frozenset({"right_missing"}), "probe_widgets": frozenset({"right_missing"})}
"""The keys pending actions raise now that their final shape does not have: the right `tools`, which
an administrator's own takes the place of."""


RETIRING_RIGHTS = frozenset({"tools"})
"""The rights a login's options have now that the contract no longer has."""

PENDING_EVENT_DATA = frozenset({"device_id"})
"""The fields of the event entities' data the contract has that they do not send yet."""

PENDING_EVENT_TYPES = frozenset({"other"})
"""The event types the contract has that the event entities do not fire yet."""

CONVERTED: dict[Any, dict[str, Any]] = {
    cv.date: {"$ref": "#/$defs/day"},
    cv.time: {"$ref": "#/$defs/time_of_day_request"},
    not_boolean: {},
}
"""The JSON Schema of each validator probatio's converter cannot express; `not_boolean` adds nothing
to an integer, which JSON Schema never takes as a boolean."""

TARGETS = frozenset({"config_entry_id", "device_id"})
"""The fields that name an action's login or child, which its command names otherwise."""

CORE_CODES = frozenset(CONTRACT["$defs"]["core_error"]["properties"]["code"]["enum"])
"""The codes Home Assistant sends errors with by itself, without a translation."""

UNTRANSLATED = frozenset({"unauthorized", "timeout", "unknown_error"})
"""The codes Home Assistant may refuse a request its schema takes with, without a translation."""

DATA = frozenset({"const", "default", "enum", "examples"})
"""The keywords of a schema whose value is data, not a schema."""

ULID = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")
"""An id made anew at every run: a config entry's, a listed change's, a change of what is brought."""


def escaped(name: str) -> str:
    """`name` as a JSON pointer's part."""
    return name.replace("~", "~0").replace("/", "~1")


def registered_name(command: str) -> str | None:
    """The name the contract's `command` is registered under now; None where it is not yet."""
    return PENDING[command] if command in PENDING else command


def held(command: str) -> bool:
    """Whether the registered command `command` is held to the contract: it is the contract's, and pending no more."""
    return command in CONTRACT["commands"] and command not in PENDING


def held_action(service: str) -> bool:
    """Whether the action `service` is held to the contract."""
    return service in CONTRACT["actions"] and service not in PENDING_ACTIONS


def refusals_of(command: str) -> str | None:
    """The contract's name of the registered command `command` whose errors alone are held to the
    contract, as it is pending; None where it is held whole, or not the contract's."""
    return next((name for name, registered in PENDING.items() if registered == command), None)


def action_refusals_of(service: str) -> str | None:
    """The contract's name of the action `service` whose errors alone are held to the contract, as
    it is pending; None where it is held whole, or not the contract's."""
    return next((name for name, registered in PENDING_ACTIONS.items() if registered == service), None)


def expected_commands() -> set[str]:
    """The commands registered now, as the contract and what is pending tell them."""
    final = {command for command in CONTRACT["commands"] if command not in PENDING}
    return final | {name for name in PENDING.values() if name is not None} | RETIRING


def expected_actions() -> set[str]:
    """The actions registered now, as the contract and what is pending tell them."""
    final = {action for action in CONTRACT["actions"] if action not in PENDING_ACTIONS}
    return final | {name for name in PENDING_ACTIONS.values() if name is not None}


def _converted(node: Any) -> Any:
    try:
        return CONVERTED.get(node, UNSUPPORTED)
    except TypeError:
        return UNSUPPORTED


def request_of(ws_schema: Any) -> dict[str, Any]:
    """The JSON Schema of a command's fields, from the schema it is registered with, without the
    message's own `id` and `type`.

    Raises:
        SchemaError: A validator is neither probatio's nor in CONVERTED.
    """
    if ws_schema is False:
        return {"type": "object", "properties": {}, "additionalProperties": False}
    converted = to_json_schema(ws_schema, strict=True, custom_serializer=_converted)
    properties = {name: value for name, value in converted["properties"].items() if name not in ("id", "type")}
    required = [name for name in converted.get("required", []) if name not in ("id", "type")]
    schema: dict[str, Any] = {**converted, "properties": properties}
    schema.pop("required", None)
    if required:
        schema["required"] = required
    return schema


def normalized(schema: Any) -> Any:
    """`schema` with every reference to the contract's own definitions written out, and without
    the words that only document it, so that two schemas that take the same compare equal; a
    field named as such a word is kept."""
    if isinstance(schema, list):
        return [normalized(item) for item in cast(list[Any], schema)]
    if not isinstance(schema, dict):
        return schema
    node = cast(dict[str, Any], schema)
    if isinstance(reference := node.get("$ref"), str) and reference.startswith("#/$defs/"):
        rest = {name: value for name, value in node.items() if name != "$ref"}
        return normalized({**CONTRACT["$defs"][reference.removeprefix("#/$defs/")], **rest})
    out: dict[str, Any] = {}
    for name, value in node.items():
        if name in ("description", "title"):
            continue
        if name in DATA:
            out[name] = value
        elif name in ("properties", "$defs") and isinstance(value, dict):
            out[name] = {field: normalized(inner) for field, inner in cast(dict[str, Any], value).items()}
        else:
            out[name] = normalized(value)
    if isinstance(required := out.get("required"), list):
        out["required"] = sorted(cast(list[str], required))
    return out


@cache
def _registry() -> Registry[Any]:
    registry: Registry[Any] = Registry()
    resource: Resource[Any] = Resource.from_contents(CONTRACT)
    return registry.with_resource(URI, resource)


def resolves(reference: str) -> bool:
    """Whether the contract's own `reference`, such as `#/$defs/day`, names a schema in it."""
    try:
        _registry().resolver().lookup(f"{URI}{reference}")
    except Unresolvable:
        return False
    return True


def problems(pointer: str, instance: Any) -> list[str]:
    """Why `instance` is not what the contract's schema at `pointer` takes; none where it is."""
    validator = Draft202012Validator({"$ref": f"{URI}#{pointer}"}, registry=_registry(), format_checker=FormatChecker())
    return [f"{pointer} {'/'.join(map(str, error.absolute_path))}: {error.message}" for error in _errors(validator, instance)]


def _errors(validator: Validator, instance: Any) -> Iterable[ValidationError]:
    return validator.iter_errors(instance)


def answer_problems(command: str, message: Mapping[str, Any], request: Mapping[str, Any] | None = None, refusals_only: bool = False) -> list[str]:
    """Why a message the integration sent for `command` breaks the contract: a result, an event or
    an error, or with `refusals_only` an error the integration translated alone; none where it
    keeps it. An error without a translation answering `request`, where the contract takes it, is
    the integration's own, which always has one."""
    spec = CONTRACT["commands"][command]
    at = f"/commands/{escaped(command)}"
    if refusals_only and (message["type"] == "event" or message["success"] or "translation_key" not in message["error"]):
        return []
    if message["type"] == "event":
        event = message["event"]
        if event == {"ended": True}:
            return [] if spec["ends"] else [f"{command} sent ended, which it never does"]
        return problems(f"{at}/event", event)
    if message["success"]:
        return problems(f"{at}/result", message["result"])
    error = cast(dict[str, Any], message["error"])
    if "translation_key" not in error:
        found = problems("/$defs/core_error", error)
        if request is not None and error.get("code") not in UNTRANSLATED and not problems(f"{at}/request", request):
            found.append(f"{command} refused a request its contract takes with {error.get('code')} and no translation")
        return found
    found = problems("/$defs/error", error)
    if refusals_only and (error["code"], error["translation_key"]) in PENDING_ERRORS.get(command, frozenset()):
        return found
    if [error["code"], error["translation_key"]] not in spec["errors"]:
        found.append(f"{command} answered ({error['code']}, {error['translation_key']}), which its errors do not list")
    return found


def action_problems(service: str, response: Any) -> list[str]:
    """Why what the action `service` answered breaks the contract; none where it keeps it."""
    return problems(f"/actions/{escaped(service)}/result", response)


def raised_by_core(err: HomeAssistantError) -> bool:
    """Whether Home Assistant raised `err` by itself: its permission system, or one of its own
    translated errors, such as a device or a config entry not found."""
    return isinstance(err, Unauthorized) or err.translation_domain == "homeassistant"


def action_error_problems(service: str, translation_key: str | None) -> list[str]:
    """Why an error the integration raised in the action `service`, with the translation key of
    the integration's it has, or None, breaks the contract."""
    if translation_key is None:
        return [f"{service} raised an error without a translation of the integration's"]
    if translation_key in CONTRACT["actions"][service]["keys"] or translation_key in PENDING_KEYS.get(service, frozenset()):
        return []
    return [f"{service} raised {translation_key}, which its keys do not list"]


def event_data_problems(data: Mapping[str, Any]) -> list[str]:
    """Why the data an event entity fired with breaks the contract, but for the fields it does not
    send yet; none where it keeps it."""
    schema = copy.deepcopy(CONTRACT["entities"]["event"]["data"])
    for name in PENDING_EVENT_DATA:
        schema["properties"].pop(name)
        schema["required"].remove(name)
    validator = Draft202012Validator({**schema, "$defs": CONTRACT["$defs"]}, format_checker=FormatChecker())
    return [f"event data {'/'.join(map(str, error.absolute_path))}: {error.message}" for error in _errors(validator, data)]


def wire(message: bytes | str | Mapping[str, Any]) -> dict[str, Any]:
    """`message` as a client reads it: written by Home Assistant's own JSON encoder, which turns
    tuples, sets, days and instants into lists and text."""
    return cast(dict[str, Any], json_loads(json_bytes(message) if isinstance(message, Mapping) else message))


def stable(value: Any, ids: dict[str, str]) -> Any:
    """`value` with every id made anew at each run written as the same placeholder at every run,
    `<id:n>` by the order it first appears in, as `ids` holds them."""
    if isinstance(value, str):
        return ULID.sub(lambda found: ids.setdefault(found.group(), f"<id:{len(ids)}>"), value)
    if isinstance(value, list):
        return [stable(item, ids) for item in cast(list[Any], value)]
    if isinstance(value, dict):
        return {stable(name, ids): stable(item, ids) for name, item in cast(dict[str, Any], value).items()}
    return value


@dataclass
class Exchange:
    """A request to a command, without its id, and what the integration sent for it, in order."""

    command: str
    request: dict[str, Any]
    answers: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    pending: bool = False
    """Whether only its errors are held to the contract, as the command is pending."""


@dataclass
class Exchanges:
    """What the websocket commands held to the contract are asked and answer on every connection,
    with what breaks the contract."""

    asked: dict[tuple[int, int], Exchange] = field(default_factory=dict[tuple[int, int], Exchange])
    problems: list[str] = field(default_factory=list[str])

    def ask(self, connection: object, message: object) -> None:
        """Note a message a client sent on `connection`, where it is a command held to the contract,
        or one pending, whose errors alone are."""
        if isinstance(message, dict):
            sent = cast(dict[str, Any], message)
            command, iden = sent.get("type"), sent.get("id")
            if isinstance(command, str) and isinstance(iden, int):
                request = {name: value for name, value in sent.items() if name not in ("id", "type")}
                if held(command):
                    self.asked[id(connection), iden] = Exchange(command, request)
                elif (named := refusals_of(command)) is not None:
                    self.asked[id(connection), iden] = Exchange(named, request, pending=True)

    def answer(self, connection: object, message: bytes | str | dict[str, Any]) -> None:
        """Note a message the integration sent on `connection`, as the client reads it, and what in
        it breaks the contract."""
        sent = wire(message)
        exchange = self.asked.get((id(connection), sent.get("id", 0)))
        if exchange is None:
            return
        exchange.answers.append({name: value for name, value in sent.items() if name != "id"})
        self.problems += answer_problems(exchange.command, sent, exchange.request, exchange.pending)

    def transcript(self) -> dict[str, list[dict[str, Any]]]:
        """The exchanges by command, each request and what was sent for it, with the ids made anew
        at each run the same at every run."""
        ids: dict[str, str] = {}
        found: dict[str, list[dict[str, Any]]] = {}
        for exchange in self.asked.values():
            if exchange.pending:
                continue
            found.setdefault(exchange.command, []).append(stable({"request": exchange.request, "answers": exchange.answers}, ids))
        return found


@dataclass
class Transcripts:
    """The golden transcripts, one file per command, each holding its named cases."""

    directory: Path

    def path(self, command: str) -> Path:
        """The file of `command`'s transcripts."""
        return self.directory / f"{command.removeprefix(PREFIX).replace('/', '.')}.json"

    def differences(self, case: str, recorded: Mapping[str, list[dict[str, Any]]], record: bool) -> list[str]:
        """How what was `recorded` in the case `case` differs from the transcripts kept; with
        `record`, it is written in their place, and none differs."""
        found: list[str] = []
        for command, exchanges in sorted(recorded.items()):
            path = self.path(command)
            kept: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.exists() else {}
            if record:
                kept[case] = exchanges
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(dict(sorted(kept.items())), indent=2, ensure_ascii=False) + "\n", "utf-8")
            elif case not in kept:
                found.append(f"{path.name} has no case {case}: record it with {RECORD}=1")
            elif kept[case] != exchanges:
                found.append(f"{path.name}, case {case}, differs from what was recorded")
        return found


def incompatibilities(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """What `new` breaks of `old`, two contracts of the same api: every command, action, entity,
    attribute and event field kept, with no right taken where none was nor another; every request
    field, at every depth, kept with its types, its default and its values, taking null where it
    did, bound no tighter and not made required; every answer field, of the commands and the
    actions alike, kept with its type, its values and its nullability, and sent where it always
    was, the errors' own fields too; every error key kept with its code; closed enums kept exactly, open enums' values kept, and
    no limit tightened."""
    found: list[str] = []
    if new["api"] != old["api"]:
        return found
    for name, spec in old["commands"].items():
        if name not in new["commands"]:
            found.append(f"{name} is gone")
            continue
        now = new["commands"][name]
        found += _rights_broken(name, spec, now, "right_by_kind")
        found += _request_broken(name, spec["request"], now["request"], old, new)
        for part in ("result", "event"):
            found += _answer_broken(f"{name} {part}", spec[part], now[part], old, new)
        codes = {key: code for code, key in now["errors"]}
        for code, key in spec["errors"]:
            if key not in codes:
                found.append(f"{name} refuses with {key} no more")
            elif codes[key] != code:
                found.append(f"{name} refuses with {key} as {codes[key]} now")
    for name, spec in old["actions"].items():
        if name not in new["actions"]:
            found.append(f"action {name} is gone")
            continue
        now = new["actions"][name]
        found += _rights_broken(f"action {name}", spec, now, "right_by_field")
        if now["admin"] and not spec["admin"]:
            found.append(f"action {name} is for an administrator now")
        found += _request_broken(f"action {name}", spec["fields"], now["fields"], old, new)
        found += _answer_broken(f"action {name} result", spec["result"], now["result"], old, new)
        found += [f"action {name} raises {key} no more" for key in spec["keys"] if key not in now["keys"]]
    for name, spec in old["enums"].items():
        before = old["$defs"][name]["enum"]
        after = new["$defs"].get(name, {}).get("enum", [])
        if spec["closed"] and set(before) != set(after):
            found.append(f"the closed enum {name} changed")
        elif missing := [value for value in before if value not in after]:
            found.append(f"the enum {name} lost {missing}")
    for name, value in old["limits"].items():
        now = new["limits"].get(name)
        if now is None or (now > value if name.endswith("_min") else now < value):
            found.append(f"the limit {name} is tighter")
    entities = {entity["entity_id"]: entity["attributes"] for entity in new["entities"]["list"]}
    for entity in old["entities"]["list"]:
        if entity["entity_id"] not in entities:
            found.append(f"{entity['entity_id']} is gone")
        elif missing := [name for name in entity["attributes"] if name not in entities[entity["entity_id"]]]:
            found.append(f"{entity['entity_id']} lost {missing}")
    found += _answer_broken("event data", old["entities"]["event"]["data"], new["entities"]["event"]["data"], old, new)
    found += _answer_broken("error", old["$defs"]["error"], new["$defs"]["error"], old, new)
    found += _answer_broken("core error", old["$defs"]["core_error"], new["$defs"]["core_error"], old, new)
    return found


def _rights_broken(name: str, old: Mapping[str, Any], new: Mapping[str, Any], variants: str) -> list[str]:
    """How a command or an action asks a right it did not: a user it let in may be refused."""
    pairs = [("", old["right"], new["right"])]
    pairs += [(f" for {variant}", right, new.get(variants, {}).get(variant, new["right"])) for variant, right in old.get(variants, {}).items()]
    pairs += [(f" for {variant}", old["right"], right) for variant, right in new.get(variants, {}).items() if variant not in old.get(variants, {})]
    return [f"{name} takes the right {after}{where} now" for where, before, after in pairs if after is not None and after != before]


def _resolved(schema: Any, contract: Mapping[str, Any]) -> dict[str, Any]:
    node = cast(dict[str, Any], schema)
    while isinstance(reference := node.get("$ref"), str) and reference.startswith("#/"):
        target: Any = contract
        for part in reference.removeprefix("#/").split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        node = {**cast(dict[str, Any], target), **{k: v for k, v in node.items() if k != "$ref"}}
    return node


def _variants(schema: dict[str, Any]) -> list[Any]:
    return cast(list[Any], schema.get("anyOf", [schema]))


def _kinds(schema: dict[str, Any], contract: Mapping[str, Any]) -> set[Any]:
    return {_resolved(variant, contract).get("type") for variant in _variants(schema)}


def _nullable(schema: dict[str, Any], contract: Mapping[str, Any]) -> bool:
    return "null" in _kinds(schema, contract)


def _named_enum(schema: Any, contract: Mapping[str, Any]) -> bool:
    """Whether `schema` is one of the enums the contract names, which are held apart."""
    reference = cast(dict[str, Any], schema).get("$ref")
    return isinstance(reference, str) and reference.removeprefix("#/$defs/") in contract["enums"]


def _pairs(before: dict[str, Any], after: dict[str, Any], old: Mapping[str, Any], new: Mapping[str, Any]) -> list[tuple[Any, dict[str, Any], dict[str, Any]]]:
    """Each variant of `before` but null, as it is written and resolved, with the variant of `after`
    it is now resolved: the one in its place where that is of its type, else the first of its type."""
    nothing: dict[str, Any] = {}
    now = [_resolved(variant, new) for variant in _variants(after)]
    found: list[tuple[Any, dict[str, Any], dict[str, Any]]] = []
    for index, variant in enumerate(_variants(before)):
        node = _resolved(variant, old)
        if node.get("type") == "null":
            continue
        same = [candidate for candidate in now if candidate.get("type") == node.get("type")]
        placed = now[index] if index < len(now) and now[index].get("type") == node.get("type") else None
        found.append((variant, node, placed or (same[0] if same else nothing)))
    return found


LOWER_BOUNDS = ("minLength", "minItems", "minimum", "exclusiveMinimum")
UPPER_BOUNDS = ("maxLength", "maxItems", "maximum", "exclusiveMaximum")


def _request_broken(name: str, old: Any, new: Any, old_contract: Mapping[str, Any], new_contract: Mapping[str, Any]) -> list[str]:
    before, after = _resolved(old, old_contract), _resolved(new, new_contract)
    if _nullable(before, old_contract) and not _nullable(after, new_contract):
        return [f"{name} takes no null any more"]
    if _kinds(before, old_contract) - _kinds(after, new_contract):
        return [f"{name} changed its type"]
    found: list[str] = []
    if before.get("default") != after.get("default"):
        found.append(f"{name} changed its default")
    for variant, old_node, new_node in _pairs(before, after, old_contract, new_contract):
        for keyword in LOWER_BOUNDS:
            if keyword in new_node and (keyword not in old_node or new_node[keyword] > old_node[keyword]):
                found.append(f"{name} takes {keyword} {new_node[keyword]} now")
        for keyword in UPPER_BOUNDS:
            if keyword in new_node and (keyword not in old_node or new_node[keyword] < old_node[keyword]):
                found.append(f"{name} takes {keyword} {new_node[keyword]} now")
        for keyword in ("pattern", "format", "const"):
            if keyword in new_node and new_node.get(keyword) != old_node.get(keyword):
                found.append(f"{name} changed its {keyword}")
        if "enum" in new_node and not _named_enum(variant, old_contract):
            if "enum" not in old_node:
                found.append(f"{name} takes only {new_node['enum']} now")
            elif missing := [value for value in old_node["enum"] if value not in new_node["enum"]]:
                found.append(f"{name} takes no {missing} any more")
        properties = cast(dict[str, Any], new_node.get("properties", {}))
        for field, schema in cast(dict[str, Any], old_node.get("properties", {})).items():
            if field not in properties:
                found.append(f"{name} takes no {field} any more")
            else:
                found += _request_broken(f"{name}.{field}", schema, properties[field], old_contract, new_contract)
        found += [f"{name} requires {field} now" for field in new_node.get("required", []) if field not in old_node.get("required", [])]
        for part, suffix in (("items", "[]"), ("additionalProperties", "{}")):
            if isinstance(old_node.get(part), dict) and isinstance(new_node.get(part), dict):
                found += _request_broken(f"{name}{suffix}", old_node[part], new_node[part], old_contract, new_contract)
    return found


def _answer_broken(name: str, old: Any, new: Any, old_contract: Mapping[str, Any], new_contract: Mapping[str, Any]) -> list[str]:
    if old is None:
        return []
    if new is None:
        return [f"{name} is sent no more"]
    before, after = _resolved(old, old_contract), _resolved(new, new_contract)
    if _nullable(after, new_contract) and not _nullable(before, old_contract):
        return [f"{name} may be null now"]
    if _kinds(before, old_contract) != _kinds(after, new_contract):
        return [f"{name} changed its type"]
    found: list[str] = []
    for variant, old_node, new_node in _pairs(before, after, old_contract, new_contract):
        if "const" in old_node and new_node.get("const") != old_node["const"]:
            found.append(f"{name} changed its value")
        if "enum" in old_node and not _named_enum(variant, old_contract) and set(new_node.get("enum", [])) != set(old_node["enum"]):
            found.append(f"{name} changed its values")
        properties = cast(dict[str, Any], new_node.get("properties", {}))
        for field, schema in cast(dict[str, Any], old_node.get("properties", {})).items():
            if field not in properties:
                found.append(f"{name} sends no {field} any more")
            else:
                found += _answer_broken(f"{name}.{field}", schema, properties[field], old_contract, new_contract)
        found += [f"{name} may leave out {field} now" for field in old_node.get("required", []) if field not in new_node.get("required", [])]
        for part, suffix in (("items", "[]"), ("additionalProperties", "{}")):
            if isinstance(old_node.get(part), dict) and isinstance(new_node.get(part), dict):
                found += _answer_broken(f"{name}{suffix}", old_node[part], new_node[part], old_contract, new_contract)
    return found


def every_reference(node: Any) -> Iterable[str]:
    """Every `$ref` in `node`."""
    if isinstance(node, dict):
        for name, value in cast(dict[str, Any], node).items():
            if name == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from every_reference(value)
    elif isinstance(node, list):
        for item in cast(list[Any], node):
            yield from every_reference(item)


def copied() -> dict[str, Any]:
    """A copy of the contract to change."""
    return copy.deepcopy(CONTRACT)

