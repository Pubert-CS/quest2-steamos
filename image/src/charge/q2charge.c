/* q2charge (desk-436) - what the headset shows while it is off and charging, like Quest OS:
 *   cable plugged in      battery with its percentage for 5 s, then dark
 *   power button tapped   the same again
 *   power button held     (1.5 s) makes the file FLAG and exits 0: src/init/init goes on and starts SteamOS
 * Exits 1 when there is no power button to wait for.  The LED and switching off when unplugged stay in init (charge_tick).
 *
 *   q2charge FLAG [rotation]
 *
 * Draws into the picture memory the bootloader leaves on the panels (as qscreen -S does); no display driver involved.
 * Q2CHARGE_ROOT = other root directory for /proc, /sys and /dev (tools/test_q2charge.py).
 * Build: see image/build.sh. */
#define _GNU_SOURCE
#include <dirent.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "../../../qscreen/qfont.h"

#define SHOW_S 5.0
#define HOLD_S 1.5
#define KEY_POWER 116
#define EVIOCGKEY96 0x80604518u /* _IOR('E', 0x18, char[96]) */
#define FB_ADDR 0x9c000000L     /* cont_splash_region in the device tree */
enum { W = 1920, H = 3664, EH = H / 2 }; /* the upper half is one eye, the lower half the other */

struct ev { uint64_t sec, usec; uint16_t type, code; int32_t val; };

static const char *root = "";
static volatile uint32_t *fb; /* 32-bit stores only: memset() may use instructions this kind of memory refuses */
static int rot = 270;
static char bl[512];
static int bl_on;

static const char *path(const char *p)
{
	static char b[4][512]; static int n;
	n = (n + 1) & 3; snprintf(b[n], sizeof b[n], "%s%s", root, p); return b[n];
}
static int rd(const char *p, char *b, int n)
{
	int f = open(p, O_RDONLY | O_CLOEXEC); if (f < 0) return -1;
	int r = read(f, b, n - 1); close(f); if (r < 0) return -1;
	b[r] = 0; b[strcspn(b, "\n")] = 0; return r;
}
static int rdint(const char *p, int d) { char b[32]; return rd(p, b, sizeof b) > 0 ? atoi(b) : d; }
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

/* ---- picture */
static void put(int x, int y, uint32_t c) /* x, y from the middle of the view, both eyes */
{
	for (int eye = 0; eye < 2; eye++) {
		int px, py;
		switch (rot) {
		case 90:  px = W / 2 - 1 - y; py = EH / 2 + x; break;
		case 180: px = W / 2 - 1 - x; py = EH / 2 - 1 - y; break;
		case 270: px = W / 2 + y; py = EH / 2 - 1 - x; break;
		default:  px = W / 2 + x; py = EH / 2 + y;
		}
		if (px >= 0 && px < W && py >= 0 && py < EH) fb[(size_t)(py + eye * EH) * W + px] = 0xff000000u | c;
	}
}
static int in_round(int x, int y, int x0, int y0, int x1, int y1, int r) /* x0 <= x < x1, corners of radius r */
{
	if (x < x0 || x >= x1 || y < y0 || y >= y1) return 0;
	int dx = x < x0 + r ? x0 + r - x : x >= x1 - r ? x - (x1 - r - 1) : 0;
	int dy = y < y0 + r ? y0 + r - y : y >= y1 - r ? y - (y1 - r - 1) : 0;
	return dx * dx + dy * dy <= r * r;
}
static int font_at(int ch, int x, int y) { return x >= 0 && y >= 0 && x < QF_W && y < QF_H && qfont[(ch - 32) * QF_H + y] >> (QF_W - 1 - x) & 1; }
static void draw(int pct)
{
	enum { BW = 190, BH = 90, SC = 5 }; /* half width and height of the battery; text size */
	uint32_t col = pct <= 10 ? 0xff3020 : pct >= 90 ? 0x30d050 : 0xffffff;
	char s[8]; snprintf(s, sizeof s, "%d%%", pct);
	int n = strlen(s), fill = -BW + 20 + (2 * BW - 40) * pct / 100;
	for (int y = -160; y < 200; y++)
		for (int x = -240; x < 240; x++) {
			uint32_t c = 0; int by = y + 60; /* the battery's own middle */
			if (in_round(x, by, -BW, -BH, BW, BH, 34) && !in_round(x, by, -BW + 10, -BH + 10, BW - 10, BH - 10, 24)) c = 0xffffff;
			else if (in_round(x, by, BW + 8, -28, BW + 26, 28, 8)) c = 0xffffff;
			else if (x < fill && in_round(x, by, -BW + 20, -BH + 20, BW - 20, BH - 20, 16)) c = col;
			int tx = x + n * QF_W * SC / 2, ty = y - 50;
			if (tx >= 0 && tx < n * QF_W * SC && ty >= 0 && ty < QF_H * SC) {
				/* enlarged with smooth edges: the four nearest dots, weighted */
				int ch = s[tx / (QF_W * SC)], u = (tx % (QF_W * SC)) * 2 + 1 - SC, v = ty * 2 + 1 - SC, d = 2 * SC;
				int gx = (u + d) / d - 1, gy = (v + d) / d - 1, fx = u - gx * d, fy = v - gy * d;
				int a = font_at(ch, gx, gy) * (d - fx) * (d - fy) + font_at(ch, gx + 1, gy) * fx * (d - fy) +
				        font_at(ch, gx, gy + 1) * (d - fx) * fy + font_at(ch, gx + 1, gy + 1) * fx * fy;
				if (a * 2 >= d * d) c = 0xffffff;
			}
			put(x, y, c);
		}
}
static void light(int on)
{
	char b[16]; int n = snprintf(b, sizeof b, "%d\n", on ? bl_on : 0), f;
	if (*bl && (f = open(bl, O_WRONLY | O_CLOEXEC)) >= 0) { if (write(f, b, n) != n) perror(bl); close(f); }
}
static void display_init(void)
{
	char d[400] = ""; struct dirent *e;
	DIR *D = opendir(path("/sys/class/backlight"));
	while (D && (e = readdir(D))) if (e->d_name[0] != '.') { snprintf(d, sizeof d, "%s/%s", path("/sys/class/backlight"), e->d_name); break; }
	if (*d) {
		char m[512]; snprintf(m, sizeof m, "%s/max_brightness", d); snprintf(bl, sizeof bl, "%s/brightness", d);
		int max = rdint(m, 255); bl_on = rdint(bl, 0);
		if (bl_on <= 0) bl_on = max / 3 > 0 ? max / 3 : 1;
	}
	if (D) closedir(D);
	int f = open(path("/dev/mem"), O_RDWR | O_SYNC | O_CLOEXEC); if (f < 0) { perror("/dev/mem"); return; }
	void *p = mmap(NULL, (size_t)W * H * 4, PROT_READ | PROT_WRITE, MAP_SHARED, f, *root ? 0 : FB_ADDR);
	close(f); if (p == MAP_FAILED) { perror("mmap"); return; }
	fb = p;
	for (size_t i = 0; i < (size_t)W * H; i++) fb[i] = 0xff000000u;
}
static int percent(void)
{
	int c = rdint(path("/sys/class/power_supply/bq27z561-0/capacity"), -1);   /* the fuel gauge is the accurate one */
	if (c < 0) c = rdint(path("/sys/class/power_supply/battery/capacity"), -1);
	return c > 100 ? 100 : c;
}

static int open_key(void)
{
	static char t[16384]; int f = open(path("/proc/bus/input/devices"), O_RDONLY | O_CLOEXEC), n = 0, r;
	if (f < 0) return -1;
	while ((r = read(f, t + n, sizeof t - 1 - n)) > 0) n += r;
	close(f); t[n] = 0;
	char *p = strstr(t, "Name=\"qpnp_pon\""), *q; if (!p) return -1;
	if ((q = strstr(p, "\n\n"))) *q = 0;
	if (!(p = strstr(p, "event"))) return -1;
	char d[64]; snprintf(d, sizeof d, "/dev/input/event%d", atoi(p + 5));
	return open(path(d), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
}

int main(int argc, char **argv)
{
	if (argc < 2) { fprintf(stderr, "usage: q2charge FLAG [rotation]\n"); return 2; }
	if (getenv("Q2CHARGE_ROOT")) root = getenv("Q2CHARGE_ROOT");
	if (argc > 2) rot = atoi(argv[2]);
	int key = -1;
	for (int i = 0; i < 100 && (key = open_key()) < 0; i++) usleep(100000);
	if (key < 0) { fprintf(stderr, "q2charge: no power button\n"); return 1; }
	display_init();
	unsigned char k[96] = { 0 };
	double t = now(), down = ioctl(key, EVIOCGKEY96, k) >= 0 && k[KEY_POWER / 8] >> (KEY_POWER % 8) & 1 ? t : -1, dark = 0;
	int shown = -1, lit = 0, want = 1;
	for (;;) {
		t = now();
		if (down >= 0 && t - down >= HOLD_S) break;
		if (want) { dark = t + SHOW_S; want = 0; }
		int on = fb && (t < dark || down >= 0), p = on ? percent() : -1;
		if (on && p >= 0) {
			if (p != shown) { draw(p); shown = p; }
			if (!lit) { light(1); lit = 1; }
		} else if (!on && lit) { light(0); lit = 0; }
		else if (!lit) light(0);   /* also when something else switched it on */
		struct pollfd pf = { key, POLLIN, 0 };
		if (poll(&pf, 1, down >= 0 || lit ? 50 : 1000) <= 0) continue;
		struct ev e[16]; int n = read(key, e, sizeof e);
		if (n < 0 || (n == 0 && !*root)) { usleep(200000); if (n < 0 && !(pf.revents & POLLIN)) return 1; continue; }
		for (int i = 0; i < n / (int)sizeof *e; i++)
			if (e[i].type == 1 && e[i].code == KEY_POWER) {
				if (e[i].val == 1) { down = now(); want = 1; }
				else if (e[i].val == 0) { down = -1; want = 1; }
			}
	}
	if (fb) for (size_t i = 0; i < (size_t)W * H; i++) fb[i] = 0xff000000u;
	light(1);
	int f = open(argv[1], O_WRONLY | O_CREAT | O_CLOEXEC, 0644);
	return f < 0;
}
