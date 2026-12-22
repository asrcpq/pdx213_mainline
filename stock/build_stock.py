#!/usr/bin/env python3
"""Copy the raw images used to restore stock boot from build/stock/raw/ into build/stock/flash/."""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"
# Partitions flashed to restore stock boot, in flash order.
PARTITIONS = ["boot", "dtbo", "vbmeta"]

(BUILD / "flash").mkdir(exist_ok=True)
for partition in PARTITIONS:
	shutil.copyfile(BUILD / "raw" / f"{partition}.img", BUILD / "flash" / f"{partition}.img")
