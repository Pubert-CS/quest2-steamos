#!/usr/bin/env python3
"""The boot-image q2apps bundle: deterministic, complete for its services, and importable after clean staging."""
import importlib.util, io, os, re, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path

R = Path(__file__).resolve().parent.parent
s = importlib.util.spec_from_file_location('q2apps_bundle', R / 'tools/q2apps_bundle.py')
B = importlib.util.module_from_spec(s); s.loader.exec_module(B)
raw = B.bundle(); assert raw == B.bundle(), 'bundle is not deterministic'
assert B.adds()['usr/share/q2vr/q2apps.tar.gz'] == (raw, 0o100644)

names = {}; modes = {}
with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as t:
    for m in t:
        assert not m.name.startswith('/') and '..' not in Path(m.name).parts
        names[m.name] = t.extractfile(m).read() if m.isfile() else b''
        modes[m.name] = m.mode

required = {
    'q2apps/panel.py', 'q2apps/questui.py', 'q2apps/camera.py', 'q2apps/capture_bindings.py',
    'q2apps/pose_wait.py', 'q2apps/q2-vr-pose-wait.conf',
    'q2apps/q2-panel.service', 'q2apps/q2-touch-tools.service', 'q2apps/q2-scanout.service',
    'q2apps/q2-settings.path', 'q2apps/q2-settings.service', 'q2apps/q2-apk.path', 'q2apps/q2-apk.service',
    'q2apps/libq2tex.so', 'q2apps/libXrApiLayer_Q2_quest.so', 'q2apps/XrApiLayer_Q2_quest.json',
}
assert required <= set(names), sorted(required - set(names))
assert modes['q2apps/pose_wait.py'] == 0o755 and modes['q2apps/q2-vr-pose-wait.conf'] == 0o644

# Every service in the bundle must have all its /usr/lib/q2apps (formerly /opt/q2apps) paths in the bundle.
for name, data in names.items():
    if name.endswith(('.service', '.path')):
        text = data.decode().replace('/opt/q2apps', '/usr/lib/q2apps')
        for f in re.findall(r'/usr/lib/q2apps/([A-Za-z0-9_.-]+)', text):
            assert 'q2apps/' + f in names, (name, f)

# PBR wiring: build.sh packs the bundle into the boot image, repack-init does the same for release images,
# package_main_210 adds it via adds(), and init unpacks it to /usr/lib/q2apps and enables only capture services.
build = (R / 'image/build.sh').read_text(encoding='utf-8')
assert 'python3 ../tools/q2apps_bundle.py out/q2apps.tar.gz' in build
assert '--file out/q2apps.tar.gz:usr/share/q2vr/q2apps.tar.gz:644' in build

workflow = (R / '.github/workflows/repack-init.yml').read_text(encoding='utf-8')
for required_line in ('tools/q2apps/**', 'tools/q2apps_bundle.py', 'tools/test_q2apps_bundle.py',
                      'python3 tools/q2apps_bundle.py base/q2apps.tar.gz',
                      'python3 -B tools/test_q2apps_bundle.py',
                      '--add "usr/share/q2vr/q2apps.tar.gz=base/q2apps.tar.gz"'):
    assert required_line in workflow, required_line

packer = (R / 'tools/package_main_210.py').read_text(encoding='utf-8')
assert 'import q2apps_bundle' in packer and '**q2apps_bundle.adds()' in packer

init = (R / 'image/src/init/init').read_text(encoding='utf-8')
assert 'A=$NR/usr/lib/q2apps' in init
assert 'tar -xzf "$Q2A" -C "$T"' in init
assert "sed 's#/opt/q2apps#/usr/lib/q2apps#g'" in init
assert '[ ! -e $NR/opt/q2apps/panel.py ]' in init
capture_units = ('q2-panel.service', 'q2-touch-tools.service', 'q2-scanout.service')
assert 'for u in %s; do' % ' '.join(capture_units) in init
assert 'for u in q2-touch-tools.service q2-scanout.service; do' in init   # q2-panel starts with SteamVR
assert 'systemctl start --no-block q2-panel.service' in init
assert 'systemctl stop --no-block q2-panel.service' in init
# Pose-wait drop-in: bundled, installed only for normal PBR autostart, PBR-owned copies retired, user copies kept.
assert 'pose_wait.py' in (R / 'tools/q2apps_bundle.py').read_text(encoding='utf-8')
assert 'q2-vr-pose-wait.conf' in (R / 'tools/q2apps_bundle.py').read_text(encoding='utf-8')
for s in ('Q2VR_P=$Q2VR_D/q2-vr-pose-wait.conf', 'retire_pbr_pose_wait', 'cp "$A/q2-vr-pose-wait.conf" "$Q2VR_P"',
          'kept existing q2-vr pose-wait drop-in (not overwritten)', 'q2apps pose-wait drop-in skipped (manual/disabled autostart)'):
    assert s in init, s
# Steam's autostart wait covers the pose-wait drop-in's up-to-80 s ExecStartPre before q2vrd writes /tmp/q2vr/state.
steam_run = init.split('cat > /tmp/q2steam-run.sh <<RUN\n', 1)[1].split('\nRUN\n', 1)[0]
assert 'w -lt 90' in steam_run and 'w -lt 240' in steam_run and 'w -lt 60' not in steam_run
assert 'pose-wait drop-in' in steam_run
for privileged in ('q2-settings.path', 'q2-settings.service', 'q2-apk.path', 'q2-apk.service', 'q2update', 'q2haptics'):
    assert privileged not in init, privileged

# Clean staging: unpack outside the repository and import the consumers with only the staged files.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as t:
        for m in t:
            p = td / m.name
            if m.isdir(): p.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(t.extractfile(m).read())
    # The init-installed service rewrite leaves no /opt/q2apps paths and every referenced /usr/lib/q2apps file staged.
    for unit in capture_units:
        text = (td / 'q2apps' / unit).read_text(encoding='utf-8').replace('/opt/q2apps', '/usr/lib/q2apps')
        assert '/opt/q2apps' not in text, unit
        for target in re.findall(r'/usr/lib/q2apps/([A-Za-z0-9_.-]+)', text):
            assert (td / 'q2apps' / target).is_file(), (unit, target)
    (td / 'usr/lib').mkdir(parents=True)
    (td / 'q2apps').rename(td / 'usr/lib/q2apps')
    td = td / 'usr/lib/q2apps'
    stage = td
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

# Capture install/retirement block from init, run unmodified against a disposable fake root.
sh = shutil.which('sh') or next((p for p in (r'C:\Program Files\Git\bin\sh.exe',
      r'C:\Program Files\Git\usr\bin\sh.exe') if os.path.exists(p)), None)
assert sh, 'sh is needed to run the init q2apps install block'
block = init[init.index('# PBR capture controls:'):init.index('# old test outputs that are no longer written')]
env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
env.update(NR='root', Q2APPS_BUNDLE='bundle.tar.gz', MSYS='winsymlinks:sys')

PRELUDE = ('log() { echo "q2-init: $*"; }\n'
           'getarg() { for w in $Q2_CMDLINE; do case "$w" in "$1="*) echo "${w#*=}"; return 0;; esac; done; return 1; }\n')

def run_block(td, cmdline=''):
    r = subprocess.run([sh, '-c', PRELUDE + block], cwd=td, env=dict(env, Q2_CMDLINE=cmdline),
                       capture_output=True, text=True, errors='replace')
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout

def link_target(td, rel):
    r = subprocess.run([sh, '-c', 'if [ -L "$1" ]; then readlink "$1"; else echo NOTLINK; fi', '_', rel],
                       cwd=td, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()

with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    root = td / 'root'; A = root / 'usr/lib/q2apps'; W = root / 'etc/systemd/system'
    wants = W / 'multi-user.target.wants'; custom_panel = root / 'opt/q2apps/panel.py'
    dropin = W / 'q2-vr.service.d/q2-vr-pose-wait.conf'
    pose_conf = names['q2apps/q2-vr-pose-wait.conf']
    (root / 'usr/lib').mkdir(parents=True); wants.mkdir(parents=True)
    (td / 'bundle.tar.gz').write_bytes(raw)
    expected_units = {u: names['q2apps/' + u].decode().replace('/opt/q2apps', '/usr/lib/q2apps') for u in capture_units}
    enabled = ('q2-touch-tools.service', 'q2-scanout.service')

    # Fresh standard install writes the capture units, two enable links and the pose-wait drop-in.
    out = run_block(td)
    assert 'installed PBR capture services' in out
    assert 'installed PBR q2-vr pose-wait drop-in' in out, out
    assert (A / 'panel.py').read_bytes() == names['q2apps/panel.py']
    assert (A / 'pose_wait.py').read_bytes() == names['q2apps/pose_wait.py']
    assert (A / 'q2-vr-pose-wait.conf').read_bytes() == pose_conf
    assert dropin.read_bytes() == pose_conf
    assert (A / '.src.tar.gz').read_bytes() == raw
    for u in capture_units:
        assert (W / u).read_text(encoding='utf-8') == expected_units[u], u
    for u in enabled:
        assert link_target(td, 'root/etc/systemd/system/multi-user.target.wants/' + u) == '../' + u

    # A failed extraction leaves the previous working install, units, links, drop-in and source marker intact.
    (td / 'bundle.tar.gz').write_bytes(b'not a gzip bundle')
    out = run_block(td)
    assert 'unpacking q2apps.tar.gz FAILED' in out, out
    assert (A / 'panel.py').read_bytes() == names['q2apps/panel.py']
    assert (A / '.src.tar.gz').read_bytes() == raw
    assert dropin.read_bytes() == pose_conf
    for u in capture_units:
        assert (W / u).read_text(encoding='utf-8') == expected_units[u], u
    for u in enabled:
        assert link_target(td, 'root/etc/systemd/system/multi-user.target.wants/' + u) == '../' + u
    assert not (root / 'usr/lib/.q2apps.stage').exists() and not (root / 'usr/lib/.q2apps.prev').exists()

    # Standard -> custom: the prior PBR units, links and pose-wait drop-in are retired, custom /opt/q2apps is untouched; repeat is stable.
    (td / 'bundle.tar.gz').write_bytes(raw)
    custom_panel.parent.mkdir(parents=True); custom_panel.write_bytes(b'# custom panel\n')
    for attempt in range(2):
        out = run_block(td)
        assert 'q2apps capture services skipped (/opt/q2apps custom install present)' in out, out
        assert all(not (W / u).exists() for u in capture_units), [u for u in capture_units if (W / u).exists()]
        assert all(not (wants / u).exists() for u in enabled), [u for u in enabled if (wants / u).exists()]
        assert custom_panel.read_bytes() == b'# custom panel\n'
        assert not dropin.exists() and not dropin.parent.exists()
        if attempt == 0:
            for u in capture_units:
                assert ('retired PBR unit ' + u) in out, out
            assert 'retired PBR q2-vr pose-wait drop-in' in out, out

    # Edited/custom units (even one that still mentions /usr/lib/q2apps) and their links stay; untouched PBR ones go.
    custom_panel.unlink()
    out = run_block(td)
    assert 'installed PBR capture services' in out
    edited = expected_units['q2-touch-tools.service'] + '# local edit\n'
    (W / 'q2-touch-tools.service').write_bytes(edited.encode())
    assert link_target(td, 'root/etc/systemd/system/multi-user.target.wants/q2-touch-tools.service') == '../q2-touch-tools.service'
    custom_panel.parent.mkdir(parents=True, exist_ok=True); custom_panel.write_bytes(b'# custom panel\n')
    for attempt in range(2):
        out = run_block(td)
        if attempt == 0:
            assert 'retired PBR unit q2-panel.service' in out and 'retired PBR unit q2-scanout.service' in out, out
        assert 'retired PBR unit q2-touch-tools.service' not in out, out
        assert (W / 'q2-touch-tools.service').read_text(encoding='utf-8') == edited
        assert link_target(td, 'root/etc/systemd/system/multi-user.target.wants/q2-touch-tools.service') == '../q2-touch-tools.service'
        assert not (W / 'q2-panel.service').exists() and not (W / 'q2-scanout.service').exists()
        assert not (wants / 'q2-scanout.service').exists()

# Pose-wait drop-in modes: user drop-ins are never overwritten; custom installs, manual/disabled modes retire only PBR's copy.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    root = td / 'root'; A = root / 'usr/lib/q2apps'; W = root / 'etc/systemd/system'
    dropin = W / 'q2-vr.service.d/q2-vr-pose-wait.conf'; other = dropin.parent / 'extra.conf'
    custom_panel = root / 'opt/q2apps/panel.py'
    (root / 'usr/lib').mkdir(parents=True); (W / 'multi-user.target.wants').mkdir(parents=True)
    (td / 'bundle.tar.gz').write_bytes(raw)
    pose_conf = names['q2apps/q2-vr-pose-wait.conf']

    out = run_block(td)
    assert dropin.read_bytes() == pose_conf and 'installed PBR q2-vr pose-wait drop-in' in out, out

    # A user's own drop-in with the same name is preserved; other drop-ins in that directory are not touched.
    user_dropin = b'# user q2-vr drop-in\n[Service]\nExecStartPre=/bin/true\n'
    dropin.write_bytes(user_dropin)
    other.write_bytes(b'# another user drop-in\n')
    out = run_block(td)
    assert 'kept existing q2-vr pose-wait drop-in (not overwritten)' in out, out
    assert 'installed PBR q2-vr pose-wait drop-in' not in out, out
    assert dropin.read_bytes() == user_dropin and other.read_bytes() == b'# another user drop-in\n'

    # A custom /opt/q2apps install also preserves user-modified drop-ins and unrelated files.
    custom_panel.parent.mkdir(parents=True); custom_panel.write_bytes(b'# custom panel\n')
    out = run_block(td)
    assert 'q2apps capture services skipped (/opt/q2apps custom install present)' in out, out
    assert dropin.read_bytes() == user_dropin and other.read_bytes() == b'# another user drop-in\n'
    assert 'retired PBR q2-vr pose-wait drop-in' not in out, out
    custom_panel.unlink()

    # Disabled/manual markers and cmdline switches remove only exact PBR drop-ins and skip installing a new one.
    for marker in (root / 'var/lib/q2/noautostart', root / 'var/lib/q2/novr', root / 'etc/q2-nosteam', root / 'var/lib/q2/kmstest'):
        marker.parent.mkdir(parents=True, exist_ok=True); marker.write_bytes(b'1\n')
        dropin.write_bytes(pose_conf)
        out = run_block(td)
        assert 'q2apps pose-wait drop-in skipped (manual/disabled autostart)' in out, (marker, out)
        assert 'retired PBR q2-vr pose-wait drop-in' in out, (marker, out)
        assert not dropin.exists(), marker
        assert other.read_bytes() == b'# another user drop-in\n'
        marker.unlink()

    for cmdline in ('q2_vrauto=0', 'q2_steam=0', 'q2_desktop=0', 'q2_kmstest=1'):
        dropin.write_bytes(pose_conf)
        out = run_block(td, cmdline)
        assert 'q2apps pose-wait drop-in skipped (manual/disabled autostart)' in out, (cmdline, out)
        assert not dropin.exists(), cmdline
        assert other.read_bytes() == b'# another user drop-in\n'

    # Back to normal PBR autostart: the PBR drop-in is installed again beside unrelated user files.
    out = run_block(td)
    assert 'installed PBR q2-vr pose-wait drop-in' in out, out
    assert dropin.read_bytes() == pose_conf
    assert other.read_bytes() == b'# another user drop-in\n'
    assert (A / 'pose_wait.py').read_bytes() == names['q2apps/pose_wait.py']

    # Custom install also leaves a user's own same-name drop-in alone.
    custom_panel.parent.mkdir(parents=True, exist_ok=True); custom_panel.write_bytes(b'# custom panel\n')
    dropin.write_bytes(user_dropin)
    out = run_block(td)
    assert dropin.read_bytes() == user_dropin

print('q2apps bundle: ok')
