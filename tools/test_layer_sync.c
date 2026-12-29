// Finished pictures go from one program to another without looking for them (desk-452): two processes with a pretend GPU
// each hand pictures back and forth through the layer's shared semaphores.  Nothing may get lost, also when one side
// only knows the counter (Android's Turnip, or Q2VR_SEMWAKE=0), and the bell must be faster than looking.
//   clang -w -Iimage/src/layer -I<Vulkan headers> tools/test_layer_sync.c -lpthread -o t && ./t     (q2warp_spv.h: see build-q2layer.yml)
#include "../image/src/layer/q2vrdisplay.c"
extern int printf(const char *, ...); extern void exit(int); extern int fork(void); extern int waitpid(int, int *, int); extern int kill(int, int); extern int fflush(void *); extern int getrusage(int, void *);
extern void qsort(void *, size_t, size_t, int (*)(const void *, const void *));
#define CHECK(x, ...) do { if (!(x)) { printf("FAILED %s: ", #x); printf(__VA_ARGS__); printf("\n"); exit(1); } } while (0)
#define N 400

// a GPU: finishes what was submitted in order, each job after a while
struct sem { qmutex m; qcond c; uint64_t v; };
static struct { struct sem *s; uint64_t v; long us; } job[1024]; static volatile unsigned jobs, done; static qmutex jm; static qcond jc;
static volatile uint64_t *stamp; static int live;     // when the GPU was done with picture v
static void up(struct sem *s, uint64_t v) { pthread_mutex_lock(&s->m); if (v > s->v) s->v = v; pthread_cond_broadcast(&s->c); pthread_mutex_unlock(&s->m); }
static void *gpu(void *a)
{
	for (;;) {
		pthread_mutex_lock(&jm); while (done == jobs) pthread_cond_wait(&jc, &jm); unsigned k = done % 1024; pthread_mutex_unlock(&jm);
		sleep_ns(job[k].us * 1000ull); if (stamp) stamp[job[k].v] = now_ns();
		struct sem *s = job[k].s; uint64_t v = job[k].v; pthread_mutex_lock(&jm); done++; pthread_mutex_unlock(&jm); up(s, v);
	}
}
static VkResult f_create(VkDevice d, const void *ci, const void *a, VkSemaphore *o)
{ struct sem *s = malloc(sizeof *s); pthread_mutex_init(&s->m, 0); pthread_cond_init(&s->c, 0); s->v = 0; *o = (VkSemaphore)s; live++; return 0; }
static void f_destroy(VkDevice d, VkSemaphore s, const void *a) { memset((void *)s, 0xee, sizeof(struct sem)); free((void *)s); live--; }
static VkResult f_value(VkDevice d, VkSemaphore x, uint64_t *v) { struct sem *s = (void *)x; pthread_mutex_lock(&s->m); *v = s->v; pthread_mutex_unlock(&s->m); return 0; }
static VkResult f_signal(VkDevice d, const VkSemaphoreSignalInfo *i) { up((void *)i->semaphore, i->value); return 0; }
static VkResult f_wait(VkDevice d, const VkSemaphoreWaitInfo *w, uint64_t to)
{
	struct sem *s = (void *)w->pSemaphores[0]; struct qtimespec t; clock_gettime(Q_CLOCK_REALTIME, &t); int r = 0;
	uint64_t e = t.tv_sec * 1000000000ull + t.tv_nsec + (to > 60000000000ull ? 60000000000ull : to); t.tv_sec = e / 1000000000ull; t.tv_nsec = e % 1000000000ull;
	pthread_mutex_lock(&s->m); while (s->v < w->pValues[0] && !r) r = pthread_cond_timedwait(&s->c, &s->m, &t); r = s->v < w->pValues[0]; pthread_mutex_unlock(&s->m);
	return r ? VK_TIMEOUT : VK_SUCCESS;
}
static long g_us;
static void f_push(VkSemaphore s, uint64_t v)
{ pthread_mutex_lock(&jm); unsigned k = jobs % 1024; job[k].s = (void *)s; job[k].v = v; job[k].us = g_us; jobs++; pthread_cond_broadcast(&jc); pthread_mutex_unlock(&jm); }
static VkResult f_submit(VkQueue q, uint32_t n, const VkSubmitInfo *s, VkFence f)
{ f_push(s->pSignalSemaphores[0], ((const VkTimelineSemaphoreSubmitInfo *)s->pNext)->pSignalSemaphoreValues[0]); return 0; }
static VkResult f_submit2(VkQueue q, uint32_t n, const VkSubmitInfo2 *s, VkFence f) { f_push(s->pSignalSemaphoreInfos[0].semaphore, s->pSignalSemaphoreInfos[0].value); return 0; }

static void *key = &live; static VkDevice dv = (void *)&key; static VkQueue qu = (void *)&key;
static void start(void)
{
	struct dev *d = &devs[0]; d->key = key; d->dev = dv; qthread t;
	d->CreateSemaphore = (void *)f_create; d->DestroySemaphore = (void *)f_destroy; d->GetSemaphoreCounterValue = (void *)f_value;
	d->SignalSemaphore = (void *)f_signal; d->WaitSemaphores = (void *)f_wait; d->QueueSubmit = (void *)f_submit; d->QueueSubmit2 = (void *)f_submit2;
	pthread_mutex_init(&jm, 0); pthread_cond_init(&jc, 0); pthread_create(&t, 0, gpu, 0);
}
static VkSemaphore shared(void)
{
	VkSemaphoreTypeCreateInfo ty = { VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO, 0, VK_SEMAPHORE_TYPE_TIMELINE, 0 };
	VkExportSemaphoreCreateInfo ex = { VK_STRUCTURE_TYPE_EXPORT_SEMAPHORE_CREATE_INFO, &ty, VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_OPAQUE_FD_BIT };
	VkSemaphoreCreateInfo ci = { VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, &ex }; VkSemaphore s = 0;
	CHECK(q_CreateSemaphore(dv, &ci, 0, &s) == 0 && s, "%s", "create"); return s;
}
static void submit(VkSemaphore s, uint64_t v, long us)      // the two kinds in turn
{
	g_us = us;
	if (v & 1) {
		VkTimelineSemaphoreSubmitInfo t = { VK_STRUCTURE_TYPE_TIMELINE_SEMAPHORE_SUBMIT_INFO }; t.signalSemaphoreValueCount = 1; t.pSignalSemaphoreValues = &v;
		VkSubmitInfo i = { VK_STRUCTURE_TYPE_SUBMIT_INFO, &t }; i.signalSemaphoreCount = 1; i.pSignalSemaphores = &s; q_QueueSubmit(qu, 1, &i, 0);
	} else {
		VkSemaphoreSubmitInfo t = { VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, 0, s, v }; VkSubmitInfo2 i = { VK_STRUCTURE_TYPE_SUBMIT_INFO_2 };
		i.signalSemaphoreInfoCount = 1; i.pSignalSemaphoreInfos = &t; q_QueueSubmit2(qu, 1, &i, 0);
	}
}
static VkResult await(VkSemaphore s, uint64_t v) { VkSemaphoreWaitInfo w = { VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO, 0, 0, 1, &s, &v }; return q_WaitSemaphores(dv, &w, 3000000000ull); }

struct page { volatile int pid, fd[2], ready, fin; volatile unsigned long told, found, woke; volatile uint64_t at[2][N + 1], late[2][N + 1]; };
static void side(struct page *p, int me, const char *wake)      // me 0: draws picture v, 1: gets it and draws one back
{
	setenv("Q2VR_SEMWAKE", wake, 1); start(); stamp = p->at[me]; VkSemaphore s[2];
	if (me == 0) {
		for (int k = 0; k < 2; k++) {
			s[k] = shared(); int f = -1; VkSemaphoreGetFdInfoKHR gi = { VK_STRUCTURE_TYPE_SEMAPHORE_GET_FD_INFO_KHR, 0, s[k], VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_OPAQUE_FD_BIT };
			CHECK(q_GetSemaphoreFdKHR(dv, &gi, &f) == 0, "%s", "export"); p->fd[k] = f;
		}
		p->pid = getpid(); __atomic_store_n(&p->ready, 1, __ATOMIC_RELEASE);
	} else {
		while (!__atomic_load_n(&p->ready, __ATOMIC_ACQUIRE)) sleep_ns(1000000);
		for (int k = 0; k < 2; k++) {
			char n[64]; snprintf(n, sizeof n, "/proc/%d/fd/%d", p->pid, p->fd[k]); int f = open(n, Q_O_RDWR); CHECK(f >= 0, "%s", n);
			f_create(dv, 0, 0, &s[k]); VkImportSemaphoreFdInfoKHR ii = { VK_STRUCTURE_TYPE_IMPORT_SEMAPHORE_FD_INFO_KHR, 0, s[k], 0, VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_OPAQUE_FD_BIT, f };
			CHECK(q_ImportSemaphoreFdKHR(dv, &ii) == 0, "%s", "import");
		}
	}
	for (uint64_t v = 1; v <= N; v++) for (int turn = 0; turn < 2; turn++) {
		if (turn == me) submit(s[me], v, 700 + (v * 7919) % 1500);
		else { CHECK(await(s[turn], v) == VK_SUCCESS, "picture %d never came", (int)v); p->late[turn][v] = now_ns() - p->at[turn][v]; }
	}
	long u[18]; getrusage(0, u);   // u[16]: how often this process woke up
	pthread_mutex_lock(&g_semlock); __atomic_add_fetch(&p->told, g_sem_told, __ATOMIC_SEQ_CST); __atomic_add_fetch(&p->found, g_sem_found, __ATOMIC_SEQ_CST); __atomic_add_fetch(&p->woke, u[16], __ATOMIC_SEQ_CST); pthread_mutex_unlock(&g_semlock);
	__atomic_add_fetch(&p->fin, 1, __ATOMIC_SEQ_CST); while (p->fin < 2) sleep_ns(1000000);
	for (int k = 0; k < 2; k++) q_DestroySemaphore(dv, s[k], 0);
	CHECK(live == 0 && g_semhi == 0, "%d left", live); exit(0);
}
static int cmp(const void *a, const void *b) { uint64_t x = *(uint64_t *)a, y = *(uint64_t *)b; return x < y ? -1 : x > y; }
static long run(const char *a, const char *b, const char *what)
{
	struct page *p = mmap(0, sizeof *p, 3, 0x21 /*SHARED|ANONYMOUS*/, -1, 0); int pid[2], bad = 0;
	fflush(0); for (int k = 0; k < 2; k++) if (!(pid[k] = fork())) side(p, k, k ? b : a);
	for (int k = 0, st; k < 2; k++) { waitpid(-1, &st, 0); if (st && !bad++) { kill(pid[0], 9); kill(pid[1], 9); } }
	CHECK(!bad, "%s", what);
	uint64_t *l = malloc(2 * N * 8); for (int k = 0; k < 2 * N; k++) l[k] = p->late[k & 1][k / 2 + 1]; qsort(l, 2 * N, 8, cmp);
	long mid = l[N] / 1000; printf("%-34s half within %4ld us, 95 %% within %4ld us; %lu announced, %lu found by looking; %lu wake-ups per picture\n", what, mid, (long)l[2 * N * 95 / 100] / 1000, p->told, p->found, p->woke / (2 * N));
	if (*a == '1' && *b == '1') CHECK(p->told > 9 * p->found, "%s", "too few were announced");
	munmap(p, sizeof *p); free(l); return mid;
}
int main(void)
{
	unlink("/dev/shm/q2sembell");
	long look = run("0", "0", "both look (as before)"), ring = run("1", "1", "both ring"); run("1", "0", "one only knows the counter"); run("0", "1", "the other only knows the counter");
	CHECK(ring < look, "%ld us, looking: %ld", ring, look);
	setenv("Q2VR_SEMWAKE", "1", 1); start();                // gone right after its last picture, while a thread still waits for it
	for (int k = 0; k < 300; k++) { VkSemaphore s = shared(); submit(s, 1, 50); submit(s, 2, 50); if (k % 3) CHECK(await(s, 2) == 0, "%d", k); else for (int busy = 1; busy; sleep_ns(20000)) { pthread_mutex_lock(&jm); busy = done != jobs; pthread_mutex_unlock(&jm); } sleep_ns(100000); q_DestroySemaphore(dv, s, 0); }
	CHECK(live == 0 && g_semhi == 0 && g_semqn == 0, "%d left", live);
	printf("test_layer_sync: OK\n"); return 0;
}
