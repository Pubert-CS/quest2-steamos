// room (Quest 3S): what the two front tracking cameras see, straightened for each eye. They run for the tracker anyway; this is the stream
// Quest OS has for its own view of the room ("mr_monochrome"). Runs in the Android root of island-inner.sh, room.py shows the picture.
// fd 0: what room.py makes of the headset's calibration: "live" or "test" (lines every 10 degrees instead of the cameras), then for the left
// and the right eye's camera: number, focal length, centre x y, 8 lens values (Fisheye62), 12 values of its place on the headset (3 x 4).
// fd 3: /dev/shm/q2room: u32 seqlock, u32 number of the picture, u32 w, u32 h, f64 time, f64 head w x y z, f64 place x y z, f64 mean
// brightness, f64 age in ms; at 4096 the picture, BGRA, both eyes side by side. fd 4: /dev/shm/q2pose (metapose.c), read only.
// Each picture is a window of 2 SPAN x 2 SPAN at distance 1 straight ahead of the head as it was when the cameras looked.
// clang --target=aarch64-linux-android34 -O2 -Wall -o room room.c -ldl -lm -lnativewindow
#include <android/hardware_buffer.h>
#include <dlfcn.h>
#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define N 560                                   // pixels per eye, as sharp as the cameras are
#define SPAN 1.15                               // 98 degrees
#define FAR 2.0                                 // metres: what is this far away is where it really is
#define W 640
#define H 480
#define MAPPED (4096 + 2 * N * N * 4)

struct ptr { void *p; long more[3]; };          // C++ returns a smart pointer through memory, as C does with a struct of this size
struct text { char size, s[23]; };              // libc++'s std::string with up to 22 characters
struct maybe { struct text t; long is_there; }; // std::optional<std::string>
struct limit { long ns; int kind; };            // std::variant<duration, time_point>, 0 = duration
struct call { char room[32]; void *f; };        // std::function; f points at an object that starts with its function table
// What the camera service hands out, read from libvrsensors-hidlwrapper.so and its answers:
struct frame { uint32_t camera, buffer, more[14]; int64_t device_time, time, arrived, sent, rest; };   // one camera's picture
struct frames { uint64_t number; struct frame f[2]; };
struct span { long count; struct frames *at; }; struct spans { long count; struct span *at; };   // one span per stream
struct image { char about[0x58]; AHardwareBuffer *buffer; void *counter; };
struct camera { uint32_t number, slots; struct image *first, *last, *room; void *shared[3]; };
struct meta { struct camera *first, *last; long more[62]; };
_Static_assert(sizeof(struct frame) == 0x68 && sizeof(struct image) == 0x68 && sizeof(struct camera) == 0x38, "layout");

static struct text text(const char *s) { struct text t = { strlen(s) * 2 }; strncpy(t.s, s, 22); return t; }
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

static struct { int id; double f, cx, cy, k[8], m[12]; } lens[2];
static struct { uint16_t x, y; uint8_t a, b, there; } *map[2];   // where in the camera's picture each pixel lies, a and b in 1/128
static unsigned char *out; static const unsigned char *pose; static int test, pictures; static struct meta meta;
static struct { double t, v[7]; } past[256]; static volatile uint32_t npast;

static int project(int e, const double p[3], double *u, double *v)   // a place in front of the head -> the camera's picture
{
	double d[3], c[3]; for (int i = 0; i < 3; i++) d[i] = p[i] - lens[e].m[4 * i + 3];
	for (int i = 0; i < 3; i++) c[i] = lens[e].m[i] * d[0] + lens[e].m[4 + i] * d[1] + lens[e].m[8 + i] * d[2];
	if (c[2] < 1e-3) return 0;
	const double *k = lens[e].k; double r = sqrt(c[0] * c[0] + c[1] * c[1]), t = atan2(r, c[2]), s = t * t, g = 1;
	for (int i = 5; i >= 0; i--) g = i == 5 ? k[5] : g * s + k[i];
	g = t * (1 + g * s); double x = r > 1e-9 ? c[0] / r * g : 0, y = r > 1e-9 ? c[1] / r * g : 0, q = x * x + y * y;
	*u = lens[e].f * (x + (2 * x * x + q) * k[6] + 2 * x * y * k[7]) + lens[e].cx;
	*v = lens[e].f * (y + (2 * y * y + q) * k[7] + 2 * x * y * k[6]) + lens[e].cy;
	return t < 1.35;
}
static void build(void)
{
	for (int e = 0; e < 2; e++) {
		map[e] = calloc(N * N, sizeof **map); int seen = 0;
		for (int i = 0; i < N * N; i++) {
			double u, v, p[3] = { ((i % N + 0.5) / N * 2 - 1) * SPAN * FAR, (1 - (i / N + 0.5) / N * 2) * SPAN * FAR, -FAR };
			if (!project(e, p, &u, &v) || u < 0 || v < 0 || u >= W - 1 || v >= H - 1) continue;
			map[e][i].x = u; map[e][i].y = v; map[e][i].a = (u - (int)u) * 128; map[e][i].b = (v - (int)v) * 128; map[e][i].there = 1; seen++;
		}
		printf("camera %d: %.0f %% of the eye's picture\n", lens[e].id, 100.0 * seen / (N * N));
	}
}
static void *remember(void *none)   // the head, every 2 ms
{
	for (;; usleep(2000)) {
		uint32_t a = *(volatile uint32_t *)pose; double d[11]; __atomic_thread_fence(__ATOMIC_SEQ_CST);
		memcpy(d, pose + 8, sizeof d); __atomic_thread_fence(__ATOMIC_SEQ_CST);
		if (a & 1 || a != *(volatile uint32_t *)pose) continue;
		uint32_t i = npast % 256; past[i].t = d[4]; memcpy(past[i].v, d, 32); memcpy(past[i].v + 4, d + 8, 24);
		__atomic_thread_fence(__ATOMIC_SEQ_CST); npast++;
	}
	return 0;
}
static void head_at(double t, double v[7])
{
	uint32_t n = npast; double best = 9; int b = 0; if (!n) { memset(v, 0, 56); v[0] = 1; return; }
	for (uint32_t i = 0; i < 250 && i < n; i++) { int k = (n - 1 - i) % 256; double d = fabs(past[k].t - t); if (d < best) { best = d; b = k; } }
	memcpy(v, past[b].v, 56);
}
static void show(double t, const uint8_t *pic[2], const int stride[2])
{
	static double bright = 90; double v[7], sum = 0; long n = 0; head_at(t, v);
	for (int e = 0; e < 2; e++) for (int i = 0; i < N * N; i += 37) if (map[e][i].there) { sum += pic[e][map[e][i].y * stride[e] + map[e][i].x]; n++; }
	double mean = n ? sum / n : 0; bright += (mean - bright) * 0.1;
	double gain = bright < 1 ? 5 : 100 / bright; gain = gain > 5 ? 5 : gain < 0.7 ? 0.7 : gain;      // a dark room gets lighter, slowly
	uint8_t tone[256]; for (int i = 0; i < 256; i++) { double x = i * gain; tone[i] = x > 255 ? 255 : x; }
	volatile uint32_t *seq = (uint32_t *)out; uint32_t s = *seq | 1; *seq = s; __atomic_thread_fence(__ATOMIC_SEQ_CST);
	for (int e = 0; e < 2; e++) for (int y = 0; y < N; y++) {
		uint32_t *to = (uint32_t *)(out + 4096) + y * 2 * N + e * N;
		for (int x = 0; x < N; x++) {
			typeof(**map) *m = &map[e][y * N + x]; if (!m->there) { to[x] = 0xff000000; continue; }
			const uint8_t *p = pic[e] + m->y * stride[e] + m->x; int a = m->a, b = m->b;
			uint32_t g = ((p[0] * (128 - a) + p[1] * a) * (128 - b) + (p[stride[e]] * (128 - a) + p[stride[e] + 1] * a) * b) >> 14;
			to[x] = 0xff000000 | tone[g] * 0x010101u;
		}
	}
	double about[10] = { t, v[0], v[1], v[2], v[3], v[4], v[5], v[6], mean, (now() - t) * 1000 }; memcpy(out + 16, about, sizeof about);
	((uint32_t *)out)[1]++; ((uint32_t *)out)[2] = 2 * N; ((uint32_t *)out)[3] = N; __atomic_thread_fence(__ATOMIC_SEQ_CST); *seq = s + 1;
	pictures++;
}
static void nothing(void *f) { }
static void picture(void *f, struct spans *all)   // the service gets the buffers back as soon as this returns
{
	const uint8_t *pic[2] = { 0 }; int stride[2] = { W, W }; AHardwareBuffer *held[2] = { 0 }; double t = 0;
	struct span *set = all->at; if (all->count < 1 || set->count < 1) return;
	struct frame *f2 = set->at[set->count - 1].f;
	for (int i = 0; i < 2; i++) for (int e = 0; e < 2; e++) {
		if ((int)f2[i].camera != lens[e].id || pic[e]) continue;
		for (struct camera *c = meta.first; c < meta.last; c++) if (c->number == f2[i].camera && f2[i].buffer < (size_t)(c->last - c->first)) {
			AHardwareBuffer *b = c->first[f2[i].buffer].buffer; AHardwareBuffer_Desc d; void *at; AHardwareBuffer_describe(b, &d);
			if (d.width != W || d.height != H || AHardwareBuffer_lock(b, AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN, -1, 0, &at)) continue;
			pic[e] = at; stride[e] = d.stride; held[e] = b; t = f2[i].time * 1e-9;
		}
	}
	if (pic[0] && pic[1]) show(t, pic, stride);
	for (int e = 0; e < 2; e++) if (held[e]) AHardwareBuffer_unlock(held[e], 0);
}
static void *table[] = { nothing, nothing, nothing, nothing, nothing, nothing, picture }, *function[] = { table };

static void lines(uint8_t *p, int e)   // the test picture, as this camera would see it: lines every 10 degrees, thick at 0
{
	memset(p, 40, W * H);
	for (double a = -60; a <= 60; a += 10) for (double b = -60; b <= 60; b += 0.05) for (int way = 0; way < 2; way++) for (int w = a == 0 ? -2 : 0; w <= (a == 0 ? 2 : 0); w++) {
		double x = tan(a * M_PI / 180) + w * 0.004, y = tan(b * M_PI / 180), q[3] = { (way ? y : x) * FAR, (way ? x : y) * FAR, -FAR }, u, v;
		if (project(e, q, &u, &v) && u >= 0 && v >= 0 && u < W && v < H) p[(int)v * W + (int)u] = 255;
	}
}
static void *sym(void *lib, const char *name)
{
	void *f = lib ? dlsym(lib, name) : 0;
	if (!f) { printf("%s\n", dlerror()); exit(1); }
	return f;
}

int main(void)
{
	char kind[8]; setvbuf(stdout, 0, _IOLBF, 0);
	out = mmap(0, MAPPED, PROT_READ | PROT_WRITE, MAP_SHARED, 3, 0); pose = mmap(0, 4096, PROT_READ, MAP_SHARED, 4, 0);
	int ok = out != MAP_FAILED && pose != MAP_FAILED && scanf("%7s", kind) == 1;
	for (int e = 0; ok && e < 2; e++) {
		ok = scanf("%d %lf %lf %lf", &lens[e].id, &lens[e].f, &lens[e].cx, &lens[e].cy) == 4;
		for (int i = 0; i < 8; i++) ok = ok && scanf("%lf", &lens[e].k[i]) == 1;
		for (int i = 0; i < 12; i++) ok = ok && scanf("%lf", &lens[e].m[i]) == 1;
	}
	if (!ok) { printf("room: started by island-inner.sh, see the top of room.c\n"); return 2; }
	test = !strcmp(kind, "test"); build();
	pthread_t th; pthread_create(&th, 0, remember, 0); usleep(50000);
	if (test) {
		static uint8_t p[2][W * H]; lines(p[0], 0); lines(p[1], 1);
		for (;;) { show(now() - 0.03, (const uint8_t *[2]){ p[0], p[1] }, (int[2]){ W, W }); usleep(33000); }
	}
	void *hidl = dlopen("libhidlbase.so", RTLD_NOW), *lib = dlopen("libvrsensors-hidlwrapper.so", RTLD_NOW);   // as q3camera.c does
	struct ptr (*self)(void) = sym(hidl, "_ZN7android8hardware12ProcessState4selfEv");
	void (*threads)(void *) = sym(hidl, "_ZN7android8hardware12ProcessState15startThreadPoolEv");
	struct ptr (*provider)(void) = sym(lib, "_ZN3OVR7Sensors11HidlWrapper2v120createCameraProviderEv");
	struct ptr (*compositor)(void) = sym(lib, "_ZN3OVR7Sensors11HidlWrapper2v122createStreamCompositorEv");
	threads(self().p);
	void **cameras = provider().p; if (!cameras) { printf("the sensors service does not run\n"); return 1; }
	struct text cams = text("worldTracking"), who = text("q3room"); struct maybe what = { text("mr_monochrome"), 1 };
	struct ptr (*get)(void *, struct text *, struct text *, struct maybe *) = ((void **)cameras[0])[14];   // CameraProvider::getStreamInternal
	void **stream = get(cameras, &cams, &who, &what).p; if (!stream) { printf("no such stream\n"); return 1; }
	meta = ((struct meta (*)(void *))((void **)stream[0])[2])(stream);                                      // CameraStream::getMetadata
	if (meta.last - meta.first < 2 || meta.last - meta.first > 8) { printf("another build: %ld cameras\n", (long)(meta.last - meta.first)); return 1; }
	void **maker = compositor().p, **composite = ((struct ptr (*)(void *, struct text *))((void **)maker[0])[2])(maker, &who).p;
	void **handle = ((void **(*)(void *))((void **)stream[0])[3])(stream);                                 // CameraStream::stream
	struct call each = { "", function };
	((void (*)(void *, struct call *))((void **)handle[0])[5])(handle, &each);                             // what to do with a picture
	((void (*)(void *, void *))((void **)handle[0])[2])(handle, composite);                                // addTo
	int (*wait)(void *, struct limit *) = ((void **)composite[0])[2];                                      // CompositeStream::wait
	((void (*)(void *))((void **)stream[0])[5])(stream);                                                   // start
	printf("the cameras' pictures come\n");
	for (double last = now(); ; ) {   // until island-inner.sh ends it; the service cleans up after a client that is gone
		wait(composite, &(struct limit){ 100000000 });
		if (now() - last >= 10) { printf("%.1f pictures a second, %.0f ms old, brightness %.0f\n", pictures / (now() - last), ((double *)(out + 16))[9], ((double *)(out + 16))[8]); pictures = 0; last = now(); }
	}
}
