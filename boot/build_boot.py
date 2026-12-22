#!/usr/bin/env python3
"""Pack the kernel, the device tree and the initramfs into build/boot/boot.img, an Android boot image of header version 2."""
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
KERNEL = BUILD / "kernel/src/arch/arm64/boot/Image.gz"
DTB = BUILD / "kernel/src/arch/arm64/boot/dts/qcom/sm6350-sony-xperia-lena-pdx213.dtb"
RAMDISK = BUILD / "initramfs/initramfs.cpio.gz"
CMDLINE = "console=tty0 fbcon=font:TER16x32 ignore_loglevel clk_ignore_unused pd_ignore_unused consoleblank=0 fw_devlink=permissive"
PAGE = 4096
KERNEL_ADDR, RAMDISK_ADDR, TAGS_ADDR, DTB_ADDR = 0x8000, 0x1000000, 0x100, 0x1f00000
# The header is struct boot_img_hdr_v2 of https://android.googlesource.com/platform/system/tools/mkbootimg/+/refs/heads/main/include/bootimg/bootimg.h
HEADER_SIZE = 1660

def pad(data):
	return data + bytes(-len(data) % PAGE)

kernel, ramdisk, dtb = KERNEL.read_bytes(), RAMDISK.read_bytes(), DTB.read_bytes()
if len(ramdisk) > DTB_ADDR - RAMDISK_ADDR:
	sys.exit("The ramdisk overlaps the device tree.")
cmdline = CMDLINE.encode()
if len(cmdline) >= 512:
	sys.exit("The command line does not fit the header.")
# The id field holds a sha1 of the contents and their sizes, zero padded to 32 bytes.
ident = hashlib.sha1()
for blob in (kernel, ramdisk, b"", b"", dtb):
	ident.update(blob + struct.pack("<I", len(blob)))
header = b"ANDROID!" + struct.pack("<10I", len(kernel), KERNEL_ADDR, len(ramdisk), RAMDISK_ADDR, 0, 0, TAGS_ADDR, PAGE, 2, 0)
header += bytes(16) + cmdline.ljust(512, b"\0") + ident.digest().ljust(32, b"\0") + bytes(1024)
header += struct.pack("<IQIIQ", 0, 0, HEADER_SIZE, len(dtb), DTB_ADDR)
(BUILD / "boot").mkdir(exist_ok=True)
(BUILD / "boot/boot.img").write_bytes(pad(header) + pad(kernel) + pad(ramdisk) + pad(dtb))
