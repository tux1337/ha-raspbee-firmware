"""Command line for trying the flasher on a Raspberry Pi, outside Home Assistant.

Stop everything that uses the adapter first (ZHA, deCONZ, Zigbee2MQTT).

    info    read the firmware version; writes nothing
    probe   reset into the bootloader and let the application start again; writes nothing
    check   check a GCF file without touching the adapter
    flash   flash a GCF file
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

from .errors import FlasherError
from .flasher import RaspBee2Flasher
from .gcf import GcfContainer, check_raspbee2, version_from_filename
from .gpio import ResetLine
from .transport import SerialTransport, looks_like_header_uart


def _flasher(args: argparse.Namespace) -> RaspBee2Flasher:
    factory = None
    if not args.no_reset_line:

        def factory() -> ResetLine:
            return ResetLine.open(args.gpiochip)

    return RaspBee2Flasher(SerialTransport(args.port), reset_line_factory=factory)


def _load(path: str) -> GcfContainer:
    container = GcfContainer.parse(Path(path).read_bytes())
    check_raspbee2(container)
    return container


def _progress(done: int, total: int) -> None:
    percent = done * 100 // total if total else 0
    print(f"\r  {percent:3d} % ({done}/{total} bytes)", end="", flush=True)
    if done >= total:
        print()


def main(argv: list[str] | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(
        prog="raspbee_flash", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--port", default="/dev/ttyAMA0", help="header UART of the RaspBee II (default /dev/ttyAMA0)")
    parser.add_argument("--no-reset-line", action="store_true", help="never touch GPIO17")
    parser.add_argument("--gpiochip", help="GPIO chip of the header (default: detect)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug output")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="read the firmware version (writes nothing)")
    sub.add_parser("probe", help="enter the bootloader and leave it again (writes nothing)")
    check = sub.add_parser("check", help="check a GCF file (does not touch the adapter)")
    check.add_argument("file")
    flash = sub.add_parser("flash", help="flash a GCF file")
    flash.add_argument("file")
    flash.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")

    try:
        if args.command == "check":
            container = _load(args.file)
            version = version_from_filename(args.file)
            print(
                f"OK: RaspBee II image, type {container.file_type}, target 0x{container.target_address:X}, "
                f"{container.size} bytes, version {version or 'unknown (not in file name)'}"
            )
            return 0

        if not looks_like_header_uart(args.port):
            print(f"{args.port} is not a header UART. This tool is for the RaspBee II only, not the ConBee.")
            return 2

        if args.command == "info":
            version = _flasher(args).read_version()
            if version is None:
                print("No answer from the application firmware.")
                return 1
            print(f"Firmware {version} (platform 0x{version.platform:02x})")
            return 0

        if args.command == "probe":
            result = _flasher(args).probe_bootloader()
            print(
                f"Bootloader 0x{result.bootloader.bootloader_version:08x} reached "
                f"{'through GPIO17' if result.used_reset_line else 'through the UART reset'}; "
                f"firmware {result.version_after} runs again."
            )
            return 0

        container = _load(args.file)
        expected = version_from_filename(args.file)
        if not args.yes:
            answer = input(f"Flash {Path(args.file).name} to the RaspBee II on {args.port}? Type 'yes': ")
            if answer.strip().lower() != "yes":
                print("Nothing done.")
                return 1
        result = _flasher(args).flash(container, expected_version=expected, progress=_progress)
        print(f"Done: {result.previous_version or 'unknown'} -> {result.new_version}")
        return 0
    except FlasherError as err:
        print(f"Error: {err}")
        if err.needs_recovery:
            print("The adapter has no working application now. Run the same flash command again;")
            print("the bootloader is not affected and answers after a reset.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
