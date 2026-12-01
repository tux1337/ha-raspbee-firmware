"""Framing, containers, versions and the GPIO structures."""

from __future__ import annotations

import ctypes
import struct

import pytest

from custom_components.raspbee_firmware.flasher import (
    FirmwareVersion,
    GcfContainer,
    GcfError,
    check_raspbee2,
    frames,
    gpio,
    looks_like_header_uart,
    protocol,
    version_from_filename,
)

from .fake_device import make_container

# Headers of dresden elektronik's published files (first 14 bytes, checked against the MD5 files).
RASPBEE2_0x26780700 = bytes.fromhex("edfefeca1f005000009e7d0200c5")
RASPBEE2_0x26720700 = bytes.fromhex("edfefeca1f00500000838102009f")
CONBEE2_0x26780700 = bytes.fromhex("edfefeca01005000009e7d0200a5")


def test_version_query_frame() -> None:
    """The version query as GCFFlasher sends it, sequence 5."""
    assert frames.encode(protocol.version_query(5)) == bytes.fromhex("c00d0500090000000000e5ffc0")


def test_escaping_round_trip() -> None:
    """0xC0 and 0xDB inside a frame survive."""
    payload = bytes((0x81, 0x84, 0xC0, 0xDB, 0x00, 0xDC, 0xDD))
    encoded = frames.encode(payload)
    assert encoded.count(0xC0) == 2  # only the delimiters
    assert frames.FrameDecoder().feed(encoded) == [payload]


def test_decoder_drops_bad_checksum_and_resyncs() -> None:
    """A corrupted frame is dropped, the next one is decoded."""
    good = frames.encode(b"\x0d\x01\x00")
    bad = bytearray(good)
    bad[2] ^= 0xFF
    decoder = frames.FrameDecoder()
    assert decoder.feed(bytes(bad) + good) == [b"\x0d\x01\x00"]
    assert decoder.checksum_errors == 1


def test_decoder_handles_split_input() -> None:
    """Frames arriving in pieces are reassembled."""
    encoded = frames.encode(b"\x81\x82" + bytes(8))
    decoder = frames.FrameDecoder()
    assert decoder.feed(encoded[:3]) == []
    assert decoder.feed(encoded[3:]) == [b"\x81\x82" + bytes(8)]


def test_watchdog_reset_payload() -> None:
    """Same bytes as GCFFlasher's gcfCommandResetUart, apart from the sequence number."""
    assert protocol.watchdog_reset(3) == bytes.fromhex("0b03000c0005002602000000")


def test_bootloader_payloads() -> None:
    """Update request and data response layouts."""
    assert protocol.btl_update_request(163230, 0x5000, 31) == (
        b"\x81\x03" + struct.pack("<IIBI", 163230, 0x5000, 31, 0)
    )
    assert protocol.parse_btl_data_request(b"\x81\x04" + struct.pack("<IH", 512, 256)) == (512, 256)
    assert protocol.btl_data_response(0, 4, 2, b"ab") == b"\x81\x84\x00" + struct.pack("<IH", 4, 2) + b"ab"
    assert protocol.parse_btl_id(b"\x81\x82" + struct.pack("<II", 7, 9)) == protocol.BootloaderId(7, 9)


@pytest.mark.parametrize("header", [RASPBEE2_0x26780700, RASPBEE2_0x26720700])
def test_published_raspbee2_headers_pass(header: bytes) -> None:
    """dresden elektronik's RaspBee II files pass the checks."""
    size = struct.unpack_from("<I", header, 9)[0]
    check_raspbee2(GcfContainer.parse(header + bytes(size)))


def test_published_conbee2_header_fails() -> None:
    """The ConBee II file of the same version is refused."""
    size = struct.unpack_from("<I", CONBEE2_0x26780700, 9)[0]
    with pytest.raises(GcfError, match="ConBee II"):
        check_raspbee2(GcfContainer.parse(CONBEE2_0x26780700 + bytes(size)))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x00" * 10, "shorter"),
        (struct.pack("<IBIIB", 0x12345678, 31, 0x5000, 0, 0), "magic"),
        (struct.pack("<IBIIB", 0xCAFEFEED, 31, 0x5000, 10, 0) + bytes(9), "size field"),
    ],
)
def test_malformed_containers(data: bytes, message: str) -> None:
    """Broken files are refused while parsing."""
    with pytest.raises(GcfError, match=message):
        GcfContainer.parse(data)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"target": 0}, "bootloader"),
        ({"file_type": 0}, "not a RaspBee II"),
        ({"file_type": 60}, "not a RaspBee II"),
        ({"payload_size": 0x3EF00 - 0x5000}, "NVRAM"),
        ({"payload_size": 0}, "empty"),
    ],
)
def test_dangerous_containers(kwargs: dict, message: str) -> None:
    """Containers that could hurt the bootloader or NVRAM are refused."""
    with pytest.raises(GcfError, match=message):
        check_raspbee2(GcfContainer.parse(make_container(**kwargs)))


def test_versions() -> None:
    """Parsing, fields and file names."""
    version = FirmwareVersion.parse("0x26780700")
    assert (version.major, version.minor, version.platform) == (0x26, 0x78, 0x07)
    assert str(version) == "0x26780700"
    assert FirmwareVersion.parse("28010700") > version
    assert version_from_filename("deCONZ_RaspBeeII_0x26780700.bin.GCF") == version
    assert version_from_filename("deCONZ_ConBeeII_0x26780700.bin.GCF") is None
    with pytest.raises(ValueError):
        FirmwareVersion.parse("latest")


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/dev/ttyAMA0", True),
        ("/dev/ttyS0", True),
        ("/dev/ttyACM0", False),
        ("/dev/ttyUSB0", False),
        ("/dev/serial/by-id/usb-dresden_elektronik_ingenieurtechnik_GmbH_ConBee_II_DE1-if00", False),
    ],
)
def test_header_uart_detection(path: str, expected: bool) -> None:
    """RaspBee ports are told apart from ConBee ports."""
    assert looks_like_header_uart(path) is expected


def test_gpio_uapi_layout() -> None:
    """Sizes and ioctl numbers as compiled from linux/gpio.h (x86_64 and aarch64 agree)."""
    assert ctypes.sizeof(gpio.GpiochipInfo) == 68
    assert ctypes.sizeof(gpio.GpioV2LineConfig) == 272
    assert ctypes.sizeof(gpio.GpioV2LineRequest) == 592
    assert gpio.GpioV2LineRequest.config.offset == 288
    assert gpio.GpioV2LineRequest.fd.offset == 588
    assert gpio.GPIO_GET_CHIPINFO_IOCTL == 0x8044B401
    assert gpio.GPIO_V2_GET_LINE_IOCTL == 0xC250B407
    assert gpio.GPIO_V2_LINE_SET_VALUES_IOCTL == 0xC010B40F
