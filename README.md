# RaspBee II Firmware

> [!WARNING]
> **In development. Not tested on real hardware yet.**
> The flasher has only run against a simulated adapter so far. Do not install this on a Home
> Assistant instance you depend on, and nowhere you cannot reach the Raspberry Pi in person.
> A failed update leaves the RaspBee II without working firmware until it is flashed again.

A Home Assistant integration that shows an **update entity** for the firmware of a
[dresden elektronik RaspBee II](https://phoscon.de/en/raspbee2) used as Zigbee coordinator by
**ZHA**, and installs dresden elektronik's firmware from the Home Assistant UI: an update shows up
like any other device firmware update, you press *Install*, and the integration does the rest.

Not affiliated with dresden elektronik.

## Why

Nothing in Home Assistant updates this adapter today:

- ZHA and zigpy-deconz have no firmware update for deCONZ adapters.
- The deCONZ app's Phoscon *Update* button never appears for a RaspBee II: deCONZ 2.33.2 only checks
  ConBee II sticks, and only below 0x26720700. The app ships no firmware file either.
- dresden elektronik's documented way is the command line ([Update deCONZ manually](https://github.com/dresden-elektronik/deconz-rest-plugin/wiki/Update-deCONZ-manually)).
  On Home Assistant OS that means a terminal add-on with protection mode off, Docker, and GCFFlasher.

Many RaspBee II adapters still run 0x26720700 from 2021; the current stable release is 0x26780700
(2022), and dresden elektronik started publishing new R21 firmware again in October 2026.

## Status

| Part | State |
|---|---|
| Release check (directory, changelog, MD5) | works against dresden elektronik's server |
| Update entity, install sequence in Home Assistant | covered by tests, ZHA and flasher mocked |
| Flasher (protocol, reset, upload, verification) | covered by tests against a **simulated** RaspBee II |
| Flasher on a real RaspBee II | **not tested** |
| GPIO17 reset under Home Assistant OS | **not tested** |

The simulated adapter models our reading of GCFFlasher 4.12.6 and of dresden elektronik's notes,
not the hardware. Passing tests show that the flasher follows the protocol as we understand it.

Test plan before anyone should use it:

1. A spare Raspberry Pi with a spare RaspBee II on Raspberry Pi OS: `tools/raspbee_flash.py info`,
   then `probe` (reset into the bootloader and back, writes nothing), then `flash`.
2. Home Assistant OS on that Pi with ZHA: the update entity end to end, including a failed flash
   and its recovery.
3. Only after that on installations that others rely on, one at a time.

## How it works

**Release check.** Twice a day the integration reads dresden elektronik's
[firmware directory](https://deconz.dresden-elektronik.de/deconz-firmware/) and the
[firmware changelog](https://github.com/dresden-elektronik/deconz-rest-plugin/wiki/Firmware-Changelog).
The changelog's table *Current Stable Versions* decides which file is offered; its entry becomes the
release notes. Betas from `beta/` are offered only if you switch them on in the options and they are
newer. The installed version comes from ZHA.

**Install.**

1. Download the file and check it against the MD5 sum published next to it.
2. Check the container before anything touches the adapter: a RaspBee II image (type 31..39, not
   the ConBee II's 1..10), placed at 0x5000 behind the bootloader, ending below the NVRAM at 0x3EF00
   that holds the network settings. A file that would overwrite the bootloader or the network
   settings is refused.
3. Ask zigpy for a fresh network backup.
4. Tell Home Assistant a firmware update is running on the port (ZHA then refuses to start on it),
   and stop ZHA.
5. Flash in a worker thread:
   1. ask the running firmware to reset into its bootloader (watchdog, over the UART),
   2. hold the bootloader with ID requests, falling back to the reset line GPIO17 if needed,
   3. serve the bootloader's data requests,
   4. wait for the new firmware and **compare the version it reports** with the expected one.
6. Start ZHA again, also after a failure.

Only the application region is written. The bootloader and the NVRAM are left alone, so a broken
upload can always be repeated.

## Requirements

- Home Assistant 2026.11 or newer, Home Assistant OS on a Raspberry Pi with the RaspBee II on the
  header (Home Assistant OS gives the Core container access to the UART and the GPIO chip).
- ZHA with radio type *deCONZ* on a header UART such as `/dev/ttyAMA0`.

Not supported: ConBee I/II/III (USB, different reset), RaspBee I, deCONZ, Zigbee2MQTT.

## Installation (for testing only)

HACS → three dots → *Custom repositories* → `https://github.com/tux1337/ha-raspbee-firmware`,
category *Integration*. Install, restart Home Assistant, then *Settings → Devices & services →
Add integration → RaspBee II Firmware*. The integration finds the ZHA entry with the RaspBee II by
itself. Nothing is flashed until you press *Install* on the update entity.

## Command line, without Home Assistant

`tools/raspbee_flash.py` runs the same flasher on Raspberry Pi OS (Python 3.11+, `python3-serial`).
Stop everything that uses the adapter first.

```bash
python3 tools/raspbee_flash.py check deCONZ_RaspBeeII_0x26780700.bin.GCF   # file only
sudo python3 tools/raspbee_flash.py info                                   # read the version
sudo python3 tools/raspbee_flash.py probe                                  # bootloader and back, writes nothing
sudo python3 tools/raspbee_flash.py flash deCONZ_RaspBeeII_0x26780700.bin.GCF
```

`--port` selects the UART (default `/dev/ttyAMA0`), `--no-reset-line` keeps GPIO17 untouched.

## If an update fails

The integration reports whether anything was written. If the upload started, the adapter has no
working firmware and ZHA cannot start; the bootloader is intact. Flash again with the command line
tool. A recovery path inside Home Assistant (install while ZHA cannot start) is still missing.

## References

- [GCFFlasher](https://github.com/dresden-elektronik/gcfflasher) 4.12.6 (BSD), the reference for the
  serial protocol and the bootloader. This integration reimplements the protocol in Python.
- [phoscon-rcp](https://github.com/dresden-elektronik/phoscon-rcp) documentation (BSD-3-Clause):
  flash layout, RaspBee II reset line and bootloader behaviour.

## License

MIT
