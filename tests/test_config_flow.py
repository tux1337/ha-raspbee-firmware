"""Config and options flow."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.raspbee_firmware.const import (
    CONF_DEVICE_PATH,
    CONF_IEEE,
    CONF_INCLUDE_BETA,
    CONF_ZHA_ENTRY_ID,
    DOMAIN,
)

from .conftest import IEEE, PATH


async def test_flow_creates_entry(hass, zha_entry, gateway) -> None:
    """A RaspBee II in ZHA: confirm and done, IEEE remembered."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"] == {"path": PATH}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ZHA_ENTRY_ID: zha_entry.entry_id, CONF_DEVICE_PATH: PATH, CONF_IEEE: IEEE}
    assert result["result"].unique_id == PATH


async def test_flow_without_running_zha(hass, zha_entry, no_gateway) -> None:
    """ZHA not running: the entry is created, the IEEE comes later."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_IEEE not in result["data"]


@pytest.mark.parametrize(
    "data",
    [
        None,
        {"device": {"path": "/dev/ttyACM0"}, "radio_type": "deconz"},  # ConBee II
        {"device": {"path": "/dev/ttyAMA0"}, "radio_type": "ezsp"},  # other radio on the header
    ],
)
async def test_flow_aborts_without_raspbee(hass, data) -> None:
    """Only a deCONZ adapter on a header UART counts."""
    if data is not None:
        MockConfigEntry(domain="zha", data=data).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_raspbee"


async def test_options_flow(hass, config_entry, catalog, gateway) -> None:
    """Betas can be switched on."""
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_INCLUDE_BETA: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert config_entry.options == {CONF_INCLUDE_BETA: True}
