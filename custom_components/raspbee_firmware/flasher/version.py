"""deCONZ firmware version numbers, e.g. 0x26780700."""

from __future__ import annotations

from dataclasses import dataclass
import re

# Byte 1 of the version names the hardware platform.
PLATFORM_AVR = 0x05  # ConBee I, RaspBee I
PLATFORM_R21 = 0x07  # ConBee II, RaspBee II (ATSAMR21)
PLATFORM_MG21 = 0x09  # ConBee III

_HEX_RE = re.compile(r"^(?:0x)?([0-9a-fA-F]{1,8})$")


@dataclass(frozen=True, order=True)
class FirmwareVersion:
    """A 32-bit deCONZ firmware version.

    Layout (little-endian u32): reserved, platform, minor, major. 0x26780700 is
    major 0x26, minor 0x78, platform 0x07 (R21).
    """

    value: int

    @classmethod
    def parse(cls, text: str) -> FirmwareVersion:
        """Parse ``0x26780700`` or ``26780700``."""
        match = _HEX_RE.match(text.strip())
        if match is None:
            raise ValueError(f"not a firmware version: {text!r}")
        return cls(int(match.group(1), 16))

    @property
    def platform(self) -> int:
        """Return the platform byte."""
        return (self.value >> 8) & 0xFF

    @property
    def minor(self) -> int:
        """Return the minor version byte."""
        return (self.value >> 16) & 0xFF

    @property
    def major(self) -> int:
        """Return the major version byte."""
        return (self.value >> 24) & 0xFF

    def __str__(self) -> str:
        """Return the version in the notation dresden elektronik uses."""
        return f"0x{self.value:08x}"
