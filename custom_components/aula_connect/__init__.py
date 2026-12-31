"""Aula integration for Home Assistant."""

from collections.abc import Callable
from typing import TypedDict

from homeassistant.const import Platform
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType
import logging

from aula_connect import set_time_zone
from aula_connect.client import AulaClient
from aula_connect.login import AulaLoginClient

from .aula_data import AulaConfigEntry, AulaRuntimeData
from .aula_data_coordinator import AulaDataCoordinator, AulaDataCoordinatorData
from .aula_calendar_coordinator import AulaCalendarCoordinator
from .child_day import held_on
from .devices import device_child, listed_device
from .entity import CHILD_KEYS, device_info, keyed_on_child, keyed_on_parent
from . import family_actions
from .event import has_events
from .family import FamilyMemory
from .notification_events import NotificationEvents, async_forget as async_forget_notifications
from .packing_store import PackingStore, async_forget as async_forget_packing, async_move_standard
from .unknown_values import forget_known_values, forget_unknown_values
from .unsettled import async_forget_own as async_forget_own_unsettled, async_set_up as async_set_up_unsettled, unsettled_of
from .file_links import Files
from .files import AulaFileView
from .pictures import AulaPictureView
from .presence_plans import PresencePlans
from .notifications import Kind
from .subscribed_coordinators import AulaAlbumsCoordinator, AulaContactsCoordinator, AulaPostsCoordinator
from .rights import shares
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRES_AT,
    CONF_MITID_USERNAME,
    CONF_ENTITY_PREFIX,
    CONF_OWNER_RIGHTS,
    CONF_PACKING,
    CONF_SHARED_RIGHTS,
    CONF_THINGS,
    DEFAULT_SHARED_RIGHTS,
    INSTITUTION_ZONE,
    NEW_OWNER_RIGHTS,
    NEW_RIGHTS,
    REPORTED_NEW,
    RETIRED_RIGHTS,
    DOMAIN,
    IMPORTANT,
    WAS_HOMEWORK,
    account_id,
    anomaly_issue_id,
    institution_today,
)
from .services import async_register_services
from .session import aula_session
from .websocket_api import async_register as async_register_websocket_api

_LOGGER = logging.getLogger(__name__)
PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CALENDAR,
    Platform.EVENT,
    Platform.IMAGE,
    Platform.TODO,
]
# Home Assistant's annotation of it leaves a type unknown to a strict check, a bare `dict`; it is
# taken by name, with the type it has.
_config_entry_only_config_schema: Callable[[str], Callable[[ConfigType], ConfigType]] = getattr(
    cv, "config_entry_only_config_schema"
)
CONFIG_SCHEMA = _config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's websocket commands and actions, read the changes sent to Aula not
    yet settled, and read Aula's local times in the institutions' time zone.

    The changes no login has a child of are listed no more; each time a device is disabled,
    enabled or removed, those whose every child left has a part found are settled."""
    # Aula sends some of the institution's local times as UTC; every institution in Aula is in Denmark.
    set_time_zone(INSTITUTION_ZONE)
    await async_set_up_unsettled(hass)
    # A change kept for a login removed meanwhile is listed only while another login has its child.
    unsettled_of(hass).async_keep(family_actions.still_held(hass))

    @callback
    def devices_changed(_: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        family_actions.settle_found(hass)

    hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, devices_changed, event_filter=_device_switched)
    async_register_websocket_api(hass)
    async_register_services(hass)
    hass.http.register_view(AulaPictureView(hass))
    hass.http.register_view(AulaFileView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AulaConfigEntry) -> bool:
    """Set up the entry's Aula client, its coordinators and its platforms.

    The entities of the entry's children and parents still keyed on their names are keyed on their
    Aula ids, once Aula has been read and before the platforms are set up. An entry of a minor
    version before 10 logs those that cannot be, and becomes minor version 10.

    Raises:
        ConfigEntryAuthFailed: The entry has no access token; logging in again is asked for.
    """
    if CONF_ACCESS_TOKEN not in entry.data or not entry.data[CONF_ACCESS_TOKEN]:
        raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="login_expired")
    forget_known_values(hass)

    access_token = entry.data[CONF_ACCESS_TOKEN]
    refresh_token = entry.data.get(CONF_REFRESH_TOKEN, "")
    expires_at = entry.data.get(CONF_TOKEN_EXPIRES_AT, 0)
    mitid_username = entry.data.get(CONF_MITID_USERNAME, "")

    session = aula_session(hass)
    login_client = AulaLoginClient(session, mitid_username=mitid_username)

    def token_update_callback(new_access: str, new_refresh: str, new_expires: float) -> None:
        """Keep the renewed tokens in the entry, so a restart does not need a new login."""
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_ACCESS_TOKEN: new_access,
                CONF_REFRESH_TOKEN: new_refresh,
                CONF_TOKEN_EXPIRES_AT: new_expires,
            },
        )

    client = AulaClient(
        session,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        mitid_username=mitid_username,
        login_client=login_client,
        token_update_callback=token_update_callback,
    )
    memory = FamilyMemory(hass, entry.entry_id)
    await memory.async_load()
    data_coordinator = AulaDataCoordinator(entry.title, hass, client, entry, memory)
    calendar_coordinator = AulaCalendarCoordinator(entry.title, hass, client, entry)

    await data_coordinator.async_config_entry_first_refresh()
    entry.async_on_unload(_follow_calendars(data_coordinator, calendar_coordinator))
    await calendar_coordinator.async_config_entry_first_refresh()
    entry.async_on_unload(data_coordinator.async_follow_days())

    @callback
    def note_held() -> None:
        today = institution_today()
        for child in data_coordinator.data.children:
            if held_on(calendar_coordinator.get_events(child.institution_profile), today):
                memory.note_held(child.id, today)

    note_held()
    entry.async_on_unload(calendar_coordinator.async_add_listener(note_held))

    posts = AulaPostsCoordinator(hass, entry, client, data_coordinator)
    albums = AulaAlbumsCoordinator(hass, entry, client, data_coordinator)
    files = Files()
    contacts = AulaContactsCoordinator(hass, entry, client, data_coordinator, files)
    entry.async_on_unload(posts.async_follow())
    entry.async_on_unload(albums.async_follow())
    notification_events = NotificationEvents(hass, entry.entry_id, data_coordinator)
    await notification_events.async_load()
    packing = PackingStore(hass, entry.entry_id)
    await packing.async_load()
    entry.async_on_unload(packing.async_follow())
    plans = PresencePlans(hass, entry, client, data_coordinator, calendar_coordinator, memory)
    entry.async_on_unload(plans.async_follow())
    await async_forget_own_unsettled(hass, entry.entry_id)
    entry.runtime_data = AulaRuntimeData(
        client,
        data_coordinator,
        calendar_coordinator,
        memory,
        notification_events,
        posts,
        albums,
        contacts,
        packing,
        plans,
        entry.entry_id,
        files=files,
    )
    # The children's devices are parts of the login's, which must be there first.
    dr.async_get(hass).async_get_or_create_from_info(config_entry_id=entry.entry_id, device_info=device_info(data_coordinator))

    @callback
    def device_switched(event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        """Read Aula again when one of the entry's devices is disabled or enabled, so that its child is left out or back at once."""
        device = dr.async_get(hass).async_get(event.data["device_id"])
        if device is not None and device.config_entry_id == entry.entry_id:
            entry.async_create_task(hass, data_coordinator.async_request_refresh())

    entry.async_on_unload(
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, device_switched, event_filter=_disabled_by_changed)
    )

    # Before the platforms add their entities, which would otherwise make new ones beside those keyed on names.
    left = _key_on_aula_ids(hass, entry, data_coordinator.data)
    if entry.minor_version < 10:
        if left:
            _LOGGER.warning(
                "Left the unique ids of %s as they were: Aula lists no child or parent of them, or another entity has the one keyed on its Aula id",
                ", ".join(left),
            )
        hass.config_entries.async_update_entry(entry, minor_version=10)
    _remove_unshared(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    @callback
    def follow(_: HomeAssistant) -> None:
        entry.async_on_unload(notification_events.async_follow())

    # Followed once Home Assistant has started, as automations listen only from then: what came
    # while it was down fires then.
    entry.async_on_unload(async_at_started(hass, follow))

    # No update listener: writing the renewed tokens to the entry would reload it each time.
    return True


def _follow_calendars(data: AulaDataCoordinator, calendar: AulaCalendarCoordinator) -> Callable[[], None]:
    """Follow the calendar of each child the data coordinator last read, whichever entities are
    enabled, until the callback returned is called."""
    followed = dict[int, Callable[[], None]]()

    @callback
    def follow() -> None:
        children = {child.id: child for child in data.data.children}
        for child_id in [child_id for child_id in followed if child_id not in children]:
            followed.pop(child_id)()
        for child_id, child in children.items():
            if child_id not in followed:
                followed[child_id] = calendar.async_follow_events([child.institution_profile])

    follow()
    stop_listening = data.async_add_listener(follow)

    @callback
    def stop() -> None:
        stop_listening()
        for unfollow in followed.values():
            unfollow()

    return stop


UNREAD_ENTITIES = {"unread_message", "unread_gallery", "unread_calendar", "unread_post", "unread_presence"}
"""The binary sensors that tell what is unread, which are the login's only where it shares that."""

GONE_EVENTS = ["new_message", "new_post", "new_photo", "new_event"]
"""The keys of event entities that are no longer made, which are removed where an entry has them."""


@callback
def _remove_unshared(hass: HomeAssistant, entry: AulaConfigEntry) -> None:
    """Remove the entry's entities of what it no longer shares, as they would never be told again,
    and those no longer made."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == Platform.BINARY_SENSOR and entity.translation_key in UNREAD_ENTITIES and not shares(entry, "unread"):
            registry.async_remove(entity.entity_id)
        if entity.domain == Platform.EVENT and entity.translation_key in set(Kind) and not has_events(entry, Kind(entity.translation_key)):
            registry.async_remove(entity.entity_id)
    for key in GONE_EVENTS:
        gone = registry.async_get_entity_id(Platform.EVENT, DOMAIN, f"{entry.data[CONF_ENTITY_PREFIX]}_{key}")
        if gone is not None:
            registry.async_remove(gone)


@callback
def _disabled_by_changed(data: dr.EventDeviceRegistryUpdatedData) -> bool:
    return data["action"] == "update" and "disabled_by" in data["changes"]


@callback
def _device_switched(data: dr.EventDeviceRegistryUpdatedData) -> bool:
    return data["action"] == "remove" or _disabled_by_changed(data)


async def async_remove_config_entry_device(hass: HomeAssistant, entry: AulaConfigEntry, device: dr.AnyDeviceEntry) -> bool:
    """Let a child's device be deleted once Aula no longer lists the child for the login.

    The login's own device, and a child's while Aula lists it, would come back; they are kept.
    """
    if entry.state is not ConfigEntryState.LOADED:
        return False
    coordinator = entry.runtime_data.data_coordinator
    return not listed_device(device, entry.entry_id, coordinator.data.listed_children)


async def async_unload_entry(hass: HomeAssistant, entry: AulaConfigEntry) -> bool:
    """Unload the entry's platforms, and write what it remembers of the family. Its runtime data is
    no longer loaded from the start, whether the platforms unload or not."""
    entry.runtime_data.loaded = False
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.memory.async_save()
        await entry.runtime_data.notification_events.async_save()
        await entry.runtime_data.packing.async_save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AulaConfigEntry) -> None:
    """Remove the entry's repair issues, and forget what it remembered of the family, the
    notifications it has seen, the changes to what is packed and those sent to Aula not yet settled
    through it, but those of a child another entry, loaded or not, has a device of; and those of
    children no entry left has. The last entry removed removes the list of them, and the issues of the
    values Aula sent that are not known."""
    for kind in REPORTED_NEW:
        ir.async_delete_issue(hass, DOMAIN, anomaly_issue_id(kind, entry.entry_id))
    await FamilyMemory(hass, entry.entry_id).async_remove()
    await async_forget_notifications(hass, entry.entry_id)
    await async_forget_packing(hass, entry.entry_id)
    unsettled = unsettled_of(hass)
    if all(other.entry_id == entry.entry_id for other in hass.config_entries.async_entries(DOMAIN)):
        forget_unknown_values(hass)
        await unsettled.async_remove()
        return
    unsettled.async_keep(family_actions.still_held(hass, entry.entry_id))
    await unsettled.async_save()


async def async_migrate_entry(hass: HomeAssistant, entry: AulaConfigEntry) -> bool:
    """Bring an entry from before up to date.

    It becomes unique per MitID account, keeping its entities' unique ids; then each child's list
    of homework becomes its list of what is important, its unique id and the word for it in its
    entity id renamed, where that entity id is free. A login from a release before its rights
    shares what is unread, besides what everyone may until the options say otherwise, so that it
    keeps those entities; the rights chosen in a test build are not taken over, but chosen again.
    The rights added since, each set chosen gets, but those that change Aula, which only the
    owner's set chosen gets; the rights retired, neither keeps. The standard of what to bring moves
    from the options to the entry's store of what is brought, before the changes it holds.

    Minor version 10 keys the entities of each child and parent on their Aula ids in place of
    their names, which takes the children and parents Aula lists: it is reached at setup, once
    Aula has been read, so an entry is brought to minor version 9 here.
    """
    if entry.version != 2:
        return False
    released = entry.minor_version < 3
    if entry.minor_version < 2:
        data = {**entry.data, CONF_ENTITY_PREFIX: entry.unique_id}
        unique_id = entry.unique_id
        username = entry.data.get(CONF_MITID_USERNAME, "")
        if username:
            candidate = account_id(username)
            taken = any(
                other.unique_id == candidate
                for other in hass.config_entries.async_entries(DOMAIN)
                if other.entry_id != entry.entry_id
            )
            if not taken:
                unique_id = candidate
        hass.config_entries.async_update_entry(entry, data=data, unique_id=unique_id, minor_version=2)
    if entry.minor_version < 3:
        _rename_homework_lists(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=3)
    if entry.minor_version < 5:
        options = dict(entry.options) if released else {}
        if released:
            options.setdefault(CONF_SHARED_RIGHTS, [*DEFAULT_SHARED_RIGHTS, "unread"])
        hass.config_entries.async_update_entry(entry, options=options, minor_version=5)
    if entry.minor_version < 6:
        options = dict(entry.options)
        for key in (CONF_OWNER_RIGHTS, CONF_SHARED_RIGHTS):
            if key in options:
                options[key] = [*options[key], *(right for right in NEW_RIGHTS if right not in options[key])]
        hass.config_entries.async_update_entry(entry, options=options, minor_version=6)
    for minor_version, added in NEW_OWNER_RIGHTS.items():
        if entry.minor_version < minor_version:
            options = dict(entry.options)
            if CONF_OWNER_RIGHTS in options:
                owner = options[CONF_OWNER_RIGHTS]
                options[CONF_OWNER_RIGHTS] = [*owner, *(right for right in added if right not in owner)]
            hass.config_entries.async_update_entry(entry, options=options, minor_version=minor_version)
    if entry.minor_version < 9:
        options = {key: value for key, value in entry.options.items() if key not in (CONF_THINGS, CONF_PACKING)}
        for key in (CONF_OWNER_RIGHTS, CONF_SHARED_RIGHTS):
            if key in options:
                options[key] = [right for right in options[key] if right not in RETIRED_RIGHTS]
        await async_move_standard(hass, entry.entry_id, entry.options.get(CONF_THINGS) or [], entry.options.get(CONF_PACKING) or [])
        hass.config_entries.async_update_entry(entry, options=options, minor_version=9)
    return True


@callback
def _key_on_aula_ids(hass: HomeAssistant, entry: AulaConfigEntry, data: AulaDataCoordinatorData) -> list[str]:
    """Key each entity of a child or of a parent at an institution of `entry` on its Aula id in
    place of the names it was keyed on, keeping its entity id and settings.

    An entity on a child's device of the entry is known by the device; any other by the names in
    `data`. An entity no entry holds is keyed anew too, as the entry takes it over by its unique
    id.

    Returns:
        The entity ids of the entry's entities with a child's key that cannot be keyed anew, which
        keep their own: their child or parent is not in `data`, or another entity has their new
        unique id.
    """
    prefix = entry.data[CONF_ENTITY_PREFIX]
    named = {
        f"{prefix}_{key}_{child.first_name}_{child.institution_profile.institution_name}": keyed_on_child(prefix, key, child.id)
        for child in data.listed_children
        for key in CHILD_KEYS
    } | {
        f"{prefix}_events_{profile.first_name}_{institution.institution_name}": keyed_on_parent(prefix, "events", institution.id)
        for profile in data.profiles
        for institution in profile.institution_profiles
    }
    # "presence_duration" begins with "presence", so the longest key the unique id begins with is its own.
    keys = sorted(CHILD_KEYS, key=len, reverse=True)
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    left = list[str]()
    for entity in list(registry.entities.values()):
        if entity.platform != DOMAIN or entity.config_entry_id not in (None, entry.entry_id):
            continue
        key = next((key for key in keys if entity.unique_id.startswith(f"{prefix}_{key}_")), None)
        device = devices.async_get(entity.device_id) if entity.device_id is not None else None
        child = device_child(device, entry.entry_id) if isinstance(device, dr.ChildDeviceEntry) else None
        if child is not None:
            new_unique_id = None if key is None else keyed_on_child(prefix, key, child)
        else:
            new_unique_id = named.get(entity.unique_id)
        if new_unique_id == entity.unique_id:
            continue
        if new_unique_id is not None and registry.async_get_entity_id(entity.domain, DOMAIN, new_unique_id) is None:
            registry.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)
        elif entity.config_entry_id == entry.entry_id and (
            child is not None or (key is not None and not entity.unique_id.removeprefix(f"{prefix}_{key}_").isdigit())
        ):
            left.append(entity.entity_id)
    return left


class _NewEntityId(TypedDict, total=False):
    """An entity's new entity id, given only where it changes."""

    new_entity_id: str


def _entity_id_if_free(entity_id: str, free: bool) -> _NewEntityId:
    """The entity id to rename an entity to; none where it is taken, so the entity keeps its own."""
    return {"new_entity_id": entity_id} if free else {}


def _rename_homework_lists(hass: HomeAssistant, entry: AulaConfigEntry) -> None:
    """Rename each child's list of homework of `entry` to its list of what is important.

    Its unique id takes the new key, and its entity id the new word where that id is free. An
    entity no entry holds is renamed too, as the entry takes it over by its unique id.
    """
    prefix = entry.data[CONF_ENTITY_PREFIX]
    old = f"{prefix}_homework_"
    registry = er.async_get(hass)
    for entity in list(registry.entities.values()):
        if (
            entity.platform != DOMAIN
            or entity.domain != Platform.TODO
            or entity.config_entry_id not in (None, entry.entry_id)
            or not entity.unique_id.startswith(old)
        ):
            continue
        domain, object_id = entity.entity_id.split(".", 1)
        entity_id = f"{domain}.{'_'.join(WAS_HOMEWORK.get(word, word) for word in object_id.split('_'))}"
        free = not registry.async_is_registered(entity_id) and hass.states.async_available(entity_id)
        registry.async_update_entity(
            entity.entity_id,
            new_unique_id=f"{prefix}_{IMPORTANT}_{entity.unique_id.removeprefix(old)}",
            **_entity_id_if_free(entity_id, free),
        )
