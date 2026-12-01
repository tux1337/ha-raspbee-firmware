"""Errors raised by the flasher.

Each error says whether the adapter may have been left without a working
application firmware. ``needs_recovery`` False means nothing was written to the
adapter; True means the upload started and the adapter must be flashed again
before Zigbee works (the bootloader itself is never written and stays usable).
"""

from __future__ import annotations


class FlasherError(Exception):
    """Base class for flasher errors."""

    needs_recovery = False


class GcfError(FlasherError):
    """The firmware container is malformed or not meant for this adapter."""


class WrongDeviceError(FlasherError):
    """The adapter on the port is not a RaspBee II."""


class DeviceNotRespondingError(FlasherError):
    """Neither the application firmware nor the bootloader answered."""


class BootloaderNotFoundError(FlasherError):
    """The adapter did not enter its bootloader; the application keeps running."""


class UploadError(FlasherError):
    """The bootloader refused the image or the upload broke off."""

    def __init__(self, message: str, *, started: bool) -> None:
        """Store whether pages had already been written."""
        super().__init__(message)
        self.needs_recovery = started


class VerifyError(FlasherError):
    """The upload completed but the adapter does not run the expected firmware."""

    def __init__(self, message: str, *, app_running: bool) -> None:
        """Store whether some application firmware answers at all."""
        super().__init__(message)
        self.needs_recovery = not app_running
