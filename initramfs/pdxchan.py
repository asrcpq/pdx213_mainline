"""Client of the command server pdx1d on the phone, used as a module.
Every function connects to the phone over the USB link and returns (exit status, output bytes) of the phone command."""
import glob
import os
import secrets
import shlex
import socket
import sys
import time

# The phone's link-local address follows from the MAC 02:21:3b:00:00:02 that initramfs/gadget sets.
ADDR = "fe80::21:3bff:fe00:2"
PORT = 2213

def find_interface():
	"""The host's end of the link, found by the USB id and product name of the gadget (the interface name differs per host)."""
	for device in glob.glob("/sys/bus/usb/devices/*"):
		try:
			ids = [open(f"{device}/{name}").read().strip() for name in ("idVendor", "idProduct", "product")]
		except OSError:
			continue
		if ids == ["1d6b", "0104", "pdx213"]:
			interfaces = glob.glob(f"{device}/*/net/*")
			if interfaces:
				return os.path.basename(interfaces[0])
	raise OSError("phone interface not found")

def connect():
	sock = socket.socket(socket.AF_INET6)
	sock.settimeout(10)
	sock.connect((ADDR, PORT, 0, socket.if_nametoindex(find_interface())))
	sock.settimeout(None)
	return sock

def request(command, stdin=b"", timeout=None):
	"""Runs the shell command on the phone with stdin as its input. Closing the connection early kills the command."""
	marker = secrets.token_hex(16).encode()
	command = command.encode()
	deadline = None if timeout is None else time.time() + timeout
	sock = connect()
	try:
		sock.sendall(marker + b" %d %d\n" % (len(stdin), len(command)) + command + stdin)
		output = b""
		while True:
			if deadline is not None:
				remaining = deadline - time.time()
				if remaining <= 0:
					raise TimeoutError("request timeout")
				sock.settimeout(remaining)
			chunk = sock.recv(1 << 20)
			if not chunk:
				raise EOFError("connection closed before the command finished")
			output += chunk
			end = output[-100:]
			if end.endswith(b"\n") and marker in end:
				body, status = output.rsplit(marker, 1)
				return int(status), body
	finally:
		sock.close()

def exec_(argv, stdin=b"", timeout=None):
	return request(shlex.join(argv), stdin, timeout)

def put(path, data, mode=0o644):
	"""Writes data to path on the phone, creating the directory. The file appears only when complete."""
	quoted = shlex.quote(path)
	temporary = shlex.quote(path + ".pdx213-tmp")
	return request(f'mkdir -p "$(dirname {quoted})" && (umask 077 && cat > {temporary}) && chmod {mode:o} {temporary} && mv {temporary} {quoted}', data)

def get(path):
	return request(f"cat {shlex.quote(path)}")

if __name__ == "__main__":
	status, output = request(" ".join(sys.argv[1:]))
	sys.stdout.buffer.write(output)
	sys.exit(status)
