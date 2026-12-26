#!/usr/bin/env python3
"""Checks q2buttons' button timing and LED colours and q2vrdash's power menu geometry on a PC, and that src/init/init
carries the same q2buttons text."""
import math, sys, types
from pathlib import Path
R = Path(__file__).resolve().parent.parent / 'image/src'
sys.modules.setdefault('pwd', types.ModuleType('pwd'))   # Windows has none; only main() uses it
src = (R / 'prof/q2buttons').read_text(encoding='utf-8')
q = {'__name__': 'q2buttons'}; exec(compile(src, 'q2buttons', 'exec'), q)
P, U, D = q['KEY_POWER'], q['KEY_VOLUP'], q['KEY_VOLDOWN']

def run(events, end, pointing=False, **kw):
    """events: (time, key, value); polls every 50 ms like the daemon.  Returns [(time, action)]."""
    k = q['Keys'](**kw); out = []; ev = sorted(events, key=lambda e: e[0]); t = 0.0
    while t <= end:
        while ev and ev[0][0] <= t: e = ev.pop(0); out += [(round(t, 2), a) for a in k.feed(e[1], e[2], t, pointing)]
        out += [(round(t, 2), a) for a in k.tick(t)]; t += 0.05
    return out
names = lambda r: [a for _, a in r]

assert names(run([(0, P, 1), (.3, P, 0)], 12)) == ['tap']
assert names(run([(0, P, 1), (3, P, 0)], 12)) == ['menu'], 'letting go after the menu opened must not also sleep'
r = run([(0, P, 1), (15, P, 0)], 16)
assert names(r) == ['menu', 'force', 'off'] and 2 <= r[0][0] <= 2.1 and 8 <= r[1][0] <= 8.1 and r[2][0] < 9.4, r
r = run([(0, P, 1), (8.4, P, 0)], 12); assert names(r) == ['menu', 'force', 'off'] and r[2][0] < 8.5, 'off as soon as the button is let go'
assert names(run([(0, P, 1)], 6.5, force_s=6)) == ['menu', 'force']
assert names(run([(0, P, 0)], 12)) == [], 'release of the press that switched the headset on'
assert names(run([(0, P, 1), (.2, P, 2), (.4, P, 0)], 12)) == ['tap'], 'kernel key repeat is ignored'
assert names(run([(0, U, 1), (.1, U, 0)], 2)) == ['vol+'] and names(run([(0, D, 1), (.1, D, 0)], 2)) == ['vol-']
r = names(run([(0, U, 1), (1.02, U, 0)], 3)); assert 4 <= len(r) <= 6 and set(r) == {'vol+'}, r
assert names(run([(0, U, 1), (.1, U, 0), (1, D, 1), (1.1, D, 0)], 3, True)) == ['click', 'click']
r = names(run([(0, D, 1), (1.02, D, 0)], 3, True)); assert r and set(r) == {'vol-'}, 'holding while pointing = volume, no click'
for pt in (False, True):
    r = names(run([(0, U, 1), (.1, D, 1), (3, U, 0), (3.1, D, 0)], 5, pt)); assert r.count('pc') == 1 and 'click' not in r and len(r) <= 2, r
assert 'pc' not in names(run([(0, U, 1), (.1, D, 1), (1, U, 0), (1.1, D, 0)], 5))
c = q['led_color']
assert c(50, 'Charging') == (255, 70, 0) and c(95, 'Charging') == c(100, 'Full') == (0, 255, 0)
assert c(10, 'Discharging') == c(5, 'Charging') == (255, 0, 0) and c(50, 'Discharging') == c(95, 'Discharging') == (0, 0, 0)

init = (R / 'init/init').read_text(encoding='utf-8')
body = init.split("<<'Q2BUTTONS'\n", 1)[1].split('\nQ2BUTTONS\n', 1)[0] + '\n'
assert body == src, 'src/init/init and src/prof/q2buttons differ'

# power menu: wherever the head looks when it opens, looking at a tile's centre picks that tile
dash = init.split("<<'Q2VRDASH_EOF'\n", 1)[1].split('\nQ2VRDASH_EOF\n', 1)[0]
compile(dash, 'q2vrdash', 'exec')
m = {}; exec(dash.split('# ---- desk-430: power menu and centre dot\n', 1)[1].split('# menu-math end', 1)[0], m)
def head(yaw, pitch, roll, pos):
    cy, sy, cp, sp, cr, sr = (f(a) for a in (yaw, pitch, roll) for f in (math.cos, math.sin))
    x, y, z = (cy, 0, -sy), (sy * sp, cp, cy * sp), (sy * cp, -sp, cy * cp)      # yaw about up, then pitch
    return m['matrix']([cr * a + sr * b for a, b in zip(x, y)], [cr * b - sr * a for a, b in zip(x, y)], z, pos)
for yaw in (0, 1, 2.5, -3):
    for pitch in (0, .6, -.9, 1.55):
        for roll in (0, .3):
            h = head(yaw, pitch, roll, (.4, 1.6, -2)); pose = m['menu_pose'](h); c = [m['column'](pose, i) for i in range(4)]
            for i in range(3):
                for j in range(3): assert abs(m['dot'](c[i], c[j]) - (i == j)) < 1e-9, 'not a rotation'
            assert m['dot'](m['cross'](c[0], c[1]), c[2]) > .99
            px = m['gaze_px'](h, pose); assert abs(px[0] - 600) < 1e-6 and abs(px[1] - 240) < 1e-6, px
            assert m['tile_at'](px) == 1
            for i in range(3):                       # turn the head to each tile, from a little further left
                at = m['column'](m['tile_pose'](pose, i), 3); eye = [a - .1 * b for a, b in zip(m['column'](h, 3), c[0])]
                z = m['norm']([e - a for e, a in zip(eye, at)]); x = m['norm'](m['cross'](c[1], z))
                assert m['tile_at'](m['gaze_px'](m['matrix'](x, m['cross'](z, x), z, eye), pose)) == i
            assert m['gaze_px'](m['matrix']([-a for a in c[0]], c[1], [-a for a in c[2]], m['column'](h, 3)), pose) is None, 'looking away'
assert abs(m['column'](m['menu_pose'](head(0, 0, .4, (0, 0, 0))), 0)[1]) < 1e-9, 'level although the head is tilted'
assert m['tile_at']((600, 60)) == -1 and m['tile_at']((410, 200)) == -1 and m['tile_at']((900, 400)) == 2
print('ok')
