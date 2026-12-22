#!/usr/bin/env python3
"""Build build/initramfs/initramfs.cpio.gz from initramfs/.

Run it in the toolchain image: pdx1d.c is compiled with its clang and the musl sysroot in /opt/sysroot.
"""
import gzip
import hashlib
import os
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/initramfs"
MINIROOTFS_URL = "https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/aarch64/alpine-minirootfs-3.25.1-aarch64.tar.gz"
MINIROOTFS_SHA256 = "ec3045bc27d4fdb0a6f4405f7f8a71058477832225c03f853f062e949d442964"

DIR, CHAR_DEVICE, FILE = 0o040755, 0o020600, 0o100755

def cpio_newc(entries):
	out = b""
	for ino, (name, mode, data, major, minor) in enumerate(entries, 1):
		encoded = name.encode() + b"\0"
		fields = (ino, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(encoded), 0)
		head = b"070701" + "".join("%08x" % value for value in fields).encode() + encoded
		out += head + b"\0" * (-len(head) % 4) + data + b"\0" * (-len(data) % 4)
	trailer = b"070701" + "".join("%08x" % value for value in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 11, 0)).encode() + b"TRAILER!!!\0"
	return out + trailer + b"\0" * (-len(trailer) % 4)

BUILD.mkdir(parents=True, exist_ok=True)

pdx1d = BUILD / "pdx1d"
subprocess.run(
	[
		"clang", "--target=aarch64-linux-musl", "--sysroot=/opt/sysroot", "-fuse-ld=lld", "--rtlib=compiler-rt", "-static",
		"-Os", "-s", "-Wall", "-Wextra", "-Werror", "-o", pdx1d, ROOT / "initramfs/pdx1d.c",
	],
	check=True,
)

minirootfs = BUILD / "minirootfs.tar.gz"
if not minirootfs.exists():
	part = minirootfs.with_suffix(".part")
	urllib.request.urlretrieve(MINIROOTFS_URL, part)
	part.rename(minirootfs)
if hashlib.sha256(minirootfs.read_bytes()).hexdigest() != MINIROOTFS_SHA256:
	sys.exit(f"{minirootfs}: sha256 mismatch")
with tarfile.open(minirootfs) as tar:
	members = {os.path.normpath(member.name): member for member in tar.getmembers()}
	busybox = tar.extractfile(members["bin/busybox"]).read()
	loader = tar.extractfile(members["lib/ld-musl-aarch64.so.1"]).read()

entries = [(name, DIR, b"", 0, 0) for name in ("bin", "dev", "lib", "newroot", "proc", "sys")]
entries += [
	("dev/console", CHAR_DEVICE, b"", 5, 1),
	("init", FILE, (ROOT / "initramfs/init").read_bytes(), 0, 0),
	("gadget", FILE, (ROOT / "initramfs/gadget").read_bytes(), 0, 0),
	("pdx1d", FILE, pdx1d.read_bytes(), 0, 0),
	("bin/busybox", FILE, busybox, 0, 0),
	("lib/ld-musl-aarch64.so.1", FILE, loader, 0, 0),
]
(BUILD / "initramfs.cpio.gz").write_bytes(gzip.compress(cpio_newc(entries), mtime=0))
