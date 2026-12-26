// PC check of q1_on_q2/src/q2mbroker.c against a pretend libbinder_ndk (x86-64 Linux):
//   cc -DQ2TEST -o /tmp/t tools/test_mbroker.c && /tmp/t
#define _GNU_SOURCE
#include <assert.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/mman.h>
#undef NDEBUG
#define mmap q2_mmap
#define munmap q2_munmap
#define dlopen q2_dlopen
#define dlsym q2_dlsym
#define syscall q2_syscall
#define ftruncate q2_ftruncate
#define dprintf q2_dprintf
#define close q2_close
#define main broker_main
#include "../q1_on_q2/src/q2mbroker.c"
#undef mmap
#undef munmap
#undef syscall
#undef ftruncate
#undef close
#undef main
void *q2_mmap(void *a, size_t n, int p, int f, int d, long o) { return mmap(a, n, p, f, d, o); }
int q2_munmap(void *a, size_t n) { return munmap(a, n); }
int q2_ftruncate(int f, long n) { return ftruncate(f, n); }
int q2_close(int f) { return close(f); }
long q2_syscall(long n, ...) { assert(n == 279); return memfd_create("t", 1); }
int q2_dprintf(int f, const char *s, ...) { (void)f; (void)s; return 0; }
struct AParcel { int w[64], pos, len; };
static struct AParcel in, out, sent; static int sent_code, exc, added;
static int put(struct AParcel *p, int v) { p->w[p->pos++] = v; if (p->pos > p->len) p->len = p->pos; return 0; }
static int get(const struct AParcel *p) { return ((struct AParcel *)p)->w[((struct AParcel *)p)->pos++]; }
static st_t f_i32(AParcel *p, int v) { return put(p, v); }
static int f_pos(const AParcel *p) { return p->pos * 4; }
static st_t f_seek(const AParcel *p, int v) { ((AParcel *)p)->pos = v / 4; return 0; }
static st_t f_rb(const AParcel *p, AIBinder **b) { get(p); *b = (AIBinder *)&in; return 0; }
static st_t f_r8(const AParcel *p, signed char *v) { *v = (signed char)get(p); return 0; }
static st_t f_r32(const AParcel *p, int *v) { *v = get(p); return 0; }
static AStatus *f_ok(void) { exc = 0; return 0; }
static AStatus *f_exc(int e) { exc = e; return 0; }
static st_t f_prep(AIBinder *b, AParcel **p) { (void)b; memset(&sent, 0, sizeof sent); *p = &sent; return 0; }
static st_t f_tx(AIBinder *b, u32 c, AParcel **i, AParcel **o, u32 f) { (void)b; (void)o; assert(!f && *i == &sent); sent_code = (int)c; *i = 0; return 0; }
static int f_one() { return 1; }
static st_t f_add(AIBinder *b, const char *n) { (void)b; added = !strcmp(n, "oculus.internal.tracking.IMemoryBrokerService/default"); return 0; }
static int f_zero() { return 0; }
void *q2_dlopen(const char *n, int f) { (void)n; (void)f; return &in; }
void *q2_dlsym(void *h, const char *n)
{
	(void)h;
	static const struct { const char *n; void *f; } T[] = {
		{ "AParcel_writeInt32", f_i32 }, { "AParcel_writeParcelFileDescriptor", f_i32 }, { "AParcel_getDataPosition", f_pos }, { "AParcel_setDataPosition", f_seek },
		{ "AParcel_readStrongBinder", f_rb }, { "AParcel_readByte", f_r8 }, { "AParcel_readInt32", f_r32 }, { "AStatus_newOk", f_ok }, { "AStatus_fromExceptionCode", f_exc },
		{ "AIBinder_prepareTransaction", f_prep }, { "AIBinder_transact", f_tx }, { "AIBinder_associateClass", f_one }, { "AServiceManager_addService", f_add } };
	for (unsigned i = 0; i < sizeof T / sizeof *T; i++) if (!strcmp(T[i].n, n)) return T[i].f;
	return f_zero;
}
static void call(int code, int type, int spec, int size)
{
	memset(&in, 0, sizeof in); memset(&out, 0, sizeof out); exc = 99;
	put(&in, 1); put(&in, type); put(&in, spec); put(&in, size); in.pos = 0;
	assert(tx(0, (u32)code, &in, &out) == 0);
}
static void check_alloc(const struct AParcel *p, int size)      // 1, byte length, fd, mapped, payload, offset
{
	assert(p->len == 6 && p->w[0] == 1 && p->w[1] == 20 && p->w[3] == size + 16 && p->w[4] == size && p->w[5] == 16);
	assert(lseek(p->w[2], 0, SEEK_END) == size + 16);
}
int main(void)
{
	broker_main(); assert(added);
	call(1, 13, 0, 0); assert(exc == -1 && out.len == 0);            // client before the tracker
	call(3, 13, 0, 200); assert(exc == 0 && sent_code == 1); check_alloc(&sent, 200);
	u8 *h = mmap(0, 216, PROT_READ | PROT_WRITE, MAP_SHARED, sent.w[2], 0); int fd = sent.w[2];
	u32 *n = (u32 *)h; assert(n[0] == 1 && n[1] == 1 && h[8 + (n[1] & 1)] == 0);
	h[16] = 42;                                                        // the tracker writes ...
	call(1, 13, 0, 0); assert(exc == 0 && out.w[2] == fd); check_alloc(&out, 200);
	u8 *c = mmap(0, 216, PROT_READ, MAP_SHARED, out.w[2], 0); assert(c[16] == 42);   // ... and a client reads it
	call(1, 13, 1, 0); assert(exc == -1);
	call(3, 13, 0, 400); assert(exc == 0 && NR == 1); check_alloc(&sent, 400);        // tracker restarted: old region says "moved"
	assert(n[0] == 2 && n[1] == 2 && c[8 + (n[1] & 1)] == 1);
	call(3, 1, 0, 0); assert(exc == -5 && NR == 1);
	puts("ok");
	return 0;
}
