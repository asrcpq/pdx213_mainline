#!/usr/bin/env python3
"""Measure the time to the modem crash at fixed Wi-Fi read speeds.
usage: load_sweep.py WIFI_TXT
Empties the starved state with a crash at full speed, then runs rounds of 4096, 2048, ..., 1 KB/s until stopped and writes one JSON per run next to this script, named by the epoch of the run start.
This host must be on the same network as the phone."""
import itertools
import json
import re
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "initramfs"))
import pdxchan

PORT = 5001
STALL = 10
CONNECT_WAIT = 60
SPEEDS = [1 << n for n in range(12, -1, -1)]

wifi = include(__file__, "../../../tools/wifi.py")

def phone(command):
	status, output = pdxchan.exec_(["sh", "-c", command])
	if status:
		sys.exit(f"{command}: exit {status}")
	return output.decode()

def uptime():
	return float(phone("cat /proc/uptime").split()[0])

def run(host, limit):
	"""Reads zeros from the phone at limit KB/s (full speed if None) until the connection breaks."""
	phone(f"killall nc; nc -l -p {PORT} -e cat /dev/zero > /dev/null 2>&1 < /dev/null &")
	time.sleep(1)
	begin = time.time()
	while True:
		attempt = time.time()
		try:
			sock = socket.create_connection((host, PORT), timeout=1)
			break
		except OSError:
			if time.time() - begin >= CONNECT_WAIT:
				raise
			time.sleep(max(0, attempt + 1 - time.time()))
	sock.settimeout(STALL)
	start = time.time()
	start_uptime = uptime()
	total = 0
	size = (limit << 10) // 10 if limit else 1 << 20
	try:
		while True:
			chunk = sock.recv(size)
			if not chunk:
				ended = "closed by the phone"
				break
			total += len(chunk)
			if limit:
				time.sleep(max(0, start + total / (limit << 10) - time.time()))
	except OSError as error:
		ended = repr(error)
	sock.close()
	return {"limit_kbps": limit, "connect_wait": start - begin, "start": start, "end": time.time(), "bytes": total, "ended": ended, "start_uptime": start_uptime}

def crash_line(start_uptime):
	"""The last fatal error line in the phone's kernel log if it is newer than start_uptime, with its uptime."""
	lines = phone("dmesg | grep 'fatal error received'; true").splitlines()
	if lines:
		stamp = float(re.match(r"\[\s*([\d.]+)\]", lines[-1])[1])
		if stamp > start_uptime:
			return lines[-1], stamp
	return None, None

def measure(wifi_txt, host, limit, label):
	"""Runs one test, logs in again after the crash, and returns the new address of wlan0 with the record."""
	print(f"{label}: {limit or 'full'} KB/s", flush=True)
	result = run(host, limit)
	print("crashed, resuming", flush=True)
	host = wifi.ensure(wifi_txt)
	if not host:
		sys.exit("no address on wlan0")
	result["crash_line"], result["crash_uptime"] = crash_line(result["start_uptime"])
	if result["crash_uptime"]:
		result["crash_after"] = result["crash_uptime"] - result["start_uptime"]
	print(f"crash after {result.get('crash_after')} s, {result['bytes']} bytes", flush=True)
	return host, result

def main(wifi_txt):
	host = wifi.ensure(wifi_txt)
	if not host:
		sys.exit("no address on wlan0")
	kernel = phone("uname -r").strip()
	host, result = measure(wifi_txt, host, None, "warm-up")
	if not result["crash_line"]:
		sys.exit("no modem crash in the phone's kernel log")
	for number in itertools.count(1):
		for limit in SPEEDS:
			host, result = measure(wifi_txt, host, limit, f"round {number}")
			result.update(round=number, kernel=kernel)
			(Path(__file__).parent / f"{int(result['start'])}.json").write_text(json.dumps(result, indent="\t") + "\n")
			if not result["crash_line"]:
				sys.exit("no modem crash in the phone's kernel log")

if __name__ == "__main__":
	main(sys.argv[1])
