#!/usr/bin/env python3
"""Build build/stock/xf-unsparse and extract every partition in stock/firmware/ into build/stock/raw/*.img."""
import re
import subprocess
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"
RAW = BUILD / "raw"

def find_firmware_zip():
	for zip_path in sorted((ROOT / "stock/firmware").rglob("*.zip")):
		with zipfile.ZipFile(zip_path) as zip_file:
			if any(name.endswith(".sin") for name in zip_file.namelist()):
				return zip_path
	raise SystemExit("no firmware zip with .sin parts found in stock/firmware/")

def part_name(sin_name):
	return sin_name.rpartition("/")[2].split("_X-FLASH-ALL")[0]

BUILD.mkdir(parents=True, exist_ok=True)
subprocess.run(["cc", "-O2", "-o", BUILD / "xf-unsparse", ROOT / "stock/xf-unsparse.c"], check=True)
RAW.mkdir(exist_ok=True)
tmp = BUILD / "extract"
tmp.mkdir(exist_ok=True)
with zipfile.ZipFile(find_firmware_zip()) as zip_file:
	sins = [name for name in zip_file.namelist() if name.endswith(".sin")]
	zip_file.extractall(tmp, sins)
for sin in sorted(tmp.glob("*.sin")):
	name = part_name(sin.name)
	work = tmp / f"x.{name}"
	work.mkdir()
	with tarfile.open(sin) as tar:
		tar.extractall(work, filter="data")
	parts = sorted(p for p in work.iterdir() if re.fullmatch(r"\d{3}", p.suffix[1:]))
	if parts:
		subprocess.run([BUILD / "xf-unsparse", RAW / f"{name}.img", *parts], check=True)
	else:
		print(f"{name}: no data chunks, skipped")
	for p in work.iterdir():
		p.unlink()
	work.rmdir()
	sin.unlink()
tmp.rmdir()
subprocess.run("sha256sum *.img > SHA256SUMS", shell=True, cwd=RAW, check=True)
