// ta-service: serves the Sony TA (trim area) partition to the modem over QMI services 227, 228 and 229.
// The .qmi files are copied unchanged from https://github.com/andersson/ta-service (Copyright (c) 2018, Bjorn Andersson, BSD-3-Clause).
// This implementation refers to its main.c and ta.c.
// usage: ta-service <TA partition>
#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

#include <libqrtr.h>

#include "qmi_svc229.h"
#include "qmi_ta227.h"
#include "qmi_ta228.h"

#define TA_MAGIC 0x3bf8e9c1u
// A TA block starts on a multiple of this; its size is not fixed, units run until the magic stops matching.
#define BLOCK_ALIGN 0x20000
#define BLOCK_HEADER 12
#define UNIT_HEADER 16
// The 227 read reply is limited to what fits in one SMD packet.
#define TA227_MAX_READ 4096
#define QMI_DATA_MAX 65535

struct unit {
	uint32_t id;
	uint32_t len;
	uint8_t *data;
};

// Units in file order. A later unit with the same id replaces an earlier one.
static struct unit *units;
static size_t nunits;
// Position of the 227 iterate call; 0 is the start and -1 is the end.
static int iterator;

static char out_buf[QMI_DATA_MAX + 1024];

#define LOG(fmt, ...) fprintf(stderr, "ta-service: " fmt "\n", ##__VA_ARGS__)
#define DIE(fmt, ...) do { LOG(fmt, ##__VA_ARGS__); exit(1); } while (0)

static uint32_t le32(const uint8_t *p)
{
	uint32_t v;

	memcpy(&v, p, sizeof(v));
	return le32toh(v);
}

static void load(const char *path)
{
	uint8_t hdr[UNIT_HEADER];
	off_t size, block, pos;
	size_t bytes = 0;
	int fd = open(path, O_RDONLY);

	if (fd < 0)
		DIE("cannot open %s: %s", path, strerror(errno));
	size = lseek(fd, 0, SEEK_END);
	if (size < 0)
		DIE("cannot get the size of %s: %s", path, strerror(errno));

	for (block = 0; block + BLOCK_HEADER <= size; block += BLOCK_ALIGN) {
		if (pread(fd, hdr, 4, block) == 4 && le32(hdr) == TA_MAGIC)
			break;
	}
	if (block + BLOCK_HEADER > size)
		DIE("no TA block found in %s", path);

	for (pos = block + BLOCK_HEADER; pos + UNIT_HEADER <= size; ) {
		struct unit *u;
		uint32_t len;

		if (pread(fd, hdr, UNIT_HEADER, pos) != UNIT_HEADER)
			DIE("read of %s at %lld failed", path, (long long)pos);
		if (le32(hdr + 8) != TA_MAGIC)
			break;
		len = le32(hdr + 4);
		if (len > size - pos - UNIT_HEADER)
			DIE("unit %u at %lld overruns %s", le32(hdr), (long long)pos, path);

		units = realloc(units, (nunits + 1) * sizeof(*units));
		if (!units)
			DIE("out of memory");
		u = &units[nunits++];
		u->id = le32(hdr);
		u->len = len;
		u->data = malloc(len ? len : 1);
		if (!u->data)
			DIE("out of memory");
		if (pread(fd, u->data, len, pos + UNIT_HEADER) != (ssize_t)len)
			DIE("read of unit %u failed", u->id);

		bytes += len;
		pos += UNIT_HEADER + ((len + 3) & ~3u);
	}
	close(fd);
	if (!nunits)
		DIE("TA block at 0x%llx of %s holds no units", (long long)block, path);
	LOG("loaded %zu units (%zu bytes) from the block at 0x%llx of %s", nunits, bytes, (long long)block, path);
}

static const struct unit *find(uint32_t id)
{
	size_t i;

	for (i = nunits; i-- > 0; ) {
		if (units[i].id == id)
			return &units[i];
	}
	return NULL;
}

// Units are listed newest first, so the iteration runs backwards through the file order.
static int next_unit(int cur, const struct unit **next)
{
	size_t i;

	if (!cur) {
		*next = &units[nunits - 1];
		return (int)units[nunits - 1].id;
	}
	for (i = nunits; i-- > 0; ) {
		if (units[i].id == (uint32_t)cur) {
			if (!i)
				return -1;
			*next = &units[i - 1];
			return (int)units[i - 1].id;
		}
	}
	return -1;
}

static unsigned request_txn(const struct qrtr_packet *pkt)
{
	const uint8_t *p = pkt->data;

	// QMI header: type (1 byte), transaction id (2 bytes, little endian), message id, length.
	return p[1] | p[2] << 8;
}

static void reply(int sock, const struct qrtr_packet *req, int msg_id, unsigned txn, const void *resp,
		  struct qmi_elem_info *ei)
{
	struct qrtr_packet pkt = { .data = out_buf, .data_len = sizeof(out_buf) };

	if (qmi_encode_message(&pkt, QMI_RESPONSE, msg_id, txn, resp, ei) < 0) {
		LOG("cannot encode the reply to message %d", msg_id);
		return;
	}
	if (qrtr_sendto(sock, req->node, req->port, pkt.data, pkt.data_len) < 0)
		LOG("cannot send the reply to message %d", msg_id);
}

// Decodes the request; returns 0 and fills in req on success.
static int decode(const struct qrtr_packet *pkt, void *req, int msg_id, struct qmi_elem_info *ei)
{
	unsigned txn;

	if (qmi_decode_message(req, &txn, pkt, QMI_REQUEST, msg_id, ei) < 0) {
		LOG("cannot decode message %d", msg_id);
		return -1;
	}
	return 0;
}

static void ta227_open(int sock, struct qrtr_packet *pkt)
{
	struct ta227_open_req req = {};
	struct ta227_open_resp resp = {};

	if (decode(pkt, &req, TA227_OPEN, ta227_open_req_ei))
		resp.result = 1;
	else
		iterator = 0;
	reply(sock, pkt, TA227_OPEN, request_txn(pkt), &resp, ta227_open_resp_ei);
}

static void ta227_close(int sock, struct qrtr_packet *pkt)
{
	struct ta227_close_req req = {};
	struct ta227_close_resp resp = {};

	if (decode(pkt, &req, TA227_CLOSE, ta227_close_req_ei))
		resp.result = 1;
	reply(sock, pkt, TA227_CLOSE, request_txn(pkt), &resp, ta227_close_resp_ei);
}

static void ta227_read(int sock, struct qrtr_packet *pkt)
{
	static struct ta227_read_resp resp;
	struct ta227_read_req req = {};
	const struct unit *u;

	memset(&resp, 0, sizeof(resp));
	if (decode(pkt, &req, TA227_READ, ta227_read_req_ei)) {
		resp.result = 1;
	} else if (!(u = find(req.unit))) {
		LOG("227 read of unit %u: no such unit", req.unit);
		resp.result = 1;
	} else if (u->len > TA227_MAX_READ) {
		LOG("227 read of unit %u: %u bytes does not fit in one packet", req.unit, u->len);
		resp.result = 1;
	} else {
		resp.data_len = u->len;
		memcpy(resp.data, u->data, u->len);
	}
	reply(sock, pkt, TA227_READ, request_txn(pkt), &resp, ta227_read_resp_ei);
}

static void ta227_iterate(int sock, struct qrtr_packet *pkt)
{
	struct ta227_iterate_req req = {};
	struct ta227_iterate_resp resp = {};
	const struct unit *u = NULL;

	if (decode(pkt, &req, TA227_ITERATE, ta227_iterate_req_ei)) {
		resp.result = 1;
	} else {
		iterator = next_unit(iterator, &u);
		if (iterator < 0) {
			resp.result = 1;
		} else {
			resp.unit_valid = true;
			resp.unit = iterator;
			resp.size_valid = true;
			resp.size = u->len;
		}
	}
	reply(sock, pkt, TA227_ITERATE, request_txn(pkt), &resp, ta227_iterate_resp_ei);
}

static void ta228_get_size(int sock, struct qrtr_packet *pkt)
{
	struct ta228_get_size_req req = {};
	struct ta228_get_size_resp resp = {};
	const struct unit *u;

	if (decode(pkt, &req, TA228_GET_SIZE, ta228_get_size_req_ei)) {
		resp.result = 1;
	} else if (!(u = find(req.unit))) {
		LOG("228 get_size of unit %u: no such unit", req.unit);
		resp.result = 1;
	} else {
		resp.size_valid = true;
		resp.size = u->len;
	}
	reply(sock, pkt, TA228_GET_SIZE, request_txn(pkt), &resp, ta228_get_size_resp_ei);
}

static void ta228_read(int sock, struct qrtr_packet *pkt)
{
	static struct ta228_read_resp resp;
	struct ta228_read_req req = {};
	const struct unit *u;

	memset(&resp, 0, sizeof(resp));
	if (decode(pkt, &req, TA228_READ, ta228_read_req_ei)) {
		resp.result = 1;
	} else if (!(u = find(req.unit))) {
		LOG("228 read of unit %u: no such unit", req.unit);
		resp.result = 1;
	} else if (u->len > QMI_DATA_MAX) {
		LOG("228 read of unit %u: %u bytes exceeds the message limit", req.unit, u->len);
		resp.result = 1;
	} else {
		resp.data_len = u->len;
		memcpy(resp.data, u->data, u->len);
	}
	reply(sock, pkt, TA228_READ, request_txn(pkt), &resp, ta228_read_resp_ei);
}

static void svc229_msg1(int sock, struct qrtr_packet *pkt)
{
	struct svc229_req req = {};
	struct svc229_resp resp = {};

	if (decode(pkt, &req, SVC229_MSG1, svc229_req_ei)) {
		resp.result = 1;
	} else {
		resp.data_len = 1;
		resp.data[0] = 0;
	}
	reply(sock, pkt, SVC229_MSG1, request_txn(pkt), &resp, svc229_resp_ei);
}

static void handle(int service, int sock, struct qrtr_packet *pkt)
{
	unsigned int msg_id;

	if (pkt->type != QRTR_TYPE_DATA)
		return;
	if (qmi_decode_header(pkt, &msg_id) < 0) {
		LOG("service %d: malformed QMI header", service);
		return;
	}

	switch (service) {
	case 227:
		switch (msg_id) {
		case TA227_OPEN: ta227_open(sock, pkt); return;
		case TA227_CLOSE: ta227_close(sock, pkt); return;
		case TA227_READ: ta227_read(sock, pkt); return;
		case TA227_ITERATE: ta227_iterate(sock, pkt); return;
		}
		break;
	case 228:
		switch (msg_id) {
		case TA228_GET_SIZE: ta228_get_size(sock, pkt); return;
		case TA228_READ: ta228_read(sock, pkt); return;
		}
		break;
	case 229:
		if (msg_id == SVC229_MSG1) {
			svc229_msg1(sock, pkt);
			return;
		}
		break;
	}
	LOG("service %d: unhandled message %u", service, msg_id);
}

int main(int argc, char **argv)
{
	int fds[3];
	int i;

	if (argc != 2)
		DIE("usage: %s <TA partition>", argv[0]);
	load(argv[1]);

	for (i = 0; i < 3; i++) {
		fds[i] = qrtr_open(0);
		if (fds[i] < 0)
			DIE("cannot open a QRTR socket");
		if (qrtr_publish(fds[i], 227 + i, 1, 0) < 0)
			DIE("cannot publish service %d", 227 + i);
	}
	LOG("serving services 227, 228 and 229");

	for (;;) {
		fd_set rfds;
		int nfds = 0;

		FD_ZERO(&rfds);
		for (i = 0; i < 3; i++) {
			FD_SET(fds[i], &rfds);
			if (fds[i] > nfds)
				nfds = fds[i];
		}
		if (select(nfds + 1, &rfds, NULL, NULL, NULL) < 0) {
			if (errno == EINTR)
				continue;
			DIE("select failed: %s", strerror(errno));
		}

		for (i = 0; i < 3; i++) {
			static char buf[4096];
			struct sockaddr_qrtr sq;
			struct qrtr_packet pkt;
			socklen_t sl = sizeof(sq);
			ssize_t n;

			if (!FD_ISSET(fds[i], &rfds))
				continue;
			n = recvfrom(fds[i], buf, sizeof(buf), 0, (struct sockaddr *)&sq, &sl);
			if (n < 0)
				DIE("recvfrom failed: %s", strerror(errno));
			if (qrtr_decode(&pkt, buf, n, &sq) < 0) {
				LOG("cannot decode a QRTR packet");
				continue;
			}
			handle(227 + i, fds[i], &pkt);
		}
	}
}
