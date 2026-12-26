#!/usr/bin/env python3
"""Read-only post-boot diagnostic collector over COM5 (never writes persistent state on device)."""
import base64
import sys
import time
from pathlib import Path

Q1Q2 = Path(__file__).resolve().parent
sys.path.insert(0, str(Q1Q2))
import q2link

ts = time.strftime('%Y%m%d_%H%M%S')
outdir = Q1Q2 / 'logs' / f'persistent_boot_diag_{ts}'
outdir.mkdir(parents=True, exist_ok=True)


def say(m):
    line = f'[{time.strftime("%H:%M:%S")}] {m}'
    print(line, flush=True)
    with (outdir / 'run.log').open('a', encoding='utf-8') as f:
        f.write(line + '\n')


SHM_PY = r"""
import os, struct, time

def rd():
    fd = os.open('/dev/shm/q2ossdk', os.O_RDONLY)
    try:
        d = os.pread(fd, 0x220, 0)
    finally:
        os.close(fd)
    return d

now_ns = time.monotonic_ns()
for k in range(2):
    try:
        d = rd()
        s1 = struct.unpack_from('<I', d, 8)[0]
        d = rd()
        s2 = struct.unpack_from('<I', d, 8)[0]
        if len(d) != 0x220 or struct.unpack_from('<I', d, 0)[0] != 0x4f533251:
            print('bad shm magic/len', len(d))
            break
        if s1 != s2 or s2 & 1:
            continue
        magic, ver, seq, pid = struct.unpack_from('<IIII', d, 0)
        upd_ns, updates = struct.unpack_from('<QI', d, 0x10)
        ipd, ipd_v, flags = struct.unpack_from('<fII', d, 0x20)
        print(f'sample {k}: pid={pid} updates={updates} age_ms={(now_ns-upd_ns)/1e6:.1f} flags=0x{flags:x} ipd={ipd:.4f} ipd_has_value={ipd_v} haptic_calls={struct.unpack_from("<QQ", d, 0x200)}')
        for label, off in (('HEAD', 0x30),):
            valid, status = struct.unpack_from('<II', d, off)
            sns, pns, rns = struct.unpack_from('<qqq', d, off + 8)
            q = struct.unpack_from('<4f', d, off + 0x20)
            p = struct.unpack_from('<3f', d, off + 0x30)
            av = struct.unpack_from('<3f', d, off + 0x3c)
            print(f'  {label}: valid={valid} status=0x{status:x} sample_age_ms={(now_ns-sns)/1e6:.1f} read_age_ms={(now_ns-rns)/1e6:.1f} pos={tuple(round(x,4) for x in p)} quat={tuple(round(x,4) for x in q)} ang_vel={tuple(round(x,3) for x in av)}')
        for i, label in enumerate(('LEFT', 'RIGHT')):
            off = 0xa0 + i * 0xa0
            ident, conn, btn = struct.unpack_from('<QII', d, off)
            tg, gr, sx, sy, batt = struct.unpack_from('<5f', d, off + 0x10)
            typ, hand, tp = struct.unpack_from('<III', d, off + 0x24)
            poff = off + 0x30
            pv, pst = struct.unpack_from('<II', d, poff)
            psns = struct.unpack_from('<q', d, poff + 8)[0]
            pq = struct.unpack_from('<4f', d, poff + 0x20)
            pp = struct.unpack_from('<3f', d, poff + 0x30)
            print(f'  {label}: id=0x{ident:x} conn={conn} btn=0x{btn:x} trig={tg:.2f} grip={gr:.2f} stick=({sx:.2f},{sy:.2f}) batt={batt:.2f} type={typ} hand_raw={hand} tp_touch={tp} pvalid={pv} pstatus=0x{pst:x} sample_age_ms={(now_ns-psns)/1e6:.1f} pos={tuple(round(x,3) for x in pp)} quat={tuple(round(x,3) for x in pq)}')
        break
    except Exception as e:
        print('shm err:', e)
        break
"""

GPT_PY = r"""
import os, struct, re, zlib
p = os.path.realpath('/dev/block/by-name/boot_a')
base = os.path.dirname(p); name = os.path.basename(p)
m = re.match(r'([a-z]+)(\d+)$', name)
disk = os.path.join(base, m.group(1)); pnum = int(m.group(2))
fd = os.open(disk, os.O_RDONLY)
try:
    hdr = os.pread(fd, 512, 512)
    assert hdr[:8] == b'EFI PART', hdr[:16]
    elba, nent, esz = struct.unpack_from('<QII', hdr, 72)
    print('DISK', disk, 'boot_a partnum', pnum, 'elba', elba, 'nent', nent, 'esz', esz)
    tab = os.pread(fd, nent * esz, elba * 512)
    print('GPT entries crc32 stored=0x%08x calc=0x%08x' % (struct.unpack_from('<I', hdr, 88)[0], zlib.crc32(tab) & 0xffffffff))
    for i in range(nent):
        e = tab[i*esz:(i+1)*esz]
        if e[:16] == b'\0'*16: continue
        s, en, attr = struct.unpack_from('<QQQ', e, 32)
        nm = e[56:128].decode('utf-16-le', 'ignore').rstrip('\0')
        pr = (attr >> 48) & 0xf
        tries = (attr >> 52) & 0xf
        succ = (attr >> 56) & 1
        unboot = (attr >> 57) & 1
        mark = ' <== boot_a' if i + 1 == pnum else ''
        if nm in ('boot_a', 'boot_b', 'misc') or i + 1 == pnum:
            print(f'part {i+1:2d} name={nm:12s} start={s} end={en} attrs=0x{attr:016x} prio={pr} tries={tries} succ={succ} unboot={unboot}{mark}')
finally:
    os.close(fd)
"""


def b64cmd(py):
    b = base64.b64encode(py.encode()).decode()
    assert len(b) < 1800, f'b64 command too long: {len(b)}'
    return f'python3 -c "import base64;exec(base64.b64decode(\'{b}\'))"'


def main():
    say('Waiting up to 360s for non-Bluetooth USB serial (COM5 / VID_1D6B&PID_0104)... Hold BOTH volume buttons 2s.')
    t0 = time.time()
    port = None
    while time.time() - t0 < 360:
        ports = q2link.list_serial_ports()
        non_bt = [p for p in ports if 'BTHMODEM' not in p[1].upper() and not p[1].upper().startswith('BTHENUM')]
        if non_bt:
            pref = [p for p in non_bt if 'VID_1D6B&PID_0104' in p[1].upper()] or [p for p in non_bt if p[0].upper() == 'COM5'] or non_bt
            port = pref[0][0]
            say(f'Found serial port: {pref[0]}')
            break
        time.sleep(1.5)

    if not port:
        say('Timed out after 360s: no non-Bluetooth COM port appeared.')
        return 2

    time.sleep(3)
    with q2link.open_link(port=port) as link:
        try:
            link.exec('stty -echo; echo SYNC_OK', 10)
        except Exception as e:
            say(f'initial sync warning: {e}')

        def cap(name, cmd, t=30):
            try:
                rc, out = link.exec(cmd, t)
            except Exception as e:
                rc, out = -999, f'EXCEPTION: {e}'
            (outdir / f'{name}.txt').write_text(f'$ {cmd}\n[rc={rc}]\n{out}\n', encoding='utf-8')
            say(f'{name}: rc={rc}, {len(out)} chars')
            return rc, out

        cap('01_uname_cmdline', 'uname -a; cat /proc/uptime; cat /proc/cmdline; cat /tmp/q2vr/state 2>&1; ls -la /tmp/q2vr 2>&1')
        cap('02_units', 'systemctl is-active q2-vr.service q2-island.service q2-desktop.service q2-headtrack.service; systemctl --failed --no-pager 2>&1 | head -30')
        cap('03_journal_vr_island', 'journalctl -b -u q2-vr.service -u q2-island.service --no-pager 2>&1 | tail -n 140', 40)
        cap('04_dmesg_q2', "dmesg | grep -E 'q2-vr:|q2-vrd:|q2island|q2-island|q2track|ossdk|lepton|q2-lens|q2gpu|q2-kms' | tail -n 160", 30)
        cap('05_ps', "ps -eo pid,ppid,stat,etimes,args --no-headers | grep -E 'vrserver|vrcompositor|trackingservice|q2track_ossdk|q2island|q2headtrack|q2vrtest|q2vrd|q2blit|steam' | grep -v grep")
        cap('06_sha256', 'sha256sum /usr/share/q2vr/driver_q2hmd.so /usr/share/q2vr/island/q2track_ossdk /usr/share/q2vr/island/q2island-inner.sh /var/lib/q2/vr/q2hmd/bin/linuxarm64/driver_q2hmd.so /usr/bin/q2vrtest 2>&1')
        cap('07_vr_files', 'ls -la /var/lib/q2/vr/q2hmd/resources/input/ /var/log/q2/ /var/log/q2/vrlogs/ 2>&1; cat /usr/bin/q2island-wait 2>&1 | head -60')
        cap('08_vrserver_tail', 'tail -n 160 /var/log/q2/vrlogs/vrserver.txt 2>&1', 30)
        cap('09_vrcompositor_tail', 'tail -n 80 /var/log/q2/vrlogs/vrcompositor.txt 2>&1', 30)
        cap('10_island_logs', 'ls -la /var/log/q2/island/ 2>&1; tail -n 80 /var/log/q2/island/run.txt 2>&1; tail -n 60 /var/log/q2/island/trackossdk.log 2>&1; tail -n 40 /var/log/q2/island/trackprobe.log 2>&1', 40)
        cap('11_ossdk_probe', "R=/run/q2island/root; if [ -x \"$R/data/local/tmp/q2track_ossdk\" ]; then SYSLP=\"/system/lib64:/system_ext/lib64:/apex/com.android.runtime/lib64/bionic\"; for a in $R/apex/*/lib64; do [ -d \"$a\" ] && SYSLP=\"$SYSLP:${a#$R}\"; done; timeout 12 /usr/bin/env -i PATH=/system/bin:/system_ext/bin:/vendor/bin:/odm/bin LD_LIBRARY_PATH=\"$SYSLP\" LD_PRELOAD=/q2/libq2island.so ANDROID_ROOT=/system ANDROID_DATA=/data ANDROID_ART_ROOT=/apex/com.android.art ANDROID_I18N_ROOT=/apex/com.android.i18n ANDROID_TZDATA_ROOT=/apex/com.android.tzdata /usr/bin/chroot \"$R\" /data/local/tmp/q2track_ossdk probe 2>&1; else echo 'q2track_ossdk not staged in chroot'; fi", 25)
        cap('12_q2ossdk_shm', 'ls -la /dev/shm/ 2>&1 | head -40; ls -la /dev/shm/q2ossdk /dev/shm/q2pose 2>&1')
        cap('13_shm_snapshot', b64cmd(SHM_PY), 20)
        cap('14_gpt_readonly', b64cmd(GPT_PY), 25)
        cap('15_sfdisk_and_flags', 'command -v sfdisk; sfdisk --version 2>&1; ls -la /var/lib/q2/ 2>&1 | head -60; cat /var/lib/q2/sde-gpt-backup.txt 2>&1 | head -40')

    say(f'DIAG COMPLETE -> {outdir}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
