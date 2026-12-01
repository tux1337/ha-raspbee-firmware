"""Flasher against the simulated RaspBee II."""

from __future__ import annotations

import pytest

from custom_components.raspbee_firmware.flasher import (
    BootloaderNotFoundError,
    DeviceNotRespondingError,
    FirmwareVersion,
    GcfContainer,
    GcfError,
    GpioUnavailableError,
    RaspBee2Flasher,
    UploadError,
    VerifyError,
    WrongDeviceError,
)

from .fake_device import FakeClock, FakeRaspBee2, FakeResetLine, make_container

NEW = FirmwareVersion(0x26780700)
OLD = FirmwareVersion(0x26720700)


def _setup(**device_kwargs):
    clock = FakeClock()
    container = GcfContainer.parse(make_container())
    device = FakeRaspBee2(clock, expected_payload=container.payload, **device_kwargs)
    return clock, container, device


def test_flash_through_uart_reset() -> None:
    """The normal path: watchdog reset, upload, the new application answers."""
    clock, container, device = _setup()
    line = FakeResetLine(device)
    flasher = RaspBee2Flasher(device, reset_line_factory=lambda: line, clock=clock)
    progress: list[tuple[int, int]] = []

    result = flasher.flash(container, expected_version=NEW, progress=lambda d, t: progress.append((d, t)))

    assert result.previous_version == OLD
    assert result.new_version == NEW
    assert result.used_reset_line is False
    assert line.pulses == 0
    assert bytes(device.received) == container.payload
    assert progress[0] == (0, container.size)
    assert progress[-1] == (container.size, container.size)
    assert not device.is_open


def test_flash_falls_back_to_reset_line() -> None:
    """An application that ignores the watchdog reset is reset through GPIO17."""
    clock, container, device = _setup(honours_watchdog=False)
    line = FakeResetLine(device)
    flasher = RaspBee2Flasher(device, reset_line_factory=lambda: line, clock=clock)

    result = flasher.flash(container, expected_version=NEW)

    assert result.used_reset_line is True
    assert line.pulses == 1
    assert result.new_version == NEW


def test_flash_recovers_an_adapter_in_its_bootloader() -> None:
    """After a broken upload the adapter sits in its bootloader; flashing again works."""
    clock, container, device = _setup(app_valid=False)
    flasher = RaspBee2Flasher(device, clock=clock)

    result = flasher.flash(container, expected_version=NEW)

    assert result.previous_version is None
    assert result.new_version == NEW


def test_no_bootloader_and_no_reset_line_writes_nothing() -> None:
    """Without the bootloader nothing is sent beyond the reset attempt."""
    clock, container, device = _setup(honours_watchdog=False)
    flasher = RaspBee2Flasher(device, clock=clock)

    with pytest.raises(BootloaderNotFoundError) as err:
        flasher.flash(container)

    assert err.value.needs_recovery is False
    assert device.update_requests == 0
    assert device.app_valid is True


def test_unavailable_reset_line_is_reported() -> None:
    """A reset line that cannot be opened ends the attempt cleanly."""
    clock, container, device = _setup(honours_watchdog=False)

    def broken() -> FakeResetLine:
        raise GpioUnavailableError("no chip")

    flasher = RaspBee2Flasher(device, reset_line_factory=broken, clock=clock)

    with pytest.raises(BootloaderNotFoundError, match="reset line is unavailable"):
        flasher.flash(container)
    assert device.update_requests == 0


def test_silent_adapter() -> None:
    """Neither application nor bootloader: nothing to do."""
    clock, container, device = _setup(app_valid=False)
    device.state = "off"  # answers nothing at all
    device._handle = lambda payload: None
    flasher = RaspBee2Flasher(device, clock=clock)

    with pytest.raises(DeviceNotRespondingError):
        flasher.flash(container)


def test_conbee_image_never_reaches_the_port() -> None:
    """A ConBee II container is refused before the port is opened."""
    clock = FakeClock()
    container = GcfContainer.parse(make_container(file_type=1))
    device = FakeRaspBee2(clock, expected_payload=container.payload)

    with pytest.raises(GcfError, match="ConBee II"):
        RaspBee2Flasher(device, clock=clock).flash(container)
    assert device.opened_with == []


def test_other_platform_is_refused_before_any_reset() -> None:
    """An adapter that reports another platform is left alone."""
    clock, container, device = _setup(app_version=0x26400500)

    with pytest.raises(WrongDeviceError):
        RaspBee2Flasher(device, clock=clock).flash(container)
    assert device.watchdog_requests == 0


def test_refused_image_restarts_the_old_application() -> None:
    """The bootloader refuses: nothing written, the old application comes back."""
    clock, container, device = _setup(accept_update=False)
    line = FakeResetLine(device)
    flasher = RaspBee2Flasher(device, reset_line_factory=lambda: line, clock=clock)

    with pytest.raises(UploadError) as err:
        flasher.flash(container)

    assert err.value.needs_recovery is False
    assert line.pulses == 1
    assert device.app_valid is True


def test_stalled_upload_needs_recovery() -> None:
    """An upload that breaks off leaves the adapter without application."""
    clock, container, device = _setup(stop_after_requests=5)

    with pytest.raises(UploadError) as err:
        RaspBee2Flasher(device, clock=clock).flash(container)

    assert err.value.needs_recovery is True


def test_wrong_version_afterwards_is_reported() -> None:
    """The adapter runs, but not the expected version."""
    clock, container, device = _setup(version_after_flash=0x26720700)

    with pytest.raises(VerifyError) as err:
        RaspBee2Flasher(device, clock=clock).flash(container, expected_version=NEW)

    assert err.value.needs_recovery is False


def test_read_version() -> None:
    """``info`` reads the version and closes the port."""
    clock, _container, device = _setup()

    assert RaspBee2Flasher(device, clock=clock).read_version() == OLD
    assert not device.is_open


def test_probe_enters_and_leaves_the_bootloader() -> None:
    """``probe`` reaches the bootloader and gets the old application back, writing nothing."""
    clock, _container, device = _setup()
    line = FakeResetLine(device)

    result = RaspBee2Flasher(device, reset_line_factory=lambda: line, clock=clock).probe_bootloader()

    assert result.version_before == OLD
    assert result.version_after == OLD
    assert result.used_reset_line is False
    assert device.update_requests == 0
