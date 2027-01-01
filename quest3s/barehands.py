# Quest 3S: bare hands in place of controllers that lie still. hands.c gets them from Meta's tracker, metapose.c turns their place into a
# pointer, and this decides when they are wanted and makes a pinch the trigger. Used by q2ctlinput.py.
# Off: echo 0 > /var/lib/q3s/hands
import mmap, os, struct, time

class Hands:
    def __init__(s, put, log=print, shm='/dev/shm/q2hands', switch='/var/lib/q3s/hands'):
        fd = os.open(shm, os.O_RDWR | os.O_CREAT, 0o644); os.ftruncate(fd, 4096); s.m = mmap.mmap(fd, 4096); os.close(fd)
        s.m[:4096] = bytes(4096)
        s.put = put; s.log = log; s.switch = switch; s.inuse = [False, False]; s.moved = [-9.0, -9.0]; s.slow = [None, None]
        s.looked = s.turned = s.tick = -99.0; s.off = False; s.asked = 0; s.down = [False, False]; s.head = None
    def moving(s, slot, gyro, pressed, now=None):
        """a controller's turn rate (4000 degrees a second over 16 bits): held, it is never as still as on a table"""
        b = s.slow[slot] or list(gyro); now = time.monotonic() if now is None else now
        if pressed or max(abs(g - m) for g, m in zip(gyro, b)) > 40: s.moved[slot] = now
        s.slow[slot] = [m + (g - m) * 0.01 for g, m in zip(gyro, b)]
    def step(s, now, poses):
        if now - s.tick < 0.01: return
        s.tick = now
        if now - s.looked > 1:
            s.looked = now
            try: s.off = open(s.switch).read().strip() == '0'
            except OSError: s.off = False
            # worn: the head turned more than half a degree within the last 20 s
            poses.read(); h = poses.head
            if h and s.head and abs(sum(a * b for a, b in zip(h, s.head))) < 0.99999: s.turned = now
            s.head = h
        want = 0 if s.off or now - s.turned > 20 else sum(1 << i for i in (0, 1) if now - s.moved[i] > 3)
        if want != s.asked: s.asked = want; struct.pack_into('<I', s.m, 4, want); s.log('bare hands wanted: %s' % ('no', 'left', 'right', 'both')[want])
        for i in (0, 1):
            for _ in range(4):
                a = s.m[:192]
                if not a[0] & 1 and s.m[:4] == a[:4]: break
            t, pinch = struct.unpack_from('<df', a, 64 + 64 * i)
            use = bool(want >> i & 1) and -0.1 < now - t < 0.3
            if use: s.down[i] = pinch > (0.4 if s.down[i] else 0.8)
            elif s.inuse[i]: s.down[i] = False
            else: continue
            if use != s.inuse[i]: s.inuse[i] = use; s.log('%s hand: %s' % (('left', 'right')[i], 'seen, used as the controller' if use else 'gone'))
            s.put(i, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0 if s.down[i] else min(pinch, 0.4) if use else 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 100.0, 0.0)
