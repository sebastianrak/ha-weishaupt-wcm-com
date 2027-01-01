"""Weishaupt WCM-COM: lokale Anbindung über parameter.json."""

from __future__ import annotations

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr, service
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .api import WcmClient
from .const import (
    ATTR_CYCLES,
    ATTR_DAYS,
    CONF_CIRCUITS,
    CONF_GENERATORS,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SERVICE_SET_SCHEDULE,
)
from .coordinator import WcmConfigEntry, WcmCoordinator, bind_points
from .entity import hub_device_kwargs
from .schedule import DAYS
from .sensor import WcmScheduleSensor

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def _async_set_schedule(entity: Entity, call: ServiceCall) -> None:
    if not isinstance(entity, WcmScheduleSensor):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="not_a_schedule",
            translation_placeholders={"entity": entity.entity_id},
        )
    await entity.async_set_schedule(call.data[ATTR_DAYS], call.data[ATTR_CYCLES])


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Aktionen der Integration registrieren."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_SET_SCHEDULE,
        entity_domain=SENSOR_DOMAIN,
        schema={
            vol.Required(ATTR_DAYS): vol.All(cv.ensure_list, vol.Length(min=1), [vol.In(DAYS)]),
            vol.Required(ATTR_CYCLES): vol.All(cv.ensure_list, [cv.string]),
        },
        func=_async_set_schedule,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: WcmConfigEntry) -> bool:
    client = WcmClient(
        get_async_client(hass),
        entry.data[CONF_HOST],
        entry.data.get(CONF_USERNAME),
        entry.data.get(CONF_PASSWORD),
    )
    generator_software = dict(entry.data.get(CONF_GENERATORS, []))
    generators = list(generator_software)
    circuits = [busk for busk, _ in entry.data.get(CONF_CIRCUITS, [])]
    coordinator = WcmCoordinator(
        hass,
        entry,
        client,
        bind_points(generators, circuits, generator_software),
        entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
    )
    await coordinator.async_config_entry_first_refresh()
    if not coordinator.data:
        raise ConfigEntryNotReady("WCM-COM hat beim ersten Abruf keine Werte geliefert")

    # Das WCM-COM als übergeordnetes Gerät anlegen; Kessel und Heizkreis hängen daran.
    hub = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **hub_device_kwargs(coordinator)
    )
    coordinator.hub_device_id = hub.id

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: WcmConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WcmConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
