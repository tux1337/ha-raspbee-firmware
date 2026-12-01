"""Constants for RaspBee II Firmware."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "raspbee_firmware"

CONF_ZHA_ENTRY_ID = "zha_entry_id"
CONF_DEVICE_PATH = "device_path"
CONF_IEEE = "ieee"
CONF_INCLUDE_BETA = "include_beta"

FIRMWARE_URL = "https://deconz.dresden-elektronik.de/deconz-firmware/"
FIRMWARE_BETA_URL = FIRMWARE_URL + "beta/"
CHANGELOG_URL = "https://github.com/dresden-elektronik/deconz-rest-plugin/wiki/Firmware-Changelog"
CHANGELOG_RAW_URL = "https://raw.githubusercontent.com/wiki/dresden-elektronik/deconz-rest-plugin/Firmware-Changelog.md"

CATALOG_INTERVAL = timedelta(hours=12)
# Reading the installed version from ZHA is local and cheap.
INSTALLED_POLL_INTERVAL = timedelta(minutes=5)

DEVELOPMENT_NOTICE = (
    "**This integration is in development and has not been tested on hardware yet.** "
    "Installing may leave the RaspBee II without working firmware until it is flashed again."
)
