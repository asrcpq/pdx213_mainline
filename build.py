#!/usr/bin/env python3
"""Build build/boot/boot.img, the kernel with an initramfs that brings up the USB link for debugging, and build/tools/tools.tar.gz, the tools to upload to the running phone, build/diag/diag.tar.gz, the modem diag logger, and, if stock/firmware/ holds a dump, build/stock/boot-root.img, a Magisk-patched stock boot image. Needs Docker."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IMAGE = "pdx213-toolchain"

def run(*cmd):
	print("+", *cmd, flush=True)
	subprocess.run(cmd, check=True)

def in_image(script):
	run("docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}", "-v", f"{ROOT}:/work", IMAGE, "python3", script)

run("docker", "build", "-t", IMAGE, ROOT / "toolchain")
if not (ROOT / "build/kernel/src").exists():
	in_image("kernel/prepare_kernel.py")
in_image("kernel/build_kernel.py")
in_image("initramfs/build_initramfs.py")
in_image("tools/build_tools.py")
in_image("diag/build_diag.py")
in_image("boot/build_boot.py")
if (ROOT / "stock/firmware").exists():
	run(sys.executable, "stock/prepare_boot.py")
	run(sys.executable, "stock/build.py")
