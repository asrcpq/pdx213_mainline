#!/usr/bin/env python3
"""Flash build/boot/boot.img to boot_a and set the phone up to boot it. The phone must be in fastboot.

The bootloader only boots our image from slot a, with the stock dtbo_a erased and verification off in vbmeta_a.
"""
import struct
import subprocess
from pathlib import Path

BUILD = Path(__file__).resolve().parent / "build/boot"

# An AvbVBMetaImageHeader of libavb: 256 bytes, big-endian, version 1.0, no signature, no descriptors.
# Flags 3 are HASHTREE_DISABLED | VERIFICATION_DISABLED.
VBMETA = struct.pack(">4sII QQ I 10Q Q II 48s80x", b"AVB0", 1, 0, 0, 0, 0, *[0] * 10, 0, 3, 0, b"pdx213")
(BUILD / "vbmeta.img").write_bytes(VBMETA)

for cmd in (
	["erase", "dtbo_a"],
	["flash", "vbmeta_a", BUILD / "vbmeta.img"],
	["flash", "boot_a", BUILD / "boot.img"],
	["set_active", "a"],
	["reboot"],
):
	print("+ fastboot", *cmd, flush=True)
	subprocess.run(["fastboot", *cmd], check=True)
