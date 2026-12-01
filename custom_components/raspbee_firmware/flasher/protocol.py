"""Payloads for the deCONZ serial protocol and the RaspBee II V3 bootloader.

Byte layouts follow GCFFlasher 4.12.6 (``gcf.c``), which is the reference
implementation by dresden elektronik. Payloads are framed with ``frames.encode``.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .version import FirmwareVersion

# Application firmware (deCONZ serial protocol)
CMD_FIRMWARE_VERSION = 0x0D
CMD_WRITE_PARAMETER = 0x0B
PARAM_WATCHDOG_TIMEOUT = 0x26
STATUS_SUCCESS = 0x00

# V3 bootloader (RaspBee II, Hive)
BTL_MAGIC = 0x81
BTL_ID_REQUEST = 0x02
BTL_ID_RESPONSE = 0x82
BTL_FW_UPDATE_REQUEST = 0x03
BTL_FW_UPDATE_RESPONSE = 0x83
BTL_FW_DATA_REQUEST = 0x04
BTL_FW_DATA_RESPONSE = 0x84

# GCFFlasher refuses data requests longer than its 512-byte buffer minus 32.
MAX_DATA_LENGTH = 480

DATA_STATUS_OK = 0
DATA_STATUS_OUT_OF_RANGE = 1
DATA_STATUS_TOO_LONG = 2
DATA_STATUS_EMPTY = 3


def version_query(seq: int) -> bytes:
    """Ask the application firmware for its version."""
    return bytes((CMD_FIRMWARE_VERSION, seq & 0xFF, 0x00, 0x09, 0x00, 0x00, 0x00, 0x00, 0x00))


def parse_version_response(payload: bytes) -> FirmwareVersion | None:
    """Return the version from a version response, or None for other frames."""
    if len(payload) < 9 or payload[0] != CMD_FIRMWARE_VERSION or payload[2] != STATUS_SUCCESS:
        return None
    return FirmwareVersion(int.from_bytes(payload[5:9], "little"))


def watchdog_reset(seq: int, seconds: int = 2) -> bytes:
    """Set the watchdog to expire in ``seconds``: the adapter resets into its bootloader."""
    return bytes(
        (
            CMD_WRITE_PARAMETER,
            seq & 0xFF,
            0x00,
            0x0C,
            0x00,  # frame length 12
            0x05,
            0x00,  # parameter buffer length 5
            PARAM_WATCHDOG_TIMEOUT,
        )
    ) + struct.pack("<I", seconds)


def is_watchdog_confirmation(payload: bytes) -> bool:
    """Return True for the firmware's answer to ``watchdog_reset``."""
    return len(payload) >= 8 and payload[0] == CMD_WRITE_PARAMETER and payload[7] == PARAM_WATCHDOG_TIMEOUT


@dataclass(frozen=True)
class BootloaderId:
    """The bootloader's answer to an ID request."""

    bootloader_version: int
    app_crc: int


def btl_id_request() -> bytes:
    """Ask the bootloader to identify itself; this also holds it in the bootloader."""
    return bytes((BTL_MAGIC, BTL_ID_REQUEST))


def parse_btl_id(payload: bytes) -> BootloaderId | None:
    """Return the bootloader ID from an ID response, or None for other frames."""
    if len(payload) < 10 or payload[0] != BTL_MAGIC or payload[1] != BTL_ID_RESPONSE:
        return None
    version, app_crc = struct.unpack_from("<II", payload, 2)
    return BootloaderId(version, app_crc)


def btl_update_request(size: int, target_address: int, file_type: int, crc32: int = 0) -> bytes:
    """Announce an image to the bootloader."""
    return bytes((BTL_MAGIC, BTL_FW_UPDATE_REQUEST)) + struct.pack("<IIBI", size, target_address, file_type, crc32)


def parse_btl_update_response(payload: bytes) -> int | None:
    """Return the status of an update response (0 = accepted), or None for other frames."""
    if len(payload) < 3 or payload[0] != BTL_MAGIC or payload[1] != BTL_FW_UPDATE_RESPONSE:
        return None
    return payload[2]


def parse_btl_data_request(payload: bytes) -> tuple[int, int] | None:
    """Return (offset, length) of a data request, or None for other frames."""
    if len(payload) != 8 or payload[0] != BTL_MAGIC or payload[1] != BTL_FW_DATA_REQUEST:
        return None
    offset, length = struct.unpack_from("<IH", payload, 2)
    return offset, length


def btl_data_response(status: int, offset: int, length: int, data: bytes = b"") -> bytes:
    """Answer a data request with a slice of the image.

    On an error status GCFFlasher echoes offset and length and sends no data.
    """
    return bytes((BTL_MAGIC, BTL_FW_DATA_RESPONSE, status)) + struct.pack("<IH", offset, length) + data
