#!/usr/bin/env python3
"""PC check of the driver's pose-thread frame pacing: python tools/test_q2_frame_timing.py [driver_q2hmd.cpp]
Compiles driver_q2hmd.cpp for this computer with simulated CLOCK_MONOTONIC, sleep and host, and checks the 500 Hz
pose grid: steady work gives 2 ms intervals, and work that overruns 2 ms (system load, controller update, a lock
wait) must cost only the overrun itself.  A late tick used to reset the grid to now + period and then sleep that
whole period again, so every slight overrun added a full 2 ms stall (halving the pose rate under sustained load);
this checks that the overdue pose goes out as soon as the work is done, without a burst, and that priority stays 50."""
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
static double vt = 100.0; static void *(*thr)(void *); static void *thra;
static int scenario, maxn, npose; static double pose_t[128];
extern "C" {
int t_nanosleep(const q2ts *t, q2ts *) { vt += t->tv_sec + t->tv_nsec * 1e-9; return 0; }
int t_clock(int, q2ts *t) { t->tv_sec = (long long)vt; t->tv_nsec = (long long)((vt - t->tv_sec) * 1e9); return 0; }
int t_pthread(q2thread *, const void *, void *(*f)(void *), void *a) { thr = f; thra = a; return 0; }
}
static double work(int i) {
	switch (scenario) {
	case 1: return i == 10 ? 0.0022 : 0.0003;   // one pose update just over the 2 ms budget
	case 2: return 0.0022;                      // sustained: work slightly over 2 ms
	case 3: return i == 5 ? 0.0052 : 0.0003;    // one long overrun (more than a full period)
	default: return 0.0003;                     // nominal: GetPose + host update take 0.3 ms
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
	static const char *names[4] = { "steady", "one_overrun", "sustained_overrun", "big_overrun" };
	for (int sc = 0; sc < 4; sc++) {
		scenario = sc; maxn = 30; npose = 0; fifo = -1; vt = 100.0; hm.id = 0;
		Q2Hmd::pose_thread(&hm);
		double mn = 1e9, mx = 0, sum = 0; int worst = 0;
		for (int i = 1; i < npose; i++) {
			double iv = (pose_t[i] - pose_t[i - 1]) * 1000.0;
			if (iv < mn) mn = iv; if (iv > mx) { mx = iv; worst = i - 1; } sum += iv;
		}
		printf("RESULT %s %.4f %.4f %.4f %d %d %d\n", names[sc], mn, sum / (npose - 1), mx, worst, fifo, npose);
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
            _, name, mn, av, mx, worst, fifo, n = line.split()
            res[name] = dict(mn=float(mn), avg=float(av), max=float(mx), worst=int(worst), fifo=int(fifo), n=int(n))
assert len(res) == 4, out

steady, one, sus, big = (res[k] for k in ('steady', 'one_overrun', 'sustained_overrun', 'big_overrun'))
assert all(r['fifo'] == 50 and r['n'] == 30 for r in res.values()), res
print('steady:           min %.3f avg %.3f max %.3f ms, priority %d' % (steady['mn'], steady['avg'], steady['max'], steady['fifo']))
print('one overrun:      min %.3f avg %.3f max %.3f ms (gap at pose %d)' % (one['mn'], one['avg'], one['max'], one['worst']))
print('sustained >2 ms:  min %.3f avg %.3f max %.3f ms' % (sus['mn'], sus['avg'], sus['max']))
print('one long overrun: min %.3f avg %.3f max %.3f ms (gap at pose %d)' % (big['mn'], big['avg'], big['max'], big['worst']))

# Steady work keeps the exact 2 ms grid.
assert abs(steady['avg'] - 2.0) < 0.002 and steady['max'] - steady['mn'] < 0.002, steady
# A pose update 0.2 ms over budget must go out right after its work (2.2 ms gap), not after a full extra period (4.2 ms).
assert 1.9 < one['mn'] and one['max'] < 2.3, one
# Sustained 2.2 ms work keeps the loop at the work rate (~2.2 ms), not work + period (4.2 ms).
assert 2.1 < sus['mn'] and sus['max'] < 2.3 and sus['avg'] < 2.3, sus
# Even a 5.2 ms overrun re-phases without an extra 2 ms of sleep and without a burst.
assert 1.9 < big['mn'] and big['max'] < 5.3, big
print('ok')
