"""Flash a RaspBee II over the Raspberry Pi header UART.

The sequence follows GCFFlasher 4.12.6 and dresden elektronik's ``rb2_flash.py``
wrapper (phoscon-rcp), with two differences that matter on a RaspBee II:

* GCFFlasher's own GPIO pulse does not open the bootloader's window on this
  module, so the reset line is driven here, and only while no page is in flight.
* After the last page the RaspBee II bootloader starts the application without
  the ID packet GCFFlasher waits for. Success is therefore judged by asking the
  application for its version afterwards, which is the stronger check anyway.

Nothing outside the application region is ever written: the container is
checked before the port is opened (``gcf.check_raspbee2``), and the bootloader
places the image at the address in the header, which must be 0x5000.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Protocol, TypeVar

from . import frames, protocol
from .errors import (
    BootloaderNotFoundError,
    DeviceNotRespondingError,
    UploadError,
    VerifyError,
    WrongDeviceError,
)
from .gcf import GcfContainer, check_raspbee2
from .gpio import PULSE_SECONDS, GpioUnavailableError
from .protocol import BootloaderId
from .transport import Clock, SystemClock, Transport
from .version import PLATFORM_R21, FirmwareVersion

_LOGGER = logging.getLogger(__name__)

T = TypeVar("T")

# The RaspBee II application firmware and its bootloader both run at 38400 baud.
BAUDRATE = 38400

WATCHDOG_SECONDS = 2
# The application keeps running until its watchdog expires; polling starts shortly before.
UART_RESET_POLL_DELAY = 1.0
UART_RESET_POLL_SECONDS = 10.0
ID_POLL_INTERVAL = 0.1

RESET_LINE_ATTEMPTS = 5
RESET_LINE_POLL_SECONDS = 1.5
RESET_LINE_POLL_INTERVAL = 0.05

UPDATE_REQUEST_ATTEMPTS = 3
UPDATE_RESPONSE_TIMEOUT = 3.0
DATA_REQUEST_TIMEOUT = 5.0

# After the last page the bootloader's window is still open for a few seconds; a query
# sent into it meets the bootloader, not the application.
APP_START_DELAY = 8.0
APP_START_TIMEOUT = 40.0

ProgressCallback = Callable[[int, int], None]


class ResetLineLike(Protocol):
    """What the flasher needs from the reset line."""

    def pulse(self, seconds: float = PULSE_SECONDS) -> None:
        """Reset the module."""

    def __enter__(self) -> ResetLineLike:
        """Hold the line."""

    def __exit__(self, *exc: object) -> None:
        """Release the line."""


ResetLineFactory = Callable[[], ResetLineLike]


@dataclass(frozen=True)
class FlashResult:
    """Outcome of a successful flash."""

    previous_version: FirmwareVersion | None
    new_version: FirmwareVersion
    bootloader: BootloaderId
    used_reset_line: bool


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of entering and leaving the bootloader without flashing."""

    version_before: FirmwareVersion
    bootloader: BootloaderId
    used_reset_line: bool
    version_after: FirmwareVersion


class RaspBee2Flasher:
    """Talks to one RaspBee II through a transport."""

    def __init__(
        self,
        transport: Transport,
        *,
        reset_line_factory: ResetLineFactory | None = None,
        clock: Clock | None = None,
    ) -> None:
        """Set up the flasher; nothing is opened yet."""
        self._transport = transport
        self._reset_line_factory = reset_line_factory
        self._clock = clock or SystemClock()
        self._decoder = frames.FrameDecoder()
        self._pending: deque[bytes] = deque()
        self._seq = 0

    # -- public API -------------------------------------------------------------

    def read_version(self) -> FirmwareVersion | None:
        """Open the port, ask the application firmware for its version, close the port."""
        self._transport.open(BAUDRATE)
        try:
            return self._query_version()
        finally:
            self._transport.close()

    def probe_bootloader(self) -> ProbeResult:
        """Enter the bootloader and let the application start again, writing nothing.

        This exercises the reset path on real hardware before a first flash.
        """
        self._transport.open(BAUDRATE)
        try:
            before = self._query_version()
            if before is None:
                raise DeviceNotRespondingError("the application firmware does not answer")
            self._check_platform(before)
            bootloader, used_line = self._enter_bootloader(before)
            _LOGGER.info("Bootloader answered; leaving it without an update")
            try:
                after = self._wait_for_application(before)
            except VerifyError:
                if self._reset_line_factory is None:
                    raise
                _LOGGER.info("Application did not come back by itself, resetting the module")
                self._pulse_reset_line()
                after = self._wait_for_application(before)
            return ProbeResult(before, bootloader, used_line, after)
        finally:
            self._transport.close()

    def flash(
        self,
        container: GcfContainer,
        *,
        expected_version: FirmwareVersion | None = None,
        progress: ProgressCallback | None = None,
    ) -> FlashResult:
        """Write ``container`` to the adapter and confirm it runs afterwards."""
        check_raspbee2(container)
        self._transport.open(BAUDRATE)
        try:
            previous = self._query_version()
            if previous is None:
                _LOGGER.warning("No application firmware answers; looking for the bootloader directly")
            else:
                _LOGGER.info("Application firmware %s answers", previous)
                self._check_platform(previous)
            bootloader, used_line = self._enter_bootloader(previous)
            _LOGGER.info(
                "Bootloader 0x%08x answered (app CRC 0x%08x)", bootloader.bootloader_version, bootloader.app_crc
            )
            try:
                self._upload(container, progress)
            except UploadError as err:
                if not err.needs_recovery:
                    # Nothing was written, but our ID request holds the bootloader:
                    # a reset lets the old application start again.
                    self._pulse_reset_line()
                raise
            new_version = self._wait_for_application(expected_version)
            _LOGGER.info("Application firmware %s runs", new_version)
            return FlashResult(previous, new_version, bootloader, used_line)
        finally:
            self._transport.close()

    # -- steps --------------------------------------------------------------------

    @staticmethod
    def _check_platform(version: FirmwareVersion) -> None:
        if version.platform != PLATFORM_R21:
            raise WrongDeviceError(
                f"the adapter reports firmware {version} for platform 0x{version.platform:02x}; "
                f"a RaspBee II reports platform 0x{PLATFORM_R21:02x}"
            )

    def _enter_bootloader(self, app_version: FirmwareVersion | None) -> tuple[BootloaderId, bool]:
        """Bring the adapter into its bootloader; return its ID and whether GPIO17 was used."""
        if app_version is None:
            bootloader = self._poll_bootloader(1.0, ID_POLL_INTERVAL)
            if bootloader is not None:
                return bootloader, False
        else:
            _LOGGER.info("Asking the application to reset into the bootloader")
            self._send(protocol.watchdog_reset(self._next_seq(), WATCHDOG_SECONDS))
            if self._wait_for(lambda p: True if protocol.is_watchdog_confirmation(p) else None, 1.0) is None:
                _LOGGER.warning("The application did not confirm the watchdog reset")
            self._idle(UART_RESET_POLL_DELAY)
            bootloader = self._poll_bootloader(UART_RESET_POLL_SECONDS, ID_POLL_INTERVAL)
            if bootloader is not None:
                return bootloader, False

        if self._reset_line_factory is None:
            if app_version is None:
                raise DeviceNotRespondingError("neither the application nor the bootloader answers")
            raise BootloaderNotFoundError("the adapter did not enter its bootloader; nothing was written")

        try:
            line = self._reset_line_factory()
        except GpioUnavailableError as err:
            raise BootloaderNotFoundError(
                f"the adapter did not enter its bootloader and the reset line is unavailable ({err}); "
                "nothing was written"
            ) from err

        with line:
            for attempt in range(1, RESET_LINE_ATTEMPTS + 1):
                _LOGGER.info("Resetting the module through GPIO17 (attempt %s)", attempt)
                line.pulse(PULSE_SECONDS)
                bootloader = self._poll_bootloader(RESET_LINE_POLL_SECONDS, RESET_LINE_POLL_INTERVAL)
                if bootloader is not None:
                    return bootloader, True

        if app_version is None:
            raise DeviceNotRespondingError("neither the application nor the bootloader answers, not even after a reset")
        raise BootloaderNotFoundError("the adapter did not enter its bootloader; nothing was written")

    def _upload(self, container: GcfContainer, progress: ProgressCallback | None) -> None:
        """Announce the image and serve the bootloader's data requests until the last byte."""
        status = None
        for _ in range(UPDATE_REQUEST_ATTEMPTS):
            self._send(protocol.btl_update_request(container.size, container.target_address, container.file_type))
            status = self._wait_for(protocol.parse_btl_update_response, UPDATE_RESPONSE_TIMEOUT)
            if status is not None:
                break
        if status is None:
            raise UploadError("the bootloader did not answer the update request", started=False)
        if status != 0:
            raise UploadError(f"the bootloader refused the image (status {status})", started=False)

        # From here on the bootloader may have erased the application region.
        size = container.size
        written = 0
        if progress is not None:
            progress(0, size)
        while True:
            request = self._wait_for(protocol.parse_btl_data_request, DATA_REQUEST_TIMEOUT)
            if request is None:
                raise UploadError(f"the bootloader stopped asking for data at byte {written} of {size}", started=True)
            offset, length = request
            if offset + length > size:
                self._send(protocol.btl_data_response(protocol.DATA_STATUS_OUT_OF_RANGE, offset, length))
                _LOGGER.warning("Data request beyond the image: offset %s, length %s", offset, length)
                continue
            if length > protocol.MAX_DATA_LENGTH:
                self._send(protocol.btl_data_response(protocol.DATA_STATUS_TOO_LONG, offset, length))
                _LOGGER.warning("Data request too long: %s bytes", length)
                continue
            if length == 0:
                self._send(protocol.btl_data_response(protocol.DATA_STATUS_EMPTY, offset, length))
                continue

            chunk = container.payload[offset : offset + length]
            self._send(protocol.btl_data_response(protocol.DATA_STATUS_OK, offset, length, chunk))
            written = max(written, offset + length)
            if progress is not None:
                progress(written, size)
            if offset + length == size:
                _LOGGER.info("All %s bytes sent", size)
                return

    def _wait_for_application(self, expected: FirmwareVersion | None) -> FirmwareVersion:
        """Wait until the application answers and check its version."""
        self._idle(APP_START_DELAY)
        deadline = self._clock.monotonic() + APP_START_TIMEOUT - APP_START_DELAY
        version = None
        while version is None and self._clock.monotonic() < deadline:
            version = self._query_version(attempts=1, timeout=1.0)
        if version is None:
            if self._poll_bootloader(1.0, ID_POLL_INTERVAL) is not None:
                raise VerifyError(
                    "the adapter stayed in its bootloader: the image was not accepted, flash it again",
                    app_running=False,
                )
            raise VerifyError("the adapter does not answer after the upload", app_running=False)
        if expected is not None and version != expected:
            raise VerifyError(f"the adapter runs {version}, expected {expected}", app_running=True)
        return version

    def _pulse_reset_line(self) -> None:
        if self._reset_line_factory is None:
            return
        try:
            with self._reset_line_factory() as line:
                line.pulse(PULSE_SECONDS)
        except GpioUnavailableError as err:
            _LOGGER.warning("Reset line unavailable: %s", err)

    # -- link layer ---------------------------------------------------------------

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFF
        return self._seq

    def _send(self, payload: bytes) -> None:
        self._transport.write(frames.encode(payload))

    def _receive(self, timeout: float) -> None:
        data = self._transport.read(timeout)
        if data:
            self._pending.extend(self._decoder.feed(data))

    def _wait_for(self, parse: Callable[[bytes], T | None], timeout: float) -> T | None:
        """Return the first frame ``parse`` accepts.

        Frames before it are dropped; frames after it stay queued, because the
        bootloader may send its answer and its next request back to back.
        """
        deadline = self._clock.monotonic() + timeout
        while True:
            while self._pending:
                result = parse(self._pending.popleft())
                if result is not None:
                    return result
            remaining = deadline - self._clock.monotonic()
            if remaining <= 0:
                return None
            self._receive(min(remaining, 0.05))

    def _idle(self, seconds: float) -> None:
        """Let ``seconds`` pass, discarding whatever arrives."""
        deadline = self._clock.monotonic() + seconds
        while (remaining := deadline - self._clock.monotonic()) > 0:
            self._receive(min(remaining, 0.05))
        self._pending.clear()

    def _query_version(self, *, attempts: int = 3, timeout: float = 0.5) -> FirmwareVersion | None:
        for _ in range(attempts):
            self._send(protocol.version_query(self._next_seq()))
            version = self._wait_for(protocol.parse_version_response, timeout)
            if version is not None:
                return version
        return None

    def _poll_bootloader(self, duration: float, interval: float) -> BootloaderId | None:
        """Send ID requests every ``interval`` for ``duration``; an answer holds the bootloader."""
        deadline = self._clock.monotonic() + duration
        while (remaining := deadline - self._clock.monotonic()) > 0:
            self._send(protocol.btl_id_request())
            bootloader = self._wait_for(protocol.parse_btl_id, min(interval, remaining))
            if bootloader is not None:
                return bootloader
        return None
