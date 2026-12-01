"""Coordinator that checks dresden elektronik's server for RaspBee II firmware."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .catalog import CatalogError, FirmwareRelease, async_fetch_latest
from .const import CATALOG_INTERVAL, CONF_INCLUDE_BETA, DOMAIN

_LOGGER = logging.getLogger(__name__)


class FirmwareCatalogCoordinator(DataUpdateCoordinator[FirmwareRelease | None]):
    """Fetches the release to offer, twice a day."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Set up the coordinator."""
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=CATALOG_INTERVAL)

    async def _async_update_data(self) -> FirmwareRelease | None:
        try:
            return await async_fetch_latest(
                async_get_clientsession(self.hass),
                include_beta=self.config_entry.options.get(CONF_INCLUDE_BETA, False),
            )
        except CatalogError as err:
            raise UpdateFailed(str(err)) from err
