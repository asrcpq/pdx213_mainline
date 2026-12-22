#!/usr/bin/env python3
"""Download the pinned kernel source into build/kernel/src and apply the patches in kernel/."""
import subprocess
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/kernel"
# Commit of branch sm6350-7.1.y in https://github.com/sm6350-mainline/linux
COMMIT = "1a26210e52191273203726ffe94555306145d740"
URL = f"https://github.com/sm6350-mainline/linux/archive/{COMMIT}.tar.gz"

BUILD.mkdir(parents=True, exist_ok=True)
tarball = BUILD / f"linux-{COMMIT}.tar.gz"
if not tarball.exists():
	part = tarball.with_suffix(".part")
	urllib.request.urlretrieve(URL, part)
	part.rename(tarball)

kernel = BUILD / "src"
kernel.mkdir()
with tarfile.open(tarball) as tar:
	members = []
	for member in tar:
		# GitHub puts everything in one top-level directory; drop it.
		member.name = member.name.partition("/")[2]
		if member.name:
			members.append(member)
	tar.extractall(kernel, members, filter="data")
for patch in sorted((ROOT / "kernel").glob("*.patch")):
	subprocess.run(["git", "apply", "--directory", kernel.relative_to(ROOT), patch.relative_to(ROOT)], cwd=ROOT, check=True)
