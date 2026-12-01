"""A simulated RaspBee II for the flasher tests.

It answers like the application firmware and the V3 bootloader as GCFFlasher
4.12.6 expects them. It models our reading of that code and of dresden
elektronik's notes, not the hardware itself: a passing test shows that the
flasher follows the protocol as we understand it, nothing more.
"""

from __future__ import annotations

import math
import struct

from custom_components.raspbee_firmware.flasher import frames, protocol

BOOTLOADER_VERSION = 0x00030100


class FakeClock:
    """A clock that only moves when someone waits."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeRaspBee2:
    """Application firmware plus V3 bootloader, driven by a fake clock."""

    def __init__(
        self,
        clock: FakeClock,
        *,
        expected_payload: bytes,
        app_version: int = 0x26720700,
        new_version: int = 0x26780700,
        app_valid: bool = True,
        honours_watchdog: bool = True,
        bootloader_window: float = 5.0,
        chunk_size: int = 256,
        accept_update: bool = True,
        stop_after_requests: int | None = None,
        version_after_flash: int | None = None,
    ) -> None:
        self.clock = clock
        self.expected_payload = expected_payload
        self.app_version = app_version
        self.new_version = new_version
        self.app_valid = app_valid
        self.honours_watchdog = honours_watchdog
        self.bootloader_window = bootloader_window
        self.chunk_size = chunk_size
        self.accept_update = accept_update
        self.stop_after_requests = stop_after_requests
        self.version_after_flash = version_after_flash

        self.state = "app" if app_valid else "bootloader"
        self.held = not app_valid
        self.window_end = math.inf
        self.reset_at: float | None = None
        self.app_start_at: float | None = None

        self.opened_with: list[int] = []
        self.is_open = False
        self.out = bytearray()
        self.decoder = frames.FrameDecoder()

        self.resets = 0
        self.watchdog_requests = 0
        self.update_requests = 0
        self.data_requests_sent = 0
        self.received = bytearray()
        self.upload_size = 0

    # -- transport ------------------------------------------------------------------

    def open(self, baudrate: int) -> None:
        assert baudrate == 38400
        self.opened_with.append(baudrate)
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def write(self, data: bytes) -> None:
        assert self.is_open
        self._tick()
        for payload in self.decoder.feed(data):
            self._handle(payload)

    def read(self, timeout: float) -> bytes:
        assert self.is_open
        self._tick()
        if not self.out:
            self.clock.sleep(timeout)
            self._tick()
        data = bytes(self.out)
        self.out.clear()
        return data

    # -- hardware -------------------------------------------------------------------

    def hw_reset(self) -> None:
        """Reset line or watchdog: the bootloader starts and opens its window."""
        self.resets += 1
        self.state = "bootloader"
        self.held = False
        self.window_end = self.clock.now + self.bootloader_window
        self.reset_at = None
        self.app_start_at = None

    def _tick(self) -> None:
        now = self.clock.now
        if self.reset_at is not None and now >= self.reset_at:
            self.hw_reset()
        if self.app_start_at is not None and now >= self.app_start_at:
            self.app_start_at = None
            self.state = "app"
        if self.state == "bootloader" and not self.held and self.app_valid and now >= self.window_end:
            self.state = "app"

    def _send(self, payload: bytes) -> None:
        self.out += frames.encode(payload)

    def _handle(self, payload: bytes) -> None:
        if self.state == "app":
            self._handle_app(payload)
        else:
            self._handle_bootloader(payload)

    def _handle_app(self, payload: bytes) -> None:
        if payload[0] == protocol.CMD_FIRMWARE_VERSION:
            self._send(
                bytes((protocol.CMD_FIRMWARE_VERSION, payload[1], 0, 9, 0)) + struct.pack("<I", self.app_version)
            )
        elif payload[0] == protocol.CMD_WRITE_PARAMETER and payload[7] == protocol.PARAM_WATCHDOG_TIMEOUT:
            self.watchdog_requests += 1
            self._send(
                bytes((protocol.CMD_WRITE_PARAMETER, payload[1], 0, 8, 0, 1, 0, protocol.PARAM_WATCHDOG_TIMEOUT))
            )
            if self.honours_watchdog:
                seconds = struct.unpack_from("<I", payload, 8)[0]
                self.reset_at = self.clock.now + seconds
        # The application ignores bootloader frames.

    def _handle_bootloader(self, payload: bytes) -> None:
        if payload[0] != protocol.BTL_MAGIC:
            return  # the bootloader ignores application frames
        command = payload[1]
        if command == protocol.BTL_ID_REQUEST:
            self.held = True
            self._send(
                bytes((protocol.BTL_MAGIC, protocol.BTL_ID_RESPONSE)) + struct.pack("<II", BOOTLOADER_VERSION, 0)
            )
        elif command == protocol.BTL_FW_UPDATE_REQUEST:
            self.update_requests += 1
            size, target, file_type, _crc = struct.unpack_from("<IIBI", payload, 2)
            ok = self.accept_update and 31 <= file_type <= 39 and target == 0x5000
            self._send(bytes((protocol.BTL_MAGIC, protocol.BTL_FW_UPDATE_RESPONSE, 0 if ok else 1)))
            if ok:
                self.app_valid = False  # the application region is erased
                self.upload_size = size
                self.received.clear()
                self._request_next()
        elif command == protocol.BTL_FW_DATA_RESPONSE:
            status = payload[2]
            offset, length = struct.unpack_from("<IH", payload, 3)
            data = payload[9:]
            assert status == protocol.DATA_STATUS_OK
            assert offset == len(self.received)
            assert length == len(data)
            self.received += data
            if len(self.received) < self.upload_size:
                self._request_next()
            else:
                self._finish_upload()

    def _request_next(self) -> None:
        if self.stop_after_requests is not None and self.data_requests_sent >= self.stop_after_requests:
            return
        offset = len(self.received)
        length = min(self.chunk_size, self.upload_size - offset)
        self.data_requests_sent += 1
        self._send(bytes((protocol.BTL_MAGIC, protocol.BTL_FW_DATA_REQUEST)) + struct.pack("<IH", offset, length))

    def _finish_upload(self) -> None:
        if bytes(self.received) != self.expected_payload:
            return  # the bootloader rejects the image and stays
        self.app_valid = True
        self.app_version = self.version_after_flash if self.version_after_flash is not None else self.new_version
        # The RaspBee II bootloader starts the application without sending an ID packet.
        self.held = False
        self.app_start_at = self.clock.now + 1.0


class FakeResetLine:
    """GPIO17 wired to the fake module."""

    def __init__(self, device: FakeRaspBee2) -> None:
        self.device = device
        self.pulses = 0

    def pulse(self, seconds: float = 0.12) -> None:
        self.device.clock.sleep(seconds)
        self.device.hw_reset()
        self.pulses += 1

    def __enter__(self) -> FakeResetLine:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def make_container(payload_size: int = 5000, file_type: int = 31, target: int = 0x5000) -> bytes:
    """Build a GCF container with a deterministic payload."""
    payload = bytes((i * 7 + 3) & 0xFF for i in range(payload_size))
    return struct.pack("<IBIIB", 0xCAFEFEED, file_type, target, payload_size, 0) + payload
