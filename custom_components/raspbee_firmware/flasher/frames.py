"""SLIP framing with the 16-bit checksum used by the deCONZ firmware and bootloader.

Every frame starts and ends with 0xC0. The payload is followed by a little-endian
checksum, the two's complement of the 16-bit sum of the payload bytes. 0xC0 and
0xDB inside the frame are escaped as 0xDB 0xDC and 0xDB 0xDD.

This is the framing GCFFlasher uses for both the application firmware (serial
protocol) and the V3 bootloader of the RaspBee II (``PROT_SendFlagged``).
"""

from __future__ import annotations

END = 0xC0
ESC = 0xDB
ESC_END = 0xDC
ESC_ESC = 0xDD

# Frames on this link are short; a data response carries at most a few hundred
# bytes. Anything longer is line noise and gets dropped.
MAX_FRAME_LENGTH = 1024


def checksum(payload: bytes) -> int:
    """Return the 16-bit checksum of a payload."""
    return (-sum(payload)) & 0xFFFF


def encode(payload: bytes) -> bytes:
    """Wrap a payload into a frame, checksum and escaping included."""
    body = payload + checksum(payload).to_bytes(2, "little")
    out = bytearray([END])
    for byte in body:
        if byte == END:
            out += bytes((ESC, ESC_END))
        elif byte == ESC:
            out += bytes((ESC, ESC_ESC))
        else:
            out.append(byte)
    out.append(END)
    return bytes(out)


class FrameDecoder:
    """Incremental decoder: feed raw bytes, get complete, verified payloads."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._escaped = False
        self._valid = True
        self.checksum_errors = 0

    def reset(self) -> None:
        """Drop a partially received frame."""
        self._buffer.clear()
        self._escaped = False
        self._valid = True

    def feed(self, data: bytes) -> list[bytes]:
        """Process received bytes and return the payloads of complete frames."""
        frames: list[bytes] = []
        for raw in data:
            byte = raw
            if byte == END:
                if self._valid and not self._escaped and len(self._buffer) > 2:
                    payload = bytes(self._buffer[:-2])
                    received = int.from_bytes(self._buffer[-2:], "little")
                    if checksum(payload) == received:
                        frames.append(payload)
                    else:
                        self.checksum_errors += 1
                self.reset()
                continue

            if self._escaped:
                self._escaped = False
                if byte == ESC_END:
                    byte = END
                elif byte == ESC_ESC:
                    byte = ESC
                else:
                    self._valid = False
                    continue
            elif byte == ESC:
                self._escaped = True
                continue

            if len(self._buffer) >= MAX_FRAME_LENGTH:
                self._valid = False
                continue
            self._buffer.append(byte)
        return frames
