#!/usr/bin/env python3
"""tools/q2apps/settings.py (root): only the listed files get only the listed values; restart; the request is used up."""
import importlib.util, os, re, tempfile
from pathlib import Path
A = Path(__file__).resolve().parent / 'q2apps'
os.O_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0); os.O_NONBLOCK = getattr(os, 'O_NONBLOCK', 0)
sp = importlib.util.spec_from_file_location('s', A / 'settings.py'); s = importlib.util.module_from_spec(sp); sp.loader.exec_module(s)
restart = s.restart
d = Path(tempfile.mkdtemp()); q = d / 'req'; v = d / 'v'; v.mkdir(); calls = []; s.restart = lambda: calls.append(1)
def ask(t): q.write_text(t, newline='\n'); s.main(str(q), str(v)); assert not q.exists(); return {f.name: f.read_text() for f in v.iterdir()}
assert ask('panelscale 80\nledlevel 25\n') == {'panelscale': '80\n', 'ledlevel': '25\n'} and not calls
assert ask('panelscale 81\n../x 1\nsteamargs 1\nvrscale 0.7; id\nvrscale\nledlevel  5\n') == {'panelscale': '80\n', 'ledlevel': '25\n'}
ask('vrscale 0.85\nrestart now\n'); assert calls == [1] and (v / 'vrscale').read_text() == '0.85\n'
# the menu style also sets the controller model and SteamVR's own window buttons, and leaves nothing behind
s.CSS = d / 'systemui.css'; s.CSS.write_bytes(b'.a{color:red}\r\n\xe2\x80\xa6'); s.menu_css.__defaults__ = (s.CSS,); s.frame_models = lambda: None
ask('uistyle quest\n'); assert (v / 'ctlmodel').read_text() == 'oculus_quest2_controller_\n' and s.CSS.read_bytes().count(s.RULE) == 1
assert not s.menu_css('quest') and s.CSS.read_bytes().count(s.MARK) == 1
ask('uistyle steam\n'); assert (v / 'ctlmodel').read_text() == 'frame_controller_\n' and s.CSS.read_bytes() == b'.a{color:red}\r\n\xe2\x80\xa6'
# controllers on their own, or like the menus
ask('ctlstyle quest\n'); assert (v / 'ctlmodel').read_text() == 'oculus_quest2_controller_\n'
ask('uistyle steam\n'); assert (v / 'ctlmodel').read_text() == 'oculus_quest2_controller_\n'
ask('ctlstyle match\nxrmode oculus\n'); assert (v / 'ctlmodel').read_text() == 'frame_controller_\n' and (v / 'xrmode').read_text() == 'oculus\n'
# the page offers exactly what may be written
rows = re.findall(r"\('(\w+)','[^']*','[^']*',\((\(.*?\))\),", (A / 'questui.py').read_text(encoding='utf-8'))
assert {k: set(re.findall(r"\('([^']*)',", c)) for k, c in rows} == {k: set(x) for k, x in s.ALLOWED.items()}, rows
from types import SimpleNamespace
calls = []; gone = [0, 1]   # the launcher was still there at the first look
class R:
    def __init__(self, code): self.returncode = code
def fake(a, **k): calls.append(a[0]); return R(gone.pop(0) if a[0] == 'pgrep' else 0)
real, s.sp.run = s.sp.run, fake
s.steam_back(lambda _: None); assert calls == ['pgrep', 'pgrep', 'systemd-run']
calls.clear(); gone[:] = [0, 0, 0]; s.steam_back(lambda _: None); assert calls == ['pgrep'] * 3
s.sp.run = real
def exercise(states, expected):
    pending = iter(states)
    commands = []
    def run(argv, **kw):
        commands.append(argv[1])
        return SimpleNamespace(stdout=next(pending) if argv[1]=='status' else '')
    s.sp = SimpleNamespace(run=run)
    s.steam_back = lambda: None
    s.time = SimpleNamespace(sleep=lambda _: None)
    try: restart()
    except RuntimeError as exc: assert expected and expected in str(exc)
    else: assert not expected
    assert commands.count('start') == (0 if expected=='did not stop' else 1)
    assert next(pending, None) is None
exercise(['stopping','stopped','stopped','starting','running'], None)
exercise(['stopping'] * 90, 'did not stop')
exercise(['stopped'] * 121, 'did not reach running')
print('settings: ok')
