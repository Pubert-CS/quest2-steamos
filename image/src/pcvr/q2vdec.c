/* q2vdec - lets a program written for the mainline Linux video decoder interface use the Quest 2's decoder.
 *
 * Valve's PC streaming client (vrlink) decodes with a stateful V4L2 decoder as mainline Linux has it.  The Quest's 4.19
 * kernel has Qualcomm's own msm_vidc driver: same hardware, different rules.  This library is preloaded into vrlink and
 * translates, only for file descriptors opened on the decoder:
 *
 *   mainline (what vrlink does)                     msm_vidc (what the kernel wants)
 *   input buffers MMAP                              descriptors in USERPTR buffers -> ION buffers of our own
 *   picture buffers DMABUF, one plane               the same descriptor, plus a second "extradata" plane -> ours
 *   Q08C / Q10C (compressed 8 / 10 bit)             Q128 / Q12A
 *   SOURCE_CHANGE once the stream's size is known,  parses nothing before the picture side streams as well -> small
 *     then the picture side is set up                 placeholder buffers until then; own event, flush before new buffers
 *   STREAMOFF on the input = drop everything        flush command + FLUSH_DONE event first
 *   another picture size in the middle of a         the firmware stops ("unsupported bitstream", then a 2 s time-out and a
 *     stream, more data right behind it               dead core) -> new stream headers start a new session underneath, and
 *                                                     the picture that brings them goes in alone, the next ones wait
 *   input restarted while a size change is          same -> a new session there too, and after any system error of the core
 *     pending; damaged data                           (the client sees neither: same descriptor number, its epoll too;
 *                                                     its pictures go on being used when the size is the same)
 *
 * With Q2NET=usb0 the program sees no other network than that one (and lo), and its network sockets get a large receive buffer:
 * a packet from the USB network counts there with the whole USB transfer it came in, so the usual 2 MB overflow within one picture.
 * Q2PC=address: the PC has this address, whatever Steam's session text says (it names the Wi-Fi one, and the client talks to no other first).
 *
 * Build: gcc -O2 -fPIC -shared -o libq2vdec.so q2vdec.c -ldl -lpthread     Log: Q2VDEC_LOG=1 (stderr)
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <ifaddrs.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <time.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <linux/videodev2.h>

#define EV_FLUSH_DONE 0x08001001
#define EV_SUFFICIENT 0x08001002
#define EV_INSUFFICIENT 0x08001003
#define EV_SYS_ERROR 0x08001005
#define CID_VIDC(n) (0x00990000 + 0x2000 + (n))
#define CMD_FLUSH 4
#define FLUSH_IN 1
#define FLUSH_OUT 2
#define CAP V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE
#define OUT V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE
#define MAXBUF 32
#define PLACE_W 640           /* placeholder picture size: never a real stream's, or no size event would come */
#define PLACE_H 352

struct ion_alloc { uint64_t len; uint32_t heap_mask, flags, fd, unused; };
#define ION_ALLOC _IOWR('I', 0, struct ion_alloc)
#define ION_CACHED 1
struct mem { int fd; size_t n; uint8_t *map; };     /* map: only stream data, to look for headers */

struct dec {
	int used, fd, ion;
	int ep; struct epoll_event epev;   /* the client's epoll on this descriptor (-1: none) */
	int bell, rung;                    /* wakes that epoll when we have data buffers to give back (see ring()) */
	long renewed; int renewals;        /* new sessions in a short time: when they don't help, the client gets the error */
	pthread_mutex_t mu;
	struct mem in[MAXBUF], pic[MAXBUF], extra[MAXBUF];
	int nin, npic, nextra;
	int capfd[MAXBUF];                 /* the client's descriptor per picture buffer */
	uint32_t caplen[MAXBUF];
	int ncap, cli_on, inq[MAXBUF];     /* the client's pictures: how many, running, which ones it has queued */
	int cw, ch, cdepth, resume; uint32_t cfourcc;     /* what they are; resume: a new session's stream fits them */
	int placeholder;                   /* the picture side runs on our own buffers */
	int width, height, depth;          /* from the last size event */
	int change, broken, flushed;
	int out_on, cap_on, rate;
	int need_head;                     /* a session takes nothing before stream headers (the firmware would report the size of an earlier one) */
	int alone; long alone_ts, alone_t; /* a picture with stream headers is in the decoder: its time stamp (us), since when (ms) */
	uint8_t sps[128]; int spsn;        /* the stream's sequence parameter set */
	struct v4l2_buffer infl[MAXBUF], owed[MAXBUF]; int ninfl, nowed;   /* stream data in the decoder / to give back after a restart */
	struct v4l2_format out_fmt;
	struct v4l2_buffer held[MAXBUF]; uint32_t heldn[MAXBUF]; int nheld;
};
static struct dec D[4];
static pthread_mutex_t open_mu = PTHREAD_MUTEX_INITIALIZER;
static int logging = -1;

static int (*r_open)(const char *, int, ...), (*r_open64)(const char *, int, ...), (*r_ioctl)(int, unsigned long, ...), (*r_close)(int), (*r_epoll_ctl)(int, int, int, struct epoll_event *);
static void *(*r_mmap)(void *, size_t, int, int, int, off_t);
__attribute__((constructor)) static void init(void)
{
	r_open = dlsym(RTLD_NEXT, "open"); r_open64 = dlsym(RTLD_NEXT, "open64"); r_ioctl = dlsym(RTLD_NEXT, "ioctl");
	r_close = dlsym(RTLD_NEXT, "close"); r_mmap = dlsym(RTLD_NEXT, "mmap");
	r_epoll_ctl = dlsym(RTLD_NEXT, "epoll_ctl");
	const char *e = getenv("Q2VDEC_LOG"); logging = e && *e && *e != '0';
}
#define L(...) do { if (logging) { struct timespec t_; clock_gettime(CLOCK_MONOTONIC, &t_); \
	fprintf(stderr, "q2vdec %ld.%03ld: ", (long)t_.tv_sec, t_.tv_nsec / 1000000); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

static struct dec *find(int fd)
{
	if (fd < 0) return NULL;
	for (int i = 0; i < 4; i++) if (__atomic_load_n(&D[i].used, __ATOMIC_ACQUIRE) && D[i].fd == fd) return &D[i];
	return NULL;
}
static int drv(struct dec *d, unsigned long rq, void *a, const char *what)
{
	int r = r_ioctl(d->fd, rq, a);
	if (r && errno != EAGAIN) { int e = errno; L("%s failed: %s", what, strerror(e)); errno = e; }
	return r;
}
static int mem_new(struct dec *d, struct mem *m, size_t n, int cached)
{
	struct ion_alloc a = { .len = (n + 4095) & ~4095ul, .heap_mask = 1u << 25, .flags = cached ? ION_CACHED : 0 };
	if (r_ioctl(d->ion, ION_ALLOC, &a)) { L("ION: no %zu bytes: %s", n, strerror(errno)); errno = ENOMEM; return -1; }
	m->fd = a.fd; m->n = a.len; m->map = NULL; return 0;
}
static void mem_free(struct mem *m, int *count)
{
	for (int i = 0; i < *count; i++)
		if (m[i].n) { if (m[i].map) munmap(m[i].map, m[i].n); r_close(m[i].fd); m[i].n = 0; m[i].map = NULL; }
	*count = 0;
}
static void events(struct dec *d);
static void ctrl(struct dec *d, uint32_t id, int v, const char *what) { struct v4l2_control c = { id, v }; drv(d, VIDIOC_S_CTRL, &c, what); }

/* take the driver's events; call with d->mu held */
static void events(struct dec *d)
{
	struct v4l2_event e;
	while (!r_ioctl(d->fd, VIDIOC_DQEVENT, &e)) {
		uint32_t *u = (uint32_t *)e.u.data;
		if (e.type == EV_FLUSH_DONE) d->flushed = 1;
		else if (e.type == EV_INSUFFICIENT) {
			d->height = u[0]; d->width = u[1]; d->depth = u[2];
			if (d->placeholder && d->cli_on && d->ncap && d->width == d->cw && d->height == d->ch && d->depth == d->cdepth) d->resume = 1;
			else d->change = 1;
			L("stream is %dx%d, %d bit", d->width, d->height, d->depth ? 10 : 8);
		} else if (e.type == EV_SYS_ERROR) { d->broken = 1; L("the decoder core stopped (system error)"); }
	}
}
static void flush(struct dec *d, int what)
{
	struct v4l2_decoder_cmd c; memset(&c, 0, sizeof c); c.cmd = CMD_FLUSH; c.flags = what;
	d->flushed = 0;
	if (drv(d, VIDIOC_DECODER_CMD, &c, "flush")) return;
	for (int i = 0; i < 400 && !d->flushed && !d->broken; i++) { events(d); if (!d->flushed) usleep(500); }
	if (!d->flushed) L("flush: no answer");
}
static long ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000 + t.tv_nsec / 1000000; }
static long us(const struct v4l2_buffer *b) { return b->timestamp.tv_sec * 1000000L + b->timestamp.tv_usec; }
/* does this access unit bring a sequence parameter set (HEVC type 33, H.264 type 7)?  They come first, before any picture data.
 * 0 no, 1 the one we have, 2 another one */
static int headers(struct dec *d, struct mem *m, uint32_t n)
{
	uint8_t *b = m->map;
	int h264 = d->out_fmt.fmt.pix_mp.pixelformat == V4L2_PIX_FMT_H264, hit = 0; if (n > 512) n = 512;
	for (uint32_t i = 0; i + 4 < n && !hit; i++) if (!b[i] && !b[i + 1] && b[i + 2] == 1 && (h264 ? (b[i + 3] & 0x1f) == 7 : (b[i + 3] >> 1 & 63) == 33)) {
		uint32_t e = i += 3; while (e + 2 < n && (b[e] || b[e + 1] || b[e + 2] > 1)) e++;
		int l = e - i > sizeof d->sps ? sizeof d->sps : e - i;
		hit = l == d->spsn && !memcmp(d->sps, b + i, l) ? 1 : 2;
		memcpy(d->sps, b + i, l); d->spsn = l;
	}
	return hit;
}
static int renew(struct dec *d);
/* Data buffers we give back ourselves: the driver knows nothing of them, so the client would not wake up, and run out of buffers.  An
 * eventfd that is full can't be written to, an empty one can: that is the "stream data can be taken back" (EPOLLOUT) of the decoder. */
static void ring(struct dec *d)
{
	uint64_t v = ~1ull; if (d->rung == !!d->nowed) return;
	d->rung = !!d->nowed; if ((d->rung ? read(d->bell, &v, sizeof v) : write(d->bell, &v, sizeof v)) < 0) L("bell: %s", strerror(errno));
}
static int queue_in(struct dec *d, struct v4l2_buffer *b, uint32_t used)
{
	struct v4l2_plane p; memset(&p, 0, sizeof p); struct v4l2_buffer q = *b; struct mem *m = &d->in[b->index];
	int had = d->spsn, h = headers(d, m, used);
	if (h == 2 && had && !d->placeholder && d->out_on) { L("new stream headers: new decoder session"); if (renew(d)) return -1; headers(d, m, used); }     /* renew() forgets them, and the next change would go unseen */
	if (h) d->need_head = 0;
	if (d->need_head) { if (d->nowed < MAXBUF) d->owed[d->nowed++] = *b; b->flags |= V4L2_BUF_FLAG_QUEUED; return 0; }
	q.memory = V4L2_MEMORY_USERPTR; q.length = 1; q.m.planes = &p;
	p.m.userptr = p.reserved[0] = m->fd; p.length = m->n; p.bytesused = used;
	if (drv(d, VIDIOC_QBUF, &q, "queue stream data")) return -1;
	b->flags = q.flags;
	if (d->ninfl < MAXBUF) d->infl[d->ninfl++] = *b;
	if (h) { d->alone = 1; d->alone_ts = us(b); d->alone_t = ms(); }
	return 0;
}
/* let waiting stream data in: once the picture with the headers is out, or the pictures of the new size are set up */
static int must_wait(struct dec *d) { return d->alone && (d->change || d->placeholder || !d->cap_on || ms() - d->alone_t < 150); }
static void release(struct dec *d)
{
	int i = 0;
	while (i < d->nheld && !must_wait(d)) { d->alone = 0; if (queue_in(d, &d->held[i], d->heldn[i])) break; i++; }
	d->nheld -= i; memmove(d->held, d->held + i, d->nheld * sizeof *d->held); memmove(d->heldn, d->heldn + i, d->nheld * sizeof *d->heldn);
}
static int queue_pic(struct dec *d, int i, int fd, uint32_t len)
{
	struct v4l2_plane p[2]; memset(p, 0, sizeof p);
	struct v4l2_buffer b; memset(&b, 0, sizeof b);
	b.type = CAP; b.memory = V4L2_MEMORY_USERPTR; b.index = i; b.length = 2; b.m.planes = p;
	p[0].m.userptr = fd; p[0].reserved[0] = fd; p[0].length = (len + 4095) & ~4095u;
	p[1].m.userptr = d->extra[i].fd; p[1].reserved[0] = d->extra[i].fd; p[1].length = d->extra[i].n;
	return drv(d, VIDIOC_QBUF, &b, "queue picture");
}
static int reqbufs(struct dec *d, int type, int n)
{
	struct v4l2_requestbuffers r; memset(&r, 0, sizeof r); r.type = type; r.memory = V4L2_MEMORY_USERPTR; r.count = n;
	return drv(d, VIDIOC_REQBUFS, &r, "reqbufs") ? -1 : (int)r.count;
}
/* set the picture side's format; the driver keeps an old line length unless it is set again after a size change */
static int pic_format(struct dec *d, uint32_t fourcc, int w, int h, struct v4l2_format *f)
{
	memset(f, 0, sizeof *f); f->type = CAP; f->fmt.pix_mp.width = w; f->fmt.pix_mp.height = h;
	f->fmt.pix_mp.pixelformat = fourcc; f->fmt.pix_mp.num_planes = 2;
	return drv(d, VIDIOC_S_FMT, f, "picture format");
}
static int extras(struct dec *d, int n, uint32_t size)
{
	mem_free(d->extra, &d->nextra);
	for (; d->nextra < n; d->nextra++) if (mem_new(d, &d->extra[d->nextra], size ? size : 4096, 0)) return -1;
	return 0;
}
static int stream(struct dec *d, int type, int on)
{
	int r = drv(d, on ? VIDIOC_STREAMON : VIDIOC_STREAMOFF, &type, on ? "streamon" : "streamoff");
	if (!r) *(type == CAP ? &d->cap_on : &d->out_on) = on;
	return r;
}
static void placeholder_stop(struct dec *d)
{
	if (!d->placeholder) return;
	if (d->cap_on) stream(d, CAP, 0);
	reqbufs(d, CAP, 0); mem_free(d->pic, &d->npic); mem_free(d->extra, &d->nextra); d->placeholder = 0;
}
static int placeholder_start(struct dec *d)
{
	struct v4l2_format f;
	if (pic_format(d, V4L2_PIX_FMT_NV12, PLACE_W, PLACE_H, &f)) return -1;
	struct v4l2_control c = { V4L2_CID_MIN_BUFFERS_FOR_CAPTURE, 0 };
	int n = r_ioctl(d->fd, VIDIOC_G_CTRL, &c) || c.value < 4 || c.value > MAXBUF ? 16 : c.value;
	d->placeholder = 1;
	if ((n = reqbufs(d, CAP, n)) < 0 || n > MAXBUF || extras(d, n, f.fmt.pix_mp.plane_fmt[1].sizeimage)) return -1;
	for (; d->npic < n; d->npic++) if (mem_new(d, &d->pic[d->npic], f.fmt.pix_mp.plane_fmt[0].sizeimage, 0)) return -1;
	if (stream(d, CAP, 1)) return -1;
	for (int i = 0; i < n; i++) if (queue_pic(d, i, d->pic[i].fd, d->pic[i].n)) return -1;
	return 0;
}

/* a new session has the size of the client's pictures: go on with them, the client need not know */
static int resume(struct dec *d)
{
	struct v4l2_format f; d->resume = 0;
	flush(d, FLUSH_OUT); placeholder_stop(d);
	if (pic_format(d, d->cfourcc, d->cw, d->ch, &f) || extras(d, MAXBUF, f.fmt.pix_mp.plane_fmt[1].sizeimage) || reqbufs(d, CAP, d->ncap) != d->ncap) return -1;
	for (int i = 0; i < d->ncap; i++) if (d->inq[i] && queue_pic(d, i, d->capfd[i], d->caplen[0])) return -1;
	if (stream(d, CAP, 1)) return -1;
	d->alone_t = ms(); L("going on with the same pictures"); return 0;
}

static void setup(struct dec *d)
{
	static const uint32_t ev[] = { EV_FLUSH_DONE, EV_SUFFICIENT, EV_INSUFFICIENT, EV_SYS_ERROR };
	for (int i = 0; i < 4; i++) { struct v4l2_event_subscription s; memset(&s, 0, sizeof s); s.type = ev[i]; drv(d, VIDIOC_SUBSCRIBE_EVENT, &s, "subscribe"); }
}
static int out_format(struct dec *d, struct v4l2_format *f)
{
	if (drv(d, VIDIOC_S_FMT, f, "stream format")) return -1;
	ctrl(d, CID_VIDC(56), 1, "low latency"); ctrl(d, CID_VIDC(3), 1, "decode order"); ctrl(d, CID_VIDC(52), 0, "realtime");
	ctrl(d, CID_VIDC(119), 90 << 16, "frame rate"); ctrl(d, CID_VIDC(53), d->rate << 16, "operating rate");
	return 0;
}
/* a new session behind the same descriptor number.  What is in the decoder is dropped, its input goes back to the client; the next
 * stream headers bring a size change again.  width and height stay: the client may be in the middle of setting up its pictures. */
static int renew(struct dec *d)
{
	long t = ms(); int n, f = -1;
	if (t - d->renewed > 3000) d->renewals = 0;
	d->renewed = t; if (++d->renewals > 20) { d->broken = 1; errno = EIO; return -1; }
	/* the old one must be gone first: after a system error the core only starts again without any session */
	if ((n = r_open("/dev/null", O_RDWR | O_CLOEXEC)) < 0) return -1;
	dup3(n, d->fd, O_CLOEXEC); r_close(n);
	for (int i = 0; i < 50 && (f = r_open("/dev/video32", O_RDWR | O_NONBLOCK | O_CLOEXEC)) < 0; i++) usleep(10000);
	if (f < 0) { L("could not open the decoder again: %s", strerror(errno)); d->broken = 1; errno = EIO; return -1; }
	dup3(f, d->fd, O_CLOEXEC); r_close(f);
	if (d->ep >= 0 && r_epoll_ctl(d->ep, EPOLL_CTL_ADD, d->fd, &d->epev)) L("epoll: %s", strerror(errno));
	mem_free(d->pic, &d->npic); mem_free(d->extra, &d->nextra);
	for (int i = 0; i < d->ninfl && d->nowed < MAXBUF; i++) d->owed[d->nowed++] = d->infl[i];
	d->ninfl = d->change = d->resume = d->broken = d->alone = d->out_on = d->cap_on = d->placeholder = d->spsn = 0;
	setup(d);
	struct v4l2_format o = d->out_fmt;
	if (out_format(d, &o) || reqbufs(d, OUT, d->nin) != d->nin || stream(d, OUT, 1) || placeholder_start(d)) { d->broken = 1; errno = EIO; return -1; }
	d->need_head = 1; L("new decoder session, took %ld ms", ms() - t);
	return 0;
}

static int is_decoder(const char *p) { return p && !strcmp(p, "/dev/video32"); }
static int opened(int fd)
{
	if (fd < 0) return fd;
	pthread_mutex_lock(&open_mu);
	struct dec *d = NULL; for (int i = 0; i < 4 && !d; i++) if (!D[i].used) d = &D[i];
	if (d) {
		memset(d, 0, sizeof *d); pthread_mutex_init(&d->mu, NULL); d->fd = fd; d->ep = -1; d->width = PLACE_W; d->height = PLACE_H;
		const char *e = getenv("Q2VDEC_FPS"); d->rate = e ? atoi(e) : 0; if (d->rate < 30 || d->rate > 480) d->rate = 240;
		d->ion = r_open("/dev/ion", O_RDONLY | O_CLOEXEC);
		uint64_t full = ~1ull; if ((d->bell = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC)) < 0 || write(d->bell, &full, sizeof full) < 0) L("bell: %s", strerror(errno));
		setup(d);
		__atomic_store_n(&d->used, 1, __ATOMIC_RELEASE);
		L("decoder opened (fd %d)", fd);
	}
	pthread_mutex_unlock(&open_mu);
	return fd;
}
#define OPEN(name, real) int name(const char *p, int fl, ...) { mode_t m = 0; if (fl & (O_CREAT | __O_TMPFILE)) { va_list a; va_start(a, fl); m = va_arg(a, mode_t); va_end(a); } \
	if (!real) init(); \
	return is_decoder(p) ? opened(real(p, fl | O_NONBLOCK, m)) : real(p, fl, m); }
OPEN(open, r_open)
OPEN(open64, r_open64)

int close(int fd)
{
	if (!r_close) init();
	struct dec *d = find(fd);
	if (d) {
		pthread_mutex_lock(&d->mu);
		__atomic_store_n(&d->used, 0, __ATOMIC_RELEASE);
		int r = r_close(fd);
		mem_free(d->in, &d->nin); mem_free(d->pic, &d->npic); mem_free(d->extra, &d->nextra); r_close(d->ion); r_close(d->bell);
		pthread_mutex_unlock(&d->mu); L("decoder closed");
		return r;
	}
	return r_close(fd);
}

int epoll_ctl(int ep, int op, int fd, struct epoll_event *ev)
{
	if (!r_epoll_ctl) init();
	struct dec *d = find(fd);
	if (!d) return r_epoll_ctl(ep, op, fd, ev);
	pthread_mutex_lock(&d->mu);
	int r = r_epoll_ctl(ep, op, fd, ev), e = errno;
	if (!r) {
		d->ep = op == EPOLL_CTL_DEL ? -1 : ep; if (op != EPOLL_CTL_DEL) d->epev = *ev;
		struct epoll_event b = d->epev; b.events &= EPOLLOUT | EPOLLET; if (r_epoll_ctl(ep, op, d->bell, &b)) L("epoll of the bell: %s", strerror(errno));
	}
	pthread_mutex_unlock(&d->mu); errno = e; return r;
}

static void *do_mmap(void *a, size_t n, int prot, int fl, int fd, off_t off)
{
	if (!r_mmap) init();
	struct dec *d = find(fd);
	if (d) {
		int i = off >> 12;
		if (i < 0 || i >= d->nin) { errno = EINVAL; return MAP_FAILED; }
		return r_mmap(a, n, prot, fl, d->in[i].fd, 0);
	}
	return r_mmap(a, n, prot, fl, fd, off);
}
void *mmap(void *a, size_t n, int prot, int fl, int fd, off_t off) { return do_mmap(a, n, prot, fl, fd, off); }
void *mmap64(void *a, size_t n, int prot, int fl, int fd, off64_t off) { return do_mmap(a, n, prot, fl, fd, off); }

static uint32_t to_drv(uint32_t f) { return f == v4l2_fourcc('Q','0','8','C') ? v4l2_fourcc('Q','1','2','8') : f == v4l2_fourcc('Q','1','0','C') ? v4l2_fourcc('Q','1','2','A') : f; }

/* the client has stopped the input, but after renew() the new session runs already: stop it before formats or buffers change */
static void quiet(struct dec *d) { if (d->placeholder && d->out_on) { placeholder_stop(d); stream(d, OUT, 0); } }

static int s_fmt(struct dec *d, struct v4l2_format *f)
{
	struct v4l2_pix_format_mplane *m = &f->fmt.pix_mp;
	if (f->type == OUT) {
		if (!m->width || !m->height) { m->width = PLACE_W; m->height = PLACE_H; }
		m->num_planes = 1;
		quiet(d);
		if (out_format(d, f)) return -1;
		d->out_fmt = *f; d->spsn = 0; d->need_head = 1; return 0;
	}
	struct v4l2_format g; uint32_t want = m->pixelformat;
	placeholder_stop(d);
	if (pic_format(d, to_drv(want), m->width, m->height, &g)) return -1;
	d->caplen[0] = g.fmt.pix_mp.plane_fmt[0].sizeimage; d->change = d->resume = d->cli_on = d->ncap = 0;
	d->cw = m->width; d->ch = m->height; d->cdepth = d->depth; d->cfourcc = to_drv(want);
	uint32_t ex = g.fmt.pix_mp.plane_fmt[1].sizeimage;
	if (extras(d, MAXBUF, ex)) return -1;
	*f = g; m->pixelformat = want; m->num_planes = 1; memset(&m->plane_fmt[1], 0, sizeof m->plane_fmt[1]);
	L("pictures %ux%u %.4s: %u bytes, line %u", m->width, m->height, (char *)&want, m->plane_fmt[0].sizeimage, m->plane_fmt[0].bytesperline);
	return 0;
}
static int g_fmt(struct dec *d, struct v4l2_format *f)
{
	if (f->type != CAP) return drv(d, VIDIOC_G_FMT, f, "get format");
	memset(&f->fmt, 0, sizeof f->fmt);
	f->fmt.pix_mp.width = d->width; f->fmt.pix_mp.height = d->height; f->fmt.pix_mp.num_planes = 1; f->fmt.pix_mp.field = V4L2_FIELD_NONE;
	f->fmt.pix_mp.pixelformat = d->depth ? v4l2_fourcc('P','0','1','0') : V4L2_PIX_FMT_NV12;
	f->fmt.pix_mp.plane_fmt[0].bytesperline = d->width * (d->depth ? 2 : 1);
	f->fmt.pix_mp.plane_fmt[0].sizeimage = f->fmt.pix_mp.plane_fmt[0].bytesperline * d->height * 3 / 2;
	return 0;
}
static int req(struct dec *d, struct v4l2_requestbuffers *r)
{
	if (r->count > MAXBUF) r->count = MAXBUF;
	if (r->type == CAP) {
		d->cli_on = d->ncap = 0; memset(d->inq, 0, sizeof d->inq);
		if (d->placeholder) {                            /* resume() asks for them, once the new session has its size */
			for (int i = 0; i < MAXBUF; i++) d->capfd[i] = -1;
			d->ncap = r->count; return 0;
		}
		int n = reqbufs(d, CAP, r->count); if (n < 0) return -1;
		for (int i = 0; i < MAXBUF; i++) d->capfd[i] = -1;
		r->count = d->ncap = n; return 0;
	}
	quiet(d);
	int n = reqbufs(d, OUT, r->count); if (n < 0) return -1;
	mem_free(d->in, &d->nin);
	if (n) {
		struct v4l2_format f; memset(&f, 0, sizeof f); f.type = OUT;
		if (drv(d, VIDIOC_G_FMT, &f, "get format")) return -1;
		for (; d->nin < n; d->nin++) {
			struct mem *m = &d->in[d->nin]; if (mem_new(d, m, f.fmt.pix_mp.plane_fmt[0].sizeimage, 1)) return -1;
			void *p = r_mmap(NULL, m->n, PROT_READ, MAP_SHARED, m->fd, 0);
			if (p == MAP_FAILED) { int e = errno; L("no view of stream buffer %d: %s", d->nin, strerror(e)); r_close(m->fd); m->n = 0; errno = e; return -1; }
			m->map = p;
		}
	}
	r->count = n; return 0;
}
static int querybuf(struct dec *d, struct v4l2_buffer *b)
{
	if (!b->m.planes || !b->length || b->index >= MAXBUF) { errno = EINVAL; return -1; }
	b->flags = 0; b->bytesused = 0;
	if (b->type == OUT) { if ((int)b->index >= d->nin) { errno = EINVAL; return -1; } b->m.planes[0].length = d->in[b->index].n; b->m.planes[0].m.mem_offset = b->index << 12; }
	else b->m.planes[0].length = d->caplen[0];
	b->length = 1; return 0;
}
static int qbuf(struct dec *d, struct v4l2_buffer *b)
{
	if (!b->m.planes || !b->length || b->index >= MAXBUF) { errno = EINVAL; return -1; }
	if (b->type == CAP) {

		int fd = b->m.planes[0].m.fd; uint32_t len = d->caplen[0];
		off_t real = lseek(fd, 0, SEEK_END);                 /* a buffer that is too small would be written past its end */
		if (real >= 0 && real < (off_t)len) { L("picture buffer %u has %ld bytes, the decoder needs %u", b->index, (long)real, len); errno = EINVAL; return -1; }
		d->capfd[b->index] = fd; d->inq[b->index] = 1;
		if (d->placeholder) { b->flags |= V4L2_BUF_FLAG_QUEUED; return 0; }     /* goes in when the new session has its size */
		if (!queue_pic(d, b->index, fd, len)) return 0;
		d->inq[b->index] = 0; return -1;
	}
	if ((int)b->index >= d->nin) { errno = EINVAL; return -1; }
	events(d);
	release(d);
	if (!d->nheld && !must_wait(d)) { d->alone = 0; return queue_in(d, b, b->m.planes[0].bytesused); }
	if (d->nheld == MAXBUF) { errno = EINVAL; return -1; }
	d->heldn[d->nheld] = b->m.planes[0].bytesused; d->held[d->nheld++] = *b;
	b->flags |= V4L2_BUF_FLAG_QUEUED; return 0;
}
static int dqbuf(struct dec *d, struct v4l2_buffer *b)
{
	struct v4l2_plane p[2]; struct v4l2_buffer q;
	if (b->type == CAP && d->placeholder) { errno = EAGAIN; return -1; }
	if (b->type == OUT && d->nowed) {
		struct v4l2_plane *pl = b->m.planes; *b = d->owed[0]; b->m.planes = pl; b->flags = 0;
		if (pl) { memset(pl, 0, sizeof *pl); pl->length = d->in[b->index].n; pl->m.mem_offset = b->index << 12; }
		memmove(d->owed, d->owed + 1, --d->nowed * sizeof *d->owed); return 0;
	}
	for (;;) {
		memset(&q, 0, sizeof q); memset(p, 0, sizeof p); q.type = b->type; q.memory = V4L2_MEMORY_USERPTR; q.length = b->type == CAP ? 2 : 1; q.m.planes = p;
		if (r_ioctl(d->fd, VIDIOC_DQBUF, &q)) return -1;
		if (b->type != CAP || p[0].bytesused) break;
		/* an empty picture comes back from a flush: keep it in the decoder, the client never sees it */
		if (!d->change && d->cap_on && q.index < MAXBUF && d->capfd[q.index] >= 0) queue_pic(d, q.index, d->capfd[q.index], d->caplen[0]);
	}
	if (b->type == OUT) for (int i = 0; i < d->ninfl; i++) if (d->infl[i].index == q.index) { memmove(d->infl + i, d->infl + i + 1, (--d->ninfl - i) * sizeof *d->infl); break; }
	if (b->type == CAP && q.index < MAXBUF) d->inq[q.index] = 0;
	if (b->type == CAP && d->alone && us(&q) >= d->alone_ts && !d->change) { d->alone = 0; release(d); }
	struct v4l2_plane *up = b->m.planes; uint32_t mem = b->memory, n = b->length;
	*b = q; b->m.planes = up; b->memory = mem; b->length = 1;
	if (up && n) {
		memset(up, 0, sizeof *up); up->bytesused = p[0].bytesused; up->length = p[0].length;
		if (b->type == CAP) up->m.fd = q.index < MAXBUF ? d->capfd[q.index] : -1; else up->m.mem_offset = q.index << 12;
	}
	return 0;
}
static int onoff(struct dec *d, int type, int on)
{
	if (on) {
		if (type == OUT && d->out_on) return 0;       /* renew() did */
		if (stream(d, type, 1)) return -1;
		if (type == OUT && !d->cap_on && placeholder_start(d)) return -1;
		if (type == CAP) { d->cli_on = 1; d->alone_t = ms(); }      /* the picture that brought the new size comes out next */
		return 0;
	}
	if (type == CAP) { d->cli_on = d->resume = 0; memset(d->inq, 0, sizeof d->inq); if (d->placeholder) return 0; }
	if (type == OUT) {
		/* !cap_on: the client is between the new size and starting its new pictures.  Stopping there hangs the firmware for 2 s, the
		 * data of these 2 s floods the client, it restarts the input at once, in the same place: without end (desk-443).
		 * spsn: the session has had a stream, even if the client has all its data back */
		int r = (d->ninfl || (d->out_on && d->spsn)) && (d->change || d->placeholder || !d->cap_on) ? renew(d) : 0;
		d->alone = d->nheld = d->ninfl = d->nowed = 0;
		if (r || d->placeholder) return r;
	}
	if (d->out_on && d->cap_on && !d->broken) flush(d, type == OUT ? FLUSH_IN | FLUSH_OUT : FLUSH_OUT);
	return stream(d, type, 0);
}

int ioctl(int fd, unsigned long rq, ...)
{
	va_list ap; va_start(ap, rq); void *a = va_arg(ap, void *); va_end(ap);
	if (!r_ioctl) init();
	struct dec *d = find(fd);
	if (!d) return r_ioctl(fd, rq, a);
	int r;
	pthread_mutex_lock(&d->mu);
	if (d->out_on) { events(d); if (d->broken && renew(d)) { pthread_mutex_unlock(&d->mu); errno = EIO; return -1; } if (d->resume && resume(d)) d->broken = 1; if (d->nheld) release(d); }
	switch ((uint32_t)rq) {
	case (uint32_t)VIDIOC_S_FMT: r = s_fmt(d, a); break;
	case (uint32_t)VIDIOC_G_FMT: r = g_fmt(d, a); break;
	case (uint32_t)VIDIOC_REQBUFS: r = req(d, a); break;
	case (uint32_t)VIDIOC_QUERYBUF: r = querybuf(d, a); break;
	case (uint32_t)VIDIOC_QBUF: r = qbuf(d, a); break;
	case (uint32_t)VIDIOC_DQBUF: r = dqbuf(d, a); break;
	case (uint32_t)VIDIOC_STREAMON: r = onoff(d, *(int *)a, 1); break;
	case (uint32_t)VIDIOC_STREAMOFF: r = onoff(d, *(int *)a, 0); break;
	case (uint32_t)VIDIOC_SUBSCRIBE_EVENT: r = 0; break;
	case (uint32_t)VIDIOC_S_CTRL: r = 0; break;                  /* DISPLAY_DELAY: decode order is always on here */
	case (uint32_t)VIDIOC_DQEVENT:
		events(d);
		if (d->change == 1) {
			struct v4l2_event *e = a; memset(e, 0, sizeof *e); e->type = V4L2_EVENT_SOURCE_CHANGE; e->u.src_change.changes = V4L2_EVENT_SRC_CH_RESOLUTION;
			d->change = 2; if (d->cap_on) flush(d, FLUSH_OUT); r = 0;
		} else { errno = d->broken ? EIO : ENOENT; r = -1; }
		break;
	default: r = r_ioctl(fd, rq, a);
	}
	int e = errno; ring(d); pthread_mutex_unlock(&d->mu); errno = e;
	return r;
}

int getifaddrs(struct ifaddrs **l)
{
	int (*real)(struct ifaddrs **) = dlsym(RTLD_NEXT, "getifaddrs"); const char *only = getenv("Q2NET");
	int r = real(l);
	if (r || !only || !*only) return r;
	/* all entries are one piece of memory that starts with the first one (lo): that one stays, or it could not be freed */
	for (struct ifaddrs *a = *l; a && a->ifa_next; ) {
		struct ifaddrs *n = a->ifa_next;
		if (strcmp(n->ifa_name, only) && strcmp(n->ifa_name, "lo")) a->ifa_next = n->ifa_next; else a = n;
	}
	return 0;
}

#define RCVBUF (16 << 20)      /* q2pcvr raises the system's limit (net.core.rmem_max) */
int setsockopt(int fd, int level, int name, const void *v, socklen_t n)
{
	static int (*real)(int, int, int, const void *, socklen_t); const char *only = getenv("Q2NET"); int big = RCVBUF;
	if (!real) real = dlsym(RTLD_NEXT, "setsockopt");
	if (level == SOL_SOCKET && name == SO_RCVBUF && only && *only && n == sizeof big && *(const int *)v < big) v = &big;
	return real(fd, level, name, v, n);
}
int bind(int fd, const struct sockaddr *a, socklen_t n)
{
	int (*real)(int, const struct sockaddr *, socklen_t) = dlsym(RTLD_NEXT, "bind"), type = 0, big = RCVBUF; socklen_t l = sizeof type;
	const char *only = getenv("Q2NET");
	if (only && *only && a->sa_family == AF_INET && !getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &l) && type == SOCK_DGRAM) setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &big, sizeof big);
	return real(fd, a, n);
}

static in_addr_t cable(in_addr_t a)
{
	const char *pc = getenv("Q2PC"); struct in_addr p; uint32_t h = ntohl(a);
	static int (*real)(int, const char *, void *);
	if (!real) real = dlsym(RTLD_NEXT, "inet_pton");
	if (!pc || real(AF_INET, pc, &p) != 1 || !h || h >> 24 == 127 || h >> 28 >= 14) return a;      /* any, this machine, multicast and broadcast */
	return h >> 3 == ntohl(p.s_addr) >> 3 ? a : p.s_addr;                                          /* the cable's own two addresses (/29) */
}
int inet_pton(int af, const char *s, void *to)
{
	int (*real)(int, const char *, void *) = dlsym(RTLD_NEXT, "inet_pton"), r = real(af, s, to);
	if (af == AF_INET && r == 1) *(in_addr_t *)to = cable(*(in_addr_t *)to);
	return r;
}
in_addr_t inet_addr(const char *s) { struct in_addr a; return inet_aton(s, &a) ? cable(a.s_addr) : INADDR_NONE; }
