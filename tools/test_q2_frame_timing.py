#!/usr/bin/env python3
"""PC check of the driver's pose-thread frame pacing: python tools/test_q2_frame_timing.py [driver_q2hmd.cpp]
Compiles driver_q2hmd.cpp for this computer with simulated CLOCK_MONOTONIC, sleep and host, and checks the 500 Hz
pose grid: steady work gives 2 ms intervals, and work that overruns 2 ms (system load, controller update, a lock
wait) must cost only the overrun itself.  A late tick used to re-phase the grid and sleep a full period again,
halving the pose rate under sustained load; it now re-phases to now so an isolated overdue pose goes out as soon
as its work is done, and under sustained overruns (including work of exactly 2 ms) each late tick does a short
bounded blocking nanosleep so the real-time priority 50 loop cannot starve the rest of the system.  Recovery
returns to the 2 ms grid without catch-up bursts."""
import os, re, shutil, subprocess, sys, tempfile
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DRV = sys.argv[1] if len(sys.argv) > 1 else 'image/src/hmd/driver_q2hmd.cpp'
clang = shutil.which('clang++') or shutil.which('g++') or sys.exit('needs clang++ or g++')

HDRV = r'''
#include <stddef.h>
extern "C" int strcmp(const char *, const char *);
static unsigned char shmem[4096]; static int fifo;
extern "C" {
int t_open(const char *p, int, ...) { return strcmp(p, "/dev/shm/q2pose") ? -1 : 3; }
int t_close(int) { return 0; }
long long t_read(int, void *, unsigned long long) { return -1; }
void *t_mmap(void *, size_t, int, int, int, long long) { return shmem; }
int t_ftruncate(int, long long) { return 0; }
int t_sched(int, int, const struct q2sched *p) { fifo = *(const int *)p; return 0; }
}
'''
HDRVMAIN = r'''
static long long vt = 100000000000LL; static void *(*thr)(void *); static void *thra;
static int scenario, maxn, npose, nslp, badslp;
static long long pose_t[128], slp_min, slp_max, slp_sum;
extern "C" {
int t_nanosleep(const q2ts *t, q2ts *) {
	long long d = t->tv_sec * 1000000000LL + t->tv_nsec;
	if (t->tv_sec < 0 || t->tv_nsec < 0 || t->tv_nsec >= 1000000000LL || d <= 0) badslp++;
	if (!nslp || d < slp_min) slp_min = d;
	if (d > slp_max) slp_max = d;
	slp_sum += d; nslp++;
	vt += d;                                      // blocking: simulated clock advances by the requested time
	return 0;
}
int t_clock(int, q2ts *t) { t->tv_sec = vt / 1000000000LL; t->tv_nsec = vt % 1000000000LL; return 0; }
int t_pthread(q2thread *, const void *, void *(*f)(void *), void *a) { thr = f; thra = a; return 0; }
}
static long long work(int i) {                   // nanoseconds of work before the schedule point
	switch (scenario) {
	case 1: return i == 10 ? 2200000 : 300000;   // one pose update just over the 2 ms budget
	case 2: return 2200000;                      // sustained: every update slightly over 2 ms
	case 3: return i == 5 ? 5200000 : 300000;    // one long overrun (more than a full period)
	case 4: return 2000000;                      // sustained exactly on the 2 ms boundary
	case 5: return i < 10 ? 2200000 : 300000;    // sustained overruns, then recovery to normal work
	default: return 300000;                      // nominal: GetPose + host update take 0.3 ms
	}
}
static Q2Hmd hm;
struct Host : IVRServerDriverHost {
	bool TrackedDeviceAdded(const char *, ETrackedDeviceClass, ITrackedDeviceServerDriver *) override { return true; }
	void TrackedDevicePoseUpdated(uint32_t, const DriverPose_t &, uint32_t) override {
		if (npose < 128) pose_t[npose] = vt;
		vt += work(npose);
		if (++npose >= maxn) hm.id = k_unTrackedDeviceIndexInvalid;
	}
	void VsyncEvent(double) override {}
	void VendorSpecificEvent(uint32_t, EVREventType, const VREvent_Data_t &, double) override {}
	bool IsExiting() override { return false; }
	bool PollNextEvent(VREvent_t *, uint32_t) override { return false; }
	void GetRawTrackedDevicePoses(float, TrackedDevicePose_t *, uint32_t) override {}
	void RequestRestart(const char *, const char *, const char *, const char *) override {}
	uint32_t GetFrameTimings(Compositor_FrameTiming *, uint32_t) override { return 0; }
	void SetDisplayEyeToHead(uint32_t, const HmdMatrix34_t &, const HmdMatrix34_t &) override {}
	void SetDisplayProjectionRaw(uint32_t, const HmdRect2_t &, const HmdRect2_t &) override {}
	void SetRecommendedRenderTargetSize(uint32_t, uint32_t, uint32_t) override {}
};
static Host host;
int main() {
	g_host = &host;
	static const char *names[6] = { "steady", "one_overrun", "sustained_overrun", "big_overrun", "exact_2ms", "recovery" };
	for (int sc = 0; sc < 6; sc++) {
		scenario = sc; maxn = sc == 5 ? 40 : 30; npose = 0; nslp = 0; badslp = 0; fifo = -1;
		vt = 100000000000LL; slp_min = slp_max = slp_sum = 0; hm.id = 0;
		Q2Hmd::pose_thread(&hm);
		double mn = 1e9, mx = 0, sum = 0, postmn = 1e9, postmx = 0; int worst = 0;
		for (int i = 1; i < npose; i++) {
			double iv = (pose_t[i] - pose_t[i - 1]) * 1e-6;
			if (iv < mn) mn = iv; if (iv > mx) { mx = iv; worst = i - 1; } sum += iv;
			if (i >= 12) { if (iv < postmn) postmn = iv; if (iv > postmx) postmx = iv; }
		}
		printf("RESULT %s %.4f %.4f %.4f %d %d %d %d %.4f %.4f %d %.4f %.4f\n", names[sc], mn, sum / (npose - 1), mx,
		       worst, fifo, npose, nslp, slp_min * 1e-6, slp_max * 1e-6, badslp, postmn, postmx);
	}
	return 0;
}
'''
drv = open(DRV, encoding='utf-8').read()
drv = re.sub(r'void \*operator new.*?\n(void operator delete.*?\n)+', '', drv).replace('extern "C" void __cxa_pure_virtual() {}', '')
drv = drv.replace('static void *pose_thread', 'public: static void *pose_thread')
if 'public: static void *pose_thread' not in drv: sys.exit('pose_thread not found in ' + DRV)
drv = re.sub(r'\blong\b(?! long)(?<!long long)', 'long long', drv)      # Linux's 64-bit long on Windows too
for a, b in {'open': 't_open', 'close': 't_close', 'read': 't_read', 'mmap': 't_mmap', 'ftruncate': 't_ftruncate',
             'nanosleep': 't_nanosleep', 'clock_gettime': 't_clock', 'pthread_create': 't_pthread',
             'sched_setscheduler': 't_sched'}.items():
    drv = re.sub(r'\b%s\(' % a, b + '(', drv)

with tempfile.TemporaryDirectory() as d:
    src, exe = os.path.join(d, 'timing.cpp'), os.path.join(d, 'timing' + ('.exe' if os.name == 'nt' else ''))
    open(src, 'w', encoding='utf-8').write(HDRV + drv + HDRVMAIN)
    args = [clang, '-O1', '-w', '-std=c++17', '-Iimage/src/hmd', src, '-o', exe]
    if os.name != 'nt': args.append('-lm')
    subprocess.run(args, check=True)
    out = subprocess.run([exe], check=True, capture_output=True, text=True, timeout=60).stdout
    res = {}
    for line in out.splitlines():
        if line.startswith('RESULT '):
            f = line.split()
            res[f[1]] = dict(mn=float(f[2]), avg=float(f[3]), mx=float(f[4]), worst=int(f[5]), fifo=int(f[6]),
                             n=int(f[7]), nslp=int(f[8]), slp_min=float(f[9]), slp_max=float(f[10]),
                             badslp=int(f[11]), post_min=float(f[12]), post_max=float(f[13]))
assert len(res) == 6, out

steady = res['steady']; one = res['one_overrun']; sus = res['sustained_overrun']
big = res['big_overrun']; eq = res['exact_2ms']; rec = res['recovery']
assert all(r['fifo'] == 50 and r['badslp'] == 0 and r['slp_min'] > 0 for r in res.values()), res
assert all(r['n'] == (40 if k == 'recovery' else 30) for k, r in res.items()), res
print('steady:           min %.3f avg %.3f max %.3f ms, priority %d, sleeps %d (%.3f ms)' %
      (steady['mn'], steady['avg'], steady['mx'], steady['fifo'], steady['nslp'], steady['slp_min']))
print('one overrun:      min %.3f avg %.3f max %.3f ms (gap at pose %d), sleeps %d' %
      (one['mn'], one['avg'], one['mx'], one['worst'], one['nslp']))
print('sustained >2 ms:  min %.3f avg %.3f max %.3f ms, sleeps %d (%.3f-%.3f ms)' %
      (sus['mn'], sus['avg'], sus['mx'], sus['nslp'], sus['slp_min'], sus['slp_max']))
print('one long overrun: min %.3f avg %.3f max %.3f ms (gap at pose %d), sleeps %d' %
      (big['mn'], big['avg'], big['mx'], big['worst'], big['nslp']))
print('sustained 2 ms:   min %.3f avg %.3f max %.3f ms, sleeps %d (%.3f-%.3f ms)' %
      (eq['mn'], eq['avg'], eq['mx'], eq['nslp'], eq['slp_min'], eq['slp_max']))
print('recovery:         min %.3f avg %.3f max %.3f ms, after min %.3f max %.3f ms, sleeps %d' %
      (rec['mn'], rec['avg'], rec['mx'], rec['post_min'], rec['post_max'], rec['nslp']))

# Steady work keeps the exact 2 ms grid and sleeps the remaining time every tick.
assert abs(steady['avg'] - 2.0) < 0.002 and steady['mx'] - steady['mn'] < 0.002, steady
assert steady['nslp'] == steady['n'], steady
# A pose update 0.2 ms over budget goes out right after its work (2.2 ms gap), not after a full extra period (4.2 ms).
assert 1.9 < one['mn'] and abs(one['mx'] - 2.2) < 0.002 and one['nslp'] == one['n'] - 1, one
# Sustained 2.2 ms work keeps the loop at the work rate, not work + period (4.2 ms), with a bounded yield sleep each tick.
assert 2.15 < sus['mn'] < sus['mx'] <= 2.25 + 0.002 and sus['avg'] < 2.3, sus
assert sus['nslp'] == sus['n'] - 1 and 0 < sus['slp_max'] <= 0.1, sus
# Even a 5.2 ms overrun re-phases without an extra 2 ms of sleep and without a burst.
assert 1.9 < big['mn'] and abs(big['mx'] - 5.2) < 0.002 and big['nslp'] == big['n'] - 1, big
# Work of exactly 2 ms is still late (next <= now), and a sustained run must still block in nanosleep with a bounded yield.
assert 1.99 < eq['mn'] and eq['mx'] < 2.1 and eq['avg'] < 2.1, eq
assert eq['nslp'] == eq['n'] - 1 and 0 < eq['slp_max'] <= 0.1, eq
# After sustained overruns, short work returns to the exact 2 ms grid without a catch-up burst.
assert rec['mn'] >= 1.999 and rec['mx'] <= 2.25 + 0.002, rec
assert abs(rec['post_min'] - 2.0) < 0.002 and abs(rec['post_max'] - 2.0) < 0.002, rec
print('ok')
