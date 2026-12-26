// SPDX-License-Identifier: MIT
/*
 * q2mbroker: IMemoryBrokerService/default for the island.  On a stock Quest it runs inside Android's system_server.
 * Without it Meta's tracker keeps its regions as "private shared memory" (libmemorybrokerclient.so) and every
 * libossdk client reads zeros: no head pose, controllers, buttons or hands.
 * Meta's own (libmemorybroker.so registerService) also needs Android's app-ops, package and window services; this
 * one hands out the same memory without asking them.  Read from firmware 52371960023100150 (libmemorybroker.so,
 * memorybrokerservice-aidl-V2-ndk.so):
 *   1 getSharedMemoryFileDescriptor(ITrackingServiceClient, byte type, byte specifier) -> MemoryAllocation
 *   2 unregisterClient(ITrackingServiceClient)
 *   3 registerSharedMemory(IMemoryBrokerClient, byte type, byte specifier, int payloadSize); the memory goes back
 *     through IMemoryBrokerClient.onMemoryReallocation(MemoryAllocation) (call 1) before 3 returns
 *   MemoryAllocation { fd, int mappedSize, int payloadSize, int payloadOffset }; payloadOffset is 16, before it a
 *   header { u32 writes begun, u32 writes done, u8 moved[2] }: moved[done & 1] = 1 tells clients to ask again.
 * ponytail: any island process gets any region, writable; everything in there is ours and runs as root.
 */
typedef unsigned char u8; typedef unsigned int u32; typedef unsigned long size_t;
void *dlopen(const char *, int); void *dlsym(void *, const char *);
int dprintf(int, const char *, ...); long syscall(long, ...); int ftruncate(int, long);
void *mmap(void *, size_t, int, int, int, long); int munmap(void *, size_t); int close(int);
typedef struct AIBinder AIBinder; typedef struct AParcel AParcel; typedef struct AIBinder_Class AIBinder_Class; typedef struct AStatus AStatus;
typedef int st_t;
#define NDK(X) \
	X(AIBinder_Class *, AIBinder_Class_define, (const char *, void *(*)(void *), void (*)(void *), st_t (*)(AIBinder *, u32, const AParcel *, AParcel *))) \
	X(AIBinder *, AIBinder_new, (const AIBinder_Class *, void *)) X(int, AIBinder_associateClass, (AIBinder *, const AIBinder_Class *)) \
	X(st_t, AIBinder_prepareTransaction, (AIBinder *, AParcel **)) X(st_t, AIBinder_transact, (AIBinder *, u32, AParcel **, AParcel **, u32)) \
	X(void, AIBinder_decStrong, (AIBinder *)) X(st_t, AServiceManager_addService, (AIBinder *, const char *)) \
	X(int, ABinderProcess_setThreadPoolMaxThreadCount, (u32)) X(void, ABinderProcess_joinThreadPool, (void)) \
	X(AStatus *, AStatus_newOk, (void)) X(AStatus *, AStatus_fromExceptionCode, (int)) X(void, AStatus_delete, (AStatus *)) \
	X(st_t, AParcel_writeStatusHeader, (AParcel *, const AStatus *)) X(st_t, AParcel_writeInt32, (AParcel *, int)) \
	X(st_t, AParcel_writeParcelFileDescriptor, (AParcel *, int)) X(int, AParcel_getDataPosition, (const AParcel *)) \
	X(st_t, AParcel_setDataPosition, (const AParcel *, int)) X(void, AParcel_delete, (AParcel *)) \
	X(st_t, AParcel_readStrongBinder, (const AParcel *, AIBinder **)) X(st_t, AParcel_readByte, (const AParcel *, signed char *)) \
	X(st_t, AParcel_readInt32, (const AParcel *, int *))
#define DECL(r, n, a) static r (*n) a;
NDK(DECL)

#define HDR 16
struct region { signed char type, spec; int size, fd; u32 *hdr; };
static struct region R[96]; static int NR;
static AIBinder_Class *hostCls;

static struct region *find(signed char type, signed char spec)
{
	for (int i = 0; i < NR; i++) if (R[i].type == type && R[i].spec == spec) return &R[i];
	return 0;
}
static void mark(u32 *h, u8 moved)
{
	u32 n = __atomic_fetch_add(&h[0], 1, __ATOMIC_ACQ_REL);
	((volatile u8 *)h)[8 + !(n & 1)] = moved;
	__atomic_fetch_add(&h[1], 1, __ATOMIC_ACQ_REL);
}
static st_t write_alloc(AParcel *p, const struct region *r)
{
	st_t e = AParcel_writeInt32(p, 1);                        // not null
	int start = AParcel_getDataPosition(p);
	e |= AParcel_writeInt32(p, 0);
	e |= AParcel_writeParcelFileDescriptor(p, r->fd);
	e |= AParcel_writeInt32(p, r->size + HDR); e |= AParcel_writeInt32(p, r->size); e |= AParcel_writeInt32(p, HDR);
	int end = AParcel_getDataPosition(p);
	e |= AParcel_setDataPosition(p, start); e |= AParcel_writeInt32(p, end - start); e |= AParcel_setDataPosition(p, end);
	return e;
}
static void status(AParcel *o, int exception)
{
	AStatus *s = exception ? AStatus_fromExceptionCode(exception) : AStatus_newOk();
	AParcel_writeStatusHeader(o, s); AStatus_delete(s);
}
static int host(AIBinder *b, signed char type, signed char spec, int size)
{
	struct region n = { type, spec, size, -1, 0 }, *r = find(type, spec);
	if (size <= 0 || (!r && NR == (int)(sizeof R / sizeof R[0])) || !AIBinder_associateClass(b, hostCls)) return -1;
	n.fd = (int)syscall(279 /* memfd_create, arm64 */, "MemoryBroker", 1 /* close on exec */);
	if (n.fd < 0 || ftruncate(n.fd, (long)size + HDR)) { if (n.fd >= 0) close(n.fd); return -2; }
	n.hdr = mmap(0, HDR, 3, 1, n.fd, 0);
	if (n.hdr == (void *)-1) { close(n.fd); return -3; }
	mark(n.hdr, 0);
	AParcel *in = 0, *out = 0;
	st_t e = AIBinder_prepareTransaction(b, &in);
	if (!e) e = write_alloc(in, &n);
	if (!e) e = AIBinder_transact(b, 1, &in, &out, 0);
	if (in) AParcel_delete(in);
	if (out) AParcel_delete(out);
	if (e) { munmap(n.hdr, HDR); close(n.fd); return e; }
	if (r) { mark(r->hdr, 1); munmap(r->hdr, HDR); close(r->fd); } else r = &R[NR++];
	*r = n;
	return 0;
}
static st_t tx(AIBinder *self, u32 code, const AParcel *in, AParcel *out)
{
	(void)self;
	AIBinder *b = 0; signed char type = -1, spec = -1; int size = 0;
	switch (code) {
	case 1: case 3:
		if (AParcel_readStrongBinder(in, &b) || AParcel_readByte(in, &type) || AParcel_readByte(in, &spec) ||
		    (code == 3 && AParcel_readInt32(in, &size)) || !b) { if (b) AIBinder_decStrong(b); return -22; }
		if (code == 3) {
			int e = host(b, type, spec, size);
			dprintf(1, "registerSharedMemory(type %d/%d, %d bytes): %d\n", type, spec, size, e);
			status(out, e ? -5 /* illegal state: the tracker aborts on "security" and "illegal argument" */ : 0);
		} else {
			struct region *r = find(type, spec);
			dprintf(1, "getSharedMemoryFileDescriptor(type %d/%d): %s\n", type, spec, r ? "ok" : "no host yet");
			status(out, r ? 0 : -1);
			if (r) write_alloc(out, r);
		}
		AIBinder_decStrong(b);
		return 0;
	case 2: status(out, 0); return 0;
	case 0xffffff: status(out, 0); return AParcel_writeInt32(out, 2);   // getInterfaceVersion
	}
	return -74;                                                           // STATUS_UNKNOWN_TRANSACTION
}
static void *create(void *a) { return a; }
static void destroy(void *a) { (void)a; }
static st_t none(AIBinder *b, u32 c, const AParcel *i, AParcel *o) { (void)b; (void)c; (void)i; (void)o; return -74; }

int main(void)
{
	void *l = dlopen("libbinder_ndk.so", 2);
#define LOAD(r, n, a) if (!l || !(*(void **)&n = dlsym(l, #n))) { dprintf(1, "missing " #n "\n"); return 1; }
	NDK(LOAD)
	hostCls = AIBinder_Class_define("oculus.internal.tracking.IMemoryBrokerClient", create, destroy, none);
	AIBinder_Class *c = AIBinder_Class_define("oculus.internal.tracking.IMemoryBrokerService", create, destroy, tx);
	ABinderProcess_setThreadPoolMaxThreadCount(0);                        // this thread answers everything: no locks above
	st_t e = AServiceManager_addService(AIBinder_new(c, 0), "oculus.internal.tracking.IMemoryBrokerService/default");
	dprintf(1, "addService IMemoryBrokerService/default: %d\n", e);
	if (e) return 1;
	ABinderProcess_joinThreadPool();
	return 1;
}
#ifndef Q2TEST
void __libc_init(void *, void (*)(void), int (*)(int, char **, char **), const void *) __attribute__((noreturn));
static int main3(int c, char **v, char **e) { (void)c; (void)v; (void)e; return main(); }
__attribute__((used)) static void start_c(void *raw) { static const void *const none3[3]; __libc_init(raw, 0, main3, none3); }
__asm__(".text\n.global _start\n.type _start, %function\n_start:\n\tmov x29, #0\n\tmov x30, #0\n\tmov x0, sp\n\tb start_c\n");
#endif
