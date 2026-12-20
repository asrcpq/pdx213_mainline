#!/usr/bin/env python3
"""Extract build/tools.tar.gz into the root of the initramfs that is running on the phone."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "initramfs"))
import pdxchan

status, output = pdxchan.exec_(["tar", "-xzf", "-", "-C", "/"], (ROOT / "build/tools.tar.gz").read_bytes())
sys.stdout.buffer.write(output)
sys.exit(status)
