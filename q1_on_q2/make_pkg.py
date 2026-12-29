#!/usr/bin/env python3
"""Build the RAM-only Quest 2 Q1-Touch package into pkg/ram/ (no edits to v14 or pristine sources).

Every on-device file is written with LF endings, sha256-manifested, and syntax-checked on Windows
(bash -n / sh -n via Git Bash, ast.parse for Python, json.loads for JSON).
"""
import ast
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
V14 = ROOT / 'island_fix_2_10_rev2/v14'
PRISTINE_ISLAND = ROOT / 'src_20261225_121144/quest2-steamos-main/image/src/island'
if not PRISTINE_ISLAND.is_dir() and (ROOT / 'image/src/island').is_dir():
    PRISTINE_ISLAND = ROOT / 'image/src/island'
OUT = BASE / 'pkg/ram'
BASH = r'C:\Program Files\Git\bin\bash.exe' if os.name == 'nt' else 'bash'


def rep(s, old, new, n=1):
    c = s.count(old)
    assert c == n, f'expected {n} occurrence(s), got {c} for: {old[:120]!r}'
    return s.replace(old, new)


def write_rel(rel, data, mode_exec=True):
    p = OUT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        assert '\r' not in data, f'CRLF found in {rel}'
        data = data.encode('utf-8')
    p.write_bytes(data)
    return p


def sh_check(path, shell='bash'):
    s = str(Path(path).resolve())
    msys = f'/{s[0].lower()}' + s[2:].replace('\\', '/') if os.name == 'nt' else s
    r = subprocess.run([BASH, '-c', f'{shell} -n "$1"', 'sh', msys], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f'{shell} -n failed for {path}:\n{r.stderr}')


def copy_v14(src_name, dst_name):
    data = (V14 / src_name).read_bytes()
    write_rel(f'island/{dst_name}', data)


def patch_island_texts(persistent=False):
    """Return (outer_q2island_text, inner_q2island_inner_text) patched from v14 for libossdk Touch model.

    persistent=False: all logs/cal/controller-id writes redirected to tmpfs /run/q1q2 (zero persistent writes).
    persistent=True: stock /var/log/q2 and /var/lib/q2/metacal+meta_controllers (persistent island behavior),
                     PC auto-mode forced off always.
    """
    # ---- outer q2island ----
    w = (V14 / 'q2island.sh').read_text('utf-8')
    if persistent:
        w = rep(w, 'PCMODE=1; [ "$MODE" = live ] && [ "${RC:-0}" = 0 ] && PCMODE=0',
                'PCMODE=0   # q1q2 persistent island: never auto-enter USB PC mode')
        assert 'q2usbpc' in w and 'PCMODE=0' in w  # block present but gated by PCMODE=0 so never runs
    else:
        w = w.replace('/var/log/q2', '/run/q1q2/log')
        marker = '# desk-240: hand the results to the PC by itself'
        assert marker in w
        head, _ = w.split(marker, 1)
        head = head.replace('cp $O/run.txt /run/q1q2/log/island-test.txt\n', '')
        w = head + '# q1q2 RAM test: PC-mode auto export disabled (USB-C stays on q2-diagpc serial; Q2LOGS never touched).\nlog "island session ended (rc=${RC:-0}) - USB gadget mode unchanged"\n'
        assert 'q2usbpc' not in w
        assert '/var/log/q2' not in w and '/var/lib/q2/island-test' not in w

    # ---- inner q2island-inner ----
    s = (V14 / 'q2island-inner.sh').read_text('utf-8')
    if persistent:
        s = rep(s, 'R=/run/q2island/root; O=/var/log/q2/island; Q=/usr/share/q2vr/island; RUN=/run/q2island',
                'R=/run/q2island/root; O=/var/log/q2/island; Q=/usr/share/q2vr/island; RUN=/run/q2island; mkdir -p "$O"')
        bin_dir = '$Q'
    else:
        s = s.replace('/var/log/q2', '/run/q1q2/log')
        s = rep(s,
                'R=/run/q2island/root; O=/run/q1q2/log/island; Q=/usr/share/q2vr/island; RUN=/run/q2island',
                'R=/run/q2island/root; O=/run/q1q2/log/island; Q=/usr/share/q2vr/island; RUN=/run/q2island; mkdir -p "$O"')
        s = rep(s, 'python3 $Q/q2logd.py', 'python3 "$BIN/q2logd.py"')
        s = rep(s,
                'CALD=$R/data/vendor/misc/sensors/controllercal; MCAL=/var/lib/q2/metacal; mkdir -p $MCAL',
                'CALD=$R/data/vendor/misc/sensors/controllercal; MCAL=/run/q1q2/metacal; mkdir -p "$MCAL"; '
                'for cf in /var/lib/q2/metacal/*; do [ -f "$cf" ] && cp -n "$cf" "$MCAL/" 2>/dev/null; done')
        s = rep(s,
                'CTLDB=/var/lib/q2/meta_controllers',
                'CTLDB=/run/q1q2/meta_controllers; if [ -f /var/lib/q2/meta_controllers ]; then cp -f /var/lib/q2/meta_controllers "$CTLDB" 2>/dev/null || true; fi')
        bin_dir = '$BIN'

    track_line = 'start tracking "$SYSLP:/q2/tracklib:/odm/lib64:/vendor/lib64" /odm/bin/trackingservice\n'
    assert s.count(track_line) == 1
    chroot_env = ('/usr/bin/env -i PATH=/system/bin:/system_ext/bin:/vendor/bin:/odm/bin '
                  'LD_LIBRARY_PATH="$SYSLP" LD_PRELOAD=/q2/libq2island.so ANDROID_ROOT=/system '
                  'ANDROID_DATA=/data ANDROID_ART_ROOT=/apex/com.android.art ANDROID_I18N_ROOT=/apex/com.android.i18n '
                  'ANDROID_TZDATA_ROOT=/apex/com.android.tzdata')
    probe_cmd = f'timeout 15 {chroot_env} /usr/bin/chroot "$R" /data/local/tmp/q2track_ossdk probe'
    serve_cmd = f'{chroot_env} /usr/bin/chroot "$R" /data/local/tmp/q2track_ossdk serve 500'
    done_dir = '$O' if persistent else '/run/q1q2'
    ossdk_block = f'''
# q1q2: our native libossdk client (Quest1-SteamOS q1trackd model) -> /dev/shm/q2ossdk.
cp "{bin_dir}/q2track_ossdk" "$R/data/local/tmp/q2track_ossdk" && chmod 755 "$R/data/local/tmp/q2track_ossdk" || abort "copy q2track_ossdk"
(
  # Supervisor: keep `serve 500` running (restarts after 5 s on unexpected exit while island runs).
  first=1
  while [ ! -e "$RUN/stop" ]; do
    if [ "$first" = 1 ]; then first=0; else sleep 5; [ -e "$RUN/stop" ] && break; fi
    {serve_cmd} >> "$O/trackossdk.log" 2>&1
    src=$?
    echo "$(date +%T.%3N) trackossdk serve exited rc=$src" >> "$O/trackossdk_restarts.txt"
    [ -e "$RUN/stop" ] && break
    sleep 2
  done
) &
PIDS="$PIDS $!"; log "started q2track_ossdk supervisor (pid $!) -> /dev/shm/q2ossdk"
(
  # Probe snapshots once Meta's tracker + libossdk have settled (after controller announcement window).
  sleep 22
  [ -e "$RUN/stop" ] || {probe_cmd} > "$O/trackprobe_early.log" 2>&1
  sleep 35
  [ -e "$RUN/stop" ] || {probe_cmd} > "$O/trackprobe.log" 2>&1
  cp "$O/trackprobe.log" {done_dir}/trackprobe_done 2>/dev/null || true
) &
PIDS="$PIDS $!"
'''
    # Option B: Meta's own V2 MemoryBroker (/system_ext/lib64/libmemorybroker.so registerService ->
    # oculus.internal.tracking.IMemoryBrokerService/default). q2mbbroker hosts minimal in-process stand-ins
    # for vrfocus and interoperable_volumetric_window (isFullVwrEnabled=false -> VrFocusMonitor path).
    # permission stays in the long-lived q2islandhost (patched build/q2islandhost, permTx code 3 returns
    # 1 package so getCallingClient never hits the !pkg assert) so cached IPermissionController proxies
    # survive broker restarts. trackingservice's HostConnection reconnects on broker death/restart itself.
    mb_chroot_env = chroot_env.replace('LD_LIBRARY_PATH="$SYSLP"', 'LD_LIBRARY_PATH="$SYSLP:/q2/tracklib:/odm/lib64:/vendor/lib64"')
    mb_cmd = f'{mb_chroot_env} /usr/bin/chroot "$R" /q2/$MB'
    # Switches: ownbroker = our spare broker (src/q2mbroker.c, needs none of Android's services); nombroker = none.
    flags = '/var/lib/q2' if persistent else '/run/q1q2'
    mb_block = f'''
# q1q2: Meta's V2 MemoryBroker daemon (IMemoryBrokerService/default), supervised with RAM-only staging/logs.
for b in q2mbbroker q2mbroker; do cp "{bin_dir}/$b" "$R/q2/$b" && chmod 755 "$R/q2/$b" || abort "copy $b"; done
(
  # Supervisor: fresh process per registerService() call (one-shot __cxa_guard + addService assert in Meta's code).
  first=1
  while [ ! -e "$RUN/stop" ] && [ ! -e {flags}/nombroker ]; do
    MB=q2mbbroker; [ ! -e {flags}/ownbroker ] || MB=q2mbroker
    if [ "$first" = 1 ]; then first=0; else
      sleep 2
      [ -e "$RUN/stop" ] && break
      # Restart ONLY our own libossdk client (q2track_ossdk serve) after a broker restart so it re-acquires
      # broker shared memory in a fresh process; trackingservice recovers natively via HostConnection callbacks.
      for d in /proc/[0-9]*; do
        [ "$(cat "$d/comm" 2>/dev/null)" = "q2track_ossdk" ] || continue
        tr '\\000' ' ' < "$d/cmdline" 2>/dev/null | grep -q ' serve ' && kill -9 "${{d#/proc/}}" 2>/dev/null || true
      done
      sleep 2
    fi
    {mb_cmd} >> "$O/mbbroker.log" 2>&1
    mrc=$?
    echo "$(date +%T.%3N) $MB exited rc=$mrc" >> "$O/mbbroker_restarts.txt"
    [ -e "$RUN/stop" ] && break
  done
) &
PIDS="$PIDS $!"; log "started q2mbbroker supervisor (pid $!) -> IMemoryBrokerService/default"; sleep 1
'''
    # hands.txt: does Meta's own test client see hands?  (no hands in SteamVR yet)
    cli = f'timeout 5 {chroot_env} /usr/bin/chroot "$R" /system_ext/bin/trackinginterface_cli'
    ossdk_block += f'''(
  sleep 70
  for i in 1 2 3; do
    [ -e "$RUN/stop" ] && break
    echo "== $(date +%T)"; {cli} handsenabled; {cli} gethandtrackingdata 0 json; {cli} getcontrollertrackingdata 0 json; sleep 20
  done > "$O/hands.txt" 2>&1
) &
PIDS="$PIDS $!"
'''
    # the broker comes first: the tracker then puts its regions there from the start
    s = s.replace(track_line, mb_block + track_line + ossdk_block, 1)

    # Remove hands.new resolver + q2metapose launch
    m_start = '# desk-247: hand Meta\'s head pose to the SteamVR driver (/dev/shm/q2pose)'
    m_end = 'log "started q2metapose (pid $MP): Meta head + controller poses -> SteamVR"\n'
    i0 = s.index(m_start)
    i1 = s.index(m_end, i0) + len(m_end)
    s = s[:i0] + '# q1q2: q2metapose and hands.new resolver disabled (poses come from q2track_ossdk via libossdk).\n' + s[i1:]

    # Remove q2ctlinput launch
    c_start = 'CTLREADER=$Q/q2ctlinput\n'
    c_end = 'if [ "$MODE" = live ]; then LIMIT=999999999;'
    j0 = s.index(c_start)
    j1 = s.index(c_end, j0)
    s = s[:j0] + '# q1q2: q2ctlinput disabled (Touch buttons/triggers/sticks come from libossdk via q2track_ossdk).\n' + s[j1:]

    # Controller re-announce decision (`ST`) from /dev/shm/q2ossdk
    st_old = 'ST=$(cat /run/q2metactl.state 2>/dev/null); NEED="'
    assert s.count(st_old) == 1
    st_new = ('ST=$(/usr/bin/python3 -c \'import struct,os; d=open("/dev/shm/q2ossdk","rb").read(0x220) if os.path.exists("/dev/shm/q2ossdk") else b""; '
              'ok=len(d)==0x220 and struct.unpack_from("<I",d,0)[0]==0x4f533251; '
              'l=bool(struct.unpack_from("<I",d,0xd4)[0]&2 and struct.unpack_from("<I",d,0xa8)[0]) if ok else False; '
              'r=bool(struct.unpack_from("<I",d,0x174)[0]&2 and struct.unpack_from("<I",d,0x148)[0]) if ok else False; '
              'print("left=%d right=%d"%(1 if l else 0,1 if r else 0))\' 2>/dev/null); ST=${ST:-"left=0 right=0"}; NEED="')
    s = s.replace(st_old, st_new, 1)

    # Remove metapose.txt-based 40 s abort
    m40_start = '  # desk-251d: with controllers listed, Meta\'s head pose must appear within 40 s'
    m40_end = 'touch $RUN/crashed; sleep 1; break; fi\n'
    k0 = s.index(m40_start)
    k1 = s.index(m40_end, k0) + len(m40_end)
    s = s[:k0] + '  # q1q2: head-pose arrival tracked in /dev/shm/q2ossdk by q2track_ossdk.\n' + s[k1:]

    # Cap take_snap count to 1
    s = rep(s, 'if [ $el -ge $((10 + snap * 10)) ] && [ $snap -lt 4 ]; then',
            'if [ $el -ge $((10 + snap * 10)) ] && [ $snap -lt 1 ]; then')
    if not persistent:
        assert '/var/log/q2' not in s
        for line in s.splitlines():
            if line.lstrip().startswith('#'):
                continue
            if '/var/' in line:
                assert ('nosteamframeid' in line or '/var/lib/q2/metacal' in line or '/var/lib/q2/meta_controllers' in line), f'suspicious /var line: {line}'
    # Firmware guards / pinned tracker sha / swd /dev/null covers must remain intact
    for must in ('08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1',
                 'missing guard', 'update_firmware', 'vintf'):
        assert must in s, f'missing safety check in inner: {must}'
    return w, s


def write_island_outputs(out_dir, persistent=False):
    """Write an island staging dir suitable for RAM (/run/q1q2/island) or inspection for boot_a."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    w, s = patch_island_texts(persistent=persistent)
    if persistent:
        (out_dir / 'q2island.sh').write_text(w, encoding='utf-8', newline='\n')
        (out_dir / 'q2island-inner.sh').write_text(s, encoding='utf-8', newline='\n')
        sh_check(out_dir / 'q2island.sh', 'sh')
        sh_check(out_dir / 'q2island.sh', 'bash')
        sh_check(out_dir / 'q2island-inner.sh', 'bash')
    else:
        copy_v14('libq2island.so', 'libq2island.so')
        write_rel('island/q2islandhost', (BASE / 'build/q2islandhost').read_bytes())
        copy_v14('q2vintf.py', 'q2vintf.py')
        mount_src = (V14 / 'q2islandmount.py').read_bytes()
        ast.parse(mount_src)
        write_rel('island/q2islandmount', mount_src)
        logd = (PRISTINE_ISLAND / 'q2logd.py').read_bytes()
        ast.parse(logd)
        write_rel('island/q2logd.py', logd)
        write_rel('island/q2track_ossdk', (BASE / 'build/q2track_ossdk').read_bytes())
        for b in ('q2mbbroker', 'q2mbroker'):
            write_rel('island/' + b, (BASE / 'build' / b).read_bytes())
        write_rel('island/q2island', w)
        write_rel('island/q2island-inner', s)
        sh_check(OUT / 'island/q2island', 'sh')
        sh_check(OUT / 'island/q2island', 'bash')
        sh_check(OUT / 'island/q2island-inner', 'bash')


def build_island():
    write_island_outputs(OUT / 'island', persistent=False)


# ---- SteamVR RAM scripts ------------------------------------------------------------------------------

NS_LAUNCH_PY = r'''#!/usr/bin/env python3
# Runs inside `unshare -m --propagation private`. Sets up private bind mounts for SteamVR (device-tree model
# SM8250, cv driver hidden, RAM openvrpaths.vrpath + RAM config dir + RAM logs, RAM Vulkan layer dir) and execs
# vrserver (or vrcompositor fallback). Zero writes to host config or /opt/steamvr.
import json, os, sys, subprocess

cfg = json.load(open(sys.argv[1], encoding='utf-8'))

def run(*a, check=True):
    r = subprocess.run(list(a), capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.stderr.write('ns_launch failed: %s\n%s\n' % (' '.join(a), r.stderr))
        sys.exit(1)
    return r

def mount(*a, check=True):
    return run('mount', *a, check=check)

run('mount', '--make-rprivate', '/')

model_file = cfg['model_file']
with open(model_file, 'wb') as f:
    f.write(b'SM8250\x00')
run('mount', '--bind', model_file, '/sys/firmware/devicetree/base/model')
# cv driver uses ARMv8.4 stlurb -> SIGILL on Quest 2 (SM8250). Hide with private tmpfs.
if os.path.isdir('/opt/steamvr/drivers/cv'):
    mount('-t', 'tmpfs', 'q2nocv', '/opt/steamvr/drivers/cv')

homed = cfg['homed']
sd = cfg['sd']
openvr_dir = os.path.join(homed, '.config/openvr')
ovp_target = os.path.join(openvr_dir, 'openvrpaths.vrpath')
ovp_src = cfg['openvrpaths_src']
if os.path.isfile(ovp_target):
    mount('--bind', ovp_src, ovp_target)
elif os.path.isdir(openvr_dir):
    os.makedirs(os.path.join(os.path.dirname(ovp_src), 'empty_ovp_dir'), exist_ok=True)
    mount('--bind', os.path.dirname(ovp_src), openvr_dir)
else:
    sys.stderr.write('ns_launch: no openvr config dir on host (will rely on env defaults)\n')

cfg_target = os.path.join(sd, 'config')
if os.path.isdir(cfg_target):
    mount('--bind', cfg['vrcfg_dir'], cfg_target)

lyd = cfg['lyd_dir']
if os.path.isdir(lyd):
    mount('--bind', cfg['vk_layers_dir'], lyd)

# OpenXR active_runtime.json in RAM (only bind over existing dirs)
xr1 = os.path.join(homed, '.config/openxr')
if cfg.get('openxr_json') and os.path.isdir(xr1):
    mount('--bind', cfg['openxr_cfg_dir'], xr1)

# steamclient.so dir: bind RAM dir with symlinks if dir already exists on host
sdk_dir = os.path.join(homed, '.steam/sdkarm64')
if os.path.isdir(sdk_dir) and os.path.isdir(cfg['steam_sdk_dir']):
    mount('--bind', cfg['steam_sdk_dir'], sdk_dir)

# CAP_SYS_NICE on a RAM copy of vrcompositor-launcher (never touch /opt/steamvr inode xattrs)
lch_target = cfg.get('lch_target')
lch_ram = cfg.get('lch_ram')
if lch_target and lch_ram and os.path.isfile(lch_ram) and os.path.isfile(lch_target):
    mount('--bind', lch_ram, lch_target)

script = cfg['run_script']
if '--comp' in sys.argv[1:]:
    script = cfg['comp_script']
os.execvp('prlimit', ['prlimit', '--rtprio=95:95', '--nice=40:40', 'runuser', '-u', cfg['user'], '--', script])
'''


def build_vr():
    # Driver bundle at q2hmd/ (becomes /run/q1q2/q2hmd on device)
    drv_root = OUT / 'q2hmd'
    (drv_root / 'bin/linuxarm64').mkdir(parents=True, exist_ok=True)
    (drv_root / 'resources/input').mkdir(parents=True, exist_ok=True)
    (drv_root / 'resources/settings').mkdir(parents=True, exist_ok=True)
    shutil.copy2(BASE / 'build/driver_q2hmd.so', drv_root / 'bin/linuxarm64/driver_q2hmd.so')
    write_rel('q2hmd/driver.vrdrivermanifest',
              json.dumps({'alwaysActivate': True, 'name': 'q2hmd', 'directory': '', 'resourceOnly': False,
                          'hmd_presence': ['*.*']}, indent=2) + '\n')
    write_rel('q2hmd/resources/settings/default.vrsettings',
              json.dumps({'driver_q2hmd': {'enable': True, 'ignoreSystemWhileMoving': True}}, indent=2) + '\n')
    for fn in ('q2_touch_profile.json', 'q2_touch_vrcompositor_bindings.json', 'q2_touch_legacy_bindings.json'):
        d = json.loads((BASE / 'src/resources/input' / fn).read_text('utf-8'))
        write_rel(f'q2hmd/resources/input/{fn}', json.dumps(d, indent=2) + '\n')

    write_rel('ns_launch.py', NS_LAUNCH_PY)
    ast.parse(NS_LAUNCH_PY)

    # start_island.sh: launched by systemd-run as unit q2touch-island
    write_rel('ossdk_tool.sh', r'''#!/bin/sh
# Run q2track_ossdk inside the running island chroot with the exact libossdk environment.
R=/run/q2island/root
[ -x "$R/data/local/tmp/q2track_ossdk" ] || { echo "q2track_ossdk not staged in chroot yet"; exit 1; }
APX=""; for a in $R/apex/*/lib64; do [ -d "$a" ] && APX="$APX:${a#$R}"; done
SYSLP=/system/lib64:/system_ext/lib64:/apex/com.android.runtime/lib64/bionic$APX
exec /usr/bin/env -i PATH=/system/bin:/system_ext/bin:/vendor/bin:/odm/bin LD_LIBRARY_PATH="$SYSLP" \
  LD_PRELOAD=/q2/libq2island.so ANDROID_ROOT=/system ANDROID_DATA=/data ANDROID_ART_ROOT=/apex/com.android.art \
  ANDROID_I18N_ROOT=/apex/com.android.i18n ANDROID_TZDATA_ROOT=/apex/com.android.tzdata \
  /usr/bin/chroot "$R" /data/local/tmp/q2track_ossdk "$@"
''')
    sh_check(OUT / 'ossdk_tool.sh', 'sh')

    sampler_py = r'''#!/usr/bin/env python3
# Host-side 50 Hz sampler of /dev/shm/q2ossdk -> JSON-lines trace for live button/stick verification.
import json, os, struct, sys, time

secs = float(sys.argv[1]) if len(sys.argv) > 1 else 50.0
out_path = sys.argv[2] if len(sys.argv) > 2 else '/run/q1q2/btn_trace.jsonl'
p = '/dev/shm/q2ossdk'
t0 = time.monotonic()
next_t = t0
with open('/run/q1q2/btn_trace.started', 'w') as sf:
    sf.write(str(time.time()))
with open(out_path, 'w', encoding='utf-8') as f:
    while time.monotonic() - t0 < secs:
        now = time.monotonic()
        row = None
        if os.path.exists(p):
            try:
                with open(p, 'rb') as fp:
                    d = fp.read(0x220)
                if len(d) == 0x220 and struct.unpack_from('<I', d, 0)[0] == 0x4f533251:
                    s0 = struct.unpack_from('<I', d, 8)[0]
                    hp_valid, hp_st = struct.unpack_from('<II', d, 0x30)
                    row = [round((now - t0) * 1000.0, 1), s0, hp_valid, hp_st]
                    for off in (0xa0, 0x140):
                        ident = struct.unpack_from('<Q', d, off)[0]
                        conn, btn = struct.unpack_from('<II', d, off + 8)
                        tg, gr, sx, sy, batt = struct.unpack_from('<5f', d, off + 0x10)
                        typ, hand, tp = struct.unpack_from('<III', d, off + 0x24)
                        cst = struct.unpack_from('<I', d, off + 0x34)[0]
                        row += [ident, conn, btn, round(tg, 3), round(gr, 3), round(sx, 3), round(sy, 3),
                                tp, cst, typ, hand]
            except Exception:
                row = None
        if row is not None:
            f.write(json.dumps(row) + '\n')
            f.flush()
        next_t += 0.02
        dt = next_t - time.monotonic()
        if dt > 0:
            time.sleep(dt)
        elif dt < -0.5:
            next_t = time.monotonic()
'''
    write_rel('sample_q2ossdk.py', sampler_py)
    ast.parse(sampler_py)

    write_rel('start_island.sh', r'''#!/bin/bash
# RAM-only island + q2track_ossdk launcher. All logs in /run/q1q2/log; no persistent writes, no PC USB mode.
set -u
if [ "$(id -u)" != 0 ]; then echo "must run as root" >&2; exit 1; fi
[ ! -e /var/lib/q2/nosteamframeid ] || { echo "nosteamframeid guard present - refusing" >&2; exit 2; }
mkdir -p /run/q1q2/log
chmod 755 /run/q1q2 /run/q1q2/island
chmod -R a+rX /run/q1q2/island
rm -f /dev/shm/q2ossdk /dev/shm/q2ctl-go
echo "$(date +%T.%3N) start_island.sh launching /run/q1q2/island/q2island live" >> /run/q1q2/log/ram_island_boot.log
/bin/sh /run/q1q2/island/q2island live
rc=$?
echo "$(date +%T.%3N) q2island exited rc=$rc" >> /run/q1q2/log/ram_island_boot.log
exit $rc
''')

    # vr_run_env.sh.template + start_vr.sh (generates concrete env scripts + settings JSON with python3 on device)
    write_rel('start_vr.sh', r'''#!/bin/bash
# RAM-only SteamVR launcher for Q2 with Q1 Touch model. Runs under systemd unit q2touch-vr.
set -u
if [ "$(id -u)" != 0 ]; then echo "must run as root" >&2; exit 1; fi
[ ! -e /var/lib/q2/nosteamframeid ] || { echo "nosteamframeid guard" >&2; exit 2; }
B=/opt/steamvr/bin/linuxarm64
VR=/opt/steamvr
[ -x "$B/vrserver" ] || { echo "no $B/vrserver" >&2; exit 1; }

U=steamos; id "$U" >/dev/null 2>&1 || U=deck
UIDN=$(id -u "$U"); HOMED=$(getent passwd "$U" | cut -d: -f6); SD="$HOMED/.local/share/Steam"
LOGD=/run/q1q2/vrlogs
VRCFG=/run/q1q2/vrcfg
mkdir -p "$LOGD" "$VRCFG" /run/q1q2/vk_layers /run/q1q2/lib /run/q1q2/openvr_cfg /run/q1q2/openxr_cfg/1 /run/q1q2/steam_sdk /run/q1q2/tmp
rm -f /run/q1q2/stop_vr /dev/shm/q2ctl-go

# Copy libq2vrdisplay.so into RAM (never write /var/lib/q2/vr or ~/.local/share)
LAYER_SO=""
for cand in /usr/share/q2vr/libq2vrdisplay.so /var/lib/q2/vr/libq2vrdisplay.so; do
  [ -f "$cand" ] && { LAYER_SO=$cand; break; }
done
[ -n "$LAYER_SO" ] || { echo "libq2vrdisplay.so not found" >&2; exit 1; }
cp -f "$LAYER_SO" /run/q1q2/lib/libq2vrdisplay.so && chmod 755 /run/q1q2/lib/libq2vrdisplay.so

# CAP_SYS_NICE on RAM copy of vrcompositor-launcher (bind-mounted inside private namespace only)
LCH_TARGET="$B/vrcompositor-launcher"; LCH_RAM=""
if [ -f "$LCH_TARGET" ]; then
  cp -f "$LCH_TARGET" /run/q1q2/lib/vrcompositor-launcher && chmod 755 /run/q1q2/lib/vrcompositor-launcher
  if setcap cap_sys_nice+eip /run/q1q2/lib/vrcompositor-launcher 2>/dev/null; then LCH_RAM=/run/q1q2/lib/vrcompositor-launcher; fi
fi

# Vulkan layer manifest (identical extensions to q2vrtest)
cat > /run/q1q2/vk_layers/q2vrdisplay.json <<'LJSON'
{ "file_format_version": "1.2.0", "layer": { "name": "VK_LAYER_Q2_vrdisplay", "type": "GLOBAL", "library_path": "/run/q1q2/lib/libq2vrdisplay.so",
  "api_version": "1.3.0", "implementation_version": "1", "description": "Quest 2 panel as a direct-mode display for SteamVR",
  "functions": { "vkGetInstanceProcAddr": "q2vr_GetInstanceProcAddr", "vkGetDeviceProcAddr": "q2vr_GetDeviceProcAddr" },
  "instance_extensions": [ { "name": "VK_KHR_display", "spec_version": "23" }, { "name": "VK_EXT_direct_mode_display", "spec_version": "1" },
    { "name": "VK_EXT_display_surface_counter", "spec_version": "1" }, { "name": "VK_EXT_acquire_xlib_display", "spec_version": "1" },
    { "name": "VK_EXT_acquire_drm_display", "spec_version": "1" }, { "name": "VK_KHR_get_display_properties2", "spec_version": "1" } ],
  "device_extensions": [ { "name": "VK_EXT_display_control", "spec_version": "1", "entrypoints": [ "vkDisplayPowerControlEXT", "vkRegisterDeviceEventEXT", "vkRegisterDisplayEventEXT", "vkGetSwapchainCounterEXT" ] } ],
  "enable_environment": { "Q2VR_LAYER": "1" }, "disable_environment": { "Q2VR_LAYER_DISABLE": "1" } } }
LJSON

cat > /run/q1q2/openvr_cfg/openvrpaths.vrpath <<'OVRP'
{ "config": [ "/run/q1q2/vrcfg" ], "external_drivers": [ "/run/q1q2/q2hmd" ], "jsonid": "vrpathreg", "log": [ "/run/q1q2/vrlogs" ], "runtime": [ "/opt/steamvr" ], "version": 1 }
OVRP

# OpenXR runtime json (SteamXR) in RAM
XRJ=$(ls /opt/steamvr/steamxr_linuxarm64.json /opt/steamvr/steamxr_linux*.json 2>/dev/null | head -n 1 || true)
if [ -n "$XRJ" ]; then ln -sfn "$XRJ" /run/q1q2/openxr_cfg/1/active_runtime.json; fi

# steamclient.so and steam-launch-wrapper symlinks in RAM dir
SC=$(ls "$SD"/linuxarm64/steamclient.so "$SD"/steamrtarm64/steamclient.so 2>/dev/null | head -n 1 || true)
if [ -n "$SC" ]; then
  ln -sf "$SC" /run/q1q2/steam_sdk/steamclient.so
  SLW=$(dirname "$SC")/steam-launch-wrapper
  [ -e "$SLW" ] || SLW="$SD/linuxarm64/steam-launch-wrapper"
  [ -e "$SLW" ] && ln -sf "$SLW" /run/q1q2/steam_sdk/steam-launch-wrapper
fi

# GPU ICD selection (same logic as q2vrtest: vrgpu default on -> /opt/q2gpu)
TUPRIO=$(tr -cd '0-9,' < /var/lib/q2/tuprio 2>/dev/null || true); TUPRIO=${TUPRIO:-1,1,5,9}
ICD=$(ls /opt/q2gl/share/vulkan/icd.d/freedreno_icd*.json 2>/dev/null | head -n 1 || true)
Q2TU=$(ls /opt/q2tu/share/vulkan/icd.d/freedreno_icd*.json 2>/dev/null | head -n 1 || true)
if [ -n "$Q2TU" ] && [ "$(cat /var/lib/q2/q2tu 2>/dev/null || true)" != 0 ]; then ICD=$Q2TU; fi
Q2GPUICD=/opt/q2gpu/share/vulkan/icd.d/freedreno_icd.aarch64.json
if [ -f "$Q2GPUICD" ] && [ "$(cat /var/lib/q2/vrgpu 2>/dev/null || true)" != 0 ]; then ICD=$Q2GPUICD; fi
[ -n "$ICD" ] || { echo "no freedreno ICD json found" >&2; exit 1; }

# Panel rate via q2kmsd (as in q2vrtest): 60, 72, 90; 120 only if the screen offers it, else 90
VRHZ=$(tr -cd 0-9 < /var/lib/q2/vrhz 2>/dev/null || true); VRHZ=${VRHZ:-72}
case $VRHZ in 60|72|90|120) ;; *) VRHZ=72;; esac
PANELHZ=90
if [ "$VRHZ" != 90 ] && [ -S /run/q2kms-ctl.sock ]; then
  if q2kms hz "$VRHZ" >/dev/null 2>&1; then PANELHZ=$VRHZ; else VRHZ=90; fi
elif [ -S /run/q2kms-ctl.sock ]; then
  q2kms hz 90 >/dev/null 2>&1 || true
fi
echo "$PANELHZ" > /run/q1q2/panel_hz_state
PDEF=22; [ -e /run/q2kms.ready ] && { PDEF=27; case $PANELHZ in 60) PDEF=35;; 72) PDEF=32;; 120) PDEF=24;; esac; }
PHOTON=$(tr -cd 0-9 < /var/lib/q2/photonms 2>/dev/null || true); PHOTON=${PHOTON:-$PDEF}
PSCALE=$(tr -cd 0-9 < /var/lib/q2/panelscale 2>/dev/null || true); PSCALE=${PSCALE:-65}
DW=1920; DH=3664
if [ -e /run/q2kms.scale ] && [ "$PSCALE" -ge 40 ] && [ "$PSCALE" -lt 100 ]; then
  DW=$(( 1920 * PSCALE / 100 / 4 * 4 )); DH=$(( 3664 * PSCALE / 100 / 4 * 4 ))
fi
IPDPOS=$(tr -cd 123 < /var/lib/q2/ipdpos 2>/dev/null | head -c 1 || true); IPDPOS=${IPDPOS:-2}
EYESWAP=$(tr -cd 01 < /var/lib/q2/eyeswap 2>/dev/null | head -c 1 || true); EYESWAP=${EYESWAP:-0}
SSCALE=$(tr -cd 0-9. < /var/lib/q2/vrscale 2>/dev/null || true); SSCALE=${SSCALE:-1.0}
OVLQ=$(tr -cd 0-3 < /var/lib/q2/overlayq 2>/dev/null | head -c 1 || true); OVLQ=${OVLQ:-1}
CTU=$(tr -cd 'a-z_,-' < /var/lib/q2/compositor_tu 2>/dev/null || true); CTU=${CTU:-nobin,hiprio,flushall}; [ "$CTU" = - ] && CTU=""
VB_LEAD=$(tr -cd 0-9 < /var/lib/q2/vblead 2>/dev/null || true); VB_LEAD=${VB_LEAD:-15000}
KMSTRIM=$(tr -cd 0-9 < /var/lib/q2/kmstrim 2>/dev/null || true); KMSTRIM=${KMSTRIM:-0}
VRDIRECT=$(tr -cd 01 < /var/lib/q2/vrdirect 2>/dev/null | head -c 1 || true); VRDIRECT=${VRDIRECT:-1}

# Build steamvr.vrsettings in RAM (merge non-conflicting user settings from host read-only)
python3 -B - "$VRCFG/steamvr.vrsettings" "$SD/config/steamvr.vrsettings" "$SSCALE" "$OVLQ" "$VRHZ" <<'PYSET'
import json, sys, re
new_p, old_p = sys.argv[1], sys.argv[2]
sscale, ovlq, vrhz = float(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
cfg = {
  "steamvr": {
    "forcedDriver": "q2hmd", "activateMultipleDrivers": False, "requireHmd": True,
    "useFacetRenderer": False, "motionSmoothing": False, "enableLinuxVulkanAsync": False,
    "preferredRefreshRate": vrhz, "enableHomeApp": False, "mirrorView": 0,
    "renderSystemLayerInDistortPass": False, "enableAchromaticDistortion": False,
    "enableSimplifiedShaders": False, "supersampleManualOverride": True, "supersampleScale": sscale,
    "overlayRenderQuality_2": ovlq, "pauseCompositorOnStandby": False
  },
  "power": { "pauseCompositorOnStandby": False, "turnOffScreensTimeout": 1800 },
  "driver_q2hmd": { "enable": True, "ignoreSystemWhileMoving": True },
  "driver_cv": { "enable": False },
  "driver_lighthouse": { "enable": False },
  "driver_oculus": { "enable": False },
  "dashboard": {
    "enableDashboard": True, "steamMatchesHMDFramerate": False,
    "allowSystemShutdown": False, "allowSystemRestart": False, "allowSystemSleep": True
  },
  "openvr.component.vrcompositor": {}
}
try:
    old = json.load(open(old_p, encoding='utf-8'))
    for sec, vals in old.items():
        if not isinstance(vals, dict): continue
        if sec in ('steamvr', 'driver_q2hmd', 'driver_cv', 'driver_lighthouse', 'driver_oculus', 'power'): continue
        tgt = cfg.setdefault(sec, {})
        for k, v in vals.items():
            if sec == 'openvr.component.vrcompositor' and 'oculus_touch' in k and 'CurrentURL' in k:
                continue
            if k not in tgt: tgt[k] = v
except Exception:
    pass
# Pre-seed dashboard bindings URL for every oculus_touch CurrentURL_steamvrinput key we know or can discover on this SteamVR build.
url = 'file:///run/q1q2/q2hmd/resources/input/q2_touch_vrcompositor_bindings.json'
keys = {'oculus_touch_CurrentURL_steamvrinput', 'oculus_touch_250820_CurrentURL_steamvrinput'}
extra_lines = set()
for b in ('/opt/steamvr/bin/linuxarm64/vrserver', '/opt/steamvr/bin/linuxarm64/vrcompositor'):
    try:
        data = open(b, 'rb').read()
    except Exception:
        continue
    for m in re.finditer(rb'[ -~]{6,}', data):
        s = m.group(0).decode('ascii', 'ignore')
        if 'CurrentURL' not in s: continue
        if s.startswith('oculus_touch') and 'steamvrinput' in s and '%' not in s and len(s) < 120:
            keys.add(s)
        if '%s' in s and 'CurrentURL' in s and 'steamvrinput' in s:
            for ct in ('oculus_touch', 'oculus_touch_250820'):
                cand = s.replace('%s', ct)
                if cand.startswith('oculus_touch') and len(cand) < 120:
                    keys.add(cand)
for k in sorted(keys):
    cfg['openvr.component.vrcompositor'][k] = url
extra_lines.add('openvr.component.vrcompositor oculus_touch_250820_CurrentURL_steamvrinput')
extra_lines.add('openvr.component.vrcompositor oculus_touch_CurrentURL_steamvrinput')
for k in sorted(keys):
    extra_lines.add('openvr.component.vrcompositor ' + k)
open('/run/q1q2/binding_keys.txt', 'w', encoding='utf-8', newline='\n').write('\n'.join(sorted(extra_lines)) + '\n')
with open(new_p, 'w', encoding='utf-8', newline='\n') as f:
    json.dump(cfg, f, indent=2)
PYSET

# Environment script run by `runuser` INSIDE the private mount namespace (same as q2vrtest /tmp/q2vr-run.sh)
cat > /run/q1q2/vr_run_env.sh <<EOF
#!/bin/sh
export HOME="$HOMED" USER=$U XDG_RUNTIME_DIR=/run/user/$UIDN DISPLAY=:0 LANG=C.UTF-8
Q2EXTLIN=0; [ -e /var/lib/q2/extlinear ] && Q2EXTLIN=1
export VK_ICD_FILENAMES="$ICD" LD_LIBRARY_PATH="$B:/opt/q2gl/lib" Q2VR_LAYER=1 Q2VR_HOSTIMPORT=$VRDIRECT Q2VR_EXTTRACE=0 Q2VR_EXTLINEAR=\$Q2EXTLIN
export VK_LAYER_PATH="/run/q1q2/vk_layers" VK_ADD_LAYER_PATH="/run/q1q2/vk_layers"
export Q2VR_DISPLAY_W=$DW Q2VR_DISPLAY_H=$DH Q2VR_PANEL_HZ=$PANELHZ
export VRCOMPOSITOR_TU_DEBUG="$CTU"
export Q2VR_VBLEAD_US=$VB_LEAD Q2VR_KMSTRIM=$KMSTRIM Q2VR_TW=0 TU_KGSL_PRIO=$TUPRIO
export Q2VR_EYESWAP=$EYESWAP Q2VR_IPDPOS=$IPDPOS Q2VR_OLDLENS=0 Q2VR_HZ=$VRHZ Q2VR_PHOTON_MS=$PHOTON
export Q2VR_DRIVER_ROOT=/run/q1q2/q2hmd Q2OSSDK_SHM=/dev/shm/q2ossdk Q2VR_MESHRES=0 Q2VR_PRED_PCT=75
[ -e /var/lib/q2/vrwatchdog ] || export STEAMVR_DISABLE_THREAD_WATCHDOGS=1
[ -r /var/lib/q2/vrenv ] && . /var/lib/q2/vrenv
cd $B
exec ./vrserver --keepalive
EOF
chmod 755 /run/q1q2/vr_run_env.sh
sed 's#exec ./vrserver --keepalive#export VK_LOADER_DEBUG=error,warn; exec ./vrcompositor -debug#' /run/q1q2/vr_run_env.sh > /run/q1q2/vr_run_comp_env.sh
chmod 755 /run/q1q2/vr_run_comp_env.sh

# ns_launch config
python3 -B - <<PYNS
import json
cfg = {
    'user': '$U', 'homed': '$HOMED', 'sd': '$SD',
    'model_file': '/run/q1q2/model_sm8250',
    'openvrpaths_src': '/run/q1q2/openvr_cfg/openvrpaths.vrpath',
    'vrcfg_dir': '/run/q1q2/vrcfg',
    'lyd_dir': '$HOMED/.local/share/vulkan/implicit_layer.d',
    'vk_layers_dir': '/run/q1q2/vk_layers',
    'openxr_json': '$XRJ',
    'openxr_cfg_dir': '/run/q1q2/openxr_cfg',
    'steam_sdk_dir': '/run/q1q2/steam_sdk',
    'lch_target': '$LCH_TARGET',
    'lch_ram': '$LCH_RAM',
    'run_script': '/run/q1q2/vr_run_env.sh',
    'comp_script': '/run/q1q2/vr_run_comp_env.sh',
}
open('/run/q1q2/ns_cfg.json', 'w').write(json.dumps(cfg, indent=2))
PYNS

chmod 755 /run/q1q2 /run/q1q2/q2hmd
chmod -R a+rX /run/q1q2/q2hmd /run/q1q2/vk_layers /run/q1q2/lib /run/q1q2/openvr_cfg /run/q1q2/openxr_cfg /run/q1q2/steam_sdk
chown -R "$U":"$U" "$LOGD" "$VRCFG" /run/q1q2/openvr_cfg 2>/dev/null || chmod -R a+w "$LOGD" "$VRCFG"
chown "$U":"$U" "$VRCFG/steamvr.vrsettings" 2>/dev/null || chmod 666 "$VRCFG/steamvr.vrsettings"

if [ "$(findmnt -n -o FSTYPE -T /tmp 2>/dev/null || true)" = "tmpfs" ]; then S=/tmp/q2vr; else S=/run/q1q2/q2vr_state; fi
mkdir -p "$S"; chmod 1777 "$S"; rm -f "$S/stop" "$S/pid"
echo "running" > "$S/state"

cleanup() {
  [ "${CLEANED:-0}" = 1 ] && return 0
  CLEANED=1
  trap '' TERM INT EXIT
  echo "$(date +%T.%3N) start_vr.sh cleanup" >> "$LOGD/launcher.log"
  touch /run/q1q2/stop_vr "$S/stop" 2>/dev/null || true
  rm -f /dev/shm/q2ctl-go
  # Kill exact process names (never pkill -f patterns that could match our own shell)
  for p in vrserver vrcompositor vrmonitor vrwebhelper vrcompositor-launcher; do
    pkill -TERM -x "$p" 2>/dev/null || true
  done
  [ -n "${VRS_PID:-}" ] && kill -TERM "$VRS_PID" 2>/dev/null || true
  sleep 3
  for p in vrserver vrcompositor vrmonitor vrwebhelper vrcompositor-launcher; do
    pkill -KILL -x "$p" 2>/dev/null || true
  done
  if [ "$(cat /run/q1q2/panel_hz_state 2>/dev/null || echo 90)" != 90 ] && [ -S /run/q2kms-ctl.sock ]; then
    q2kms hz 90 >/dev/null 2>&1 && echo "$(date +%T.%3N) panel restored to 90 Hz" >> "$LOGD/launcher.log"
  fi
  rm -f "$S/pid" "$S/stop"; echo stopped > "$S/state"
}
trap cleanup EXIT
trap 'exit 0' TERM INT HUP

echo $$ > "$S/pid"
echo "$(date +%T.%3N) launching vrserver (model SM8250, RAM driver /run/q1q2/q2hmd, ICD $ICD, ${DW}x${DH} @ ${VRHZ}Hz)" >> "$LOGD/launcher.log"
unshare -m --propagation private /usr/bin/python3 -B /run/q1q2/ns_launch.py /run/q1q2/ns_cfg.json > "$LOGD/vrserver-stdout.txt" 2>&1 &
VRS_PID=$!

# Touch /dev/shm/q2ctl-go after Steam finishes SetActionManifestPath (+3 s), just like q2vrtest (driver also has ~20 s fallback).
(
  n=0
  while [ "$n" -lt 180 ]; do
    [ -e /run/q1q2/stop_vr ] && exit 0
    grep -a -q "SetActionManifestPath: Remembering call from steam.client" "$LOGD/vrserver.txt" 2>/dev/null && break
    sleep 0.5; n=$((n+1))
  done
  sleep 3
  [ -e /run/q1q2/stop_vr ] || touch /dev/shm/q2ctl-go
  echo "q2ctl-go touched after $((n/2)) s" >> "$LOGD/launcher.log"
) &

# Fallback manual vrcompositor start if vrserver didn't bring it up in 8 s
(
  sleep 8
  [ -e /run/q1q2/stop_vr ] && exit 0
  if ! pgrep -u "$U" -x vrcompositor >/dev/null 2>&1; then
    echo "$(date +%T.%3N) starting vrcompositor manually in namespace" >> "$LOGD/launcher.log"
    unshare -m --propagation private /usr/bin/python3 -B /run/q1q2/ns_launch.py /run/q1q2/ns_cfg.json --comp >> "$LOGD/vrcompositor-stdout.txt" 2>&1 &
  fi
) &

# Monitor loop: hard cap 6 h, low-battery guard (<8%), status snapshots every 15 s into RAM log.
n=0
while :; do
  sleep 5; n=$((n+5))
  [ -f /run/q1q2/stop_vr ] && { echo "stop requested" >> "$LOGD/launcher.log"; break; }
  [ "$n" -ge 21600 ] && { echo "6h safety limit reached" >> "$LOGD/launcher.log"; break; }
  if ! kill -0 "$VRS_PID" 2>/dev/null && ! pgrep -u "$U" -x vrserver >/dev/null 2>&1; then
    echo "$(date +%T.%3N) vrserver exited after ${n}s" >> "$LOGD/launcher.log"; break
  fi
  CAP=""
  for b in /sys/class/power_supply/*; do
    [ -r "$b/capacity" ] || continue
    c=$(cat "$b/capacity" 2>/dev/null || echo 100)
    case "$c" in ''|*[!0-9]*) continue;; esac
    [ "$c" -lt 8 ] && [ "$(cat "$b/status" 2>/dev/null)" = "Discharging" ] && CAP=1
  done
  [ -n "$CAP" ] && { echo "low battery guard triggered (<8%) - stopping SteamVR cleanly" >> "$LOGD/launcher.log"; break; }
  if [ $((n % 15)) = 0 ]; then
    python3 -B - "$LOGD/monitor.log" <<'PYMON' 2>/dev/null || true
import os, struct, sys
out = open(sys.argv[1], 'a', encoding='utf-8')
up = open('/proc/uptime').read().split()[0]
line = f't={up} vrserver={int(bool(os.system("pgrep -x vrserver >/dev/null 2>&1")==0))} vrcompositor={int(bool(os.system("pgrep -x vrcompositor >/dev/null 2>&1")==0))}'
p = '/dev/shm/q2ossdk'
if os.path.exists(p):
    d = open(p, 'rb').read(0x220)
    if len(d) == 0x220 and struct.unpack_from('<I', d, 0)[0] == 0x4f533251:
        hv = struct.unpack_from('<I', d, 0x30)[0]; hst = struct.unpack_from('<I', d, 0x34)[0]
        line += f' q2ossdk(head={hv}/0x{hst:x}'
        for off in (0xa0, 0x140):
            conn = struct.unpack_from('<I', d, off+8)[0]
            btn = struct.unpack_from('<I', d, off+0xc)[0]
            st = struct.unpack_from('<I', d, off+0x34)[0]
            line += f' c={conn}/0x{st:x}/btn=0x{btn:x}'
        line += ')'
else:
    line += ' q2ossdk=absent'
out.write(line + '\n'); out.close()
PYMON
  fi
done
''')
    sh_check(OUT / 'start_vr.sh', 'bash')

    write_rel('stop_ram.sh', r'''#!/bin/bash
# Stop the RAM Q1-Touch session cleanly and unmask stock runtime units (nothing persistent changed).
set -u
touch /run/q1q2/stop_vr 2>/dev/null || true
systemctl stop q2touch-vr.service 2>/dev/null || true
sleep 1
# Make sure no vrserver / vrcompositor survived outside unit cgroup
for p in vrserver vrcompositor vrmonitor vrwebhelper; do
  pkill -TERM -x "$p" 2>/dev/null || true
done
sleep 2
for p in vrserver vrcompositor vrmonitor vrwebhelper; do
  pkill -KILL -x "$p" 2>/dev/null || true
done
if [ -S /run/q2kms-ctl.sock ]; then q2kms hz 90 >/dev/null 2>&1 || true; fi
rm -f /dev/shm/q2ctl-go /dev/shm/q2tw 2>/dev/null || true
# Stop our RAM island (inner trap unmounts APEX loops, dm/loop read-only devices and chroot mounts)
systemctl stop q2touch-island.service 2>/dev/null || true
sleep 2
# Clean up any leftover chroot processes rooted at the island root (RAM test cleanup only)
for d in /proc/[0-9]*; do
  r=$(readlink "$d/root" 2>/dev/null || true)
  case "$r" in /run/q2island/root|/run/q2island/root/*) kill -KILL "${d#/proc/}" 2>/dev/null || true;; esac
done
# Remove runtime systemd masks placed during RAM test so stock units behave as before
systemctl unmask --runtime q2-vr.service q2-island.service q2-headtrack.service q2-ctltrack.service q2-blobs.service \
  q2-camframe.service q2-camframe2.service q2-camlive.service q2-camd.service >/dev/null 2>&1 || true
echo "RAM Q1-Touch session stopped. (Reboot returns headset to exact pre-test state.)"
''')


def write_manifest():
    lines = []
    for p in sorted(OUT.rglob('*')):
        if p.is_file() and p.name != 'MANIFEST.sha256':
            rel = p.relative_to(OUT).as_posix()
            data = p.read_bytes()
            if p.suffix in ('.sh', '.py', '.json') or p.name in ('q2island', 'q2island-inner', 'driver.vrdrivermanifest'):
                assert b'\r' not in data, f'CR found in {rel}'
            lines.append(f'{hashlib.sha256(data).hexdigest()}  ./{rel}')
    write_rel('MANIFEST.sha256', '\n'.join(lines) + '\n')


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    build_island()
    build_vr()
    write_manifest()
    files = sorted(p.relative_to(OUT).as_posix() for p in OUT.rglob('*') if p.is_file())
    print('RAM package files:', len(files))
    for f in files:
        print(' ', f, (OUT / f).stat().st_size, 'bytes')


if __name__ == '__main__':
    main()
