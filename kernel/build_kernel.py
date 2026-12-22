#!/usr/bin/env python3
"""Build Image.gz and the pdx213 device tree in build/kernel/src with pdx213.config."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KERNEL = ROOT / "build" / "kernel" / "src"
PROFILE = ROOT / "kernel/pdx213.config"

ENV = dict(
	os.environ,
	ARCH="arm64",
	LLVM="1",
	KBUILD_BUILD_USER="build",
	KBUILD_BUILD_HOST="build",
	KBUILD_BUILD_TIMESTAMP="Sun Jul 12 05:03:55 UTC 2026",
	SOURCE_DATE_EPOCH="1783832635",
)

def run(*cmd):
	print("+", " ".join(map(str, cmd)), flush=True)
	subprocess.run(cmd, cwd=KERNEL, env=ENV, check=True)

run("make", "tinyconfig")
run("scripts/kconfig/merge_config.sh", "-m", ".config", PROFILE)
run("make", "olddefconfig")

# Kconfig silently drops options whose dependencies are unmet, so check every profile line.
config = set((KERNEL / ".config").read_text().splitlines())
missing = [line for line in PROFILE.read_text().splitlines()
	if (line.endswith("=y") or line.endswith("is not set")) and line not in config]
if missing:
	sys.exit("Dropped from config: " + ", ".join(missing))

run("make", f"-j{os.cpu_count()}", "Image.gz", "dtbs")
