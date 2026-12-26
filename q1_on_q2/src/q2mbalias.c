// SPDX-License-Identifier: MIT
/*
 * q2mbalias: RAM-only helper inside island chroot.  Queries interface descriptors of
 * IMemoryBrokerService/native (and other services for diagnostics) via
 * AIBinder->getBinder()->getInterfaceDescriptor().  If /native is an
 * IMemoryBrokerService, optionally registers it as IMemoryBrokerService/default
 * via AServiceManager_addService ("alias"), or removes that registration ("unregister").
 */
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>

void *dlopen(const char *, int);
void *dlsym(void *, const char *);
char *dlerror(void);
int vsnprintf(char *, size_t, const char *, va_list);
long write(int, const void *, size_t);
void *memset(void *, int, size_t);
int strcmp(const char *, const char *);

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

/* x0 = fn, x1 = sret ptr (x8), x2 = arg0 (x0); tail-branch so fn returns to our caller */
__asm__(".text\n.global sret_call1\n.type sret_call1, %function\nsret_call1:\n\tmov x16, x0\n\tmov x8, x1\n\tmov x0, x2\n\tbr x16\n");
extern void sret_call1(void *fn, void *sret, void *arg0);

static void out1(const char *fmt, ...)
{
	char b[640];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(b, sizeof(b), fmt, ap);
	va_end(ap);
	if (n > 0) write(1, b, (size_t)(n < (int)sizeof(b) ? n : (int)sizeof(b) - 1));
}

#define NATIVE_SVC "oculus.internal.tracking.IMemoryBrokerService/native"
#define DEFAULT_SVC "oculus.internal.tracking.IMemoryBrokerService/default"
#define TRACKING_SVC "oculus.internal.tracking.ITrackingService/default"

static int desc_of(void *aib, char *out, int max)
{
	memset(out, 0, max);
	if (!aib) return -1;
	void **avt = *(void ***)aib;
	if (!avt || !avt[2]) return -2;
	uint64_t sp_ib[2] = {0, 0};
	sret_call1(avt[2], sp_ib, aib);
	void *ib = (void *)sp_ib[0];
	if (!ib) return -3;
	void **ivt = *(void ***)ib;
	if (!ivt || !ivt[1]) return -4;
	void *s16 = ((void *(*)(void *))ivt[1])(ib);
	const uint16_t *u = s16 ? *(const uint16_t **)s16 : NULL;
	if (!u) return -5;
	int n = 0;
	while (n < max - 1 && n < 220) {
		uint16_t c = u[n];
		if (!c) break;
		out[n++] = (c < 128) ? (char)c : '?';
	}
	out[n] = 0;
	return n;
}

int main(int argc, char **argv)
{
	const char *mode = argc > 1 ? argv[1] : "alias";
	void *nb_lib = dlopen("libbinder_ndk.so", 2);
	if (!nb_lib) {
		out1("dlopen libbinder_ndk.so failed: %s\n", dlerror());
		return 1;
	}
	void (*p_start)(void) = dlsym(nb_lib, "ABinderProcess_startThreadPool");
	void (*p_max)(int) = dlsym(nb_lib, "ABinderProcess_setThreadPoolMaxThreadCount");
	void *(*p_check)(const char *) = dlsym(nb_lib, "AServiceManager_checkService");
	int (*p_add)(void *, const char *) = dlsym(nb_lib, "AServiceManager_addService");
	int (*p_unreg)(void *, const char *) = dlsym(nb_lib, "AServiceManager_tryUnregister");
	if (p_max && p_start) { p_max(4); p_start(); }

	char desc[240];
	void *ts = p_check(TRACKING_SVC);
	int dn = desc_of(ts, desc, sizeof(desc));
	out1("ITrackingService/default binder=%p desc(rc=%d)=\"%s\"\n", ts, dn, desc);

	void *def0 = p_check(DEFAULT_SVC);
	desc_of(def0, desc, sizeof(desc));
	out1("before: default binder=%p desc=\"%s\"\n", def0, def0 ? desc : "(null)");

	if (!strcmp(mode, "unregister")) {
		if (!def0) { out1("default absent\n"); return 0; }
		int rc = p_unreg ? p_unreg(def0, DEFAULT_SVC) : -999;
		out1("tryUnregister(default) -> %d, now=%p\n", rc, p_check(DEFAULT_SVC));
		return 0;
	}

	void *nat = p_check(NATIVE_SVC);
	int dn2 = desc_of(nat, desc, sizeof(desc));
	char nat_desc[240];
	for (int i = 0; i < 240; i++) nat_desc[i] = desc[i];
	out1("native binder=%p desc(rc=%d)=\"%s\"\n", nat, dn2, nat_desc);
	if (!nat) return 2;

	int is_mb = (dn2 > 0 && strcmp(nat_desc, "oculus.internal.tracking.IMemoryBrokerService") == 0);
	if (!strcmp(mode, "check")) {
		out1("check only: is_IMemoryBrokerService=%d\n", is_mb);
		return is_mb ? 0 : 3;
	}
	if (!is_mb) {
		out1("native is NOT IMemoryBrokerService; refusing to alias\n");
		return 3;
	}

	int st = p_add ? p_add(nat, DEFAULT_SVC) : -999;
	void *def1 = p_check(DEFAULT_SVC);
	char defdesc[240];
	desc_of(def1, defdesc, sizeof(defdesc));
	out1("addService(default) -> %d; default now=%p desc=\"%s\"\n", st, def1, def1 ? defdesc : "(null)");
	return (st == 0 && def1) ? 0 : 4;
}
