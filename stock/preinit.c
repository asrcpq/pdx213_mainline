#define _GNU_SOURCE
#include <fcntl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>

/* Replaces the stock ramdisk's /init. Minimal clone of Magisk's magiskinit mechanism: instead of running
 * anything before the real first-stage init has mounted /system (where paths like /system/bin/sh and /data
 * are not reachable yet), fork a watcher that waits for /system/bin/init to appear, bind-mounts it aside as
 * /system/bin/init.real, and bind-mounts the second-stage hook (sysinit_hook, shipped alongside this binary
 * in the ramdisk) over /system/bin/init. The real first-stage init (saved as /init.real) then execs
 * /system/bin/init as usual for its second stage, which is now sysinit_hook instead, running after
 * switch_root in the real root. Both bind mounts are created while /system is still a submount of the
 * initramfs root, and travel with it when switch_root moves /system to become the new root. */

extern char **environ;

static void watcher(void)
{
	int tries;

	for (tries = 0; tries < 600; tries++) {
		struct stat st;

		if (stat("/system/bin/init", &st) == 0 && S_ISREG(st.st_mode))
			break;
		usleep(100000);
	}
	mount("/system/bin/init", "/system/bin/init.real", NULL, MS_BIND, NULL);
	mount("/sysinit_hook", "/system/bin/init", NULL, MS_BIND, NULL);
	_exit(0);
}

int main(int argc, char **argv)
{
	pid_t pid;

	(void)argc;
	pid = fork();
	if (pid == 0)
		watcher();
	execve("/init.real", argv, environ);
	/* Nothing to log to: this early, there is no console yet. A failed exec here means a bad patch build. */
	_exit(1);
}
