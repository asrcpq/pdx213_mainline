#!/usr/bin/env python3
"""Build build/stock/boot-root.img: a debuggable stock boot image, from build/stock/boot.img (made by
stock/prepare_boot.py on the host).

Minimal clone of Magisk's magiskinit mechanism. Replaces the ramdisk's init with preinit, which forks a
watcher and lets the real init (saved as /init.real) run normally. The watcher waits for /system/bin/init to
appear (i.e. for the real first-stage init to mount /system), bind-mounts it aside as /system/bin/init.real,
and bind-mounts sysinit_hook (also added to the ramdisk) over /system/bin/init. Both bind mounts are made
while /system is still a submount of the initramfs root, so they travel with it when switch_root moves
/system to become the new root. The real init then execs /system/bin/init for its second stage as usual,
which is now sysinit_hook: it forks a root command server on 127.0.0.1:2213 (now running after switch_root,
in the real root filesystem) before execing /system/bin/init.real, so stock boot continues normally.

Run in the toolchain image: preinit.c and sysinit_hook.c are compiled with its clang and the musl sysroot in
/opt/sysroot.

Sony's fastboot has no "boot" subcommand, so this has to be flashed (the bootloader must be unlocked):
	fastboot flash boot_a build/stock/boot-root.img
	fastboot reboot
Then, from an unprivileged adb shell on the device, get a root shell:
	echo id | adb shell nc -q 1 127.0.0.1 2213
To go back to a stock boot, reflash the unpatched build/stock/boot.img the same way.
"""
import gzip
import hashlib
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"
HEADER_SIZE = 1660
HEADER_FIELDS = ("kernel_size", "kernel_addr", "ramdisk_size", "ramdisk_addr", "second_size", "second_addr", "tags_addr", "page_size", "header_version", "os_version")

def pad(data, page):
	return data + bytes(-len(data) % page)

def parse_boot(data):
	if data[:8] != b"ANDROID!":
		sys.exit("not an Android boot image")
	header = dict(zip(HEADER_FIELDS, struct.unpack_from("<10I", data, 8)))
	if header["header_version"] != 2:
		sys.exit(f"header_version {header['header_version']} is not handled, only 2")
	cmdline = data[64:64 + 512]
	extra_cmdline = data[608:608 + 1024]
	recovery_dtbo_size, recovery_dtbo_offset, header_size, dtb_size, dtb_addr = struct.unpack_from("<IQIIQ", data, 1632)
	header.update(cmdline=cmdline, extra_cmdline=extra_cmdline, recovery_dtbo_size=recovery_dtbo_size, header_size=header_size, dtb_size=dtb_size, dtb_addr=dtb_addr)
	page = header["page_size"]
	offset = page
	blobs = {}
	for name, size in (("kernel", header["kernel_size"]), ("ramdisk", header["ramdisk_size"]), ("second", header["second_size"]), ("recovery_dtbo", recovery_dtbo_size), ("dtb", dtb_size)):
		blobs[name] = data[offset:offset + size]
		offset += -(-size // page) * page if size else 0
	return header, blobs

def parse_cpio(data):
	entries = []
	offset = 0
	while True:
		magic = data[offset:offset + 6]
		if magic != b"070701":
			sys.exit(f"bad cpio magic {magic!r} at {offset}")
		fields = [int(data[offset + 6 + i * 8:offset + 6 + i * 8 + 8], 16) for i in range(13)]
		ino, mode, uid, gid, nlink, mtime, filesize, devmajor, devminor, rdevmajor, rdevminor, namesize, check = fields
		name_offset = offset + 6 + 13 * 8
		name = data[name_offset:name_offset + namesize - 1].decode()
		data_offset = name_offset + namesize
		data_offset += -data_offset % 4
		content = data[data_offset:data_offset + filesize]
		offset = data_offset + filesize
		offset += -offset % 4
		if name == "TRAILER!!!":
			break
		entries.append(dict(ino=ino, mode=mode, uid=uid, gid=gid, nlink=nlink, mtime=mtime, devmajor=devmajor, devminor=devminor, rdevmajor=rdevmajor, rdevminor=rdevminor, check=check, name=name, data=content))
	return entries

def write_cpio(entries):
	out = b""
	for entry in entries:
		name = entry["name"].encode() + b"\0"
		data = entry["data"]
		fields = (entry["ino"], entry["mode"], entry["uid"], entry["gid"], entry["nlink"], entry["mtime"], len(data), entry["devmajor"], entry["devminor"], entry["rdevmajor"], entry["rdevminor"], len(name), entry["check"])
		head = b"070701" + "".join("%08X" % value for value in fields).encode() + name
		out += head + bytes(-len(head) % 4) + data + bytes(-len(data) % 4)
	trailer_name = b"TRAILER!!!\0"
	trailer = b"070701" + "".join("%08X" % value for value in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(trailer_name), 0)).encode() + trailer_name
	out += trailer + bytes(-len(trailer) % 4)
	return out

def patch_ramdisk(ramdisk, preinit, sysinit_hook):
	entries = parse_cpio(gzip.decompress(ramdisk))
	by_name = {entry["name"]: entry for entry in entries}
	if "init" not in by_name:
		sys.exit("no \"init\" entry in the stock ramdisk")
	by_name["init"]["name"] = "init.real"
	ino = max(e["ino"] for e in entries)
	for name, data in (("init", preinit), ("sysinit_hook", sysinit_hook)):
		ino += 1
		entries.append(dict(ino=ino, mode=0o100755, uid=0, gid=0, nlink=1, mtime=0, devmajor=0, devminor=0, rdevmajor=0, rdevminor=0, check=0, name=name, data=data))
	return gzip.compress(write_cpio(entries), mtime=0)

def build_boot(header, blobs):
	page = header["page_size"]
	kernel, ramdisk, second, recovery_dtbo, dtb = (blobs[name] for name in ("kernel", "ramdisk", "second", "recovery_dtbo", "dtb"))
	ident = hashlib.sha1()
	for blob in (kernel, ramdisk, second, recovery_dtbo, dtb):
		ident.update(blob + struct.pack("<I", len(blob)))
	out = b"ANDROID!" + struct.pack(
		"<10I", len(kernel), header["kernel_addr"], len(ramdisk), header["ramdisk_addr"], len(second), header["second_addr"], header["tags_addr"], page, 2, header["os_version"],
	)
	out += bytes(16) + header["cmdline"] + ident.digest().ljust(32, b"\0") + header["extra_cmdline"]
	out += struct.pack("<IQIIQ", header["recovery_dtbo_size"], 0, HEADER_SIZE, len(dtb), header["dtb_addr"])
	for blob in (kernel, ramdisk, second, recovery_dtbo, dtb):
		out = pad(out, page) + blob
	return pad(out, page)

def compile(src, out):
	subprocess.run(
		[
			"clang", "--target=aarch64-linux-musl", "--sysroot=/opt/sysroot", "-fuse-ld=lld", "--rtlib=compiler-rt", "-static",
			"-Os", "-s", "-Wall", "-Wextra", "-Werror", "-o", out, ROOT / src,
		],
		check=True,
	)

preinit_bin = BUILD / "preinit"
sysinit_hook_bin = BUILD / "sysinit_hook"
compile("stock/preinit.c", preinit_bin)
compile("stock/sysinit_hook.c", sysinit_hook_bin)

header, blobs = parse_boot((BUILD / "boot.img").read_bytes())
blobs["ramdisk"] = patch_ramdisk(blobs["ramdisk"], preinit_bin.read_bytes(), sysinit_hook_bin.read_bytes())
(BUILD / "boot-root.img").write_bytes(build_boot(header, blobs))
