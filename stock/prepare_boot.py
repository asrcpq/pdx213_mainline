#!/usr/bin/env python3
"""Extract the boot partition from a Sony firmware dump placed in stock/firmware/ (gitignored, as obtained
from XperiFirm) into build/stock/boot.img. Pure Python, runs on the host: no toolchain needed."""
import importlib.util
import re
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/stock"

spec = importlib.util.spec_from_file_location("xf_unsparse", ROOT / "stock/xf-unsparse.py")
xf_unsparse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xf_unsparse)

def part_name(sin_name):
	return sin_name.rpartition("/")[2].split("_X-FLASH-ALL")[0]

def find_boot_sin():
	for zip_path in sorted((ROOT / "stock/firmware").rglob("*.zip")):
		with zipfile.ZipFile(zip_path) as zip_file:
			sin_name = next((name for name in zip_file.namelist() if name.endswith(".sin") and part_name(name) == "boot"), None)
			if sin_name is not None:
				return zip_path, sin_name
	raise SystemExit("no boot.*.sin found in stock/firmware/")

BUILD.mkdir(parents=True, exist_ok=True)
zip_path, sin_name = find_boot_sin()
work = BUILD / "extract"
work.mkdir(exist_ok=True)
with zipfile.ZipFile(zip_path) as zip_file:
	with zip_file.open(sin_name) as sin:
		with tarfile.open(fileobj=sin) as tar:
			tar.extractall(work, filter="data")
parts = sorted(p for p in work.iterdir() if re.fullmatch(r"\d{3}", p.suffix[1:]))
if not parts:
	sys.exit("boot.*.sin has no data chunks")
with open(BUILD / "boot.img", "wb") as out:
	xf_unsparse.unsparse(out, parts)
shutil.rmtree(work)
