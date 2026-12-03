"""The form the family's standard of what to bring is edited in: its things and its packing rules."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from aula_connect.api.models.constants import AulaCalendarEventType
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import selector
from homeassistant.helpers.translation import async_get_translations
import probatio

from .aula_data import AulaConfigEntry
from .const import CONF_PACKING, CONF_THINGS, DOMAIN
from .packing import REACH_KINDS, Rule, Thing, subject_key

type Labels = Callable[[str], str]

# Home Assistant's selectors are registered through a decorator, which a strict check takes for
# an unknown type; this is the type it has.
_object_selector: Callable[[selector.ObjectSelectorConfig], object] = getattr(selector, "ObjectSelector")


def form_things(things: Sequence[Thing]) -> list[dict[str, Any]]:
    """The things as the form shows them, the children of their contents as the choices' values."""
    return [{**thing, "contents": [{**part, "children": [str(child) for child in part["children"]]} for part in thing["contents"]]} for thing in things]


def form_rules(rules: Sequence[Rule]) -> list[dict[str, Any]]:
    """The packing rules as the form shows them, their children as the choices' values."""
    return [{**rule, "children": [str(child) for child in rule["children"]]} for rule in rules]


def _stored_children(things: Iterable[Thing], rules: Iterable[Rule]) -> list[int]:
    found = [child for thing in things for part in thing["contents"] for child in part["children"]]
    found += [child for rule in rules for child in rule["children"]]
    return list(dict.fromkeys(found))


def _children(entry: AulaConfigEntry, things: list[Thing], rules: list[Rule]) -> list[dict[str, str]]:
    """The children to choose from: the login's, and those the standard names that it no longer
    lists, by their id."""
    named: dict[int, str] = {}
    if entry.state is ConfigEntryState.LOADED:
        named = {child.id: child.first_name for child in entry.runtime_data.data_coordinator.data.children}
    for child in _stored_children(things, rules):
        named.setdefault(child, str(child))
    return [{"value": str(child), "label": name} for child, name in named.items()]


def _subjects(entry: AulaConfigEntry, rules: list[Rule]) -> list[str]:
    """The subjects to choose from: the timetable's as read, and those the rules name, each once
    however it is written."""
    titles = list[str]()
    if entry.state is ConfigEntryState.LOADED:
        calendar = entry.runtime_data.calendar_coordinator
        for child in entry.runtime_data.data_coordinator.data.children:
            titles += [event.title for event in calendar.get_events(child.institution_profile) if event.type == AulaCalendarEventType.LESSON]
    titles += [rule["subject"] for rule in rules]
    subjects: dict[str, str] = {}
    for title in titles:
        subjects.setdefault(subject_key(title), title.strip())
    return sorted(subjects.values(), key=str.casefold)


async def async_labels(hass: HomeAssistant) -> Labels:
    """The labels of the form's fields and choices in Home Assistant's language, by their key
    under the integration's selectors."""
    translations = await async_get_translations(hass, hass.config.language, "selector", [DOMAIN])
    prefix = f"component.{DOMAIN}.selector."
    return lambda key: translations.get(prefix + key, key)


def packing_schema(entry: AulaConfigEntry, labels: Labels, things: list[Thing], rules: list[Rule], shown: Mapping[str, Any] | None = None) -> probatio.Schema:
    """The form of `things` and `rules`, with what the login and the standard name to choose from;
    `shown` the values filled in instead of the standard's."""
    children: dict[str, Any] = {
        "select": {"options": _children(entry, things, rules), "multiple": True, "mode": selector.SelectSelectorMode.DROPDOWN}
    }
    reach: dict[str, Any] = {
        "select": {
            "options": [{"value": kind, "label": labels(f"reach.options.{kind}")} for kind in REACH_KINDS],
            "mode": selector.SelectSelectorMode.DROPDOWN,
        }
    }
    names: dict[str, Any] = {
        "options": [thing["name"] for thing in things],
        "custom_value": True,
        "mode": selector.SelectSelectorMode.DROPDOWN,
    }

    def field(key: str, chosen: dict[str, Any], required: bool = False, default: str | None = None) -> selector.ObjectSelectorField:
        made = selector.ObjectSelectorField(selector=chosen, label=labels(f"{key}.name"))
        if required:
            made["required"] = True
        if default is not None:
            made["default"] = default
        return made

    parts = selector.ObjectSelectorConfig(
        fields={
            "thing": field("parts.fields.thing", {"select": names}, required=True),
            "for": field("parts.fields.for", reach, default="all"),
            "children": field("parts.fields.children", children),
        },
        multiple=True,
        label_field="thing",
        translation_key="parts",
    )
    thing_form = selector.ObjectSelectorConfig(
        fields={
            "name": field("things.fields.name", {"text": {}}, required=True),
            "icon": field("things.fields.icon", {"icon": {}}),
            "text": field("things.fields.text", {"text": {"multiline": True}}),
            "contents": field("things.fields.contents", {"object": parts}),
        },
        multiple=True,
        label_field="name",
        description_field="text",
        translation_key="things",
    )
    rule_form = selector.ObjectSelectorConfig(
        fields={
            "subject": field(
                "packing.fields.subject",
                {"select": {"options": _subjects(entry, rules), "custom_value": True, "mode": selector.SelectSelectorMode.DROPDOWN}},
                required=True,
            ),
            "items": field("packing.fields.items", {"select": {**names, "multiple": True}}, required=True),
            "for": field("packing.fields.for", reach, default="all"),
            "children": field("packing.fields.children", children),
        },
        multiple=True,
        label_field="subject",
        translation_key="packing",
    )
    shown_things = form_things(things) if shown is None else shown.get(CONF_THINGS, [])
    shown_rules = form_rules(rules) if shown is None else shown.get(CONF_PACKING, [])
    return probatio.Schema(
        {
            probatio.Optional(CONF_THINGS, description={"suggested_value": shown_things}): _object_selector(thing_form),
            probatio.Optional(CONF_PACKING, description={"suggested_value": shown_rules}): _object_selector(rule_form),
        }
    )
