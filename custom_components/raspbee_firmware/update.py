"""Update entity for the RaspBee II firmware."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any

from homeassistant.components.update import (
    RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT,
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
    UpdateReleaseNotesMessage,
    UpdateReleaseNotesMessageSeverity,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import CONNECTION_ZIGBEE, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .catalog import CatalogError, async_download
from .const import (
    CHANGELOG_URL,
    CONF_DEVICE_PATH,
    CONF_IEEE,
    CONF_ZHA_ENTRY_ID,
    DOMAIN,
    INSTALLED_POLL_INTERVAL,
)
from .coordinator import FirmwareCatalogCoordinator
from .flasher import (
    PLATFORM_R21,
    FirmwareVersion,
    FlasherError,
    FlashResult,
    GcfContainer,
    RaspBee2Flasher,
    ResetLine,
    SerialTransport,
    check_raspbee2,
    looks_like_header_uart,
)
from .zha_link import (
    async_backup_network,
    firmware_update_in_progress,
    get_coordinator_info,
    zha_device_path,
)

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

RELEASE_NOTES_MESSAGE_DEVELOPMENT = UpdateReleaseNotesMessage(
    translation_domain=DOMAIN,
    translation_key="development",
    severity=UpdateReleaseNotesMessageSeverity.WARNING,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[FirmwareCatalogCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the update entity."""
    async_add_entities([RaspBeeFirmwareUpdate(entry.runtime_data, entry, _device_info(hass, entry))])


def _device_info(hass: HomeAssistant, entry: ConfigEntry) -> DeviceInfo:
    """Our own device, shown as connected via the coordinator device ZHA created.

    Since Home Assistant 2026.11 a device belongs to a single config entry, so the
    entity cannot live on ZHA's device itself, and the lookup names ZHA's entry.
    """
    via_device_id = None
    if ieee := entry.data.get(CONF_IEEE):
        zha_device = dr.async_get(hass).async_get_device_by_connection(
            (CONNECTION_ZIGBEE, ieee), entry.data[CONF_ZHA_ENTRY_ID]
        )
        if zha_device is not None:
            via_device_id = zha_device.id
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="RaspBee II",
        manufacturer="dresden elektronik",
        model="RaspBee II",
        via_device_id=via_device_id,
    )


class RaspBeeFirmwareUpdate(CoordinatorEntity[FirmwareCatalogCoordinator], UpdateEntity):
    """The application firmware of the RaspBee II that ZHA uses."""

    _attr_has_entity_name = True
    _attr_translation_key = "firmware"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_category = EntityCategory.CONFIG
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS | UpdateEntityFeature.RELEASE_NOTES
    )
    # Shown above the release notes while an update is offered.
    _attr_release_notes_messages = (RELEASE_NOTES_MESSAGE_DEVELOPMENT, RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT)
    _attr_release_url = CHANGELOG_URL
    _attr_title = "RaspBee II firmware"

    def __init__(self, coordinator: FirmwareCatalogCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        """Set up the entity."""
        super().__init__(coordinator)
        self._entry = entry
        self._installed: FirmwareVersion | None = None
        self._flashing = False
        self._attr_unique_id = f"{entry.entry_id}_firmware"
        self._attr_device_info = device_info

    # -- state ----------------------------------------------------------------------

    @property
    def available(self) -> bool:
        """Stay available while the installed version is known, even if the server is not."""
        return self._installed is not None or super().available

    @property
    def installed_version(self) -> str | None:
        """Return the firmware ZHA reports."""
        return str(self._installed) if self._installed else None

    @property
    def latest_version(self) -> str | None:
        """Return the release dresden elektronik offers."""
        release = self.coordinator.data
        if release is None:
            return self.installed_version
        return str(release.version)

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Compare deCONZ versions as numbers, and only within the same platform."""
        try:
            latest = FirmwareVersion.parse(latest_version)
            installed = FirmwareVersion.parse(installed_version)
        except ValueError:
            return False
        return latest.platform == installed.platform and latest > installed

    async def async_release_notes(self) -> str | None:
        """Return the changelog entry; the development notice is a release notes message."""
        release = self.coordinator.data
        notes = release.notes if release and release.notes else "No changelog entry found for this version."
        channel = f"\n\nChannel: {release.channel}" if release else ""
        return f"{notes}{channel}"

    async def async_added_to_hass(self) -> None:
        """Read the installed version now and then every few minutes."""
        await super().async_added_to_hass()
        self._refresh_installed()
        self.async_on_remove(async_track_time_interval(self.hass, self._async_poll_installed, INSTALLED_POLL_INTERVAL))

    @callback
    def _refresh_installed(self) -> bool:
        """Take the version from ZHA; return True if it changed."""
        if self._flashing:
            return False
        info = get_coordinator_info(self.hass)
        if info is None or info.version.platform != PLATFORM_R21 or info.version == self._installed:
            return False
        self._installed = info.version
        return True

    @callback
    def _async_poll_installed(self, _now: datetime) -> None:
        if self._refresh_installed():
            self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._refresh_installed()
        super()._handle_coordinator_update()

    # -- install --------------------------------------------------------------------

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        """Download, check and flash the offered release."""
        release = self.coordinator.data
        if release is None:
            raise HomeAssistantError("No firmware release is known; dresden elektronik's server was not reachable")
        if version is not None and version != str(release.version):
            raise HomeAssistantError(f"Only the offered release {release.version} can be installed")
        if self._flashing:
            raise HomeAssistantError("A firmware update is already running")

        path: str = self._entry.data[CONF_DEVICE_PATH]
        zha_entry = self._check_preconditions(path)

        self._flashing = True
        self._attr_in_progress = True
        self._attr_update_percentage = None
        self.async_write_ha_state()
        try:
            data = await async_download(async_get_clientsession(self.hass), release)
            container = GcfContainer.parse(data)
            check_raspbee2(container)
            await async_backup_network(self.hass)
            result = await self._async_flash(zha_entry, path, container, release.version)
        except CatalogError as err:
            raise HomeAssistantError(f"Download failed, nothing was flashed: {err}") from err
        except FlasherError as err:
            message = str(err)
            if err.needs_recovery:
                message += (
                    ". The RaspBee II has no working firmware now. Install again; the bootloader is not "
                    "affected. See the README for flashing from the command line."
                )
            raise HomeAssistantError(message) from err
        finally:
            self._flashing = False
            self._attr_in_progress = False
            self._attr_update_percentage = None
            self.async_write_ha_state()

        _LOGGER.info("RaspBee II firmware %s -> %s", result.previous_version, result.new_version)
        self._installed = result.new_version
        self.async_write_ha_state()

    def _check_preconditions(self, path: str) -> ConfigEntry:
        zha_entry = self.hass.config_entries.async_get_entry(self._entry.data[CONF_ZHA_ENTRY_ID])
        if zha_entry is None:
            raise HomeAssistantError("The ZHA entry this integration was set up for no longer exists")
        if zha_entry.data.get("radio_type") != "deconz" or zha_device_path(zha_entry) != path:
            raise HomeAssistantError(f"ZHA no longer uses a deCONZ adapter on {path}")
        if not looks_like_header_uart(path):
            raise HomeAssistantError(f"{path} is not a header UART; only the RaspBee II is supported")
        if zha_entry.state is not ConfigEntryState.LOADED:
            raise HomeAssistantError("ZHA is not running, so the installed firmware is unknown")
        info = get_coordinator_info(self.hass)
        if info is None or info.version.platform != PLATFORM_R21 or "raspbee" not in info.model.lower():
            raise HomeAssistantError("ZHA does not report a RaspBee II on this port")
        return zha_entry

    async def _async_flash(
        self, zha_entry: ConfigEntry, path: str, container: GcfContainer, expected: FirmwareVersion
    ) -> FlashResult:
        """Stop ZHA, flash in a worker thread, start ZHA again."""
        stopped = False
        try:
            async with firmware_update_in_progress(self.hass, path):
                if not await self.hass.config_entries.async_unload(zha_entry.entry_id):
                    raise HomeAssistantError("ZHA could not be stopped; nothing was flashed")
                stopped = True
                return await self.hass.async_add_executor_job(self._flash_blocking, path, container, expected)
        finally:
            if stopped:
                await self.hass.config_entries.async_setup(zha_entry.entry_id)

    def _flash_blocking(self, path: str, container: GcfContainer, expected: FirmwareVersion) -> FlashResult:
        flasher = RaspBee2Flasher(SerialTransport(path), reset_line_factory=ResetLine.open)
        return flasher.flash(container, expected_version=expected, progress=self._progress_from_worker)

    def _progress_from_worker(self, done: int, total: int) -> None:
        percent = done * 100 // total if total else 0
        self.hass.loop.call_soon_threadsafe(self._set_progress, percent)

    @callback
    def _set_progress(self, percent: int) -> None:
        if self._flashing and percent != self._attr_update_percentage:
            self._attr_update_percentage = percent
            self.async_write_ha_state()
