"""Stage 2: Write Valve's verified 10 GiB bare btrfs rootfs to internal `userdata` via RAM-only rescue.

Safety guarantees:
- Boots rescue_boot_v2.img via fastboot `boot` (RAM only, never flashes boot in this step).
- Identifies userdata ONLY by exact GPT PARTNAME=userdata + matching fastboot/sysfs/blockdev sizes + non-USB sysfs path.
- Verifies /proc/mounts shows userdata NOT mounted anywhere before writing.
- Streams bare rootfs (PC file rootfs_bare.img, SHA-256 pre-verified == Valve manifest) over TCP to our own uploader in RAM rescue.
- Drops kernel page cache on device, reads 10 GiB back from flash, verifies SHA-256 == Valve manifest hash.
- Reboots to bootloader via RPC cmd 11 (kernel RESTART2 "bootloader", no misc/BCB write).
"""
import argparse, os, sys, time, json, socket, struct, subprocess
from quest_target import userdata_size, verify_rescue

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
parser = argparse.ArgumentParser(description="Erase Quest 2 userdata and install SteamOS via RAM rescue")
parser.add_argument('--serial', required=True, help='Exact target serial from adb or fastboot devices')
parser.add_argument('--rescue-dir', required=True, help='Directory with rescue_boot_v2.img and ncm_rpc_client.py')
parser.add_argument('--setup-dir', required=True, help='Directory with latest_bare_rootfs.txt and tools_built/')
args = parser.parse_args()
if not args.serial.isalnum():
    parser.error('Expected an alphanumeric Quest serial')
if not __debug__:
    parser.error('Run without -O to keep all installer checks enabled')
SER = args.serial
RR_DIR = os.path.abspath(args.rescue_dir)
BASE = os.path.abspath(args.setup_dir)
sys.path.insert(0, RR_DIR)
ts = time.strftime('%Y%m%d_%H%M%S')
RUN_DIR = os.path.join(BASE, f'rootfs_write_{ts}')
os.makedirs(RUN_DIR, exist_ok=False)
lf = open(os.path.join(RUN_DIR, 'write_rootfs.log'), 'w', encoding='utf-8', buffering=1)

def log(m):
    s = f'[{time.strftime("%H:%M:%S")}] {m}'
    print(s, flush=True)
    lf.write(s + '\n')

def run(a, t=60):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=t)
        return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()
    except subprocess.TimeoutExpired:
        return -999, f'TIMEOUT {t}s on {a}'

def fb_present():
    rc, out = run(['fastboot', 'devices', '-l'], 10)
    return rc == 0 and any(line.split()[:2] == [SER, 'fastboot'] for line in out.splitlines())

EXPECTED_SHA = '5c53ff2ed7dc78f313a19fc9224aa07e7fb63271b811a4ada295441a0361e6a8'
BARE_IMG = open(os.path.join(BASE, 'latest_bare_rootfs.txt')).read().strip()
TOTAL = 10 * 1024 ** 3
assert os.path.getsize(BARE_IMG) == TOTAL

from ncm_rpc_client import connect_ncm_rpc
import hashlib

def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()

res = {'ok': False, 'run_dir': RUN_DIR, 'bare_img': BARE_IMG}
rpc = None
try:
    h_pc = sha_file(BARE_IMG)
    assert h_pc == EXPECTED_SHA, f'PC bare image sha mismatch: {h_pc}'
    log(f'PC bare rootfs SHA-256 verified: {h_pc}')

    # Ensure we are in fastboot
    if not fb_present():
        log('Rebooting Android to bootloader...')
        run(['adb', '-s', SER, 'reboot', 'bootloader'], 15)
        t0 = time.time()
        while time.time() - t0 < 60 and not fb_present():
            time.sleep(2)
        assert fb_present(), 'device did not reach fastboot'
    log('In fastboot.')
    part_bytes = userdata_size(run, SER, TOTAL)
    log(f'Confirmed unlocked Quest 2, slot A, userdata={part_bytes} bytes')

    img_path = os.path.join(RR_DIR, 'rescue_boot_v2.img')
    log(f'Booting RAM-only rescue image: {img_path}')
    rc, out = run(['fastboot', '-s', SER, 'boot', img_path], 180)
    log(f'fastboot boot output: rc={rc}\n{out}')
    if rc != 0 or 'FAILED' in out:
        raise RuntimeError('Serial-targeted fastboot boot failed')

    rpc = connect_ncm_rpc(total_timeout=120.0, log_fn=log)
    assert rpc is not None and rpc.ping(), 'NCM RPC connect/ping failed'
    log('NCM RPC connected and PING OK')

    T = '/system/bin/toybox'
    code, cmdline = rpc.exec(f'{T} cat /proc/cmdline', timeout=15.0)
    if code or f'androidboot.serialno={SER}' not in cmdline.split():
        raise RuntimeError('Unexpected RAM rescue target')
    # Put RAM rescue SELinux permissive (RAM only; prevents block-node labeling denials)
    code, out = rpc.exec('if [ -w /sys/fs/selinux/enforce ]; then echo 0 > /sys/fs/selinux/enforce; fi; cat /sys/fs/selinux/enforce 2>/dev/null || echo no_selinux', timeout=15.0)
    log(f'RAM rescue SELinux enforce state: {out.strip()}')

    # Check userdata NOT mounted
    code, mnts = rpc.exec(f'{T} cat /proc/mounts', timeout=15.0)
    if code or not mnts.strip():
        raise RuntimeError('Cannot verify rescue mounts')
    open(os.path.join(RUN_DIR, 'rescue_mounts_before.txt'), 'w').write(mnts)
    mounted_ud = [ln for ln in mnts.splitlines() if 'userdata' in ln or (' /data ' in ln and ln.startswith('/dev/'))]
    log(f'Mounts referencing userdata or /data on block dev: {mounted_ud}')
    assert not mounted_ud, f'userdata is mounted in RAM rescue: {mounted_ud}'
    flash_block_mounts = [ln for ln in mnts.splitlines() if ln.startswith('/dev/sd') or ln.startswith('/dev/block/')]
    log(f'All /dev/sd* or /dev/block/* mounts in RAM rescue: {flash_block_mounts}')
    assert not flash_block_mounts, f'internal block devices are mounted in RAM rescue: {flash_block_mounts}'

    # Identify userdata by exact GPT name + exact size + non-USB path
    script = (
        'for u in /sys/class/block/*/uevent; do '
        'grep -qx "PARTNAME=userdata" "$u" 2>/dev/null || continue; '
        'd=$(dirname "$u"); n=$(basename "$d"); '
        'echo "FOUND $n $(cat $d/size) $(cat $d/dev) $(readlink -f $d)"; '
        'done'
    )
    code, out = rpc.exec(script, timeout=20.0)
    log(f'userdata sysfs discovery: {out.strip()}')
    if code:
        raise RuntimeError('Cannot discover userdata')
    bname, devnum, realpath = verify_rescue(SER, cmdline, out, part_bytes)
    maj, mnr = devnum.strip().split(':')

    bdev = '/tmp/ud_part'
    code, out = rpc.exec(f'rm -f {bdev} && {T} mknod {bdev} b {maj} {mnr} && {T} ls -l {bdev}', timeout=15.0)
    log(f'mknod bdev: {out.strip()}')
    assert os.path.basename(bdev) in out and f'{maj}, {mnr}' in out.replace(':', ',') or f'{maj}, {mnr}' in out, f'mknod check output: {out}'
    code, out = rpc.exec(f'{T} blockdev --getsize64 {bdev}', timeout=15.0)
    if code or out.strip() != str(part_bytes):
        raise RuntimeError(f'Cannot confirm userdata size {part_bytes}: {out}')

    # Upload uploader binary
    up_local = os.path.join(BASE, 'tools_built', 'udwriter_v6_strip')
    up_data = open(up_local, 'rb').read()
    rpc.write_file('/tmp/udwriter_v6', up_data)
    code, out = rpc.exec('chmod 755 /tmp/udwriter_v6 && ls -l /tmp/udwriter_v6', timeout=15.0)
    log(f'uploader placed: {out.strip()}')

    # Device link-local IPv6 address + scope (from RPC socket peer)
    peer = rpc.sock.getpeername()
    peer_ip6 = peer[0].split('%')[0]
    scope = peer[3] if len(peer) >= 4 and peer[3] else 0
    if not scope and '%' in peer[0]:
        sc = peer[0].split('%', 1)[1]
        if sc.isdigit():
            scope = int(sc)
    if not scope:
        from ncm_rpc_client import enum_net_state, find_ncm_adapter
        ad = find_ncm_adapter(enum_net_state())
        scope = int(ad['ifIndex']) if ad else 0
    log(f'RPC peer device IPv6={peer_ip6} scope={scope}')

    # Launch uploader detached in background, redirecting all fds away from RPC pipe
    port = 5055
    launch = f'sh -c \'/tmp/udwriter_v6 {bdev} {port} {TOTAL} > /tmp/udw.out 2>&1; echo $? > /tmp/udw.exit\' </dev/null >/dev/null 2>&1 &'
    code, out = rpc.exec(launch, timeout=15.0)
    log('Uploader launched detached (listening on [::]:5055)')
    time.sleep(1.5)

    # Stream 10 GiB over TCP from PC -> device
    t0 = time.time()
    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * 1024 * 1024)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.settimeout(60.0)
    s.connect((peer_ip6, port, 0, scope))
    log('TCP stream connected to uploader on device; sending 10 GiB...')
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
    log(f'Finished streaming {sent} bytes in {dt:.1f}s ({sent/dt/1048576:.1f} MiB/s avg). Waiting for device fsync...')
    assert sent == TOTAL

    # Wait for uploader exit code file
    t0 = time.time()
    udw_out, udw_exit = '', ''
    while time.time() - t0 < 300:
        code, out = rpc.exec('cat /tmp/udw.exit 2>/dev/null || echo RUNNING; cat /tmp/udw.out 2>/dev/null', timeout=20.0)
        lines = out.splitlines()
        if lines and lines[0].strip() != 'RUNNING':
            udw_exit = lines[0].strip()
            udw_out = '\n'.join(lines[1:])
            break
        time.sleep(3)
    log(f'udwriter finished exit={udw_exit!r} out={udw_out!r}')
    assert udw_exit == '0' and 'match=1' in udw_out, f'uploader failed or timed out: exit={udw_exit} out={udw_out}'

    # Sync + drop caches so readback comes from physical flash, not page cache
    code, out = rpc.exec(f'{T} sync; echo 3 > /proc/sys/vm/drop_caches; echo cache_dropped', timeout=120.0)
    log(f'sync + drop_caches: {out.strip()}')

    log('Reading back 10 GiB from userdata flash to verify SHA-256 against Valve manifest...')
    t0 = time.time()
    code, out = rpc.exec(f'{T} dd if={bdev} bs=4194304 count=2560 2>/dev/null | {T} sha256sum', timeout=900.0)
    log(f'readback sha256sum (exit {code}, {time.time()-t0:.1f}s): {out.strip()}')
    got_sha = out.strip().split()[0].lower() if out.strip() else ''
    assert code == 0 and got_sha == EXPECTED_SHA, f'FLASH SHA-256 MISMATCH: got {got_sha}, expected {EXPECTED_SHA}'

    res.update({
        'pc_sha256': h_pc,
        'flash_readback_sha256': got_sha,
        'bytes_written': TOTAL,
        'part_name': bname,
        'part_bytes': part_bytes,
        'part_realpath': realpath,
    })

    # Reboot RAM rescue cleanly to bootloader via RPC cmd 11 (kernel RESTART2 "bootloader" - no misc write)
    log('Rootfs verified on flash. Rebooting RAM rescue to bootloader via RPC cmd 11...')
    try:
        rpc.call(11, b'', timeout=8.0)
    except Exception as e:
        log(f'(expected socket close during reboot cmd 11: {e!r})')
    try:
        rpc.close()
    except Exception:
        pass
    rpc = None

    t0 = time.time()
    while time.time() - t0 < 90 and not fb_present():
        time.sleep(2)
    assert fb_present(), 'device did not return to fastboot after RAM rescue cmd 11'
    rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
    assert 'current-slot: a' in out, out
    log('Back in fastboot on slot _a. userdata rootfs is written and hash-verified on flash.')
    res['ok'] = True
finally:
    if rpc is not None:
        try:
            rpc.close()
        except Exception:
            pass
    open(os.path.join(RUN_DIR, 'result.json'), 'w', encoding='utf-8').write(json.dumps(res, indent=2))
    lf.close()

print('ROOTFS_WRITE_RESULT=' + json.dumps(res))
sys.exit(0 if res['ok'] else 1)
