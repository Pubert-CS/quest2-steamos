// hands (Quest 3S): bare hands from Meta's tracker. While q2ctlinput.py asks for them (a controller lies still and the headset is worn)
// this switches Meta's hand tracking on and writes where each wrist is and how firmly it pinches to fd 3, /dev/shm/q2hands:
//   u32 seqlock, u32 asked for (bit 0 left, bit 1 right; q2ctlinput.py writes it), then left at 64, right at 128:
//   f64 time, f32 pinch 0..1, i32 status, f32 place x y z (the tracker's world, as the controllers' in metapose.c)
// Runs in the Android root of island-inner.sh, next to the tracker.  Alone: hands <feature> <level> sets one feature (1 hands; 0 off .. 5 high).
// clang --target=aarch64-linux-android34 -O2 -Wall -o hands hands.c -ldl -lbinder_ndk
#include <android/binder_ibinder.h>
#include <android/binder_status.h>
#include <android/dlext.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

static void *create(void *args) { return args; }
static void destroy(void *data) { }
static binder_status_t call(AIBinder *b, transaction_code_t code, const AParcel *in, AParcel *out) { return STATUS_UNKNOWN_TRANSACTION; }
static binder_status_t write_one(AParcel *p, const void *array, size_t i)
{
	const int *s = array;                                                                          // not null, size, feature, level
	binder_status_t bad = AParcel_writeInt32(p, 1);
	return bad ? bad : (bad = AParcel_writeInt32(p, 12)) ? bad : (bad = AParcel_writeInt32(p, s[0])) ? bad : AParcel_writeInt32(p, s[1]);
}
static int feature(int number, int level)   // as Quest OS's shell does; 1 when the service took it
{
	static AIBinder *service;
	AIBinder *(*get)(const char *) = dlsym(RTLD_DEFAULT, "AServiceManager_checkService");          // not in the NDK's headers
	if (!service && get && (service = get("oculus.internal.ITrackingFidelityService/default")))
		AIBinder_associateClass(service, AIBinder_Class_define("oculus.internal.ITrackingFidelityService", create, destroy, call));
	if (!service) { printf("trackingfidelityservice does not run\n"); return 0; }
	int set[2] = { number, level }; AParcel *in = 0, *out = 0; AStatus *status = 0; bool taken = false;
	binder_status_t bad = AIBinder_prepareTransaction(service, &in);
	if (!bad) bad = AParcel_writeParcelableArray(in, set, 1, write_one);
	if (!bad) bad = AIBinder_transact(service, 2, &in, &out, 0);                                   // requestFeaturesWithFidelities
	if (!bad) bad = AParcel_readStatusHeader(out, &status);
	if (!bad && AStatus_isOk(status)) bad = AParcel_readBool(out, &taken);
	printf("feature %d, level %d: %s (%d)\n", number, level, taken ? "taken" : "not taken", bad);
	if (status) AStatus_delete(status);
	AParcel_delete(out);
	return taken;
}

// What IHands (version 14) returns, read from Meta's trackinginterface_cli: two records of 2000 bytes, left first, and how to give them back.
struct found { unsigned char *at; size_t count; void *how; void (*back)(void *, size_t, void *); };
struct hand { double time; float pinch; int status; float p[3]; };
#define RECORD 2000
#define GET(r, off, type) ({ type v; memcpy(&v, (r) + (off), sizeof v); v; })

int main(int argc, char **argv)
{
	setvbuf(stdout, 0, _IOLBF, 0);
	if (argc == 3) return !feature(atoi(argv[1]), atoi(argv[2]));
	unsigned char *shm = mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, 3, 0);
	if (shm == MAP_FAILED) { printf("usage: hands 3<>/dev/shm/q2hands (4096 bytes), or hands <feature> <level>\n"); return 2; }
	void *(*space)(const char *) = dlsym(RTLD_DEFAULT, "__loader_android_get_exported_namespace");   // where Meta's own programs look for it
	android_dlextinfo e = { .flags = ANDROID_DLEXT_USE_NAMESPACE, .library_namespace = space ? space("default") : 0 };
	void *lib = e.library_namespace ? android_dlopen_ext("libossdk.oculus.so", RTLD_NOW, &e) : 0;
	if (!lib) lib = dlopen("libossdk.oculus.so", RTLD_NOW);
	void *(*make)(int) = lib ? dlsym(lib, "createHands") : 0; void **hands = make ? make(14) : 0;
	if (!hands) { printf("no hands: %s\n", lib ? "createHands(14) failed" : dlerror()); return 1; }
	struct found (*get)(void *, const int64_t *) = ((void **)hands[0])[0];
	volatile uint32_t *seq = (uint32_t *)shm, *asked = seq + 1; int on = 0, last = -1, idle = 0;
	printf("ready\n");
	for (;;) {
		idle = *asked ? 0 : idle + 1;
		if (*asked && !on) { on = feature(1, 5); if (!on) sleep(5); }
		if (on && idle > 300) { feature(1, 0); on = 0; }                                       // 3 s
		usleep(on ? 10000 : 200000);
		if (!on) continue;
		int64_t newest = -1; struct found f = get(hands, &newest); struct hand h[2] = { 0 }; int seen = 0;
		for (size_t i = 0; f.at && i < f.count && i < 2; i++) {
			unsigned char *r = f.at + i * RECORD;
			if (r[0x7c8] != 1) continue;
			h[i] = (struct hand){ GET(r, 8, int64_t) * 1e-9, GET(r, 0x1e8, float), GET(r, 0, int), { GET(r, 0x28, float), GET(r, 0x2c, float), GET(r, 0x30, float) } };
			seen |= 1 << i;
		}
		if (f.back) f.back(f.at, f.count, f.how);
		if (seen != last) { last = seen; printf("in view:%s%s (status %d %d)\n", seen & 1 ? " left" : "", seen & 2 ? " right" : "", h[0].status, h[1].status); }
		uint32_t s = *seq | 1; *seq = s; __atomic_thread_fence(__ATOMIC_SEQ_CST);
		memcpy(shm + 64, &h[0], sizeof h[0]); memcpy(shm + 128, &h[1], sizeof h[1]);
		__atomic_thread_fence(__ATOMIC_SEQ_CST); *seq = s + 1;
	}
}
