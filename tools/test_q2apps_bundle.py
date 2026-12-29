#!/usr/bin/env python3
"""The boot-image q2apps bundle: deterministic, complete for its services, and importable after clean staging."""
import importlib.util, io, os, re, subprocess, sys, tarfile, tempfile
from pathlib import Path

R = Path(__file__).resolve().parent.parent
s = importlib.util.spec_from_file_location('q2apps_bundle', R / 'tools/q2apps_bundle.py')
B = importlib.util.module_from_spec(s); s.loader.exec_module(B)
raw = B.bundle(); assert raw == B.bundle(), 'bundle is not deterministic'

names = {}
with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as t:
    for m in t:
        assert not m.name.startswith('/') and '..' not in Path(m.name).parts
        names[m.name] = t.extractfile(m).read() if m.isfile() else b''

required = {
    'q2apps/panel.py', 'q2apps/questui.py', 'q2apps/camera.py', 'q2apps/capture_bindings.py',
    'q2apps/q2-panel.service', 'q2apps/q2-touch-tools.service', 'q2apps/q2-scanout.service',
    'q2apps/q2-settings.path', 'q2apps/q2-settings.service', 'q2apps/q2-apk.path', 'q2apps/q2-apk.service',
    'q2apps/libq2tex.so', 'q2apps/libXrApiLayer_Q2_quest.so', 'q2apps/XrApiLayer_Q2_quest.json',
}
assert required <= set(names), sorted(required - set(names))

# Every service in the bundle must have all its /usr/lib/q2apps (formerly /opt/q2apps) paths in the bundle.
for name, data in names.items():
    if name.endswith(('.service', '.path')):
        text = data.decode().replace('/opt/q2apps', '/usr/lib/q2apps')
        for f in re.findall(r'/usr/lib/q2apps/([A-Za-z0-9_.-]+)', text):
            assert 'q2apps/' + f in names, (name, f)

# Clean staging: unpack outside the repository and import the consumers with only the staged files.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as t:
        for m in t:
            p = td / m.name
            if m.isdir(): p.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(t.extractfile(m).read())
    stage = td / 'q2apps'
    script = r'''
import os, sys, types
stage = os.path.realpath(os.getcwd())
assert os.path.basename(stage) == 'q2apps', stage
assert not any('steam-os' in p.lower() or (p and os.path.realpath(p).startswith(os.path.dirname(stage))) and os.path.basename(p) != 'q2apps' for p in sys.path), sys.path
if 'fcntl' not in sys.modules:
    try:
        import fcntl
    except ImportError:
        sys.modules['fcntl'] = types.ModuleType('fcntl')   # Windows test host; camera.py imports it at module level
cairo = types.ModuleType('cairo')
cairo.Context = object; cairo.ImageSurface = object; cairo.FORMAT_ARGB32 = 0
sys.modules['cairo'] = cairo
import capture_bindings as cb, camera, questui, panel
for m in (cb, camera, questui, panel):
    assert os.path.dirname(os.path.realpath(m.__file__)) == stage, m.__file__
assert camera.cb is cb and questui.cb is cb and panel.camera is camera
assert hasattr(camera, 'Watcher') and hasattr(questui, 'Panel') and hasattr(panel, 'Overlay')
print('staged import ok')
'''
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
    r = subprocess.run([sys.executable, '-B', '-c', script], cwd=stage, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'staged import ok' in r.stdout
print('q2apps bundle: ok')
