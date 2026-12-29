/* q2logo (desk-455) - the picture shown while SteamOS starts, instead of the scrolling kernel log.
 *   gzip -dc q2logo.gz | q2logo [rotation]
 * Draws the picture from stdin (width and height as 16-bit numbers, then R G B bytes; made by tools/make_bootlogo.py) in the
 * middle of both eyes, into the picture memory the bootloader leaves on the panels (as qscreen -S and q2charge do), and ends.
 * Not 0 = nothing or only half drawn: src/init/init shows the text then.  No libc; build: see image/build.sh.
 * With -DTEST (tools/test_newparts.py) it is an ordinary program and the "panel" is the file Q2LOGO_MEM. */
enum { W = 1920, H = 3664, EH = H / 2 };
#define FB_ADDR 0x9c000000L     /* cont_splash_region in the device tree */
#ifdef TEST
#include <fcntl.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
static void *panel(void) { return mmap(0, W * H * 4L, 3, MAP_SHARED, open(getenv("Q2LOGO_MEM"), O_RDWR), 0); }
#else
static long sys6(long n, long a, long b, long c, long d, long e, long f)
{
	register long x8 asm("x8") = n, x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c, x3 asm("x3") = d, x4 asm("x4") = e, x5 asm("x5") = f;
	asm volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory"); return x0;
}
static long read(int f, void *b, unsigned long n) { return sys6(63, f, (long)b, n, 0, 0, 0); }
static void *panel(void) { return (void *)sys6(222, 0, W * H * 4L, 3, 1, sys6(56, -100, (long)"/dev/mem", 02 | 04010000, 0, 0, 0), FB_ADDR); }   /* O_RDWR | O_SYNC */
#endif
static int all(void *b, long n) { for (long r; n > 0; b = (char *)b + r, n -= r) if ((r = read(0, b, n)) <= 0) return 0; return 1; }

static int draw(int rot)
{
	static unsigned char row[W * 3]; unsigned char d[4];
	if (!all(d, 4)) return 1;
	int w = d[0] | d[1] << 8, h = d[2] | d[3] << 8; if (w < 1 || h < 1 || w > EH || h > EH) return 1;
	volatile unsigned *fb = panel(); if ((unsigned long)fb > -4096UL) return 1;   /* volatile: only 32-bit stores for this kind of memory */
	for (long i = 0; i < (long)W * H; i++) fb[i] = 0xff000000u;
	for (int j = 0; j < h; j++) {
		if (!all(row, w * 3)) return 1;
		for (int i = 0; i < w; i++) {
			int x = i - w / 2, y = j - h / 2, px, py; unsigned char *p = row + i * 3;
			switch (rot) {
			case 90:  px = W / 2 - 1 - y; py = EH / 2 + x; break;
			case 180: px = W / 2 - 1 - x; py = EH / 2 - 1 - y; break;
			case 270: px = W / 2 + y; py = EH / 2 - 1 - x; break;
			default:  px = W / 2 + x; py = EH / 2 + y;
			}
			fb[(long)py * W + px] = fb[(long)(py + EH) * W + px] = 0xff000000u | p[0] << 16 | p[1] << 8 | p[2];
		}
	}
	return 0;
}
static int num(const char *s) { int n = 0; while (*s >= '0' && *s <= '9') n = n * 10 + *s++ - '0'; return n; }
#ifdef TEST
int main(int argc, char **argv) { return draw(argc > 1 ? num(argv[1]) : 0); }
#else
__attribute__((used)) static void start(long *sp) { sys6(94, draw(sp[0] > 1 ? num((char *)sp[2]) : 0), 0, 0, 0, 0, 0); }
asm(".globl _start\n_start: mov x0, sp\n b start");
#endif
