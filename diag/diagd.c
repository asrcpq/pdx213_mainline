// diagd: relays Qualcomm diag over QRTR to TCP clients. It publishes the AP side of diag for every remote processor,
// answers the handshake (feature mask, diag mode, buffering mode, DIAG-ID) and connects to each remote CMD server.
// Everything else is up to the clients: masks, commands, decoding.
// Clients connect to port 2214 on usb0. Both directions carry records
// [u64 CLOCK_BOOTTIME ns][u16 instance base][u8 channel][u8 dir][u32 length][payload], little endian, where channel is
// the QRTR instance type (0 CNTL, 1 CMD, 2 DATA, 4 DCI) and dir is 0 from the remote, 1 to the remote. The payload is
// the QRTR datagram as is. Every client receives every record, including what diagd and other clients sent. A record
// from a client is sent to the remote of its base and channel; its time and dir are ignored. A client that cannot
// keep up is disconnected.
#include <libqrtr.h>
#include <errno.h>
#include <net/if.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define PORT 2214
#define DIAG_SERVICE 4097
#define NCHAN 5
#define CNTL 0
#define CMD 1
#define DATA 2
#define DCI 4

#define CNTL_DIAG_MODE 3
#define CNTL_FEATURE_MASK 8
#define CNTL_BUFFERING_MODE 17
#define CNTL_DIAG_ID 33

#define FEATURE_MASK_SUPPORT (1u << 0)
#define FEATURE_MASTER_SETS_COMMON_MASK (1u << 1)
#define FEATURE_REQ_RSP (1u << 4)
#define FEATURE_APPS_HDLC_ENCODE (1u << 6)
#define FEATURE_SOCKETS (1u << 13)
#define FEATURE_DIAG_ID (1u << 15)
#define FEATURE_DIAG_ID_FEATURE_MASK (1u << 19)

#define MAX_PAYLOAD 65536
#define MAX_CLIENTS 8

static const struct {
	const char *name;
	uint16_t base;
} remotes[] = {
	{ "modem", 0 }, { "lpass", 64 }, { "wcnss", 128 }, { "sensors", 192 }, { "cdsp", 256 }, { "wdsp", 320 },
};
#define NREM (sizeof(remotes) / sizeof(remotes[0]))

struct header {
	uint64_t ns;
	uint16_t base;
	uint8_t channel, dir;
	uint32_t len;
} __attribute__((packed));

// fd[CMD] looks up the remote CMD server; the others are servers we publish. addr is where sends go: the CMD server,
// or the remote that last sent on that channel.
static struct {
	int fd[NCHAN];
	struct sockaddr_qrtr addr[NCHAN];
	int known[NCHAN];
} rem[NREM];

static char diag_id_names[64][64];
static uint32_t diag_id_count = 1;

struct client {
	int fd;
	size_t used;
	uint8_t buf[sizeof(struct header) + MAX_PAYLOAD];
};

static struct client clients[MAX_CLIENTS];
static pthread_mutex_t clients_lock = PTHREAD_MUTEX_INITIALIZER;

static void drop(struct client *c, const char *why)
{
	fprintf(stderr, "client %d: %s\n", c->fd, why);
	close(c->fd);
	c->fd = -1;
}

static void record(size_t r, int channel, int dir, const void *payload, size_t len)
{
	static _Thread_local uint8_t buf[sizeof(struct header) + MAX_PAYLOAD];
	struct timespec ts;
	struct header h;
	size_t i;

	clock_gettime(CLOCK_BOOTTIME, &ts);
	h = (struct header){ ts.tv_sec * 1000000000ull + ts.tv_nsec, remotes[r].base, channel, dir, len };
	memcpy(buf, &h, sizeof(h));
	memcpy(buf + sizeof(h), payload, len);
	pthread_mutex_lock(&clients_lock);
	for (i = 0; i < MAX_CLIENTS; i++)
		if (clients[i].fd >= 0 && send(clients[i].fd, buf, sizeof(h) + len, MSG_DONTWAIT | MSG_NOSIGNAL) != (ssize_t)(sizeof(h) + len))
			drop(&clients[i], "send failed or would block");
	pthread_mutex_unlock(&clients_lock);
}

// QRTR blocks a sender once 10 packets to a port are unacknowledged, and holds the socket lock while it waits, so
// receiving on that socket waits too. Sends go through this thread and DATA is read by another one, so a blocked
// send never stops the reading that releases the remote's flow control.
struct out {
	size_t r, len;
	int channel;
	uint8_t buf[MAX_PAYLOAD];
};

static struct out queue[64];
static size_t queue_head, queue_tail;
static pthread_mutex_t queue_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t queue_cond = PTHREAD_COND_INITIALIZER;

static void *sender(void *arg)
{
	static struct out out;

	(void)arg;
	for (;;) {
		pthread_mutex_lock(&queue_lock);
		while (queue_head == queue_tail)
			pthread_cond_wait(&queue_cond, &queue_lock);
		out = queue[queue_tail % 64];
		queue_tail++;
		pthread_mutex_unlock(&queue_lock);
		if (!rem[out.r].known[out.channel]) {
			fprintf(stderr, "[%s] channel %d not connected\n", remotes[out.r].name, out.channel);
			continue;
		}
		if (sendto(rem[out.r].fd[out.channel], out.buf, out.len, 0, (void *)&rem[out.r].addr[out.channel],
			   sizeof(struct sockaddr_qrtr)) < 0)
			perror("sendto");
		else
			record(out.r, out.channel, 1, out.buf, out.len);
	}
	return NULL;
}

static void enqueue(size_t r, int channel, const void *buf, size_t len)
{
	struct out *out;

	pthread_mutex_lock(&queue_lock);
	if (queue_head - queue_tail == 64) {
		pthread_mutex_unlock(&queue_lock);
		fprintf(stderr, "send queue full\n");
		return;
	}
	out = &queue[queue_head % 64];
	queue_head++;
	*out = (struct out){ r, len, channel, { 0 } };
	memcpy(out->buf, buf, len);
	pthread_cond_signal(&queue_cond);
	pthread_mutex_unlock(&queue_lock);
}

static void send_cntl(size_t r, uint32_t cmd, const void *body, uint32_t len)
{
	uint8_t buf[128];

	memcpy(buf, &cmd, 4);
	memcpy(buf + 4, &len, 4);
	memcpy(buf + 8, body, len);
	enqueue(r, CNTL, buf, 8 + len);
}

static void feature_mask(size_t r, const uint8_t *body, size_t len)
{
	uint32_t mask = 0, ours = FEATURE_MASK_SUPPORT | FEATURE_MASTER_SETS_COMMON_MASK | FEATURE_REQ_RSP |
		FEATURE_APPS_HDLC_ENCODE | FEATURE_SOCKETS | FEATURE_DIAG_ID | FEATURE_DIAG_ID_FEATURE_MASK;
	uint32_t reply[3] = { 4, 0, 0 }, mode[9] = { 1, 1, 1 }, buffering[2] = { 1, 0 };

	if (len > 4)
		memcpy(&mask, body + 4, len - 4 < 4 ? len - 4 : 4);
	reply[1] = mask & ours;
	send_cntl(r, CNTL_FEATURE_MASK, reply, 10);
	send_cntl(r, CNTL_DIAG_MODE, mode, 36);
	send_cntl(r, CNTL_BUFFERING_MODE, buffering, 6);
}

static void diag_id(size_t r, const uint8_t *body, size_t len)
{
	uint32_t version, id, feature_len, i;
	uint8_t reply[80];
	const char *name;
	size_t name_len;

	if (len < 12)
		return;
	memcpy(&version, body, 4);
	memcpy(&id, body + 4, 4);
	memcpy(&feature_len, body + 8, 4);
	if ((version >= 2 ? 12 + (size_t)feature_len : 8) >= len)
		return;
	name = (const char *)body + (version >= 2 ? 12 + feature_len : 8);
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
	memcpy(reply, (uint32_t[]){ 1, id }, 8);
	memcpy(reply + 8, name, name_len + 1);
	send_cntl(r, CNTL_DIAG_ID, reply, 8 + name_len + 1);
}

static void handshake(size_t r, const uint8_t *buf, size_t len)
{
	uint32_t cmd, n;
	size_t off;

	for (off = 0; off + 8 <= len; off += 8 + n) {
		memcpy(&cmd, buf + off, 4);
		memcpy(&n, buf + off + 4, 4);
		if (n > len - off - 8)
			break;
		if (cmd == CNTL_FEATURE_MASK)
			feature_mask(r, buf + off + 8, n);
		else if (cmd == CNTL_DIAG_ID)
			diag_id(r, buf + off + 8, n);
	}
}

static void receive(size_t r, int channel)
{
	static _Thread_local uint8_t buf[MAX_PAYLOAD];
	struct sockaddr_qrtr sq;
	struct qrtr_packet pkt;
	socklen_t sl = sizeof(sq);
	ssize_t n;

	n = recvfrom(rem[r].fd[channel], buf, sizeof(buf), 0, (void *)&sq, &sl);
	if (n < 0 || qrtr_decode(&pkt, buf, n, &sq) < 0)
		return;
	if (channel == CMD && pkt.type == QRTR_TYPE_NEW_SERVER && (pkt.node || pkt.port)) {
		rem[r].addr[CMD] = (struct sockaddr_qrtr){ .sq_family = AF_QIPCRTR, .sq_node = pkt.node, .sq_port = pkt.port };
		rem[r].known[CMD] = 1;
		fprintf(stderr, "[%s] cmd server %u:%u\n", remotes[r].name, pkt.node, pkt.port);
		return;
	}
	if (pkt.type != QRTR_TYPE_DATA)
		return;
	if (channel != CMD) {
		rem[r].addr[channel] = sq;
		rem[r].known[channel] = 1;
	}
	record(r, channel, 0, pkt.data, pkt.data_len);
	if (channel == CNTL)
		handshake(r, pkt.data, pkt.data_len);
}

static void client_input(struct client *c)
{
	struct header h;
	size_t r;
	ssize_t n;

	n = recv(c->fd, c->buf + c->used, sizeof(c->buf) - c->used, MSG_DONTWAIT);
	if (n <= 0) {
		if (n == 0 || errno != EAGAIN)
			drop(c, "closed");
		return;
	}
	c->used += n;
	while (c->used >= sizeof(h)) {
		memcpy(&h, c->buf, sizeof(h));
		if (h.len > MAX_PAYLOAD || h.channel >= NCHAN) {
			drop(c, "bad record");
			return;
		}
		if (c->used < sizeof(h) + h.len)
			break;
		for (r = 0; r < NREM && remotes[r].base != h.base; r++)
			;
		if (r < NREM)
			enqueue(r, h.channel, c->buf + sizeof(h), h.len);
		c->used -= sizeof(h) + h.len;
		memmove(c->buf, c->buf + sizeof(h) + h.len, c->used);
	}
}

static void *data_reader(void *arg)
{
	struct pollfd fds[NREM];
	size_t i;

	(void)arg;
	for (i = 0; i < NREM; i++)
		fds[i] = (struct pollfd){ .fd = rem[i].fd[DATA], .events = POLLIN };
	for (;;) {
		if (poll(fds, NREM, -1) < 0 && errno != EINTR) {
			perror("poll");
			exit(1);
		}
		for (i = 0; i < NREM; i++)
			if (fds[i].revents & (POLLIN | POLLERR))
				receive(i, DATA);
	}
	return NULL;
}

// As pdx1d: one dual-stack socket on usb0, retried until the gadget interface exists.
static int listen_usb0(void)
{
	struct sockaddr_in6 a = { .sin6_family = AF_INET6, .sin6_port = htons(PORT) };
	int one = 1, zero = 0, fd;

	for (;; sleep(1)) {
		fd = socket(AF_INET6, SOCK_STREAM | SOCK_CLOEXEC, 0);
		if (fd < 0)
			continue;
		setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
		setsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, &zero, sizeof(zero));
		if (!setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, "usb0", 5) && !bind(fd, (void *)&a, sizeof(a)) && !listen(fd, 4))
			return fd;
		close(fd);
	}
}

static int open_qrtr(void)
{
	int fd = qrtr_open(0);

	if (fd < 0) {
		perror("qrtr_open");
		exit(1);
	}
	return fd;
}

int main(void)
{
	enum { LISTEN = 1, CHANS = 3 };
	static const int polled[CHANS] = { CNTL, CMD, DCI };
	struct pollfd fds[LISTEN + MAX_CLIENTS + CHANS * NREM];
	pthread_t thread;
	size_t i, j, n;
	int fd;

	signal(SIGPIPE, SIG_IGN);
	for (i = 0; i < MAX_CLIENTS; i++)
		clients[i].fd = -1;
	fds[0] = (struct pollfd){ .fd = listen_usb0(), .events = POLLIN };
	for (i = 0; i < NREM; i++) {
		for (j = 0; j < NCHAN; j++)
			rem[i].fd[j] = j == 3 ? -1 : open_qrtr();
		if (qrtr_publish(rem[i].fd[CNTL], DIAG_SERVICE, remotes[i].base + CNTL, 0) < 0 ||
		    qrtr_publish(rem[i].fd[DATA], DIAG_SERVICE, remotes[i].base + DATA, 0) < 0 ||
		    qrtr_publish(rem[i].fd[DCI], DIAG_SERVICE, remotes[i].base + DCI, 0) < 0 ||
		    qrtr_new_lookup(rem[i].fd[CMD], DIAG_SERVICE, remotes[i].base + CMD, 0) < 0) {
			fprintf(stderr, "[%s] publish or lookup failed\n", remotes[i].name);
			return 1;
		}
	}
	if (pthread_create(&thread, NULL, sender, NULL) || pthread_create(&thread, NULL, data_reader, NULL)) {
		perror("pthread_create");
		return 1;
	}
	for (;;) {
		n = LISTEN;
		for (i = 0; i < MAX_CLIENTS; i++)
			fds[n++] = (struct pollfd){ .fd = clients[i].fd, .events = POLLIN };
		for (i = 0; i < NREM; i++)
			for (j = 0; j < CHANS; j++)
				fds[n++] = (struct pollfd){ .fd = rem[i].fd[polled[j]], .events = POLLIN };
		if (poll(fds, n, -1) < 0) {
			if (errno == EINTR)
				continue;
			perror("poll");
			return 1;
		}
		for (i = 0; i < LISTEN; i++) {
			if (!(fds[i].revents & POLLIN) || (fd = accept(fds[i].fd, NULL, NULL)) < 0)
				continue;
			pthread_mutex_lock(&clients_lock);
			for (j = 0; j < MAX_CLIENTS && clients[j].fd >= 0; j++)
				;
			if (j < MAX_CLIENTS) {
				setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &(int){ 1 << 22 }, sizeof(int));
				clients[j].fd = fd;
				clients[j].used = 0;
			} else {
				close(fd);
			}
			pthread_mutex_unlock(&clients_lock);
		}
		for (i = 0; i < MAX_CLIENTS; i++)
			if (fds[LISTEN + i].fd >= 0 && fds[LISTEN + i].revents & (POLLIN | POLLHUP | POLLERR)) {
				pthread_mutex_lock(&clients_lock);
				if (clients[i].fd == fds[LISTEN + i].fd)
					client_input(&clients[i]);
				pthread_mutex_unlock(&clients_lock);
			}
		for (i = 0; i < NREM; i++)
			for (j = 0; j < CHANS; j++)
				if (fds[LISTEN + MAX_CLIENTS + CHANS * i + j].revents & (POLLIN | POLLERR))
					receive(i, polled[j]);
	}
}
