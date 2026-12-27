#!/usr/bin/env python3
"""PC check of the head pose path: python tools/test_headpose.py [metapose.c driver_q2hmd.cpp]
Compiles q2metapose and the SteamVR driver for this computer (clang) with simulated system calls and time, moves a tilted
head, and compares what comes out with the motion that went in.  SteamVR turning the pose by the angular velocity in the
device's own axes is taken from the Quest 1 measurement (driver_q2hmd.cpp, g_vel_local), not tested here."""
import os, re, shutil, subprocess, sys, tempfile
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MP, DRV = (sys.argv[1:] + [None, None])[:2] if len(sys.argv) > 2 else ('image/src/island/metapose.c', 'image/src/hmd/driver_q2hmd.cpp')
clang = shutil.which('clang++') or sys.exit('needs clang++')

COMMON = r'''
extern "C" int printf(const char *, ...); extern "C" double sin(double); extern "C" double cos(double); extern "C" double acos(double);
static double vt = 100;                                          // simulated CLOCK_MONOTONIC
static const double TILT = 0.6, AMP = 0.5, OM = 9;               // head 34 deg down, shaken left-right, up to 260 deg/s
static void truth(double t, double q[4], double wl[3], double ww[3]) {   // w x y z; angular velocity in head / world axes
	double a = AMP * sin(OM * t), r = AMP * OM * cos(OM * t), cy = cos(a / 2), sy = sin(a / 2), cx = cos(TILT / 2), sx = sin(TILT / 2);
	q[0] = cy * cx; q[1] = cy * sx; q[2] = sy * cx; q[3] = -sy * sx;
	ww[0] = 0; ww[1] = r; ww[2] = 0; wl[0] = 0; wl[1] = r * cos(TILT); wl[2] = -r * sin(TILT);
}
static double errdeg(const double a[4], const double b[4]) {
	double d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]; if (d < 0) d = -d; if (d > 1) d = 1; return 2 * acos(d) * 57.29578; }
'''
HMP = r'''
extern "C" int strcmp(const char *, const char *);
typedef unsigned char u8;
static u8 shmem[4096], state[2][0xa0]; static long long LEN = 0x2000; static int fifo, slot, loops, mapsread; static double freeze_t = 1e9;
static void putf(u8 *p, double v) { float f = (float)v; for (int i = 0; i < 4; i++) p[i] = ((u8 *)&f)[i]; }
static void fill(u8 *r, double t) {
	double q[4], wl[3], ww[3]; truth(t, q, wl, ww); for (int i = 0; i < 0xa0; i++) r[i] = 0;
	r[0] = 1; for (int k = 0; k < 2; k++) { u8 *p = r + (k ? 0x80 : 0x10); putf(p, q[1]); putf(p + 4, q[2]); putf(p + 8, q[3]); putf(p + 12, q[0]); }
	for (int i = 0; i < 3; i++) putf(r + 0x2c + 4 * i, ww[i]);
	long long ns = (long long)(t * 1e9); for (int i = 0; i < 8; i++) r[0x60 + i] = ((u8 *)&ns)[i]; }
static double stamp(double t) { if (t > freeze_t) t = freeze_t; return (long long)(t * 500) / 500.0; }   // a new state every 2 ms
static long long fsys(long long n, long long a, long long b, long long c, long long d) {
	switch (n) {
	case 113: { long long *t = (long long *)b; t[0] = (long long)vt; t[1] = (long long)((vt - t[0]) * 1e9); return 0; }
	case 101: vt += ((long long *)a)[1] * 1e-9 + 7e-5; return 0;
	case 56: { const char *p = (const char *)b; int l = 0; while (p[l]) l++;
		if (!strcmp(p, "/dev/shm/q2pose")) return 3; if (l > 5 && !strcmp(p + l - 5, "/maps")) { mapsread = 0; return 4; } if (l > 4 && !strcmp(p + l - 4, "/mem")) return 5; return -2; }
	case 63: { static const char m[] = "10000-12000 rw-s 00000000 00:01 7 /dev/ashmem/TrackingServiceHeadTracker (deleted)\n"; if (a != 4 || mapsread) return 0; mapsread = 1; for (int i = 0; m[i]; i++) ((char *)b)[i] = m[i]; return sizeof m - 1; }
	case 67: { u8 *o = (u8 *)b; long long at = d - 0x10000; double t = stamp(vt);
		vt += c > 0x100 ? 4e-6 : 2e-7; static int calls; calls++;
		u8 r[0xa0]; fill(r, t);                                     // one state, rewritten in place; now and then read half old, half new
		if (calls % 7 == 0) { u8 old[0xa0]; fill(old, t - 0.002); int cut = calls % 14 ? 0x60 : 0x2c; for (int i = 0; i < cut; i++) r[i] = old[i]; }
		else if (calls % 14 == 1) vt += 0.002;                       // the state changes between the two reads
		for (long long i = 0; i < c; i++) { long long k = at + i - 0x40; o[i] = k >= 0 && k < 0xa0 ? r[k] : 0; } return c; }
	case 222: return (long long)shmem;
	case 119: fifo = (int)b == 1 ? *(int *)c : 0; return 0;
	case 129: return loops++ > 6000 ? -3 : 0; }
	return 0; }
'''
HMPMAIN = r'''
static double emax, esum; static long long en; static int frozenbad;
static void check() {
	double *D = (double *)(shmem + 8); if (*(unsigned *)(shmem + 96) != 0x4154454d) return;
	if (vt > freeze_t + 0.15) { if (D[5] != 0 || D[6] != 0 || D[7] != 0) frozenbad++; return; }
	if (vt > freeze_t) return;
	double q[4], wl[3], ww[3]; truth(D[4], q, wl, ww); double e = errdeg(D, q); esum += e; en++; if (e > emax) emax = e; }
int main() { freeze_t = 105; char *av[] = { (char *)"q2metapose", (char *)"1", 0 }; q2main(2, av);
	printf("%.4f %.4f %d %d %lld\n", emax, esum / en, frozenbad, fifo, en); }
'''
HDRV = r'''
#include <stddef.h>
extern "C" int strcmp(const char *, const char *);
static unsigned char shmem[4096]; static void *(*thr)(void *); static void *thra; static int fifo;
extern "C" { int t_open(const char *p, int, ...) { return strcmp(p, "/dev/shm/q2pose") ? -1 : 3; } int t_close(int) { return 0; } long long t_read(int, void *, unsigned long long) { return -1; }
void *t_mmap(void *, size_t, int, int, int, long long) { return shmem; } int t_ftruncate(int, long long) { return 0; }
int t_sched(int, int, const struct q2sched *p) { fifo = *(const int *)p; return 0; } }
'''
HDRVMAIN = r'''
extern "C" { int t_nanosleep(const q2ts *t, q2ts *) { vt += t->tv_sec + t->tv_nsec * 1e-9 + 2e-5; return 0; }
int t_clock(int, q2ts *t) { t->tv_sec = (long long)vt; t->tv_nsec = (long long)((vt - t->tv_sec) * 1e9); return 0; }
int t_pthread(q2thread *, const void *, void *(*f)(void *), void *a) { thr = f; thra = a; return 0; } }
static void put(double t) { double q[4], wl[3], ww[3], *D = (double *)(shmem + 8); truth(t, q, wl, ww); for (int i = 0; i < 4; i++) D[i] = q[i]; D[4] = t; for (int i = 0; i < 3; i++) D[5 + i] = wl[i];
	*(unsigned *)(shmem + 96) = 0x4154454d; *(double *)(shmem + 104) = t; *(unsigned *)shmem += 2; }
static Q2Hmd hm; static double t0, tl; static int n; static double emax, esum, still;
struct Host : IVRServerDriverHost {
	bool TrackedDeviceAdded(const char *, ETrackedDeviceClass, ITrackedDeviceServerDriver *) override { return true; }
	void TrackedDevicePoseUpdated(uint32_t, const DriverPose_t &p, uint32_t) override {
		if (!n++) t0 = vt; tl = vt; vt += 3e-4;                    // the work of one round
		const double T = 0.032; double q[4], wl[3], ww[3]; double tp = vt - 3e-4 + T; truth(tp, q, wl, ww);
		double dt = T - p.poseTimeOffset, a[3], c, s, m = 0; for (int i = 0; i < 3; i++) { a[i] = p.vecAngularVelocity[i] * dt; m += a[i] * a[i]; } m = __builtin_sqrt(m); c = cos(m / 2); s = m > 1e-9 ? sin(m / 2) / m : 0.5;
		double r[4] = { c, a[0] * s, a[1] * s, a[2] * s }, h[4] = { p.qRotation.w, p.qRotation.x, p.qRotation.y, p.qRotation.z }, o[4]; qmul(h, r, o);
		double e = errdeg(o, q); esum += e; if (e > emax) emax = e; still += errdeg(h, q);
		put(vt - 0.0005); if (n >= 2000) hm.id = k_unTrackedDeviceIndexInvalid; }
	void VsyncEvent(double) override {} void VendorSpecificEvent(uint32_t, EVREventType, const VREvent_Data_t &, double) override {}
	bool IsExiting() override { return false; } bool PollNextEvent(VREvent_t *, uint32_t) override { return false; }
	void GetRawTrackedDevicePoses(float, TrackedDevicePose_t *, uint32_t) override {} void RequestRestart(const char *, const char *, const char *, const char *) override {}
	uint32_t GetFrameTimings(Compositor_FrameTiming *, uint32_t) override { return 0; }
	void SetDisplayEyeToHead(uint32_t, const HmdMatrix34_t &, const HmdMatrix34_t &) override {} void SetDisplayProjectionRaw(uint32_t, const HmdRect2_t &, const HmdRect2_t &) override {}
	void SetRecommendedRenderTargetSize(uint32_t, uint32_t, uint32_t) override {} };
static Host host;
int main() { g_host = &host; hm.id = 0; g_pred_pct = 100; put(vt); Q2Hmd::pose_thread(&hm);
	printf("%.4f %.4f %.4f %.3f %d\n", emax, esum / n, still / n, (tl - t0) / (n - 1) * 1000, fifo); }
'''
def build(d, name, text):
    src, exe = os.path.join(d, name + '.cpp'), os.path.join(d, name + ('.exe' if os.name == 'nt' else ''))
    open(src, 'w', encoding='utf-8').write(text)
    subprocess.run([clang, '-O1', '-w', '-std=c++17', '-D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH', '-fpermissive', '-Iimage/src/hmd', src, '-o', exe] +
                   ([] if os.name == 'nt' else ['-lm']) + (['-llegacy_stdio_definitions'] if os.name == 'nt' else []), check=True)
    return [float(x) for x in subprocess.run([exe], check=True, capture_output=True, text=True, timeout=60).stdout.split()]
def longs(s): return re.sub(r'\blong\b(?! long)(?<!long long)', 'long long', s)      # Linux's 64-bit long on Windows too
mp = open(MP, encoding='utf-8').read()
mp = re.sub(r'static long sc\(.*?\n', 'static long sc(long n, long a, long b, long c, long d, long e, long f) { if (n == 101) check(); return fsys(n, a, b, c, d); }\n', mp, count=1)
mp = re.sub(r'__attribute__\(\(naked.*?\n', '\n', mp).replace('typedef unsigned long size_t;', '')
drv = open(DRV, encoding='utf-8').read()
drv = re.sub(r'void \*operator new.*?\n(void operator delete.*?\n)+', '', drv).replace('extern "C" void __cxa_pure_virtual() {}', '').replace('static void *pose_thread', 'public: static void *pose_thread')
names = {'open': 't_open', 'close': 't_close', 'read': 't_read', 'mmap': 't_mmap', 'ftruncate': 't_ftruncate', 'nanosleep': 't_nanosleep', 'clock_gettime': 't_clock', 'pthread_create': 't_pthread', 'sched_setscheduler': 't_sched'}
for a, b in names.items(): drv = re.sub(r'\b%s\(' % a, b + '(', drv)
with tempfile.TemporaryDirectory() as d:
    m = build(d, 'mp', '#include <stddef.h>\n' + COMMON + HMP + 'static void check();\n' + longs(mp) + HMPMAIN)
    v = build(d, 'drv', HDRV + longs(drv) + COMMON + HDRVMAIN)
print('q2metapose: error at its own time stamp max %.3f avg %.3f deg; rates still sent after a freeze: %d; priority %d; %d poses' % tuple(m))
print('driver: 32 ms ahead max %.3f avg %.3f deg (no prediction: avg %.3f); one pose every %.3f ms; priority %d' % tuple(v))
if len(sys.argv) < 3:
    assert m[0] < 0.1 and m[2] == 0 and m[3] == 55, m
    assert v[1] < 0.6 * v[2] and abs(v[3] - 2) < 0.01 and v[4] == 50, v
    print('ok')
