"""Which RaspBee II firmware dresden elektronik publishes, and downloading it.

Sources:

* the firmware directory (an Apache listing), which holds the files and their MD5 sums;
* the firmware changelog in the deconz-rest-plugin wiki, whose table "Current Stable
  Versions" names the release dresden elektronik recommends, and whose entries are
  shown as release notes.

The changelog decides which file counts as stable. Without it the newest file in the
main directory is used. Betas come from ``beta/`` and only when the option is on.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import logging
import re

import aiohttp

from .const import CHANGELOG_RAW_URL, FIRMWARE_BETA_URL, FIRMWARE_URL
from .flasher import FirmwareVersion

_LOGGER = logging.getLogger(__name__)

_FILE_RE = re.compile(r'href="(deCONZ_RaspBeeII_0x([0-9a-fA-F]{8})\.bin\.GCF)"')
_STABLE_ROW_RE = re.compile(r"^\|\s*RaspBee II\s*\|\s*(0x[0-9a-fA-F]{8})", re.MULTILINE)
_ENTRY_RE = re.compile(r"^\*\s+(0x[0-9a-fA-F]{8})\b")
_MD5_RE = re.compile(r"^\s*([0-9a-fA-F]{32})\b")

MAX_FIRMWARE_SIZE = 1024 * 1024
TIMEOUT = aiohttp.ClientTimeout(total=60)


class CatalogError(Exception):
    """Fetching or checking a release failed."""


@dataclass(frozen=True)
class FirmwareRelease:
    """A firmware file for the RaspBee II."""

    version: FirmwareVersion
    url: str
    channel: str  # "stable" or "beta"
    notes: str | None


def parse_index(html: str) -> dict[FirmwareVersion, str]:
    """Return the RaspBee II files of a directory listing, by version."""
    return {FirmwareVersion(int(version, 16)): name for name, version in _FILE_RE.findall(html)}


def parse_current_stable(changelog: str) -> FirmwareVersion | None:
    """Return the version in the changelog's row for the RaspBee II."""
    match = _STABLE_ROW_RE.search(changelog)
    return FirmwareVersion.parse(match.group(1)) if match else None


def parse_release_notes(changelog: str, version: FirmwareVersion) -> str | None:
    """Return the changelog entry for ``version`` (the first one, in the R21 section)."""
    lines = changelog.splitlines()
    collected: list[str] = []
    for line in lines:
        entry = _ENTRY_RE.match(line)
        if collected:
            if entry or line.startswith("#"):
                break
            if line.strip():
                collected.append(line.rstrip())
        elif entry and FirmwareVersion.parse(entry.group(1)) == version:
            collected.append(line.lstrip("* ").rstrip())
    if not collected:
        return None
    heading, *body = collected
    items: list[str] = []
    for line in body:
        text = line.strip()
        if text.startswith(("-", "*")) or not items:
            items.append(text.lstrip("-* ").strip())
        else:
            items[-1] += " " + text  # a wrapped line belongs to the item above
    return "\n".join([f"**{heading}**", *(f"- {item}" for item in items)])


def pick_release(
    stable_files: dict[FirmwareVersion, str],
    beta_files: dict[FirmwareVersion, str],
    current_stable: FirmwareVersion | None,
    include_beta: bool,
) -> tuple[FirmwareVersion, str, str] | None:
    """Return (version, file name, channel) of the release to offer."""
    choice: tuple[FirmwareVersion, str, str] | None = None
    if current_stable is not None and current_stable in stable_files:
        choice = (current_stable, stable_files[current_stable], "stable")
    elif stable_files:
        newest = max(stable_files)
        choice = (newest, stable_files[newest], "stable")
    if include_beta and beta_files:
        newest_beta = max(beta_files)
        if choice is None or newest_beta > choice[0]:
            choice = (newest_beta, beta_files[newest_beta], "beta")
    return choice


async def _get_text(session: aiohttp.ClientSession, url: str) -> str:
    async with session.get(url, timeout=TIMEOUT) as response:
        response.raise_for_status()
        return await response.text()


async def async_fetch_latest(session: aiohttp.ClientSession, *, include_beta: bool) -> FirmwareRelease | None:
    """Return the release to offer, or None if dresden elektronik publishes none."""
    try:
        stable_index = await _get_text(session, FIRMWARE_URL)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CatalogError(f"cannot read {FIRMWARE_URL}: {err}") from err

    beta_files: dict[FirmwareVersion, str] = {}
    if include_beta:
        try:
            beta_files = parse_index(await _get_text(session, FIRMWARE_BETA_URL))
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Cannot read %s: %s", FIRMWARE_BETA_URL, err)

    changelog = ""
    try:
        changelog = await _get_text(session, CHANGELOG_RAW_URL)
    except (aiohttp.ClientError, TimeoutError) as err:
        _LOGGER.warning("Cannot read the firmware changelog, using the newest file: %s", err)

    choice = pick_release(parse_index(stable_index), beta_files, parse_current_stable(changelog), include_beta)
    if choice is None:
        return None
    version, name, channel = choice
    base = FIRMWARE_BETA_URL if channel == "beta" else FIRMWARE_URL
    return FirmwareRelease(version, base + name, channel, parse_release_notes(changelog, version))


async def async_download(session: aiohttp.ClientSession, release: FirmwareRelease) -> bytes:
    """Download a release and check it against the MD5 sum published next to it."""
    data = bytearray()
    try:
        md5_text = await _get_text(session, release.url + ".md5")
        async with session.get(release.url, timeout=TIMEOUT) as response:
            response.raise_for_status()
            # read(n) returns what is buffered, not n bytes: read to the end, with a cap.
            async for chunk in response.content.iter_chunked(64 * 1024):
                data += chunk
                if len(data) > MAX_FIRMWARE_SIZE:
                    raise CatalogError(f"{release.url} is larger than {MAX_FIRMWARE_SIZE} bytes")
    except (aiohttp.ClientError, TimeoutError, asyncio.IncompleteReadError) as err:
        raise CatalogError(f"cannot download {release.url}: {err}") from err

    match = _MD5_RE.match(md5_text)
    if match is None:
        raise CatalogError(f"{release.url}.md5 holds no MD5 sum")
    if hashlib.md5(data, usedforsecurity=False).hexdigest() != match.group(1).lower():
        raise CatalogError(f"{release.url} does not match its MD5 sum")
    return bytes(data)
