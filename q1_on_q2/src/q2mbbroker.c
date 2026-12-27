// SPDX-License-Identifier: MIT
/*
 * q2mbbroker: runs Meta Horizon OS 2.10's own V2 MemoryBroker
 * (/system_ext/lib64/libmemorybroker.so, memorybroker::registerService()) inside the island chroot and
 * registers IMemoryBrokerService/default ("oculus.internal.tracking.IMemoryBrokerService/default").
 *
 * No Meta code or binaries are copied here. This file only:
 *   1. Hosts three tiny NDK binder stand-in services in THIS process, registered BEFORE registerService():
 *      - "vrfocus" ("oculus.internal.IVrFocusService")
 *      - "interoperable_volumetric_window" ("internal.horizonos.vwr.IInteroperableVolumetricWindowManager")
 *      - "appops" ("com.android.internal.app.IAppOpsService")
 *      They are there for the broker process itself, so hosting them in-process keeps their
 *      lifetime identical to the broker's and avoids stale proxies on broker restart.
 *   2. Starts the binder NDK thread pool (shared ProcessState/libbinder.so with C++ libmemorybroker.so).
 *   3. dlopens libmemorybroker.so into the linker's exported "default" namespace and calls
 *      _ZN12memorybroker15registerServiceEv() exactly once per process (guarded by __cxa_guard and an
 *      AServiceManager_addService assert in Meta's code -> a fresh process per registration is mandatory).
 *
 * Wire formats verified against Horizon 2.10 build 52371960023100150 binaries:
 *   - libbinder_ndk.so ABBinder::onTransact (0xf350): consumes interface token via checkInterface before
 *     callback; callback writes complete reply parcel (Status header first).
 *   - AStatus_newOk + AParcel_writeStatusHeader = binder::Status::writeToParcel OK = int32(0) (4 bytes),
 *     identical to Parcel::writeNoException / readExceptionCode (libbinder.so 0x99f80, 0x99c70).
 *   - AParcel_writeBool = Parcel::writeBool = int32(0/1) (libbinder.so readBool 0x81ad0 uses readAligned<int32>).
 *
 * vrfocus (libvrfocus_interface-cpp.so BpVrFocusService 0x91b0 / 0x93f0 / 0x96f0):
 *   code 1 getClientFocusStatus(int focusType, int32Vector pids) [writeInt32Vector = int32 count + int32s]:
 *     reply: Status(0), int32 count, per element: int32 present(1), ClientStatus parcel:
 *     ClientStatus::writeToParcel/readFromParcel (0x8130/0x8030) writes parcel_size INCLUDING its own
 *     4-byte size field: size = 12, int32 pid (+8), bool focused (+0xc, written as 4-byte int32). So
 *     parcel_size MUST be 12 (not 8) or setDataPosition(start + size) misaligns the next element.
 *     All requested pids are reported focused=1 so MemoryBroker's updateAccess predicate (0x17f00)
 *     sets Client::hasAccess = true on attach.
 *   code 2 registerVrFocusListener(binder listener, int focusType):
 *     reply: Status(0), bool(1). MUST return true: VrFocusMonitor::addListener (libmemorybroker.so
 *     0x1cc20, tbz at 0x1cd18 -> __android_log_buf_assert at 0x1ce94) aborts if registerResult is false.
 *     We do not need to push onVrFocusChanged: MemoryBrokerHost calls VrFocusListener::onVrFocusChanged
 *     synchronously on attachClient (0x15f18..0x15f24) which calls getClientFocusStatus (code 1).
 *   code 3 unregisterVrFocusListener(int focusType):
 *     reply: Status(0), bool(1).
 *
 * interoperable_volumetric_window (libhzos.meta.so BpVolumetricWindowManager 0x97590):
 *   code 21 isFullVwrEnabled():
 *     reply: Status(0), bool(0). libmemorybroker.so createService worker (0x1ddf0..0x1de30):
 *     boolOut at sp+0x34 is 0 -> cbz w8, 0x1dea0 -> logs "VrFocusMonitor is used." and uses VrFocusMonitor
 *     (skips TrackingAccessMonitor construction). Returning bool true selects TrackingAccessMonitor
 *     ("tracking access monitor is used."), which needs package/background-access state we do not run.
 *   code 28 getProcessTrackingAccess: Status(0), int32(0) (nullopt tag 0). Only used in TrackingAccessMonitor.
 *
 * Usage (inside island chroot, with island LD_PRELOAD=/q2/libq2island.so and LD_LIBRARY_PATH):
 *   q2mbbroker          run stand-ins + Meta V2 broker, stay alive serving binder until killed
 *   q2mbbroker check    verify libbinder_ndk.so symbols and libmemorybroker.so load + symbol lookup only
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
int getpid(void);
int usleep(unsigned);
int pause(void);
void exit(int);
void *memcpy(void *, const void *, size_t);
void *memset(void *, int, size_t);
size_t strlen(const char *);
int strcmp(const char *, const char *);

/* ---- bionic process start (same pattern as q2track_ossdk.c) ---- */
struct structors {
	void (**preinit_array)(void);
	void (**init_array)(void);
	void (**fini_array)(void);
};
extern void __libc_init(void *raw_args, void (*onexit)(void), int (*slingshot)(int, char **, char **),
			const struct structors *structors) __attribute__((noreturn));
int main(int argc, char **argv);
static int main3(int argc, char **argv, char **envp) { (void)envp; return main(argc, argv); }
static const struct structors no_structors;
__attribute__((used)) static void start_c(void *raw_args) { __libc_init(raw_args, NULL, main3, &no_structors); }
__asm__(".text\n.global _start\n.type _start, %function\n_start:\n\tmov x29, #0\n\tmov x30, #0\n\tmov x0, sp\n\tb start_c\n");

static void log2(const char *fmt, ...)
{
	char b[640];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(b, sizeof(b), fmt, ap);
	va_end(ap);
	if (n > 0) {
		size_t m = (size_t)(n < (int)sizeof(b) ? n : (int)sizeof(b) - 1);
		write(2, b, m);
	}
}

/* ---- NDK binder types / function pointers ---- */
typedef struct AIBinder AIBinder;
typedef struct AParcel AParcel;
typedef struct AIBinder_Class AIBinder_Class;
typedef struct AStatus AStatus;

static AIBinder_Class *(*Cdef)(const char *, void *(*)(void *), void (*)(void *),
			       int (*)(AIBinder *, uint32_t, const AParcel *, AParcel *));
static AIBinder *(*Bnew)(const AIBinder_Class *, void *);
static int (*SMadd)(AIBinder *, const char *);
static AIBinder *(*SMcheck)(const char *);
static void (*Pmax)(size_t);
static void (*Pstart)(void);
static int (*Wstat)(AParcel *, const AStatus *);
static AStatus *(*Sok)(void);
static void (*Sdel)(AStatus *);
static int (*Wi32)(AParcel *, int32_t);
static int (*Wb)(AParcel *, int);
static int (*Ri32)(const AParcel *, int32_t *);
static int (*Rbinder)(const AParcel *, AIBinder **);
static void (*Bdec)(AIBinder *);

#define G(fn, name) do { \
	void *sym = dlsym(nb, name); \
	if (!sym) { log2("q2mbbroker: missing libbinder_ndk symbol %s: %s\n", name, dlerror()); return -1; } \
	*(void **)(&fn) = sym; \
} while (0)

static int resolve_ndk(void *nb)
{
	G(Cdef, "AIBinder_Class_define");
	G(Bnew, "AIBinder_new");
	G(SMadd, "AServiceManager_addService");
	G(SMcheck, "AServiceManager_checkService");
	G(Pmax, "ABinderProcess_setThreadPoolMaxThreadCount");
	G(Pstart, "ABinderProcess_startThreadPool");
	G(Wstat, "AParcel_writeStatusHeader");
	G(Sok, "AStatus_newOk");
	G(Sdel, "AStatus_delete");
	G(Wi32, "AParcel_writeInt32");
	G(Wb, "AParcel_writeBool");
	G(Ri32, "AParcel_readInt32");
	G(Rbinder, "AParcel_readStrongBinder");
	G(Bdec, "AIBinder_decStrong");
	return 0;
}

static void *noc(void *a) { return a; }
static void nod(void *a) { (void)a; }

static void ok(AParcel *o)
{
	AStatus *s = Sok();
	Wstat(o, s);
	Sdel(s);
}

/* ---- vrfocus stand-in ("oculus.internal.IVrFocusService") ---- */
#define MAX_FOCUS_PIDS 1024

static int vfTx(AIBinder *b, uint32_t code, const AParcel *in, AParcel *out)
{
	static int n_q, n_reg, n_unreg, n_other;
	(void)b;
	if (code == 1) { /* getClientFocusStatus(int focusType, int32Vector pids) */
		int32_t ft = 0, cnt = 0;
		int32_t pids[MAX_FOCUS_PIDS];
		int r_ft = Ri32(in, &ft);
		int r_n = Ri32(in, &cnt);
		int n = 0;
		if (r_ft == 0 && r_n == 0 && cnt >= 0 && cnt <= MAX_FOCUS_PIDS) {
			n = cnt;
			for (int i = 0; i < n; i++) {
				pids[i] = 0;
				if (Ri32(in, &pids[i]) != 0) { n = 0; break; }
			}
		}
		ok(out);
		Wi32(out, n);
		for (int i = 0; i < n; i++) {
			Wi32(out, 1);          /* non-null parcelable element tag (must be 1, 0xb938) */
			Wi32(out, 12);         /* ClientStatus size incl. 4-byte size header (4 + 4 + 4) */
			Wi32(out, pids[i]);    /* ClientStatus.pid */
			Wi32(out, 1);          /* ClientStatus.focused = true (4-byte bool) */
		}
		if (n_q < 8 || (n_q % 200) == 0)
			log2("q2mbbroker: vrfocus getClientFocusStatus #%d ft=%d req_cnt=%d reply_cnt=%d pid0=%d pid1=%d\n",
			     n_q, (int)ft, (int)cnt, n, n > 0 ? (int)pids[0] : -1, n > 1 ? (int)pids[1] : -1);
		n_q++;
		return 0;
	}
	if (code == 2) { /* registerVrFocusListener(binder listener, int focusType) -> bool true (REQUIRED) */
		AIBinder *cb = NULL;
		int32_t ft = 0;
		Rbinder(in, &cb);
		Ri32(in, &ft);
		if (cb) Bdec(cb); /* broker queries getClientFocusStatus synchronously on attach */
		ok(out);
		Wb(out, 1);
		if (n_reg < 32)
			log2("q2mbbroker: vrfocus registerVrFocusListener #%d ft=%d -> ok,true\n", n_reg, (int)ft);
		n_reg++;
		return 0;
	}
	if (code == 3) { /* unregisterVrFocusListener(int focusType) -> bool true */
		int32_t ft = 0;
		Ri32(in, &ft);
		ok(out);
		Wb(out, 1);
		if (n_unreg < 16)
			log2("q2mbbroker: vrfocus unregisterVrFocusListener ft=%d -> ok,true\n", (int)ft);
		n_unreg++;
		return 0;
	}
	if (code == 4 || code == 5) { /* register/unregisterVrTopActivityListener -> bool true */
		ok(out);
		Wb(out, 1);
		return 0;
	}
	if (n_other++ < 16)
		log2("q2mbbroker: vrfocus unhandled code %u -> Status ok\n", code);
	ok(out);
	return 0;
}

/* ---- interoperable_volumetric_window stand-in ---- */
static int vwTx(AIBinder *b, uint32_t code, const AParcel *in, AParcel *out)
{
	static int n21, n28, nother;
	(void)b; (void)in;
	if (code == 21) { /* isFullVwrEnabled() -> bool false (selects VrFocusMonitor) */
		ok(out);
		Wb(out, 0);
		if (n21++ < 8)
			log2("q2mbbroker: vwr isFullVwrEnabled(code 21) -> false\n");
		return 0;
	}
	if (code == 28) { /* getProcessTrackingAccess(...) -> nullopt tag 0 */
		ok(out);
		Wi32(out, 0);
		if (n28++ < 4)
			log2("q2mbbroker: vwr code 28 -> nullopt\n");
		return 0;
	}
	if (nother++ < 16)
		log2("q2mbbroker: vwr unhandled code %u -> Status ok\n", code);
	ok(out);
	return 0;
}

/* ---- appops stand-in ("com.android.internal.app.IAppOpsService") ----
 * attachClient() calls AppOpsManager::startWatchingMode for each app-op of a region when its first client comes.
 * Without the service, libpermission.so's getService() (0x8060) looks once a second for 10 s each time, with the
 * region locked.  Our clients are uid 0, which startAppOps() exempts, so the answers themselves do not matter. */
static int aoTx(AIBinder *b, uint32_t code, const AParcel *in, AParcel *out)
{
	static int n;
	(void)b; (void)in;
	if (n++ < 16) log2("q2mbbroker: appops code %u -> allowed\n", code);
	ok(out);
	Wi32(out, 0);   /* MODE_ALLOWED */
	return 0;
}

/* ---- default-namespace loader (same pattern as q2track_ossdk.c / trackinginterface_cli) ---- */
struct dlextinfo {
	uint64_t flags;
	uint64_t reserved_addr;
	uint64_t reserved_size;
	int32_t relro_fd;
	int32_t library_fd;
	uint64_t library_fd_offset;
	void *library_namespace;
};
_Static_assert(sizeof(struct dlextinfo) == 48, "dlextinfo size");
typedef void *(*android_dlopen_ext_fn)(const char *, int, const struct dlextinfo *);
typedef void *(*get_ns_fn)(const char *);

static void *load_default_ns(const char *name)
{
	android_dlopen_ext_fn fn_ext = (android_dlopen_ext_fn)dlsym(NULL, "android_dlopen_ext");
	get_ns_fn fn_ns = (get_ns_fn)dlsym(NULL, "__loader_android_get_exported_namespace");
	void *h = NULL;
	if (!fn_ext || !fn_ns) {
		void *hdl = dlopen("libdl.so", 2);
		if (hdl) {
			if (!fn_ext) fn_ext = (android_dlopen_ext_fn)dlsym(hdl, "android_dlopen_ext");
			if (!fn_ns) fn_ns = (get_ns_fn)dlsym(hdl, "__loader_android_get_exported_namespace");
		}
	}
	if (fn_ext && fn_ns) {
		void *ns = fn_ns("default");
		if (ns) {
			struct dlextinfo ext;
			memset(&ext, 0, sizeof(ext));
			ext.flags = 0x200; /* ANDROID_DLEXT_USE_NAMESPACE */
			ext.library_namespace = ns;
			dlerror();
			h = fn_ext(name, 2 /*RTLD_NOW*/, &ext);
			if (!h)
				log2("q2mbbroker: android_dlopen_ext(default ns) %s failed: %s (trying plain dlopen)\n", name, dlerror());
		}
	}
	if (!h) {
		dlerror();
		h = dlopen(name, 2 /*RTLD_NOW*/);
	}
	return h;
}

static int add_service_retry(AIBinder *binder, const char *name)
{
	int rc = -1;
	for (int i = 0; i < 40; i++) {
		rc = SMadd(binder, name);
		if (rc == 0) {
			log2("q2mbbroker: AServiceManager_addService(\"%s\") = 0 (try %d)\n", name, i);
			return 0;
		}
		log2("q2mbbroker: addService(\"%s\") rc=%d (try %d), retrying\n", name, rc, i);
		usleep(250000);
	}
	return -1;
}

int main(int argc, char **argv)
{
	log2("q2mbbroker: starting (pid %d)\n", getpid());
	void *nb = dlopen("libbinder_ndk.so", 2);
	if (!nb) nb = load_default_ns("libbinder_ndk.so");
	if (!nb) { log2("q2mbbroker: dlopen libbinder_ndk.so failed: %s\n", dlerror()); return 1; }
	if (resolve_ndk(nb) != 0) return 1;

	void *mb = load_default_ns("libmemorybroker.so");
	if (!mb) mb = load_default_ns("/system_ext/lib64/libmemorybroker.so");
	if (!mb) { log2("q2mbbroker: dlopen libmemorybroker.so failed: %s\n", dlerror()); return 1; }
	dlerror();
	typedef void (*reg_fn)(void);
	reg_fn reg = (reg_fn)dlsym(mb, "_ZN12memorybroker15registerServiceEv");
	if (!reg) { log2("q2mbbroker: dlsym registerService failed: %s\n", dlerror()); return 1; }
	log2("q2mbbroker: loaded libmemorybroker.so at %p, registerService=%p\n", mb, (void *)reg);

	if (argc >= 2 && strcmp(argv[1], "check") == 0) {
		log2("q2mbbroker: check OK (binder NDK syms + libmemorybroker.so + registerService resolved; nothing registered)\n");
		return 0;
	}

	/* Start binder pool BEFORE registerService() so in-process callbacks and broker clients are served. */
	Pmax(4);
	Pstart();
	log2("q2mbbroker: binder thread pool started (max 4)\n");

	static AIBinder *g_vf, *g_vw, *g_ao;
	AIBinder_Class *vfCls = Cdef("oculus.internal.IVrFocusService", noc, nod, vfTx);
	AIBinder_Class *vwCls = Cdef("internal.horizonos.vwr.IInteroperableVolumetricWindowManager", noc, nod, vwTx);
	AIBinder_Class *aoCls = Cdef("com.android.internal.app.IAppOpsService", noc, nod, aoTx);
	if (!vfCls || !vwCls || !aoCls) { log2("q2mbbroker: AIBinder_Class_define failed\n"); return 1; }
	g_vf = Bnew(vfCls, NULL);
	g_vw = Bnew(vwCls, NULL);
	g_ao = Bnew(aoCls, NULL);
	if (!g_vf || !g_vw || !g_ao) { log2("q2mbbroker: AIBinder_new failed\n"); return 1; }

	if (add_service_retry(g_vf, "vrfocus") != 0) return 1;
	if (add_service_retry(g_vw, "interoperable_volumetric_window") != 0) return 1;
	if (add_service_retry(g_ao, "appops") != 0) return 1;

	/* Must only be called once per process (__cxa_guard + addService assert). If it aborts, our
	 * external supervisor starts a fresh q2mbbroker process. */
	log2("q2mbbroker: calling memorybroker::registerService() now\n");
	reg();
	log2("q2mbbroker: registerService() returned\n");

	AIBinder *chk = SMcheck("oculus.internal.tracking.IMemoryBrokerService/default");
	if (chk) {
		Bdec(chk);
		log2("q2mbbroker: IMemoryBrokerService/default registered and visible (checkService non-null), serving binder\n");
		for (;;) pause();
	}

	log2("q2mbbroker: ERROR IMemoryBrokerService/default not visible after registerService(); exiting for fresh restart\n");
	return 2;
}
