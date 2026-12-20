#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/sysmacros.h>
struct udev { int x; };
struct udev_device { char dir[96]; char buf[64]; };
static inline struct udev *udev_new(void) { return calloc(1, sizeof(struct udev)); }
static inline void udev_unref(struct udev *u) { free(u); }
static inline struct udev_device *udev_device_new_from_devnum(struct udev *u, char t, dev_t d) {
	struct udev_device *v = calloc(1, sizeof(*v));
	(void)u; (void)t;
	if (v) snprintf(v->dir, sizeof(v->dir), "/sys/dev/char/%u:%u", major(d), minor(d));
	return v;
}
static inline void udev_device_unref(struct udev_device *v) { free(v); }
static inline const char *udev_device_get_sysattr_value(struct udev_device *v, const char *n) {
	char p[160]; FILE *f; size_t l;
	snprintf(p, sizeof(p), "%s/%s", v->dir, n);
	f = fopen(p, "r");
	if (!f) return NULL;
	l = fread(v->buf, 1, sizeof(v->buf) - 1, f);
	fclose(f);
	v->buf[l] = 0;
	return v->buf;
}
