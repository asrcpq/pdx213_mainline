#!/usr/bin/env python3
"""Build build/tools/tools.tar.gz, the tools that are extracted into the running initramfs on the phone.

Run by build.py in the toolchain image: our programs are compiled with its clang and the musl sysroot in /opt/sysroot.
The Alpine packages are used as they are; their musl and busybox are already in the initramfs.
"""
import gzip
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/tools"
SRC = BUILD / "src"
DOWNLOAD = BUILD / "download"
ALPINE = "https://dl-cdn.alpinelinux.org/alpine/v3.25/"
# Alpine drops superseded package files from its mirror, so a pin that no longer downloads has to be refreshed.
APKS = {
	"main/aarch64/dbus-libs-1.16.6-r0.apk": "5bbf09fc955a2f0af7daa29ea1c84b10d936cf55a948c40ee6091e1d4c2bba62",
	"main/aarch64/libcrypto3-3.5.10-r0.apk": "9f0041b9f4cebf0399316e305523bf36cc68db124c4ccfec9de989c7bf39b4ae",
	"main/aarch64/libnl3-3.12.0-r0.apk": "fc38892ec1ceaf4838e6a814f60a4ea217d5267e67a94fca0c6617f00b9d19ad",
	"main/aarch64/libssl3-3.5.10-r0.apk": "599e7da3c161853553e3c8ab372b8517afdf3465dd1331684b61a34207e74570",
	"main/aarch64/pcsc-lite-libs-2.5.2-r0.apk": "f302a8ce3fdcbed260c0a58803f7d23e5a5f4d39ca212f798d2721bcb82c6d57",
	"main/aarch64/wpa_supplicant-2.12.2-r0.apk": "b515a3340452cf028c8000ae60600ca02e7bb03258d1d15b1873e9bdd78bbf31",
	"community/aarch64/pil-squasher-0_git20230828-r1.apk": "40fa56b6afde5584def9c2899ff37199df347dacfbd7c57bc3a872b83c8e8f21",
}
FIRMWARE_URL = "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/439daf499f3a8ecc7117f9737aa22e245c82902d/"
FIRMWARE = {
	"ath10k/WCN3990/hw1.0/board-2.bin": "c49d2f1894de6edc0ab0c8c9a17ca0328703747c49b6e9428f1de501c2c02c1d",
	"ath10k/WCN3990/hw1.0/firmware-5.bin": "fef6539e0127579536bc977be57a90d018b83f2931fedc3a8870fbe38d6c4127",
}
GIT = {
	"qmic": ("https://github.com/linux-msm/qmic", "4574736afce75aa5eec1e1069a19563410167c9f"),
	"qrtr": ("https://github.com/linux-msm/qrtr", "29e36ae164389580a0f8ea7a7fdb728140ae978d"),
	"rmtfs": ("https://github.com/linux-msm/rmtfs", "b30a3eb38f9af283f18dbd3c7755653efc52c094"),
	"tqftpserv": ("https://github.com/linux-msm/tqftpserv", "eb4b9a04ff92d2753ededf32cc3b6ed287f6e29b"),
}
CC = [
	"clang", "--target=aarch64-linux-musl", "--sysroot=/opt/sysroot", "-fuse-ld=lld", "--rtlib=compiler-rt", "-unwindlib=none",
	"-Qunused-arguments", "-Os", "-s",
]

def run(cmd, **kwargs):
	subprocess.run(cmd, check=True, **kwargs)

def download(url, sha256):
	path = DOWNLOAD / hashlib.sha256(url.encode()).hexdigest()
	if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
		DOWNLOAD.mkdir(parents=True, exist_ok=True)
		request = urllib.request.Request(url, headers={"User-Agent": "pdx213-build"})
		with urllib.request.urlopen(request, timeout=60) as response:
			path.write_bytes(response.read())
	if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
		sys.exit(f"{url}: sha256 mismatch")
	return path.read_bytes()

def fetch_git(name):
	url, commit = GIT[name]
	path = SRC / name
	if not path.exists() or subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() != commit:
		shutil.rmtree(path, ignore_errors=True)
		path.mkdir(parents=True)
		run(["git", "init", "-q", path])
		run(["git", "-C", path, "fetch", "-q", "--depth", "1", url, commit])
		run(["git", "-C", path, "checkout", "-q", "FETCH_HEAD"])
	return path

def generate_qmi(qmic, directory, names):
	for name in names:
		with open(directory / f"{name}.qmi") as qmi:
			run([qmic, "-k"], cwd=directory, stdin=qmi)

shutil.rmtree(SRC / "out", ignore_errors=True)
OUT = SRC / "out"
OUT.mkdir(parents=True)

# qmic runs on the build machine.
qmic_dir = fetch_git("qmic")
run(["make", "-C", qmic_dir, "CC=clang"], stdout=subprocess.DEVNULL)
qmic = (qmic_dir / "qmic").resolve()

qrtr_dir = fetch_git("qrtr")
objects = []
for name in ("logging", "qmi", "qrtr"):
	run(CC + ["-I", qrtr_dir / "include", "-c", qrtr_dir / "lib" / f"{name}.c", "-o", OUT / f"qrtr-{name}.o"])
	objects.append(OUT / f"qrtr-{name}.o")
libqrtr = OUT / "libqrtr.a"
run(["llvm-ar", "rcs", libqrtr] + objects)

def program(name, directory, sources, flags):
	run(CC + ["-I", qrtr_dir / "include"] + flags + ["-o", OUT / name] + sources + [libqrtr, "-lpthread"], cwd=directory)

# rmtfs only needs the udev attributes of its shared-memory node, which tools/libudev.h reads from sysfs.
rmtfs_dir = fetch_git("rmtfs")
generate_qmi(qmic, rmtfs_dir, ["qmi_rmtfs"])
program("rmtfs", rmtfs_dir, ["qmi_rmtfs.c", "rmtfs.c", "rproc.c", "sharedmem.c", "storage.c", "util.c"], ["-I", ROOT / "tools"])

# tqftpserv is built without the optional xz and zstd decompressors.
tqftpserv_dir = fetch_git("tqftpserv")
program("tqftpserv", tqftpserv_dir, ["translate.c", "tqftpserv.c"], [])

# The generated QMI files stay out of the repository by building from a copy.
ta_dir = SRC / "ta-service"
shutil.rmtree(ta_dir, ignore_errors=True)
shutil.copytree(ROOT / "tools/ta-service", ta_dir)
generate_qmi(qmic, ta_dir, ["qmi_ta227", "qmi_ta228", "qmi_svc229"])
program("ta-service", ta_dir, ["ta-service.c", "qmi_ta227.c", "qmi_ta228.c", "qmi_svc229.c"], ["-Wall", "-Wextra", "-Werror"])
program("mlog-service", ROOT / "tools", ["mlog-service.c"], ["-Wall", "-Wextra", "-Werror"])
run(CC + ["-Wall", "-Wextra", "-Werror", "-o", OUT / "lpfind", ROOT / "tools/lpfind.c"])

files = {}
for path, sha256 in APKS.items():
	with tarfile.open(fileobj=io.BytesIO(download(ALPINE + path, sha256))) as apk:
		for member in apk.getmembers():
			# Names starting with a dot are the apk's own metadata.
			if not member.name.startswith("."):
				files[member.name] = (member, apk.extractfile(member).read() if member.isreg() else None)
# busybox udhcpc needs this script to configure the interface; the initramfs takes only busybox and the loader from the minirootfs build_initramfs.py has checked.
with tarfile.open(ROOT / "build/initramfs/minirootfs.tar.gz") as minirootfs:
	member = tarfile.TarInfo("usr/share/udhcpc/default.script")
	member.mode = 0o755
	files[member.name] = (member, minirootfs.extractfile("./usr/share/udhcpc/default.script").read())
for path, sha256 in FIRMWARE.items():
	member = tarfile.TarInfo("lib/firmware/" + path)
	member.mode = 0o644
	files[member.name] = (member, download(FIRMWARE_URL + path, sha256))
for name in ("rmtfs", "tqftpserv", "ta-service", "mlog-service", "lpfind"):
	member = tarfile.TarInfo("usr/bin/" + name)
	member.mode = 0o755
	files[member.name] = (member, (OUT / name).read_bytes())

raw = io.BytesIO()
with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
	for name in sorted(files):
		member, data = files[name]
		member.mtime, member.uid, member.gid, member.uname, member.gname = 0, 0, 0, "", ""
		if data is not None:
			member.size = len(data)
			member.type = tarfile.REGTYPE
		tar.addfile(member, io.BytesIO(data) if data is not None else None)
BUILD.mkdir(parents=True, exist_ok=True)
(BUILD / "tools.tar.gz").write_bytes(gzip.compress(raw.getvalue(), mtime=0))
