"""Writes verified bare SteamOS rootfs to internal userdata inside already-running RAM rescue, then verifies SHA-256 on flash."""
import os, sys, time, json, socket, hashlib, subprocess

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
SER = '1WMHHA69DN3026'
RR_DIR = r'C:\Users\shiddypantz677\Quest2_Unlock_Bundle\work\ram_rescue'
sys.path.insert(0, RR_DIR)
from ncm_rpc_client import connect_ncm_rpc, enum_net_state, find_ncm_adapter

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup'
RUN_DIR = os.path.join(BASE, 'rootfs_write_' + time.strftime('%Y%m%d_%H%M%S'))
os.makedirs(RUN_DIR, exist_ok=False)
lf = open(os.path.join(RUN_DIR, 'write_rootfs.log'), 'w', encoding='utf-8', buffering=1)

def log(m):
    s = f'[{time.strftime("%H:%M:%S")}] {m}'
    print(s, flush=True)
    lf.write(s + '\n')

EXPECTED_SHA = '5c53ff2ed7dc78f313a19fc9224aa07e7fb63271b811a4ada295441a0361e6a8'
BARE_IMG = open(os.path.join(BASE, 'latest_bare_rootfs.txt')).read().strip()
TOTAL = 10 * 1024 ** 3
T = '/system/bin/toybox'

res = {'ok': False, 'run_dir': RUN_DIR}
rpc = None

def run(a, t=60):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=t)
        return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()
    except subprocess.TimeoutExpired:
        return -999, f'TIMEOUT {t}s'

def fb_present():
    rc, out = run(['fastboot', 'devices', '-l'], 10)
    return SER in out and 'fastboot' in out

def clean_out(out):
    return '\n'.join(ln for ln in out.splitlines() if 'linker' not in ln and ln.strip()).strip()

try:
    rpc = connect_ncm_rpc(total_timeout=15.0, log_fn=lambda m: None)
    assert rpc is not None and rpc.ping(), 'NCM RPC not connected'
    log('Connected to running RAM rescue RPC')

    # 1. Verify no internal block devices mounted
    code, mnts = rpc.exec(f'{T} cat /proc/mounts', timeout=15.0)
    mnts = clean_out(mnts)
    open(os.path.join(RUN_DIR, 'rescue_mounts_before.txt'), 'w').write(mnts)
    bad_mounts = [ln for ln in mnts.splitlines() if ln.startswith('/dev/sd') or ln.startswith('/dev/block/') or 'userdata' in ln]
    assert not bad_mounts, f'internal block mounts present in RAM rescue: {bad_mounts}'
    log('Verified: zero internal block devices mounted in RAM rescue')

    # 2. Locate exact PARTNAME=userdata block device via toybox grep -l -x
    code, out = rpc.exec(f'{T} grep -l -x PARTNAME=userdata /sys/class/block/sd*/uevent 2>/dev/null', timeout=15.0)
    uevent_paths = [ln.strip() for ln in clean_out(out).splitlines() if ln.strip().startswith('/sys/class/block/')]
    log(f'PARTNAME=userdata uevent matches: {uevent_paths}')
    assert len(uevent_paths) == 1, f'expected 1 match, got {uevent_paths}'
    bdir = uevent_paths[0].rsplit('/', 1)[0]
    bname = bdir.rsplit('/', 1)[1]

    code, uev = rpc.exec(f'{T} cat {bdir}/uevent', timeout=15.0)
    uev_d = dict(ln.split('=', 1) for ln in clean_out(uev).splitlines() if '=' in ln)
    assert uev_d.get('PARTNAME') == 'userdata' and uev_d.get('DEVNAME') == bname
    maj, mnr = int(uev_d['MAJOR']), int(uev_d['MINOR'])

    code, sz_out = rpc.exec(f'{T} cat {bdir}/size', timeout=15.0)
    sectors = int(clean_out(sz_out).splitlines()[0].strip())
    part_bytes = sectors * 512
    code, rp_out = rpc.exec(f'{T} readlink -f {bdir}', timeout=15.0)
    realpath = clean_out(rp_out)
    log(f'Block device: {bname} major:minor={maj}:{mnr} size={part_bytes} bytes ({part_bytes/1024**3:.2f} GiB) path={realpath}')
    assert 'usb' not in realpath.lower(), f'resolves to USB path: {realpath}'
    assert part_bytes >= 16 * 1024**3, f'too small for userdata: {part_bytes}'

    bdev = '/tmp/ud_part'
    code, out = rpc.exec(f'{T} rm -f {bdev} && {T} mknod {bdev} b {maj} {mnr} && {T} blockdev --getsize64 {bdev}', timeout=15.0)
    co = clean_out(out)
    log(f'mknod + blockdev --getsize64 output: {co!r}')
    assert co.isdigit() and int(co) == part_bytes, f'blockdev size via node {co} != sysfs size {part_bytes}'

    # 3. Upload uploader
    up_local = os.path.join(BASE, 'tools_built', 'udwriter_v6_strip')
    rpc.write_file('/tmp/udwriter_v6', open(up_local, 'rb').read())
    code, out = rpc.exec(f'{T} chmod 755 /tmp/udwriter_v6 && {T} ls -l /tmp/udwriter_v6', timeout=15.0)
    log(f'uploader staged: {clean_out(out)}')

    peer = rpc.sock.getpeername()
    peer_ip6 = peer[0].split('%')[0]
    scope = peer[3] if len(peer) >= 4 and peer[3] else 0
    if not scope:
        ad = find_ncm_adapter(enum_net_state())
        scope = int(ad['ifIndex']) if ad else 0
    log(f'Device IPv6={peer_ip6} scope={scope}')

    # Clean only our own previous marker files if present
    rpc.exec(f'{T} rm -f /tmp/udw.out /tmp/udw.exit', timeout=10.0)
    port = 5055
    launch = f'{T} sh -c \'/tmp/udwriter_v6 {bdev} {port} {TOTAL} > /tmp/udw.out 2>&1; echo $? > /tmp/udw.exit\' </dev/null >/dev/null 2>&1 &'
    code, out = rpc.exec(launch, timeout=15.0)
    log('Uploader launched (IPv6 listener on port 5055)')
    time.sleep(1.5)

    t0 = time.time()
    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * 1024 * 1024)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.settimeout(90.0)
    # retry connect briefly in case listener is still starting
    for attempt in range(20):
        try:
            s.connect((peer_ip6, port, 0, scope))
            break
        except OSError as e:
            if attempt == 19:
                raise
            time.sleep(0.5)
    log('TCP data connection established to uploader')
    sent = 0
    last_log = time.time()
    with open(BARE_IMG, 'rb') as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            s.sendall(b)
            sent += len(b)
            now = time.time()
            if now - last_log >= 15:
                rate = sent / (now - t0) / 1048576
                log(f'  sent {sent/1048576:.0f} / {TOTAL/1048576:.0f} MiB ({sent*100//TOTAL}%) at {rate:.1f} MiB/s')
                last_log = now
    s.shutdown(socket.SHUT_WR)
    s.close()
    dt = time.time() - t0
    log(f'Sent all {sent} bytes in {dt:.1f}s ({sent/dt/1048576:.1f} MiB/s avg). Waiting for device write/fsync completion...')
    assert sent == TOTAL

    t0 = time.time()
    udw_out, udw_exit = '', ''
    while time.time() - t0 < 300:
        code, out = rpc.exec(f'{T} cat /tmp/udw.exit 2>/dev/null || echo RUNNING; {T} cat /tmp/udw.out 2>/dev/null', timeout=20.0)
        lines = clean_out(out).splitlines()
        if lines and lines[0].strip() != 'RUNNING':
            udw_exit = lines[0].strip()
            udw_out = '\n'.join(lines[1:])
            break
        time.sleep(3)
    log(f'udwriter exit={udw_exit!r} out={udw_out!r}')
    assert udw_exit == '0' and 'match=1' in udw_out, f'uploader failed: exit={udw_exit} out={udw_out}'

    code, out = rpc.exec(f'{T} sync; echo 3 > /proc/sys/vm/drop_caches; echo cache_dropped', timeout=120.0)
    log(f'sync + drop_caches: {clean_out(out)}')

    log('Reading back 10 GiB from flash (post cache-drop) to compute SHA-256...')
    t0 = time.time()
    code, out = rpc.exec(f'{T} dd if={bdev} bs=4194304 count=2560 2>/dev/null | {T} sha256sum', timeout=900.0)
    log(f'on-flash sha256 (exit {code}, {time.time()-t0:.1f}s): {clean_out(out)}')
    got_sha = clean_out(out).split()[0].lower() if clean_out(out) else ''
    assert code == 0 and got_sha == EXPECTED_SHA, f'FLASH SHA-256 MISMATCH: {got_sha} != {EXPECTED_SHA}'

    res.update({
        'pc_sha256': EXPECTED_SHA,
        'flash_readback_sha256': got_sha,
        'bytes_written': TOTAL,
        'part_name': bname,
        'part_bytes': part_bytes,
        'part_realpath': realpath,
    })

    log('Rootfs verified on flash. Rebooting RAM rescue to bootloader via RPC cmd 11...')
    try:
        rpc.call(11, b'', timeout=8.0)
    except Exception as e:
        log(f'(expected disconnect during cmd 11: {e!r})')
    try:
        rpc.close()
    except Exception:
        pass
    rpc = None

    t0 = time.time()
    while time.time() - t0 < 90 and not fb_present():
        time.sleep(2)
    assert fb_present(), 'device did not return to fastboot after cmd 11'
    rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
    assert 'current-slot: a' in out, out
    rc, out = run(['fastboot', '-s', SER, 'getvar', 'unlocked'], 15)
    assert 'unlocked: yes' in out, out
    log('Back in fastboot on slot _a, unlocked=yes. Ready to flash boot_a.')
    res['ok'] = True
finally:
    if rpc is not None:
        try:
            rpc.close()
        except Exception:
            pass
    open(os.path.join(RUN_DIR, 'result.json'), 'w', encoding='utf-8').write(json.dumps(res, indent=2))
    lf.close()

print('RESULT=' + json.dumps(res))
sys.exit(0 if res['ok'] else 1)
