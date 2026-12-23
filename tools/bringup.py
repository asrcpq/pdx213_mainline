#!/usr/bin/env python3
"""Upload build/tools/tools.tar.gz to the initramfs that is running on the phone and bring up the modem with it.
usage: bringup.py
tools/ipa_fw has the IPA firmware, copied from /firmware of the vendor_a partition in the stock firmware 62.1.A.1.431 (XQ-BT44).
Wi-Fi association is done by wifi.py afterwards."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "initramfs"))
import pdxchan

def check(result):
	status, output = result
	sys.stdout.buffer.write(output)
	if status:
		sys.exit(status)

check(pdxchan.exec_(["tar", "-xzf", "-", "-C", "/"], (ROOT / "build/tools/tools.tar.gz").read_bytes()))
check(pdxchan.exec_(["mkdir", "-p", "/tmp/ipa"]))
for name in ["mdt", "b00", "b01", "b02", "b03", "b04"]:
	check(pdxchan.put(f"/tmp/ipa/lagoon_ipa_fws.{name}", (ROOT / f"tools/ipa_fw/lagoon_ipa_fws.{name}").read_bytes(), 0o644))
check(pdxchan.put("/tmp/common.sh", (ROOT / "tools/common.sh").read_bytes(), 0o644))
check(pdxchan.put("/tmp/bringup.sh", (ROOT / "tools/bringup.sh").read_bytes(), 0o755))
check(pdxchan.exec_(["sh", "/tmp/bringup.sh"], timeout=300))
