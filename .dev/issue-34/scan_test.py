#!/usr/bin/env python3
"""Request Wi-Fi scans while not associated, with a diag capture.
usage: scan_test.py [INTERVAL [DURATION]]
Disconnects wlan0 with wpa_cli, then runs `wpa_cli scan` every INTERVAL seconds (default 5; 0 requests no scans) for
DURATION seconds (default 1200) or until the first modem fatal error. Writes the scan replies and the modem fatal error lines of the run to <start>.json
next to this script, named by the epoch of the run start, and the diagd records of the run to <start>.diag.gz.
The diag capture sets the modem message level to 0x1c (high, error, fatal) after connecting and after each modem start.
diagd must be running on the phone."""
import gzip
import json
import re
import struct
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "initramfs"))
sys.path.insert(0, str(ROOT / "diag"))
import diag
import pdxchan

LEVEL = 0x1C

def phone(command):
	status, output = pdxchan.exec_(["sh", "-c", command])
	if status:
		sys.exit(f"{command}: exit {status}")
	return output.decode()

def capture(path, stop):
	"""Writes every diagd record to path; sets the message level again when the modem sends its feature mask."""
	client = diag.Diag()
	client.set_msg_level(LEVEL)
	with gzip.open(path, "wb") as out:
		while not stop.is_set():
			rec = client.record(1)
			if rec is None:
				continue
			t, base, channel, direction, payload = rec
			out.write(diag.HEADER.pack(int(t * 1e9), base, channel, direction, len(payload)) + payload)
			if base == diag.MODEM and channel == diag.CNTL and direction == diag.FROM_REMOTE and payload[:4] == struct.pack("<I", 8):
				client.set_msg_level(LEVEL)
	client.close()

def main(interval=5, duration=1200):
	start = time.time()
	stop = threading.Event()
	capturer = threading.Thread(target=capture, args=(Path(__file__).parent / f"{int(start)}.diag.gz", stop))
	capturer.start()
	phone("wpa_cli disconnect")
	start_uptime = float(phone("cat /proc/uptime").split()[0])
	scans, crashes = [], []
	try:
		while time.time() - start < duration and not crashes:
			if interval:
				output = phone("cut -d' ' -f1 /proc/uptime; wpa_cli scan | tail -1").split()
				scans.append([float(output[0]), output[1]])
			time.sleep(interval or 5)
			crashes = [line for line in phone("dmesg | grep 'fatal error received'; true").splitlines()
				if float(re.match(r"\[\s*([\d.]+)\]", line)[1]) > start_uptime]
	except KeyboardInterrupt:
		pass
	time.sleep(5)
	stop.set()
	capturer.join()
	result = {"start": start, "start_uptime": start_uptime, "end_uptime": float(phone("cat /proc/uptime").split()[0]),
		"kernel": phone("uname -r").strip(), "interval": interval, "scans": scans, "crashes": crashes}
	(Path(__file__).parent / f"{int(start)}.json").write_text(json.dumps(result, indent="\t") + "\n")

if __name__ == "__main__":
	main(*map(float, sys.argv[1:]))
