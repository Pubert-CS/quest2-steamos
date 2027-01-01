/* Lets Valve's PC streaming client (vrlink) use the Quest 3S's video decoder. Preloaded into it by vrlink-env.sh.
 * vrlink talks to the decoder as mainline Linux has it. The 3S's msm_video driver nearly does the same; the differences:
 *   stream data: mainline lends its own memory (MMAP), this driver only takes dma-buf -> we make the buffers and lend those
 *   Q08C (compressed 8 bit) is called Q12C here; Q10C has the same name
 *   after a size change it offers its packed formats, vrlink expects to be offered NV12 or P010
 *   it holds pictures back to sort them unless told not to
 * (The Quest 2's driver is an older one that differs much more: image/src/pcvr/q2vdec.c.)
 * On the headset: gcc -O2 -Wall -fPIC -shared -o libq3vdec.so q3vdec.c -ldl -lpthread    Log: Q2VDEC_LOG=1 (stderr)
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/dma-heap.h>
#include <linux/videodev2.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#define DECODER "/dev/video32"
#define CAP V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE
#define OUT V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE
#define MAXBUF 32
#define VIDC(n) (0x00992000 + (n))   /* msm_video's own settings, as v4l2-ctl -L lists them */
#define Q08C v4l2_fourcc('Q', '0', '8', 'C')
#define Q12C v4l2_fourcc('Q', '1', '2', 'C')
#define Q10C v4l2_fourcc('Q', '1', '0', 'C')
#define P010 v4l2_fourcc('P', '0', '1', '0')

static struct dec { int used, fd, n; struct { int fd; size_t n; } in[MAXBUF]; uint32_t size, piclen; pthread_mutex_t mu; } D[4];
static pthread_mutex_t open_mu = PTHREAD_MUTEX_INITIALIZER;
static int (*r_open)(const char *, int, ...), (*r_open64)(const char *, int, ...), (*r_ioctl)(int, unsigned long, ...), (*r_close)(int);
static void *(*r_mmap)(void *, size_t, int, int, int, off_t);

__attribute__((constructor)) static void init(void)
{
	r_open = dlsym(RTLD_NEXT, "open"); r_open64 = dlsym(RTLD_NEXT, "open64"); r_ioctl = dlsym(RTLD_NEXT, "ioctl");
	r_close = dlsym(RTLD_NEXT, "close"); r_mmap = dlsym(RTLD_NEXT, "mmap");
}
#define L(...) do { if (getenv("Q2VDEC_LOG")) { int e_ = errno; fprintf(stderr, "q3vdec: " __VA_ARGS__); fputc('\n', stderr); errno = e_; } } while (0)

static struct dec *find(int fd)
{
	if (fd >= 0) for (int i = 0; i < 4; i++) if (__atomic_load_n(&D[i].used, __ATOMIC_ACQUIRE) && D[i].fd == fd) return &D[i];
	return NULL;
}
static void drop(struct dec *d) { while (d->n) r_close(d->in[--d->n].fd); }

static int opened(int fd)
{
	if (fd < 0) { L("open: %s", strerror(errno)); return fd; }
	pthread_mutex_lock(&open_mu);
	for (int i = 0; i < 4; i++) if (!D[i].used) {
		memset(&D[i], 0, sizeof D[i]); pthread_mutex_init(&D[i].mu, NULL); D[i].fd = fd;
		__atomic_store_n(&D[i].used, 1, __ATOMIC_RELEASE); L("decoder opened"); break;
	}
	pthread_mutex_unlock(&open_mu);
	return fd;
}
#define OPEN(name) int name(const char *p, int fl, ...) { mode_t m = 0; if (fl & (O_CREAT | __O_TMPFILE)) { va_list a; va_start(a, fl); m = va_arg(a, mode_t); va_end(a); } \
	if (!r_##name) init(); \
	return !strcmp(p, DECODER) ? opened(r_##name(p, fl | O_NONBLOCK, m)) : r_##name(p, fl, m); }
OPEN(open)
OPEN(open64)

int close(int fd)
{
	if (!r_close) init();
	struct dec *d = find(fd);
	if (!d) return r_close(fd);
	pthread_mutex_lock(&d->mu);
	int r = r_close(fd); drop(d);
	__atomic_store_n(&d->used, 0, __ATOMIC_RELEASE);
	pthread_mutex_unlock(&d->mu); L("decoder closed");
	return r;
}

static void *do_mmap(void *a, size_t n, int prot, int fl, int fd, off_t off)
{
	if (!r_mmap) init();
	struct dec *d = find(fd); size_t i = off >> 12;
	if (!d) return r_mmap(a, n, prot, fl, fd, off);
	if (i >= (size_t)d->n) { errno = EINVAL; return MAP_FAILED; }
	return r_mmap(a, n, prot, fl, d->in[i].fd, 0);
}
void *mmap(void *a, size_t n, int prot, int fl, int fd, off_t off) { return do_mmap(a, n, prot, fl, fd, off); }
void *mmap64(void *a, size_t n, int prot, int fl, int fd, off64_t off) { return do_mmap(a, n, prot, fl, fd, off); }

static int drv(struct dec *d, unsigned long rq, void *a, const char *what)
{
	int r = r_ioctl(d->fd, rq, a);
	if (r && errno != EAGAIN) L("%s: %s", what, strerror(errno));
	return r;
}
static void set(struct dec *d, uint32_t id, int v, const char *what) { struct v4l2_control c = { id, v }; drv(d, VIDIOC_S_CTRL, &c, what); }

static int s_fmt(struct dec *d, struct v4l2_format *f)
{
	struct v4l2_pix_format_mplane *m = &f->fmt.pix_mp;
	if (f->type == OUT) {
		if (!m->width || !m->height) m->width = 1920, m->height = 1920;   /* not known yet: the stream tells */
		m->num_planes = 1;
		if (drv(d, VIDIOC_S_FMT, f, "stream format")) return -1;
		d->size = m->plane_fmt[0].sizeimage;
		set(d, V4L2_CID_MPEG_VIDEO_DEC_DISPLAY_DELAY_ENABLE, 1, "display delay on"); set(d, V4L2_CID_MPEG_VIDEO_DEC_DISPLAY_DELAY, 0, "display delay");
		set(d, VIDC(3), 1, "low latency"); set(d, VIDC(42), 0, "priority"); set(d, VIDC(5), 90 << 16, "frame rate"); set(d, VIDC(6), 240 << 16, "operating rate");
		return 0;
	}
	uint32_t want = m->pixelformat;
	if (want == Q08C) m->pixelformat = Q12C;
	if (drv(d, VIDIOC_S_FMT, f, "picture format")) return -1;
	if (m->pixelformat == Q12C) m->pixelformat = Q08C;
	d->piclen = m->plane_fmt[0].sizeimage;
	L("pictures %ux%u %.4s (asked for %.4s), %u bytes, line %u", m->width, m->height, (char *)&m->pixelformat, (char *)&want, d->piclen, m->plane_fmt[0].bytesperline);
	return 0;
}
static int g_fmt(struct dec *d, struct v4l2_format *f)
{
	if (drv(d, VIDIOC_G_FMT, f, "get format")) return -1;
	struct v4l2_pix_format_mplane *m = &f->fmt.pix_mp;
	if (f->type != CAP) return 0;
	struct v4l2_fmtdesc e = { .type = CAP }; int ten = 0;   /* G_FMT names an 8 bit format for a 10 bit stream too; this list is right */
	for (; !r_ioctl(d->fd, VIDIOC_ENUM_FMT, &e); e.index++) { L("offers %.4s", (char *)&e.pixelformat); ten |= e.pixelformat == Q10C || e.pixelformat == P010; }
	m->pixelformat = ten ? P010 : V4L2_PIX_FMT_NV12;
	return 0;
}
static int reqbufs(struct dec *d, struct v4l2_requestbuffers *r)
{
	uint32_t mem = r->memory; int ours = r->type == OUT && mem == V4L2_MEMORY_MMAP;
	if (r->count > MAXBUF) r->count = MAXBUF;
	if (ours) r->memory = V4L2_MEMORY_DMABUF;
	int ret = drv(d, VIDIOC_REQBUFS, r, "buffers"); r->memory = mem;
	if (ret || !ours) return ret;
	drop(d);
	int heap = r_open("/dev/dma_heap/system", O_RDWR | O_CLOEXEC);
	while (d->n < (int)r->count) {
		struct dma_heap_allocation_data a = { .len = (d->size + 4095) & ~4095ul, .fd_flags = O_RDWR | O_CLOEXEC };
		if (heap < 0 || r_ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &a)) { int e = errno; L("no memory for stream data: %s", strerror(e)); if (heap >= 0) r_close(heap); errno = e; return -1; }
		d->in[d->n].n = a.len; d->in[d->n++].fd = a.fd;
	}
	if (heap >= 0) r_close(heap);
	return 0;
}
static int buffer(struct dec *d, unsigned long rq, struct v4l2_buffer *b)
{
	struct v4l2_plane *p = b->m.planes;
	if (b->type == CAP) {
		if (rq == VIDIOC_QBUF && p && b->length) {
			off_t real = lseek(p->m.fd, 0, SEEK_END);   /* the decoder would write past the end of a smaller one */
			if (real >= 0 && real < (off_t)d->piclen) { L("picture buffer %u has %ld bytes, needed %u", b->index, (long)real, d->piclen); errno = EINVAL; return -1; }
		}
		return drv(d, rq, b, rq == VIDIOC_QBUF ? "queue picture" : rq == VIDIOC_DQBUF ? "take picture" : "ask for buffer");
	}
	if (!p || !b->length || (rq != VIDIOC_DQBUF && b->index >= (uint32_t)d->n)) { errno = EINVAL; return -1; }
	if (rq == VIDIOC_QUERYBUF) { b->flags = 0; b->length = 1; p->length = d->in[b->index].n; p->m.mem_offset = b->index << 12; return 0; }
	if (rq == VIDIOC_QBUF) { p->m.fd = d->in[b->index].fd; p->length = d->in[b->index].n; }
	b->memory = V4L2_MEMORY_DMABUF;
	int r = drv(d, rq, b, rq == VIDIOC_QBUF ? "queue stream data" : "take stream data back");
	b->memory = V4L2_MEMORY_MMAP; if (!r) p->m.mem_offset = b->index << 12;
	return r;
}

int ioctl(int fd, unsigned long rq, ...)
{
	va_list ap; va_start(ap, rq); void *a = va_arg(ap, void *); va_end(ap);
	if (!r_ioctl) init();
	struct dec *d = find(fd); int r;
	if (!d) return r_ioctl(fd, rq, a);
	rq = (uint32_t)rq;
	pthread_mutex_lock(&d->mu);
	switch (rq) {
	case VIDIOC_S_FMT: r = s_fmt(d, a); break;
	case VIDIOC_G_FMT: r = g_fmt(d, a); break;
	case VIDIOC_REQBUFS: r = reqbufs(d, a); break;
	case VIDIOC_QUERYBUF: case VIDIOC_QBUF: case VIDIOC_DQBUF: r = buffer(d, rq, a); break;
	case VIDIOC_STREAMON: r = drv(d, rq, a, "start"); break;
	case VIDIOC_STREAMOFF: r = drv(d, rq, a, "stop"); break;
	default: r = r_ioctl(fd, rq, a);
	}
	int e = errno; pthread_mutex_unlock(&d->mu); errno = e;
	return r;
}
