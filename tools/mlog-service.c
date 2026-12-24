// mlog-service: QMI service 230, the Sony modem log service (stock /vendor/bin/mlog_qmi_service).
// The modem's SIM tasks send log lines (message 1) to it; each gets a reply with TLV 0x01 = 0, as the stock service sends.
// Message 1 TLVs: 0x01 level, 0x02 category, 0x03 file, 0x04 line, 0x05 time, 0x06 text (strings have a 2-byte length).
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include <libqrtr.h>

#define LOG(fmt, ...) fprintf(stderr, "mlog-service: " fmt "\n", ##__VA_ARGS__)
#define DIE(fmt, ...) do { LOG(fmt, ##__VA_ARGS__); exit(1); } while (0)

static unsigned le16(const uint8_t *p)
{
	return p[0] | p[1] << 8;
}

static void print_log(const uint8_t *p, size_t len)
{
	size_t off = 0;

	fputs("mlog-service:", stderr);
	while (off + 3 <= len) {
		unsigned type = p[off], n = le16(p + off + 1);
		const uint8_t *v = p + off + 3;

		if (off + 3 + n > len)
			break;
		if (n == 4)
			fprintf(stderr, " %u=%u", type, (unsigned)(v[0] | v[1] << 8 | v[2] << 16 | (uint32_t)v[3] << 24));
		else if (n >= 2 && le16(v) == n - 2)
			fprintf(stderr, " %u=%.*s", type, (int)n - 2, (const char *)v + 2);
		else
			fprintf(stderr, " %u=(%u bytes)", type, n);
		off += 3 + n;
	}
	fputc('\n', stderr);
}

int main(void)
{
	uint8_t buf[4096];
	int fd = qrtr_open(0);

	if (fd < 0)
		DIE("cannot open a QRTR socket");
	if (qrtr_publish(fd, 230, 1, 0) < 0)
		DIE("cannot publish service 230");
	LOG("serving service 230");

	for (;;) {
		struct sockaddr_qrtr sq;
		socklen_t sl = sizeof(sq);
		struct qrtr_packet pkt;
		const uint8_t *q;
		unsigned msg_id, qlen;
		ssize_t n = recvfrom(fd, buf, sizeof(buf), 0, (struct sockaddr *)&sq, &sl);

		if (n < 0) {
			// qrtr_open() sets a 1 s receive timeout.
			if (errno == EINTR || errno == EAGAIN)
				continue;
			DIE("recvfrom failed: %s", strerror(errno));
		}
		if (qrtr_decode(&pkt, buf, n, &sq) < 0 || pkt.type != QRTR_TYPE_DATA || pkt.data_len < 7)
			continue;
		q = pkt.data;
		msg_id = le16(q + 3);
		qlen = le16(q + 5);
		if (q[0] != 0 || qlen > pkt.data_len - 7) {
			LOG("ignored: type %u message %u from %u:%u", q[0], msg_id, pkt.node, pkt.port);
			continue;
		}
		if (msg_id != 1) {
			LOG("unhandled message %u from %u:%u", msg_id, pkt.node, pkt.port);
			continue;
		}
		print_log(q + 7, qlen);
		{
			uint8_t resp[14] = {2, q[1], q[2], 1, 0, 7, 0, 0x01, 4, 0, 0, 0, 0, 0};

			if (qrtr_sendto(fd, pkt.node, pkt.port, resp, sizeof(resp)) < 0)
				LOG("cannot send the reply to %u:%u", pkt.node, pkt.port);
		}
	}
}
