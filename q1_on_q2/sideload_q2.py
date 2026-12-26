#!/usr/bin/env python3
"""PC-side sideload and RAM-only runner for Q1-SteamOS-style Touch tracking + SteamVR on Quest 2 (Horizon OS 2.10).

Hard safety guarantees in every subcommand here (no flash commands exist in this script):
  - Never writes/flashes boot or any other partition; never touches misc/xbl/abl/tz/dtbo/vbmeta/boot_b.
  - Never creates /var/lib/q2/nosteamframeid; never calls controller/SyncBoss firmware update or pairing.
  - Never mounts or writes Q2LOGS (vfat log drive); never triggers q2usbpc / USB PC mode.
  - All staging/logs/config on device live in tmpfs /run/q1q2 and runtime-only systemd masks; reboot reverts everything.
"""
import argparse
import base64
import json
import os
import re
import struct
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from q2link import open_link, list_serial_ports

PKG = BASE / 'pkg/ram'
LOG_ROOT = BASE / 'logs'
REMOTE_ROOT = '/run/q1q2'
EXPECTED_KERNEL_SUBSTR = '5cbc7f696921'


def info(msg):
    print(msg, flush=True)


# Inline Python helper pushed once to /run/q1q2/q1q2_host_helper.py for safe host-side operations.
HOST_HELPER_PY = r'''#!/usr/bin/env python3
"""On-device helper for RAM Q1-Touch session (runs as root on SteamOS, never touches Meta partitions)."""
import json, os, signal, struct, subprocess, sys

def run(*a, timeout=30):
    try:
        r = subprocess.run(list(a), capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:
        return 1, str(e)

def cmd_stop_competing():
    # Stop stock SteamVR supervisor and island auto-starter (runtime only), plus stale RAM test units.
    rc, units = run('systemctl', 'list-units', '--all', '--plain', '--no-legend', 'q2test-*.service', 'q2touch-*.service')
    ulist = []
    for line in units.splitlines():
        parts = line.split()
        if parts and (parts[0].startswith('q2test-') or parts[0].startswith('q2touch-')):
            ulist.append(parts[0])
    to_stop = ['q2-vr.service', 'q2-island.service'] + ulist
    for u in to_stop:
        run('timeout', '45', 'systemctl', 'stop', u, timeout=55)
    run('systemctl', 'mask', '--runtime', 'q2-vr.service', 'q2-island.service')
    # Kill any leftover processes rooted in the island chroot or holding the island flock (PID-based, never pkill -f).
    me = os.getpid()
    victims = set()
    for d in os.listdir('/proc'):
        if not d.isdigit() or int(d) == me:
            continue
        p = int(d)
        try:
            r = os.readlink(f'/proc/{p}/root')
            if r == '/run/q2island/root' or r.startswith('/run/q2island/root/'):
                victims.add(p)
        except OSError:
            pass
        try:
            for fd in os.listdir(f'/proc/{p}/fd'):
                try:
                    t = os.readlink(f'/proc/{p}/fd/{fd}')
                    if t == '/run/q2island.lock':
                        victims.add(p)
                except OSError:
                    pass
        except OSError:
            pass
    for p in sorted(victims):
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass
    run('systemctl', 'reset-failed', 'q2test-*', 'q2touch-*')
    import time
    time.sleep(2)
    print('competing units stopped; runtime masks active on q2-vr and q2-island; killed chroot/lock pids:', sorted(victims))

def cmd_shm_state():
    p = '/dev/shm/q2ossdk'
    st = {'exists': os.path.exists(p)}
    if st['exists']:
        try:
            d = open(p, 'rb').read(0x220)
            st['size'] = len(d)
            if len(d) == 0x220 and struct.unpack_from('<I', d, 0)[0] == 0x4f533251:
                magic, ver, seq, pid = struct.unpack_from('<IIII', d, 0)
                upns, updates = struct.unpack_from('<qQ', d, 0x10)
                st.update({'magic_ok': True, 'pid': pid, 'seq': seq, 'updates': updates, 'update_ns': upns})
                hv, hst = struct.unpack_from('<II', d, 0x30)
                hx, hy, hz = struct.unpack_from('<3f', d, 0x60)
                st.update({'head_valid': hv, 'head_status': hst, 'head_pos': [round(hx, 3), round(hy, 3), round(hz, 3)]})
                cs = []
                for off in (0xa0, 0x140):
                    cid = struct.unpack_from('<Q', d, off)[0]
                    conn, btn = struct.unpack_from('<II', d, off + 8)
                    tg, gr, sx, sy = struct.unpack_from('<4f', d, off + 0x10)
                    cst = struct.unpack_from('<I', d, off + 0x34)[0]
                    cs.append({'id': hex(cid), 'conn': conn, 'btn': btn, 'trig': round(tg, 2), 'grip': round(gr, 2),
                               'sx': round(sx, 2), 'sy': round(sy, 2), 'status': hex(cst)})
                st['ctl'] = cs
            else:
                st['magic_ok'] = False
        except Exception as e:
            st['error'] = str(e)
    print(json.dumps(st))

if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(2)
    if sys.argv[1] == 'stop-competing':
        cmd_stop_competing()
    elif sys.argv[1] == 'shm-state':
        cmd_shm_state()
    else:
        sys.exit(2)
'''


def new_log_dir(tag):
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    d = LOG_ROOT / f'{stamp}_{tag}'
    d.mkdir(parents=True, exist_ok=True)
    return d


def push_host_helper(link):
    link.exec('mkdir -p /run/q1q2 && chmod 755 /run/q1q2', 15)
    link.push(HOST_HELPER_PY.encode('utf-8'), '/run/q1q2/q1q2_host_helper.py', '755')


def helper(link, sub, timeout=90):
    return link.exec(f'python3 -B /run/q1q2/q1q2_host_helper.py {sub}', timeout)


def shm_state(link):
    push_host_helper(link) if False else None
    rc, out = helper(link, 'shm-state', 20)
    if rc != 0:
        return {'error': out}
    try:
        line = [l for l in out.splitlines() if l.strip().startswith('{')][-1]
        return json.loads(line)
    except Exception:
        return {'raw': out}


def preflight(link, strict_kernel=True):
    info('== Preflight (read-only checks; never touches Meta partitions, Q2LOGS, or firmware) ==')
    checks = {}

    def q(cmd):
        return link.exec(cmd, 25)

    rc, out = q('id -u')
    uid = out.strip().splitlines()[-1].strip() if out.strip() else ''
    checks['uid'] = uid
    if uid != '0':
        raise RuntimeError(f'Expected root shell (uid 0), got {uid!r}. Make sure q2-diagpc root serial shell is on {getattr(link, "port", "adb")}.')

    rc, out = q('uname -r')
    kr = out.strip().splitlines()[-1].strip() if out.strip() else ''
    checks['kernel'] = kr
    info(f'  kernel: {kr}')
    if strict_kernel and EXPECTED_KERNEL_SUBSTR not in kr:
        raise RuntimeError(f'Unexpected kernel {kr!r} (expected build containing {EXPECTED_KERNEL_SUBSTR}). '
                           f'Boot the Q2 5cbc7f6 SteamOS image first (this tool will not flash it automatically).')

    rc, out = q('findmnt -n -o FSTYPE -T /run; findmnt -n -o FSTYPE -T /tmp')
    fstypes = [l.strip() for l in out.splitlines() if l.strip() in ('tmpfs', 'ext4', 'overlay', 'rootfs', 'vfat', 'xfs')]
    info(f'  /run and /tmp filesystems: {fstypes}')
    if '/tmp' in ' '.join(fstypes) and not fstypes:
        pass
    rc, out = q('findmnt -n -o FSTYPE -T /run')
    if 'tmpfs' not in out:
        raise RuntimeError('/run is not tmpfs - refusing RAM-only test')
    rc, out = q('test -e /var/lib/q2/nosteamframeid && echo PRESENT || echo ABSENT')
    checks['nosteamframeid'] = out
    if 'PRESENT' in out:
        raise RuntimeError('/var/lib/q2/nosteamframeid exists on this boot. The island refuses to run with it and we will never delete or create it. Reboot into the normal image.')

    rc, out = q('systemctl is-active q2-diagpc.service 2>/dev/null || true; systemctl is-active q2-vr.service 2>/dev/null || true; systemctl is-active q2-island.service 2>/dev/null || true; systemctl is-active q2-headtrack.service 2>/dev/null || true')
    info('  services (q2-diagpc, q2-vr, q2-island, q2-headtrack):\n' + '\n'.join('    ' + l.strip() for l in out.splitlines() if l.strip()))
    rc, out = q('cat /sys/class/power_supply/*/capacity 2>/dev/null | head -n 3 || true')
    info(f'  battery capacity: {out.strip().splitlines() if out.strip() else "?"}')
    rc, out = q('free -m | head -n 2')
    info('  memory:\n    ' + out.strip().replace('\n', '\n    '))
    info('== Preflight passed ==')
    return checks


def push_package(link, verify=True):
    if not PKG.exists():
        info('pkg/ram not found - building it with make_pkg.py first...')
        import subprocess
        subprocess.run([sys.executable, '-X', 'utf8', '-B', str(BASE / 'make_pkg.py')], check=True)
    files = sorted(p for p in PKG.rglob('*') if p.is_file() and p.name != 'MANIFEST.sha256')
    info(f'== Uploading {len(files)} RAM package files to {REMOTE_ROOT} (tmpfs, sha256 verified) ==')
    link.exec(f'mkdir -p {REMOTE_ROOT} && chmod 755 {REMOTE_ROOT}', 15)
    t0 = time.monotonic()
    for i, p in enumerate(files, 1):
        rel = p.relative_to(PKG).as_posix()
        dest = f'{REMOTE_ROOT}/{rel}'
        parent = dest.rsplit('/', 1)[0]
        link.exec(f'mkdir -p {parent} && chmod 755 {parent}', 15)
        mode = '755' if (p.suffix in ('.sh', '.py') or p.name in ('q2island', 'q2island-inner', 'q2track_ossdk', 'q2mbbroker', 'q2mbroker', 'q2islandhost', 'libq2island.so', 'driver_q2hmd.so', 'q2islandmount')) else '644'
        link.push(p.read_bytes(), dest, mode)
        print(f'  [{i:2d}/{len(files)}] {rel:50s} {p.stat().st_size:7d} B', flush=True)
    link.push((PKG / 'MANIFEST.sha256').read_bytes(), f'{REMOTE_ROOT}/MANIFEST.sha256', '644')
    info(f'Upload finished in {time.monotonic() - t0:.1f} s')
    if verify:
        rc, out = link.exec(f'cd {REMOTE_ROOT} && sha256sum -c MANIFEST.sha256', 60)
        ok_count = len(re.findall(r': OK\s*$', out, re.M))
        if rc != 0 or ok_count != len(files):
            raise RuntimeError(f'On-device sha256 manifest verification failed ({ok_count}/{len(files)}):\n{out[-1500:]}')
        rc, out = link.exec(
            f'bash -n {REMOTE_ROOT}/start_vr.sh && bash -n {REMOTE_ROOT}/start_island.sh && '
            f'bash -n {REMOTE_ROOT}/island/q2island-inner && sh -n {REMOTE_ROOT}/island/q2island && '
            f'python3 -B -c "import ast;ast.parse(open(\"{REMOTE_ROOT}/ns_launch.py\").read());ast.parse(open(\"{REMOTE_ROOT}/sample_q2ossdk.py\").read())"',
            30)
        if rc != 0:
            raise RuntimeError('On-device shell/python syntax check failed:\n' + out)
        info(f'On-device sha256 ({ok_count}/{len(files)}) and bash/python syntax verification passed.')


def stop_competing_and_clean(link):
    push_host_helper(link)
    info('== Stopping competing stock SteamVR / old island units (runtime masks on q2-vr, q2-island) ==')
    rc, out = helper(link, 'stop-competing', 180)
    info(out[-2000:])


def start_island(link, wait_seconds=110):
    stop_competing_and_clean(link)
    link.exec('rm -f /dev/shm/q2ossdk /run/q1q2/btn_trace.started', 15)
    info('== Starting RAM island (unit q2touch-island.service) ==')
    rc, out = link.exec('systemd-run --unit=q2touch-island -p TimeoutStopSec=60s -p LimitCORE=0 -p MemorySwapMax=0 '
                        f'/bin/bash {REMOTE_ROOT}/start_island.sh', 25)
    if rc != 0:
        raise RuntimeError('Failed to start q2touch-island unit:\n' + out)
    info(out.strip())
    t0 = time.monotonic()
    last_note = ''
    while time.monotonic() - t0 < wait_seconds:
        time.sleep(5)
        rc, st = link.exec('systemctl is-active q2touch-island.service', 15)
        active = st.strip().splitlines()[-1].strip() if st.strip() else st.strip()
        s = shm_state(link)
        rc2, tail = link.exec('tail -n 4 /run/q1q2/log/island/run.txt 2>/dev/null || true', 15)
        tlines = [l.strip() for l in tail.splitlines() if l.strip() and not l.strip().startswith('$')]
        note = tlines[-1][:150] if tlines else ''
        if note != last_note:
            info(f'  [{time.monotonic() - t0:5.1f}s] unit={active} | {note}')
            last_note = note
        if s.get('magic_ok') and s.get('head_valid'):
            info(f'  libossdk head pose LIVE in /dev/shm/q2ossdk: status=0x{s.get("head_status",0):x} pos={s.get("head_pos")} updates={s.get("updates")}')
            return True
        if active in ('inactive', 'failed'):
            info(f'Island unit ended early ({active}) - pulling logs to inspect...')
            break
    info('Island wait window ended without confirmed libossdk head pose (see logs below).')
    return False


def pull_logs(link, logdir, label=''):
    logdir = Path(logdir)
    logdir.mkdir(parents=True, exist_ok=True)
    info(f'== Pulling logs to {logdir} ==')
    # Pull small files directly; tail big logs bounded via remote tail into /run/q1q2/log_pull_tmp
    targets = [
        ('log/island/run.txt', 'island_run.txt'),
        ('log/island/trackossdk.log', 'trackossdk.log'),
        ('log/island/trackossdk_restarts.txt', 'trackossdk_restarts.txt'),
        ('log/island/trackprobe_early.log', 'trackprobe_early.log'),
        ('log/island/trackprobe.log', 'trackprobe.log'),
        ('log/island/sensors.log', 'sensors.log'),
        ('log/island/standins.log', 'standins.log'),
        ('log/island/jedi-imu.log', 'jedi-imu.log'),
        ('log/island/dmesg-island.txt', 'dmesg-island.txt'),
        ('log/ram_island_boot.log', 'ram_island_boot.log'),
        ('vrlogs/launcher.log', 'vr_launcher.log'),
        ('vrlogs/vrserver.txt', 'vrserver.txt'),
        ('vrlogs/vrcompositor.txt', 'vrcompositor.txt'),
        ('vrlogs/vrserver-stdout.txt', 'vrserver-stdout.txt'),
        ('vrlogs/vrcompositor-stdout.txt', 'vrcompositor-stdout.txt'),
        ('vrlogs/monitor.log', 'vr_monitor.log'),
        ('btn_trace.jsonl', 'btn_trace.jsonl'),
    ]
    pulled = []
    for rel, local in targets:
        rpath = f'{REMOTE_ROOT}/{rel}'
        rc, out = link.exec(f'test -f {rpath} && echo YES || echo NO', 15)
        if 'YES' not in out:
            continue
        try:
            data = link.pull(rpath, maxbytes=6 << 20)
            (logdir / local).write_bytes(data)
            pulled.append(local)
        except Exception as e:
            info(f'  (could not pull {rel}: {e})')
    # Big logcat bounded tail (last 2 MB)
    rc, out = link.exec(f'test -f {REMOTE_ROOT}/log/island/logcat.log && echo YES || echo NO', 15)
    if 'YES' in out:
        try:
            data = link.pull(f'{REMOTE_ROOT}/log/island/logcat.log', maxbytes=2 << 20)
            (logdir / 'logcat_tail.log').write_bytes(data)
            pulled.append('logcat_tail.log')
        except Exception as e:
            info(f'  (logcat pull skipped: {e})')
    # Also grab journal of our two RAM units + systemctl state summary into a text file
    rc, journal = link.exec('journalctl --no-pager -n 300 -u q2touch-island.service -u q2touch-vr.service 2>/dev/null || true', 40)
    (logdir / 'ram_units_journal.txt').write_text(journal, encoding='utf-8', newline='\n')
    rc, st = link.exec('systemctl --no-pager --plain status q2touch-island.service q2touch-vr.service 2>&1 | head -n 80 || true', 25)
    (logdir / 'ram_units_status.txt').write_text(st, encoding='utf-8', newline='\n')
    info('Pulled files: ' + (', '.join(pulled + ['ram_units_journal.txt', 'ram_units_status.txt']) if pulled else 'none found yet'))
    return logdir


def summarize_driver_logs(logdir):
    logdir = Path(logdir)
    vrs = logdir / 'vrserver.txt'
    if not vrs.exists():
        info('No vrserver.txt pulled yet.')
        return
    text = vrs.read_bytes().decode('utf-8', 'replace')
    lines = text.splitlines()
    keys = [l for l in lines if any(k in l for k in (
        'q2hmd', 'Q1-Touch', 'Touch controller', '6DoF head pose', 'dashboard bindings',
        'SetActionManifestPath', 'SteamVR Input', 'ToggleDashboard', 'Fatal', 'Assertion', 'SIGILL', 'SIGSEGV'))]
    info('== Key vrserver.txt lines (driver / input / dashboard) ==')
    for l in keys[-45:]:
        info('  ' + l[:220])


def cmd_check(args):
    with open_link(args.port, args.adb, args.adb_serial) as link:
        preflight(link, strict_kernel=not args.allow_other_kernel)
        info('Checking current unit states and kernel modules...')
        rc, out = link.exec('systemctl is-active q2-diagpc.service q2-vr.service q2-island.service q2-headtrack.service 2>/dev/null || true; ls /dev/shm/q2ossdk /dev/shm/q2pose 2>/dev/null || true', 20)
        info(out)


def cmd_probe(args):
    """RAM-only island + native libossdk tracking, then on-cue button/stick/haptic verification (no SteamVR)."""
    logdir = new_log_dir('probe')
    with open_link(args.port, args.adb, args.adb_serial) as link:
        preflight(link, strict_kernel=not args.allow_other_kernel)
        push_package(link)
        start_island(link, args.wait_island)

        # Run probe + print for diagnostics even before cues
        info('== Running native q2track_ossdk probe inside island ==')
        rc, out = link.exec(f'{REMOTE_ROOT}/ossdk_tool.sh probe > {REMOTE_ROOT}/probe_manual.log 2>&1; echo rc=$?', 40)
        rc, probe_txt = link.exec(f'cat {REMOTE_ROOT}/probe_manual.log', 25)
        (logdir / 'probe_manual.log').write_text(probe_txt, encoding='utf-8', newline='\n')
        info(probe_txt[-3500:])

        if not args.no_cues:
            run_button_cues(link, logdir)

        # Optional standalone haptic test (uses libossdk Haptics(1) directly via chroot after pausing serve? No:
        # write directly into /dev/shm/q2ossdk haptic fields so the running serve loop delivers them via libossdk!)
        info('== Haptic test through the live q2ossdk -> libossdk Haptics(1) path ==')
        haptic_via_shm(link, 0, 0.6, 0.35)
        time.sleep(0.7)
        haptic_via_shm(link, 1, 0.6, 0.35)
        time.sleep(0.7)
        info('Sent 0.35 s rumble to left then right controller through /dev/shm/q2ossdk (did you feel them?).')

        pull_logs(link, logdir)
        info(f'\nLogs saved in: {logdir}')
        if args.stop_after:
            cmd_stop_internal(link)
        else:
            info('RAM island left running (tmpfs only). Run STOP_RAM_TEST.bat or `sideload_q2.py stop` to stop it, or RUN_RAM_TEST.bat to launch SteamVR.')


def haptic_via_shm(link, slot, amp, seconds):
    py = (
        "import struct,time,os;"
        "p='/dev/shm/q2ossdk';"
        "f=open(p,'r+b');"
        "d=f.read(0x220);"
        f"f.seek({0x1e8 + slot * 4});f.write(struct.pack('<f',float({amp})));"
        f"f.seek({0x1f0 + slot * 8});f.write(struct.pack('<q',time.monotonic_ns()+int({seconds}*1e9)));"
        "f.flush();"
        f"f.seek({0x1e0 + slot * 4});s=struct.unpack('<I',f.read(4))[0];"
        f"f.seek({0x1e0 + slot * 4});f.write(struct.pack('<I',(s+1)&0xffffffff));"
        "f.flush();f.close()"
    )
    b64 = base64.b64encode(py.encode()).decode()
    link.exec(f'python3 -B -c "import base64;exec(base64.b64decode(\'{b64}\'))"', 20)


def run_button_cues(link, logdir):
    cues = [
        (0, 5, 'BASELINE', 'Put BOTH controllers down or hands off (baseline).', None),
        (5, 11, 'RIGHT_A', 'Press and HOLD **A** on the RIGHT controller.', ('R', 'btn', 8)),
        (11, 17, 'RIGHT_B', 'Press and HOLD **B** on the RIGHT controller.', ('R', 'btn', 10)),
        (17, 23, 'LEFT_X', 'Press and HOLD **X** on the LEFT controller.', ('L', 'btn', 8)),
        (23, 29, 'LEFT_Y', 'Press and HOLD **Y** on the LEFT controller.', ('L', 'btn', 10)),
        (29, 35, 'MENU_L', 'Press and HOLD **Menu** (left controller menu button).', ('L', 'btn', 2)),
        (35, 41, 'MENU_R', 'Press and HOLD **Oculus** (right controller logo button).', ('R', 'btn', 1)),
        (41, 47, 'TRIG_R', 'Squeeze **RIGHT trigger** fully.', ('R', 'trig', 0.6)),
        (47, 53, 'GRIP_L', 'Squeeze **LEFT grip** (side squeeze).', ('L', 'grip', 0.4)),
        (53, 59, 'STICK_R_UP', 'Push **RIGHT thumbstick UP** (forward) and hold.', ('R', 'sy', 0.4)),
        (59, 65, 'STICK_L_UP', 'Push **LEFT thumbstick UP** (forward) and hold.', ('L', 'sy', 0.4)),
        (65, 71, 'TOUCH', 'Rest thumbs lightly on face buttons / sticks (touch test), then release at 70 s.', None),
    ]
    total = 74.0
    link.exec('rm -f /run/q1q2/btn_trace.started /run/q1q2/btn_trace.jsonl', 15)
    link.exec('systemd-run --unit=q2touch-btntrace -p TimeoutStopSec=10s python3 -B '
              f'/run/q1q2/sample_q2ossdk.py {total} /run/q1q2/btn_trace.jsonl', 20)
    # Wait for sampler to start (it writes btn_trace.started on open)
    for _ in range(40):
        rc, out = link.exec('test -e /run/q1q2/btn_trace.started && echo GO || echo WAIT', 10)
        if 'GO' in out:
            break
        time.sleep(0.25)
    t_start = time.monotonic()
    info('\n================ LIVE BUTTON / STICK CUE TEST ================')
    info('Follow the prompts on THIS screen and hold each control for the full window.\n')
    cur_idx = -1
    while True:
        el = time.monotonic() - t_start
        if el > total:
            break
        active = None
        for idx, c in enumerate(cues):
            if c[0] <= el < c[1]:
                active = (idx, c)
                break
        if active and active[0] != cur_idx:
            cur_idx = active[0]
            c = active[1]
            info(f'[{c[0]:2d}-{c[1]:2d}s] >>> {c[3]}')
            time.sleep(0.2)
        time.sleep(0.25)
    time.sleep(2)
    info('== Cue capture finished - pulling trace and analyzing bit positions ==')
    data = link.pull(f'{REMOTE_ROOT}/btn_trace.jsonl', maxbytes=32 << 20)
    (logdir / 'btn_trace.jsonl').write_bytes(data)
    report = analyze_cue_trace(data, cues)
    (logdir / 'btn_cue_report.txt').write_text(report, encoding='utf-8', newline='\n')
    info(report)


def analyze_cue_trace(raw, cues):
    rows = []
    for line in raw.decode('utf-8', 'replace').splitlines():
        line = line.strip()
        if not line.startswith('['):
            continue
        try:
            r = json.loads(line)
            if isinstance(r, list) and len(r) >= 26:
                rows.append(r)
        except Exception:
            pass
    out = []
    out.append(f'Samples parsed: {len(rows)}')
    if not rows:
        out.append('No valid /dev/shm/q2ossdk samples were captured! Island serve loop may not be running yet - check trackossdk.log.')
        return '\n'.join(out)

    def slot_row(r, hand):
        base = 4 if hand == 'L' else 15
        d = r[base:base + 11]
        return {'id': d[0], 'conn': d[1], 'btn': d[2], 'trig': d[3], 'grip': d[4], 'sx': d[5], 'sy': d[6],
                'tp': d[7], 'cst': d[8], 'typ': d[9], 'hand': d[10]}

    # Baseline stats
    b0, b1 = cues[0][0], cues[0][1]
    brows = [r for r in rows if b0 + 0.6 <= r[0] / 1000.0 <= b1 - 0.3]
    base_l = Counter(slot_row(r, 'L')['btn'] for r in brows).most_common(1)[0][0] if brows else 0
    base_r = Counter(slot_row(r, 'R')['btn'] for r in brows).most_common(1)[0][0] if brows else 0
    l_conn_frac = sum(1 for r in brows if slot_row(r, 'L')['conn']) / len(brows) if brows else 0
    r_conn_frac = sum(1 for r in brows if slot_row(r, 'R')['conn']) / len(brows) if brows else 0
    l_ids = sorted({slot_row(r, 'L')['id'] for r in rows})
    r_ids = sorted({slot_row(r, 'R')['id'] for r in rows})
    l_typ_hand = sorted({(slot_row(r, 'L')['typ'], slot_row(r, 'L')['hand']) for r in rows})
    r_typ_hand = sorted({(slot_row(r, 'R')['typ'], slot_row(r, 'R')['hand']) for r in rows})
    out.append(f'Head valid in samples: {sum(1 for r in rows if r[2])}/{len(rows)}')
    out.append(f'L ids seen: {[hex(x) for x in l_ids if x]} (type,hand)={l_typ_hand}')
    out.append(f'R ids seen: {[hex(x) for x in r_ids if x]} (type,hand)={r_typ_hand}')
    out.append(f'Baseline: L connected {l_conn_frac*100:.0f}% btn=0x{base_l:x} | R connected {r_conn_frac*100:.0f}% btn=0x{base_r:x}')
    out.append('')

    for t0, t1, name, prompt, expect in cues[1:]:
        sub = [r for r in rows if t0 + 1.2 <= r[0] / 1000.0 <= t1 - 0.4]
        if not sub:
            out.append(f'{name}: no samples in window')
            continue
        lines = [f'[{name}] {prompt.strip()} (n={len(sub)})']
        for hand, base in (('L', base_l), ('R', base_r)):
            srows = [slot_row(r, hand) for r in sub]
            conn_pct = sum(1 for s in srows if s['conn']) / len(srows) * 100
            btns = [s['btn'] for s in srows]
            # bits high in >= 40% of samples
            bit_pcts = []
            for k in range(24):
                pct = sum(1 for b in btns if (b >> k) & 1) / len(btns) * 100
                if pct >= 40:
                    bit_pcts.append(f'{k}({pct:.0f}%)')
            tg = max(s['trig'] for s in srows)
            gr = max(s['grip'] for s in srows)
            sx_min = min(s['sx'] for s in srows); sx_max = max(s['sx'] for s in srows)
            sy_min = min(s['sy'] for s in srows); sy_max = max(s['sy'] for s in srows)
            tp = max(s['tp'] for s in srows)
            lines.append(f'   {hand}: conn={conn_pct:.0f}% btn_mask=0x{max(btns):x} high_bits=[{", ".join(bit_pcts)}] '
                         f'trig_max={tg:.2f} grip_max={gr:.2f} sx=[{sx_min:.2f},{sx_max:.2f}] sy=[{sy_min:.2f},{sy_max:.2f}] tp={tp}')
        if expect:
            hand, kind, val = expect
            sub_s = [slot_row(r, hand) for r in sub]
            ok = False
            detail = ''
            if kind == 'btn':
                base = base_l if hand == 'L' else base_r
                frac = sum(1 for s in sub_s if ((s['btn'] >> val) & 1) and not ((base >> val) & 1)) / len(sub_s)
                ok = frac >= 0.4
                detail = f'expected bit {val} newly set in {frac*100:.0f}% of samples'
            elif kind == 'trig':
                frac = sum(1 for s in sub_s if s['trig'] >= val) / len(sub_s)
                ok = frac >= 0.4
                detail = f'trigger >= {val} in {frac*100:.0f}% of samples (max {max(s["trig"] for s in sub_s):.2f})'
            elif kind == 'grip':
                frac = sum(1 for s in sub_s if s['grip'] >= val) / len(sub_s)
                ok = frac >= 0.4
                detail = f'grip >= {val} in {frac*100:.0f}% of samples (max {max(s["grip"] for s in sub_s):.2f})'
            elif kind == 'sy':
                frac = sum(1 for s in sub_s if s['sy'] >= val) / len(sub_s)
                ok = frac >= 0.4
                detail = f'stick Y >= {val} in {frac*100:.0f}% of samples (max {max(s["sy"] for s in sub_s):.2f})'
            lines.append(f'   EXPECT {expect}: {"PASS" if ok else "CHECK"} ({detail})')
        out.append('\n'.join(lines))
    return '\n'.join(out)


def cmd_run(args):
    """Full RAM SteamVR test: island + q2track_ossdk + driver_q2hmd (Q1 Touch) + native dashboard bindings."""
    logdir = new_log_dir('ram_vr')
    with open_link(args.port, args.adb, args.adb_serial) as link:
        preflight(link, strict_kernel=not args.allow_other_kernel)
        push_package(link)
        ok_island = start_island(link, args.wait_island)
        if not ok_island and not args.force_vr:
            pull_logs(link, logdir)
            raise RuntimeError('Island did not report libossdk 6DoF head pose within the wait window - not starting SteamVR blindly. '
                               f'Inspect logs in {logdir} (or pass --force-vr to try SteamVR anyway).')
        info('== Starting SteamVR in RAM namespace (unit q2touch-vr.service) ==')
        link.exec('rm -f /run/q1q2/stop_vr', 15)
        rc, out = link.exec('systemd-run --unit=q2touch-vr -p TimeoutStopSec=30s -p LimitCORE=0 '
                            f'/bin/bash {REMOTE_ROOT}/start_vr.sh', 25)
        if rc != 0:
            pull_logs(link, logdir)
            raise RuntimeError('Failed to start q2touch-vr unit:\n' + out)
        info(out.strip())
        t0 = time.monotonic()
        last_sum = ''
        while time.monotonic() - t0 < args.monitor:
            time.sleep(10)
            s = shm_state(link)
            rc, st = link.exec('pgrep -x vrserver >/dev/null && echo vrserver=up || echo vrserver=DOWN; pgrep -x vrcompositor >/dev/null && echo vrcompositor=up || echo vrcompositor=DOWN', 15)
            lines = [l.strip() for l in st.splitlines() if '=' in l]
            cdesc = ''
            if s.get('ctl'):
                cdesc = ' | '.join(f'{"L" if i==0 else "R"}:conn={c["conn"]}/st={c["status"]}/btn=0x{c["btn"]:x}' for i, c in enumerate(s['ctl']))
            summ = (f'[{time.monotonic() - t0:5.1f}s] ' + ' '.join(lines) +
                    f' | HMD head valid={s.get("head_valid")} st={s.get("head_status")} | {cdesc}')
            info('  ' + summ)
            last_sum = summ
        pull_logs(link, logdir)
        summarize_driver_logs(logdir)
        info('\n================ RAM STEAMVR SESSION STATUS ================')
        info('SteamVR is LEFT RUNNING in RAM on the headset so you can use it now.')
        info('  - Put on the Quest 2: check head 6DoF tracking (lean/duck, not just turn).')
        info('  - Short-press Menu (left) or Oculus (right): should open/close the SteamVR dashboard natively.')
        info('  - Double-click Menu/Oculus: room view. Hold ~1 s: quick recenter.')
        info('  - Test triggers, grips, A/B/X/Y, thumbsticks, and haptics in the dashboard.')
        info(f'  - PC logs: {logdir}')
        info('To stop cleanly and restore stock units (or reboot headset for 100% stock state): STOP_RAM_TEST.bat')


def cmd_stop_internal(link):
    info('== Stopping RAM SteamVR and RAM island; removing runtime masks ==')
    rc, out = link.exec(f'test -f {REMOTE_ROOT}/stop_ram.sh && bash {REMOTE_ROOT}/stop_ram.sh || ('
                        'systemctl stop q2touch-vr.service q2touch-island.service; '
                        'q2kms hz 90 >/dev/null 2>&1 || true; '
                        'systemctl unmask --runtime q2-vr.service q2-island.service q2-headtrack.service q2-ctltrack.service q2-blobs.service q2-camframe.service q2-camframe2.service q2-camlive.service q2-camd.service >/dev/null 2>&1 || true; '
                        'echo fallback-stop-done)', 120)
    info(out[-2500:])
    # Also stop sampler unit if still running
    link.exec('systemctl stop q2touch-btntrace.service >/dev/null 2>&1 || true; rm -f /dev/shm/q2ossdk /dev/shm/q2ctl-go', 20)


def cmd_stop(args):
    with open_link(args.port, args.adb, args.adb_serial) as link:
        cmd_stop_internal(link)
        logdir = new_log_dir('after_stop')
        pull_logs(link, logdir)
        info(f'Final logs saved in: {logdir}')


def cmd_pull(args):
    with open_link(args.port, args.adb, args.adb_serial) as link:
        logdir = new_log_dir('pull')
        pull_logs(link, logdir)
        summarize_driver_logs(logdir)
        info(f'Logs saved in: {logdir}')


def cmd_haptic(args):
    with open_link(args.port, args.adb, args.adb_serial) as link:
        push_host_helper(link)
        slots = (0, 1) if args.hand == 'both' else (0 if args.hand == 'left' else 1,)
        for s in slots:
            haptic_via_shm(link, s, args.amp, args.seconds)
        info(f'Sent haptic request: hand={args.hand} amp={args.amp} dur={args.seconds}s via /dev/shm/q2ossdk.')


def main():
    # Common transport flags accepted BOTH before and after the subcommand
    # (so `sideload_q2.py check --port COM5` and `.bat --port COM5` both work).
    # default=SUPPRESS keeps subparser defaults from clobbering main-parser values.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--port', default=argparse.SUPPRESS,
                        help='COM port for root serial shell (default auto-detect, COM5 preferred)')
    common.add_argument('--adb', action='store_true', default=argparse.SUPPRESS,
                        help='use adb transport instead of serial COM')
    common.add_argument('--adb-serial', default=argparse.SUPPRESS, help='adb serial id (optional)')
    common.add_argument('--allow-other-kernel', action='store_true', default=argparse.SUPPRESS,
                        help='override kernel build substring check')

    ap = argparse.ArgumentParser(description='Quest 2 Q1-Touch SteamOS RAM sideload tool (never flashes partitions)',
                                 parents=[common])
    sub = ap.add_subparsers(dest='cmd', required=True)

    sub.add_parser('check', parents=[common])

    p_probe = sub.add_parser('probe', parents=[common])
    p_probe.add_argument('--wait-island', type=int, default=110)
    p_probe.add_argument('--no-cues', action='store_true')
    p_probe.add_argument('--stop-after', action='store_true')

    p_run = sub.add_parser('run', parents=[common])
    p_run.add_argument('--wait-island', type=int, default=110)
    p_run.add_argument('--monitor', type=int, default=90)
    p_run.add_argument('--force-vr', action='store_true')

    sub.add_parser('stop', parents=[common])
    sub.add_parser('pull-logs', parents=[common])

    p_h = sub.add_parser('haptic', parents=[common])
    p_h.add_argument('hand', choices=['left', 'right', 'both'])
    p_h.add_argument('--amp', type=float, default=0.6)
    p_h.add_argument('--seconds', type=float, default=0.3)

    args = ap.parse_args()
    for k, v in (('port', 'auto'), ('adb', False), ('adb_serial', None), ('allow_other_kernel', False)):
        if not hasattr(args, k):
            setattr(args, k, v)
    fn = {
        'check': cmd_check,
        'probe': cmd_probe,
        'run': cmd_run,
        'stop': cmd_stop,
        'pull-logs': cmd_pull,
        'haptic': cmd_haptic,
    }[args.cmd]
    try:
        fn(args)
    except KeyboardInterrupt:
        info('\nInterrupted by user (Ctrl+C). Note: RAM services on headset may still be running; run STOP_RAM_TEST.bat to stop them.')
        sys.exit(130)
    except (OSError, RuntimeError) as e:
        print(f'\nERROR: {e}', file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == '__main__':
    main()
