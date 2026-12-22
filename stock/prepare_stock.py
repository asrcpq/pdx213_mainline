#!/usr/bin/env python3
"""Extract every partition in stock/firmware/ into build/stock/raw/*.img."""
import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"
RAW = BUILD / "raw"
EXTRACT = BUILD / "extract"

xf_unsparse = include(__file__, "xf-unsparse.py")

def find_firmware_zip():
	for zip_path in sorted((ROOT / "stock/firmware").rglob("*.zip")):
		with zipfile.ZipFile(zip_path) as zip_file:
			if any(name.endswith(".sin") for name in zip_file.namelist()):
				return zip_path
	raise SystemExit("no firmware zip with .sin parts found in stock/firmware/")

def part_name(sin_name):
	return sin_name.rpartition("/")[2].split("_X-FLASH-ALL")[0]

RAW.mkdir(parents=True, exist_ok=True)
EXTRACT.mkdir(exist_ok=True)
with zipfile.ZipFile(find_firmware_zip()) as zip_file:
	sin_names = [name for name in zip_file.namelist() if name.endswith(".sin")]
	for sin_name in sin_names:
		name = part_name(sin_name)
		work = EXTRACT / name
		work.mkdir()
		with zip_file.open(sin_name) as sin:
			with tarfile.open(fileobj=sin) as tar:
				tar.extractall(work, filter="data")
for work in sorted(EXTRACT.iterdir()):
	name = work.name
	parts = sorted(p for p in work.iterdir() if re.fullmatch(r"\d{3}", p.suffix[1:]))
	if parts:
		with open(RAW / f"{name}.img", "wb") as out:
			xf_unsparse.unsparse(out, parts)
	else:
		print(f"{name}: no data chunks, skipped")
	shutil.rmtree(work)
EXTRACT.rmdir()
subprocess.run("sha256sum *.img > SHA256SUMS", shell=True, cwd=RAW, check=True)
