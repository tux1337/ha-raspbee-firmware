"""Fixtures for RaspBee II Firmware tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.raspbee_firmware.const import (
    CHANGELOG_RAW_URL,
    CONF_DEVICE_PATH,
    CONF_IEEE,
    CONF_ZHA_ENTRY_ID,
    DOMAIN,
    FIRMWARE_BETA_URL,
    FIRMWARE_URL,
)

IEEE = "00:21:2e:ff:ff:00:00:01"
PATH = "/dev/ttyAMA0"

# Same shape as dresden elektronik's changelog, own wording.
CHANGELOG = """\
This page documents firmware version history.

## Current Stable Versions

|Device      | Version
|------------| -----------------
|ConBee III  | 0x26550900
|ConBee II   | 0x26780700
|RaspBee II  | 0x26780700

## ConBee III (Silabs)

* 0x26550900 Stable
  - Something for the ConBee III.

## ConBee II and RaspBee II (R21)

* 0x28010700 Beta 2026-10-09
     - A beta for the ConBee II only.
* 0x26780700 Beta 2022-05-15
  - First change.
  - Second change that is
    wrapped onto a second line.
* 0x26720700 Stable 2021-08-20
  - An older change.
"""

INDEX = """\
<html><body><pre>
<a href="deCONZ_ConBeeII_0x26780700.bin.GCF">deCONZ_ConBeeII_0x26780700.bin.GCF</a> 15-May-2022
<a href="deCONZ_RaspBeeII_0x26720700.bin.GCF">deCONZ_RaspBeeII_0x26720700.bin.GCF</a> 19-Aug-2021
<a href="deCONZ_RaspBeeII_0x26720700.bin.GCF.md5">deCONZ_RaspBeeII_0x26720700.bin.GCF.md5</a>
<a href="deCONZ_RaspBeeII_0x26780700.bin.GCF">deCONZ_RaspBeeII_0x26780700.bin.GCF</a> 15-May-2022
<a href="deCONZ_RaspBeeII_0x26780700.bin.GCF.md5">deCONZ_RaspBeeII_0x26780700.bin.GCF.md5</a>
</pre></body></html>
"""

BETA_INDEX = """\
<a href="deCONZ_ConBeeII_0x28010700.bin.GCF">deCONZ_ConBeeII_0x28010700.bin.GCF</a>
<a href="deCONZ_RaspBeeII_0x26710700.bin.GCF">deCONZ_RaspBeeII_0x26710700.bin.GCF</a>
"""


def fake_gateway(version: str = "0x26720700", model: str = "Raspbee II") -> SimpleNamespace:
    """A stand-in for ZHA's gateway with the attributes this integration reads."""
    return SimpleNamespace(
        application_controller=SimpleNamespace(
            state=SimpleNamespace(node_info=SimpleNamespace(version=version, model=model, ieee=IEEE)),
            backups=SimpleNamespace(create_backup=AsyncMock()),
        )
    )


@pytest.fixture
def gateway():
    """Make ZHA look like it runs with a RaspBee II on 0x26720700."""
    gw = fake_gateway()
    with patch("custom_components.raspbee_firmware.zha_link._zha_gateway", return_value=gw):
        yield gw


@pytest.fixture
def no_gateway():
    """Make ZHA look like it does not run."""
    with patch("custom_components.raspbee_firmware.zha_link._zha_gateway", side_effect=ValueError("no gateway")):
        yield


@pytest.fixture
def zha_entry(hass) -> MockConfigEntry:
    """A ZHA entry with a RaspBee II."""
    entry = MockConfigEntry(
        domain="zha",
        entry_id="zha_entry",
        data={
            "device": {"path": PATH, "baudrate": 38400, "flow_control": "hardware"},
            "radio_type": "deconz",
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def config_entry(hass, zha_entry) -> MockConfigEntry:
    """Our entry, attached to the ZHA entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=PATH,
        data={CONF_ZHA_ENTRY_ID: zha_entry.entry_id, CONF_DEVICE_PATH: PATH, CONF_IEEE: IEEE},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def catalog(aioclient_mock):
    """dresden elektronik's server."""
    aioclient_mock.get(FIRMWARE_URL, text=INDEX)
    aioclient_mock.get(FIRMWARE_BETA_URL, text=BETA_INDEX)
    aioclient_mock.get(CHANGELOG_RAW_URL, text=CHANGELOG)
    return aioclient_mock
