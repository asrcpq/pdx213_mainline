#!/usr/bin/env python3
"""Measure the time to the modem crash at fixed Wi-Fi read speeds.
usage: load_sweep.py WIFI_TXT
Empties the starved state with a crash at full speed, then runs rounds of 4096, 2048, ..., 1 KB/s until stopped and writes one JSON per run next to this script, named by the epoch of the run start.
A run ends at the first modem crash that the phone's kernel log shows after the start of the run, polled over the USB link. A broken Wi-Fi connection does not end a run.
This host must be on the same network as the phone."""
import asyncio
import itertools
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "initramfs"))
import pdxchan

PORT = 5001
STALL = 10
CONNECT_WAIT = 60
POLL = 5
SPEEDS = [1 << n for n in range(12, -1, -1)]

wifi = include(__file__, "../../../tools/wifi.py")

def phone(command):
	status, output = pdxchan.exec_(["sh", "-c", command])
	if status:
		sys.exit(f"{command}: exit {status}")
	return output.decode()

def uptime():
	return float(phone("cat /proc/uptime").split()[0])

def crash_line(start_uptime):
	"""The last fatal error line in the phone's kernel log if it is newer than start_uptime, with its uptime."""
	lines = phone("dmesg | grep 'fatal error received'; true").splitlines()
	if lines:
		stamp = float(re.match(r"\[\s*([\d.]+)\]", lines[-1])[1])
		if stamp > start_uptime:
			return lines[-1], stamp
	return None, None

async def connect(host):
	"""Starts the server on the phone and connects to it, retrying every second for CONNECT_WAIT seconds."""
	await asyncio.to_thread(phone, f"killall nc; nc -l -p {PORT} -e cat /dev/zero > /dev/null 2>&1 < /dev/null &")
	await asyncio.sleep(1)
	begin = time.time()
	while True:
		attempt = time.time()
		try:
			return await asyncio.wait_for(asyncio.open_connection(host, PORT), 1)
		except OSError:
			if time.time() - begin >= CONNECT_WAIT:
				raise
			await asyncio.sleep(max(0, attempt + 1 - time.time()))

async def read(host, limit, stats, started):
	"""Reads zeros from the phone at limit KB/s (full speed if None) and connects again when the connection breaks."""
	size = (limit << 10) // 10 if limit else 1 << 20
	begin = time.time()
	while True:
		reader, writer = await connect(host)
		if not started.is_set():
			stats.update(connect_wait=time.time() - begin, start=time.time(), start_uptime=await asyncio.to_thread(uptime))
			started.set()
		connected = time.time()
		total = 0
		try:
			while chunk := await asyncio.wait_for(reader.read(size), STALL):
				total += len(chunk)
				stats["bytes"] += len(chunk)
				if limit:
					await asyncio.sleep(max(0, connected + total / (limit << 10) - time.time()))
		except OSError:
			pass
		finally:
			writer.close()
		stats["breaks"] += 1

async def watch(stats, started):
	await started.wait()
	while True:
		await asyncio.sleep(POLL)
		line, stamp = await asyncio.to_thread(crash_line, stats["start_uptime"])
		if line:
			return line, stamp

async def measure(wifi_txt, host, limit, label):
	"""Runs one test until the modem crashes, logs in again, and returns the new address of wlan0 with the record."""
	print(f"{label}: {limit or 'full'} KB/s", flush=True)
	stats = {"bytes": 0, "breaks": 0}
	started = asyncio.Event()
	reader = asyncio.create_task(read(host, limit, stats, started))
	watcher = asyncio.create_task(watch(stats, started))
	done, pending = await asyncio.wait({reader, watcher}, return_when=asyncio.FIRST_COMPLETED)
	for task in pending:
		task.cancel()
	if reader in done:
		reader.result()
	line, stamp = watcher.result()
	end = time.time()
	print("crashed, resuming", flush=True)
	host = await asyncio.to_thread(wifi.ensure, wifi_txt)
	if not host:
		sys.exit("no address on wlan0")
	result = {"limit_kbps": limit, **stats, "end": end, "crash_line": line, "crash_uptime": stamp, "crash_after": stamp - stats["start_uptime"]}
	print(f"crash after {result['crash_after']} s, {result['bytes']} bytes, {result['breaks']} breaks", flush=True)
	return host, result

async def main(wifi_txt):
	host = await asyncio.to_thread(wifi.ensure, wifi_txt)
	if not host:
		sys.exit("no address on wlan0")
	kernel = (await asyncio.to_thread(phone, "uname -r")).strip()
	host, _ = await measure(wifi_txt, host, None, "warm-up")
	for number in itertools.count(1):
		for limit in SPEEDS:
			host, result = await measure(wifi_txt, host, limit, f"round {number}")
			result.update(round=number, kernel=kernel)
			(Path(__file__).parent / f"{int(result['start'])}.json").write_text(json.dumps(result, indent="\t") + "\n")

if __name__ == "__main__":
	asyncio.run(main(sys.argv[1]))
