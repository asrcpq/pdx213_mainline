#!/usr/bin/env python3
"""Connect the phone to a Wi-Fi network after bringup.py.
usage: wifi.py WIFI_TXT
WIFI_TXT has the lines ssid=NAME and psk=PASSWORD."""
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

credentials = dict(line.split("=", 1) for line in Path(sys.argv[1]).read_text().split())
config = f"""ctrl_interface=/var/run/wpa_supplicant
network={{
ssid="{credentials["ssid"]}"
psk="{credentials["psk"]}"
key_mgmt=WPA-PSK
}}
"""
check(pdxchan.put("/etc/wpa_supplicant/wpa_supplicant.conf", config.encode(), 0o600))
check(pdxchan.put("/tmp/common.sh", (ROOT / "tools/common.sh").read_bytes(), 0o644))
check(pdxchan.put("/tmp/wifi.sh", (ROOT / "tools/wifi.sh").read_bytes(), 0o755))
check(pdxchan.exec_(["sh", "/tmp/wifi.sh"], timeout=300))
