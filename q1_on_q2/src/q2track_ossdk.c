// SPDX-License-Identifier: MIT
/*
 * q2track_ossdk: Quest 2 port of nicolas-riera/Quest1-SteamOS's src/q1track/q1trackd.c (MIT,
 * Copyright (c) Quest1-SteamOS contributors).  Reads Meta's own tracking service (trackingservice)
 * through libossdk.oculus.so / libheadtracker.oculus.so (both Horizon OS 2.10 system_ext libraries)
 * and publishes head + controller 6DoF poses, buttons, sticks and haptics in a seqlock shared-memory
 * file (/dev/shm/q2ossdk) for Q2's glibc SteamVR driver.
 *
 * Local changes from q1trackd.c (see ../NOTICE.md):
 *  - Built with clang -nostdinc (clang builtin stdint/stddef/stdarg only), plain extern bionic
 *    prototypes, logging via vsnprintf + write(2) (no FILE* / stderr / stdout / setvbuf).
 *  - Loads libtrackingserviceclients.so, libossdk.oculus.so and libheadtracker.oculus.so into the
 *    linker's exported "default" namespace with android_dlopen_ext(..., ANDROID_DLEXT_USE_NAMESPACE)
 *    exactly as 2.10's /system_ext/bin/trackinginterface_cli does (OsSdkLoader @ 0x1d8bc), with plain
 *    dlopen fallback.  Starts the binder NDK thread pool (max 4 threads) before calling factories.
 *  - InputHub version 2 (verified on 2.10 libtrackingserviceclients.so):
 *      vt[0] hasStateChangedSince(uint64_t *token) -> w0 bool
 *      vt[1] enumerateAll() -> sret x8 struct of 32 bytes {data, count, ctrl, deleter}; element
 *           stride 0xB8: +0 id(u64), +8 model(i32), +0x10 handedness(i32)
 *      vt[2] battery(id) -> w0: low byte percent, byte 1 has_value (body 0x9a558; cli @ 0x1ba3c)
 *    enumerateAll's result is released via a.deleter(a.data, a.count, a.ctrl) exactly as cli's `ls`
 *    does (@ 0x1ba64..0x1ba74 -> tc 0x9b518), so no heap blocks leak per poll.
 *  - Controllers(6) getState(id, t): vt[0], t by value in x2, sret Optional payload with has_value at
 *    +0x98, valid at +0x00 (tc body 0x95d60, cli 0x16e2c).
 *  - HeadTracker(8) getState(&t): vt[0], x1 = &int64_t timestamp, sret Optional payload 0xA0 bytes
 *    with has_value at +0xA0, valid at +0x00 (tc 0xc61a4 -> 0xc6724).
 *  - ControllerInput(1): vt[0] getButtonProperties (maxX +0, maxY +4, has_value +0x14), vt[1]
 *    getButtonState (18 u64 button words +0..+0x88, trigger float +0x90, grip float +0x94,
 *    has_value +0x98), vt[2] getTouchpadState (byte0 ts_touch, u16 x bits16..31, u16 y bits32..47,
 *    byte6 has_value in bits 48..55; no sret).  Button bit meanings from Q1's Monado meta mapping.
 *  - IPD: on 2.10 libossdk's createIadSensor is a stub returning has_value=0 (body 0x49ca0, vtable
 *    0xaf4b8 slot 0 = 0x49d60 `mov x0, xzr; ret`), and HeadTracker(8) getIpd forwards to the same
 *    inner object; IPD is still polled (harmless, future-proof) but driver falls back to the IPD
 *    slider position unless libossdk reports a real value.
 *  - No q1room map/anchor relocation (2.10 trackingservice gives head and controllers in one shared
 *    world space); 300 ms liveness grace and per-ID 100 ms stick hold as in Q1.
 *
 * Usage (run inside island chroot from /data/local/tmp with island LD_LIBRARY_PATH/LD_PRELOAD):
 *   q2track_ossdk probe                      one-shot dump of every interface/state, then exit
 *   q2track_ossdk print [seconds] [hz]       print head + controllers (default 10 s at 10 Hz)
 *   q2track_ossdk ctl [seconds] [hz]         print controllers only (default 10 s at 20 Hz)
 *   q2track_ossdk serve [hz]                 publish /dev/shm/q2ossdk (default 500 Hz)
 *
 * Env knobs: Q2OSSDK_SHM (shm path), Q2OSSDK_AHEAD_US (prediction target = now + this us, default 0;
 * also live file /var/lib/q2/ossdk_ahead_us), Q2_HAND_LEFT (default 1), Q2_HAND_RIGHT (default 2).
 * Q2OSSDK_FASTLOOP (default 1): publish pose + haptics before slow housekeeping (InputHub enum, battery,
 * IPD, slot mapping), reuse the loop's head/controller poses for slot fallback, and pace to absolute
 * deadlines using end-of-iteration time on overrun (no unpaced catch-up bursts).  0 restores the legacy
 * order and pacing for A/B; live override in /dev/shm/q2ossdk_fastloop or /var/lib/q2/ossdk_fastloop
 * (checked once per second).  Also logs a separate 10 s "q2track: timing:" line (existing status log unchanged).
 */
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>

/* ---- extern bionic prototypes (no system libc headers needed) ---- */
void *dlopen(const char *, int);
void *dlsym(void *, const char *);
char *dlerror(void);
int vsnprintf(char *, size_t, const char *, va_list);
long write(int, const void *, size_t);
int open(const char *, int, ...);
int close(int);
long read(int, void *, size_t);
int ftruncate(int, long);
void *mmap(void *, size_t, int, int, int, long);
int munmap(void *, size_t);
int rename(const char *, const char *);
int unlink(const char *);
int mkdir(const char *, unsigned);
int fchmod(int, unsigned);
int getpid(void);
int usleep(unsigned);
struct qts { long tv_sec, tv_nsec; };
int clock_gettime(int, struct qts *);
int clock_nanosleep(int, int, const struct qts *, struct qts *);
struct sched_param_q { int sched_priority; };
int sched_setscheduler(int, int, const struct sched_param_q *);
void (*signal(int, void (*)(int)))(int);
char *getenv(const char *);
void exit(int);
void *memcpy(void *, const void *, size_t);
void *memset(void *, int, size_t);
size_t strlen(const char *);
int strcmp(const char *, const char *);
int strncmp(const char *, const char *, size_t);

#include "q2ossdk_shm.h"

/* ---- bionic process start (crtbegin_dynamic without the NDK, as Q1 q1trackd.c) ---- */
struct structors {
	void (**preinit_array)(void);
	void (**init_array)(void);
	void (**fini_array)(void);
};
#if defined(__aarch64__)
extern void __libc_init(void *raw_args, void (*onexit)(void), int (*slingshot)(int, char **, char **),
			const struct structors *structors) __attribute__((noreturn));
int main(int argc, char **argv);
static int main3(int argc, char **argv, char **envp) { (void)envp; return main(argc, argv); }
static const struct structors no_structors;
__attribute__((used)) static void start_c(void *raw_args) { __libc_init(raw_args, NULL, main3, &no_structors); }
__asm__(".text\n.global _start\n.type _start, %function\n_start:\n\tmov x29, #0\n\tmov x30, #0\n\tmov x0, sp\n\tb start_c\n");
#endif

/* ---- logging / tiny parsers (no stdio streams) ---- */
static void emit_n(int fd, const char *s, size_t n) { write(fd, s, n); }
static void vlog2(const char *fmt, va_list ap)
{
	char b[640];
	int n = vsnprintf(b, sizeof(b), fmt, ap);
	if (n > 0) emit_n(2, b, (size_t)(n < (int)sizeof(b) ? n : (int)sizeof(b) - 1));
}
static void log2(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	vlog2(fmt, ap);
	va_end(ap);
}
static void out1(const char *fmt, ...)
{
	char b[768];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(b, sizeof(b), fmt, ap);
	va_end(ap);
	if (n > 0) emit_n(1, b, (size_t)(n < (int)sizeof(b) ? n : (int)sizeof(b) - 1));
}

static double parse_d(const char *s, double def)
{
	if (!s || !*s) return def;
	const char *p = s;
	int neg = 0;
	if (*p == '-') { neg = 1; p++; }
	else if (*p == '+') p++;
	double v = 0;
	int any = 0;
	while (*p >= '0' && *p <= '9') { v = v * 10.0 + (*p++ - '0'); any = 1; }
	if (*p == '.') {
		p++;
		double f = 0.1;
		while (*p >= '0' && *p <= '9') { v += (*p++ - '0') * f; f *= 0.1; any = 1; }
	}
	if (!any) return def;
	return neg ? -v : v;
}
static int parse_i(const char *s, int def)
{
	double v = parse_d(s, def);
	if (v > 2147483647.0 || v < -2147483648.0) return def;
	return (int)v;
}
static int env_i(const char *name, int def)
{
	const char *s = getenv(name);
	return s && *s ? parse_i(s, def) : def;
}
static int read_first_int(const char *p1, const char *p2, int def)
{
	const char *paths[2] = {p1, p2};
	for (int i = 0; i < 2; i++) {
		if (!paths[i]) continue;
		int fd = open(paths[i], 0);
		if (fd < 0) continue;
		char b[32];
		memset(b, 0, sizeof(b));
		long n = read(fd, b, sizeof(b) - 1);
		close(fd);
		if (n > 0) return parse_i(b, def);
	}
	return def;
}

static int64_t now_ns(void)
{
	struct qts ts;
	clock_gettime(1 /*CLOCK_MONOTONIC*/, &ts);
	return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}
static void sleep_until(int64_t t)
{
	struct qts ts = {t / 1000000000LL, t % 1000000000LL};
	if (ts.tv_sec < 0) return;
	clock_nanosleep(1 /*CLOCK_MONOTONIC*/, 1 /*TIMER_ABSTIME*/, &ts, NULL);
}

static volatile int stop_flag;
static void on_signal(int sig) { (void)sig; stop_flag = 1; }

/* ---- libossdk ABI structs and call types ---- */
struct big_state { _Alignas(16) uint8_t b[0x100]; }; /* >= 0xA8 (head Optional) and >= 0x99 (buttons Optional) */
struct dev_array {
	void *data;                                    /* +0x00 */
	uint64_t count;                                /* +0x08 */
	void *ctrl;                                    /* +0x10 */
	void (*deleter)(void *, uint64_t, void *);     /* +0x18 (callee 0x9b518 uses x2 = ctrl) */
};
_Static_assert(sizeof(struct dev_array) == 32, "dev_array size");

typedef struct big_state (*head_get_state_fn)(void *self, const int64_t *t);
typedef uint64_t (*head_get_ipd_fn)(void *self);
typedef struct big_state (*ctrl_get_state_fn)(void *self, uint64_t id, int64_t t);
typedef struct big_state (*cin_get_buttons_fn)(void *self, uint64_t id);
typedef uint64_t (*cin_get_touchpad_fn)(void *self, uint64_t id);
typedef uint64_t (*hub_changed_fn)(void *self, uint64_t *token);
typedef struct dev_array (*hub_enum_fn)(void *self);
typedef uint16_t (*hub_battery_fn)(void *self, uint64_t id); /* Optional<uint8_t> percent packed in w0 */
typedef uint64_t (*haptic_simple_fn)(void *self, uint64_t id, float amp);

static void *g_head, *g_hub, *g_ctrls, *g_cinput, *g_haptics;

struct dlextinfo {
	uint64_t flags;            /* +0x00 */
	uint64_t reserved_addr;    /* +0x08 */
	uint64_t reserved_size;    /* +0x10 */
	int32_t relro_fd;          /* +0x18 */
	int32_t library_fd;        /* +0x1c */
	uint64_t library_fd_offset;/* +0x20 */
	void *library_namespace;   /* +0x28 (40) -> sizeof 48 (0x30), matches cli sp+8..sp+0x38 */
};
_Static_assert(sizeof(struct dlextinfo) == 48, "dlextinfo size");

typedef void *(*android_dlopen_ext_fn)(const char *, int, const struct dlextinfo *);
typedef void *(*get_ns_fn)(const char *);

/* Load a library the way 2.10 trackinginterface_cli's OsSdkLoader does (0x1d8bc..0x1d968). */
static void *load_default_ns(const char *soname)
{
	static android_dlopen_ext_fn fn_ext;
	static get_ns_fn fn_ns;
	static int resolved;
	if (!resolved) {
		resolved = 1;
		fn_ext = (android_dlopen_ext_fn)dlsym(NULL /*bionic RTLD_DEFAULT*/, "android_dlopen_ext");
		fn_ns = (get_ns_fn)dlsym(NULL, "__loader_android_get_exported_namespace");
		if (!fn_ext || !fn_ns) {
			void *hdl = dlopen("libdl.so", 2);
			if (hdl) {
				if (!fn_ext) fn_ext = (android_dlopen_ext_fn)dlsym(hdl, "android_dlopen_ext");
				if (!fn_ns) fn_ns = (get_ns_fn)dlsym(hdl, "__loader_android_get_exported_namespace");
			}
		}
		log2("q2track: loader symbols android_dlopen_ext=%p __loader_android_get_exported_namespace=%p\n",
		     (void *)fn_ext, (void *)fn_ns);
	}
	void *h = NULL;
	if (fn_ext && fn_ns) {
		dlerror();
		void *ns = fn_ns("default");
		if (ns) {
			struct dlextinfo ext;
			memset(&ext, 0, sizeof(ext));
			ext.flags = 0x200; /* ANDROID_DLEXT_USE_NAMESPACE */
			ext.library_namespace = ns;
			dlerror();
			h = fn_ext(soname, 1 /*RTLD_LAZY*/, &ext);
			if (!h) {
				char path[128];
				int n = 0;
				const char *pfx = "/system_ext/lib64/";
				while (pfx[n]) { path[n] = pfx[n]; n++; }
				int k = 0;
				while (soname[k] && n < (int)sizeof(path) - 1) path[n++] = soname[k++];
				path[n] = 0;
				dlerror();
				h = fn_ext(path, 1, &ext);
			}
		}
	}
	if (!h) {
		dlerror();
		h = dlopen(soname, 1);
		if (!h) {
			char path[128];
			int n = 0;
			const char *pfx = "/system_ext/lib64/";
			while (pfx[n]) { path[n] = pfx[n]; n++; }
			int k = 0;
			while (soname[k] && n < (int)sizeof(path) - 1) path[n++] = soname[k++];
			path[n] = 0;
			h = dlopen(path, 1);
		}
	}
	if (!h)
		log2("q2track: FAILED to load %s: %s\n", soname, dlerror());
	else
		log2("q2track: loaded %s -> %p\n", soname, h);
	return h;
}

static void *sym_in(void *h, const char *name)
{
	if (!h) return NULL;
	dlerror();
	void *p = dlsym(h, name);
	if (!p) log2("q2track: dlsym %s failed: %s\n", name, dlerror());
	return p;
}

static int load_ossdk(void)
{
	/* NDK binder thread pool (also for AIDL services in libtrackingserviceclients.so) */
	void *nb = dlopen("libbinder_ndk.so", 2);
	if (!nb) nb = load_default_ns("libbinder_ndk.so");
	if (nb) {
		void (*pmax)(int) = (void (*)(int))dlsym(nb, "ABinderProcess_setThreadPoolMaxThreadCount");
		void (*pstart)(void) = (void (*)(void))dlsym(nb, "ABinderProcess_startThreadPool");
		if (pmax) pmax(4);
		if (pstart) {
			pstart();
			log2("q2track: ABinderProcess_startThreadPool started (max 4)\n");
		} else {
			log2("q2track: WARNING no ABinderProcess_startThreadPool\n");
		}
	} else {
		log2("q2track: WARNING dlopen libbinder_ndk.so failed: %s\n", dlerror());
	}

	void *tc = load_default_ns("libtrackingserviceclients.so");
	(void)tc;
	void *lib = load_default_ns("libossdk.oculus.so");
	void *ht = load_default_ns("libheadtracker.oculus.so");
	if (!lib) return -1;

	void *(*create)(long);
	if (ht) {
		create = (void *(*)(long))sym_in(ht, "createHeadTracker");
		if (create) g_head = create(8);
	}
	if (!g_head && lib) {
		create = (void *(*)(long))sym_in(lib, "createHeadTracker");
		if (create) g_head = create(8);
	}
	if ((create = (void *(*)(long))sym_in(lib, "createInputHub")))
		g_hub = create(2); /* v2: battery is slot 2 returning uint16_t in w0 (verified on 2.10) */
	if ((create = (void *(*)(long))sym_in(lib, "createControllers")))
		g_ctrls = create(6);
	if ((create = (void *(*)(long))sym_in(lib, "createControllerInput")))
		g_cinput = create(1);
	if ((create = (void *(*)(long))sym_in(lib, "createHaptics")))
		g_haptics = create(1);

	log2("q2track: interfaces head(8)=%p hub(2)=%p controllers(6)=%p input(1)=%p haptics(1)=%p\n",
	     g_head, g_hub, g_ctrls, g_cinput, g_haptics);
	if (!g_head) {
		log2("q2track: ERROR createHeadTracker(8) failed\n");
		return -1;
	}
	return 0;
}

static void fill_pose(const uint8_t *b, struct q2ossdk_pose *out, int64_t t_read)
{
	memset(out, 0, sizeof(*out));
	float q[4];
	memcpy(q, b + 0x10, 16);
	float qn = q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3];
	if (!(qn > 0.5f && qn < 2.0f)) return; /* zero/garbage quaternion is not a pose */
	out->valid = 1;
	memcpy(&out->status, b + 0x04, 4);
	memcpy(out->orientation, b + 0x10, 16);
	memcpy(out->position, b + 0x20, 12);
	memcpy(out->angular_velocity, b + 0x2c, 12);
	memcpy(out->linear_velocity, b + 0x38, 12);
	memcpy(out->angular_acceleration, b + 0x44, 12);
	memcpy(out->linear_acceleration, b + 0x50, 12);
	memcpy(&out->sample_ns, b + 0x60, 8);
	memcpy(&out->predicted_ns, b + 0x68, 8);
	out->read_ns = t_read;
}

static void get_head(int64_t t, struct q2ossdk_pose *out)
{
	memset(out, 0, sizeof(*out));
	if (!g_head) return;
	void **vt = *(void ***)g_head;
	struct big_state s;
	memset(&s, 0, sizeof(s));
	s = ((head_get_state_fn)vt[0])(g_head, &t);
	if (!s.b[0xA0] || !s.b[0x00]) return;
	fill_pose(s.b, out, now_ns());
}

/* Optional<float> packed in x0: low 32 bits float metres, bit 32 has_value (cli getipd @ 0x1b8f8). */
static float get_ipd_raw(uint64_t *raw_out, int *has_out)
{
	float ipd = 0.0f;
	uint64_t r = 0;
	int has = 0;
	if (g_head) {
		void **vt = *(void ***)g_head;
		r = ((head_get_ipd_fn)vt[1])(g_head);
		uint32_t bits = (uint32_t)r;
		memcpy(&ipd, &bits, 4);
		has = (int)((r >> 32) & 0xff);
		if (!has) ipd = 0.0f;
	}
	if (raw_out) *raw_out = r;
	if (has_out) *has_out = has;
	return ipd;
}

/* ---- devices (InputHub v2) ---- */
#define MAXDEV 8
struct dev_info { uint64_t id; uint32_t type, hand; float battery; };
static struct dev_info devs[MAXDEV];
static int ndevs;
static int hand_left_enum = 1, hand_right_enum = 2;

static void refresh_devices(int force)
{
	if (!g_hub) return;
	void **vt = *(void ***)g_hub;
	static uint64_t token;
	uint64_t ch = ((hub_changed_fn)vt[0])(g_hub, &token);
	if (!ch && !force) return;
	struct dev_array a;
	memset(&a, 0, sizeof(a));
	a = ((hub_enum_fn)vt[1])(g_hub);
	int nn = 0;
	for (uint64_t i = 0; a.data && i < a.count && nn < MAXDEV; i++) {
		const uint8_t *e = (const uint8_t *)a.data + i * 0xB8;
		uint64_t id = 0;
		int32_t model = 0, hand = 0;
		memcpy(&id, e, 8);
		memcpy(&model, e + 0x08, 4);
		memcpy(&hand, e + 0x10, 4);
		if (!id) continue;
		/* keep already-known entries (battery cache) */
		float batt = -1.0f;
		for (int j = 0; j < ndevs; j++) if (devs[j].id == id) batt = devs[j].battery;
		devs[nn].id = id;
		devs[nn].type = (uint32_t)model;
		devs[nn].hand = (uint32_t)hand;
		devs[nn].battery = batt;
		nn++;
	}
	ndevs = nn;
	/* release the heap block owned by the returned array, exactly as cli `ls` (0x1ba64) */
	if (a.deleter)
		a.deleter(a.data, a.count, a.ctrl);
}

static void refresh_batteries(void)
{
	if (!g_hub) return;
	void **vt = *(void ***)g_hub;
	for (int i = 0; i < ndevs; i++) {
		uint16_t b = ((hub_battery_fn)vt[2])(g_hub, devs[i].id);
		devs[i].battery = (b >> 8) && (b & 0xff) <= 100 ? (b & 0xff) / 100.0f : -1.0f;
	}
}

/* ---- controllers ---- */
struct stick_ent {
	uint64_t id;
	float x, y;
	int64_t t;
	int32_t maxx, maxy, props_ok;
	int64_t props_try_ns;
};
static struct stick_ent stick_ents[2];

static struct stick_ent *stick_ent_of(uint64_t id, int64_t now)
{
	for (int i = 0; i < 2; i++) if (stick_ents[i].id == id) return &stick_ents[i];
	struct stick_ent *p = !stick_ents[0].id ? &stick_ents[0]
	                    : !stick_ents[1].id ? &stick_ents[1]
	                    : (stick_ents[0].t <= stick_ents[1].t ? &stick_ents[0] : &stick_ents[1]);
	memset(p, 0, sizeof(*p));
	p->id = id;
	p->maxx = 65535;
	p->maxy = 65535;
	(void)now;
	return p;
}

static void get_ctrl_pose(uint64_t id, int64_t t, struct q2ossdk_pose *out)
{
	memset(out, 0, sizeof(*out));
	if (!g_ctrls) return;
	void **vt = *(void ***)g_ctrls;
	struct big_state s;
	memset(&s, 0, sizeof(s));
	s = ((ctrl_get_state_fn)vt[0])(g_ctrls, id, t);
	if (!s.b[0x98] || !s.b[0x00]) return;
	fill_pose(s.b, out, now_ns());
}

static void clamp01(float *v)
{
	if (!(*v >= 0.0f)) *v = 0.0f;
	if (*v > 1.0f) *v = 1.0f;
}
static void clamp11(float *v)
{
	if (!(*v >= -1.0f && *v <= 1.0f)) { *v = 0.0f; return; }
}

static void get_ctrl(uint64_t id, int64_t t, struct q2ossdk_controller *c)
{
	memset(c, 0, sizeof(*c));
	c->id = id;
	c->battery = -1.0f;
	get_ctrl_pose(id, t, &c->pose);
	c->connected = c->pose.valid;
	if (!g_cinput) return;
	void **vt = *(void ***)g_cinput;

	struct big_state s;
	memset(&s, 0, sizeof(s));
	s = ((cin_get_buttons_fn)vt[1])(g_cinput, id);
	if (s.b[0x98]) {
		c->connected = 1;
		for (int k = 0; k < 18; k++)
			if (s.b[k * 8] & 1)
				c->buttons |= (1u << k);
		memcpy(&c->trigger, s.b + 0x90, 4);
		memcpy(&c->grip, s.b + 0x94, 4);
		clamp01(&c->trigger);
		clamp01(&c->grip);
	}

	struct stick_ent *last = stick_ent_of(id, t);
	uint64_t tp = ((cin_get_touchpad_fn)vt[2])(g_cinput, id);
	if (((tp >> 48) & 0xff) != 0) {
		c->touchpad_touch = (uint32_t)(tp & 0xff);
		if (!last->props_ok && t - last->props_try_ns >= 1000000000LL) {
			last->props_try_ns = t;
			struct big_state pr;
			memset(&pr, 0, sizeof(pr));
			pr = ((cin_get_buttons_fn)vt[0])(g_cinput, id);
			if (pr.b[0x14]) {
				int32_t mx = 0, my = 0;
				memcpy(&mx, pr.b, 4);
				memcpy(&my, pr.b + 4, 4);
				if (mx > 0 && my > 0) {
					last->maxx = mx;
					last->maxy = my;
					last->props_ok = 1;
				}
			}
		}
		/* Read stick position whether or not thumb touch is sensed (Q1 2026-11-17 "sticks jump" fix). */
		uint16_t x = (uint16_t)(tp >> 16), y = (uint16_t)(tp >> 32);
		last->x = c->stick_x = ((float)x / (float)last->maxx - 0.5f) * 2.0f;
		last->y = c->stick_y = ((float)y / (float)last->maxy - 0.5f) * -2.0f;
		clamp11(&c->stick_x);
		clamp11(&c->stick_y);
		last->t = t;
	} else if (t - last->t <= 100000000LL) { /* hold up to 100 ms on a dropped touchpad frame */
		c->stick_x = last->x;
		c->stick_y = last->y;
	}
}

/* Q1 liveness: libossdk keeps a sleeping controller's last buttons; only pose turns invalid.
 * connected = seen a tracked position and pose valid within the last 0.3 s. */
static void liveness(int slot, int64_t t, struct q2ossdk_controller *c)
{
	static int64_t last_valid[2];
	static int seen[2];
	static uint64_t id[2];
	if (id[slot] != c->id) { id[slot] = c->id; seen[slot] = 0; last_valid[slot] = 0; }
	if (c->pose.valid) {
		last_valid[slot] = t;
		if (c->pose.status & Q2OSSDK_POS_TRACKED)
			seen[slot] = 1;
	} else if (t - last_valid[slot] > 300000000LL) {
		seen[slot] = 0;
	}
	c->connected = seen[slot] && t - last_valid[slot] <= 300000000LL;
	if (!c->connected) {
		c->buttons = 0;
		c->trigger = c->grip = c->stick_x = c->stick_y = 0.0f;
		c->touchpad_touch = 0;
	}
}

static void quat_right(const float q[4], float r[3])
{
	float x = q[0], y = q[1], z = q[2], w = q[3];
	/* q * (1,0,0) * conj(q) */
	r[0] = 1.0f - 2.0f * (y * y + z * z);
	r[1] = 2.0f * (x * y + z * w);
	r[2] = 2.0f * (x * z - y * w);
}

/* Map InputHub devices to slot 0 (left) and slot 1 (right).  Uses handedness 1/2 (overridable via
 * Q2_HAND_LEFT/Q2_HAND_RIGHT); if handedness values don't fill both slots, falls back to lateral
 * position relative to the head's right vector (smallest lateral = left). */
static void assign_slots_known(uint64_t slot_id[2], int *used_fallback,
			       const struct q2ossdk_pose *hp_known, const struct q2ossdk_controller cs_known[2])
{
	uint64_t used[MAXDEV];
	memset(used, 0, sizeof(used));
	slot_id[0] = slot_id[1] = 0;
	*used_fallback = 0;
	for (int i = 0; i < ndevs; i++) {
		int slot = devs[i].hand == (uint32_t)hand_left_enum ? 0 : devs[i].hand == (uint32_t)hand_right_enum ? 1 : -1;
		if (slot >= 0 && !slot_id[slot]) {
			slot_id[slot] = devs[i].id;
			used[i] = 1;
		}
	}
	if ((!slot_id[0] || !slot_id[1]) && ndevs > 0) {
		*used_fallback = 1;
		struct q2ossdk_pose hp;
		if (hp_known) hp = *hp_known;
		else get_head(now_ns(), &hp);
		float hr[3] = {1.0f, 0.0f, 0.0f};
		if (hp.valid) quat_right(hp.orientation, hr);
		double lat[MAXDEV];
		for (int i = 0; i < ndevs; i++) {
			lat[i] = 0;
			if (used[i]) continue;
			struct q2ossdk_pose cp;
			int have_cp = 0;
			if (cs_known) {
				for (int s = 0; s < 2; s++)
					if (cs_known[s].id == devs[i].id && cs_known[s].pose.valid) {
						cp = cs_known[s].pose;
						have_cp = 1;
						break;
					}
			}
			if (!have_cp) get_ctrl_pose(devs[i].id, now_ns(), &cp);
			double dx = (double)(cp.position[0] - hp.position[0]);
			double dz = (double)(cp.position[2] - hp.position[2]);
			double rn = __builtin_sqrt((double)(hr[0] * hr[0] + hr[2] * hr[2]));
			if (rn < 1e-6) rn = 1.0;
			lat[i] = (dx * hr[0] + dz * hr[2]) / rn;
		}
		for (int k = 0; k < ndevs; k++) {
			int best = -1;
			for (int i = 0; i < ndevs; i++) {
				if (used[i]) continue;
				if (best < 0 || lat[i] < lat[best]) best = i;
			}
			if (best < 0) break;
			int s = !slot_id[0] ? 0 : !slot_id[1] ? 1 : -1;
			if (s < 0) break;
			slot_id[s] = devs[best].id;
			used[best] = 1;
		}
	}
}

static void assign_slots(uint64_t slot_id[2], int *used_fallback)
{
	assign_slots_known(slot_id, used_fallback, NULL, NULL);
}

static void fill_slot(int slot, uint64_t id, int64_t t, struct q2ossdk_controller *c)
{
	get_ctrl(id, t, c);
	liveness(slot, t, c);
	for (int i = 0; i < ndevs; i++) {
		if (devs[i].id == id) {
			c->battery = devs[i].battery;
			c->type = devs[i].type;
			c->hand_raw = devs[i].hand;
			break;
		}
	}
}

static void send_haptics(struct q2ossdk_shm *m, int64_t now)
{
	static uint32_t last_seq[2];
	static int64_t last_sent[2];
	static int was_active[2];
	if (!g_haptics) return;
	for (int i = 0; i < 2; i++) {
		if (!m->controller[i].id) {
			was_active[i] = 0;
			continue;
		}
		uint32_t hseq = __atomic_load_n(&m->haptic_seq[i], __ATOMIC_ACQUIRE);
		__atomic_thread_fence(__ATOMIC_ACQUIRE);
		int active = m->haptic_until_ns[i] > now && m->haptic_amplitude[i] > 0.0f;
		int seq_changed = hseq != last_seq[i];
		if (active) {
			if (seq_changed || !was_active[i] || now - last_sent[i] >= 40000000LL) {
				float a = m->haptic_amplitude[i];
				clamp01(&a);
				void **vt = *(void ***)g_haptics;
				((haptic_simple_fn)vt[0])(g_haptics, m->controller[i].id, a);
				last_seq[i] = hseq;
				last_sent[i] = now;
				was_active[i] = 1;
				m->haptic_calls[i]++;
				m->last_haptic_amp[i] = a;
			}
		} else if (was_active[i] || seq_changed) {
			/* stop immediately on expiry (keeps short UI click rumbles short) */
			void **vt = *(void ***)g_haptics;
			((haptic_simple_fn)vt[0])(g_haptics, m->controller[i].id, 0.0f);
			last_seq[i] = hseq;
			last_sent[i] = 0;
			was_active[i] = 0;
			m->haptic_calls[i]++;
			m->last_haptic_amp[i] = 0.0f;
		}
	}
}

static void stop_haptics_all(struct q2ossdk_shm *m)
{
	if (!g_haptics || !m) return;
	void **vt = *(void ***)g_haptics;
	for (int i = 0; i < 2; i++) {
		if (m->controller[i].id)
			((haptic_simple_fn)vt[0])(g_haptics, m->controller[i].id, 0.0f);
	}
}

static void publish_pose(struct q2ossdk_shm *m, const struct q2ossdk_pose *hp,
			 const struct q2ossdk_controller cs[2], float ipd)
{
	m->seq++;
	__atomic_thread_fence(__ATOMIC_RELEASE);
	m->head = *hp;
	m->controller[0] = cs[0];
	m->controller[1] = cs[1];
	m->ipd = ipd;
	m->update_ns = now_ns();
	m->updates++;
	__atomic_thread_fence(__ATOMIC_RELEASE);
	m->seq++;
}

static int ahead_ns_read(void)
{
	int def = env_i("Q2OSSDK_AHEAD_US", 0);
	/* /dev/shm is rbind-shared with the host, so a live test on the host can write
	 * /dev/shm/q2ossdk_ahead_us to tune the prediction target (microseconds) in real time. */
	return read_first_int("/dev/shm/q2ossdk_ahead_us", "/var/lib/q2/ossdk_ahead_us", def) * 1000;
}

static int do_serve(double hz)
{
	const char *path = getenv("Q2OSSDK_SHM");
	if (!path || !*path) path = Q2OSSDK_SHM_PATH_DEFAULT;
	char tmp[160];
	size_t plen = strlen(path);
	if (plen > 128) plen = 128;
	memcpy(tmp, path, plen);
	tmp[plen++] = '.';
	tmp[plen++] = 't';
	tmp[plen++] = 'm';
	tmp[plen++] = 'p';
	int pid = getpid();
	char num[16];
	int nn = 0, v = pid > 0 ? pid : 1;
	while (v > 0 && nn < 10) { num[nn++] = (char)('0' + (v % 10)); v /= 10; }
	while (nn > 0) tmp[plen++] = num[--nn];
	tmp[plen] = 0;

	mkdir("/dev/shm", 0777);
	int fd = open(tmp, 02 /*O_RDWR*/ | 0100 /*O_CREAT*/ | 01000 /*O_TRUNC*/ | 02000000 /*O_CLOEXEC*/, 0666);
	if (fd < 0 || ftruncate(fd, (long)sizeof(struct q2ossdk_shm)) < 0) {
		log2("q2track: cannot create %s\n", tmp);
		return 1;
	}
	fchmod(fd, 0666); /* vrserver runs as steamos and writes haptic fields */
	struct q2ossdk_shm *m = mmap(NULL, sizeof(*m), 3 /*PROT_READ|PROT_WRITE*/, 1 /*MAP_SHARED*/, fd, 0);
	close(fd);
	if (m == (void *)-1 /*MAP_FAILED*/) {
		log2("q2track: mmap failed\n");
		return 1;
	}
	memset(m, 0, sizeof(*m));
	m->magic = Q2OSSDK_MAGIC;
	m->version = Q2OSSDK_VERSION;
	m->writer_pid = (uint32_t)pid;
	m->flags = 1;
	if (rename(tmp, path) != 0) {
		log2("q2track: rename to %s failed\n", path);
		return 1;
	}
	log2("q2track: publishing %.0f Hz in %s (size %u, pid %d)\n", hz, path, (unsigned)sizeof(*m), pid);

	struct sched_param_q sp = {52};
	if (sched_setscheduler(0, 1 /*SCHED_FIFO*/, &sp) != 0)
		log2("q2track: SCHED_FIFO 52 refused (continuing with normal scheduling)\n");
	else
		log2("q2track: SCHED_FIFO 52 active\n");

	int64_t next = now_ns(), last_log = next, last_ipd = 0, last_dev = 0, last_batt = 0, last_asg = 0, last_ahead = 0, last_force = 0;
	uint64_t n = 0, hvalid = 0;
	const int64_t started = next;
	int seen = 0;
	float ipd = 0;
	uint64_t slot_ids[2] = {0, 0};
	int fallback_map = 0;
	int hand_left_env = env_i("Q2_HAND_LEFT", 1), hand_right_env = env_i("Q2_HAND_RIGHT", 2);
	hand_left_enum = hand_left_env;
	hand_right_enum = hand_right_env;
	int ahead_ns = ahead_ns_read();
	int fastloop_def = env_i("Q2OSSDK_FASTLOOP", 1);
	int fastloop = read_first_int("/dev/shm/q2ossdk_fastloop", "/var/lib/q2/ossdk_fastloop", fastloop_def);
	const int64_t period_ns = (int64_t)(1000000000.0 / hz);
	int64_t last_tlog = next, prev_pub_ns = 0;
	uint64_t tn = 0, iv_gt4 = 0, age_n = 0;
	double crit_sum = 0, crit_max = 0, iv_max = 0, age_sum = 0, age_max = 0, lead_sum = 0, lead_max = 0;

	while (!stop_flag) {
		int64_t t = now_ns();
		if (t - last_ahead > 1000000000LL) {
			last_ahead = t;
			ahead_ns = ahead_ns_read();
			fastloop = read_first_int("/dev/shm/q2ossdk_fastloop", "/var/lib/q2/ossdk_fastloop", fastloop_def);
		}
		int64_t targ = t + ahead_ns;
		struct q2ossdk_pose hp;
		struct q2ossdk_controller cs[2];
		memset(cs, 0, sizeof(cs));
		cs[0].battery = cs[1].battery = -1.0f;
		int64_t tpub;

		if (!fastloop) {
			get_head(targ, &hp);
			if (t - last_ipd > 1000000000LL) {
				last_ipd = t;
				ipd = get_ipd_raw(NULL, NULL);
			}
			if (t - last_dev > 100000000LL) {
				int force = (t - last_force >= 2000000000LL);
				if (force) last_force = t;
				last_dev = t;
				refresh_devices(force);
			}
			if (g_hub && t - last_batt > 5000000000LL) {
				last_batt = t;
				refresh_batteries();
			}
			if (t - last_asg > 200000000LL || (ndevs > 0 && !slot_ids[0] && !slot_ids[1])) {
				last_asg = t;
				uint64_t old0 = slot_ids[0], old1 = slot_ids[1];
				assign_slots(slot_ids, &fallback_map);
				if (old0 != slot_ids[0] || old1 != slot_ids[1])
					log2("q2track: hand map: L=%016llx R=%016llx (fallback=%d, hand enums L=%d R=%d, ndevs=%d)\n",
					     (unsigned long long)slot_ids[0], (unsigned long long)slot_ids[1], fallback_map,
					     hand_left_enum, hand_right_enum, ndevs);
			}
			for (int s = 0; s < 2; s++)
				if (slot_ids[s])
					fill_slot(s, slot_ids[s], targ, &cs[s]);

			publish_pose(m, &hp, cs, ipd);
			tpub = now_ns();
			send_haptics(m, now_ns());
		} else {
			/* Fast loop: fetch poses and publish them immediately; haptics next; housekeeping after. */
			get_head(targ, &hp);
			for (int s = 0; s < 2; s++)
				if (slot_ids[s])
					fill_slot(s, slot_ids[s], targ, &cs[s]);

			publish_pose(m, &hp, cs, ipd);
			tpub = now_ns();
			send_haptics(m, tpub);
			if (t - last_ipd > 1000000000LL) {
				last_ipd = t;
				ipd = get_ipd_raw(NULL, NULL);
			}
			if (t - last_dev > 100000000LL) {
				int force = (t - last_force >= 2000000000LL);
				if (force) last_force = t;
				last_dev = t;
				refresh_devices(force);
			}
			if (g_hub && t - last_batt > 5000000000LL) {
				last_batt = t;
				refresh_batteries();
			}
			if (t - last_asg > 200000000LL || (ndevs > 0 && !slot_ids[0] && !slot_ids[1])) {
				last_asg = t;
				uint64_t old0 = slot_ids[0], old1 = slot_ids[1];
				assign_slots_known(slot_ids, &fallback_map, &hp, cs);
				if (old0 != slot_ids[0] || old1 != slot_ids[1])
					log2("q2track: hand map: L=%016llx R=%016llx (fallback=%d, hand enums L=%d R=%d, ndevs=%d)\n",
					     (unsigned long long)slot_ids[0], (unsigned long long)slot_ids[1], fallback_map,
					     hand_left_enum, hand_right_enum, ndevs);
			}
		}

		/* Separate timing telemetry so A/B (fastloop 0 vs 1) can be compared on the same boot. */
		{
			double crit_ms = (double)(tpub - t) * 1e-6;
			crit_sum += crit_ms;
			if (crit_ms > crit_max) crit_max = crit_ms;
			if (prev_pub_ns) {
				double iv_ms = (double)(tpub - prev_pub_ns) * 1e-6;
				if (iv_ms > iv_max) iv_max = iv_ms;
				if (iv_ms > 4.0) iv_gt4++;
			}
			prev_pub_ns = tpub;
			tn++;
			if (hp.sample_ns > 0) {
				double age_ms = (double)(t - hp.sample_ns) * 1e-6;
				double lead_ms = (double)(hp.predicted_ns - hp.sample_ns) * 1e-6;
				age_sum += age_ms;
				if (age_ms > age_max) age_max = age_ms;
				lead_sum += lead_ms;
				if (lead_ms > lead_max) lead_max = lead_ms;
				age_n++;
			}
		}
		n++;
		hvalid += hp.valid;
		/* Connected before the tracker had handed its memory to the broker?  Start over (the supervisor runs us again). */
		seen |= hp.valid || cs[0].pose.valid || cs[1].pose.valid;
		if (!seen && t - started > 20000000000LL) {
			log2("q2track: no pose at all in 20 s - starting over\n");
			break;
		}
		if (t - last_log > 10000000000LL) {
			int64_t age_ms = hp.sample_ns ? (t - hp.sample_ns) / 1000000LL : -1;
			log2("q2track: %llu/%llu head valid (status %x, sample age %lld ms, pos %.3f %.3f %.3f) | "
			     "L id %llx conn %u st %x btn %05x tg %.2f gr %.2f sk %.2f,%.2f | "
			     "R id %llx conn %u st %x btn %05x tg %.2f gr %.2f sk %.2f,%.2f | hap %llu/%llu\n",
			     (unsigned long long)hvalid, (unsigned long long)n, hp.status, (long long)age_ms,
			     hp.position[0], hp.position[1], hp.position[2],
			     (unsigned long long)cs[0].id, cs[0].connected, cs[0].pose.status, cs[0].buttons, cs[0].trigger, cs[0].grip, cs[0].stick_x, cs[0].stick_y,
			     (unsigned long long)cs[1].id, cs[1].connected, cs[1].pose.status, cs[1].buttons, cs[1].trigger, cs[1].grip, cs[1].stick_x, cs[1].stick_y,
			     (unsigned long long)m->haptic_calls[0], (unsigned long long)m->haptic_calls[1]);
			last_log = t;
			n = hvalid = 0;
		}
		if (t - last_tlog > 10000000000LL) {
			log2("q2track: timing: fastloop=%d ahead_us=%d crit avg %.2f max %.2f ms | pub iv max %.2f ms (>4 ms %llu/%llu) | "
			     "head sample age avg %.2f max %.2f ms | predicted-sample lead avg %.2f max %.2f ms (n %llu)\n",
			     fastloop, ahead_ns / 1000, tn ? crit_sum / (double)tn : 0.0, crit_max,
			     iv_max, (unsigned long long)iv_gt4, (unsigned long long)(tn ? tn - 1 : 0),
			     age_n ? age_sum / (double)age_n : 0.0, age_max,
			     age_n ? lead_sum / (double)age_n : 0.0, lead_max, (unsigned long long)age_n);
			last_tlog = t;
			tn = iv_gt4 = age_n = 0;
			crit_sum = crit_max = iv_max = age_sum = age_max = lead_sum = lead_max = 0.0;
		}
		if (!fastloop) {
			next += (int64_t)(1000000000.0 / hz);
			if (next < t) next = t;
			sleep_until(next);
		} else {
			/* Compare against end-of-iteration time, not loop-start t; re-phase on overrun so a
			 * stall never triggers unpaced back-to-back catch-up publishes. */
			next += period_ns;
			int64_t now_end = now_ns();
			if (next < now_end) next = now_end + period_ns;
			sleep_until(next);
		}
	}
	stop_haptics_all(m);
	m->flags = 0;
	unlink(path);
	munmap(m, sizeof(*m));
	log2("q2track: stopped cleanly (haptics zeroed)\n");
	return 0;
}

static int do_print(double seconds, double hz, int ctl_only)
{
	int64_t t0 = now_ns(), next = t0, last_ahead = 0;
	int ahead = ahead_ns_read();
	refresh_devices(1);
	refresh_batteries();
	while (!stop_flag && now_ns() - t0 < (int64_t)(seconds * 1e9)) {
		int64_t t = now_ns();
		if (t - last_ahead > 1000000000LL) { last_ahead = t; ahead = ahead_ns_read(); }
		int64_t targ = t + ahead;
		if ((t - t0) % 500000000LL < 20000000LL) refresh_devices(0);
		struct q2ossdk_pose hp;
		get_head(targ, &hp);
		struct q2ossdk_controller cs[2];
		memset(cs, 0, sizeof(cs));
		cs[0].battery = cs[1].battery = -1.0f;
		int fb = 0;
		static int64_t map_t;
		static uint64_t cached_ids[2];
		if (t - map_t > 200000000LL) {
			assign_slots(cached_ids, &fb);
			map_t = t;
		}
		for (int s = 0; s < 2; s++) if (cached_ids[s]) fill_slot(s, cached_ids[s], targ, &cs[s]);

		if (!ctl_only) {
			out1("%.2f H st %x pos [%.3f %.3f %.3f] q [%.3f %.3f %.3f %.3f] age %dms | ",
			     (t - t0) / 1e9, hp.status, hp.position[0], hp.position[1], hp.position[2],
			     hp.orientation[0], hp.orientation[1], hp.orientation[2], hp.orientation[3],
			     hp.sample_ns ? (int)((t - hp.sample_ns) / 1000000LL) : -1);
		}
		out1("%sL btn %05x tg %.2f gr %.2f sk %.2f,%.2f tt %u c %u st %x p [%.3f %.3f %.3f] q [%.3f %.3f %.3f %.3f] | ",
		     ctl_only ? "" : "", cs[0].buttons, cs[0].trigger, cs[0].grip, cs[0].stick_x, cs[0].stick_y,
		     cs[0].touchpad_touch, cs[0].connected, cs[0].pose.status, cs[0].pose.position[0], cs[0].pose.position[1], cs[0].pose.position[2],
		     cs[0].pose.orientation[0], cs[0].pose.orientation[1], cs[0].pose.orientation[2], cs[0].pose.orientation[3]);
		out1("R btn %05x tg %.2f gr %.2f sk %.2f,%.2f tt %u c %u st %x p [%.3f %.3f %.3f] q [%.3f %.3f %.3f %.3f]\n",
		     cs[1].buttons, cs[1].trigger, cs[1].grip, cs[1].stick_x, cs[1].stick_y, cs[1].touchpad_touch,
		     cs[1].connected, cs[1].pose.status, cs[1].pose.position[0], cs[1].pose.position[1], cs[1].pose.position[2],
		     cs[1].pose.orientation[0], cs[1].pose.orientation[1], cs[1].pose.orientation[2], cs[1].pose.orientation[3]);
		next += (int64_t)(1e9 / hz);
		if (next < now_ns()) next = now_ns();
		sleep_until(next);
	}
	return 0;
}

static void dump_big_hex(const uint8_t *b, int from, int to)
{
	for (int i = from; i < to; i++) out1("%02x", b[i]);
}

static int do_probe(void)
{
	out1("q2track probe: head=%p hub=%p ctrls=%p input=%p haptics=%p\n", g_head, g_hub, g_ctrls, g_cinput, g_haptics);
	uint64_t ipd_raw = 0;
	int ipd_has = 0;
	float ipd = get_ipd_raw(&ipd_raw, &ipd_has);
	out1("IPD: raw=0x%llx has_value=%d value=%.5f m\n", (unsigned long long)ipd_raw, ipd_has, (double)ipd);

	refresh_devices(1);
	refresh_batteries();
	out1("InputHub(2): ndevs=%d\n", ndevs);
	for (int i = 0; i < ndevs; i++)
		out1("  dev[%d] id=0x%llx type=%u hand=%u battery=%.2f\n", i, (unsigned long long)devs[i].id,
		     devs[i].type, devs[i].hand, (double)devs[i].battery);

	for (int k = 0; k < 3; k++) {
		int64_t t = now_ns();
		struct big_state raw;
		memset(&raw, 0, sizeof(raw));
		if (g_head) raw = ((head_get_state_fn)(*(void ***)g_head)[0])(g_head, &t);
		struct q2ossdk_pose hp;
		get_head(t, &hp);
		out1("HEAD[%d] t=%lld hasA0=%u b0=%u status=0x%x pos=[%.4f %.4f %.4f] qxyzw=[%.4f %.4f %.4f %.4f] "
		     "ang=[%.3f %.3f %.3f] lin=[%.3f %.3f %.3f] sample=%lld pred=%lld age_ms=%lld rawA0..A8=",
		     k, (long long)t, raw.b[0xA0], raw.b[0x00], hp.status,
		     (double)hp.position[0], (double)hp.position[1], (double)hp.position[2],
		     (double)hp.orientation[0], (double)hp.orientation[1], (double)hp.orientation[2], (double)hp.orientation[3],
		     (double)hp.angular_velocity[0], (double)hp.angular_velocity[1], (double)hp.angular_velocity[2],
		     (double)hp.linear_velocity[0], (double)hp.linear_velocity[1], (double)hp.linear_velocity[2],
		     (long long)hp.sample_ns, (long long)hp.predicted_ns,
		     hp.sample_ns ? (long long)((t - hp.sample_ns) / 1000000LL) : -1LL);
		dump_big_hex(raw.b, 0x98, 0xA8);
		out1("\n");
		if (k < 2) usleep(50000);
	}

	for (int i = 0; i < ndevs && i < 4; i++) {
		uint64_t id = devs[i].id;
		out1("--- device %d id=0x%llx hand=%u type=%u ---\n", i, (unsigned long long)id, devs[i].hand, devs[i].type);
		if (g_cinput) {
			void **vt = *(void ***)g_cinput;
			struct big_state pr;
			memset(&pr, 0, sizeof(pr));
			pr = ((cin_get_buttons_fn)vt[0])(g_cinput, id);
			int32_t mx = 0, my = 0;
			memcpy(&mx, pr.b, 4);
			memcpy(&my, pr.b + 4, 4);
			out1("  props: has(+14)=%u maxX=%d maxY=%d\n", pr.b[0x14], (int)mx, (int)my);

			struct big_state bs;
			memset(&bs, 0, sizeof(bs));
			bs = ((cin_get_buttons_fn)vt[1])(g_cinput, id);
			out1("  buttons raw has(+98)=%u low-bytes[0..17]:", bs.b[0x98]);
			for (int k = 0; k < 18; k++) out1(" %02x", bs.b[k * 8]);
			out1("\n");
			float trig = 0, grip = 0;
			memcpy(&trig, bs.b + 0x90, 4);
			memcpy(&grip, bs.b + 0x94, 4);
			out1("  buttons raw full-u64 nonzero slots:");
			for (int k = 0; k < 18; k++) {
				uint64_t v = 0;
				memcpy(&v, bs.b + k * 8, 8);
				if (v) out1(" [%d]=0x%llx", k, (unsigned long long)v);
			}
			out1(" trig=%.3f grip=%.3f\n", (double)trig, (double)grip);

			uint64_t tp = ((cin_get_touchpad_fn)vt[2])(g_cinput, id);
			out1("  touchpad raw=0x%llx ts_touch=%u x=%u y=%u has(+48)=%u\n",
			     (unsigned long long)tp, (unsigned)(tp & 0xff), (unsigned)((tp >> 16) & 0xffff),
			     (unsigned)((tp >> 32) & 0xffff), (unsigned)((tp >> 48) & 0xff));
		}
		struct q2ossdk_controller c;
		get_ctrl(id, now_ns(), &c);
		out1("  decoded ctrl: connected(raw)=%u btn=0x%05x trig=%.3f grip=%.3f stick=[%.3f %.3f] tt=%u pose.valid=%u pose.status=0x%x pos=[%.4f %.4f %.4f]\n",
		     c.connected, c.buttons, (double)c.trigger, (double)c.grip, (double)c.stick_x, (double)c.stick_y,
		     c.touchpad_touch, c.pose.valid, c.pose.status,
		     (double)c.pose.position[0], (double)c.pose.position[1], (double)c.pose.position[2]);
	}
	int all_ok = g_head && g_hub && g_ctrls && g_cinput && g_haptics;
	out1(all_ok ? "PROBE OK\n" : "PROBE PARTIAL (some interface missing)\n");
	return all_ok ? 0 : 3;
}

static int do_haptic_test(int slot, double amp, double ms)
{
	if (!g_haptics || !g_hub) { log2("q2track: haptics or hub unavailable\n"); return 1; }
	uint64_t ids[2] = {0, 0};
	int fb = 0;
	refresh_devices(1);
	assign_slots(ids, &fb);
	if (slot < 0 || slot > 1 || !ids[slot]) { log2("q2track: slot %d has no controller\n", slot); return 1; }
	void **vt = *(void ***)g_haptics;
	float a = (float)amp;
	clamp01(&a);
	log2("q2track: haptic slot %d id=%016llx amp=%.2f for %.0f ms\n", slot, (unsigned long long)ids[slot], (double)a, ms);
	((haptic_simple_fn)vt[0])(g_haptics, ids[slot], a);
	int steps = (int)(ms / 40.0);
	if (steps < 1) steps = 1;
	for (int k = 0; k < steps; k++) {
		usleep(40000);
		((haptic_simple_fn)vt[0])(g_haptics, ids[slot], a);
	}
	((haptic_simple_fn)vt[0])(g_haptics, ids[slot], 0.0f);
	log2("q2track: haptic stopped\n");
	return 0;
}

int main(int argc, char **argv)
{
	signal(2 /*SIGINT*/, on_signal);
	signal(15 /*SIGTERM*/, on_signal);
	if (argc < 2 || (strcmp(argv[1], "probe") && strcmp(argv[1], "print") &&
	                 strcmp(argv[1], "ctl") && strcmp(argv[1], "serve") && strcmp(argv[1], "haptic"))) {
		log2("usage: %s probe | print [seconds] [hz] | ctl [seconds] [hz] | serve [hz] | haptic <0=L|1=R> <amp 0..1> <ms>\n", argv[0]);
		return 2;
	}
	if (load_ossdk() < 0)
		return 1;
	if (!strcmp(argv[1], "probe"))
		return do_probe();
	if (!strcmp(argv[1], "haptic"))
		return do_haptic_test(argc > 2 ? parse_i(argv[2], 0) : 0,
		                      argc > 3 ? parse_d(argv[3], 0.5) : 0.5,
		                      argc > 4 ? parse_d(argv[4], 150) : 150);
	if (!strcmp(argv[1], "print"))
		return do_print(argc > 2 ? parse_d(argv[2], 10) : 10, argc > 3 ? parse_d(argv[3], 10) : 10, 0);
	if (!strcmp(argv[1], "ctl"))
		return do_print(argc > 2 ? parse_d(argv[2], 10) : 10, argc > 3 ? parse_d(argv[3], 20) : 20, 1);
	return do_serve(argc > 2 ? parse_d(argv[2], 500) : 500);
}
