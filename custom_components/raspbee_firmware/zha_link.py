"""What this integration needs from ZHA and from Home Assistant's hardware helpers.

ZHA is not a hard dependency: everything here is imported lazily and fails soft,
so the integration loads (and its tests run) without the Zigbee libraries.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .flasher import FirmwareVersion, looks_like_header_uart

_LOGGER = logging.getLogger(__name__)

ZHA_DOMAIN = "zha"


@dataclass(frozen=True)
class CoordinatorInfo:
    """The adapter as ZHA's radio library reports it."""

    version: FirmwareVersion
    model: str
    ieee: str


def zha_device_path(entry: ConfigEntry) -> str | None:
    """Return the serial port of a ZHA config entry."""
    path = entry.data.get("device", {}).get("path")
    return path if isinstance(path, str) else None


def raspbee_zha_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return ZHA entries that drive a deCONZ adapter on a header UART (a RaspBee)."""
    return [
        entry
        for entry in hass.config_entries.async_entries(ZHA_DOMAIN)
        if entry.data.get("radio_type") == "deconz"
        and (path := zha_device_path(entry)) is not None
        and looks_like_header_uart(path)
    ]


def _zha_gateway(hass: HomeAssistant):
    from homeassistant.components.zha.helpers import get_zha_gateway  # noqa: PLC0415

    return get_zha_gateway(hass)


def get_coordinator_info(hass: HomeAssistant) -> CoordinatorInfo | None:
    """Return the running adapter's firmware as ZHA knows it, or None if ZHA is not running."""
    try:
        node_info = _zha_gateway(hass).application_controller.state.node_info
        version = FirmwareVersion.parse(str(node_info.version))
    except Exception as err:
        _LOGGER.debug("No coordinator information from ZHA: %s", err)
        return None
    return CoordinatorInfo(version, str(node_info.model or ""), str(node_info.ieee))


async def async_backup_network(hass: HomeAssistant) -> bool:
    """Ask zigpy for a fresh network backup (kept in zigbee.db next to the daily ones)."""
    try:
        await _zha_gateway(hass).application_controller.backups.create_backup(load_devices=True)
    except Exception as err:
        _LOGGER.warning("Could not create a Zigbee network backup before flashing: %s", err)
        return False
    _LOGGER.info("Created a Zigbee network backup before flashing")
    return True


@asynccontextmanager
async def firmware_update_in_progress(hass: HomeAssistant, device_path: str) -> AsyncIterator[None]:
    """Tell Home Assistant that the adapter's firmware is being written.

    While registered, ZHA refuses to start on this port (it raises
    ConfigEntryNotReady), so a retry cannot grab the port in the middle of a flash.
    Home Assistant's own ``async_firmware_flashing_context`` would also stop ZHA,
    but ZHA reports its hardware only for EZSP radios, so it is not used here.
    """
    try:
        from homeassistant.components.homeassistant_hardware.helpers import (  # noqa: PLC0415
            async_register_firmware_update_in_progress,
            async_unregister_firmware_update_in_progress,
        )
    except ImportError:
        yield
        return

    try:
        async_register_firmware_update_in_progress(hass, device_path, DOMAIN)
    except KeyError:
        # homeassistant_hardware is not set up (it always is when ZHA runs)
        yield
        return
    except ValueError as err:
        raise HomeAssistantError(f"Another firmware update is running for {device_path}: {err}") from err
    try:
        yield
    finally:
        async_unregister_firmware_update_in_progress(hass, device_path, DOMAIN)
