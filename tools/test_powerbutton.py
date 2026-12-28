#!/usr/bin/env python3
"""tools/q2apps/buttons.py: a tap sleeps through q2sleep and never through the kernel's suspend."""
import importlib.util, pathlib, sys, types
root = pathlib.Path(__file__).resolve().parent.parent
try: import pwd
except ImportError: sys.modules['pwd'] = types.ModuleType('pwd')
sp = importlib.util.spec_from_file_location('buttons', root / 'tools/q2apps/buttons.py')
w = importlib.util.module_from_spec(sp); sp.loader.exec_module(w)
sys.dont_write_bytecode = True
b = w.load(str(root / 'image/src/prof/q2buttons')); ran = []; sent = []
w.subprocess = types.SimpleNamespace(run=lambda c, **k: ran.append(c) or types.SimpleNamespace(returncode=0, stderr=''))
b.bg = lambda f, *a: f(*a); b.ui = lambda: []; b.menu = sent.append
k = b.Keys(); assert k.feed(116, 1, 0, False) == []
for a in k.feed(116, 0, .1, False): b.act(a)
assert len(ran) == 1 and ran[0][-2:] == [w.SLEEP, 'standby'] and 'suspend' not in ran[0], ran
b.vr_up = lambda: False; b.act('dash'); assert not sent
b.vr_up = lambda: True; b.act('dash'); assert sent == ['dash'] and len(ran) == 1
print('powerbutton: ok')
