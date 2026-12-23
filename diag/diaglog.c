// diaglog [LEVELS]: serves the AP side of Qualcomm diag over QRTR and writes what the remote processors send to stdout.
// LEVELS is the message level byte for every SSID (default 0x1c: high, error, fatal), applied as the stock kernel's
// "set all message masks" does. Record: [u64 CLOCK_BOOTTIME ns][u32 instance base][u32 length][packet], little endian.
#include <libqrtr.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>

#define DIAG_SERVICE 4097
#define INSTANCE_CNTL 0
#define INSTANCE_CMD 1
#define INSTANCE_DATA 2
#define INSTANCE_DCI 4

#define CNTL_FEATURE_MASK 8
#define CNTL_MSG_MASK 11
#define CNTL_DIAG_MODE 3
#define CNTL_BUFFERING_MODE 17
#define CNTL_DIAG_ID 33

#define FEATURE_MASK_SUPPORT (1u << 0)
#define FEATURE_MASTER_SETS_COMMON_MASK (1u << 1)
#define FEATURE_APPS_HDLC_ENCODE (1u << 6)
#define FEATURE_SOCKETS (1u << 13)
#define FEATURE_DIAG_ID (1u << 15)
#define FEATURE_DIAG_ID_FEATURE_MASK (1u << 19)

#define FEATURE_REQ_RSP (1u << 4)

#define MASK_INVALID 0
#define MASK_ALL_ENABLED 2

static const struct {
	const char *name;
	uint32_t base;
} subsystems[] = {
	{ "modem", 0 }, { "lpass", 64 }, { "wcnss", 128 }, { "sensors", 192 }, { "cdsp", 256 }, { "wdsp", 320 },
};
#define NSUB (sizeof(subsystems) / sizeof(subsystems[0]))

// SSID ranges of the stock kernel (Sony OSS 62.1.A.1.431, include/linux/diagchar.h).
static const uint16_t ssid_ranges[][2] = {
	{ 0, 134 }, { 500, 506 }, { 1000, 1007 }, { 2000, 2008 }, { 3000, 3014 }, { 4000, 4010 }, { 4500, 4584 },
	{ 4600, 4616 }, { 5000, 5036 }, { 5500, 5517 }, { 6000, 6081 }, { 6500, 6521 }, { 7000, 7003 }, { 7100, 7111 },
	{ 7200, 7201 }, { 8000, 8000 }, { 8500, 8532 }, { 9000, 9008 }, { 9500, 9521 }, { 10200, 10210 },
	{ 10251, 10255 }, { 10300, 10300 }, { 10350, 10377 }, { 10400, 10416 }, { 10500, 10505 }, { 10600, 10620 },
	{ 0xc000, 0xc063 },
};

struct peer {
	int cntl, data, cmd, dci;
	struct sockaddr_qrtr addr;
	int connected;
};

static struct peer peers[NSUB];
static uint32_t levels = 0x1c1c1c1c;
static char diag_id_names[64][64];
static uint32_t diag_id_count = 1;

// SSID ranges of linux-msm/diag (router/masks.h), sent with the handshake as diag-router does.
static const uint16_t handshake_ranges[][2] = {
	{ 0, 120 }, { 500, 506 }, { 1000, 1007 }, { 2000, 2008 }, { 3000, 3014 }, { 4000, 4010 }, { 4500, 4573 },
	{ 4600, 4615 }, { 5000, 5033 }, { 5500, 5516 }, { 6000, 6081 }, { 6500, 6521 }, { 7000, 7003 }, { 7100, 7111 },
	{ 7200, 7201 }, { 8000, 8000 }, { 8500, 8529 }, { 9000, 9008 }, { 9500, 9510 }, { 10200, 10210 },
	{ 10251, 10255 }, { 10300, 10300 }, { 10350, 10377 }, { 10400, 10416 }, { 0xc000, 0xc063 },
};

static uint8_t *put(uint8_t *p, const void *v, size_t n)
{
	memcpy(p, v, n);
	return p + n;
}

static uint8_t *put32(uint8_t *p, uint32_t v)
{
	return put(p, &v, 4);
}

// QRTR blocks a sender once 10 packets to a port are unacknowledged, and holds the socket lock while it waits, so
// receiving on that socket waits too. Sends go through this thread and DATA is read by another one, so a blocked
// control send never stops the reading that releases the remote's flow control.
struct out {
	struct sockaddr_qrtr addr;
	int fd;
	size_t len;
	uint8_t buf[512];
};

static struct out queue[256];
static size_t queue_head, queue_tail;
static pthread_mutex_t queue_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t queue_cond = PTHREAD_COND_INITIALIZER;

static void *sender(void *arg)
{
	struct out out;

	(void)arg;
	for (;;) {
		pthread_mutex_lock(&queue_lock);
		while (queue_head == queue_tail)
			pthread_cond_wait(&queue_cond, &queue_lock);
		out = queue[queue_tail++ % 256];
		pthread_mutex_unlock(&queue_lock);
		if (sendto(out.fd, out.buf, out.len, 0, (void *)&out.addr, sizeof(out.addr)) < 0)
			perror("sendto");
	}
	return NULL;
}

static void send_cntl(struct peer *peer, uint32_t cmd, const uint8_t *body, size_t len)
{
	struct out *out;

	pthread_mutex_lock(&queue_lock);
	if (queue_head - queue_tail == 256) {
		pthread_mutex_unlock(&queue_lock);
		fprintf(stderr, "send queue full\n");
		return;
	}
	out = &queue[queue_head++ % 256];
	out->addr = peer->addr;
	out->fd = peer->cntl;
	out->len = 8 + len;
	put(put32(put32(out->buf, cmd), len), body, len);
	pthread_cond_signal(&queue_cond);
	pthread_mutex_unlock(&queue_lock);
}

static void send_msg_masks(struct peer *peer, const uint16_t (*ranges)[2], size_t count, uint8_t status)
{
	uint8_t body[16], *p;
	size_t i;

	for (i = 0; i < count; i++) {
		p = body;
		*p++ = 1;
		*p++ = status;
		*p++ = 0;
		p = put(p, ranges[i], 4);
		p = put32(p, status == MASK_ALL_ENABLED);
		if (status == MASK_ALL_ENABLED)
			p = put32(p, levels);
		send_cntl(peer, CNTL_MSG_MASK, body, p - body);
	}
}

static void send_setup(struct peer *peer)
{
	uint8_t body[64], *p;

	send_msg_masks(peer, handshake_ranges, sizeof(handshake_ranges) / sizeof(handshake_ranges[0]), MASK_INVALID);
	p = put32(body, 1);
	p = put32(put32(p, 1), 1);
	memset(p, 0, 24);
	send_cntl(peer, CNTL_DIAG_MODE, body, p + 24 - body);
	p = put32(body, 1);
	*p++ = 0;
	*p++ = 0;
	send_cntl(peer, CNTL_BUFFERING_MODE, body, p - body);
}

static void feature_mask(size_t sub, const uint8_t *body, size_t len)
{
	uint32_t mask = 0, ours = FEATURE_MASK_SUPPORT | FEATURE_MASTER_SETS_COMMON_MASK | FEATURE_APPS_HDLC_ENCODE |
		FEATURE_SOCKETS | FEATURE_DIAG_ID | FEATURE_DIAG_ID_FEATURE_MASK | FEATURE_REQ_RSP;
	uint8_t reply[10] = { 0 };

	if (len > 4)
		memcpy(&mask, body + 4, len - 4 < 4 ? len - 4 : 4);
	fprintf(stderr, "[%s] feature mask 0x%x\n", subsystems[sub].name, mask);
	put32(put32(reply, 4), mask & ours);
	send_cntl(&peers[sub], CNTL_FEATURE_MASK, reply, sizeof(reply));
	send_setup(&peers[sub]);
	if (!(mask & FEATURE_DIAG_ID))
		send_msg_masks(&peers[sub], ssid_ranges, sizeof(ssid_ranges) / sizeof(ssid_ranges[0]), MASK_ALL_ENABLED);
}

static void diag_id(size_t sub, const uint8_t *body, size_t len)
{
	uint32_t version, id, feature_len, i;
	uint8_t reply[80], *p;
	const char *name;
	size_t name_len;

	if (len < 12)
		return;
	memcpy(&version, body, 4);
	memcpy(&id, body + 4, 4);
	memcpy(&feature_len, body + 8, 4);
	name = (const char *)body + (version >= 2 ? 12 + feature_len : 8);
	if ((const uint8_t *)name >= body + len)
		return;
	name_len = strnlen(name, body + len - (const uint8_t *)name);
	if ((const uint8_t *)name + name_len == body + len || name_len >= sizeof(diag_id_names[0]))
		return;
	if (version < 3) {
		for (i = 2; i <= diag_id_count && strcmp(diag_id_names[i], name); i++)
			;
		if (i > diag_id_count && diag_id_count + 1 < sizeof(diag_id_names) / sizeof(diag_id_names[0]))
			memcpy(diag_id_names[i = ++diag_id_count], name, name_len + 1);
		id = i;
	}
	fprintf(stderr, "[%s] diag id %u for %.*s\n", subsystems[sub].name, id, (int)name_len, name);
	p = put32(put32(reply, 1), id);
	p = put(p, name, name_len);
	*p++ = 0;
	send_cntl(&peers[sub], CNTL_DIAG_ID, reply, p - reply);
	send_msg_masks(&peers[sub], ssid_ranges, sizeof(ssid_ranges) / sizeof(ssid_ranges[0]), MASK_ALL_ENABLED);
}

static void cntl_recv(size_t sub, const uint8_t *buf, size_t len)
{
	uint32_t cmd, n;
	size_t off;

	for (off = 0; off + 8 <= len; off += 8 + n) {
		memcpy(&cmd, buf + off, 4);
		memcpy(&n, buf + off + 4, 4);
		if (n > len - off - 8)
			break;
		if (cmd == CNTL_FEATURE_MASK)
			feature_mask(sub, buf + off + 8, n);
		else if (cmd == CNTL_DIAG_ID)
			diag_id(sub, buf + off + 8, n);
	}
}

static void output(const void *buf, size_t len)
{
	if (fwrite(buf, 1, len, stdout) != len) {
		perror("stdout");
		exit(1);
	}
}

static void data_recv(size_t sub, const uint8_t *buf, size_t len)
{
	struct timespec ts;
	uint64_t t;
	uint32_t base = subsystems[sub].base, n;
	uint16_t frame_len;
	size_t off;

	clock_gettime(CLOCK_BOOTTIME, &ts);
	t = ts.tv_sec * 1000000000ull + ts.tv_nsec;
	for (off = 0; off + 5 <= len; off += 5 + frame_len) {
		memcpy(&frame_len, buf + off + 2, 2);
		if (buf[off] != 0x7e || buf[off + 1] != 1 || off + 5 + frame_len > len || buf[off + 4 + frame_len] != 0x7e) {
			fprintf(stderr, "[%s] bad data frame\n", subsystems[sub].name);
			return;
		}
		n = frame_len;
		output(&t, 8);
		output(&base, 4);
		output(&n, 4);
		output(buf + off + 4, frame_len);
	}
	if (fflush(stdout)) {
		perror("stdout");
		exit(1);
	}
}

static void receive(size_t sub, int fd)
{
	static _Thread_local uint8_t buf[65536];
	struct sockaddr_qrtr sq;
	struct qrtr_packet pkt;
	socklen_t sl = sizeof(sq);
	ssize_t n;

	n = recvfrom(fd, buf, sizeof(buf), 0, (void *)&sq, &sl);
	if (n < 0 || qrtr_decode(&pkt, buf, n, &sq) < 0)
		return;
	if (pkt.type == QRTR_TYPE_BYE || pkt.type == QRTR_TYPE_DEL_CLIENT) {
		if (fd == peers[sub].cntl && peers[sub].connected && pkt.node == peers[sub].addr.sq_node &&
		    (pkt.type == QRTR_TYPE_BYE || pkt.port == peers[sub].addr.sq_port)) {
			fprintf(stderr, "[%s] gone\n", subsystems[sub].name);
			peers[sub].connected = 0;
		}
		return;
	}
	if (fd == peers[sub].cmd && pkt.type == QRTR_TYPE_NEW_SERVER && pkt.node) {
		struct sockaddr_qrtr cmd = { .sq_family = AF_QIPCRTR, .sq_node = pkt.node, .sq_port = pkt.port };

		fprintf(stderr, "[%s] cmd server %u:%u\n", subsystems[sub].name, pkt.node, pkt.port);
		if (connect(fd, (void *)&cmd, sizeof(cmd)) < 0)
			perror("connect");
		return;
	}
	if (pkt.type != QRTR_TYPE_DATA)
		return;
	if (fd == peers[sub].cmd || fd == peers[sub].dci) {
		fprintf(stderr, "[%s] %zd bytes on %s\n", subsystems[sub].name, n, fd == peers[sub].cmd ? "cmd" : "dci");
		return;
	}
	if (fd == peers[sub].cntl) {
		peers[sub].addr = sq;
		peers[sub].connected = 1;
		cntl_recv(sub, pkt.data, pkt.data_len);
	} else {
		data_recv(sub, pkt.data, pkt.data_len);
	}
}

static void poll_loop(struct pollfd *fds, size_t n, size_t per_sub)
{
	size_t i;

	for (;;) {
		if (poll(fds, n, -1) < 0) {
			perror("poll");
			exit(1);
		}
		for (i = 0; i < n; i++)
			if (fds[i].revents & (POLLIN | POLLERR))
				receive(i / per_sub, fds[i].fd);
	}
}

static void *data_reader(void *arg)
{
	struct pollfd fds[NSUB];
	size_t i;

	(void)arg;
	for (i = 0; i < NSUB; i++)
		fds[i] = (struct pollfd){ .fd = peers[i].data, .events = POLLIN };
	poll_loop(fds, NSUB, 1);
	return NULL;
}

static int open_socket(void)
{
	int fd = qrtr_open(0);

	if (fd < 0) {
		perror("qrtr_open");
		exit(1);
	}
	return fd;
}

static void check(int ret, const char *what, size_t sub)
{
	if (ret < 0) {
		fprintf(stderr, "[%s] %s failed\n", subsystems[sub].name, what);
		exit(1);
	}
}

int main(int argc, char **argv)
{
	struct pollfd fds[3 * NSUB];
	pthread_t thread;
	unsigned long level;
	char *end;
	size_t i;

	signal(SIGPIPE, SIG_IGN);
	if (argc > 2) {
		fprintf(stderr, "usage: diaglog [LEVELS]\n");
		return 1;
	}
	if (argc == 2) {
		level = strtoul(argv[1], &end, 0);
		if (!*argv[1] || *end || level > 0xff) {
			fprintf(stderr, "LEVELS must be a byte, e.g. 0x1f\n");
			return 1;
		}
		levels = level * 0x01010101u;
	}
	for (i = 0; i < NSUB; i++) {
		peers[i].cntl = open_socket();
		peers[i].data = open_socket();
		peers[i].cmd = open_socket();
		peers[i].dci = open_socket();
		check(qrtr_publish(peers[i].cntl, DIAG_SERVICE, subsystems[i].base + INSTANCE_CNTL, 0), "publish cntl", i);
		check(qrtr_publish(peers[i].data, DIAG_SERVICE, subsystems[i].base + INSTANCE_DATA, 0), "publish data", i);
		check(qrtr_publish(peers[i].dci, DIAG_SERVICE, subsystems[i].base + INSTANCE_DCI, 0), "publish dci", i);
		check(qrtr_new_lookup(peers[i].cmd, DIAG_SERVICE, subsystems[i].base + INSTANCE_CMD, 0), "lookup cmd", i);
		fds[3 * i] = (struct pollfd){ .fd = peers[i].cntl, .events = POLLIN };
		fds[3 * i + 1] = (struct pollfd){ .fd = peers[i].cmd, .events = POLLIN };
		fds[3 * i + 2] = (struct pollfd){ .fd = peers[i].dci, .events = POLLIN };
	}
	if (pthread_create(&thread, NULL, sender, NULL) || pthread_create(&thread, NULL, data_reader, NULL)) {
		perror("pthread_create");
		return 1;
	}
	poll_loop(fds, 3 * NSUB, 3);
}
