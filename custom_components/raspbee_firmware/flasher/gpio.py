"""The RaspBee II reset line (GPIO17) through the Linux GPIO character device.

Pure Python on the kernel's GPIO v2 uAPI (``linux/gpio.h``), so neither libgpiod
nor its Python bindings are needed. Home Assistant OS gives the Core container
access to the GPIO chips.

The line idles high; driving it low for 120 ms resets the module into its
bootloader (dresden elektronik, phoscon-rcp ``docs/hardware_samr21.md``).
"""

from __future__ import annotations

import ctypes
import fcntl
import glob
import logging
import os
import time
from typing import Self

_LOGGER = logging.getLogger(__name__)

RESET_LINE = 17
PULSE_SECONDS = 0.12

GPIO_MAX_NAME_SIZE = 32
GPIO_V2_LINES_MAX = 64
GPIO_V2_LINE_NUM_ATTRS_MAX = 10
GPIO_V2_LINE_FLAG_OUTPUT = 1 << 3
GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES = 2


class GpioUnavailableError(Exception):
    """The reset line cannot be used on this system."""


class GpiochipInfo(ctypes.Structure):
    """struct gpiochip_info."""

    _fields_ = (
        ("name", ctypes.c_char * GPIO_MAX_NAME_SIZE),
        ("label", ctypes.c_char * GPIO_MAX_NAME_SIZE),
        ("lines", ctypes.c_uint32),
    )


class GpioV2LineAttribute(ctypes.Structure):
    """struct gpio_v2_line_attribute; the union is represented by its u64 member."""

    _fields_ = (
        ("id", ctypes.c_uint32),
        ("padding", ctypes.c_uint32),
        ("value", ctypes.c_uint64),
    )


class GpioV2LineConfigAttribute(ctypes.Structure):
    """struct gpio_v2_line_config_attribute."""

    _fields_ = (
        ("attr", GpioV2LineAttribute),
        ("mask", ctypes.c_uint64),
    )


class GpioV2LineConfig(ctypes.Structure):
    """struct gpio_v2_line_config."""

    _fields_ = (
        ("flags", ctypes.c_uint64),
        ("num_attrs", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("attrs", GpioV2LineConfigAttribute * GPIO_V2_LINE_NUM_ATTRS_MAX),
    )


class GpioV2LineRequest(ctypes.Structure):
    """struct gpio_v2_line_request."""

    _fields_ = (
        ("offsets", ctypes.c_uint32 * GPIO_V2_LINES_MAX),
        ("consumer", ctypes.c_char * GPIO_MAX_NAME_SIZE),
        ("config", GpioV2LineConfig),
        ("num_lines", ctypes.c_uint32),
        ("event_buffer_size", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("fd", ctypes.c_int32),
    )


class GpioV2LineValues(ctypes.Structure):
    """struct gpio_v2_line_values."""

    _fields_ = (
        ("bits", ctypes.c_uint64),
        ("mask", ctypes.c_uint64),
    )


def _ioc(direction: int, number: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (0xB4 << 8) | number


_IOC_WRITE = 1
_IOC_READ = 2
GPIO_GET_CHIPINFO_IOCTL = _ioc(_IOC_READ, 0x01, ctypes.sizeof(GpiochipInfo))
GPIO_V2_GET_LINE_IOCTL = _ioc(_IOC_READ | _IOC_WRITE, 0x07, ctypes.sizeof(GpioV2LineRequest))
GPIO_V2_LINE_SET_VALUES_IOCTL = _ioc(_IOC_READ | _IOC_WRITE, 0x0F, ctypes.sizeof(GpioV2LineValues))


def chip_label(path: str) -> tuple[str, int]:
    """Return (label, number of lines) of a GPIO chip."""
    fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    try:
        info = GpiochipInfo()
        fcntl.ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, info)
        return info.label.decode(errors="replace"), info.lines
    finally:
        os.close(fd)


def find_header_chip() -> str:
    """Return the GPIO chip that drives the Raspberry Pi header.

    Raspberry Pi 5: ``pinctrl-rp1``. Raspberry Pi 1 to 4: ``pinctrl-bcm2835`` or
    ``pinctrl-bcm2711`` with 54 or 58 lines (the Pi 5 has small bcm2712 chips too,
    which are not the header).
    """
    candidates: list[tuple[int, str]] = []
    for path in sorted(glob.glob("/dev/gpiochip*")):
        try:
            label, lines = chip_label(path)
        except OSError as err:
            _LOGGER.debug("Cannot read %s: %s", path, err)
            continue
        if label == "pinctrl-rp1":
            candidates.append((0, path))
        elif label.startswith("pinctrl-bcm") and lines >= 54:
            candidates.append((1, path))
    if not candidates:
        raise GpioUnavailableError("no GPIO chip for the Raspberry Pi header found")
    return min(candidates)[1]


class ResetLine:
    """GPIO17 held as an output, high (released) until pulsed."""

    def __init__(self, line_fd: int) -> None:
        """Take over a requested line."""
        self._fd = line_fd

    @classmethod
    def open(cls, chip_path: str | None = None, line: int = RESET_LINE) -> Self:
        """Request the reset line as an output, driven high."""
        try:
            path = chip_path or find_header_chip()
            chip_fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except OSError as err:
            raise GpioUnavailableError(f"cannot open GPIO chip: {err}") from err
        try:
            request = GpioV2LineRequest()
            request.offsets[0] = line
            request.consumer = b"raspbee-firmware"
            request.num_lines = 1
            request.config.flags = GPIO_V2_LINE_FLAG_OUTPUT
            request.config.num_attrs = 1
            request.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES
            request.config.attrs[0].attr.value = 1
            request.config.attrs[0].mask = 1
            fcntl.ioctl(chip_fd, GPIO_V2_GET_LINE_IOCTL, request)
        except OSError as err:
            raise GpioUnavailableError(f"cannot request GPIO{line} on {path}: {err}") from err
        finally:
            os.close(chip_fd)
        _LOGGER.debug("Requested GPIO%s on %s", line, path)
        return cls(request.fd)

    def _set(self, high: bool) -> None:
        values = GpioV2LineValues(bits=1 if high else 0, mask=1)
        fcntl.ioctl(self._fd, GPIO_V2_LINE_SET_VALUES_IOCTL, values)

    def pulse(self, seconds: float = PULSE_SECONDS) -> None:
        """Hold the module in reset for ``seconds``, then release it."""
        self._set(False)
        try:
            time.sleep(seconds)
        finally:
            self._set(True)

    def close(self) -> None:
        """Release the line; it keeps its last (high) level."""
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def __enter__(self) -> Self:
        """Use as a context manager."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Release the line."""
        self.close()
