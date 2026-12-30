#!/usr/bin/env python3
"""Mocked Touch samples for capture_bindings.py and camera.py (no headset, no q2ctl producer)."""
import os, sys, tempfile, struct, types
from pathlib import Path

root = Path(__file__).resolve().parent
home = Path(tempfile.mkdtemp()); os.environ['HOME'] = os.environ['USERPROFILE'] = str(home)
sys.path.insert(0, str(root / 'q2apps')); sys.dont_write_bytecode = True
import capture_bindings as cb
if 'fcntl' not in sys.modules:
    try:
        import fcntl
    except ImportError:
        sys.modules['fcntl'] = types.ModuleType('fcntl')   # camera.py imports it at module level; tests never lock
import camera

def pack_ctl(seq, left=None, right=None):
    """The q2ctl layout: u32 seqlock, then 16 little-endian doubles left at +8 and right at +136."""
    buf = bytearray(cb.SAMPLE_SIZE)
    struct.pack_into('<I', buf, 0, seq)
    for off, hand in ((8, left or {}), (136, right or {})):
        vals = [0.0] * 16
        vals[0] = hand.get('counter', 0); vals[1] = 1.0
        vals[8] = hand.get('trigger', 0.0); vals[9] = hand.get('grip', 0.0)
        vals[10] = hand.get('sx', 0.0); vals[11] = hand.get('sy', 0.0)
        vals[12] = hand.get('buttons', 0); vals[13] = hand.get('touch', 0); vals[14] = hand.get('battery', 50)
        struct.pack_into('<16d', buf, off, *vals)
    return bytes(buf)

class Seq:
    """Increments the per-hand counters the way q2headtrack/q2ctlinput do on each packet."""
    def __init__(self):
        self.left = 1; self.right = 1; self.seq = 2
    def next(self, left=None, right=None, advance=('left', 'right')):
        l = {'counter': self.left}; l.update(left or {})
        r = {'counter': self.right}; r.update(right or {})
        self.seq += 2
        sample = cb.parse_sample(pack_ctl(self.seq, l, r))
        self.last = (l, r); self.last_sample = sample
        for hand in advance:
            setattr(self, hand, getattr(self, hand) + 1)
        return sample

def rg(grip=0.0, trigger=0.0, buttons=0):
    return {'grip': grip, 'trigger': trigger, 'buttons': buttons}

def send(det, seq, clock, dt=.05, left=None, right=None, advance=('left', 'right')):
    clock[0] += dt
    return det.observe(seq.next(left, right, advance), clock[0])

# ---- sample layout and validation
raw = pack_ctl(4, {'counter': 7, 'trigger': .5, 'grip': .25, 'buttons': 9, 'touch': 3},
               {'counter': 8, 'trigger': .9, 'grip': .8, 'buttons': 2, 'touch': 8})
parsed = cb.parse_sample(raw)
assert parsed.seq == 4 and parsed.left == (7, .5, .25, 9, 3) and parsed.right == (8, .9, .8, 2, 8)
assert cb.parse_sample(bytes(raw[:263])) is None
odd = bytearray(raw); odd[0] = 5; assert cb.parse_sample(bytes(odd)) is None
bad = bytearray(raw); struct.pack_into('<d', bad, 8 + 8 * 8, float('nan')); assert cb.parse_sample(bytes(bad)) is None
bad = bytearray(raw); struct.pack_into('<d', bad, 136 + 9 * 8, 1.5); assert cb.parse_sample(bytes(bad)) is None
assert cb.parse_sample(pack_ctl(2, {'counter': 0}, {'counter': 0})) is not None

# ---- config guards and labels
defaults = cb.default_bindings()
assert defaults == {'photo': ('right_grip', 'right_a'), 'record': ('right_grip', 'right_b')}
assert cb.chord_label(defaults['photo']) == 'Right grip + A'
assert cb.chord_label(defaults['record']) == 'Right grip + B'
assert cb.chord_key(('left_grip', 'left_trigger')) == 'left_grip+left_trigger'
assert cb.chord_label('left_grip+right_trigger') == 'Left grip + Right trigger'
assert cb.chord_label(('right_grip', 'right_trigger')) == 'Right grip + Right trigger'
assert cb.chord_label(('left_grip', 'left_stick')) == 'Left grip + Left stick'
assert len(cb.CHORDS) == 14 and len(set(cb.CHORDS)) == 14
assert all(cb.chord_label(c) in {cb.chord_label(c2) for c2 in cb.CHORDS} for c in cb.CHORDS)
assert len({cb.chord_label(c) for c in cb.CHORDS}) == 14
assert ('left_grip', 'left_x') not in cb.CHORDS and ('left_grip', 'left_y') not in cb.CHORDS
assert cb.validate_bindings(defaults) == defaults
new = cb.assign(defaults, 'photo', 'right_grip+right_trigger')
assert new['photo'] == ('right_grip', 'right_trigger') and new['record'] == defaults['record'] and defaults['photo'] == ('right_grip', 'right_a')
for action, chord, words in (
        ('record', 'right_grip+right_a', ('already used by Screenshot',)),
        ('photo', 'right_grip+right_b', ('already used by Record / stop',)),
        ('photo', 'left_grip+left_x', ('Files',)), ('photo', 'left_grip+left_y', ('Camera',)),
        ('photo', 'right_oculus+right_trigger', ('system button', 'dashboard')),
        ('photo', 'left_menu+right_trigger', ('system button',)),
        ('photo', 'right_a+right_b', ('one grip',)),
        ('photo', 'right_grip+right_grip', ('two different',)),
        ('photo', 'right_grip+right_grip+right_a', ('one grip',)),
        ('photo', 'right_grip+left_grip', ('one grip',)),
        ('photo', 'right_grip+right_thumb', ('Unknown',))):
    try:
        cb.assign(defaults, action, chord)
    except ValueError as e:
        assert any(w in str(e) for w in words), (action, chord, str(e))
    else:
        raise AssertionError((action, chord, 'accepted'))
cfg = home / 'cfg' / 'q2-capture-bindings.json'
assert cb.load_bindings(cfg) == defaults
assert cb.save_bindings(new, cfg) == new
assert cb.load_bindings(cfg) == new
assert cb.chord_key(new['photo']) in cfg.read_text() and cfg.read_text().endswith('\n')
cfg.write_text('{broken', encoding='utf-8'); assert cb.load_bindings(cfg) == defaults
cfg.write_text('{"photo":"right_grip+right_a","record":"right_grip+right_a"}', encoding='utf-8'); assert cb.load_bindings(cfg) == defaults
cfg.write_text('{"photo":"right_grip+right_a"}', encoding='utf-8'); assert cb.load_bindings(cfg) == defaults
assert cb.config_path() == home / '.config' / 'q2-capture-bindings.json'

# ---- startup baseline, duplicate samples, release, edge and collision rules
d = cb.Detector(stale=1.0); sq = Seq(); clock = [0.0]
assert send(d, sq, clock, right=rg()).action is None
assert send(d, sq, clock, right=rg(grip=.9)).action is None
e = send(d, sq, clock, right=rg(grip=.9), advance=())          # counters frozen below stale: same state, no edge
assert e.action is None
assert send(d, sq, clock, right=rg(grip=.9)).action is None     # still no tap
e = send(d, sq, clock, right=rg(grip=.9, buttons=1)); assert e.action == 'photo'
sample = sq.next(right=rg(grip=.9, buttons=1)); clock[0] += .01
for _ in range(4):
    clock[0] += .01
    assert d.observe(sample, clock[0]).action is None            # duplicate pressed sample never repeats
# overlap: while A is held, adding B must not record; neither does releasing A
assert send(d, sq, clock, right=rg(grip=.9, buttons=3)).action is None
assert send(d, sq, clock, right=rg(grip=.9, buttons=1)).action is None
assert send(d, sq, clock, right=rg(grip=.9, buttons=0)).action is None
e = send(d, sq, clock, right=rg(grip=.9, buttons=2)); assert e.action == 'record'
assert send(d, sq, clock, right=rg(grip=.9, buttons=0)).action is None
e = send(d, sq, clock, right=rg(grip=.9, buttons=2)); assert e.action == 'record'  # stop toggling fires once

# startup with chord already held: first sample is only a baseline
d2 = cb.Detector(stale=1.0); sq2 = Seq(); c2 = [0.0]
assert send(d2, sq2, c2, right=rg(grip=.9, buttons=1)).action is None
assert send(d2, sq2, c2, right=rg(grip=.9, buttons=1)).action is None
assert send(d2, sq2, c2, right=rg(grip=.9, buttons=0)).action is None
assert send(d2, sq2, c2, right=rg(grip=.9, buttons=1)).action == 'photo'

# simultaneous A and B collision fires neither; fresh A afterwards fires once
d3 = cb.Detector(stale=1.0); sq3 = Seq(); c3 = [0.0]
assert send(d3, sq3, c3, right=rg()).action is None
assert send(d3, sq3, c3, right=rg(grip=.9)).action is None
assert send(d3, sq3, c3, right=rg(grip=.9, buttons=3)).action is None
assert send(d3, sq3, c3, right=rg(grip=.9, buttons=3)).action is None
assert send(d3, sq3, c3, right=rg(grip=.9, buttons=0)).action is None
assert send(d3, sq3, c3, right=rg(grip=.9, buttons=1)).action == 'photo'
assert send(d3, sq3, c3, right=rg(grip=.9, buttons=1)).action is None

# hold grip + tap ordering and release: tap first then grip does not fire; re-pressing tap does
d4 = cb.Detector(stale=1.0); sq4 = Seq(); c4 = [0.0]
assert send(d4, sq4, c4, right=rg()).action is None
assert send(d4, sq4, c4, right=rg(buttons=1)).action is None       # A before grip
assert send(d4, sq4, c4, right=rg(grip=.9, buttons=1)).action is None   # grip arrives second: no fire
assert send(d4, sq4, c4, right=rg(grip=.9, buttons=0)).action is None
assert send(d4, sq4, c4, right=rg(grip=.9, buttons=1)).action == 'photo'
assert send(d4, sq4, c4, right=rg(grip=.0, buttons=1)).action is None   # release grip while A held
assert send(d4, sq4, c4, right=rg(grip=.9, buttons=1)).action is None   # grip again while A held
assert send(d4, sq4, c4, right=rg(grip=.9, buttons=0)).action is None
assert send(d4, sq4, c4, right=rg(grip=.9, buttons=1)).action == 'photo'

# analog hysteresis on grip and trigger-bound action
d5 = cb.Detector(cb.assign(defaults, 'record', 'right_grip+right_trigger'), stale=1.0); sq5 = Seq(); c5 = [0.0]
assert send(d5, sq5, c5, right=rg()).action is None
assert send(d5, sq5, c5, right=rg(grip=.85, trigger=.85)).action == 'record'
assert send(d5, sq5, c5, right=rg(grip=.6, trigger=.6), advance=()).action is None
assert send(d5, sq5, c5, right=rg(grip=.6, trigger=.85)).action is None   # trigger stayed held at .6 then .85
assert send(d5, sq5, c5, right=rg(grip=.6, trigger=.4)).action is None
assert send(d5, sq5, c5, right=rg(grip=.6, trigger=.85)).action == 'record'   # trigger released and pressed again
assert send(d5, sq5, c5, right=rg(grip=.4, trigger=.85)).action is None
assert send(d5, sq5, c5, right=rg(grip=.2, trigger=.4)).action is None
assert send(d5, sq5, c5, right=rg(grip=.85, trigger=.4)).action is None
assert send(d5, sq5, c5, right=rg(grip=.85, trigger=.85)).action == 'record'
# trigger before grip also does not fire until trigger is released and pressed again
d6 = cb.Detector(cb.assign(defaults, 'record', 'right_grip+right_trigger'), stale=1.0); sq6 = Seq(); c6 = [0.0]
assert send(d6, sq6, c6, right=rg()).action is None
assert send(d6, sq6, c6, right=rg(trigger=.9)).action is None
assert send(d6, sq6, c6, right=rg(grip=.9, trigger=.9)).action is None
assert send(d6, sq6, c6, right=rg(grip=.9, trigger=.3)).action is None
assert send(d6, sq6, c6, right=rg(grip=.9, trigger=.9)).action == 'record'

# cross-hand chords and simultaneous collision
cross = cb.assign(defaults, 'record', 'left_grip+right_trigger')
d7 = cb.Detector(cross, stale=1.0); sq7 = Seq(); c7 = [0.0]
assert send(d7, sq7, c7, left=rg(), right=rg()).action is None
assert send(d7, sq7, c7, left=rg(grip=.9, trigger=.9), right=rg(grip=.9, trigger=.9, buttons=1)).action is None
assert send(d7, sq7, c7, left=rg(), right=rg()).action is None
assert send(d7, sq7, c7, left=rg(grip=.9), right=rg(trigger=.9)).action == 'record'
assert send(d7, sq7, c7, left=rg(), right=rg()).action is None
assert send(d7, sq7, c7, left=rg(), right=rg(grip=.9, buttons=1)).action == 'photo'

# left grip + X/Y are reserved panel actions, never capture actions
dl = cb.Detector(stale=1.0); sql = Seq(); cl = [0.0]
assert send(dl, sql, cl, left=rg()).action is None
assert send(dl, sql, cl, left=rg(grip=.9, buttons=1)).action is None
assert send(dl, sql, cl, left=rg(grip=.9, buttons=2)).action is None

# ---- stale counters, disconnect/reconnect, expiry
st = cb.Detector(stale=1.0); sqs = Seq(); cs = [0.0]
assert send(st, sqs, cs, right=rg()).action is None
assert send(st, sqs, cs, right=rg(grip=.9, buttons=1)).action == 'photo'
frozen = sqs.last_sample                                                     # counters stop while the chord is held
for dt in (.2, .5, .4):
    cs[0] += dt
    e = st.observe(frozen, cs[0])
assert e.action is None and not e.right_grip and e.right_buttons == 0   # stale hand released
reconnect = sqs.next(right=rg(grip=.9, buttons=1))                     # right counter resumes, chord still held
cs[0] += .05
assert st.observe(reconnect, cs[0]).action is None                     # new fresh episode is only a baseline
cs[0] += .05
assert st.observe(sqs.next(right=rg(grip=.9, buttons=0)), cs[0]).action is None
cs[0] += .05
assert st.observe(sqs.next(right=rg(grip=.9, buttons=1)), cs[0]).action == 'photo'

# while right is stale, left keeps working
sl = cb.Detector(cb.assign(defaults, 'photo', 'left_grip+left_trigger'), stale=1.0); sql3 = Seq(); cl3 = [0.0]
assert send(sl, sql3, cl3, left=rg(grip=.9), right=rg()).action is None
for _ in range(2): send(sl, sql3, cl3, left=rg(grip=.9), right=rg(), advance=('left',))
cl3[0] += 1.1
assert send(sl, sql3, cl3, left=rg(grip=.9, trigger=.9), right=rg(), advance=('left',)).action == 'photo'
# expiry after no valid sample: held chord is forgotten; next sample is baseline
ex = cb.Detector(stale=1.0); sqx = Seq(); cx = [0.0]
assert send(ex, sqx, cx, right=rg()).action is None
assert send(ex, sqx, cx, right=rg(grip=.9, buttons=1)).action == 'photo'
ex.expire(cx[0] + 1.2)
cx[0] += 1.3
assert ex.observe(sqx.next(right=rg(grip=.9, buttons=1)), cx[0]).action is None
cx[0] += .05
assert ex.observe(sqx.next(right=rg(grip=.9, buttons=0)), cx[0]).action is None
cx[0] += .05
assert ex.observe(sqx.next(right=rg(grip=.9, buttons=1)), cx[0]).action == 'photo'

# zero counters (no controller packets yet) never fire
dz = cb.Detector(stale=1.0)
z = cb.parse_sample(pack_ctl(2, {'counter': 0}, {'counter': 0, 'grip': .9, 'buttons': 1}))
assert dz.observe(z, 0.0).action is None and dz.observe(z, .1).action is None

print('capture bindings: ok')

# ---- camera.Watcher: real q2ctl read path with mocked launch/ask/clock/sleep
ctl_dir = home / 'run'; ctl_dir.mkdir(parents=True)
ctl = ctl_dir / 'q2ctl'; cfg2 = home / 'watcher.json'
launched = []; asked = []; slept = []; visible = [False]
w = camera.Watcher(ctl=ctl, config=cfg2, launch=launched.append, ask=asked.append,
                   visible=lambda: visible[0], sleep=slept.append)
seq = Seq(); clock = [0.0]
def write(left=None, right=None, advance=('left', 'right'), odd=False):
    sample = seq.next(left, right, advance)
    l, r = seq.last
    data = bytearray(pack_ctl(sample.seq, l, r))
    if odd: data[0] |= 1
    ctl.write_bytes(data)
    return len(data)

# first sample (press already held while service starts) is baseline; file missing/odd/short reset safely
assert w.step(0.0) is None                                   # missing file
write(right=rg(grip=.9, buttons=1))
assert w.step(.05) is None and launched == []                # startup baseline
for i in range(4):
    assert w.step(.06 + i * .02) is None and launched == []  # repeated reads of same q2ctl
# actual press: release then press
write(right=rg(grip=.0, buttons=0)); assert w.step(.2) is None
write(right=rg(grip=.9, buttons=1)); clock[0] = .3
assert w.step(.3) == 'photo' and launched == ['photo']
for dt in (.1, .1, .1):
    assert w.step(.3 + dt) is None and launched == ['photo']   # duplicates/held chord never repeat
# stop recording via same chord toggles once per press
write(right=rg(grip=.9, buttons=0)); assert w.step(.65) is None
write(right=rg(grip=.9, buttons=2)); assert w.step(.7) == 'record' and launched == ['photo', 'record']
for dt in (.05, .05):
    assert w.step(.7 + dt) is None and launched == ['photo', 'record']
# odd seqlock / short file: reset, next held sample is baseline
write(right=rg(grip=.9, buttons=1), odd=True); assert w.step(.85) is None and launched == ['photo', 'record']
write(right=rg(grip=.9, buttons=1)); assert w.step(.9) is None and launched == ['photo', 'record']
ctl.write_bytes(b'x' * 10); assert w.step(.95) is None
write(right=rg(grip=.9, buttons=1)); assert w.step(1.0) is None
write(right=rg(grip=.9, buttons=0)); assert w.step(1.05) is None
write(right=rg(grip=.9, buttons=1)); assert w.step(1.1) == 'photo'
# visible panel: capture closes it first; normal panel navigation stays intact
assert launched == ['photo', 'record', 'photo']
visible[0] = True
write(right=rg(grip=.9, buttons=0)); assert w.step(1.15) is None
write(right=rg(grip=.9, buttons=1)); assert w.step(1.2) == 'photo'
assert asked == ['close'] and slept == [.25] and launched[-1] == 'photo'
asked.clear(); visible[0] = True
write(right=rg(grip=0, buttons=0)); w.step(1.22)
write(right=rg(grip=0, buttons=1)); assert w.step(1.25) == 'select' and asked == ['select']
write(right=rg(grip=0, buttons=0)); w.step(1.3)
write(right=rg(grip=0, buttons=2)); assert w.step(1.35) == 'close' and asked[-1] == 'close'
write(right=rg(grip=0, buttons=0)); w.step(1.4)
write(left=rg(grip=.9, buttons=1)); assert w.step(1.45) == 'Files' and asked[-1] == 'Files'
write(left=rg(grip=0, buttons=0)); w.step(1.5)
write(left=rg(grip=.9, buttons=2)); assert w.step(1.55) == 'Camera' and asked[-1] == 'Camera'
write(left=rg(grip=0, buttons=0)); w.step(1.6)
write(left=rg(grip=0, buttons=1)); assert w.step(1.65) == 'prev' and asked[-1] == 'prev'
# right grip + A/B are capture-only, not panel select/close
asked.clear(); launched.clear()
write(left=rg(), right=rg(grip=.9, buttons=0)); w.step(1.7)
write(right=rg(grip=.9, buttons=1)); assert w.step(1.75) == 'photo' and launched == ['photo'] and asked == ['close']
# hidden panel: plain A is ignored, Files/Camera still reach the panel
visible[0] = False; asked.clear(); launched.clear(); slept.clear()
write(right=rg(grip=0, buttons=0)); w.step(1.8)
write(right=rg(grip=0, buttons=1)); assert w.step(1.85) is None and asked == []
write(right=rg(grip=0, buttons=0)); w.step(1.9)
write(left=rg(grip=.9, buttons=1)); assert w.step(1.95) == 'Files' and asked == ['Files']
write(left=rg(grip=0, buttons=0)); w.step(2.0)

# config reload: new chord takes effect without restart; old chord only navigates panel
new2 = cb.assign(cb.default_bindings(), 'photo', 'right_grip+right_trigger')
cb.save_bindings(new2, cfg2)
write(right=rg(grip=0, buttons=0)); assert w.step(2.05) is None
write(right=rg(grip=.9, buttons=0)); assert w.step(2.1) is None
write(right=rg(grip=.9, buttons=1)); assert w.step(2.15) is None and launched == []
write(right=rg(grip=0, buttons=0)); w.step(2.2)
write(right=rg(grip=.9, trigger=.9)); assert w.step(2.25) == 'photo' and launched == ['photo']
# stale frozen counter through the watcher releases the chord, reconnect does not fire while held
write(right=rg(grip=0, trigger=0)); w.step(2.3)
write(right=rg(grip=.9, trigger=.9)); assert w.step(2.35) == 'photo'
for t in (2.5, 3.0, 3.4):
    assert w.step(t) is None                                      # same counters, right becomes stale after 1 s
write(right=rg(grip=.9, trigger=.9)); assert w.step(3.45) is None  # reconnect baseline, still held
write(right=rg(grip=0, trigger=0)); w.step(3.5)
write(right=rg(grip=.9, trigger=.9)); assert w.step(3.55) == 'photo'

# stop hint follows the same config as the dispatcher/UI
old_hint = camera.stop_hint()
assert old_hint == 'Right grip + B to stop', old_hint
cb.save_bindings(cb.assign(cb.default_bindings(), 'record', 'left_grip+left_trigger'))
assert camera.stop_hint() == 'Left grip + Left trigger to stop'
cb.save_bindings(cb.default_bindings())
assert camera.stop_hint() == 'Right grip + B to stop'

# ---- buttons() loop sleeps after every iteration, including read errors, and resets the detector
sleeps = []
class FakeWatcher:
    def __init__(self): self.detector = types.SimpleNamespace(reset=lambda: sleeps.append('reset')); self.n = 0
    def step(self, now):
        self.n += 1
        if self.n == 1: raise OSError('missing')
        if self.n == 2: return None
        raise StopIteration
old_watcher, old_time, old_sleep = camera.Watcher, camera.time, camera.time.sleep
camera.Watcher = FakeWatcher
camera.time = types.SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda n: sleeps.append(n))
try:
    camera.buttons()
except StopIteration:
    pass
else:
    raise AssertionError('buttons loop did not stop')
finally:
    camera.Watcher, camera.time = old_watcher, old_time
assert sleeps == ['reset', .025, .025, .025], sleeps
print('camera watcher: ok')
