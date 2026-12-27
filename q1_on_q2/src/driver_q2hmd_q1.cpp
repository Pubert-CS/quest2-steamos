// SPDX-License-Identifier: MIT
// driver_q2hmd_q1 - Quest 2 SteamVR driver combining:
//   * Display / lens model / freestanding skeleton / PollHz / timewarp helpers from
//     quest2-steamos (URFAVF3MBOY, used with author's permission) image/src/hmd/driver_q2hmd.cpp.
//   * Touch controller model, component set, ModelPose / qDriverFromHead convention, button bits,
//     IgnoreSystemWhileMoving, SelectDashboardBindings and haptic bridge modelled on
//     nicolas-riera/Quest1-SteamOS src/steamvr-quest1 (MIT, Copyright (c) Quest1-SteamOS contributors).
//   * Head and controller 6DoF poses + buttons read from /dev/shm/q2ossdk, published by q2track_ossdk
//     (our Quest 2 port of Q1's q1trackd, running inside the island chroot against 2.10 libossdk).
//
// Built freestanding with clang (no libstdc++, no libm): libc symbols resolve from vrserver at load time.
#include <stddef.h>
#include <stdint.h>
#include "openvr_driver.h"
#include "q2ossdk_shm.h"

extern "C" {
int strcmp(const char *, const char *);
int strncmp(const char *, const char *, size_t);
char *strstr(const char *, const char *);
size_t strlen(const char *);
int memcmp(const void *, const void *, size_t);
void *memset(void *, int, size_t);
void *memcpy(void *, const void *, size_t);
void *malloc(size_t);
void free(void *);
int snprintf(char *, size_t, const char *, ...);
int vsnprintf(char *, size_t, const char *, __builtin_va_list);
char *getenv(const char *);
int open(const char *, int, ...);
int close(int);
long read(int, void *, unsigned long);
long write(int, const void *, unsigned long);
void *mmap(void *, size_t, int, int, int, long);
int munmap(void *, size_t);
int ftruncate(int, long);
struct q2ts { long tv_sec, tv_nsec; };
int nanosleep(const q2ts *, q2ts *);
int clock_gettime(int, q2ts *);
int usleep(unsigned);
typedef unsigned long q2thread;
int pthread_create(q2thread *, const void *, void *(*)(void *), void *);
struct dl_info_q { const char *dli_fname; void *dli_fbase; const char *dli_sname; void *dli_saddr; };
int dladdr(const void *, struct dl_info_q *);
}
void *operator new(size_t n) { return malloc(n); }
void operator delete(void *p) noexcept { free(p); }
void operator delete(void *p, size_t) noexcept { free(p); }
extern "C" void __cxa_pure_virtual() {}

using namespace vr;

static IVRDriverLog *g_log;
static IVRServerDriverHost *g_host;
static IVRProperties *g_props;
static IVRDriverInput *g_input;
static IVRSettings *g_settings;

static void Log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void Log(const char *fmt, ...)
{
	char b[768];
	__builtin_va_list ap; __builtin_va_start(ap, fmt); vsnprintf(b, sizeof b, fmt, ap); __builtin_va_end(ap);
	b[sizeof(b) - 1] = 0;
	if (g_log) g_log->Log(b);
}

static int envi(const char *n, int d)
{
	const char *v = getenv(n);
	if (!v || !*v) return d;
	int neg = 0, r = 0;
	if (*v == '-') { neg = 1; v++; }
	if (*v < '0' || *v > '9') return d;
	while (*v >= '0' && *v <= '9') { r = r * 10 + (*v++ - '0'); if (r > 100000000) break; }
	return neg ? -r : r;
}
static int64_t now_ns(void)
{
	q2ts n; clock_gettime(1 /*CLOCK_MONOTONIC*/, &n);
	return (int64_t)n.tv_sec * 1000000000LL + (int64_t)n.tv_nsec;
}
static float fclamp(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }
static double dclamp(double v, double lo, double hi) { return v < lo ? lo : v > hi ? hi : v; }
static void spin_lock(volatile int *l) { while (__atomic_exchange_n(l, 1, __ATOMIC_ACQUIRE)) {} }
static void spin_unlock(volatile int *l) { __atomic_store_n(l, 0, __ATOMIC_RELEASE); }
static bool path_exists(const char *p)
{
	int fd = open(p, 0 /*O_RDONLY*/ | 02000000 /*O_CLOEXEC*/);
	if (fd < 0) return false;
	close(fd);
	return true;
}
// Parse up to n whitespace-separated floats from a small file (no sscanf/stdio). Returns count parsed.
static int read_floats_file(const char *path, float *out, int n)
{
	int fd = open(path, 0 /*O_RDONLY*/ | 02000000 /*O_CLOEXEC*/);
	if (fd < 0) return 0;
	char b[256];
	long r = read(fd, b, sizeof(b) - 1);
	close(fd);
	if (r <= 0) return 0;
	b[r] = 0;
	int got = 0;
	int i = 0;
	while (b[i] && got < n) {
		while (b[i] == ' ' || b[i] == '\t' || b[i] == '\n' || b[i] == '\r') i++;
		if (!b[i]) break;
		int neg = 0;
		if (b[i] == '-' || b[i] == '+') { neg = (b[i] == '-'); i++; }
		float v = 0; int any = 0;
		while (b[i] >= '0' && b[i] <= '9') { v = v * 10.0f + (float)(b[i] - '0'); i++; any = 1; }
		if (b[i] == '.') {
			i++; float f = 0.1f;
			while (b[i] >= '0' && b[i] <= '9') { v += (float)(b[i] - '0') * f; f *= 0.1f; i++; any = 1; }
		}
		if (!any) break;
		out[got++] = neg ? -v : v;
	}
	return got;
}
static int read_int_file(const char *path, int def)
{
	int fd = open(path, 0 /*O_RDONLY*/ | 02000000 /*O_CLOEXEC*/);
	if (fd < 0) return def;
	char b[32]; long n = read(fd, b, sizeof(b) - 1); close(fd);
	if (n <= 0) return def;
	int i = 0, neg = 0, v = 0;
	if (b[i] == '-') { neg = 1; i++; }
	if (b[i] < '0' || b[i] > '9') return def;
	while (i < n && b[i] >= '0' && b[i] <= '9') { v = v * 10 + (b[i] - '0'); i++; }
	return neg ? -v : v;
}

// ---- Q2 display / lens model (from driver_q2hmd.cpp) -------------------------------------------------
static uint32_t DW = 1920, DH = 3664;
static const uint32_t EW = 1832, EH = 1920;
static float TMAX = 2.4f, TPROJ = 1.3f, DCTR = 0.0f;
static const float LA[11] = {1.0f,1.0374f,1.0810f,1.1330f,1.1970f,1.2754f,1.3771f,1.5133f,1.7018f,1.9732f,2.3f};
static float crom(float t)
{
	if (t < 0) t = 0; if (t > 1) t = 1;
	float f = t * 10.0f; int i = (int)f; if (i > 9) i = 9; float u = f - (float)i;
	float p1 = LA[i], p2 = LA[i + 1];
	float p0 = i > 0 ? LA[i - 1] : 2 * p1 - p2, p3 = i < 9 ? LA[i + 2] : 2 * p2 - p1;
	return 0.5f * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u + (-p0 + 3 * p1 - 3 * p2 + p3) * u * u * u);
}
static int IPDPOS = 2;
static float T_IN = 1.0f, T_OUT = 1.1504f, T_UP = 1.1106f, T_DN = 1.1918f, LENS_IN = 0.0002f;
static float g_lens_adj_m;   // Q2VR_LENSADJ offset preserved when IPD position changes live
static const float LENS_UP = 0.00125f, PITCH = 0.06018085f / 1832.0f, MPT = 0.0389f;
static void set_ipdpos(int p)
{
	IPDPOS = p < 1 ? 1 : p > 3 ? 3 : p;
	static const float tin[3] = { 0.9004f, 1.0f, 1.0f }, tout[3] = { 1.2799f, 1.1504f, 0.9325f }, iad[3] = { 0.058f, 0.063f, 0.068f };
	// desk-433: Q2VR_FOV % of Meta's view (100-130): the edges of the rendered view, a straight black frame when the eye sits close
	// or the picture lags a head turn, move out of sight.  Same number of pixels, so the middle gets that much coarser.
	float k = envi("Q2VR_FOV", 110) / 100.0f; k = k < 1.0f ? 1.0f : k > 1.3f ? 1.3f : k;
	T_IN = tin[IPDPOS - 1] * k; T_OUT = tout[IPDPOS - 1] * k; T_UP = 1.1106f * k; T_DN = 1.1918f * k;
	LENS_IN = (0.06340085f - iad[IPDPOS - 1]) * 0.5f + g_lens_adj_m;   // Meta's values, see image/src/hmd/driver_q2hmd.cpp
}
static float cr10(float rsq)
{
	const float *K = LA;
	float f = 10.0f * rsq; int k = (int)f; if (k < 0) k = 0; if (k > 10) k = 10; float t = f - (float)k;
	float p0, m0, p1, m1;
	if (k == 0) { p0 = 1; m0 = K[1] - K[0]; p1 = K[1]; m1 = 0.5f * (K[2] - K[0]); }
	else if (k < 9) { p0 = K[k]; m0 = 0.5f * (K[k + 1] - K[k - 1]); p1 = K[k + 1]; m1 = 0.5f * (K[k + 2] - K[k]); }
	else if (k == 9) { p0 = K[9]; m0 = 0.5f * (K[10] - K[8]); p1 = K[10]; m1 = K[10] - K[9]; }
	else { p0 = K[10]; m0 = K[10] - K[9]; p1 = p0 + m0; m1 = m0; }
	float omt = 1 - t;
	return (p0 * (1 + 2 * t) + m0 * t) * omt * omt + (p1 * (1 + 2 * omt) - m1 * omt) * t * t;
}
static void meta_distort(int eye, float cx, float cy, float uv[3][2])
{
	float px = (cx + 0.5f - (float)EW * 0.5f) * PITCH, py = ((float)EH * 0.5f - (cy + 0.5f)) * PITCH;
	float lx = eye == 0 ? LENS_IN : -LENS_IN;
	float x = (px - lx) / MPT, y = (py - LENS_UP) / MPT, rsq = x * x + y * y, s = cr10(rsq);
	float cs[3] = { 0.996f - 0.007f * rsq, 1.0f, 1.006f + 0.020f * rsq };
	float l = eye == 0 ? -T_OUT : -T_IN, r = eye == 0 ? T_IN : T_OUT;
	for (int c = 0; c < 3; c++) {
		float tx = x * s * cs[c], ty = y * s * cs[c];
		uv[c][0] = (tx - l) / (r - l);
		uv[c][1] = (T_UP - ty) / (T_UP + T_DN);
	}
}
static int OLDLENS = 0;
static void distort(int eye, float u, float v, float *ou, float *ov)
{
	float cx = (float)(EW - 1) - v * (float)EW, cy = u * (float)EH;
	float cxs = (float)EW * 0.5f + (eye == 0 ? DCTR : -DCTR), cys = (float)EH * 0.5f, rmax = 0.5f * (float)EH;
	float dx = (cx - cxs) / rmax, dy = (cy - cys) / rmax;
	float rs = __builtin_sqrtf(dx * dx + dy * dy);
	float q = rs;
	for (int k = 0; k < 12; k++) q = rs / crom(q);
	float sc = rs > 1e-6f ? q / rs : 1.0f;
	float tx = dx * sc * TMAX, ty = dy * sc * TMAX;
	*ou = (tx + TPROJ) / (2 * TPROJ); *ov = (ty + TPROJ) / (2 * TPROJ);
}

static void setStr(PropertyContainerHandle_t c, ETrackedDeviceProperty p, const char *s)
{
	PropertyWrite_t w = {}; w.prop = p; w.writeType = PropertyWrite_Set; w.pvBuffer = (void *)s;
	uint32_t n = 0; while (s[n]) n++; w.unBufferSize = n + 1; w.unTag = k_unStringPropertyTag;
	g_props->WritePropertyBatch(c, &w, 1);
}
template <class T> static void setVal(PropertyContainerHandle_t c, ETrackedDeviceProperty p, T v, PropertyTypeTag_t tag)
{
	PropertyWrite_t w = {}; w.prop = p; w.writeType = PropertyWrite_Set; w.pvBuffer = &v; w.unBufferSize = sizeof v; w.unTag = tag;
	g_props->WritePropertyBatch(c, &w, 1);
}

class Q2Display : public IVRDisplayComponent {
public:
	void GetWindowBounds(int32_t *x, int32_t *y, uint32_t *w, uint32_t *h) override { *x = 0; *y = 0; *w = DW; *h = DH; }
	bool IsDisplayOnDesktop() override { return envi("Q2VR_ONDESKTOP", 0) != 0; }
	bool IsDisplayRealDisplay() override { return true; }
	void GetRecommendedRenderTargetSize(uint32_t *w, uint32_t *h) override
	{
		*w = (uint32_t)envi("Q2VR_RT", 1440);
		*h = OLDLENS ? *w : (uint32_t)((float)*w * (T_UP + T_DN) / (T_IN + T_OUT) + 0.5f) & ~1u;
	}
	void GetEyeOutputViewport(EVREye e, uint32_t *x, uint32_t *y, uint32_t *w, uint32_t *h) override
	{
		static int sw = envi("Q2VR_EYESWAP", 0);
		*x = 0; *y = ((e == Eye_Left) != (sw != 0)) ? 0 : DH / 2; *w = DW; *h = DH / 2;
	}
	void GetProjectionRaw(EVREye e, float *l, float *r, float *t, float *b) override
	{
		if (OLDLENS) { *l = -TPROJ; *r = TPROJ; *t = -TPROJ; *b = TPROJ; return; }
		*l = e == Eye_Left ? -T_OUT : -T_IN; *r = e == Eye_Left ? T_IN : T_OUT; *t = -T_UP; *b = T_DN;
	}
	DistortionCoordinates_t ComputeDistortion(EVREye e, float u, float v) override
	{
		DistortionCoordinates_t d;
		if (OLDLENS) {
			float ou, ov; distort(e == Eye_Left ? 0 : 1, u, v, &ou, &ov);
			d.rfRed[0] = d.rfGreen[0] = d.rfBlue[0] = ou; d.rfRed[1] = d.rfGreen[1] = d.rfBlue[1] = ov; return d;
		}
		float cx = (float)(EW - 1) - v * (float)EW, cy = u * (float)EH;
		float uv[3][2]; meta_distort(e == Eye_Left ? 0 : 1, cx, cy, uv);
		d.rfRed[0] = uv[0][0]; d.rfRed[1] = uv[0][1]; d.rfGreen[0] = uv[1][0]; d.rfGreen[1] = uv[1][1];
		d.rfBlue[0] = uv[2][0]; d.rfBlue[1] = uv[2][1];
		return d;
	}
	bool ComputeInverseDistortion(HmdVector2_t *res, EVREye e, uint32_t ch, float u, float v) override
	{
		if (!res || OLDLENS) return false;
		if (ch > 2) ch = 1;
		int eye = e == Eye_Left ? 0 : 1;
		float l = eye == 0 ? -T_OUT : -T_IN, r = eye == 0 ? T_IN : T_OUT;
		float lx = eye == 0 ? LENS_IN : -LENS_IN;
		float tx = l + u * (r - l), ty = T_UP - v * (T_UP + T_DN);
		float px = tx * MPT + lx, py = ty * MPT + LENS_UP;
		float cx = px / PITCH + (float)EW * 0.5f - 0.5f;
		float cy = (float)EH * 0.5f - 0.5f - py / PITCH;
		for (int it = 0; it < 5; it++) {
			float uv[3][2], uvx[3][2], uvy[3][2];
			meta_distort(eye, cx, cy, uv);
			float fx = uv[ch][0] - u, fy = uv[ch][1] - v;
			float afx = fx < 0 ? -fx : fx, afy = fy < 0 ? -fy : fy;
			if (afx + afy < 1e-5f) break;
			const float eps = 0.5f;
			meta_distort(eye, cx + eps, cy, uvx);
			meta_distort(eye, cx, cy + eps, uvy);
			float j00 = (uvx[ch][0] - uv[ch][0]) / eps, j01 = (uvy[ch][0] - uv[ch][0]) / eps;
			float j10 = (uvx[ch][1] - uv[ch][1]) / eps, j11 = (uvy[ch][1] - uv[ch][1]) / eps;
			float det = j00 * j11 - j01 * j10;
			float ad = det < 0 ? -det : det;
			if (ad < 1e-12f) return false;
			float dx = (-fx * j11 + fy * j01) / det, dy = (-fy * j00 + fx * j10) / det;
			if (dx > 200) dx = 200; if (dx < -200) dx = -200;
			if (dy > 200) dy = 200; if (dy < -200) dy = -200;
			cx += dx; cy += dy;
		}
		float u_in = cy / (float)EH, v_in = ((float)(EW - 1) - cx) / (float)EW;
		DistortionCoordinates_t chk = ComputeDistortion(e, u_in, v_in);
		float ru = (ch == 0 ? chk.rfRed[0] : ch == 1 ? chk.rfGreen[0] : chk.rfBlue[0]) - u;
		float rv = (ch == 0 ? chk.rfRed[1] : ch == 1 ? chk.rfGreen[1] : chk.rfBlue[1]) - v;
		if (ru < 0) ru = -ru; if (rv < 0) rv = -rv;
		if (ru + rv > 0.01f) return false;
		res->v[0] = u_in; res->v[1] = v_in;
		return true;
	}
};

// ---- Quaternions: SteamVR order (w, x, y, z) unless noted -------------------------------------------
static void qrot(const double q[4], const double v[3], double o[3])
{
	double x = q[1], y = q[2], z = q[3], w = q[0];
	double tx = 2 * (y * v[2] - z * v[1]), ty = 2 * (z * v[0] - x * v[2]), tz = 2 * (x * v[1] - y * v[0]);
	o[0] = v[0] + w * tx + (y * tz - z * ty); o[1] = v[1] + w * ty + (z * tx - x * tz); o[2] = v[2] + w * tz + (x * ty - y * tx);
}
static void qrot_conj(const double q[4], const double v[3], double o[3])
{
	double qc[4] = { q[0], -q[1], -q[2], -q[3] };
	qrot(qc, v, o);
}
static void qnormalize(double q[4])
{
	double n = __builtin_sqrt(q[0]*q[0] + q[1]*q[1] + q[2]*q[2] + q[3]*q[3]);
	if (!(n > 1e-9)) { q[0] = 1; q[1] = q[2] = q[3] = 0; return; }
	for (int i = 0; i < 4; i++) q[i] /= n;
}
static double q_sin(double x) { double x2 = x * x; return x * (1 - x2 / 6 * (1 - x2 / 20 * (1 - x2 / 42 * (1 - x2 / 72)))); }
static double q_cos(double x) { double x2 = x * x; return 1 - x2 / 2 * (1 - x2 / 12 * (1 - x2 / 30 * (1 - x2 / 56))); }
static void q_rotx_deg(double deg, double q[4])
{
	double half = deg * 3.14159265358979323846 / 360.0;
	q[0] = q_cos(half); q[1] = q_sin(half); q[2] = 0; q[3] = 0;
}
static void quat_matrix34(const double q_in[4], const double t[3], HmdMatrix34_t &m)
{
	double q[4] = { q_in[0], q_in[1], q_in[2], q_in[3] };
	qnormalize(q);
	m.m[0][0] = (float)(1 - 2 * (q[2] * q[2] + q[3] * q[3]));
	m.m[0][1] = (float)(2 * (q[1] * q[2] - q[3] * q[0]));
	m.m[0][2] = (float)(2 * (q[1] * q[3] + q[2] * q[0]));
	m.m[1][0] = (float)(2 * (q[1] * q[2] + q[3] * q[0]));
	m.m[1][1] = (float)(1 - 2 * (q[1] * q[1] + q[3] * q[3]));
	m.m[1][2] = (float)(2 * (q[2] * q[3] - q[1] * q[0]));
	m.m[2][0] = (float)(2 * (q[1] * q[3] - q[2] * q[0]));
	m.m[2][1] = (float)(2 * (q[2] * q[3] + q[1] * q[0]));
	m.m[2][2] = (float)(1 - 2 * (q[1] * q[1] + q[2] * q[2]));
	m.m[0][3] = (float)t[0]; m.m[1][3] = (float)t[1]; m.m[2][3] = (float)t[2];
}

// ---- Fallback /dev/shm/q2pose reader (3DoF IMU from q2headtrack; only used BEFORE first Meta pose) ----
static volatile uint32_t *g_pose;
static bool read_pose(double o[8])
{
	if (!g_pose) {
		static int tries;
		if (tries++ % 500) return false;
		int fd = open("/dev/shm/q2pose", 0 /*O_RDONLY*/);
		if (fd < 0) return false;
		void *m = mmap(0, 4096, 1 /*PROT_READ*/, 1 /*MAP_SHARED*/, fd, 0);
		close(fd);
		if (m == (void *)-1) return false;
		g_pose = (volatile uint32_t *)m;
		Log("q2hmd: fallback IMU pose source found (/dev/shm/q2pose)\n");
	}
	static double last[8]; static bool have;
	for (int k = 0; k < 20000; k++) {
		uint32_t s0 = __atomic_load_n(g_pose, __ATOMIC_ACQUIRE);
		if (s0 & 1) continue;
		volatile double *d = (volatile double *)((volatile char *)g_pose + 8);
		double t[8];
		for (int i = 0; i < 8; i++) t[i] = d[i];
		__atomic_thread_fence(__ATOMIC_ACQUIRE);
		if (__atomic_load_n(g_pose, __ATOMIC_ACQUIRE) == s0) {
			if (!s0) break;
			for (int i = 0; i < 8; i++) o[i] = last[i] = t[i];
			have = true; return true;
		}
	}
	if (have) { for (int i = 0; i < 8; i++) o[i] = last[i]; return true; }
	return false;
}

// ---- Timewarp held-pose tick handshake (/dev/shm/q2tw, from Q2's driver; Q2VR_TW=0 by default) --------
static volatile uint8_t *g_tw;
static bool tw_map()
{
	if (g_tw) return true;
	static int tries;
	if (tries++ % 500) return false;
	int fd = open("/dev/shm/q2tw", 2 /*O_RDWR*/ | 0100 /*O_CREAT*/ | 02000000 /*O_CLOEXEC*/, 0666);
	if (fd < 0) return false;
	ftruncate(fd, 4096);
	void *m = mmap(0, 4096, 3 /*PROT_READ|PROT_WRITE*/, 1 /*MAP_SHARED*/, fd, 0);
	close(fd);
	if (m == (void *)-1) return false;
	g_tw = (volatile uint8_t *)m;
	return true;
}
// SteamVR predicts DriverPose_t from poseTimeOffset with vecAngularVelocity in qRotation's (device-local)
// frame: Q1's on-device SteamVR spin test (Quest1-SteamOS docs/controllers-native.md, 2026-12-06) measured
// 4.2 deg mean error in qRotation's frame at 50 ms ahead vs 9.2 deg in base/world space (1.1 vs 4.0 deg at
// 20 ms).  libossdk's head angular_velocity (+0x2c) is ALREADY head-local (metapose.c, q2ossdk_shm.h), so
// rotating it by q into world predicted turns about the wrong axis when the head was tilted.
// Q2VR_HMDVEL_LOCAL=0 (or live file /dev/shm/q2-hmdvel-local / /var/lib/q2/hmdvel_local = 0) restores the
// legacy world rotation for A/B.  g_pred_pct default stays 75 (commit 5acc8e0: 0.71 deg lag at both 75 and
// 100, 146 vs 189 wobbles at 32 ms photon time; live /var/lib/q2/predict and Q2VR_PRED_PCT unchanged).
static volatile int g_pred_pct = 75;
static volatile int g_hmdvel_local = 1;
static void pred_poll()
{
	static int env_def = -1, hvl_def = -1;
	if (env_def < 0) { env_def = envi("Q2VR_PRED_PCT", 75); g_pred_pct = env_def; }
	if (hvl_def < 0) { hvl_def = envi("Q2VR_HMDVEL_LOCAL", 1) ? 1 : 0; g_hmdvel_local = hvl_def; }
	int pv = env_def;
	int fd = open("/var/lib/q2/predict", 0);
	if (fd >= 0) {
		char b[8] = { 0 }; long n = read(fd, b, 7); close(fd);
		if (n > 0 && b[0] >= '0' && b[0] <= '9') { pv = 0; for (int i = 0; i < n && b[i] >= '0' && b[i] <= '9'; i++) pv = pv * 10 + (b[i] - '0'); }
	}
	if (pv < 0) pv = 0; if (pv > 100) pv = 100;
	if (pv != g_pred_pct) { Log("q2hmd: head prediction %d%% of the turn rate\n", pv); g_pred_pct = pv; }
	int hv = read_int_file("/dev/shm/q2-hmdvel-local", -123456789);
	if (hv == -123456789) hv = read_int_file("/var/lib/q2/hmdvel_local", hvl_def);
	hv = hv ? 1 : 0;
	if (hv != g_hmdvel_local) { Log("q2hmd: head angular velocity %s (Q2VR_HMDVEL_LOCAL)\n", hv ? "device-local (qRotation frame)" : "legacy world-rotated"); g_hmdvel_local = hv; }
}
static void tw_predict(const double o[8], double t, double q[4])
{
	double dt = t - o[4]; if (!(dt > 0)) dt = 0; if (dt > 0.08) dt = 0.08;
	double a[3] = { o[5] * dt, o[6] * dt, o[7] * dt }, aa = a[0] * a[0] + a[1] * a[1] + a[2] * a[2];
	double d[4] = { 1 - aa / 8, a[0] / 2, a[1] / 2, a[2] / 2 };
	q[0] = o[0] * d[0] - o[1] * d[1] - o[2] * d[2] - o[3] * d[3];
	q[1] = o[0] * d[1] + o[1] * d[0] + o[2] * d[3] - o[3] * d[2];
	q[2] = o[0] * d[2] - o[1] * d[3] + o[2] * d[0] + o[3] * d[1];
	q[3] = o[0] * d[3] + o[1] * d[2] - o[2] * d[1] + o[3] * d[0];
	qnormalize(q);
}
static bool tw_held(const double o[8], double q[4])
{
	static int on = -1, photon; static uint64_t held = ~0ull; static double hq[4];
	if (on < 0) { on = envi("Q2VR_TW", 0) == 1 && envi("Q2VR_TWPOSE", 1); photon = envi("Q2VR_PHOTON_MS", 32); }
	if (!on || !tw_map()) return false;
	uint64_t tick = __atomic_load_n((volatile uint64_t *)(g_tw + 8), __ATOMIC_ACQUIRE), tns = *(volatile uint64_t *)(g_tw + 16);
	uint64_t now = (uint64_t)now_ns();
	if (!tick || !tns || now < tns || now - tns > 200000000ull) return false;
	if (tick != held) {
		tw_predict(o, (double)tns * 1e-9 + photon * 1e-3, hq);
		volatile uint8_t *s = g_tw + 64 + 64 * (tick % 32);
		volatile uint64_t *sq = (volatile uint64_t *)s;
		uint64_t s0 = *sq;
		__atomic_store_n(sq, s0 | 1, __ATOMIC_RELEASE); __atomic_thread_fence(__ATOMIC_SEQ_CST);
		*(volatile uint64_t *)(s + 8) = tick;
		for (int i = 0; i < 4; i++) ((volatile double *)(s + 16))[i] = hq[i];
		__atomic_store_n(sq, (s0 | 1) + 1, __ATOMIC_RELEASE);
		__atomic_store_n((volatile uint64_t *)(g_tw + 24), tick, __ATOMIC_RELEASE);
		held = tick;
	}
	for (int i = 0; i < 4; i++) q[i] = hq[i];
	return true;
}

// ---- /dev/shm/q2ossdk seqlock reader (shared with bionic q2track_ossdk inside the island) ------------
static_assert(offsetof(struct q2ossdk_shm, head) == 0x30, "shm head offset");
static_assert(offsetof(struct q2ossdk_shm, controller) == 0xa0, "shm controller offset");
static_assert(offsetof(struct q2ossdk_shm, haptic_seq) == 0x1e0, "shm haptic_seq offset");
static_assert(offsetof(struct q2ossdk_shm, haptic_amplitude) == 0x1e8, "shm haptic_amplitude offset");
static_assert(offsetof(struct q2ossdk_shm, haptic_until_ns) == 0x1f0, "shm haptic_until offset");

static volatile uint8_t *g_map;
static volatile int g_map_meta_lock;
static int64_t g_last_open_try, g_last_liveness_ns, g_map_change_ns;
static uint64_t g_map_seen_updates;
// Mappings replaced by remap are retired here and only munmap'd 32 remaps later (>=48 s at the 1.5 s
// remap throttle), so no thread holding a previously loaded g_map pointer can ever fault on unmapped pages.
static void *g_retired[32];
static int g_retired_n, g_retired_pos;
static const char *shm_path(void)
{
	const char *p = getenv("Q2OSSDK_SHM");
	return p && *p ? p : Q2OSSDK_SHM_PATH_DEFAULT;
}
static void *shm_map_file(void)
{
	int fd = open(shm_path(), 2 /*O_RDWR*/ | 02000000 /*O_CLOEXEC*/);
	if (fd < 0) return nullptr;
	void *m = mmap(0, 4096, 3 /*PROT_READ|PROT_WRITE*/, 1 /*MAP_SHARED*/, fd, 0);
	close(fd);
	return m == (void *)-1 ? nullptr : m;
}
static void shm_retire_map(void *old)
{
	if (!old) return;
	void *victim = nullptr;
	spin_lock(&g_map_meta_lock);
	if (g_retired_n < 32) {
		g_retired[g_retired_n++] = old;
	} else {
		victim = g_retired[g_retired_pos];
		g_retired[g_retired_pos] = old;
		g_retired_pos = (g_retired_pos + 1) & 31;
	}
	spin_unlock(&g_map_meta_lock);
	if (victim) munmap(victim, 4096);
}
// Direct seqlock snapshot straight from the live mapping (no intermediate shared-cache copy and no spinlock
// serialization between pose_thread, vrserver's GetPose callers and haptics).
static bool shm_read_direct(struct q2ossdk_shm *out)
{
	volatile uint8_t *map = __atomic_load_n(&g_map, __ATOMIC_ACQUIRE);
	if (!map || !out) return false;
	volatile uint32_t *seqp = (volatile uint32_t *)(map + offsetof(struct q2ossdk_shm, seq));
	for (int k = 0; k < 2000; k++) {
		uint32_t s0 = __atomic_load_n(seqp, __ATOMIC_ACQUIRE);
		if (s0 & 1) continue;
		if (!s0) return false;
		memcpy(out, (const void *)map, sizeof(*out));
		__atomic_thread_fence(__ATOMIC_ACQUIRE);
		if (__atomic_load_n(seqp, __ATOMIC_ACQUIRE) == s0)
			return out->magic == Q2OSSDK_MAGIC && out->version == Q2OSSDK_VERSION;
	}
	return false;
}
// If the writer is preempted mid-seqlock (seq stuck odd for longer than the spin budget), fall back to the
// last complete snapshot rather than dropping poseIsValid for a tick; pose_compute's sh_age window still
// bounds how old a snapshot can be used.  Normal reads never touch this cache.
static struct q2ossdk_shm g_last_good_sh;
static volatile int g_last_good_lock;
static bool g_last_good_valid;
static bool shm_read_or_last_good(struct q2ossdk_shm *out)
{
	if (shm_read_direct(out)) {
		spin_lock(&g_last_good_lock);
		memcpy(&g_last_good_sh, out, sizeof(*out));
		g_last_good_valid = true;
		spin_unlock(&g_last_good_lock);
		return true;
	}
	spin_lock(&g_last_good_lock);
	bool ok = g_last_good_valid;
	if (ok) memcpy(out, &g_last_good_sh, sizeof(*out));
	spin_unlock(&g_last_good_lock);
	return ok;
}
// Mapping lifecycle maintenance (throttled internally; safe to call from any thread, never unmaps a live
// mapping out from under readers).
static void shm_poll(void)
{
	int64_t now = now_ns();
	volatile uint8_t *map = __atomic_load_n(&g_map, __ATOMIC_ACQUIRE);
	if (!map) {
		spin_lock(&g_map_meta_lock);
		bool try_open = (now - g_last_open_try >= 250000000LL);
		if (try_open) g_last_open_try = now;
		spin_unlock(&g_map_meta_lock);
		if (!try_open) return;
		void *m = shm_map_file();
		if (!m) return;
		volatile uint8_t *prev = __atomic_exchange_n(&g_map, (volatile uint8_t *)m, __ATOMIC_ACQ_REL);
		if (prev) shm_retire_map((void *)prev);
		spin_lock(&g_map_meta_lock);
		g_map_change_ns = now; g_map_seen_updates = 0; g_last_liveness_ns = now;
		spin_unlock(&g_map_meta_lock);
		Log("q2hmd: mapped %s for head/controller poses, buttons and haptics\n", shm_path());
		return;
	}
	spin_lock(&g_map_meta_lock);
	bool check = (now - g_last_liveness_ns >= 100000000LL);
	if (check) g_last_liveness_ns = now;
	spin_unlock(&g_map_meta_lock);
	if (!check) return;

	struct q2ossdk_shm tmp;
	bool ok = shm_read_direct(&tmp);
	spin_lock(&g_map_meta_lock);
	if (ok && (g_map_change_ns == 0 || tmp.updates != g_map_seen_updates)) {
		g_map_change_ns = now;
		g_map_seen_updates = tmp.updates;
	}
	int64_t chg = g_map_change_ns;
	spin_unlock(&g_map_meta_lock);

	// Daemon restarts rename() a fresh inode over the shm path: remap once stale for >1.5 s.
	if (chg && now - chg > 1500000000LL) {
		void *m = shm_map_file();
		if (m) {
			volatile uint8_t *prev = __atomic_exchange_n(&g_map, (volatile uint8_t *)m, __ATOMIC_ACQ_REL);
			if (prev) shm_retire_map((void *)prev);
			spin_lock(&g_map_meta_lock);
			g_map_change_ns = now;
			g_map_seen_updates = 0;
			spin_unlock(&g_map_meta_lock);
			Log("q2hmd: q2ossdk updates stale >1.5 s - remapped shm\n");
		}
	}
}
// Client -> daemon haptic request: write amplitude & until first, release fence, then haptic_seq.
static void shm_write_haptic(int slot, float amp, int64_t until_ns)
{
	if (slot < 0 || slot > 1) return;
	volatile uint8_t *b = __atomic_load_n(&g_map, __ATOMIC_ACQUIRE);
	if (!b) { shm_poll(); b = __atomic_load_n(&g_map, __ATOMIC_ACQUIRE); if (!b) return; }
	if (!amp || amp < 0.0f) amp = 0.0f;
	if (amp > 1.0f) amp = 1.0f;
	*(volatile float *)(b + offsetof(struct q2ossdk_shm, haptic_amplitude) + slot * sizeof(float)) = amp;
	*(volatile int64_t *)(b + offsetof(struct q2ossdk_shm, haptic_until_ns) + slot * sizeof(int64_t)) = amp > 0.0f ? until_ns : 0;
	__atomic_thread_fence(__ATOMIC_RELEASE);
	volatile uint32_t *sp = (volatile uint32_t *)(b + offsetof(struct q2ossdk_shm, haptic_seq) + slot * sizeof(uint32_t));
	__atomic_add_fetch(sp, 1, __ATOMIC_RELEASE);
}

// ---- Live controller knobs (all RAM / read-only files) ----------------------------------------------
struct CtlKnobs {
	double pitch_deg;        // default 39.4 (Q1 tuned raw->aim pitch)
	double dx_cm, dy_cm, dz_cm; // default 0.7, 3.5, -4.0 (mirrored per hand in x)
	double vs;               // velocity scale default 0.5
	int sys_to_game;         // default 0: left Menu opens dashboard via /input/system/click (C_MENU_CLICK = 0)
	int btn_bits[10];        // optional bit override (-1 = verified default bit): AX, AXt, BY, BYt, sysL, sysR, stick, stickt, trigt, thumbrest
};
static struct CtlKnobs g_knobs;
static volatile int g_knobs_lock;
static void knobs_init_once(void)
{
	static bool done;
	if (done) return;
	done = true;
	g_knobs.pitch_deg = 39.4; g_knobs.dx_cm = 0.7; g_knobs.dy_cm = 3.5; g_knobs.dz_cm = -4.0; g_knobs.vs = 0.5; g_knobs.sys_to_game = 0;
	for (int i = 0; i < 10; i++) g_knobs.btn_bits[i] = -1;
}
static void knobs_poll(void)
{
	static int64_t last;
	int64_t now = now_ns();
	if (now - last < 500000000LL) return;
	last = now;
	knobs_init_once();
	CtlKnobs k = g_knobs;
	// <pitch_deg> <dx_cm> <dy_cm> <dz_cm> <vs> [menu_to_game]
	float f[8];
	int n = read_floats_file("/dev/shm/q2-touch-fix", f, 8);
	if (!n) n = read_floats_file("/tmp/q2-touch-fix", f, 8);
	if (n >= 1) k.pitch_deg = dclamp(f[0], -89.0, 89.0);
	if (n >= 4) { k.dx_cm = dclamp(f[1], -20.0, 20.0); k.dy_cm = dclamp(f[2], -20.0, 20.0); k.dz_cm = dclamp(f[3], -20.0, 20.0); }
	if (n >= 5) k.vs = dclamp(f[4], 0.0, 2.0);
	if (n >= 6) k.sys_to_game = (f[5] != 0.0f);
	int bb[10];
	// parse button bits override as 10 space-separated ints
	{
		int fd = open("/dev/shm/q2-btn-bits", 0);
		if (fd >= 0) {
			char b[128]; long r = read(fd, b, sizeof(b) - 1); close(fd);
			if (r > 0) {
				b[r] = 0; int i = 0, cnt = 0;
				while (b[i] && cnt < 10) {
					while (b[i] == ' ' || b[i] == '\n' || b[i] == '\t' || b[i] == ',') i++;
					if (!b[i]) break;
					int neg = 0; if (b[i] == '-') { neg = 1; i++; }
					if (b[i] < '0' || b[i] > '9') break;
					int v = 0; while (b[i] >= '0' && b[i] <= '9') { v = v * 10 + (b[i] - '0'); i++; }
					bb[cnt++] = neg ? -v : v;
				}
				if (cnt == 10) for (int j = 0; j < 10; j++) k.btn_bits[j] = (bb[j] >= 0 && bb[j] < 32) ? bb[j] : -1;
			}
		}
	}
	spin_lock(&g_knobs_lock);
	g_knobs = k;
	spin_unlock(&g_knobs_lock);
}
static CtlKnobs knobs_get(void) { spin_lock(&g_knobs_lock); CtlKnobs k = g_knobs; spin_unlock(&g_knobs_lock); return k; }

// ---- Q1 Touch controller model (components 1:1 with q2_touch_profile.json) ---------------------------
enum CIdx {
	C_SYSTEM_CLICK = 0, C_MENU_CLICK, C_PRIMARY_CLICK, C_PRIMARY_TOUCH, C_SECONDARY_CLICK, C_SECONDARY_TOUCH,
	C_TRIGGER_VALUE, C_TRIGGER_TOUCH, C_GRIP_VALUE, C_GRIP_TOUCH, C_STICK_X, C_STICK_Y, C_STICK_CLICK,
	C_STICK_TOUCH, C_THUMBREST_TOUCH, C_COUNT
};
enum PCIdx { PC_TIP = 0, PC_AIM, PC_XGRIP, PC_HANDGRIP, PC_GRIP, PC_COUNT };

static void model_pose_mat(int c, bool left, HmdMatrix34_t &m)
{
	// Q1 controller_kind.h / ModelPose: Quest 2 Touch render model offsets relative to the raw device pose.
	static const double rx[5] = { -37.4, -39.4, 20.6, 5.037, 20.6 };
	static const double tx[5] = { 0.016694, 0.007, 0.007, 0.0, 0.007 };
	static const double ty[5] = { -0.02522, -0.03894766, -0.00182941, 0.003, -0.00182941 };
	static const double tz[5] = { 0.024687, 0.00949694, 0.1019482, 0.097, 0.1019482 };
	double q[4], t[3] = { left ? tx[c] : -tx[c], ty[c], tz[c] };
	q_rotx_deg(rx[c], q);
	quat_matrix34(q, t, m);
}

class Q2Touch : public ITrackedDeviceServerDriver {
public:
	bool left;
	uint32_t id = k_unTrackedDeviceIndexInvalid;
	PropertyContainerHandle_t container = 0;
	VRInputComponentHandle_t comp[C_COUNT];
	VRInputComponentHandle_t haptic = k_ulInvalidInputComponentHandle;
	VRInputComponentHandle_t poseComp[PC_COUNT];
	float lastVal[C_COUNT];
	float lastBattery = -1.0f;
	HmdMatrix34_t lastMat[PC_COUNT];
	bool matSet[PC_COUNT];
	DriverPose_t lastPose;
	volatile int poseLock = 0;
	bool activated = false;

	// Per-hand tracking state (only touched by pose_thread)
	bool havePose = false, seenTracked = false, systemWasDown = false, systemIgnored = false;
	int64_t lastSampleNs = 0, lastSampleWallNs = 0, lastValidWallNs = 0, lastPoseTsNs = 0;
	double lastPos[3] = {0, 0, 0}, lastQuat[4] = {1, 0, 0, 0};
	double movingUntil = 0, lastBtnLog = 0;
	uint32_t lastLoggedBtn = 0xffffffffu;

	explicit Q2Touch(bool isLeft) : left(isLeft)
	{
		for (int i = 0; i < C_COUNT; i++) { comp[i] = k_ulInvalidInputComponentHandle; lastVal[i] = -999.f; }
		for (int i = 0; i < PC_COUNT; i++) { poseComp[i] = k_ulInvalidInputComponentHandle; matSet[i] = false; }
		lastPose = {}; lastPose.qWorldFromDriverRotation.w = 1; lastPose.qDriverFromHeadRotation.w = 1; lastPose.qRotation.w = 1;
		lastPose.willDriftInYaw = false; lastPose.result = TrackingResult_Running_OutOfRange;
	}

	const char *Serial() const { return left ? "Q2TOUCH-LEFT" : "Q2TOUCH-RIGHT"; }

	EVRInitError Activate(uint32_t unObjectId) override
	{
		id = unObjectId;
		container = g_props->TrackedDeviceToPropertyContainer(id);
		setStr(container, Prop_SerialNumber_String, Serial());
		setStr(container, Prop_ManufacturerName_String, "Oculus");
		setStr(container, Prop_TrackingSystemName_String, "q2hmd");
		setStr(container, Prop_ModelNumber_String, left ? "Oculus Quest2 (Left Controller)" : "Oculus Quest2 (Right Controller)");
		// Pick SteamVR's Q2 Touch render model if installed, else Quest 1 Touch model (verified by existence check).
		const char *mname = left ? "oculus_quest2_controller_left" : "oculus_quest2_controller_right";
		if (!path_exists(left ? "/opt/steamvr/resources/rendermodels/oculus_quest2_controller_left" : "/opt/steamvr/resources/rendermodels/oculus_quest2_controller_right"))
			mname = left ? "oculus_quest_controller_left" : "oculus_quest_controller_right";
		const char *menv = getenv("Q2VR_TOUCH_MODEL");
		if (menv && *menv) setStr(container, Prop_RenderModelName_String, menv);
		else setStr(container, Prop_RenderModelName_String, mname);
		setStr(container, Prop_RegisteredDeviceType_String, left ? "q2hmd/Q2TOUCH-LEFT" : "q2hmd/Q2TOUCH-RIGHT");
		setStr(container, Prop_InputProfilePath_String, "{q2hmd}/input/q2_touch_profile.json");
		setStr(container, Prop_ControllerType_String, "oculus_touch");
		setVal<int32_t>(container, Prop_ControllerRoleHint_Int32, left ? TrackedControllerRole_LeftHand : TrackedControllerRole_RightHand, k_unInt32PropertyTag);
		setVal<bool>(container, Prop_DeviceProvidesBatteryStatus_Bool, true, k_unBoolPropertyTag);
		setVal<bool>(container, Prop_DeviceCanPowerOff_Bool, false, k_unBoolPropertyTag);
		setVal<bool>(container, Prop_WillDriftInYaw_Bool, false, k_unBoolPropertyTag);
		setVal<float>(container, Prop_DeviceBatteryPercentage_Float, 0.8f, k_unFloatPropertyTag);
		setVal<int32_t>(container, Prop_Axis0Type_Int32, k_eControllerAxis_Joystick, k_unInt32PropertyTag);
		setVal<int32_t>(container, Prop_Axis1Type_Int32, k_eControllerAxis_Trigger, k_unInt32PropertyTag);
		setVal<int32_t>(container, Prop_Axis2Type_Int32, k_eControllerAxis_Trigger, k_unInt32PropertyTag);
		setVal<uint64_t>(container, Prop_SupportedButtons_Uint64,
			ButtonMaskFromId(k_EButton_System) | ButtonMaskFromId(k_EButton_ApplicationMenu) |
			ButtonMaskFromId(k_EButton_Grip) | ButtonMaskFromId(k_EButton_A) |
			ButtonMaskFromId(k_EButton_SteamVR_Touchpad) | ButtonMaskFromId(k_EButton_SteamVR_Trigger), k_unUint64PropertyTag);

		// Exact 1:1 match with q2_touch_profile.json input_source:
		// system click (no touch), menu click (left only), x/y on left & a/b on right (click+touch),
		// trigger value+touch, grip value+touch, joystick x/y/click/touch, thumbrest touch, haptic, 5 pose components.
		g_input->CreateBooleanComponent(container, "/input/system/click", &comp[C_SYSTEM_CLICK]);
		if (left) g_input->CreateBooleanComponent(container, "/input/menu/click", &comp[C_MENU_CLICK]);
		const char *ab = left ? "x" : "a", *by = left ? "y" : "b";
		char path[64];
		snprintf(path, sizeof(path), "/input/%s/click", ab);
		g_input->CreateBooleanComponent(container, path, &comp[C_PRIMARY_CLICK]);
		snprintf(path, sizeof(path), "/input/%s/touch", ab);
		g_input->CreateBooleanComponent(container, path, &comp[C_PRIMARY_TOUCH]);
		snprintf(path, sizeof(path), "/input/%s/click", by);
		g_input->CreateBooleanComponent(container, path, &comp[C_SECONDARY_CLICK]);
		snprintf(path, sizeof(path), "/input/%s/touch", by);
		g_input->CreateBooleanComponent(container, path, &comp[C_SECONDARY_TOUCH]);
		g_input->CreateScalarComponent(container, "/input/trigger/value", &comp[C_TRIGGER_VALUE], VRScalarType_Absolute, VRScalarUnits_NormalizedOneSided);
		g_input->CreateBooleanComponent(container, "/input/trigger/touch", &comp[C_TRIGGER_TOUCH]);
		g_input->CreateScalarComponent(container, "/input/grip/value", &comp[C_GRIP_VALUE], VRScalarType_Absolute, VRScalarUnits_NormalizedOneSided);
		g_input->CreateBooleanComponent(container, "/input/grip/touch", &comp[C_GRIP_TOUCH]);
		g_input->CreateScalarComponent(container, "/input/joystick/x", &comp[C_STICK_X], VRScalarType_Absolute, VRScalarUnits_NormalizedTwoSided);
		g_input->CreateScalarComponent(container, "/input/joystick/y", &comp[C_STICK_Y], VRScalarType_Absolute, VRScalarUnits_NormalizedTwoSided);
		g_input->CreateBooleanComponent(container, "/input/joystick/click", &comp[C_STICK_CLICK]);
		g_input->CreateBooleanComponent(container, "/input/joystick/touch", &comp[C_STICK_TOUCH]);
		g_input->CreateBooleanComponent(container, "/input/thumbrest/touch", &comp[C_THUMBREST_TOUCH]);
		g_input->CreateHapticComponent(container, "/output/haptic", &haptic);

		static const char *const ppaths[PC_COUNT] = { "/pose/tip", "/pose/openxr_aim", "/pose/openxr_grip", "/pose/handgrip", "/pose/grip" };
		for (int i = 0; i < PC_COUNT; i++)
			g_input->CreatePoseComponent(container, ppaths[i], &poseComp[i]);
		for (int i = 0; i < PC_COUNT; i++) {
			HmdMatrix34_t m; model_pose_mat(i, left, m);
			if (poseComp[i] != k_ulInvalidInputComponentHandle) g_input->UpdatePoseComponent(poseComp[i], &m, 0);
			lastMat[i] = m; matSet[i] = true;
		}
		lastBattery = -1.0f;
		activated = true;
		Log("q2hmd: %s Touch controller activated (device %u, model %s)\n", left ? "left" : "right", id, mname);
		return VRInitError_None;
	}

	void Deactivate() override { activated = false; id = k_unTrackedDeviceIndexInvalid; }
	void EnterStandby() override {}
	void *GetComponent(const char *) override { return nullptr; }
	void DebugRequest(const char *, char *response, uint32_t size) override { if (size) response[0] = 0; }
	DriverPose_t GetPose() override
	{
		spin_lock((volatile int *)&poseLock);
		DriverPose_t p = lastPose;
		spin_unlock((volatile int *)&poseLock);
		return p;
	}

	void Set(int c, float v)
	{
		if (!activated || comp[c] == k_ulInvalidInputComponentHandle || lastVal[c] == v) return;
		lastVal[c] = v;
		if (c == C_TRIGGER_VALUE || c == C_GRIP_VALUE || c == C_STICK_X || c == C_STICK_Y)
			g_input->UpdateScalarComponent(comp[c], v, 0);
		else
			g_input->UpdateBooleanComponent(comp[c], v != 0.f, 0);
	}

	static int bit_of(const CtlKnobs &k, int idx, uint32_t b, int defbit)
	{
		int bit = k.btn_bits[idx] >= 0 ? k.btn_bits[idx] : defbit;
		return bit >= 0 ? (int)((b >> bit) & 1u) : 0;
	}

	void Update(const struct q2ossdk_shm *sh, int64_t now)
	{
		if (!activated || id == k_unTrackedDeviceIndexInvalid || !sh) return;
		const struct q2ossdk_controller &c = sh->controller[left ? 0 : 1];
		CtlKnobs k = knobs_get();
		double now_s = (double)now * 1e-9;

		bool pvalid = c.pose.valid != 0;
		float qx = c.pose.orientation[0], qy = c.pose.orientation[1], qz = c.pose.orientation[2], qw = c.pose.orientation[3];
		float qn2 = qx*qx + qy*qy + qz*qz + qw*qw;
		if (!(qn2 > 0.5f && qn2 < 2.0f)) pvalid = false;
		int64_t ts = c.pose.predicted_ns != 0 ? c.pose.predicted_ns : c.pose.sample_ns;
		bool stale_pred = (c.pose.sample_ns > 0 && ts - c.pose.sample_ns > 100000000LL);

		// A sample predicted >100 ms ahead is libossdk extrapolating a frozen source sample (Q1 Q1_META_STALE_MS):
		// do not adopt its pose/position or refresh pose liveness with it.  sample_ns still tracks raw sample flow.
		if (c.connected && pvalid) {
			if (!stale_pred) {
				lastValidWallNs = now;
				double q[4] = { qw, qx, qy, qz }; qnormalize(q);
				for (int i = 0; i < 4; i++) lastQuat[i] = q[i];
				for (int i = 0; i < 3; i++) {
					double v = c.pose.position[i];
					lastPos[i] = (v == v && v > -100.0 && v < 100.0) ? v : lastPos[i];
				}
				lastPoseTsNs = ts;
				havePose = true;
			}
			if (c.pose.sample_ns != lastSampleNs || !lastSampleWallNs) {
				lastSampleNs = c.pose.sample_ns;
				lastSampleWallNs = now;
			}
		}
		bool holding = c.connected && havePose && lastValidWallNs && (now - lastValidWallNs <= 300000000LL);
		bool sample_fresh = lastSampleWallNs && (now - lastSampleWallNs <= 100000000LL);

		// Q1: heading/position tracked in 6DoF; searching until first position-tracked pose, latch held over occlusion.
		bool pos_tracked_now = pvalid && !stale_pred && ((c.pose.status & Q2OSSDK_POS_TRACKED) != 0);
		if (pos_tracked_now) seenTracked = true;
		if (!c.connected || (now - lastValidWallNs > 1000000000LL && lastValidWallNs != 0) || !havePose) seenTracked = false;
		bool show_pose = holding && seenTracked;

		// Raw OSSDK button bits (Q1 meta_push_controller): A/X 8, touch 9; B/Y 10, touch 11; menu 2 (left) / 1 (right);
		// stick click 3, stick touch 12 (or touchpad ts_touch); trigger touch 6; thumbrest 16; grip touch = grip > 0.05.
		uint32_t b = c.connected ? c.buttons : 0;
		float trig = c.connected ? fclamp(c.trigger, 0.0f, 1.0f) : 0.0f;
		float grip = c.connected ? fclamp(c.grip, 0.0f, 1.0f) : 0.0f;
		float sx = c.connected ? fclamp(c.stick_x, -1.0f, 1.0f) : 0.0f;
		float sy = c.connected ? fclamp(c.stick_y, -1.0f, 1.0f) : 0.0f;
		int bAX = bit_of(k, 0, b, 8), tAX = bit_of(k, 1, b, 9), bBY = bit_of(k, 2, b, 10), tBY = bit_of(k, 3, b, 11);
		int bSysL = bit_of(k, 4, b, 2), bSysR = bit_of(k, 5, b, 1);
		int bStick = bit_of(k, 6, b, 3), tStickRaw = bit_of(k, 7, b, 12), tTrig = bit_of(k, 8, b, 6), tTh = bit_of(k, 9, b, 16);
		int tStick = (tStickRaw || (c.connected && c.touchpad_touch)) ? 1 : 0;
		int sysRaw = left ? bSysL : bSysR;

		// IgnoreSystemWhileMoving (Q1: >2.5 rad/s angular or >0.8 m/s linear -> ignore until released for 0.15 s).
		float w0 = c.pose.angular_velocity[0], w1 = c.pose.angular_velocity[1], w2 = c.pose.angular_velocity[2];
		float v0 = c.pose.linear_velocity[0], v1 = c.pose.linear_velocity[1], v2 = c.pose.linear_velocity[2];
		if (sample_fresh && (w0*w0 + w1*w1 + w2*w2 > 2.5*2.5 || v0*v0 + v1*v1 + v2*v2 > 0.8*0.8))
			movingUntil = now_s + 0.15;
		// Settings string is static; cache once per second instead of 2x per 2 ms loop (only called from pose_thread).
		static int64_t cfg_ns;
		static bool ignore_moving_cache = true;
		if (!cfg_ns || now - cfg_ns >= 1000000000LL) {
			cfg_ns = now;
			EVRSettingsError serr = VRSettingsError_None;
			bool im = g_settings ? g_settings->GetBool("driver_q2hmd", "ignoreSystemWhileMoving", &serr) : true;
			if (im && serr != VRSettingsError_None) im = true;
			ignore_moving_cache = im;
		}
		bool ignoreMoving = ignore_moving_cache;

		float system = sysRaw ? 1.f : 0.f;
		if (system > 0.f && !systemWasDown) systemIgnored = ignoreMoving && (now_s < movingUntil);
		systemWasDown = system > 0.f;
		if (system == 0.f) systemIgnored = false;
		else if (systemIgnored) system = 0.f;

		bool toGame = left && k.sys_to_game;
		Set(C_SYSTEM_CLICK, toGame ? 0.f : system);
		if (left) Set(C_MENU_CLICK, toGame ? system : 0.f);
		Set(C_PRIMARY_CLICK, bAX ? 1.f : 0.f);
		Set(C_PRIMARY_TOUCH, tAX ? 1.f : 0.f);
		Set(C_SECONDARY_CLICK, bBY ? 1.f : 0.f);
		Set(C_SECONDARY_TOUCH, tBY ? 1.f : 0.f);
		Set(C_TRIGGER_VALUE, trig);
		Set(C_TRIGGER_TOUCH, tTrig ? 1.f : 0.f);
		Set(C_GRIP_VALUE, grip);
		Set(C_GRIP_TOUCH, grip > 0.05f ? 1.f : 0.f);
		Set(C_STICK_X, sx);
		Set(C_STICK_Y, sy);
		Set(C_STICK_CLICK, bStick ? 1.f : 0.f);
		Set(C_STICK_TOUCH, tStick ? 1.f : 0.f);
		Set(C_THUMBREST_TOUCH, tTh ? 1.f : 0.f);
		if (c.battery >= 0.0f && c.battery <= 1.0f && container && c.battery != lastBattery) {
			lastBattery = c.battery;
			setVal<float>(container, Prop_DeviceBatteryPercentage_Float, c.battery, k_unFloatPropertyTag);
		}

		// Log raw button changes (capped rate) so live button tests reveal exact bit numbers on 2.10.
		if (b != lastLoggedBtn && now - lastBtnLog > 60000000LL) {
			Log("q2hmd: %s raw buttons 0x%05x (AX %d/%d BY %d/%d sys %d stk %d/%d tt %d tg %.2f gr %.2f sk %.2f,%.2f)\n",
			    left ? "L" : "R", b, bAX, tAX, bBY, tBY, sysRaw, bStick, tStick, tTrig, trig, grip, sx, sy);
			lastBtnLog = now; lastLoggedBtn = b;
		}

		// DriverPose: Q1's convention - qRotation = Meta controller quat; qDriverFromHead / translation = RotX(39.4) + offset.
		DriverPose_t p = {};
		p.qWorldFromDriverRotation.w = 1;
		p.qRotation.w = lastQuat[0]; p.qRotation.x = lastQuat[1]; p.qRotation.y = lastQuat[2]; p.qRotation.z = lastQuat[3];
		p.vecPosition[0] = lastPos[0]; p.vecPosition[1] = lastPos[1]; p.vecPosition[2] = lastPos[2];
		double dfhq[4]; q_rotx_deg(k.pitch_deg, dfhq);
		p.qDriverFromHeadRotation.w = dfhq[0]; p.qDriverFromHeadRotation.x = dfhq[1]; p.qDriverFromHeadRotation.y = dfhq[2]; p.qDriverFromHeadRotation.z = dfhq[3];
		p.vecDriverFromHeadTranslation[0] = (left ? -k.dx_cm : k.dx_cm) * 0.01;
		p.vecDriverFromHeadTranslation[1] = k.dy_cm * 0.01;
		p.vecDriverFromHeadTranslation[2] = k.dz_cm * 0.01;
		p.willDriftInYaw = false;
		p.deviceIsConnected = (c.connected != 0) || (lastValidWallNs && now - lastValidWallNs < 1000000000LL);

		if (k.vs > 0.0 && sample_fresh && show_pose) {
			double wt[3] = { w0, w1, w2 }, wl[3];
			qrot_conj(lastQuat, wt, wl); // controller angular velocity is in tracking space -> device local (Q1 camera.cpp note)
			for (int i = 0; i < 3; i++) {
				double a = wl[i];
				p.vecAngularVelocity[i] = (a == a && a > -100.0 && a < 100.0) ? a * k.vs : 0.0;
				double lv = c.pose.linear_velocity[i];
				p.vecVelocity[i] = (lv == lv && lv > -30.0 && lv < 30.0) ? lv * k.vs : 0.0;
			}
		}
		// Negative-only pose age of the orientation/position being published (0 while holding stale >0.1 s).
		static int pto = envi("Q2VR_POSEAGE", 1);
		p.poseTimeOffset = 0.0;
		if (pto && show_pose && lastPoseTsNs > 0) {
			double age = (double)(now - lastPoseTsNs) * 1e-9;
			if (age > 0.0 && age < 0.1) p.poseTimeOffset = -age;
		}
		if (show_pose) {
			p.poseIsValid = true; p.result = TrackingResult_Running_OK;
		} else {
			p.poseIsValid = false; p.result = TrackingResult_Running_OutOfRange;
		}
		{
			spin_lock(&poseLock);
			lastPose = p;
			spin_unlock(&poseLock);
		}
		g_host->TrackedDevicePoseUpdated(id, p, sizeof p);
		// HMD pose_thread also calls UpdatePoseComponent for model poses (constant offsets relative to raw pose)
	}
};

// ---- HMD (Q2 lens/display + q2ossdk head pose, fallback IMU only before first Meta pose) ------------
static Q2Touch *g_ctldev[2];
static int ipd_file(void)
{
	int v = read_int_file("/var/lib/q2/ipdmm", 0);
	return (v >= 50 && v <= 80) ? v : 0;
}
static int ipdpos_file(int def)
{
	int v = read_int_file("/var/lib/q2/ipdpos", def);
	return (v >= 1 && v <= 3) ? v : def;
}

class Q2Hmd : public ITrackedDeviceServerDriver {
public:
	uint32_t id = k_unTrackedDeviceIndexInvalid;
	PropertyContainerHandle_t cont = 0;
	int ipd_mm = 63, ipd_pos_now = 2;
	float hz_now = 0;
	Q2Display disp;

	void PollHz()
	{
		static volatile uint32_t *hd; static int tries;
		if (!cont || !envi("Q2VR_MEASUREDHZ", 0)) return;
		if (!hd) {
			if (tries++ % 5) return;
			int fd = open("/dev/shm/q2warp", 0); if (fd < 0) return;
			void *m = mmap(0, 4096, 1, 1, fd, 0); close(fd);
			if (m == (void *)-1) return;
			hd = (volatile uint32_t *)m;
		}
		uint32_t P = hd[10];
		if (P < 5000000 || P > 20000000) return;
		double nom = 1e9 / (double)envi("Q2VR_HZ", 72);
		int mult = (int)((nom + P / 2) / P); if (mult < 1) mult = 1;
		float hz = (float)(1e9 / ((double)P * mult));
		if (hz_now != 0 && (hz - hz_now < 0.5f && hz_now - hz < 0.5f)) return;
		if (hz < 30 || hz > 150) return;
		setVal<float>(cont, Prop_DisplayFrequency_Float, hz, k_unFloatPropertyTag);
		Log("q2hmd: display frequency %.3f Hz\n", hz);
		hz_now = hz;
	}
	void PollIpd()
	{
		if (!cont) return;
		shm_poll();
		struct q2ossdk_shm sh; bool have = shm_read_direct(&sh);
		int newPos = ipdpos_file(envi("Q2VR_IPDPOS", 2));
		if (newPos != ipd_pos_now) {
			ipd_pos_now = newPos;
			set_ipdpos(newPos);
			Log("q2hmd: IPD slider position now %d (lens FOV updated)\n", newPos);
		}
		int mm = ipd_file();
		float ipd;
		if (mm) ipd = mm / 1000.0f;
		else if (have && sh.ipd_has_value && sh.ipd > 0.05f && sh.ipd < 0.08f) ipd = sh.ipd;
		else ipd = ipd_pos_now == 1 ? 0.058f : ipd_pos_now == 3 ? 0.068f : 0.063f;
		int mm_now = (int)(ipd * 1000.0f + 0.5f);
		if (mm_now != ipd_mm) {
			ipd_mm = mm_now;
			setVal<float>(cont, Prop_UserIpdMeters_Float, ipd, k_unFloatPropertyTag);
			Log("q2hmd: eye separation now %d mm\n", mm_now);
		}
	}

	EVRInitError Activate(uint32_t unObjectId) override
	{
		id = unObjectId;
		PropertyContainerHandle_t c = g_props->TrackedDeviceToPropertyContainer(id);
		setStr(c, Prop_ModelNumber_String, "Quest 2 (SteamOS)");
		setStr(c, Prop_ManufacturerName_String, "q2port");
		setStr(c, Prop_TrackingSystemName_String, "q2hmd");
		setStr(c, Prop_RenderModelName_String, "generic_hmd");
		setVal<float>(c, Prop_DisplayFrequency_Float, (float)envi("Q2VR_HZ", 72), k_unFloatPropertyTag);
		cont = c; ipd_pos_now = IPDPOS;
		float ipd = IPDPOS == 1 ? 0.058f : IPDPOS == 3 ? 0.068f : 0.063f; int mm = ipd_file();
		if (mm) ipd = mm / 1000.0f;
		setVal<float>(c, Prop_UserIpdMeters_Float, ipd, k_unFloatPropertyTag); ipd_mm = (int)(ipd * 1000 + 0.5f);
		setVal<float>(c, Prop_UserHeadToEyeDepthMeters_Float, 0.0f, k_unFloatPropertyTag);
		setVal<float>(c, Prop_SecondsFromVsyncToPhotons_Float, envi("Q2VR_PHOTON_MS", 32) / 1000.0f, k_unFloatPropertyTag);
		{ int mr = envi("Q2VR_MESHRES", 0); if (mr > 0) setVal<int32_t>(c, Prop_DistortionMeshResolution_Int32, mr, k_unInt32PropertyTag); }
		setVal<bool>(c, Prop_IsOnDesktop_Bool, disp.IsDisplayOnDesktop(), k_unBoolPropertyTag);
		setVal<bool>(c, Prop_DisplayDebugMode_Bool, envi("Q2VR_DEBUGMODE", 0) != 0, k_unBoolPropertyTag);
		setVal<int32_t>(c, Prop_EdidVendorID_Int32, 0xD222, k_unInt32PropertyTag);
		setVal<int32_t>(c, Prop_EdidProductID_Int32, 0xAA01, k_unInt32PropertyTag);
		static q2thread th; pthread_create(&th, 0, pose_thread, this);
		Log("q2hmd: activated id %u, display %ux%u, on desktop %d, IPD %d mm\n", id, DW, DH, (int)disp.IsDisplayOnDesktop(), ipd_mm);
		return VRInitError_None;
	}
	void Deactivate() override { id = k_unTrackedDeviceIndexInvalid; }
	void EnterStandby() override {}
	void *GetComponent(const char *name) override
	{
		if (!strcmp(name, IVRDisplayComponent_Version)) return &disp;
		return nullptr;
	}
	void DebugRequest(const char *, char *buf, uint32_t n) override { if (n) buf[0] = 0; }

	static void *pose_thread(void *a)
	{
		Q2Hmd *h = (Q2Hmd *)a;
		const int64_t period_ns = 2000000LL; // 500 Hz absolute grid (no body-time drift)
		int64_t next = now_ns();
		while (h->id != k_unTrackedDeviceIndexInvalid) {
			shm_poll();
			struct q2ossdk_shm sh;
			bool have = shm_read_direct(&sh);
			DriverPose_t p = pose_compute(have ? &sh : nullptr);
			uint32_t hid = h->id;
			if (hid != k_unTrackedDeviceIndexInvalid)
				g_host->TrackedDevicePoseUpdated(hid, p, sizeof p);
			if (have) {
				int64_t n = now_ns();
				Q2Touch *l = __atomic_load_n(&g_ctldev[0], __ATOMIC_ACQUIRE);
				Q2Touch *r = __atomic_load_n(&g_ctldev[1], __ATOMIC_ACQUIRE);
				if (l) l->Update(&sh, n);
				if (r) r->Update(&sh, n);
			}
			next += period_ns;
			int64_t now = now_ns();
			if (next < now) next = now + period_ns; // overrun: re-phase cleanly, never burst catch-up
			int64_t rem = next - now;
			if (rem > 0) { q2ts ts = { (long)(rem / 1000000000LL), (long)(rem % 1000000000LL) }; nanosleep(&ts, 0); }
		}
		return 0;
	}

	// Compute from one coherent shm snapshot.  Public GetPose() and pose_thread share the same pure math;
	// static state below is serialized by hp_lock (previously GetPose raced pose_thread on last_hp and friends).
	static DriverPose_t pose_compute(const struct q2ossdk_shm *sh)
	{
		static volatile int hp_lock;
		DriverPose_t out;
		spin_lock(&hp_lock);
		out = pose_compute_locked(sh);
		spin_unlock(&hp_lock);
		return out;
	}

	static DriverPose_t pose_compute_locked(const struct q2ossdk_shm *sh)
	{
		static int64_t prev_sample_ns, last_adv_wall_ns;
		static bool meta_ever_ok, said_meta, said_imu;
		static DriverPose_t last_hp;
		static bool have_last_hp;
		static int pto = envi("Q2VR_POSEAGE", 1);
		static int neck = envi("Q2VR_NECK", 1);
		DriverPose_t p = last_hp;
		p.qWorldFromDriverRotation.w = 1; p.qDriverFromHeadRotation.w = 1;
		if (!have_last_hp) { p.qRotation.w = 1; p.qRotation.x = p.qRotation.y = p.qRotation.z = 0; p.vecPosition[0] = p.vecPosition[2] = 0; p.vecPosition[1] = 1.6; }
		p.vecVelocity[0] = p.vecVelocity[1] = p.vecVelocity[2] = 0;
		p.vecAngularVelocity[0] = p.vecAngularVelocity[1] = p.vecAngularVelocity[2] = 0;
		p.poseTimeOffset = 0;
		p.willDriftInYaw = false; p.deviceIsConnected = true;
		p.poseIsValid = false; p.result = TrackingResult_Running_OutOfRange;

		bool have = sh != nullptr;
		int64_t now = now_ns();
		if (have && sh->head.valid) {
			const struct q2ossdk_pose &h = sh->head;
			double qw = h.orientation[3], qx = h.orientation[0], qy = h.orientation[1], qz = h.orientation[2];
			double qn = qw*qw + qx*qx + qy*qy + qz*qz;
			double sh_age = (double)(now - sh->update_ns) * 1e-9;
			int64_t ts = h.predicted_ns != 0 ? h.predicted_ns : h.sample_ns;
			bool stale_pred = (h.sample_ns > 0 && ts - h.sample_ns > 100000000LL);
			// stale_pred: libossdk extrapolated a frozen (>100 ms old) sample to now - drop it like Q1_META_STALE_MS
			// instead of letting the view spin round and round on the last velocity.
			if (qn > 0.5 && qn < 2.0 && !stale_pred && sh_age > -0.1 && sh_age < 0.3) {
				if (h.sample_ns > 0 && (h.sample_ns != prev_sample_ns || !last_adv_wall_ns)) {
					prev_sample_ns = h.sample_ns;
					last_adv_wall_ns = now;
				}
				meta_ever_ok = true;
				double q[4] = { qw, qx, qy, qz }; qnormalize(q);
				bool held = false; double hq[4];
				{
					double o[8] = { q[0], q[1], q[2], q[3], (double)ts * 1e-9,
					                (double)h.angular_velocity[0], (double)h.angular_velocity[1], (double)h.angular_velocity[2] };
					held = tw_held(o, hq);
					if (held) { q[0] = hq[0]; q[1] = hq[1]; q[2] = hq[2]; q[3] = hq[3]; }
				}
				p.qRotation.w = q[0]; p.qRotation.x = q[1]; p.qRotation.y = q[2]; p.qRotation.z = q[3];
				for (int i = 0; i < 3; i++) {
					double v = h.position[i];
					p.vecPosition[i] = (v == v && v > -100.0 && v < 100.0) ? v : (i == 1 ? 1.6 : 0.0);
				}
				// Negative-only age (driver_q2hmd.cpp desk-357 / Q1): pose is for ts, which is age seconds before now.
				// held timewarp poses were already predicted to tns+photon, so their time offset stays 0.
				if (pto && !held) {
					double age = (double)(now - ts) * 1e-9;
					if (age > 0.0 && age < 0.1) p.poseTimeOffset = -age;
				}
				// Freshness by sample_ns advancing: zero velocities >100 ms without a new sample, hold pose ~300 ms, then OutOfRange.
				bool vel_fresh = last_adv_wall_ns && (now - last_adv_wall_ns < 100000000LL);
				bool alive = last_adv_wall_ns && (now - last_adv_wall_ns < 300000000LL);
				if (vel_fresh && !held) {
					double ps = g_pred_pct / 100.0;
					double wl[3] = { (double)h.angular_velocity[0], (double)h.angular_velocity[1], (double)h.angular_velocity[2] };
					double ww[3];
					const double *ws = wl;   // default: head-local rate directly, in qRotation's frame
					if (!g_hmdvel_local) { qrot(q, wl, ww); ws = ww; }   // A/B legacy: world rotation
					for (int i = 0; i < 3; i++) {
						double w = ws[i];
						p.vecAngularVelocity[i] = (w == w && w > -100.0 && w < 100.0) ? w * ps : 0.0;
						double lv = h.linear_velocity[i];
						p.vecVelocity[i] = (lv == lv && lv > -20.0 && lv < 20.0) ? lv : 0.0;
					}
				}
				p.willDriftInYaw = false;
				if (alive) { p.poseIsValid = true; p.result = TrackingResult_Running_OK; }
				if (!said_meta) { said_meta = true; Log("q2hmd: 6DoF head pose from libossdk q2ossdk (status 0x%x, ts age %.1f ms)\n", h.status, (double)(now - ts) * 1e-6); }
				last_hp = p; have_last_hp = true;
				return p;
			}
		}
		// Only before Meta's 6DoF pose has EVER been seen: use /dev/shm/q2pose (3DoF IMU) so first light works early.
		// Once Meta's tracker has produced 6DoF we NEVER bounce back to a 3DoF pose (avoids sudden view jump on hiccup).
		if (!meta_ever_ok) {
			double o[8];
			if (read_pose(o)) {
				double w = o[0], x = o[1], y = o[2], z = o[3];
				double hq[4]; bool held = tw_held(o, hq);
				if (held) { w = hq[0]; x = hq[1]; y = hq[2]; z = hq[3]; }
				p.qRotation.w = w; p.qRotation.x = x; p.qRotation.y = y; p.qRotation.z = z;
				q2ts n; clock_gettime(1, &n);
				double age = (n.tv_sec + n.tv_nsec * 1e-9) - o[4];
				if (pto && age > 0 && age < 0.1) p.poseTimeOffset = -age;
				double ps = g_pred_pct / 100.0;
				double vl[3] = { held ? 0 : o[5] * ps, held ? 0 : o[6] * ps, held ? 0 : o[7] * ps };
				if (g_hmdvel_local) {
					// q2headtrack / metapose write o[5..7] in the head's own frame (qRotation's frame).
					for (int i = 0; i < 3; i++) p.vecAngularVelocity[i] = vl[i];
				} else {
					double q4[4] = { w, x, y, z }, vw[3]; qrot(q4, vl, vw);
					for (int i = 0; i < 3; i++) p.vecAngularVelocity[i] = vw[i];
				}
				if (neck) {
					const double nk[3] = { 0, 0.075, -0.0805 };
					double ux = 2 * (y * nk[2] - z * nk[1]), uy = 2 * (z * nk[0] - x * nk[2]), uz = 2 * (x * nk[1] - y * nk[0]);
					p.vecPosition[0] += ux * w + (y * uz - z * uy);
					p.vecPosition[1] += uy * w + (z * ux - x * uz);
					p.vecPosition[2] += uz * w + (x * uy - y * ux);
				}
				p.willDriftInYaw = true;
				p.poseIsValid = true; p.result = TrackingResult_Running_OK;
				if (!said_imu) { said_imu = true; Log("q2hmd: fallback IMU pose (/dev/shm/q2pose) active until libossdk 6DoF arrives\n"); }
				last_hp = p; have_last_hp = true;
			}
		}
		return p;
	}

	DriverPose_t GetPose() override
	{
		// Read the live daemon seqlock directly so vrserver callers never get pose_thread's last cached copy;
		// only if the daemon is caught mid-write use the last complete snapshot.
		struct q2ossdk_shm sh;
		bool have = shm_read_or_last_good(&sh);
		if (!have || !g_map) { shm_poll(); have = shm_read_or_last_good(&sh); }
		return pose_compute(have ? &sh : nullptr);
	}

};

// ---- Select our vrcompositor dashboard bindings for oculus_touch (Q1 SelectDashboardBindings) -------
static void set_dash_key(const char *section, const char *key, const char *url, const char *only_theirs_substr)
{
	if (!g_settings || !section || !key || !key[0]) return;
	char cur[1024]; cur[0] = 0;
	EVRSettingsError err = VRSettingsError_None;
	g_settings->GetString(section, key, cur, sizeof(cur), &err);
	// Replace unset or Steam's own oculus-driver bindings; leave a user's custom non-Steam choice unless it points at ours.
	if (err == VRSettingsError_None && cur[0]) {
		bool ours = strstr(cur, "q2_touch_vrcompositor_bindings.json") != nullptr;
		bool steam_theirs = strstr(cur, "/drivers/oculus/") != nullptr;
		if (!ours && !steam_theirs && (!only_theirs_substr || !strstr(cur, only_theirs_substr))) {
			if (strcmp(cur, url) != 0) Log("q2hmd: leaving custom binding %s=%s untouched\n", key, cur);
			return;
		}
	}
	g_settings->SetString(section, key, url, &err);
	Log("q2hmd: dashboard bindings %s.%s -> %s (err %d)\n", section, key, url, (int)err);
}

static void select_dashboard_bindings(void)
{
	char root[512];
	const char *envroot = getenv("Q2VR_DRIVER_ROOT");
	root[0] = 0;
	if (envroot && *envroot) {
		snprintf(root, sizeof(root), "%s", envroot);
	} else {
		struct dl_info_q di;
		memset(&di, 0, sizeof(di));
		if (dladdr((const void *)&select_dashboard_bindings, &di) && di.dli_fname && di.dli_fname[0]) {
			snprintf(root, sizeof(root), "%s", di.dli_fname);
			for (int up = 0; up < 3; up++) {
				int n = (int)strlen(root), slash = -1;
				for (int i = 0; i < n; i++) if (root[i] == '/') slash = i;
				if (slash < 0) { root[0] = 0; break; }
				root[slash] = 0;
			}
		}
	}
	if (!root[0] || !path_exists(root)) snprintf(root, sizeof(root), "/var/lib/q2/vr/q2hmd");
	char url[640];
	snprintf(url, sizeof(url), "file://%s/resources/input/q2_touch_vrcompositor_bindings.json", root);
	// Do not call SelectDashboardBindings() if settings interface unavailable; keys also pre-seeded in steamvr.vrsettings.
	set_dash_key("openvr.component.vrcompositor", "oculus_touch_250820_CurrentURL_steamvrinput", url, "/drivers/oculus/");
	set_dash_key("openvr.component.vrcompositor", "oculus_touch_CurrentURL_steamvrinput", url, "/drivers/oculus/");
	// Optional extra <section> <key> pairs discovered by launcher scanning 2.15.6 binaries for CurrentURL formats.
	int fd = open("/run/q1q2/binding_keys.txt", 0);
	if (fd >= 0) {
		char buf[2048]; long n = read(fd, buf, sizeof(buf) - 1); close(fd);
		if (n > 0) {
			buf[n] = 0;
			char line[256], sec[128], key[128];
			int i = 0;
			while (buf[i]) {
				int li = 0;
				while (buf[i] && buf[i] != '\n' && li < (int)sizeof(line) - 1) line[li++] = buf[i++];
				if (buf[i] == '\n') i++;
				line[li] = 0;
				int j = 0, si = 0, ki = 0;
				while (line[j] == ' ' || line[j] == '\t') j++;
				while (line[j] && line[j] != ' ' && line[j] != '\t' && si < (int)sizeof(sec) - 1) sec[si++] = line[j++];
				sec[si] = 0;
				while (line[j] == ' ' || line[j] == '\t') j++;
				while (line[j] && line[j] != ' ' && line[j] != '\t' && line[j] != '\r' && ki < (int)sizeof(key) - 1) key[ki++] = line[j++];
				key[ki] = 0;
				if (sec[0] && key[0] && strstr(key, "CurrentURL") && strstr(key, "oculus_touch"))
					set_dash_key(sec, key, url, "/drivers/oculus/");
			}
		}
	}
}

// ---- Haptic events from vrserver / dashboard / games -> libossdk Haptics via shm ----------------------
static void handle_haptic(const VREvent_t &ev)
{
	const VREvent_HapticVibration_t &hv = ev.data.hapticVibration;
	for (int s = 0; s < 2; s++) {
		Q2Touch *d = __atomic_load_n(&g_ctldev[s], __ATOMIC_ACQUIRE);
		if (!d || !d->activated || d->id == k_unTrackedDeviceIndexInvalid) continue;
		if (hv.containerHandle != (uint64_t)d->container &&
		    !(hv.componentHandle && hv.componentHandle == (uint64_t)d->haptic)) continue;
		float a = fclamp(hv.fAmplitude, 0.0f, 1.0f);
		double dur_ms = hv.fDurationSeconds * 1000.0;
		if (a <= 0.0f || dur_ms <= 0.0) {
			shm_write_haptic(s, 0.0f, 0);
			return;
		}
		if (dur_ms < 20.0) dur_ms = 20.0;   // short UI click events still produce an audible/felt tick
		if (dur_ms > 2000.0) dur_ms = 2000.0;
		int64_t until = now_ns() + (int64_t)(dur_ms * 1e6);
		shm_write_haptic(s, a, until);
		return;
	}
}

// ---- Provider ----------------------------------------------------------------------------------------
class Q2Provider : public IServerTrackedDeviceProvider {
public:
	Q2Hmd *hmd;
	int frames;
	bool ctl_added;

	EVRInitError Init(IVRDriverContext *ctx) override
	{
		EVRInitError e = VRInitError_None;
		g_log = (IVRDriverLog *)ctx->GetGenericInterface(IVRDriverLog_Version, &e);
		g_host = (IVRServerDriverHost *)ctx->GetGenericInterface(IVRServerDriverHost_Version, &e);
		g_props = (IVRProperties *)ctx->GetGenericInterface(IVRProperties_Version, &e);
		g_input = (IVRDriverInput *)ctx->GetGenericInterface(IVRDriverInput_Version, &e);
		g_settings = (IVRSettings *)ctx->GetGenericInterface(IVRSettings_Version, &e);
		hmd = nullptr; frames = 0; ctl_added = false;
		g_ctldev[0] = g_ctldev[1] = nullptr;
		knobs_init_once();
		pred_poll();
		if (!g_host || !g_props || !g_input) {
			Log("q2hmd: missing required interfaces (host %p props %p input %p)\n", (void *)g_host, (void *)g_props, (void *)g_input);
			return VRInitError_Init_InterfaceNotFound;
		}
		TMAX = envi("Q2VR_TMAX", 240) / 100.0f; TPROJ = envi("Q2VR_TPROJ", 130) / 100.0f; DCTR = (float)envi("Q2VR_DCTR", 0);
		OLDLENS = envi("Q2VR_OLDLENS", 0);
		DW = (uint32_t)envi("Q2VR_DISPLAY_W", 1920); DH = (uint32_t)envi("Q2VR_DISPLAY_H", 3664);
		g_lens_adj_m = 0;
		{
			const char *v = getenv("Q2VR_LENSADJ"); int sg = 1, n = 0;
			if (v && *v == '-') { sg = -1; v++; }
			while (v && *v >= '0' && *v <= '9') n = n * 10 + (*v++ - '0');
			g_lens_adj_m = (float)(sg * n) * 0.0001f;
		}
		int ip0 = ipdpos_file(envi("Q2VR_IPDPOS", 2));
		set_ipdpos(ip0);
		Log("q2hmd: Q1-Touch model on Q2: lens IPD pos %d (FOV tan in %.3f out %.3f up %.3f down %.3f, lens %.2f mm in), driver root %s\n",
		    IPDPOS, T_IN, T_OUT, T_UP, T_DN, LENS_IN * 1000, envroot_str());
		hmd = new Q2Hmd();
		bool ok = g_host->TrackedDeviceAdded("Q2HMD-0001", TrackedDeviceClass_HMD, hmd);
		Log("q2hmd: HMD TrackedDeviceAdded -> %d (settings iface %p)\n", (int)ok, (void *)g_settings);
		select_dashboard_bindings();
		// Controllers are added in RunFrame only after Steam's input manifest setup (desk-116..120 1 s SetActionManifestPath race).
		return VRInitError_None;
	}
	static const char *envroot_str(void) { const char *r = getenv("Q2VR_DRIVER_ROOT"); return r ? r : "(dladdr)"; }
	void Cleanup() override { Log("q2hmd: Cleanup\n"); }
	const char *const *GetInterfaceVersions() override { return k_InterfaceVersions; }
	void RunFrame() override
	{
		VREvent_t ev;
		while (g_host->PollNextEvent(&ev, sizeof ev)) {
			if (ev.eventType == VREvent_Input_HapticVibration) handle_haptic(ev);
		}
		frames++;
		if (frames == 5) select_dashboard_bindings();
		if (frames % 30 == 0) {
			if (hmd) { hmd->PollIpd(); hmd->PollHz(); }
			pred_poll();
			knobs_poll();
			shm_poll();
		}
		bool go = false;
		if (!ctl_added && frames % 10 == 0) {
			if (path_exists("/dev/shm/q2ctl-go")) go = true;
			else if (frames > 1440) go = true;   // fallback ~20 s at 72 Hz
		}
		if (!ctl_added && go && envi("Q2VR_CTL", 1)) {
			ctl_added = true;
			Q2Touch *l = new Q2Touch(true);
			Q2Touch *r = new Q2Touch(false);
			bool okL = g_host->TrackedDeviceAdded("Q2TOUCH-LEFT", TrackedDeviceClass_Controller, l);
			bool okR = g_host->TrackedDeviceAdded("Q2TOUCH-RIGHT", TrackedDeviceClass_Controller, r);
			Log("q2hmd: Touch controllers added after input manifest ready: L -> %d, R -> %d\n", (int)okL, (int)okR);
			__atomic_store_n(&g_ctldev[0], l, __ATOMIC_RELEASE);
			__atomic_store_n(&g_ctldev[1], r, __ATOMIC_RELEASE);
		}
	}
	bool ShouldBlockStandbyMode() override { return false; }
	void EnterStandby() override {}
	void LeaveStandby() override {}
};

static Q2Provider g_provider; // zero-initialized in .bss (no static constructors / __cxa_atexit)

extern "C" __attribute__((visibility("default"))) void *HmdDriverFactory(const char *iface, int *rc)
{
	if (!strcmp(iface, IServerTrackedDeviceProvider_Version)) return &g_provider;
	if (rc) *rc = VRInitError_Init_InterfaceNotFound;
	return nullptr;
}
