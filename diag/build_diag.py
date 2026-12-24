#!/usr/bin/env python3
"""Build build/diag/diag.tar.gz: diagd, the diag relay, to extract into the running initramfs on the phone.

Run by build.py in the toolchain image after tools/build_tools.py, whose qrtr checkout and libqrtr.a it links against.
"""
import gzip
import io
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/diag"
TOOLS = ROOT / "build/tools/src"
CC = [
	"clang", "--target=aarch64-linux-musl", "--sysroot=/opt/sysroot", "-fuse-ld=lld", "--rtlib=compiler-rt", "-unwindlib=none",
	"-Qunused-arguments", "-Os", "-s",
]

BUILD.mkdir(parents=True, exist_ok=True)
subprocess.run(CC + ["-Wall", "-Wextra", "-Werror", "-I", TOOLS / "qrtr/include", "-o", BUILD / "diagd", ROOT / "diag/diagd.c",
	TOOLS / "out/libqrtr.a", "-lpthread"], check=True)

raw = io.BytesIO()
with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
	data = (BUILD / "diagd").read_bytes()
	member = tarfile.TarInfo("usr/bin/diagd")
	member.mode, member.size = 0o755, len(data)
	tar.addfile(member, io.BytesIO(data))
(BUILD / "diag.tar.gz").write_bytes(gzip.compress(raw.getvalue(), mtime=0))
