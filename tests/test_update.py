"""The update entity and the install sequence (the flasher itself is replaced here)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms
import pytest

from custom_components.raspbee_firmware.const import DOMAIN
from custom_components.raspbee_firmware.flasher import FirmwareVersion, FlashResult, UploadError
from custom_components.raspbee_firmware.flasher.protocol import BootloaderId

from .conftest import IEEE
from .flasher.fake_device import make_container

NEW = FirmwareVersion(0x26780700)
OLD = FirmwareVersion(0x26720700)


async def _setup(hass: HomeAssistant, config_entry) -> str:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id("update", DOMAIN, f"{config_entry.entry_id}_firmware")
    assert entity_id is not None
    return entity_id


async def test_offers_newer_firmware(hass, config_entry, catalog, gateway) -> None:
    """0x26720700 installed, 0x26780700 offered."""
    entity_id = await _setup(hass, config_entry)
    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert state.attributes["installed_version"] == "0x26720700"
    assert state.attributes["latest_version"] == "0x26780700"
    assert state.attributes["release_url"].endswith("Firmware-Changelog")


async def test_device_is_connected_via_the_zha_coordinator(hass, zha_entry, config_entry, catalog, gateway) -> None:
    """Our device points to the coordinator device ZHA created."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=zha_entry.entry_id,
        connections={(dr.CONNECTION_ZIGBEE, IEEE)},
        identifiers={("zha", IEEE)},
        manufacturer="dresden elektronik",
        model="Raspbee II",
    )
    entity_id = await _setup(hass, config_entry)
    ours = dr.async_get(hass).async_get(er.async_get(hass).async_get(entity_id).device_id)
    assert ours.identifiers == {(DOMAIN, config_entry.entry_id)}
    assert ours.via_device_id == device.id


async def test_up_to_date(hass, config_entry, catalog, gateway) -> None:
    """Same version: no update."""
    gateway.application_controller.state.node_info.version = "0x26780700"
    entity_id = await _setup(hass, config_entry)
    assert hass.states.get(entity_id).state == STATE_OFF


async def test_unknown_while_zha_is_down(hass, config_entry, catalog, no_gateway) -> None:
    """Without ZHA the installed version is unknown."""
    entity_id = await _setup(hass, config_entry)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def _release_notes(hass: HomeAssistant, hass_ws_client, entity_id: str, language: str = "en") -> dict:
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "update/release_notes", "entity_id": entity_id, "language": language})
    result = await client.receive_json()
    assert result["success"]
    return result["result"]


async def test_release_notes_carry_the_development_notice(hass, hass_ws_client, config_entry, catalog, gateway) -> None:
    """Update offered: development notice and do-not-interrupt above the changelog entry."""
    entity_id = await _setup(hass, config_entry)
    result = await _release_notes(hass, hass_ws_client, entity_id)
    assert result["release_notes"].startswith("**0x26780700 Beta 2022-05-15**")
    assert result["release_notes"].endswith("Channel: stable")
    assert [m["severity"] for m in result["messages"]] == ["warning", "warning"]
    development, interrupt = (m["message"] for m in result["messages"])
    assert development.startswith("This integration is in development")
    assert interrupt.startswith("Do not restart, remove power from")


async def test_development_notice_in_german(hass, hass_ws_client, config_entry, catalog, gateway) -> None:
    """The notice comes from the integration's own translations."""
    entity_id = await _setup(hass, config_entry)
    result = await _release_notes(hass, hass_ws_client, entity_id, language="de")
    assert result["messages"][0]["message"].startswith("Diese Integration ist in Entwicklung")


async def test_no_release_notes_messages_without_update(hass, hass_ws_client, config_entry, catalog, gateway) -> None:
    """Nothing to install, so Home Assistant leaves the messages out."""
    gateway.application_controller.state.node_info.version = "0x26780700"
    entity_id = await _setup(hass, config_entry)
    assert (await _release_notes(hass, hass_ws_client, entity_id))["messages"] == []


@pytest.fixture
def install_env(hass, zha_entry):
    """ZHA loaded; download and flasher replaced; unload/setup recorded."""
    zha_entry.mock_state(hass, ConfigEntryState.LOADED)
    calls: list[str] = []

    async def unload(entry_id: str) -> bool:
        calls.append(f"unload {entry_id}")
        return True

    async def setup(entry_id: str) -> bool:
        calls.append(f"setup {entry_id}")
        return True

    def flash(self, path: str, container, expected) -> FlashResult:
        calls.append(f"flash {path} {expected}")
        return FlashResult(OLD, expected, BootloaderId(1, 2), used_reset_line=False)

    with (
        patch(
            "custom_components.raspbee_firmware.update.async_download",
            AsyncMock(return_value=make_container()),
        ),
        patch(
            "custom_components.raspbee_firmware.update.RaspBeeFirmwareUpdate._flash_blocking",
            autospec=True,
            side_effect=flash,
        ) as flash_mock,
    ):
        yield calls, unload, setup, flash_mock
    # The real ZHA is not installed in the tests; do not let teardown unload it.
    zha_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def _install(hass: HomeAssistant, entity_id: str, unload, setup) -> None:
    with (
        patch.object(hass.config_entries, "async_unload", side_effect=unload),
        patch.object(hass.config_entries, "async_setup", side_effect=setup),
    ):
        await hass.services.async_call("update", "install", {"entity_id": entity_id}, blocking=True)


async def test_install(hass, config_entry, catalog, gateway, install_env) -> None:
    """Backup, stop ZHA, flash, start ZHA, report the new version."""
    calls, unload, setup, _flash = install_env
    entity_id = await _setup(hass, config_entry)

    await _install(hass, entity_id, unload, setup)

    assert calls == ["unload zha_entry", "flash /dev/ttyAMA0 0x26780700", "setup zha_entry"]
    gateway.application_controller.backups.create_backup.assert_awaited_once()
    state = hass.states.get(entity_id)
    assert state.attributes["installed_version"] == "0x26780700"
    assert state.attributes["in_progress"] is False
    assert state.state == STATE_OFF


async def test_progress_while_flashing(hass, config_entry, catalog, gateway) -> None:
    """Progress from the worker reaches the state while flashing, and late values are dropped."""
    entity_id = await _setup(hass, config_entry)
    entity = async_get_platforms(hass, DOMAIN)[0].entities[entity_id]

    entity._flashing = True
    entity._attr_in_progress = True
    entity._set_progress(42)
    assert hass.states.get(entity_id).attributes["update_percentage"] == 42

    entity._flashing = False
    entity._attr_in_progress = False
    entity._set_progress(100)
    assert entity._attr_update_percentage == 42  # ignored: the flash is over


async def test_install_failure_restarts_zha(hass, config_entry, catalog, gateway, install_env) -> None:
    """A broken upload is reported with the recovery hint, and ZHA is started again."""
    calls, unload, setup, flash_mock = install_env
    entity_id = await _setup(hass, config_entry)
    flash_mock.side_effect = UploadError("the bootloader stopped asking for data", started=True)

    with pytest.raises(HomeAssistantError, match="no working firmware"):
        await _install(hass, entity_id, unload, setup)

    assert calls == ["unload zha_entry", "setup zha_entry"]
    assert hass.states.get(entity_id).attributes["in_progress"] is False


async def test_install_refused_when_zha_does_not_stop(hass, config_entry, catalog, gateway, install_env) -> None:
    """ZHA must release the port first."""
    calls, _unload, setup, flash_mock = install_env
    entity_id = await _setup(hass, config_entry)

    async def unload(entry_id: str) -> bool:
        return False

    with pytest.raises(HomeAssistantError, match="could not be stopped"):
        await _install(hass, entity_id, unload, setup)
    flash_mock.assert_not_called()
    assert calls == []


async def test_install_refused_when_zha_not_loaded(hass, zha_entry, config_entry, catalog, gateway) -> None:
    """Without a running ZHA the installed firmware is unknown: no install."""
    entity_id = await _setup(hass, config_entry)
    zha_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    with pytest.raises(HomeAssistantError, match="ZHA is not running"):
        await hass.services.async_call("update", "install", {"entity_id": entity_id}, blocking=True)


async def test_install_refused_for_wrong_model(hass, zha_entry, config_entry, catalog, gateway) -> None:
    """ZHA must report a RaspBee II."""
    zha_entry.mock_state(hass, ConfigEntryState.LOADED)
    entity_id = await _setup(hass, config_entry)
    gateway.application_controller.state.node_info.model = "Conbee II"
    with pytest.raises(HomeAssistantError, match="does not report a RaspBee II"):
        await hass.services.async_call("update", "install", {"entity_id": entity_id}, blocking=True)
    zha_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
