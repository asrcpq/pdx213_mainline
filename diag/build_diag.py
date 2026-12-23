#!/usr/bin/env python3
"""Build build/diag/diag.tar.gz: diaglog against libqrtr from linux-msm/qrtr, to extract into the running initramfs on the phone.

Run by build.py in the toolchain image.
"""
import gzip
import io
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/diag"
SRC = BUILD / "src"
GIT = {
	"qrtr": ("https://github.com/linux-msm/qrtr", "29e36ae164389580a0f8ea7a7fdb728140ae978d"),
}
CC = [
	"clang", "--target=aarch64-linux-musl", "--sysroot=/opt/sysroot", "-fuse-ld=lld", "--rtlib=compiler-rt", "-unwindlib=none",
	"-Qunused-arguments", "-Os", "-s",
]

def run(cmd, **kwargs):
	subprocess.run(cmd, check=True, **kwargs)

def fetch_git(name):
	url, commit = GIT[name]
	path = SRC / name
	if not path.exists() or subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() != commit:
		shutil.rmtree(path, ignore_errors=True)
		path.mkdir(parents=True)
		run(["git", "init", "-q", path])
		run(["git", "-C", path, "fetch", "-q", "--depth", "1", url, commit])
	run(["git", "-C", path, "checkout", "-q", "-f", commit])
	run(["git", "-C", path, "clean", "-q", "-fdx"])
	return path

shutil.rmtree(SRC / "out", ignore_errors=True)
OUT = SRC / "out"
OUT.mkdir(parents=True)

qrtr_dir = fetch_git("qrtr")
objects = []
for name in ("logging", "qrtr"):
	run(CC + ["-I", qrtr_dir / "include", "-c", qrtr_dir / "lib" / f"{name}.c", "-o", OUT / f"qrtr-{name}.o"])
	objects.append(OUT / f"qrtr-{name}.o")
libqrtr = OUT / "libqrtr.a"
run(["llvm-ar", "rcs", libqrtr] + objects)

run(CC + ["-Wall", "-Wextra", "-Werror", "-I", qrtr_dir / "include", "-o", OUT / "diaglog", ROOT / "diag/diaglog.c", libqrtr, "-lpthread"])

raw = io.BytesIO()
with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
	data = (OUT / "diaglog").read_bytes()
	member = tarfile.TarInfo("usr/bin/diaglog")
	member.mode, member.size = 0o755, len(data)
	tar.addfile(member, io.BytesIO(data))
BUILD.mkdir(parents=True, exist_ok=True)
(BUILD / "diag.tar.gz").write_bytes(gzip.compress(raw.getvalue(), mtime=0))
