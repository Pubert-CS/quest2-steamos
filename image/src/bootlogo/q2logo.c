/* q2logo (desk-455, moving since desk-457) - the picture shown while SteamOS starts, instead of the scrolling kernel log.
 *   gzip -dc q2logo.gz | q2logo [rotation [seconds [fd offset]]]
 * Draws the picture from stdin (made by tools/make_bootlogo.py) in the middle of both eyes and ends; if it moves, a copy of the
 * program stays behind and plays it over and over for that many seconds, or until it is killed.  Without fd it draws into the
 * picture memory the bootloader leaves on the panels (as qscreen -S and q2charge do): it must be gone before the display driver
 * takes that back.  q2kmsd then starts it again with a display buffer of its own (the DRM device and the buffer's place in it).
 * Not 0 = nothing was drawn: src/init/init shows the text then.  No libc; build: see image/build.sh.
 * stdin: width, height, number of changes, ms each (16 bit), bytes of all changes (32 bit), the picture (R G B), and per change
 *   any number of [place in the picture, pixels (32 bit), R G B ...], none across the end of a row, then 8 zero bytes.  After
 *   the last change the first picture is back.
 * With -DTEST (tools/test_newparts.py) it is an ordinary program and the "panel" is the file Q2LOGO_MEM. */
enum { W = 1920, H = 3664, EH = H / 2 };
#define FB_ADDR 0x9c000000L     /* cont_splash_region in the device tree */
struct ts { long s, ns; };
#ifdef TEST
#include <fcntl.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
static void *map(long n, int flags, int fd, long off) { return mmap(0, n, 3, flags, fd, off); }
static int mem(void) { return open(getenv("Q2LOGO_MEM"), O_RDWR); }
static int twin(void) { return fork(); }
static void now(struct ts *t) { clock_gettime(CLOCK_MONOTONIC, (void *)t); }
static void until(struct ts *t) { clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, (void *)t, 0); }
#undef FB_ADDR
#define FB_ADDR 0
#else
static long sys6(long n, long a, long b, long c, long d, long e, long f)
{
	register long x8 asm("x8") = n, x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c, x3 asm("x3") = d, x4 asm("x4") = e, x5 asm("x5") = f;
	asm volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory"); return x0;
}
static long read(int f, void *b, unsigned long n) { return sys6(63, f, (long)b, n, 0, 0, 0); }
static void *map(long n, int flags, int fd, long off) { return (void *)sys6(222, 0, n, 3, flags, fd, off); }
static int mem(void) { return sys6(56, -100, (long)"/dev/mem", 02 | 04010000, 0, 0, 0); }   /* O_RDWR | O_SYNC */
static int twin(void) { return sys6(220, 17, 0, 0, 0, 0, 0); }                              /* fork: clone(SIGCHLD) */
static void now(struct ts *t) { sys6(113, 1, (long)t, 0, 0, 0, 0); }
static void until(struct ts *t) { sys6(115, 1, 1, (long)t, 0, 0, 0); }                      /* CLOCK_MONOTONIC, TIMER_ABSTIME */
#endif
static int all(void *b, long n) { for (long r; n > 0; b = (char *)b + r, n -= r) if ((r = read(0, b, n)) <= 0) return 0; return 1; }
static long num(const char *s) { long n = 0; while (*s >= '0' && *s <= '9') n = n * 10 + *s++ - '0'; return n; }
static long u32(const unsigned char *p) { return p[0] | p[1] << 8 | p[2] << 16 | (long)p[3] << 24; }

static volatile unsigned *fb;   /* volatile: only 32-bit stores for this kind of memory */
static int rot, w, h;
static void put(long at, long n, const unsigned char *p)   /* n pixels of one row, in both eyes */
{
	for (int x = at % w - w / 2, y = at / w - h / 2, px, py; n--; x++, p += 3) {
		switch (rot) {
		case 90:  px = W / 2 - 1 - y; py = EH / 2 + x; break;
		case 180: px = W / 2 - 1 - x; py = EH / 2 - 1 - y; break;
		case 270: px = W / 2 + y; py = EH / 2 - 1 - x; break;
		default:  px = W / 2 + x; py = EH / 2 + y;
		}
		fb[(long)py * W + px] = fb[(long)(py + EH) * W + px] = 0xff000000u | p[0] << 16 | p[1] << 8 | p[2];
	}
}

static int go(int argc, char **argv)
{
	unsigned char d[12]; struct ts t; long c;
	rot = argc > 1 ? num(argv[1]) : 0; long secs = argc > 2 ? num(argv[2]) : 0;
	if (!all(d, 12)) return 1;
	w = d[0] | d[1] << 8; h = d[2] | d[3] << 8; int n = d[4] | d[5] << 8, ms = d[6] | d[7] << 8; long px = (long)w * h, size = u32(d + 8);
	if (w < 1 || h < 1 || w > EH || h > EH || ms > 999 || (n && !ms) || size > 1 << 26) return 1;
	unsigned char *pic = map(px * 3 + size, 0x22, -1, 0), *first = pic + px * 3, *end = first + size, *p = first;   /* private memory */
	if ((unsigned long)pic > -4096UL || !all(pic, px * 3 + size)) return 1;
	for (int i = 0; i < n; i++)      /* every place is looked at first: a wrong one would be some other memory of the headset */
		for (;;) {
			if (end - p < 8) return 1;
			long at = u32(p); c = u32(p + 4); p += 8; if (!c) break;
			if (at >= px || c > w - at % w || end - p < c * 3) return 1;
			p += c * 3;
		}
	fb = argc > 4 ? map(W * H * 4L, 1, num(argv[3]), num(argv[4])) : map(W * H * 4L, 1, mem(), FB_ADDR);
	if ((unsigned long)fb > -4096UL) return 1;
	for (long i = 0; i < (long)W * H; i++) fb[i] = 0xff000000u;
	for (int j = 0; j < h; j++) put((long)j * w, w, pic + (long)j * w * 3);
	if (!n || !secs || twin()) return 0;
	now(&t); p = first;
	for (long i = 0, left = secs * 1000 / ms; left--; i++) {
		if (i == n) i = 0, p = first;
		if ((t.ns += ms * 1000000L) >= 1000000000L) t.ns -= 1000000000L, t.s++;
		until(&t);
		for (; (c = u32(p + 4)); p += 8 + c * 3) put(u32(p), c, p + 8);
		p += 8;
	}
	return 0;
}
#ifdef TEST
int main(int argc, char **argv) { return go(argc, argv); }
#else
__attribute__((used)) static void start(long *sp) { sys6(94, go(sp[0], (char **)(sp + 1)), 0, 0, 0, 0, 0); }
asm(".globl _start\n_start: mov x0, sp\n b start");
#endif
