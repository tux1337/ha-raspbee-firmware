"""GCF firmware containers and the checks that must pass before anything is flashed.

GCF header, 14 bytes, little-endian::

    u32 magic 0xCAFEFEED
    u8  file type      (31..39 for a RaspBee II, 1..10 for a ConBee II)
    u32 target address (0x5000 for both: the application starts behind the bootloader)
    u32 payload size
    u8  CRC-8 (Dallas) of the plain image

The payload of a RaspBee II container is encrypted for its bootloader, which
checks the image itself before it starts it. The checks here are the ones that
can be made from the container alone, the same as dresden elektronik's
``gcf_check.py --released`` for board ``rb2``: a container aimed at the wrong
address or the wrong board never reaches the adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import struct

from .errors import GcfError
from .version import FirmwareVersion

GCF_MAGIC = 0xCAFEFEED
HEADER = struct.Struct("<IBIIB")
HEADER_SIZE = HEADER.size  # 14

RASPBEE2_FILE_TYPES = range(31, 40)
CONBEE2_FILE_TYPES = range(1, 11)
APP_ORIGIN = 0x5000
# The deCONZ NVRAM (network settings, MAC address) starts here and must survive.
NVRAM_BASE = 0x3EF00

FILENAME_RE = re.compile(r"deCONZ_RaspBeeII_0x([0-9a-fA-F]{8})\.bin\.GCF")


@dataclass(frozen=True)
class GcfContainer:
    """A parsed GCF container."""

    file_type: int
    target_address: int
    size: int
    crc8: int
    payload: bytes

    @classmethod
    def parse(cls, data: bytes) -> GcfContainer:
        """Parse a container, checking only its own consistency."""
        if len(data) < HEADER_SIZE:
            raise GcfError("file is shorter than a GCF header")
        magic, file_type, target, size, crc8 = HEADER.unpack_from(data)
        if magic != GCF_MAGIC:
            raise GcfError(f"bad magic 0x{magic:08X}, not a GCF file")
        payload = data[HEADER_SIZE:]
        if size != len(payload):
            raise GcfError(f"size field {size} does not match the payload of {len(payload)} bytes")
        return cls(file_type, target, size, crc8, payload)


def check_raspbee2(container: GcfContainer) -> None:
    """Raise GcfError unless the container is a RaspBee II application image."""
    if container.file_type in CONBEE2_FILE_TYPES:
        raise GcfError(f"file type {container.file_type} is a ConBee II image, not a RaspBee II image")
    if container.file_type not in RASPBEE2_FILE_TYPES:
        raise GcfError(f"file type {container.file_type} is not a RaspBee II image (31..39)")
    if container.target_address != APP_ORIGIN:
        raise GcfError(
            f"target address 0x{container.target_address:X} is not 0x{APP_ORIGIN:X}; "
            "the image would overwrite the bootloader"
        )
    if container.size == 0:
        raise GcfError("the image is empty")
    end = container.target_address + container.size
    if end >= NVRAM_BASE:
        raise GcfError(f"the image ends at 0x{end:X} and would overwrite the NVRAM at 0x{NVRAM_BASE:X}")


def version_from_filename(name: str) -> FirmwareVersion | None:
    """Return the version in a dresden elektronik RaspBee II file name."""
    match = FILENAME_RE.search(name)
    if match is None:
        return None
    return FirmwareVersion(int(match.group(1), 16))
