#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

/* usage: pdx1d IFACE PORT
 * The command server of the USB Ethernet link. It listens on PORT of the interface IFACE (an empty IFACE listens on
 * all of them) and serves every connection in a process of its own, so one stuck command never blocks another.
 * A connection carries one request: a header line "MARKER SIZE CMDLEN", then CMDLEN bytes of shell command, then SIZE
 * bytes that become the stdin of the command. The command runs as "sh -c" in a session of its own with its stdout and
 * stderr on the socket. When it exits, the server sends "MARKER STATUS" and a newline and closes. MARKER is a random
 * string chosen by the client, which finds the end of the output by it, so binary output is safe.
 * Closing the connection before that cancels the request and kills the command and everything in its process group.
 * Anyone who can reach the port can run commands, so the interface is the only protection: use it on the USB link. */

#define HEADER_MAX 256
#define CMD_MAX (1 << 20)

static int read_full(int fd, void *p, size_t n)
{
	char *b = p;

	while (n) {
		ssize_t r = read(fd, b, n);

		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0)
			return -1;
		b += r;
		n -= r;
	}
	return 0;
}

static void write_full(int fd, const char *p, size_t n)
{
	while (n) {
		ssize_t w = write(fd, p, n);

		if (w < 0 && errno == EINTR)
			continue;
		if (w <= 0)
			return;
		p += w;
		n -= w;
	}
}

/* Feeds "left" bytes from the socket to the command and waits for it. Returns the exit status, or -1 if the peer
 * went away first, in which case the command has been killed. */
static int run(int fd, pid_t pid, int wfd, unsigned long long left)
{
	static char buf[1 << 16];
	size_t have = 0, off = 0;

	for (;;) {
		struct pollfd p[2] = {
			{ .fd = fd, .events = POLLRDHUP | (left && have == off ? POLLIN : 0) },
			{ .fd = have > off ? wfd : -1, .events = POLLOUT },
		};
		int status;

		if (left == 0 && have == off && wfd >= 0) {
			close(wfd);
			wfd = -1;
		}
		if (poll(p, 2, 100) < 0 && errno != EINTR)
			break;
		if (p[0].revents & (POLLRDHUP | POLLHUP | POLLERR))
			break;
		if (p[0].revents & POLLIN) {
			size_t want = left < sizeof buf ? left : sizeof buf;
			ssize_t r = read(fd, buf, want);

			if (r <= 0)
				break;
			have = r;
			off = 0;
			left -= r;
		}
		if (p[1].revents & POLLOUT) {
			ssize_t w = write(wfd, buf + off, have - off);

			if (w > 0)
				off += w;
			else if (w < 0 && errno != EAGAIN && errno != EINTR)
				left = 0, off = have; /* the command stopped reading; drop what is left */
		}
		if (waitpid(pid, &status, WNOHANG) == pid)
			return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
	}
	kill(-pid, SIGKILL);
	waitpid(pid, NULL, 0);
	return -1;
}

static void serve(int fd)
{
	char hdr[HEADER_MAX + 1], marker[HEADER_MAX + 1], *cmd, tail[HEADER_MAX + 32];
	unsigned long long size, cmdlen;
	size_t n = 0;
	int in[2], status;
	pid_t pid;

	for (;;) {
		if (n >= HEADER_MAX || read_full(fd, hdr + n, 1))
			return;
		if (hdr[n] == '\n')
			break;
		n++;
	}
	hdr[n] = 0;
	if (sscanf(hdr, "%128s %llu %llu", marker, &size, &cmdlen) != 3 || cmdlen > CMD_MAX)
		return;
	cmd = malloc(cmdlen + 1);
	if (!cmd || read_full(fd, cmd, cmdlen))
		return;
	cmd[cmdlen] = 0;
	if (pipe2(in, O_CLOEXEC))
		return;
	pid = fork();
	if (pid < 0)
		return;
	if (pid == 0) {
		setsid();
		signal(SIGPIPE, SIG_DFL);
		dup2(in[0], 0);
		dup2(fd, 1);
		dup2(fd, 2);
		execl("/bin/sh", "sh", "-c", cmd, (char *)NULL);
		_exit(127);
	}
	close(in[0]);
	fcntl(in[1], F_SETFL, O_NONBLOCK);
	status = run(fd, pid, in[1], size);
	if (status >= 0) {
		n = snprintf(tail, sizeof tail, "%s %d\n", marker, status);
		write_full(fd, tail, n);
	}
}

static int listen_on(const char *iface, int port)
{
	struct sockaddr_in6 a = { .sin6_family = AF_INET6, .sin6_port = htons(port) };
	int one = 1, zero = 0, fd = socket(AF_INET6, SOCK_STREAM | SOCK_CLOEXEC, 0);

	if (fd < 0)
		return -1;
	setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
	setsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, &zero, sizeof zero);
	if ((*iface && setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, iface, strlen(iface) + 1)) ||
	    bind(fd, (struct sockaddr *)&a, sizeof a) || listen(fd, 16)) {
		close(fd);
		return -1;
	}
	return fd;
}

int main(int argc, char **argv)
{
	const char *iface = argc > 1 ? argv[1] : "";
	int port = argc > 2 ? atoi(argv[2]) : 2213, lfd;

	signal(SIGPIPE, SIG_IGN);
	signal(SIGCHLD, SIG_IGN); /* the handlers are not waited for; they reset this to wait for their command */
	setenv("PATH", "/bin:/sbin:/usr/bin:/usr/sbin:/tmp", 1);
	/* The interface appears only when the gadget is bound, which can be some time after boot. */
	while ((lfd = listen_on(iface, port)) < 0)
		sleep(1);
	for (;;) {
		int fd = accept4(lfd, NULL, NULL, SOCK_CLOEXEC);

		if (fd < 0) {
			if (errno != EINTR)
				sleep(1);
			continue;
		}
		pid_t pid = fork();

		if (pid == 0) {
			close(lfd);
			signal(SIGCHLD, SIG_DFL);
			serve(fd);
			_exit(0);
		}
		close(fd);
	}
}
