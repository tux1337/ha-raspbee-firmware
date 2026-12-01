"""Reading dresden elektronik's firmware directory and changelog."""

from __future__ import annotations

import hashlib

from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest

from custom_components.raspbee_firmware.catalog import (
    CatalogError,
    FirmwareRelease,
    async_download,
    async_fetch_latest,
    parse_current_stable,
    parse_index,
    parse_release_notes,
    pick_release,
)
from custom_components.raspbee_firmware.const import CHANGELOG_RAW_URL, FIRMWARE_URL
from custom_components.raspbee_firmware.flasher import FirmwareVersion

from .conftest import BETA_INDEX, CHANGELOG, INDEX

V2671 = FirmwareVersion(0x26710700)
V2672 = FirmwareVersion(0x26720700)
V2678 = FirmwareVersion(0x26780700)
V2801 = FirmwareVersion(0x28010700)


def test_parse_index_takes_raspbee2_files_only() -> None:
    """ConBee files and MD5 files are not offered."""
    assert parse_index(INDEX) == {
        V2672: "deCONZ_RaspBeeII_0x26720700.bin.GCF",
        V2678: "deCONZ_RaspBeeII_0x26780700.bin.GCF",
    }


def test_parse_current_stable() -> None:
    """The RaspBee II row of the table."""
    assert parse_current_stable(CHANGELOG) == V2678
    assert parse_current_stable("no table here") is None


def test_parse_release_notes() -> None:
    """The entry of one version, wrapped lines joined."""
    assert parse_release_notes(CHANGELOG, V2678) == (
        "**0x26780700 Beta 2022-05-15**\n- First change.\n- Second change that is wrapped onto a second line."
    )
    assert parse_release_notes(CHANGELOG, FirmwareVersion(0x26000700)) is None


def test_pick_release() -> None:
    """The changelog decides; betas only when newer and wanted."""
    stable = parse_index(INDEX)
    beta = {V2671: "b2671", V2801: "b2801"}
    assert pick_release(stable, beta, V2672, include_beta=False) == (V2672, stable[V2672], "stable")
    assert pick_release(stable, {}, None, include_beta=False) == (V2678, stable[V2678], "stable")
    assert pick_release(stable, beta, V2678, include_beta=True) == (V2801, "b2801", "beta")
    assert pick_release(stable, {V2671: "b2671"}, V2678, include_beta=True)[2] == "stable"
    assert pick_release({}, {}, V2678, include_beta=True) is None


async def test_fetch_latest(hass, catalog) -> None:
    """The stable release with its notes."""
    release = await async_fetch_latest(async_get_clientsession(hass), include_beta=True)
    assert release == FirmwareRelease(
        V2678,
        FIRMWARE_URL + "deCONZ_RaspBeeII_0x26780700.bin.GCF",
        "stable",
        parse_release_notes(CHANGELOG, V2678),
    )
    assert "0x26710700" in BETA_INDEX  # the beta directory only has an older RaspBee II file


async def test_fetch_latest_without_changelog(hass, aioclient_mock) -> None:
    """Without the changelog the newest file is offered, without notes."""
    aioclient_mock.get(FIRMWARE_URL, text=INDEX)
    aioclient_mock.get(CHANGELOG_RAW_URL, status=500)
    release = await async_fetch_latest(async_get_clientsession(hass), include_beta=False)
    assert release is not None
    assert release.version == V2678
    assert release.notes is None


async def test_fetch_latest_server_down(hass, aioclient_mock) -> None:
    """No directory, no release."""
    aioclient_mock.get(FIRMWARE_URL, status=503)
    with pytest.raises(CatalogError):
        await async_fetch_latest(async_get_clientsession(hass), include_beta=False)


@pytest.mark.parametrize(
    ("md5_text", "error"),
    [
        (None, None),
        ("00000000000000000000000000000000  file", "does not match"),
        ("not a sum", "no MD5"),
    ],
)
async def test_download_checks_md5(hass, aioclient_mock, md5_text: str | None, error: str | None) -> None:
    """The file must match the published MD5 sum."""
    data = b"firmware bytes"
    url = FIRMWARE_URL + "deCONZ_RaspBeeII_0x26780700.bin.GCF"
    if md5_text is None:
        md5_text = hashlib.md5(data).hexdigest() + "  deCONZ_RaspBeeII_0x26780700.bin.GCF\n"
    aioclient_mock.get(url, content=data)
    aioclient_mock.get(url + ".md5", text=md5_text)
    release = FirmwareRelease(V2678, url, "stable", None)
    if error is None:
        assert await async_download(async_get_clientsession(hass), release) == data
    else:
        with pytest.raises(CatalogError, match=error):
            await async_download(async_get_clientsession(hass), release)
