"""RaspBee II Firmware: offers dresden elektronik's firmware for the RaspBee II that ZHA uses.

In development and not tested on hardware yet.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_IEEE
from .coordinator import FirmwareCatalogCoordinator
from .zha_link import get_coordinator_info

PLATFORMS = [Platform.UPDATE]

type RaspBeeFirmwareConfigEntry = ConfigEntry[FirmwareCatalogCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: RaspBeeFirmwareConfigEntry) -> bool:
    """Set up from a config entry."""
    coordinator = FirmwareCatalogCoordinator(hass, entry)
    # A missing server must not block the entity: it still shows the installed version.
    await coordinator.async_refresh()
    entry.runtime_data = coordinator

    if CONF_IEEE not in entry.data and (info := get_coordinator_info(hass)) is not None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_IEEE: info.ieee})

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: RaspBeeFirmwareConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RaspBeeFirmwareConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
