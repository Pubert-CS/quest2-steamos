#!/usr/bin/env python3
"""desk-454: the refresh rate (vrhz) as q2vrtest applies it, with a make-believe q2kms, and the shape check of the menu's windows."""
import ctypes, os, re, shutil, subprocess, tempfile
from pathlib import Path
init = (Path(__file__).parents[1] / 'image/src/init/init').read_text(encoding='utf-8')
cut = lambda a, b: init[init.index(a):init.index(b, init.index(a))]
switch = cut('VRHZ=$(cat /var/lib/q2/vrhz', '# desk-377: vrhz 72') + cut('PANELHZ=90\n', '# desk-407') + cut('if [ "$VRHZ" != 90 ]', 'PHOTON=$(cat')
default = cut('PDEFAULT=65\n', 'PSCALE=')

def run(asked, offers):
    with tempfile.TemporaryDirectory() as t:
        t = t.replace(os.sep, '/')
        for d in ('var/lib/q2', 'run', 'cfg'): os.makedirs(t + '/' + d)
        Path(t, 'run/q2kms.ready').touch(); Path(t, 'run/q2kms.scale').write_text('1'); Path(t, 'cfg/steamvr.vrsettings').write_text('{"a": 1, "preferredRefreshRate": 72, "b": 2}\n', newline='\n')
        if asked: Path(t, 'var/lib/q2/vrhz').write_text(asked + '\n', newline='\n')
        body = re.sub(r'(?<![\w"])/(run|var|sys)/', t + r'/\1/', switch + default).replace('[ -S ', '[ -e ')
        s = 'q2kms() { case " %s " in *" $2 "*) echo "OK $2";; *) echo "ERR no $2 Hz mode"; return 1;; esac; }\nL() { echo "log: $*" >&2; }\nCFG=%s/cfg; PREFHZ=72; DPPM=0; LEFT_LOWER=1\n' % (offers, t)
        r = subprocess.run(['sh', '-c', s + body + '\necho "$VRHZ $PANELHZ $PDEF $PDEFAULT $(cat %s/run/q2vrhz)"' % t], capture_output=True, text=True)
        assert not r.returncode, r.stderr
        return r.stdout.split(), Path(t, 'cfg/steamvr.vrsettings').read_text(), r.stderr
if shutil.which('sh'):
    usual = '60 72 80 90'
    for asked, offers, want in ((None, usual, '72 72 32 80 72'), ('60', usual, '60 60 35 80 60'), ('72', usual, '72 72 32 80 72'), ('90', usual, '90 90 27 65 90'),
                                ('45', usual, '45 90 27 65 45'), ('120', usual, '90 90 27 65 90'), ('120', usual + ' 120', '120 120 24 65 120'), ('60', '', '90 90 27 65 90')):
        got, conf, log = run(asked, offers); assert got == want.split(), (asked, offers, got)
        assert conf == '{"a": 1, "preferredRefreshRate": %s, "b": 2}\n' % got[0], conf             # SteamVR is told what the screen really does
        assert ('staying at 90' in log) == (asked in ('60', '120') and asked not in offers.split()), log
    print('ok: 60, 72, 90 and 120 Hz; 90 when the screen refuses')

# the menu's windows: one line per change, and which shapes do not fit
said = []; win = {'v': (1920, 1080, 1920, 1080, 0, 0, 1, 1)}
def ovl(i, res, *args):
    def tex(h, w, t): w._obj.value, t._obj.value = win['v'][:2]; return 0
    def mouse(h, m): m[0], m[1] = win['v'][2:4]; return 0
    def part(h, b): b[0], b[1], b[2], b[3] = win['v'][4:]; return 0
    def wide(h, x): x._obj.value = 2.5; return 0
    return {66: tex, 51: mouse, 31: part, 23: wide}[i]
def find(key, h): h._obj.value = 7 * key.endswith(b'.main'); return 0 if h._obj.value else 12
g = dict(ctypes=ctypes, u64=ctypes.c_uint64, u32=ctypes.c_uint32, i32=ctypes.c_int, flt=ctypes.c_float, ovl=ovl, find=find, log=said.append, STEAM_KEYS=(b'valve.steam.gamepadui.main', b'x'))
exec(cut('class Shapes:', 'shapes = Shapes()'), g); s = g['Shapes']()
for i, (v, lines, bad) in enumerate((((1920, 1080, 1920, 1080, 0, 0, 1, 1), 1, 0), ((1920, 1080, 1920, 1080, 0, 0, 1, 1), 1, 0), ((1280, 720, 1920, 1080, 0, 0, 1, 1), 2, 0),
                                    ((1920, 1080, 1280, 1080, 0, 0, 1, 1), 3, 1), ((2048, 2048, 1024, 512, 0, 1, .5, .75), 4, 1), ((800, 600, 1, 1, 0, 0, 1, 1), 5, 1))):
    win['v'] = v; s.step(10.0 + i); assert len(said) == lines and sum('SQUISHED' in x for x in said) == bad, said
s.step(15.1); win['v'] = (5, 5, 5, 5, 0, 0, 1, 1); s.step(15.2); assert len(said) == 5, 'twice a second at most'
print('ok: the menu\'s shape is written down')
