#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

/* Replaces the stock ramdisk's /init: forks a root command server bound to 127.0.0.1:PORT, then execs the
 * real init (saved as /init.real) as pid 1, so stock boot continues normally.
 * The server runs a shell command, as root, for anyone who can reach the loopback interface: on the device,
 * "echo CMD | nc 127.0.0.1 PORT" with the stock toybox nc. A line is the command; its stdout/stderr are the
 * connection's output. Only reachable from the device itself (an unprivileged adb shell), by design. */

#define PORT 2213
#define LINE_MAX 4096

extern char **environ;

static int read_line(int fd, char *buf, size_t max)
{
	size_t n = 0;

	while (n + 1 < max) {
		char c;
		ssize_t r = read(fd, &c, 1);

		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0)
			return -1;
		if (c == '\n')
			break;
		buf[n++] = c;
	}
	buf[n] = 0;
	return 0;
}

static void serve(int fd)
{
	char cmd[LINE_MAX];
	pid_t pid;

	if (read_line(fd, cmd, sizeof cmd))
		return;
	pid = fork();
	if (pid < 0)
		return;
	if (pid == 0) {
		dup2(fd, 1);
		dup2(fd, 2);
		execl("/system/bin/sh", "sh", "-c", cmd, (char *)NULL);
		_exit(127);
	}
	waitpid(pid, NULL, 0);
}

static void run_server(void)
{
	struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(PORT), .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
	int one = 1, lfd;

	signal(SIGCHLD, SIG_IGN);
	lfd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (lfd < 0)
		_exit(1);
	setsockopt(lfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
	if (bind(lfd, (struct sockaddr *)&a, sizeof a) || listen(lfd, 16))
		_exit(1);
	for (;;) {
		int fd = accept4(lfd, NULL, NULL, SOCK_CLOEXEC);

		if (fd < 0) {
			if (errno != EINTR)
				sleep(1);
			continue;
		}
		serve(fd);
		close(fd);
	}
}

int main(int argc, char **argv)
{
	pid_t pid;

	(void)argc;
	pid = fork();

	if (pid == 0)
		run_server();
	execve("/init.real", argv, environ);
	/* Nothing to log to: this early, there is no console yet. A failed exec here means a bad patch build. */
	_exit(1);
}
