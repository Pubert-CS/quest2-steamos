# Quest 3S: where a controller points while Meta's tracker does not see it. q2ctlinput.py feeds this the controller's motion sensor.
# The tracker's poses stop then, and without this the pointer stuck straight ahead.
# How the sensor sits in the controller is not written down anywhere, so it is learned while the tracker does see the hand: its turn rate
# and its "up" have to match the sensor's. Kept in /var/lib/q3s/ctlimu_left and _right (rotation w x y z, rad/s per unit).
import math, mmap, os, struct, time

GYRO = 0.122 * math.pi / 180      # first guess: 4000 degrees a second over 16 bits
AIM = (math.cos(math.radians(19.7)), math.sin(math.radians(19.7)), 0.0, 0.0)   # the driver's own turn from Meta's pose to SteamVR's (39.4)

def mul(a, b):
    return (a[0]*b[0]-a[1]*b[1]-a[2]*b[2]-a[3]*b[3], a[0]*b[1]+a[1]*b[0]+a[2]*b[3]-a[3]*b[2],
            a[0]*b[2]-a[1]*b[3]+a[2]*b[0]+a[3]*b[1], a[0]*b[3]+a[1]*b[2]-a[2]*b[1]+a[3]*b[0])
def inv(a): return (a[0], -a[1], -a[2], -a[3])
def unit(a):
    n = math.sqrt(sum(x*x for x in a)) or 1.0
    return tuple(x/n for x in a)
def turn(q, v): return mul(mul(q, (0.0,) + tuple(v)), inv(q))[1:]
def dot(a, b): return sum(x*y for x, y in zip(a, b))
def heading(q):
    """the part of q that turns about "up", by where it points"""
    f = turn(q, (0.0, 0.0, -1.0)); y = math.atan2(-f[0], -f[2]) / 2
    return (math.cos(y), 0.0, math.sin(y), 0.0)

def fit(B):
    """the rotation R with R*b = a for the pairs summed up in B[i][j] = a[i]*b[j] (Horn), by power iteration"""
    # B is turned round here: Horn has sensor x tracker
    (xx, xy, xz), (yx, yy, yz), (zx, zy, zz) = zip(*B)
    t = xx + yy + zz
    K = ((t, yz-zy, zx-xz, xy-yx), (yz-zy, xx-yy-zz, xy+yx, zx+xz), (zx-xz, xy+yx, yy-xx-zz, yz+zy), (xy-yx, zx+xz, yz+zy, zz-xx-yy))
    s = sum(abs(x) for r in K for x in r)
    q = (0.5, 0.4, 0.3, 0.2)
    for _ in range(300): q = unit(tuple(dot(K[i], q) + s * q[i] for i in range(4)))
    return q

class Hand:
    def __init__(s, slot, folder='/var/lib/q3s', log=print):
        s.slot = slot; s.log = log; s.file = '%s/ctlimu_%s' % (folder, 'right' if slot else 'left')
        s.R = None; s.k = GYRO
        try:
            v = [float(x) for x in open(s.file).read().split()]
            if len(v) == 5 and abs(dot(v[:4], v[:4]) - 1) < 0.01 and 0.5 < v[4] / GYRO < 2: s.R = tuple(v[:4]); s.k = v[4]
        except (OSError, ValueError): pass
        s.q = None; s.w = (0.0, 0.0, 0.0); s.g = 1024.0
        s.bias = [0.0]*3; s.still = []; s.last = None; s.tick = None; s.seen = -9.0; s.pressed = None
        s.sum = []; s.B = [[0.0]*3 for _ in range(3)]; s.S = [[0.0]*3 for _ in range(3)]; s.fast = [0.0, 0.0]; s.n = 0; s.said = False
    def tracked(s, now, q, w):
        """Meta's pose of this hand: rotation to the world, turn rate in the world"""
        s.seen = now; s.pose = (unit(q), w)
        if s.R: s.q = s.pose[0]; s.w = w
    def up_error(s, acc):
        up = turn(inv(s.q), (0.0, 1.0, 0.0)); a = unit(turn(s.R, acc))
        return (a[1]*up[2]-a[2]*up[1], a[2]*up[0]-a[0]*up[2], a[0]*up[1]-a[1]*up[0])
    def imu(s, now, tick, acc, gyr, head=None):
        if tick == s.tick: return
        dt = ((tick - s.tick) & 0xffff) * 1e-6 if s.tick is not None and now - s.last < 0.05 else 0.0   # the clock has 16 bits: 65 ms
        s.tick = tick; s.last = now
        size = math.sqrt(dot(acc, acc))
        s.still.append((gyr, size))
        if len(s.still) == 250:
            m = [sum(x[0][i] for x in s.still) / 250 for i in range(3)]
            if max(abs(x[0][i] - m[i]) for x in s.still for i in range(3)) < 12 and dot(m, m) < 80 * 80:
                s.bias = m; s.g = sum(x[1] for x in s.still) / 250
            s.still = []
        r = [gyr[i] - s.bias[i] for i in range(3)]
        seen = now - s.seen < 0.05
        if seen and dt: s.learn(acc, r, size)
        else: s.sum = []
        if not s.R: return
        if s.q is None:                       # never seen: tilt from gravity, straight ahead like the head
            a = unit(turn(s.R, acc)); c = (a[2], 0.0, -a[0])   # the turn that puts "up" up
            s.q = unit((1 + a[1], -c[0], 0.0, -c[2])) if a[1] > -0.99 else (0.0, 1.0, 0.0, 0.0)
            s.align(head)
        if seen or not dt: return
        w = turn(s.R, [x * s.k for x in r]); s.w = turn(s.q, w)
        if abs(size / s.g - 1) < 0.1: e = s.up_error(acc); w = tuple(w[i] + e[i] for i in range(3))
        s.q = unit(mul(s.q, (1.0, w[0]*dt/2, w[1]*dt/2, w[2]*dt/2)))
    def align(s, head):
        if head and s.q: s.q = unit(mul(mul(heading(head), inv(heading(mul(s.q, AIM)))), s.q))
    def button(s, now, down, head):
        """holding Menu or Oculus for 1.2 s centers: an unseen hand points where the head looks then"""
        if not down: s.pressed = None
        elif s.pressed is None: s.pressed = now
        elif s.pressed and now - s.pressed > 1.2:
            s.pressed = 0
            if now - s.seen > 0.05: s.align(head)
    def learn(s, acc, r, size):
        q, w = s.pose; s.sum.append((turn(inv(q), w), r, turn(inv(q), (0.0, 1.0, 0.0)), acc, size))
        if len(s.sum) < 50: return            # 0.1 s: the two are a few ms apart
        mean = lambda i: [sum(x[i][j] for x in s.sum) / 50 for j in range(3)]
        a, b, up, ac = mean(0), mean(1), mean(2), mean(3); steady = all(abs(x[4] / s.g - 1) < 0.1 for x in s.sum); s.sum = []
        pairs = []
        if 0.5 < math.sqrt(dot(a, a)) < 10: pairs.append((a, [x * s.k for x in b])); s.fast[0] += math.sqrt(dot(a, a)); s.fast[1] += math.sqrt(dot(b, b))
        if steady: pairs.append((up, [x / s.g for x in ac]))
        for x, y in pairs:
            for i in range(3):
                for j in range(3): s.B[i][j] += x[i] * y[j]; s.S[i][j] += x[i] * x[j]
        s.n += len(pairs) > steady            # only turning counts
        if s.n < 40: return                   # enough turning, and not about one axis only
        t = s.S[0][0] + s.S[1][1] + s.S[2][2]; spread = 1 - sum(x*x for v in s.S for x in v) / (t * t)
        if spread > 0.3:
            R = fit(s.B); fits = sum(dot(R_row, B_row) for R_row, B_row in zip(matrix(R), s.B)) / t
            if fits > 0.7:
                s.R = R; s.k = min(max(s.fast[0] / s.fast[1], GYRO / 2), GYRO * 2); s.save()
                if not s.said or now_far(s.said, R): s.log('%s: motion sensor learned, turned %.3f %.3f %.3f %.3f, match %.2f' % (('right' if s.slot else 'left',) + R + (fits,))); s.said = R
            elif not s.said: s.log('%s: motion sensor does not match the tracker (%.2f)' % ('right' if s.slot else 'left', fits)); s.said = (1.0, 0.0, 0.0, 0.0)
        for M in (s.B, s.S):
            for v in M: v[:] = [x / 2 for x in v]   # older movements count less and less
        s.n = 20; s.fast = [x / 2 for x in s.fast]
    def save(s):
        try:
            with open(s.file + '.new', 'w') as f: f.write('%.6f %.6f %.6f %.6f %.9f\n' % (s.R + (s.k,)))
            os.replace(s.file + '.new', s.file)
        except OSError: pass
    def aim(s):
        """rotation and turn rate for the driver, or None while nothing is known"""
        return (mul(s.q, AIM), s.w) if s.q and s.R else None

def matrix(q):
    c = [turn(q, v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    return [[c[j][i] for j in range(3)] for i in range(3)]
def now_far(a, b): return abs(dot(a, b)) < 0.9986   # more than 6 degrees

class Poses:
    """Meta's poses in /dev/shm/q2pose (metapose.c). Each hand's last place goes to /dev/shm/q2ctlpos: the driver holds it there for 1.5 s."""
    def __init__(s, source='/dev/shm/q2pose', place='/dev/shm/q2ctlpos'):
        s.source = source; s.m = None; s.count = [0, 0]; s.head = None; s.place = s.seq = 0; s.hand = [None, None]
        fd = os.open(place, os.O_RDWR | os.O_CREAT, 0o644); os.ftruncate(fd, 4096); s.out = mmap.mmap(fd, 4096); s.out[0:4096] = bytes(4096); os.close(fd)
    def read(s):
        """[(slot, rotation, turn rate)] of the hands with a new pose"""
        if s.m is None:
            try: fd = os.open(s.source, os.O_RDONLY)
            except OSError: return []
            try: s.m = mmap.mmap(fd, 4096, access=mmap.ACCESS_READ)
            except (OSError, ValueError): return []
            finally: os.close(fd)
        for _ in range(3):
            a = s.m[:512]
            if not a[0] & 1 and s.m[:4] == a[:4]: break
        else: return []
        out = []; s.head = struct.unpack_from('<4d', a, 8); hp = struct.unpack_from('<3d', a, 72)
        for h in (0, 1):
            o = 256 + 128 * h
            if a[o:o+4] != b'MCTL': continue
            n = struct.unpack_from('<I', a, o + 4)[0]
            if n == s.count[h]: continue
            s.count[h] = n; v = struct.unpack_from('<14d', a, o + 8)
            if not all(map(math.isfinite, v)): continue
            out.append((h, v[1:5], v[11:14]))
            p = turn(inv(s.head), [v[5 + i] - hp[i] for i in range(3)])
            s.seq += 1; struct.pack_into('<I', s.out, 0, s.seq)
            struct.pack_into('<4d', s.out, 8 + h * 64, n + 1.0, *p)
            s.seq += 1; struct.pack_into('<I', s.out, 0, s.seq)
        return out
