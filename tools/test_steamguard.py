#!/usr/bin/env python3
"""tools/q2apps/steamguard.py on a /proc like the headset's (no task/TID/children files)."""
import importlib.util, pathlib, tempfile
root = pathlib.Path(__file__).resolve().parent.parent
sp = importlib.util.spec_from_file_location('steamguard', root / 'tools/q2apps/steamguard.py')
g = importlib.util.module_from_spec(sp); sp.loader.exec_module(g)
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t); g.P = t / 'proc'; g.LOG = t / 'log'
    def proc(pid, ppid, st='S'):
        d = g.P / str(pid); (d / 'task' / str(pid)).mkdir(parents=True, exist_ok=True)
        (d / 'stat').write_text('%d (gamescope (x) y) %s %d 1 1' % (pid, st, ppid)); return d
    w = proc(50, 1); proc(7, 1); (g.P / 'self').mkdir()
    g.candidates = lambda: [(w, '99')]
    real = g.Path
    class FakePath:                               # /tmp/q2steam-stopping absent, /tmp/q2vr/pid there
        def __new__(cls, p): return real(t / 'stop' if 'stopping' in p else t)
    g.Path = FakePath
    done, launch = b'Primary child shut down!', b'Steam Client launched with:'
    for log, want in ((b'', False), (launch, False), (launch + done, True), (done + launch, False), (done + b'Starting headless backend', False)):
        g.LOG.write_bytes(log); assert bool(g.abandoned()) == want, log
    g.LOG.write_bytes(done)
    c = proc(51, 50); assert not g.abandoned()                 # Steam is still its child
    proc(51, 50, 'Z'); assert g.abandoned() == (w, '99')       # only a dead one left
    g.candidates = lambda: []; assert not g.abandoned()
    g.candidates = lambda: [(w, '99')]; (t / 'stop').touch(); assert not g.abandoned()
print('steamguard: ok')
