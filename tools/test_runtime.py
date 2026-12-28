#!/usr/bin/env python3
"""tools/q2apps/runtime.py: replaces only the known old files, with only the right new ones, which are in this repo."""
import hashlib, importlib.util, pathlib, tempfile
root = pathlib.Path(__file__).resolve().parent.parent
sp = importlib.util.spec_from_file_location('runtime', root / 'tools/q2apps/runtime.py')
rt = importlib.util.module_from_spec(sp); sp.loader.exec_module(rt)
h = lambda b: hashlib.sha256(b).hexdigest()
dash = (root / 'image/src/init/init').read_bytes().split(b"<<'Q2VRDASH_EOF'\n", 1)[1].split(b'Q2VRDASH_EOF', 1)[0]
assert h(dash) == rt.DASHBOARD['q2vrdash'][1]
for n, (_, new) in rt.FILES.items(): assert h((root / 'image/prebuilt' / n).read_bytes()) == new, n
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t); s, d = t / 's', t / 'd'; s.mkdir(); (d / 'island').mkdir(parents=True)
    f = {'a.so': (h(b'old'), h(b'new')), 'island/b': (h(b'old'), h(b'new')), 'gone': (h(b'old'), h(b'new'))}
    (s / 'a.so').write_bytes(b'new'); (s / 'b').write_bytes(b'cut off')
    (d / 'a.so').write_bytes(b'old'); (d / 'island/b').write_bytes(b'old')
    assert rt.install(s, d, f) == [] and (d / 'a.so').read_bytes() == b'old', 'half of a pair'
    del f['gone']
    assert rt.install(s, d, f) == [] and (d / 'a.so').read_bytes() == b'old', 'one replacement is broken'
    (s / 'b').write_bytes(b'new')
    assert rt.install(s, d, f) == ['a.so', 'island/b'] and (d / 'a.so').read_bytes() == (d / 'island/b').read_bytes() == b'new'
    assert rt.install(s, d, f) == []
    (d / 'a.so').write_bytes(b'old')
    (s / 'b').write_bytes(b'new'); (d / 'island/b').write_bytes(b'someone else')
    assert rt.install(s, d, f) == [] and (d / 'island/b').read_bytes() == b'someone else'
    # games on the older input system, and the left X/Y
    v = t / 'vr'; (v / 'bin/linuxarm64').mkdir(parents=True); (v / 'resources/config').mkdir(parents=True)
    assert rt.legacy_input(v) is False
    (v / 'resources/config/legacy_actions.json').write_text('{}')
    try: (t / 'l').symlink_to('x')
    except OSError: print('skipped: link (not allowed here)')
    else: assert rt.legacy_input(v) and (v / 'bin/linuxarm64/config/legacy_actions.json').is_file() and not rt.legacy_input(v)
    init = (root / 'image/src/init/init').read_text(encoding='utf-8')
    body = init[init.index("    src = {'a': 'a', 'x': 'a'"):init.index("    model = ''\n", init.index("    src = {'a': 'a', 'x': 'a'"))]
    q = t / 'q2vrtest'; new = body.split(rt.STICK)[1].split('    for path, d in')[0]
    q.write_text(body.replace(new, '')); assert rt.buttons(q) and not rt.buttons(q)
    side = lambda s: {'type': 'button', 'side': s, 'click': True}
    frame = {'/input/a': side('right'), '/input/b': side('right'), '/input/x': side('right'), '/input/y': side('right'),
             '/input/dpad_down': side('left'), '/input/dpad_left': side('left'), '/input/dpad_up': side('left')}
    touch = {'/input/' + n: side('left' if n in 'xy' else 'right') for n in 'abxy'}
    for text in (body, q.read_text()):
        for prof, want in ((frame, {'a/click=ac', 'b/click=bc', 'dpad_down/click=ac', 'dpad_left/click=bc'}),
                           (touch, {'a/click=ac', 'b/click=bc', 'x/click=ac', 'y/click=bc'})):
            ns = {'j': {'input_source': prof}, 'prof': '', 'print': lambda *a: None}
            exec('if 1:\n' + text, ns); assert set(ns['comps']) == {'/input/' + w for w in want}, ns['comps']
print('runtime: ok')
# standby after 60 s instead of 5: once, in the older image's script; the current init has it already
import tempfile as _t; from pathlib import Path
_f = Path(_t.mkdtemp()) / 'q2vrtest'; _i = (Path(__file__).resolve().parent.parent / 'image/src/init/init').read_text(encoding='utf-8')
import importlib.util as _u
_s = _u.spec_from_file_location('rt', Path(__file__).resolve().parent / 'q2apps/runtime.py'); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
_f.write_text('a\n' + _m.STILL + '\nb\n'); assert _m.standby(_f) and _f.read_text() == 'a\n' + _m.STILL60 + '\nb\n' and not _m.standby(_f)
assert _i.count(_m.STILL60) == 1 and _m.STILL not in _i
print('standby time: ok')
# a crash of SteamVR must not block the headset driver for good
_f.write_text('a\n' + _m.KEPT + 'b\n'); assert _m.safe_mode(_f) and not _m.safe_mode(_f)
assert "k != 'blocked_by_safe_mode'" in _f.read_text() and "k != 'blocked_by_safe_mode'" in _i and _m.KEPT not in _i
_g = {}; exec('def f(old, new):\n    kept = 0\n    for sec, vals in old.items():\n        tgt = new.setdefault(sec, {})\n        for k, v in vals.items():\n    ' + _f.read_text().split('\n')[1] + '\n    return new', _g)
assert _g['f']({'d': {'blocked_by_safe_mode': True, 'x': 1, 'y': 2}}, {'d': {'y': 3}}) == {'d': {'x': 1, 'y': 3}}
print('safe mode: ok')
# the real speaker instead of the silent output: in the older image's script; the current init has the same lines
_f.write_text('a\n' + rt.SINK + '\nb\n'); assert rt.speaker(_f) and _f.read_text() == 'a\n' + rt.SPEAKER + rt.SINK + '\nb\n' and not rt.speaker(_f)
_init = (root / 'image/src/init/init').read_text(encoding='utf-8', errors='replace'); assert rt.SPEAKER + rt.SINK in _init and rt.EARLY in _init and rt.WAIT not in _init
_f.write_text('a\n' + rt.OLDSPEAKER + rt.SINK + '\nb\n'); assert rt.speaker(_f) and _f.read_text() == 'a\n' + rt.SPEAKER + rt.SINK + '\nb\n'
_f.write_text('x ' + rt.WAIT + ' y'); assert rt.late(_f) and _f.read_text() == 'x ' + rt.EARLY + ' y' and not rt.late(_f)
print('speaker: ok')
# Android's sound service: its rule is written once
_c = _f.with_name('pulse') / 'a.conf'; assert rt.android_sound(_c) and 'Waydroid' in _c.read_text() and not rt.android_sound(_c)
print('android sound: ok')
