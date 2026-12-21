#!/usr/bin/env python3
"""Connect the phone to a Wi-Fi network after bringup.py and print the IPv4 address of wlan0.
usage: wifi.py WIFI_TXT
WIFI_TXT has the lines ssid=NAME and psk=PASSWORD."""
import re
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

def address():
	status, output = pdxchan.exec_(["ip", "-4", "-o", "addr", "show", "dev", "wlan0"])
	found = re.search(rb"inet (\d+\.\d+\.\d+\.\d+)/", output)
	return found and found[1].decode()

def ensure(wifi_txt):
	"""Returns the IPv4 address of wlan0 once it is connected to the network in wifi_txt. Can be run again."""
	credentials = dict(line.split("=", 1) for line in Path(wifi_txt).read_text().split())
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
	return address()

if __name__ == "__main__":
	print(ensure(sys.argv[1]))
