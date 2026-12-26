#!/usr/bin/env python3
"""Build (OFFLINE ONLY - never flashes) a boot_a-only persistent image with full power-button / shutdown fixes.

Base = exact same inputs as package_boot_a.py:
  final_5cbc_20261225_141941/boot_steamos.img (sha256 db5f9c09...) + final_prod_210 init (sha256 c6e84151...)
  + package_boot_a.patch_init (Q1-Touch driver/JSONs + island scripts).

Additional fixes layered ONLY in `init` (+ /sbin/q2gptfix_boot_a binary inside ramdisk):
  1. Power button (`q2buttons` on userdata, written by init every boot):
       - hold 3.5 s (while still held, well below the 10 s PMIC hard-reset) -> clean poweroff (NOT Steam power menu / sleep).
       - short press (<3.5 s) -> Steam power menu (steam://longpowerpress), never the broken sleep path.
       - force our handler instead of Valve's steamos-powerbuttond (opt back in via /var/lib/q2/use_valve_powerbuttond).
       - volume buttons +-5% and both-volume-buttons-2s PC mode (q2usbpc) completely untouched.
  2. Steam's own power menu Shut Down / Restart actually power off / reboot:
       - /var/lib/q2/steamsentinel enabled by default (opt out: /var/lib/q2/nosteamsentinel).
  3. Shutdown hooks (`q2-powerguard.service`) so power-off never turns into a reboot:
       - stops q2-testguard (its D-state sysrq-b watchdog could hard-reboot mid-shutdown),
       - sets panic=0 / panic_on_oops=0 / panic_on_warn=0, touches /tmp/q2steam-stopping, syncs,
       - leaves stock systemd watchdog settings completely untouched (and removes any v1 q2-powerguard.conf drop-in).
       - /tmp/q2steam-stopping explicitly removed at every boot in init so it can never block Steam autostart.
  4. Always-on USB ACM serial root shell (`q1q2-serial.service`, VID_1D6B&PID_0104 on ttyGS0):
       - pure serial gadget (NO Q2LOGS mass storage, never writes D:\\, adbd stays masked),
       - POWER_OFF.bat / REBOOT_Q2.bat / BOOTLOADER_Q2.bat work without holding volume buttons,
       - re-binds UDC automatically if q2usbpc borrows the port and releases it.
  5. GPT `boot_a` attribute fix (verified q2gptfix_boot_a helper, sha256 415f585b...):
       - runs late in init (right before switch_root, with retry loop - NOT at t=2s before UFS probes!) AND via
         `q2-gptfix.service` after boot: sets ONLY boot_a's 8-byte GPT Attributes field to 0x0077000000000000
         (prio=7, tries=7, bits 48,49,50,52,53,54) in primary + backup GPT with full CRC + byte-diff verification.
         Never touches misc, never changes LBA/size/GUID/name.
  6. Fix Q1-Touch `Touch JSONs missing` packaging bug seen live: copy /usr/share/q2vr/q1q2_touch/*.json from initramfs
     into $NR/usr/share/q2vr/q1q2_touch/ (on userdata rootfs) so q2vrtest finds them after switch_root.
  7. On-headset convenience command `/usr/local/bin/q2power-now` (off | reboot | bootloader) for the xterm root shell.

Safety invariants preserved & asserted: kernel/cmdline/tail byte-identical, all untouched cpio entries byte-identical,
nobench & island_nopc kept, no autopc/diagpc/Q2DIAGPC, no nosteamframeid, adbd stays masked, pinned trackingservice sha256,
firmware guard strings in libq2island.so, wlan.ko vermagic matches kernel, size <= 80 MiB.
"""
import argparse
import ast
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
import package_boot_a as pba
from make_pkg import sh_check
# Use the EXACT serial script proven live on this headset (bound UDC -> COM6 at kernel t=10.47s in ram_q1q2_serial):
from make_ram_serial_img import SERIAL_SH as _PROVEN_SERIAL_SH

BASH = r'C:\Program Files\Git\bin\bash.exe'
sha = lambda b: hashlib.sha256(b).hexdigest()

GPTFIX_BIN = BASE / 'build/q2gptfix_boot_a'
GPTFIX_SHA = '415f585b1bba4f0ba737bc3c191577280a7e28d50beda807ad9de6c915601edb'

SERIAL_SH = _PROVEN_SERIAL_SH

POWERGUARD_SH = r"""#!/bin/sh
# Runs on shutdown/reboot/halt via q2-powerguard.service (ExecStop before shutdown.target).
# Stops testguard and panic->reboot paths so a shutdown-time driver hiccup halts/powers off instead of rebooting.
/usr/bin/systemctl stop q2-testguard.service >/dev/null 2>&1 || true
echo 0 > /proc/sys/kernel/panic 2>/dev/null || true
echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true
echo 0 > /proc/sys/kernel/panic_on_warn 2>/dev/null || true
echo 1 > /proc/sys/kernel/sysrq 2>/dev/null || true
touch /tmp/q2steam-stopping 2>/dev/null || true
sync
exit 0
"""

Q2POWER_NOW_SH = r"""#!/bin/sh
# Simple power command for the on-headset xterm root shell: q2power-now [off|reboot|bootloader]
ACT="${1:-off}"
case "$ACT" in
  off|poweroff)
    touch /tmp/q2steam-stopping 2>/dev/null || true
    systemctl stop q2-testguard.service >/dev/null 2>&1 || true
    echo 0 > /proc/sys/kernel/panic 2>/dev/null || true
    echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true
    sync
    systemctl poweroff
    ;;
  reboot)
    systemctl reboot
    ;;
  bootloader)
    /usr/bin/python3 -c "import ctypes;ctypes.CDLL(None).sync();ctypes.CDLL(None).reboot(4276215469,672274793,2712847316,bytes([98,111,111,116,108,111,97,100,101,114]))"
    ;;
  *)
    echo "usage: q2power-now [off|reboot|bootloader]" >&2
    exit 2
    ;;
esac
"""


def _patch_q2buttons(s):
    """Surgically patch the q2buttons Python heredoc inside `init`."""
    t0 = s.index('cat > "$NR/usr/bin/q2buttons" <<\'Q2BUTTONS\'')
    t1 = s.index('\nQ2BUTTONS\n', t0)
    blk = s[t0:t1]

    old_stock = "if os.path.exists(STOCK) and not os.path.exists('/var/lib/q2/ownpower'):"
    assert blk.count(old_stock) == 1
    blk = blk.replace(
        old_stock,
        "if os.path.exists(STOCK) and os.path.exists('/var/lib/q2/use_valve_powerbuttond'):",
        1,
    )

    anchor_fds = "fds = {}\ndef reopen():"
    assert blk.count(anchor_fds) == 1
    poweroff_fn = '''def poweroff_now(why):
    log('POWER OFF requested: ' + why)
    try: subprocess.run(['systemctl', 'stop', 'q2-testguard.service'], capture_output=True, timeout=5)
    except Exception as e: log('testguard stop err: %s' % e)
    for pf in ('/proc/sys/kernel/panic', '/proc/sys/kernel/panic_on_oops', '/proc/sys/kernel/panic_on_warn'):
        try:
            with open(pf, 'w') as fh: fh.write('0')
        except OSError: pass
    try: open('/tmp/q2steam-stopping', 'w').close()
    except OSError: pass
    try: subprocess.run(['sync'], timeout=10)
    except Exception: pass
    try:
        subprocess.Popen(['systemctl', 'poweroff'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        log('systemctl poweroff failed (%s) -> sysrq o' % e)
        try:
            open('/proc/sys/kernel/sysrq', 'w').write('1')
            open('/proc/sysrq-trigger', 'w').write('o')
        except OSError: pass

'''
    blk = blk.replace(anchor_fds, poweroff_fn + anchor_fds, 1)

    old_to = "if pressed and not long_sent and stock is None: timeout = max(0.0, pressed + 1.0 - time.time())"
    assert blk.count(old_to) == 1
    blk = blk.replace(old_to, "if pressed and not long_sent and stock is None: timeout = max(0.0, pressed + 3.5 - time.time())", 1)

    old_lp = (
        "    if pressed and not long_sent and stock is None and time.time() - pressed >= 1.0:\n"
        "        long_sent = True; log('power button held 1 s -> long press'); steam_url('steam://longpowerpress')"
    )
    assert blk.count(old_lp) == 1
    blk = blk.replace(
        old_lp,
        "    if pressed and not long_sent and stock is None and time.time() - pressed >= 3.5:\n"
        "        long_sent = True; poweroff_now('power button held 3.5 s')",
        1,
    )

    old_sp = "if not long_sent: log('power button short press (%.1f s)' % held); steam_url('steam://shortpowerpress')"
    assert blk.count(old_sp) == 1
    blk = blk.replace(
        old_sp,
        "if not long_sent: log('power button short press (%.1f s) -> power menu' % held); steam_url('steam://longpowerpress')",
        1,
    )

    # Preserve volume buttons & 2s both-volume PC mode intact (assert untouched)
    assert "if vheld[KEY_VOLUP] and vheld[KEY_VOLDOWN]:" in blk
    assert "if both_since and not combo_done and time.time() - both_since >= 2.0:" in blk
    assert "def poweroff_now(why):" in blk and "pressed + 3.5" in blk

    # Python syntax check of embedded q2buttons body (between first line after <<'Q2BUTTONS' and end)
    body = blk.split("<<'Q2BUTTONS'\n", 1)[1]
    assert body.startswith('#!/usr/bin/python3\n')
    ast.parse(body, filename='q2buttons')
    return s[:t0] + blk + s[t1:]


def patch_power_init(s):
    orig_nsf_count = s.count('nosteamframeid')
    # 1. Touch JSONs onto $NR rootfs alongside island files (fixes q2vrtest 'Touch JSONs missing')
    anchor_json = "  cp /usr/share/q2vr/island/q2track_ossdk \"$NR/usr/share/q2vr/island/q2track_ossdk\" && chmod 755 \"$NR/usr/share/q2vr/island/q2track_ossdk\"\n"
    assert s.count(anchor_json) == 1, 'island q2track_ossdk copy anchor missing'
    s = s.replace(
        anchor_json,
        anchor_json +
        '  if [ -d /usr/share/q2vr/q1q2_touch ]; then\n'
        '    mkdir -p "$NR/usr/share/q2vr/q1q2_touch"\n'
        '    cp /usr/share/q2vr/q1q2_touch/*.json "$NR/usr/share/q2vr/q1q2_touch/" 2>/dev/null || true\n'
        '    chmod 644 "$NR/usr/share/q2vr/q1q2_touch/"* 2>/dev/null || true\n'
        '  fi\n',
        1,
    )

    # 2. Persistent power + serial + GPT-guard installation just before switch_root anchor
    anchor_sw = 'log "switching root (mode=$ROOTMODE); init=$INIT"'
    assert s.count(anchor_sw) == 1

    block = (
        '# ---- Q1Q2 persistent power / serial / boot_a GPT guard (installed by init every boot) ----\n'
        'mkdir -p "$NR/var/lib/q2" "$NR/usr/lib/q1q2" "$NR/usr/local/bin" "$NR/etc/systemd/system/multi-user.target.wants"\n'
        'rm -f "$NR/tmp/q2steam-stopping"\n'
        '# Enable Steam power-menu Shut Down / Restart sentinel bridge (opt-out: /var/lib/q2/nosteamsentinel)\n'
        'if [ -e "$NR/var/lib/q2/nosteamsentinel" ]; then rm -f "$NR/var/lib/q2/steamsentinel"; else touch "$NR/var/lib/q2/steamsentinel"; fi\n'
        '# Clean up v1 experiment drop-in from userdata before systemd starts (leave stock watchdog settings untouched)\n'
        'rm -f "$NR/etc/systemd/system.conf.d/q2-powerguard.conf"\n'
        # q2-powerguard shutdown service
        "cat > \"$NR/usr/lib/q1q2/q2-powerguard.sh\" <<'Q2PGSH_EOF'\n" + POWERGUARD_SH + "Q2PGSH_EOF\n"
        'chmod 755 "$NR/usr/lib/q1q2/q2-powerguard.sh"\n'
        "cat > \"$NR/etc/systemd/system/q2-powerguard.service\" <<'Q2PGUNIT_EOF'\n"
        '[Unit]\n'
        'Description=Quest 2: prevent shutdown/power-off from turning into panic or testguard reboot\n'
        'DefaultDependencies=no\n'
        'Before=shutdown.target\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        'ExecStart=/bin/true\n'
        'ExecStop=/usr/lib/q1q2/q2-powerguard.sh\n'
        'TimeoutStopSec=15\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q2PGUNIT_EOF\n'
        'ln -sfn ../q2-powerguard.service "$NR/etc/systemd/system/multi-user.target.wants/q2-powerguard.service"\n'
        # Pure ACM serial service (no Q2LOGS, adbd remains masked)
        "cat > \"$NR/usr/lib/q1q2/q1q2_serial.sh\" <<'Q2SERSH_EOF'\n" + SERIAL_SH + "Q2SERSH_EOF\n"
        'chmod 755 "$NR/usr/lib/q1q2/q1q2_serial.sh"\n'
        "cat > \"$NR/etc/systemd/system/q1q2-serial.service\" <<'Q2SERUNIT_EOF'\n"
        '[Unit]\n'
        'Description=Quest 2 USB ACM serial root shell (pure serial, POWER_OFF.bat ready)\n'
        'After=local-fs.target\n\n'
        '[Service]\n'
        'Type=simple\n'
        'ExecStart=/bin/sh /usr/lib/q1q2/q1q2_serial.sh\n'
        'Restart=always\n'
        'RestartSec=3\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q2SERUNIT_EOF\n'
        'ln -sfn ../q1q2-serial.service "$NR/etc/systemd/system/multi-user.target.wants/q1q2-serial.service"\n'
        # GPT boot_a attrs helper on rootfs + oneshot service (belt & suspenders after early-init run)
        'if [ -f /sbin/q2gptfix_boot_a ]; then\n'
        '  cp /sbin/q2gptfix_boot_a "$NR/usr/lib/q1q2/q2gptfix_boot_a" && chmod 755 "$NR/usr/lib/q1q2/q2gptfix_boot_a"\n'
        'fi\n'
        "cat > \"$NR/etc/systemd/system/q2-gptfix.service\" <<'Q2GPTUNIT_EOF'\n"
        '[Unit]\n'
        'Description=Quest 2: verify boot_a GPT priority/tries attributes (boot_a attr field only)\n'
        'After=local-fs.target\n'
        'ConditionPathExists=/usr/lib/q1q2/q2gptfix_boot_a\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        'ExecStart=/usr/lib/q1q2/q2gptfix_boot_a\n'
        'TimeoutStartSec=60\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q2GPTUNIT_EOF\n'
        'ln -sfn ../q2-gptfix.service "$NR/etc/systemd/system/multi-user.target.wants/q2-gptfix.service"\n'
        # On-headset CLI helper for xterm root shell
        "cat > \"$NR/usr/local/bin/q2power-now\" <<'Q2PNOW_EOF'\n" + Q2POWER_NOW_SH + "Q2PNOW_EOF\n"
        'chmod 755 "$NR/usr/local/bin/q2power-now"\n'
        'log "q1q2 power/serial guards installed (hold power 3.5s=poweroff, short press=power menu, steamsentinel=on, ACM serial=on)"\n\n'
        + anchor_sw
    )
    s = s.replace(anchor_sw, block, 1)

    # 3. Late GPT boot_a fix with retry loop before `mount --move /run` so UFS block devices are up
    anchor_mv = 'mount --move /run /mnt/newroot/run'
    assert s.count(anchor_mv) == 1
    gpt_late = (
        '# Restore boot_a GPT priority=7 / tries=7 AFTER UFS partitions exist (with retries; boot_a attr field only):\n'
        'if [ -x /sbin/q2gptfix_boot_a ]; then\n'
        '  for _gq in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do\n'
        '    /sbin/q2gptfix_boot_a > /run/q2gptfix_boot.log 2>&1\n'
        '    _grc=$?\n'
        '    [ "$_grc" = 0 ] && break\n'
        '    sleep 1\n'
        '  done\n'
        '  cat /run/q2gptfix_boot.log > /dev/kmsg 2>/dev/null || true\n'
        '  log "q2gptfix late rc=${_grc:-na}: $(tail -n 1 /run/q2gptfix_boot.log 2>/dev/null)"\n'
        'fi\n'
    ) + anchor_mv
    s = s.replace(anchor_mv, gpt_late, 1)

    s = _patch_q2buttons(s)

    # Original package_boot_a safety invariants (must still hold!)
    assert all(x in s for x in ['nobench', 'island_nopc', 'q2island-wait', 'q2track_ossdk', 'q2_touch_profile.json'])
    assert all(x not in s for x in ['/var/lib/q2/autopc', 'Q2DIAGPC_EOF', 'ln -sf ../q2-autopc', 'ln -sf ../q2-diagpc', '0d6afd2b603545b0'])
    assert 'diag_boot' not in s
    # Never create or touch nosteamframeid; base's read-only opt-out check stays untouched
    assert s.count('nosteamframeid') == orig_nsf_count
    import re as _re
    assert not _re.search(r'\btouch\b', '\n'.join(l for l in s.splitlines() if 'nosteamframeid' in l))
    # adbd stays masked
    assert 'for u in adbd-pre.service adbd-post.service adbd.service; do ln -sfn /dev/null $NR/etc/systemd/system/$u; done' in s
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=None)
    args = ap.parse_args()

    raw = pba.ORIG.read_bytes()
    assert sha(raw) == pba.BASE_IMG_SHA, 'base image sha256 mismatch'
    kernel, tail, old_rd_raw, ps = pba.unpack_boot(raw)
    assert sha(kernel) == pba.BASE_KERN_SHA
    old_ents, _ = pba.cpio_entries(old_rd_raw)

    prod_init = pba.PROD_INIT.read_bytes()
    pm = json.loads(pba.PROD_MANIFEST.read_text())
    assert sha(prod_init) == pm['puts']['init'] == 'c6e8415130bee69ff9469c28d513686b2145b4cd8d2c0e10d1480b8a7a677ca1'

    tmp = BASE / 'build/persistent_island_power'
    tmp.mkdir(parents=True, exist_ok=True)
    w, s = pba.patch_island_texts(persistent=True)
    (tmp / 'q2island.sh').write_text(w, encoding='utf-8', newline='\n')
    (tmp / 'q2island-inner.sh').write_text(s, encoding='utf-8', newline='\n')
    sh_check(tmp / 'q2island.sh', 'sh')
    sh_check(tmp / 'q2island-inner.sh', 'bash')

    libshim = (pba.V14 / 'libq2island.so').read_bytes()
    for sym in (b'syncboss_input_update_firmware', b'syncboss_internal_input_force_spl_update',
                b'syncboss_internal_input_force_peripheral_spl_update', b'syncboss_internal_input_force_peripheral_app_update',
                b'Q2ISLAND-BLOCKED-FW'):
        assert sym in libshim, f'missing firmware guard string in libq2island.so: {sym}'
    assert b'08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1' in s.encode()

    assert GPTFIX_BIN.exists() and sha(GPTFIX_BIN.read_bytes()) == GPTFIX_SHA

    puts = {
        'usr/share/q2vr/driver_q2hmd.so': (BASE / 'build/driver_q2hmd.so').read_bytes(),
        'usr/share/q2vr/island/q2island.sh': w.encode('utf-8'),
        'usr/share/q2vr/island/q2island-inner.sh': s.encode('utf-8'),
        'usr/share/q2vr/island/libq2island.so': libshim,
        'usr/share/q2vr/island/q2islandhost': (pba.V14 / 'q2islandhost').read_bytes(),
        'usr/share/q2vr/island/q2islandmount.py': (pba.V14 / 'q2islandmount.py').read_bytes(),
        'usr/share/q2vr/island/q2vintf.py': (pba.V14 / 'q2vintf.py').read_bytes(),
    }
    adds = {
        'usr/share/q2vr/island/q2track_ossdk': ((BASE / 'build/q2track_ossdk').read_bytes(), 0o100755),
        'usr/share/q2vr/q1q2_touch': (b'', 0o40755),
        'usr/share/q2vr/q1q2_touch/q2_touch_profile.json': ((BASE / 'src/resources/input/q2_touch_profile.json').read_bytes(), 0o100644),
        'usr/share/q2vr/q1q2_touch/q2_touch_vrcompositor_bindings.json': ((BASE / 'src/resources/input/q2_touch_vrcompositor_bindings.json').read_bytes(), 0o100644),
        'usr/share/q2vr/q1q2_touch/q2_touch_legacy_bindings.json': ((BASE / 'src/resources/input/q2_touch_legacy_bindings.json').read_bytes(), 0o100644),
        'sbin/q2gptfix_boot_a': (GPTFIX_BIN.read_bytes(), 0o100755),
    }

    init_base = pba.patch_init(prod_init.decode('utf-8'))
    init_new_s = patch_power_init(init_base)
    init_new = init_new_s.encode('utf-8')

    out = Path(args.out) if args.out else BASE / 'out' / f'boot_a_power_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    out.mkdir(parents=True, exist_ok=True)
    (out / 'init').write_bytes(init_new)
    (out / 'q1q2_serial.sh').write_text(SERIAL_SH, encoding='utf-8', newline='\n')
    (out / 'q2-powerguard.sh').write_text(POWERGUARD_SH, encoding='utf-8', newline='\n')
    (out / 'q2power-now').write_text(Q2POWER_NOW_SH, encoding='utf-8', newline='\n')

    for sh_name in ('init', 'q1q2_serial.sh', 'q2-powerguard.sh', 'q2power-now'):
        r = subprocess.run([BASH, '-n', sh_name], cwd=str(out), capture_output=True, text=True)
        assert r.returncode == 0, f'bash -n failed on {sh_name}:\n{r.stderr}'

    new_img = pba.repack_boot(raw, init_new, puts, adds)
    (out / 'boot_steamos.img').write_bytes(new_img)
    (out / 'flash_boot_a_only.img').write_bytes(new_img)

    k2, t2, new_rd_raw, _ = pba.unpack_boot(new_img)
    assert k2 == kernel and t2 == tail and sha(k2) == pba.BASE_KERN_SHA
    assert new_img[:16] == raw[:16] and new_img[20:576] == raw[20:576] and new_img[608:1636] == raw[608:1636] and new_img[1644:4096] == raw[1644:4096]
    assert b'q2_rootdev=userdata' in new_img[:4096] and len(new_img) <= pba.LIMIT
    nent = pba.verify_cpio_integrity(old_rd_raw, new_rd_raw, init_new, puts, adds)

    # Verify GPT attrs cpio binary sha
    m2 = {e['name']: e for e in pba.cpio_entries(new_rd_raw)[0]}
    assert sha(m2['sbin/q2gptfix_boot_a']['payload']) == GPTFIX_SHA

    qmods = next(e['payload'] for e in old_ents if e['name'] == 'usr/share/q2modules.tar.gz')
    with tarfile.open(fileobj=io.BytesIO(qmods), mode='r:gz') as tf:
        wlan = [m for m in tf if m.name.split('/')[-1] == 'wlan.ko']
        assert len(wlan) == 1 and b'vermagic=' + pba.EXPECTED_KERNEL_RELEASE.encode() + b' ' in tf.extractfile(wlan[0]).read()

    manifest = {
        'purpose': 'Persistent Q1-Touch + full power-button/shutdown/serial/GPT-attrs fix - BOOT_A ONLY',
        'base_sha256': pba.BASE_IMG_SHA,
        'previous_q1touch_boot_a_sha256': 'cc13f5b537c5cc8dc43208fa510855b2227cb2ee5a6d7bb3581b9af88ac4edec',
        'boot_img_sha256': sha(new_img),
        'boot_img_size': len(new_img),
        'kernel_sha256': sha(k2),
        'kernel_release': pba.EXPECTED_KERNEL_RELEASE,
        'kernel_unchanged': k2 == kernel,
        'cmdline_unchanged': True,
        'tail_unchanged': t2 == tail,
        'cpio_entries_verified': nent,
        'puts_sha256': {k: sha(v) for k, v in puts.items()},
        'adds_sha256': {k: sha(v[0]) for k, v in adds.items() if v[0]},
        'gptfix_sha256': GPTFIX_SHA,
        'init_sha256': sha(init_new),
        'flash_target_partition_only': 'boot_a',
        'gpt_attr_note': 'fastboot flash boot_a clears boot_a GPT prio/tries bits; init restores 0x0077000000000000 via verified q2gptfix_boot_a on boot',
    }
    (out / 'BUILD_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('VERIFIED OFFLINE power+Touch boot_a image:', out / 'boot_steamos.img')
    print('  sha256:', manifest['boot_img_sha256'], 'size:', len(new_img), 'cpio entries verified:', nent)


if __name__ == '__main__':
    main()
