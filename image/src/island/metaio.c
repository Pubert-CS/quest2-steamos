// q2metaio - vibration for the controllers, through Meta's own haptics service.  Runs inside the island next to Meta's tracker.
// The SteamVR driver writes each request to /dev/shm/q2haptic (layout: vibrate() in driver_q2hmd.cpp).  The controller ids are the
// ones q2island announced to the tracker: /q2/ctl-late, "0 <hex id>:serial:firmware" left, "1 ..." right.
// Meta's service stops a vibration that is not repeated, so it is sent again every 20 ms until its time is up, then 0.
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
static long ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000 + t.tv_nsec / 1000000; }
static unsigned long id[2];
static void ids(void)
{
	FILE *f = fopen("/q2/ctl-late", "r"); int h; unsigned long v;
	if (!f) return;
	while (fscanf(f, "%d %lx%*[^\n]", &h, &v) == 2) if (h == 0 || h == 1) id[h] = v;
	fclose(f);
}
int main(void)
{
	setvbuf(stdout, 0, _IOLBF, 0);
	void *nd = dlopen("libbinder_ndk.so", RTLD_NOW), *cl = dlopen("libtrackingserviceclients.so", RTLD_NOW);
	void (*pool)(void) = nd ? (void (*)(void))dlsym(nd, "ABinderProcess_startThreadPool") : 0;
	void **(*make)(long) = cl ? (void **(*)(long))dlsym(cl, "createHapticsFbs") : 0;
	if (!pool || !make) { printf("q2metaio: Meta's client library is not the expected one: %s\n", dlerror()); return 1; }
	pool();
	void **obj = make(1);
	if (!obj) { printf("q2metaio: no haptics client\n"); return 1; }
	int (*set)(void *, unsigned long, float) = (int (*)(void *, unsigned long, float))((void **)*obj)[0];
	volatile unsigned *m = 0; unsigned seen[2] = { 0, 0 }; long until[2] = { 0, 0 }, sent[2] = { 0, 0 }, look = 0; int n = 0;
	for (;;) {
		long t = ms();
		if (!m) {
			int fd = open("/dev/shm/q2haptic", O_RDONLY); struct timespec one = { 1, 0 };
			void *p = fd >= 0 && lseek(fd, 0, SEEK_END) >= 64 ? mmap(0, 64, PROT_READ, MAP_SHARED, fd, 0) : MAP_FAILED;
			if (fd >= 0) close(fd);
			if (p == MAP_FAILED) { nanosleep(&one, 0); continue; }
			m = p; seen[0] = m[0]; seen[1] = m[4]; ids();
		}
		if (t - look > 5000) { look = t; ids(); }      // a controller can connect later
		for (int s = 0; s < 2; s++) {
			unsigned c = __atomic_load_n(&m[s * 4], __ATOMIC_ACQUIRE);
			union { unsigned u; float f; } a; a.u = m[s * 4 + 1];
			if (!id[s]) { seen[s] = c; continue; }
			if (c != seen[s]) {
				if (!n++) printf("q2metaio: first vibration, %s hand\n", s ? "right" : "left");
				seen[s] = c; until[s] = a.f > 0 ? t + m[s * 4 + 2] : t; sent[s] = 0;
				if (!(a.f > 0)) { set(obj, id[s], 0); until[s] = 0; continue; }
			}
			if (!until[s]) continue;
			if (t >= until[s]) { set(obj, id[s], 0); until[s] = 0; }
			else if (t - sent[s] >= 20) { set(obj, id[s], a.f); sent[s] = t; }
		}
		struct timespec w = { 0, until[0] || until[1] ? 3000000 : 6000000 }; nanosleep(&w, 0);
	}
}
