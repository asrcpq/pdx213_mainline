#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* usage: lpfind DEVICE NAME
 * Prints the byte offset and size of the first extent of the logical partition NAME inside an Android super partition
 * (liblp format, first slot). Android splits some partitions into several extents; a read-only loop device at the first
 * extent reaches every file that lies within it, which is where the large bulk of such a partition is. */

#define LP_RESERVED 4096
#define LP_GEOMETRY 4096
#define GEOMETRY_MAGIC 0x616c4467u
#define HEADER_MAGIC 0x414c5030u

struct geometry {
	uint32_t magic, struct_size;
	uint8_t checksum[32];
	uint32_t metadata_max_size, metadata_slot_count, logical_block_size;
} __attribute__((packed));

struct table {
	uint32_t offset, num_entries, entry_size;
} __attribute__((packed));

struct header {
	uint32_t magic;
	uint16_t major, minor;
	uint32_t header_size;
	uint8_t header_checksum[32];
	uint32_t tables_size;
	uint8_t tables_checksum[32];
	struct table partitions, extents, groups, block_devices;
} __attribute__((packed));

struct partition {
	char name[36];
	uint32_t attributes, first_extent, num_extents, group;
} __attribute__((packed));

struct extent {
	uint64_t num_sectors;
	uint32_t target_type;
	uint64_t target_data;
	uint32_t target_source;
} __attribute__((packed));

static int fail(const char *msg)
{
	fprintf(stderr, "lpfind: %s\n", msg);
	return 1;
}

int main(int argc, char **argv)
{
	struct geometry geo;
	struct header hdr;
	uint8_t *tables;
	int fd;
	uint32_t i;

	if (argc != 3)
		return fail("usage: lpfind DEVICE NAME");
	fd = open(argv[1], O_RDONLY);
	if (fd < 0)
		return fail("cannot open the device");
	if (pread(fd, &geo, sizeof(geo), LP_RESERVED) != sizeof(geo) || geo.magic != GEOMETRY_MAGIC)
		return fail("no liblp geometry");
	off_t meta = LP_RESERVED + 2 * LP_GEOMETRY;
	if (pread(fd, &hdr, sizeof(hdr), meta) != sizeof(hdr) || hdr.magic != HEADER_MAGIC)
		return fail("no liblp metadata header");
	if (hdr.partitions.entry_size != sizeof(struct partition) || hdr.extents.entry_size != sizeof(struct extent))
		return fail("unexpected table entry sizes");
	tables = malloc(hdr.tables_size);
	if (!tables || pread(fd, tables, hdr.tables_size, meta + hdr.header_size) != (ssize_t)hdr.tables_size)
		return fail("cannot read the tables");
	for (i = 0; i < hdr.partitions.num_entries; i++) {
		struct partition p;
		memcpy(&p, tables + hdr.partitions.offset + i * sizeof(p), sizeof(p));
		if (strncmp(p.name, argv[2], sizeof(p.name)))
			continue;
		if (p.num_extents < 1)
			return fail("partition has no extents");
		if (p.num_extents > 1)
			fprintf(stderr, "lpfind: warning: %s has %u extents, only the first is used\n", argv[2], (unsigned)p.num_extents);
		struct extent e;
		memcpy(&e, tables + hdr.extents.offset + p.first_extent * sizeof(e), sizeof(e));
		if (e.target_type != 0)
			return fail("extent is not linear");
		printf("%llu %llu\n", (unsigned long long)e.target_data * 512, (unsigned long long)e.num_sectors * 512);
		return 0;
	}
	return fail("no such partition");
}
