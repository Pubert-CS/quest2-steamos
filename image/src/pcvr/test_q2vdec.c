/* test_q2vdec - decodes like Valve's vrlink does (mainline V4L2 calls, MMAP input, DMABUF pictures); run it with q2vdec preloaded.
 * test_q2vdec file.au h264|hevc fps nv12|ubwc [frame dumpfile] [resetframe]
 * STRESS=<seed>: 700 pictures with random input restarts, lost and damaged pictures, then the whole clip once more, clean
 * LOOP=<n>: the clip n times more (with: echo 1 > /sys/kernel/debug/msm_vidc/core0/trigger_ssr   a real crash of the core)
 * SETUP=<n>: the first n times the picture side is made, the input is restarted in the middle of it (after REQBUFS, or before STREAMON);
 *            DRAIN=1: after taking all data buffers back
 * JOIN=<n>: begins in the middle of a stream, n pictures after its headers (with LOOP=1: then the whole clip), and only looks for
 *           data buffers when epoll says so
 * EAGER=1: keeps sending while the picture side is (re)made, as vrlink does      file.au: [u32 size][access unit]... */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <linux/videodev2.h>
struct ion_alloc { uint64_t len; uint32_t heap_mask, flags, fd, unused; };
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }
static int fd, CAP = V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE, OUT = V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE;
#define X(rq, a) ({ int r_ = ioctl(fd, rq, a); if (r_) { printf("FAIL %s: %s\n", #rq, strerror(errno)); exit(1); } r_; })
static int pfd[32], npic; static void *pmap[32]; static uint32_t psize, pmsz;
static void qpic(int i) { struct v4l2_plane p = { 0 }; struct v4l2_buffer b = { .index = i, .type = CAP, .memory = V4L2_MEMORY_DMABUF, .length = 1 }; b.m.planes = &p; p.m.fd = pfd[i]; p.length = psize; X(VIDIOC_QBUF, &b); }
static int cmp(const void *a, const void *b) { double x = *(double *)a, y = *(double *)b; return x < y ? -1 : x > y; }
static int setup, fr[32];
static void again(int where) { if (setup > 0 && setup % 2 == where) { setup--; double t = now();
	if (getenv("DRAIN")) for (usleep(8000);;) { struct v4l2_plane p = { 0 }; struct v4l2_buffer b = { .type = OUT, .memory = V4L2_MEMORY_MMAP, .length = 1 }; b.m.planes = &p; if (ioctl(fd, VIDIOC_DQBUF, &b)) break; }
	 X(VIDIOC_STREAMOFF, &OUT); for (int k = 0; k < 32; k++) fr[k] = 1; X(VIDIOC_STREAMON, &OUT); printf("restart %s: %.0f ms\n", where ? "after REQBUFS" : "before STREAMON", now() - t); } }
int main(int c, char **v)
{
	setvbuf(stdout, 0, _IOLBF, 0);
	FILE *f = fopen(v[1], "rb"); fseek(f, 0, 2); long n = ftell(f), pos = 0; rewind(f); uint8_t *d = malloc(n); if (fread(d, 1, n, f) != n) return 1;
	setup = getenv("SETUP") ? atoi(getenv("SETUP")) : 0;
	int join = getenv("JOIN") ? atoi(getenv("JOIN")) : 0, skip = 0; if (join) for (uint32_t z; skip < join; skip++) { memcpy(&z, d + pos, 4); pos += 4 + z; }
	double per = 1000 / atof(v[3]); int eager = getenv("EAGER") != 0; int ubwc = !strcmp(v[4], "ubwc"), dump = c > 6 ? atoi(v[5]) : -1, reset = c > 7 ? atoi(v[7]) : -1, ion = open("/dev/ion", O_RDONLY);
	fd = open("/dev/video32", O_RDWR); if (fd < 0) { perror("open"); return 1; }
	struct v4l2_format o = { .type = OUT }; o.fmt.pix_mp.pixelformat = !strcmp(v[2], "hevc") ? V4L2_PIX_FMT_HEVC : V4L2_PIX_FMT_H264; o.fmt.pix_mp.num_planes = 1; X(VIDIOC_S_FMT, &o);
	struct v4l2_requestbuffers r = { .count = 16, .type = OUT, .memory = V4L2_MEMORY_MMAP }; X(VIDIOC_REQBUFS, &r); int ni = r.count; void *im[32]; uint32_t isz = 0;
	for (int i = 0; i < ni; i++) { struct v4l2_plane p = { 0 }; struct v4l2_buffer b = { .index = i, .type = OUT, .memory = V4L2_MEMORY_MMAP, .length = 1 }; b.m.planes = &p; X(VIDIOC_QUERYBUF, &b); isz = p.length; im[i] = mmap(0, isz, 3, MAP_SHARED, fd, p.m.mem_offset); if (im[i] == MAP_FAILED) { perror("mmap"); return 1; } fr[i] = 1; }
	struct v4l2_event_subscription s = { .type = V4L2_EVENT_SOURCE_CHANGE }; X(VIDIOC_SUBSCRIBE_EVENT, &s); X(VIDIOC_STREAMON, &OUT);
	int ep = epoll_create1(0); struct epoll_event ee = { .events = EPOLLIN | EPOLLPRI | EPOLLOUT }; epoll_ctl(ep, EPOLL_CTL_ADD, fd, &ee);
	static double tq[4096], lat[4096]; int sent = 0, got = 0, stress = getenv("STRESS") ? 700 : 0, clean = 0, restarts = 0, loop = getenv("LOOP") ? atoi(getenv("LOOP")) : 0; if (stress) srand(atoi(getenv("STRESS"))); int order = 1, lastid = -1; double t0 = now(), next = t0, last = t0;
	while (now() - last < 2500) {
		double t = now();
		if ((pos < n || stress || loop) && t >= next && (eager || !(sent == 1 && !npic))) { int i; for (i = 0; i < ni && !fr[i]; i++); if (i < ni || stress > 0 && now() - last > 1000) { if (i >= ni) { printf("STUCK after %d\n", sent); pos = n; i = 0; }
			if (sent == reset) { printf("reset\n"); X(VIDIOC_STREAMOFF, &OUT); for (int k = 0; k < ni; k++) fr[k] = 1; X(VIDIOC_STREAMON, &OUT); pos = 0; reset = -1; i = 0; }
			if (stress) { int e = sent >= stress; if (e || pos >= n - 4 || rand() % 40 == 0) { X(VIDIOC_STREAMOFF, &OUT); for (int k = 0; k < ni; k++) fr[k] = 1; X(VIDIOC_STREAMON, &OUT); restarts++; pos = 0; i = 0; if (e) { stress = 0; clean = sent; got = 0; } } }
			if (loop && pos >= n - 4) { pos = 0; loop--; }
			uint32_t z; memcpy(&z, d + pos, 4);
			if (stress && rand() % 30 == 0 && pos + 4 + z < n) { pos += 4 + z; memcpy(&z, d + pos, 4); } memcpy(im[i], d + pos + 4, z); if (stress && rand() % 60 == 0) for (int k = 0; k < 20; k++) ((uint8_t *)im[i])[rand() % z] = rand(); struct v4l2_plane p = { .bytesused = z }; struct v4l2_buffer b = { .index = i, .type = OUT, .memory = V4L2_MEMORY_MMAP, .length = 1 }; b.m.planes = &p; b.timestamp.tv_sec = sent; tq[sent] = now(); X(VIDIOC_QBUF, &b); fr[i] = 0; sent++; pos += 4 + z; next = next + per < t ? t + per : next + per; } }
		int woke = epoll_wait(ep, &ee, 1, 1) > 0 && ee.events & EPOLLOUT || !join;
		struct v4l2_event e; if (!ioctl(fd, VIDIOC_DQEVENT, &e) && e.type == V4L2_EVENT_SOURCE_CHANGE) {
			struct v4l2_format g = { .type = CAP }; X(VIDIOC_G_FMT, &g); X(VIDIOC_STREAMOFF, &CAP);
			if (ubwc) g.fmt.pix_mp.pixelformat = g.fmt.pix_mp.pixelformat == v4l2_fourcc('P','0','1','0') ? v4l2_fourcc('Q','1','0','C') : v4l2_fourcc('Q','0','8','C');
			X(VIDIOC_S_FMT, &g); psize = g.fmt.pix_mp.plane_fmt[0].sizeimage; struct v4l2_requestbuffers z = { .type = CAP, .memory = V4L2_MEMORY_DMABUF }; X(VIDIOC_REQBUFS, &z); for (int i = 0; i < npic; i++) { munmap(pmap[i], pmsz); close(pfd[i]); } pmsz = psize; z.count = 16; X(VIDIOC_REQBUFS, &z); npic = z.count; int left = setup; again(1);
			for (int i = 0; i < npic; i++) { struct ion_alloc a = { .len = psize, .heap_mask = 1u << 25 }; if (ioctl(ion, _IOWR('I', 0, struct ion_alloc), &a)) return 1; pfd[i] = a.fd; pmap[i] = mmap(0, psize, 3, MAP_SHARED, a.fd, 0); qpic(i); } if (left == setup) again(0); if (left != setup) pos = 0; X(VIDIOC_STREAMON, &CAP);
			printf("source change after %.1f ms: %ux%u %u bytes line %u\n", now() - t0, g.fmt.pix_mp.width, g.fmt.pix_mp.height, psize, g.fmt.pix_mp.plane_fmt[0].bytesperline); }
		while (woke) { struct v4l2_plane p = { 0 }; struct v4l2_buffer b = { .type = OUT, .memory = V4L2_MEMORY_MMAP, .length = 1 }; b.m.planes = &p; if (ioctl(fd, VIDIOC_DQBUF, &b)) break; fr[b.index] = 1; }
		for (;;) { struct v4l2_plane p = { 0 }; struct v4l2_buffer b = { .type = CAP, .memory = V4L2_MEMORY_DMABUF, .length = 1 }; b.m.planes = &p; if (ioctl(fd, VIDIOC_DQBUF, &b)) break; last = now(); int id = b.timestamp.tv_sec; if (id <= lastid) order = 0; lastid = id; if (clean && id < clean) { qpic(b.index); continue; } lat[got] = last - tq[id];
			if (got == dump) { FILE *g = fopen(v[6], "wb"); fwrite(pmap[b.index], 1, psize, g); fclose(g); } got++; qpic(b.index); }
	}
	qsort(lat, got, sizeof *lat, cmp); if (!got) { printf("FAIL no pictures\n"); return 1; }
	if (clean) printf("after %d restarts: ", restarts);
	printf("RESULT sent %d got %d order %s, median %.2f p95 %.2f p99 %.2f ms\n", sent - clean, got, order ? "ok" : "BAD", lat[got / 2], lat[got * 95 / 100], lat[got * 99 / 100]); close(fd); return 0;
}
