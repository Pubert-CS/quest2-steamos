#!/usr/bin/env python3
"""tools/q2apps/runtime.py: replaces only the known old files, with only the right new ones, which are in this repo."""
import hashlib, importlib.util, pathlib, tempfile
root = pathlib.Path(__file__).resolve().parent.parent
sp = importlib.util.spec_from_file_location('runtime', root / 'tools/q2apps/runtime.py')
rt = importlib.util.module_from_spec(sp); sp.loader.exec_module(rt)
h = lambda b: hashlib.sha256(b).hexdigest()
for n, (_, new) in rt.FILES.items(): assert h((root / 'image/prebuilt' / n).read_bytes()) == new, n
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t); s, d = t / 's', t / 'd'; s.mkdir(); (d / 'island').mkdir(parents=True)
    f = {'a.so': (h(b'old'), h(b'new')), 'island/b': (h(b'old'), h(b'new')), 'gone': (h(b'old'), h(b'new'))}
    (s / 'a.so').write_bytes(b'new'); (s / 'b').write_bytes(b'cut off')
    (d / 'a.so').write_bytes(b'old'); (d / 'island/b').write_bytes(b'old')
    assert rt.install(s, d, f) == ['a.so'] and (d / 'a.so').read_bytes() == b'new' and (d / 'island/b').read_bytes() == b'old'
    assert rt.install(s, d, f) == []
    (s / 'b').write_bytes(b'new'); (d / 'island/b').write_bytes(b'someone else')
    assert rt.install(s, d, f) == [] and (d / 'island/b').read_bytes() == b'someone else'
print('runtime: ok')
