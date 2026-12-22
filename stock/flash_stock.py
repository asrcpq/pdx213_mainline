#!/usr/bin/env python3
"""Flash every image in build/stock/flash/ to slot a and boot it. The phone must be in fastboot."""
import subprocess
from pathlib import Path

BUILD = Path(__file__).resolve().parent.parent / "build/stock/flash"

for image in sorted(BUILD.glob("*.img")):
	subprocess.run(["fastboot", "flash", f"{image.stem}_a", image], check=True)
subprocess.run(["fastboot", "set_active", "a"], check=True)
subprocess.run(["fastboot", "reboot"], check=True)
