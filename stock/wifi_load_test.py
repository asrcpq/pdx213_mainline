#!/usr/bin/env python3
"""usage: wifi_load_test.py [adb-serial]
Serves /dev/zero from the phone's wlan0, reads it over Wi-Fi, and logs bytes transferred per interval until
the connection breaks or Ctrl-C. Writes the series to .dev/issue-26/<start>.json. The phone must be on the
same network as this host."""
import json
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

PORT = 5001
INTERVAL = 1
BUSYBOX = "/data/adb/magisk/busybox"
OUT = Path(__file__).resolve().parents[1] / ".dev/issue-26"

def main(serial):
	adb = ["adb"] + (["-s", serial] if serial else [])
	def su(command):
		return subprocess.run(adb + ["shell", "su", "-c", command], capture_output=True, text=True).stdout
	kernel = su("uname -r").strip()
	address = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", su("ip -4 -o addr show dev wlan0"))
	if not address:
		sys.exit("no address on wlan0")
	host = address[1]
	print(f"kernel {kernel}, phone {host}", flush=True)
	server = subprocess.Popen(adb + ["shell", "su", "-c", f"{BUSYBOX} nc -l -p {PORT} -e {BUSYBOX} cat /dev/zero"], stderr=subprocess.PIPE, text=True)
	sock = None
	for _ in range(10):
		time.sleep(1)
		if server.poll() is not None:
			sys.exit(f"server exited: {server.stderr.read().strip()}")
		try:
			sock = socket.create_connection((host, PORT))
			break
		except OSError:
			pass
	if sock is None:
		server.terminate()
		sys.exit(f"could not connect to {host}:{PORT}")

	total = 0
	stop = threading.Event()
	samples = []
	start = time.time()
	def sample():
		previous = 0
		while not stop.wait(INTERVAL):
			now = total
			samples.append([round(time.time() - start, 3), now])
			print(f"{samples[-1][0]:8.1f} s  {(now - previous) / INTERVAL / (1 << 20):7.1f} MiB/s", flush=True)
			previous = now
	sampler = threading.Thread(target=sample, daemon=True)
	sampler.start()

	reason = "connection lost"
	try:
		while chunk := sock.recv(1 << 20):
			total += len(chunk)
	except KeyboardInterrupt:
		reason = "interrupted"
	except OSError:
		pass
	finally:
		stop.set()
		sampler.join()
		sock.close()
		server.terminate()
	elapsed = time.time() - start
	OUT.mkdir(parents=True, exist_ok=True)
	record = {"start": start, "kernel": kernel, "phone": host, "interval": INTERVAL, "reason": reason, "elapsed": elapsed, "bytes": total, "samples": samples}
	(OUT / f"{int(start)}.json").write_text(json.dumps(record, indent="\t") + "\n")
	print(f"{reason} after {elapsed:.1f} s, {total} bytes", flush=True)

if __name__ == "__main__":
	main(sys.argv[1] if len(sys.argv) > 1 else None)
