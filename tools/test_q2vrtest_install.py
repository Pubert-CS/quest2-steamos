#!/usr/bin/env python3
"""q2vrtest's Steam/SteamVR user-directory install: real shell payload in disposable roots.

Creates every missing user directory/file as the unprivileged target user (via runuser), never
with recursive chown, and leaves existing custom directories alone.  Then verifies a clean
~/.local/share/Steam can be unpacked into as the user (the actual headset failure was
CFG="$SD/config" being mkdir'd as root before q2steam unpacked into $SD).
"""
import io, json, os, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT = (ROOT / 'image/src/init/init').read_text(encoding='utf-8')
VRT = INIT.split("cat > $NR/usr/bin/q2vrtest <<'Q2VRT_EOF'\n", 1)[1].split('\nQ2VRT_EOF\n', 1)[0]

# No recursive chown in the whole q2vrtest payload, and no hardcoded steamos home for OpenXR.
assert 'chown -R' not in VRT and 'chown -h -R' not in VRT
assert '/home/steamos' not in VRT
# q2steam unpacks the Steam tarball as $U into $SD; the parent must remain writable by $U.
STEAM = INIT.split("cat > $NR/usr/bin/q2steam <<'Q2STEAM_EOF'\n", 1)[1].split('\nQ2STEAM_EOF\n', 1)[0]
assert 'runuser -u "$U" -- mkdir -p "$SD"' in STEAM
assert 'tar -xf - -C \'$SD\' --strip-components=$STRIP' in STEAM

helpers = VRT[VRT.index('as_user() {'):VRT.index('VR=/opt/steamvr; B=$VR/bin/linuxarm64')]
block = helpers + VRT[VRT.index('LYD="$HOMED/.local/share/vulkan/implicit_layer.d"'):VRT.index('\nICD=', VRT.index('LYD="$HOMED'))]
assert 'as_user() { runuser -u "$U" -- "$@"; }' in block
assert 'user_write() { as_user sh -c \'cat > "$1"\' _ "$1"; }' in block
assert 'CFG="$SD/config"; as_user mkdir -p "$HOMED/.config/openvr" "$CFG"' in block
assert 'chown -h $U "$HOMED/.config"' not in block
for s in ('cat > "$HOMED/.config/openvr/openvrpaths.vrpath"', 'cat > "$CFG/steamvr.vrsettings"',
          'cat > "$LYD/q2vrdisplay.json"'):
    assert s not in block, s
for old, new in (
    ('LOGD=/var/log/q2/vrlogs', 'LOGD=var/log/q2/vrlogs'),
    ('/var/lib/q2/', 'var/lib/q2/'),
    ('/opt/steamvr', 'opt/steamvr'),
    ('/opt/q2tu', 'opt/q2tu'),
    ('/opt/q2gpu', 'opt/q2gpu'),
    ('/dev/shm/q2warp', 'dev/shm/q2warp'),
    ('/proc/cmdline', 'tmp/cmdline'),
    ('/tmp/q2vrsettings.prev', 'tmp/q2vrsettings.prev'),
    ('/run/q2kms-ctl.sock', 'run/q2kms-ctl.sock'),
):
    block = block.replace(old, new)

sh = shutil.which('sh') or next((p for p in (r'C:\Program Files\Git\bin\sh.exe',
      r'C:\Program Files\Git\usr\bin\sh.exe') if os.path.exists(p)), None)
assert sh, 'sh is needed to run the q2vrtest install block'

PRELUDE = '''PATH="$PWD/bin:$PATH"; export PATH
T=0
LVL=0
VQ=best
U=steamos
HOMED=home/steamos
SD="$HOMED/.local/share/Steam"
VR=opt/steamvr
B=$VR/bin/linuxarm64
D=var/lib/q2/vr/q2hmd
L() { echo "q2-vr: $*"; }
'''

def base_env():
    e = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
    e['MSYS'] = 'winsymlinks:sys'
    return e

REAL_MKDIR = subprocess.run([sh, '-c', 'command -v mkdir'], env=base_env(),
                            capture_output=True, text=True).stdout.strip()
assert REAL_MKDIR

def setup_root(td):
    td = Path(td)
    (td / 'tmp').mkdir()
    (td / 'tmp/cmdline').write_text('', encoding='utf-8')
    (td / 'opt/steamvr/bin/linuxarm64').mkdir(parents=True)
    (td / 'opt/steamvr/steamxr_linuxarm64.json').write_text('{}\n', encoding='utf-8')
    b = td / 'bin'; b.mkdir()
    def shim(name, text):
        p = b / name
        p.write_bytes(text.encode())
        try: os.chmod(p, 0o755)
        except OSError: pass
    shim('runuser', '''#!/bin/sh
[ "$1" = -u ] && [ -n "$2" ] || { echo "runuser: bad arguments: $*" >&2; exit 2; }
u=$2; shift 2
[ "$1" = -- ] && shift
printf 'RUNUSER %s :: %s\\n' "$u" "$*" >> "$Q2_AUDIT"
Q2_AS_USER="$u" "$@"
''')
    shim('mkdir', '''#!/bin/sh
printf 'MKDIR as=%s :: %s\\n' "${Q2_AS_USER:-root}" "$*" >> "$Q2_AUDIT"
exec @REAL_MKDIR@ "$@"
'''.replace('@REAL_MKDIR@', REAL_MKDIR))
    shim('chown', '''#!/bin/sh
printf 'CHOWN :: %s\\n' "$*" >> "$Q2_AUDIT"
exit 0
''')
    py = sys.executable.replace('\\', '/')
    shim('python3', '#!/bin/sh\nexec "' + py + '" "$@"\n')
    return td

def env_for(td):
    e = base_env()
    e['PATH'] = str(Path(td) / 'bin') + os.pathsep + e.get('PATH', '')
    e['Q2_AUDIT'] = 'audit.log'
    return e

def run_block(td, extra=''):
    script = Path(td) / 'install.sh'
    script.write_bytes((PRELUDE + block + '\n' + extra).encode())
    r = subprocess.run([sh, script.name], cwd=td, env=env_for(td),
                       capture_output=True, text=True, errors='replace')
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert not r.stderr.strip(), r.stderr
    return r.stdout

def audit_lines(td):
    p = Path(td) / 'audit.log'
    return p.read_text(encoding='utf-8').splitlines() if p.exists() else []

def link_target(td, rel):
    r = subprocess.run([sh, '-c', 'if [ -L "$1" ]; then readlink "$1"; else echo NOTLINK; fi', '_', rel],
                       cwd=td, env=env_for(td), capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)
    return r.stdout.strip()

def assert_user_dirs_and_no_recursive_chown(td):
    lines = audit_lines(td)
    assert not any(l.startswith('MKDIR as=root') and 'home/steamos' in l for l in lines), lines
    assert not any(l.startswith('CHOWN') and ('home/steamos' in l or ' -R' in l or ' -h -R' in l) for l in lines), lines
    assert any('RUNUSER steamos :: mkdir -p home/steamos/.config/openvr home/steamos/.local/share/Steam/config' in l for l in lines), lines
    assert any('RUNUSER steamos :: mkdir -p home/steamos/.config/openxr/1' in l for l in lines), lines
    assert any('RUNUSER steamos :: mkdir -p home/steamos/.local/share/vulkan/implicit_layer.d' in l for l in lines), lines

# ---- Fresh disposable root: all parent/user dirs stay user-owned and q2steam can unpack into Steam ----
with tempfile.TemporaryDirectory() as td:
    td = setup_root(td)
    run_block(td)
    home = td / 'home/steamos'; sd = home / '.local/share/Steam'
    assert_user_dirs_and_no_recursive_chown(td)
    layer = json.loads((home / '.local/share/vulkan/implicit_layer.d/q2vrdisplay.json').read_text(encoding='utf-8'))
    assert layer['layer']['name'] == 'VK_LAYER_Q2_vrdisplay'
    paths = json.loads((home / '.config/openvr/openvrpaths.vrpath').read_text(encoding='utf-8'))
    assert paths['jsonid'] == 'vrpathreg' and paths['config'] == ['home/steamos/.local/share/Steam/config']
    assert paths['runtime'] == ['opt/steamvr'] and paths['external_drivers'] == ['var/lib/q2/vr/q2hmd']
    vr = json.loads((sd / 'config/steamvr.vrsettings').read_text(encoding='utf-8'))
    assert vr['steamvr']['forcedDriver'] == 'q2hmd'
    assert vr['steamvr']['renderSystemLayerInDistortPass'] is False
    assert 'enableScanoutScaling' not in vr['steamvr']
    assert vr['power']['turnOffScreensTimeout'] == 60
    assert vr['driver_q2hmd']['enable'] is True and vr['dashboard']['enableDashboard'] is True
    assert link_target(td, 'home/steamos/.config/openxr/1/active_runtime.json') == 'opt/steamvr/steamxr_linuxarm64.json'
    # Regression for the headset bug: q2steam's own subsequent `runuser -u $U -- mkdir -p "$SD"` and
    # unpack as $U succeed, and nothing under the home was ever mkdir'd or chowned by root.
    tar = td / 'steam.tar'
    with tarfile.open(tar, 'w') as t:
        data = b'#!/bin/sh\necho steam\n'
        ti = tarfile.TarInfo('steam.sh'); ti.size = len(data); ti.mode = 0o755
        t.addfile(ti, io.BytesIO(data))
    r = subprocess.run([sh, '-c',
        'U=steamos; SD=home/steamos/.local/share/Steam; '
        'runuser -u "$U" -- mkdir -p "$SD" && runuser -u "$U" -- sh -c \'tar -xf steam.tar -C "$1"\' _ "$SD"'],
        cwd=td, env=env_for(td), capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert (sd / 'steam.sh').read_bytes() == b'#!/bin/sh\necho steam\n'
    assert not any(l.startswith('MKDIR as=root') and 'home/steamos' in l for l in audit_lines(td))
    assert not any(l.startswith('CHOWN') and 'home/steamos' in l for l in audit_lines(td))
    assert (td / 'audit.log').read_text(encoding='utf-8').count('RUNUSER steamos :: mkdir -p home/steamos/.local/share/Steam') >= 1

# ---- Existing custom dirs: managed files update, backups/merge work, all other files and ownership stay ----
with tempfile.TemporaryDirectory() as td:
    td = setup_root(td)
    home = td / 'home/steamos'; sd = home / '.local/share/Steam'; cfg = sd / 'config'
    for d in (home / '.config', home / '.config/openvr', home / '.config/openxr/1',
              home / '.local/share/vulkan/implicit_layer.d', home / '.steam/sdkarm64',
              cfg, sd / 'linuxarm64'):
        d.mkdir(parents=True, exist_ok=True)
    custom = {
        home / '.config/custom.conf': b'# custom config dir file\n',
        home / '.config/openvr/custom.vrsettings': b'# custom openvr file\n',
        home / '.config/openxr/1/custom.json': b'{"custom": true}\n',
        home / '.local/share/vulkan/implicit_layer.d/custom.json': b'{"layer": {"name": "custom"}}\n',
        home / '.local/share/vulkan/custom.txt': b'keep vulkan\n',
        cfg / 'custom.txt': b'# custom Steam config file\n',
        home / '.steam/sdkarm64/custom.txt': b'# custom sdk dir file\n',
        home / '.config/openvr/openvrpaths.vrpath': b'old openvr paths\n',
        cfg / 'steamvr.vrsettings': b'{"steamvr": {"userCustom": "keepme"}, "customSection": {"x": 1}}\n',
        sd / 'linuxarm64/steamclient.so': b'fake steamclient\n',
        sd / 'linuxarm64/steam-launch-wrapper': b'#!/bin/sh\n',
    }
    for p, data in custom.items(): p.write_bytes(data)
    run_block(td)
    for p in (home / '.config/custom.conf', home / '.config/openvr/custom.vrsettings',
              home / '.config/openxr/1/custom.json', home / '.local/share/vulkan/implicit_layer.d/custom.json',
              home / '.local/share/vulkan/custom.txt', cfg / 'custom.txt', home / '.steam/sdkarm64/custom.txt'):
        assert p.read_bytes() == custom[p], p
    assert (home / '.config/openvr/openvrpaths.vrpath.q2bak').read_bytes() == b'old openvr paths\n'
    assert (cfg / 'steamvr.vrsettings.q2bak').read_bytes() == b'{"steamvr": {"userCustom": "keepme"}, "customSection": {"x": 1}}\n'
    vr = json.loads((cfg / 'steamvr.vrsettings').read_text(encoding='utf-8'))
    assert vr['steamvr']['forcedDriver'] == 'q2hmd' and vr['steamvr']['userCustom'] == 'keepme'
    assert vr['customSection'] == {'x': 1}
    paths = json.loads((home / '.config/openvr/openvrpaths.vrpath').read_text(encoding='utf-8'))
    assert paths['runtime'] == ['opt/steamvr']
    assert link_target(td, 'home/steamos/.steam/sdkarm64/steamclient.so') == 'home/steamos/.local/share/Steam/linuxarm64/steamclient.so'
    assert link_target(td, 'home/steamos/.steam/sdkarm64/steam-launch-wrapper') == 'home/steamos/.local/share/Steam/linuxarm64/steam-launch-wrapper'
    lines = audit_lines(td)
    assert_user_dirs_and_no_recursive_chown(td)
    assert not any(l.startswith('CHOWN') and 'home/steamos' in l for l in lines), lines
    assert any('RUNUSER steamos :: mkdir -p home/steamos/.steam/sdkarm64' in l for l in lines), lines
    assert any(l.startswith('RUNUSER steamos :: cp ') and 'openvrpaths.vrpath.q2bak' in l for l in lines), lines
    assert any(l.startswith('RUNUSER steamos :: cp ') and 'steamvr.vrsettings.q2bak' in l for l in lines), lines
    # Second run is stable and never replaces the one-time backups.
    (td / 'audit.log').unlink()
    run_block(td)
    for p in (home / '.config/custom.conf', home / '.config/openvr/custom.vrsettings',
              home / '.config/openxr/1/custom.json', home / '.local/share/vulkan/implicit_layer.d/custom.json',
              home / '.local/share/vulkan/custom.txt', cfg / 'custom.txt', home / '.steam/sdkarm64/custom.txt'):
        assert p.read_bytes() == custom[p], p
    assert (home / '.config/openvr/openvrpaths.vrpath.q2bak').read_bytes() == b'old openvr paths\n'
    assert (cfg / 'steamvr.vrsettings.q2bak').read_bytes() == b'{"steamvr": {"userCustom": "keepme"}, "customSection": {"x": 1}}\n'
    vr = json.loads((cfg / 'steamvr.vrsettings').read_text(encoding='utf-8'))
    assert vr['steamvr']['forcedDriver'] == 'q2hmd' and vr['steamvr']['userCustom'] == 'keepme'
    assert_user_dirs_and_no_recursive_chown(td)

print('q2vrtest install: ok')
