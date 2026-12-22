#!/usr/bin/env python3
"""xf-unsparse: every sparse .NNN part is a standalone image of the WHOLE partition (data chunks at their own offsets), so parts are overlaid, not appended. Non-sparse parts are copied through: Android sparse and Sony 0xCAC5 (LZ4 block) chunks become a raw image, holes via seek.  xf-unsparse.py OUT IN1 [IN2..]"""
import struct
import sys
import lz4.block

SPARSE_MAGIC = 0xed26ff3a
CHUNK_RAW, CHUNK_FILL, CHUNK_HOLE, CHUNK_CRC, CHUNK_LZ4 = 0xCAC1, 0xCAC2, 0xCAC3, 0xCAC4, 0xCAC5

def unsparse(out, paths):
	pos = end = 0
	for path in paths:
		with open(path, "rb") as part:
			header = part.read(28)
			magic, _, _, header_size, _, block_size, total_blocks, chunk_count, _ = struct.unpack("<I4H4I", header)
			if magic != SPARSE_MAGIC:
				part.seek(0)
				out.seek(pos)
				while True:
					data = part.read(1 << 20)
					if not data:
						break
					out.write(data)
					pos += len(data)
				end = max(end, pos)
				continue
			part.seek(header_size - 28, 1)
			pos = 0
			end = max(end, total_blocks * block_size)
			for _ in range(chunk_count):
				chunk_type, _, chunk_blocks, total_size = struct.unpack("<HHII", part.read(12))
				n = chunk_blocks * block_size
				if chunk_type == CHUNK_RAW:
					out.seek(pos)
					out.write(part.read(n))
				elif chunk_type == CHUNK_FILL:
					pattern = part.read(4)
					if pattern != b"\0\0\0\0":
						out.seek(pos)
						out.write((pattern * (n // 4 + 1))[:n])
				elif chunk_type == CHUNK_HOLE:
					pass
				elif chunk_type == CHUNK_CRC:
					part.read(4)
				elif chunk_type == CHUNK_LZ4:
					data = lz4.block.decompress(part.read(total_size - 12), uncompressed_size=n)
					out.seek(pos)
					out.write(data)
				else:
					sys.exit(f"bad chunk {chunk_type:#x}")
				pos += n
	out.truncate(end)

def main():
	with open(sys.argv[1], "wb") as out:
		unsparse(out, sys.argv[2:])

if __name__ == "__main__":
	main()
