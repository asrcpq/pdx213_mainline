#!/usr/bin/env python3
"""Load the phone's Wi-Fi link until the connection breaks.
usage: load_test.py WIFI_TXT
Connects the phone with wifi.py, starts a server on the phone that sends zeros, and reads them from this host until the connection breaks or no data arrives for STALL seconds.
This host must be on the same network as the phone."""
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "initramfs"))
import pdxchan

PORT = 5001
STALL = 10

wifi = include(__file__, "wifi.py")

def main(wifi_txt):
	host = wifi.ensure(wifi_txt)
	if not host:
		sys.exit("no address on wlan0")
	pdxchan.exec_(["sh", "-c", f"killall nc; nc -l -p {PORT} -e cat /dev/zero > /dev/null 2>&1 < /dev/null &"])
	time.sleep(1)
	print(f"reading zeros from {host}:{PORT}", flush=True)
	sock = socket.create_connection((host, PORT), timeout=STALL)
	start = last = time.time()
	total = bad = 0
	try:
		while True:
			chunk = sock.recv(1 << 20)
			if not chunk:
				reason = "closed by the phone"
				break
			total += len(chunk)
			bad += bool(chunk.strip(b"\0"))
			now = time.time()
			if now - last >= 10:
				print(f"{now - start:.0f} s {total >> 20} MiB", flush=True)
				last = now
	except OSError as error:
		reason = repr(error)
	print(f"broken after {time.time() - start:.1f} s and {total} bytes, {bad} chunks with non-zero data: {reason}")

if __name__ == "__main__":
	main(sys.argv[1])
