#!/usr/bin/env python3
"""Build build/stock/boot-root.img: the stock boot image (build/stock/raw/boot.img, extracted by
stock/prepare_boot.py) patched with Magisk, which gives root through the Magisk app.

Downloads the Magisk APK once (cached under build/stock/), extracts magiskboot (the host x86_64 build)
along with the arm64 magiskinit/magisk/init-ld and the official boot_patch.sh, and runs Magisk's standard
boot-image patch on the host: only magiskboot runs, the arm64 binaries are embedded into the ramdisk as
data. Pure host-side, no toolchain/Docker needed.

Sony's fastboot has no "boot" subcommand, so this has to be flashed (the bootloader must be unlocked):
	fastboot flash boot_a build/stock/boot-root.img
	fastboot reboot
Then install the Magisk app (the cached build/stock/Magisk-v<version>.apk) and manage root from it. To go
back to a stock boot, reflash the unpatched build/stock/boot.img the same way.
"""
import os
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"
MAGISK_VERSION = "28.1"
MAGISK_URL = f"https://github.com/topjohnwu/Magisk/releases/download/v{MAGISK_VERSION}/Magisk-v{MAGISK_VERSION}.apk"

# Files to pull out of the APK (a zip): the host x86_64 magiskboot that does the patching, the arm64 binaries
# that get embedded into the target's ramdisk, and the official patch scripts.
EXTRACT = {
	"lib/x86_64/libmagiskboot.so": "magiskboot",
	"lib/arm64-v8a/libmagiskinit.so": "magiskinit",
	"lib/arm64-v8a/libmagisk.so": "magisk",
	"lib/arm64-v8a/libinit-ld.so": "init-ld",
	"assets/stub.apk": "stub.apk",
	"assets/boot_patch.sh": "boot_patch.sh",
	"assets/util_functions.sh": "util_functions.sh",
}

# Magisk-app defaults for a modern system-as-root device: verity and forced encryption are handled outside
# the boot ramdisk, so they are kept. SOURCEDMODE skips boot_patch.sh's on-device setup; BOOTMODE=false keeps
# it from running the (arm64) magisk binary.
# PREINITDEVICE is the device-specific preinit storage partition Magisk would otherwise discover on-device
# (magisk --preinit-device, arm64, cannot run on the host). For pdx213 it is "metadata"; baking it in makes
# the first flash complete, so the Magisk app no longer demands "additional setup" + a reflash.
ENV = {
	"KEEPVERITY": "true",
	"KEEPFORCEENCRYPT": "true",
	"BOOTMODE": "false",
	"SOURCEDMODE": "true",
	"PREINITDEVICE": "metadata",
}

boot = BUILD / "boot.img"
if not boot.exists():
	raise SystemExit(f"{boot} missing; run stock/prepare_boot.py first")

apk = BUILD / f"Magisk-v{MAGISK_VERSION}.apk"
if not apk.exists():
	print("+ download", MAGISK_URL, flush=True)
	request = urllib.request.Request(MAGISK_URL, headers={"User-Agent": "Mozilla/5.0"})
	with urllib.request.urlopen(request) as response:
		apk.write_bytes(response.read())

work = BUILD / "magisk"
shutil.rmtree(work, ignore_errors=True)
work.mkdir(parents=True)
with zipfile.ZipFile(apk) as archive:
	for src, dst in EXTRACT.items():
		(work / dst).write_bytes(archive.read(src))
		(work / dst).chmod(0o755)
shutil.copy(boot, work / "boot.img")

# boot_patch.sh expects ui_print/abort/grep_prop from util_functions.sh, which SOURCEDMODE skips; define the
# few it actually uses for a stock image, then source it.
script = (
	'ui_print() { echo "$@"; }\n'
	'abort() { echo "ABORT: $@" >&2; exit 1; }\n'
	'grep_prop() { return 1; }\n'
	'. ./boot_patch.sh boot.img\n'
)
print("+ magiskboot patch boot.img", flush=True)
subprocess.run(["sh", "-c", script], cwd=work, check=True, env={**os.environ, **ENV})

shutil.copy(work / "new-boot.img", BUILD / "boot-root.img")
print("+ wrote", BUILD / "boot-root.img", flush=True)
