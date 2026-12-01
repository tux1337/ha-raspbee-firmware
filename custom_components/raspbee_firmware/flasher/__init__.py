"""Firmware flasher for the dresden elektronik RaspBee II.

This package does not import Home Assistant. It runs inside the integration and,
through ``tools/raspbee_flash.py``, on a plain Raspberry Pi OS.
"""

from .errors import (
    BootloaderNotFoundError,
    DeviceNotRespondingError,
    FlasherError,
    GcfError,
    UploadError,
    VerifyError,
    WrongDeviceError,
)
from .flasher import FlashResult, ProbeResult, RaspBee2Flasher
from .gcf import GcfContainer, check_raspbee2, version_from_filename
from .gpio import GpioUnavailableError, ResetLine
from .transport import SerialTransport, looks_like_header_uart
from .version import PLATFORM_R21, FirmwareVersion

__all__ = [
    "PLATFORM_R21",
    "BootloaderNotFoundError",
    "DeviceNotRespondingError",
    "FirmwareVersion",
    "FlashResult",
    "FlasherError",
    "GcfContainer",
    "GcfError",
    "GpioUnavailableError",
    "ProbeResult",
    "RaspBee2Flasher",
    "ResetLine",
    "SerialTransport",
    "UploadError",
    "VerifyError",
    "WrongDeviceError",
    "check_raspbee2",
    "looks_like_header_uart",
    "version_from_filename",
]
