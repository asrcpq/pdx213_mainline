#!/usr/bin/env python3
"""Client of diagd, the diag relay on the phone (diag/diagd.c).

usage: diag.py [-s SOCK] capture FILE       append every record from diagd to FILE until interrupted
       diag.py decode FILE QDB              print the modem messages, logs and events of a capture as TSV

Without -s the client connects to the phone over the USB link (port 2214); -s connects to a unix socket that relays to
it. Every connection receives every record, so log with one connection and send commands with another.
Records: [u64 CLOCK_BOOTTIME ns][u16 instance base][u8 channel][u8 dir][u32 length][payload]. The payload is the QRTR
datagram; diag packets in it are framed as 7e 01 <u16 length> <packet> 7e.
QDB is the message database of the modem firmware, /mnt/modem/image/bitra/qdsp6m.qdb on the phone."""
import re
import socket
import struct
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "initramfs"))
import pdxchan

PORT = 2214
CNTL, CMD, DATA = 0, 1, 2
FROM_REMOTE, TO_REMOTE = 0, 1
MODEM = 0
HEADER = struct.Struct("<QHBBI")

# SSID ranges of the stock kernel (Sony OSS 62.1.A.1.431, include/linux/diagchar.h).
SSID_RANGES = [
	(0, 134), (500, 506), (1000, 1007), (2000, 2008), (3000, 3014), (4000, 4010), (4500, 4584), (4600, 4616),
	(5000, 5036), (5500, 5517), (6000, 6081), (6500, 6521), (7000, 7003), (7100, 7111), (7200, 7201), (8000, 8000),
	(8500, 8532), (9000, 9008), (9500, 9521), (10200, 10210), (10251, 10255), (10300, 10300), (10350, 10377),
	(10400, 10416), (10500, 10505), (10600, 10620), (0xc000, 0xc063),
]
# CNTL message types and mask status values (stock kernel drivers/char/diag/diagfwd_cntl.h, diag_masks.c).
CNTL_LOG_MASK, CNTL_EVENT_MASK, CNTL_MSG_MASK = 9, 10, 11
MASK_ALL_DISABLED, MASK_ALL_ENABLED = 1, 2
# Error replies: the code followed by the rejected request.
ERRORS = {0x13: "bad command", 0x14: "bad parameters", 0x15: "bad length", 0x18: "bad mode"}


class DiagError(Exception):
	pass


def frames(payload):
	"""The diag packets in one DATA or CMD datagram."""
	out, off = [], 0
	while off + 5 <= len(payload) and payload[off] == 0x7E and payload[off + 1] == 1:
		n = int.from_bytes(payload[off + 2:off + 4], "little")
		out.append(payload[off + 4:off + 4 + n])
		off += 5 + n
	return out


def read_records(data):
	off = 0
	while off + HEADER.size <= len(data):
		ns, base, channel, direction, n = HEADER.unpack_from(data, off)
		yield ns / 1e9, base, channel, direction, data[off + HEADER.size:off + HEADER.size + n]
		off += HEADER.size + n


class Diag:
	def __init__(self, sock_path=None):
		if sock_path:
			self.sock = socket.socket(socket.AF_UNIX)
			self.sock.connect(sock_path)
		else:
			self.sock = socket.socket(socket.AF_INET6)
			self.sock.connect((pdxchan.ADDR, PORT, 0, socket.if_nametoindex(pdxchan.find_interface())))
		self.buf = b""

	def close(self):
		self.sock.close()

	def record(self, timeout=None):
		"""The next record (t, base, channel, dir, payload), or None after timeout seconds."""
		deadline = None if timeout is None else time.time() + timeout
		while len(self.buf) < HEADER.size or len(self.buf) < HEADER.size + HEADER.unpack_from(self.buf)[4]:
			if deadline is not None:
				if time.time() >= deadline:
					return None
				self.sock.settimeout(deadline - time.time())
			try:
				chunk = self.sock.recv(1 << 16)
			except socket.timeout:
				return None
			if not chunk:
				raise EOFError("diagd closed the connection")
			self.buf += chunk
		rec = next(read_records(self.buf))
		self.buf = self.buf[HEADER.size + len(rec[4]):]
		return rec

	def send(self, channel, payload, base=MODEM):
		self.sock.sendall(HEADER.pack(0, base, channel, TO_REMOTE, len(payload)) + payload)

	def cntl(self, msg_type, body, base=MODEM):
		self.send(CNTL, struct.pack("<II", msg_type, len(body)) + body, base)

	def request(self, packet, base=MODEM, timeout=2):
		"""Sends a command and returns its response packet. Other records arriving meanwhile are dropped."""
		key = packet[:4] if packet[0] in (0x4B, 0x80) else packet[:1]
		self.send(CMD, packet, base)
		deadline = time.time() + timeout
		while (rec := self.record(max(0, deadline - time.time()))) is not None:
			if rec[1] != base or rec[2] != CMD or rec[3] != FROM_REMOTE:
				continue
			for rsp in frames(rec[4]):
				if rsp[:len(key)] == key:
					return rsp
				if rsp[0] in ERRORS and rsp[1:1 + len(key)] == key:
					raise DiagError(ERRORS[rsp[0]])
		raise TimeoutError("no response to " + packet[:4].hex())

	def version(self):
		return self.request(b"\x7c")[12:].split(b"\0")[0].decode()

	def set_msg_level(self, level, ranges=SSID_RANGES, base=MODEM):
		"""Sets the message level byte (0x1f all, 0 none) for every SSID in ranges."""
		for first, last in ranges:
			self.cntl(CNTL_MSG_MASK, struct.pack("<BBBHHII", 1, MASK_ALL_ENABLED, 0, first, last, 1, level * 0x01010101), base)

	def set_logs(self, on=True, base=MODEM):
		self.cntl(CNTL_LOG_MASK, struct.pack("<BBBII", 1, MASK_ALL_ENABLED if on else MASK_ALL_DISABLED, 0, 0, 0), base)

	def set_events(self, on=True, base=MODEM):
		self.cntl(CNTL_EVENT_MASK, struct.pack("<BBBI", 1, MASK_ALL_ENABLED if on else MASK_ALL_DISABLED, int(on), 0), base)

	def nv_read(self, item, base=MODEM):
		"""Legacy NV read (0x26): returns the 128 data bytes, raises DiagError on a nonzero status."""
		rsp = self.request(struct.pack("<BH128sH", 0x26, item, b"", 0), base)
		status = struct.unpack_from("<H", rsp, 131)[0]
		if status:
			raise DiagError(f"nv status {status}")
		return rsp[3:131]


class Efs:
	"""Read-only EFS2 (subsystem 0x13) on the modem."""
	OPEN, CLOSE, READ, OPENDIR, READDIR, CLOSEDIR, STAT, GET = 2, 3, 4, 11, 12, 13, 15, 39
	CHUNK = 1024

	def __init__(self, diag):
		self.diag = diag

	def call(self, op, body):
		rsp = self.diag.request(bytes([0x4B, 0x13, op, 0]) + body)
		return rsp[4:]

	def check(self, errno, path):
		if errno:
			raise OSError(errno, "EFS error", path)

	def stat(self, path):
		errno, mode, size, nlink, _, mtime = struct.unpack_from("<iIiiII", self.call(self.STAT, path.encode() + b"\0"))
		self.check(errno, path)
		return {"mode": mode, "size": size, "nlink": nlink, "mtime": mtime}

	def listdir(self, path):
		"""[(name, type, mode, size)]; type 0 file, 1 directory, 15 item file."""
		dirp, errno = struct.unpack_from("<Ii", self.call(self.OPENDIR, path.encode() + b"\0"))
		self.check(errno, path)
		entries = []
		try:
			for seq in range(1, 1 << 16):
				rsp = self.call(self.READDIR, struct.pack("<II", dirp, seq))
				_, _, errno, kind, mode, size = struct.unpack_from("<IIiiIi", rsp)
				name = rsp[36:].split(b"\0")[0].decode(errors="replace")
				self.check(errno, path)
				if not name:
					break
				entries.append((name, kind, mode, size))
		finally:
			self.call(self.CLOSEDIR, struct.pack("<I", dirp))
		return entries

	def read(self, path):
		fd, errno = struct.unpack_from("<ii", self.call(self.OPEN, struct.pack("<ii", 0, 0) + path.encode() + b"\0"))
		self.check(errno, path)
		data = b""
		try:
			while True:
				rsp = self.call(self.READ, struct.pack("<iII", fd, self.CHUNK, len(data)))
				_, _, n, errno = struct.unpack_from("<iIii", rsp)
				self.check(errno, path)
				data += rsp[16:16 + n]
				if n < self.CHUNK:
					return data
		finally:
			self.call(self.CLOSE, struct.pack("<i", fd))

	def get_item(self, path, size):
		"""An item file (type 15). size must be the item's size from listdir."""
		rsp = self.call(self.GET, struct.pack("<iiH", size, len(path) + 1, 1) + path.encode() + b"\0")
		n, errno = struct.unpack_from("<ii", rsp)
		self.check(errno, path)
		return rsp[10:10 + n]


class MessageDB:
	"""QShrink4 message database: index -> (ssid, line, file, format)."""

	def __init__(self, path):
		text = zlib.decompress(Path(path).read_bytes()[0x40:]).decode(errors="replace")
		self.entries = {}
		for line in text.splitlines():
			fields = line.split(":", 5)
			if len(fields) == 6 and fields[0].isdigit() and fields[2].isdigit() and fields[3].isdigit():
				self.entries[int(fields[0])] = (int(fields[2]), int(fields[3]), fields[4], fields[5])


def printf(fmt, args):
	args = iter(args)

	def one(m):
		spec = m.group(0)
		if spec == "%%":
			return "%"
		v = next(args, None)
		if v is None:
			return spec
		kind = spec[-1]
		if kind in "di":
			return str(v - (1 << 32) if v >= 1 << 31 else v)
		if kind in "xXp":
			return f"{v:#x}" if kind == "p" else f"{v:x}"
		if kind == "c":
			return chr(v & 0xFF)
		if kind == "s":
			return "<s>"
		return str(v)

	return re.sub(r"%[-+ #0-9.]*(?:hh|h|ll|l|z)?[diouxXcspu%]", one, fmt)


def decode(packet, db):
	"""(kind, ssid, source, text) for one DATA packet, or None for kinds not decoded. source is file:line for messages,
	the code for logs and the id for events."""
	if packet[:1] == b"\x98":
		packet = packet[4:]
	kind = packet[0] if packet else None
	if kind == 0x79 and len(packet) >= 20:
		n = packet[2]
		line, ssid = struct.unpack_from("<HH", packet, 12)
		args = struct.unpack_from(f"<{n}I", packet, 20)
		fmt, file = (packet[20 + 4 * n:].split(b"\0") + [b""])[:2]
		return "msg", ssid, f"{file.decode(errors='replace')}:{line}", printf(fmt.decode(errors="replace"), args)
	if kind == 0x99 and len(packet) >= 18:
		width, n = packet[2] >> 4, packet[2] & 0xF
		index = struct.unpack_from("<I", packet, 12)[0]
		args = [int.from_bytes(packet[18 + i * width:18 + (i + 1) * width], "little", signed=0 < width < 4) & 0xFFFFFFFF
			for i in range(n)] if width else []
		if index not in db.entries:
			return "qsr", None, "", f"index {index} args {args}"
		ssid, line, file, fmt = db.entries[index]
		return "qsr", ssid, f"{file}:{line}", printf(fmt, args)
	if kind == 0x92 and len(packet) >= 24:
		line, ssid, _, hash_ = struct.unpack_from("<HHII", packet, 12)
		return "hashed", ssid, f"?:{line}", f"hash {hash_:#x}"
	if kind == 0x10 and len(packet) >= 16:
		length, code = struct.unpack_from("<HH", packet, 4)
		return "log", "", f"{code:#06x}", packet[16:4 + length].hex()
	if kind == 0x60 and len(packet) >= 5:
		return "event", "", str(struct.unpack_from("<H", packet, 3)[0] & 0xFFF), packet[3:].hex()
	return None


def main(args):
	sock_path = None
	if args[:1] == ["-s"]:
		sock_path, args = args[1], args[2:]
	if args[:1] == ["capture"] and len(args) == 2:
		diag = Diag(sock_path)
		with open(args[1], "ab") as out:
			while chunk := diag.sock.recv(1 << 16):
				out.write(chunk)
				out.flush()
	elif args[:1] == ["decode"] and len(args) == 3:
		db = MessageDB(args[2])
		for t, base, channel, direction, payload in read_records(Path(args[1]).read_bytes()):
			if channel != DATA or direction != FROM_REMOTE:
				continue
			for packet in frames(payload):
				if (row := decode(packet, db)) is not None:
					kind, ssid, source, text = row
					print(f"{t:.6f}\t{base}\t{kind}\t{ssid}\t{source}\t{' '.join(text.split())}")
	else:
		sys.exit(__doc__)


if __name__ == "__main__":
	main(sys.argv[1:])
