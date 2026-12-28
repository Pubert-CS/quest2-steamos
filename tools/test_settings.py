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
# the page offers exactly what may be written
rows = re.findall(r"\('(\w+)','[^']*','[^']*',\((\(.*?\))\),", (A / 'questui.py').read_text(encoding='utf-8'))
assert {k: set(re.findall(r"\('([^']*)',", c)) for k, c in rows} == {k: set(x) for k, x in s.ALLOWED.items()}, rows
from types import SimpleNamespace
def exercise(states, expected):
    pending = iter(states)
    commands = []
    def run(argv, **kw):
        commands.append(argv[1])
        return SimpleNamespace(stdout=next(pending) if argv[1]=='status' else '')
    s.sp = SimpleNamespace(run=run)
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
