"""Serial transport and clock, kept behind small interfaces so tests can replace them."""

from __future__ import annotations

import os
import time
from typing import Protocol

# Header UARTs: PL011 (ttyAMA), mini UART (ttyS), Odroid (ttyAML). USB adapters show
# up as ttyACM or ttyUSB and are a different product (ConBee).
_HEADER_UART_PREFIXES = ("ttyAMA", "ttyS", "ttyAML")


def looks_like_header_uart(path: str) -> bool:
    """Return True if ``path`` is a header UART (RaspBee), not a USB adapter (ConBee)."""
    name = os.path.basename(os.path.realpath(path))
    return name.startswith(_HEADER_UART_PREFIXES)


class Clock(Protocol):
    """Monotonic time and sleeping."""

    def monotonic(self) -> float:
        """Return seconds from an arbitrary start."""

    def sleep(self, seconds: float) -> None:
        """Block for ``seconds``."""


class SystemClock:
    """The real clock."""

    def monotonic(self) -> float:
        """Return time.monotonic()."""
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        """Call time.sleep()."""
        time.sleep(seconds)


class Transport(Protocol):
    """A byte stream to the adapter."""

    def open(self, baudrate: int) -> None:
        """Open the port at ``baudrate``, 8N1, no flow control."""

    def close(self) -> None:
        """Close the port."""

    def write(self, data: bytes) -> None:
        """Send bytes."""

    def read(self, timeout: float) -> bytes:
        """Return what arrives within ``timeout`` seconds (possibly nothing)."""


class SerialTransport:
    """pyserial on a local port such as /dev/ttyAMA0."""

    def __init__(self, path: str) -> None:
        """Remember the port path."""
        self.path = path
        self._port = None

    def open(self, baudrate: int) -> None:
        """Open the port exclusively, so nothing else can talk to the adapter meanwhile."""
        import serial  # noqa: PLC0415 - optional at import time, needed only for real hardware

        self._port = serial.Serial(
            self.path,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.1,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
            exclusive=True,
        )
        self._port.reset_input_buffer()

    def close(self) -> None:
        """Close the port."""
        if self._port is not None:
            self._port.close()
            self._port = None

    def write(self, data: bytes) -> None:
        """Send bytes and wait until they have left."""
        assert self._port is not None
        self._port.write(data)
        self._port.flush()

    def read(self, timeout: float) -> bytes:
        """Read what arrives within ``timeout``."""
        assert self._port is not None
        self._port.timeout = timeout
        data = self._port.read(1)
        if data and self._port.in_waiting:
            data += self._port.read(self._port.in_waiting)
        return data
