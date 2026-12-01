#!/usr/bin/env python3
"""Run the RaspBee II flasher from a checkout, without Home Assistant.

Needs Python 3.11 or newer and pyserial (``apt install python3-serial``).

    sudo python3 tools/raspbee_flash.py info
    sudo python3 tools/raspbee_flash.py probe
    python3 tools/raspbee_flash.py check deCONZ_RaspBeeII_0x26780700.bin.GCF
    sudo python3 tools/raspbee_flash.py flash deCONZ_RaspBeeII_0x26780700.bin.GCF

Stop everything that uses the adapter first (ZHA, deCONZ, Zigbee2MQTT).
"""

from pathlib import Path
import sys

# The flasher package has no Home Assistant imports; load it as a top-level package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "raspbee_firmware"))

from flasher.cli import main

if __name__ == "__main__":
    sys.exit(main())
