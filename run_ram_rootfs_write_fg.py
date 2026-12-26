"""Stage 2 (foreground RPC + separate TCP data stream): write verified bare rootfs to userdata in RAM rescue and hash-verify on flash."""
import os, sys, time, json, socket, threading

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
        import subprocess
        r = subprocess.run(a, capture_output=True, text=True, timeout=t)
        return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()
    except Exception as e:
        return -999, repr(e)

def fb_present():
    rc, out = run(['fastboot', 'devices', '-l'], 10)
    return SER in out and 'fastboot' in out

def clean_out(out):
    return '\n'.join(ln for ln in out.splitlines() if 'linker' not in ln and ln.strip()).strip()

try:
    rpc = connect_ncm_rpc(total_timeout=15.0, log_fn=lambda m: None)
    assert rpc is not None and rpc.ping(), 'NCM RPC not connected'
    log('Connected to running RAM rescue RPC')

    code, mnts = rpc.exec(f'{T} cat /proc/mounts', timeout=15.0)
    mnts = clean_out(mnts)
    open(os.path.join(RUN_DIR, 'rescue_mounts_before.txt'), 'w').write(mnts)
    bad_mounts = [ln for ln in mnts.splitlines() if ln.startswith('/dev/sd') or ln.startswith('/dev/block/') or 'userdata' in ln]
    assert not bad_mounts, f'internal block mounts present in RAM rescue: {bad_mounts}'

    code, out = rpc.exec(f'{T} grep -l -x PARTNAME=userdata /sys/class/block/sd*/uevent 2>/dev/null', timeout=15.0)
    uevent_paths = [ln.strip() for ln in clean_out(out).splitlines() if ln.strip().startswith('/sys/class/block/')]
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
    log(f'Block device: {bname} {maj}:{mnr} size={part_bytes} ({part_bytes/1024**3:.2f} GiB) path={realpath}')
    assert 'usb' not in realpath.lower() and part_bytes >= 16 * 1024**3

    bdev = '/tmp/ud_part'
    code, out = rpc.exec(f'{T} rm -f {bdev} && {T} mknod {bdev} b {maj} {mnr} && {T} blockdev --getsize64 {bdev}', timeout=15.0)
    co = clean_out(out)
    assert co.isdigit() and int(co) == part_bytes, f'blockdev size mismatch: {co}'

    # Fresh unique path on device for uploader (never reuse if running)
    up_remote = f'/tmp/udw_{int(time.time())}'
    up_local = os.path.join(BASE, 'tools_built', 'udwriter_v6_strip')
    rpc.write_file(up_remote, open(up_local, 'rb').read())
    code, out = rpc.exec(f'{T} chmod 755 {up_remote} && {T} ls -l {up_remote}', timeout=15.0)
    log(f'uploader staged at {up_remote}: {clean_out(out)}')

    peer = rpc.sock.getpeername()
    peer_ip6 = peer[0].split('%')[0]
    scope = peer[3] if len(peer) >= 4 and peer[3] else 0
    if not scope:
        ad = find_ncm_adapter(enum_net_state())
        scope = int(ad['ifIndex']) if ad else 0
    port = 5055
    log(f'Device IPv6={peer_ip6} scope={scope}, uploader will listen on TCP port {port}')

    # Start foreground uploader on a worker thread touching rpc.sock ONLY from that thread
    t_result = {}
    def run_up():
        try:
            t_result['res'] = rpc.exec(f'{up_remote} {bdev} {port} {TOTAL}', timeout=1800.0)
        except Exception as e:
            t_result['err'] = repr(e)
    th = threading.Thread(target=run_up, daemon=True)
    th.start()
    log('Foreground uploader started via rpc.exec on worker thread')
    time.sleep(2.0)

    t0 = time.time()
    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * 1024 * 1024)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.settimeout(90.0)
    for attempt in range(30):
        try:
            s.connect((peer_ip6, port, 0, scope))
            break
        except OSError:
            if attempt == 29:
                raise
            time.sleep(0.5)
    log('TCP data connection established; streaming 10 GiB rootfs...')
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
    log(f'Streamed {sent} bytes in {dt:.1f}s ({sent/dt/1048576:.1f} MiB/s avg). Waiting for device fsync + exit...')
    assert sent == TOTAL

    th.join(timeout=300)
    assert not th.is_alive(), 'uploader still running after 300s post-stream'
    assert 'err' not in t_result, f'rpc.exec raised: {t_result.get("err")}'
    rc_u, out_u = t_result['res']
    out_u = clean_out(out_u)
    log(f'uploader returned rc={rc_u}, stdout={out_u!r}')
    assert rc_u == 0 and 'match=1' in out_u, f'uploader reported failure: rc={rc_u} out={out_u}'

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
