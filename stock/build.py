#!/usr/bin/env python3
"""Build build/stock/boot-root.img: a debuggable stock boot image, from a firmware dump placed in
stock/firmware/ (gitignored, as obtained from XperiFirm).

Extracts the boot partition from stock/firmware/*.zip, then replaces its ramdisk's init with preinit, which
forks a root command server on 127.0.0.1:2213 before execing the real init (saved as /init.real), so stock
boot continues normally.

Run in the toolchain image: preinit.c is compiled with its clang and the musl sysroot in /opt/sysroot.

fastboot boot build/stock/boot-root.img to get a temporary root shell on the stock kernel, without flashing
anything:
	echo id | adb shell nc 127.0.0.1 2213
"""
import gzip
import hashlib
import re
import struct
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"
HEADER_SIZE = 1660
HEADER_FIELDS = ("kernel_size", "kernel_addr", "ramdisk_size", "ramdisk_addr", "second_size", "second_addr", "tags_addr", "page_size", "header_version", "os_version")

xf_unsparse = include(__file__, "xf-unsparse.py")

def find_firmware_zip():
	for zip_path in sorted((ROOT / "stock/firmware").rglob("*.zip")):
		with zipfile.ZipFile(zip_path) as zip_file:
			if any(name.endswith(".sin") for name in zip_file.namelist()):
				return zip_path
	raise SystemExit("no firmware zip with .sin parts found in stock/firmware/")

def part_name(sin_name):
	return sin_name.rpartition("/")[2].split("_X-FLASH-ALL")[0]

def extract_boot():
	"""Extracts only the boot partition's .sin from the firmware zip into build/stock/boot.img."""
	with zipfile.ZipFile(find_firmware_zip()) as zip_file:
		sin_name = next((name for name in zip_file.namelist() if name.endswith(".sin") and part_name(name) == "boot"), None)
		if sin_name is None:
			sys.exit("no boot.*.sin found in the firmware zip")
		work = BUILD / "extract"
		work.mkdir(parents=True, exist_ok=True)
		with zip_file.open(sin_name) as sin:
			with tarfile.open(fileobj=sin) as tar:
				tar.extractall(work, filter="data")
	parts = sorted(p for p in work.iterdir() if re.fullmatch(r"\d{3}", p.suffix[1:]))
	if not parts:
		sys.exit("boot.*.sin has no data chunks")
	with open(BUILD / "boot.img", "wb") as out:
		xf_unsparse.unsparse(out, parts)
	for part in parts:
		part.unlink()
	work.rmdir()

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

def patch_ramdisk(ramdisk, preinit):
	entries = parse_cpio(gzip.decompress(ramdisk))
	by_name = {entry["name"]: entry for entry in entries}
	if "init" not in by_name:
		sys.exit("no \"init\" entry in the stock ramdisk")
	by_name["init"]["name"] = "init.real"
	entries.append(dict(ino=max(e["ino"] for e in entries) + 1, mode=0o100755, uid=0, gid=0, nlink=1, mtime=0, devmajor=0, devminor=0, rdevmajor=0, rdevminor=0, check=0, name="init", data=preinit))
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

BUILD.mkdir(parents=True, exist_ok=True)
extract_boot()

preinit_bin = BUILD / "preinit"
subprocess.run(
	[
		"clang", "--target=aarch64-linux-musl", "--sysroot=/opt/sysroot", "-fuse-ld=lld", "--rtlib=compiler-rt", "-static",
		"-Os", "-s", "-Wall", "-Wextra", "-Werror", "-o", preinit_bin, ROOT / "stock/preinit.c",
	],
	check=True,
)

header, blobs = parse_boot((BUILD / "boot.img").read_bytes())
blobs["ramdisk"] = patch_ramdisk(blobs["ramdisk"], preinit_bin.read_bytes())
(BUILD / "boot-root.img").write_bytes(build_boot(header, blobs))
