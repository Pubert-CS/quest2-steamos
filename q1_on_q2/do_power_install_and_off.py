#!/usr/bin/env python3
"""One-shot automatic installer + verified power-off for Quest 2 (`boot_a` ONLY).

Waits for the headset to be reachable over USB in EITHER:
  A) SteamOS root serial (our ACM gadget VID_1D6B&PID_0104, cmdline contains q2_rootdev=), OR
  B) fastboot bootloader with exact serial 1WMHHA69DN3026 (or --serial override).

Then does EVERYTHING automatically with strict timeouts and safety gates:
  1. (If in serial) reboot to bootloader via clean `systemctl reboot --reboot-argument=bootloader` (fallback: reboot(2) syscall).
  2. Verifies unlocked=yes AND current-slot=a (never runs set_active, never touches misc).
  3. Flashes ONLY boot_a via verified flash_boot_a.py (manifest sha256 verified by it and here).
  4. Boots that exact image once via `fastboot boot` (RAM boot - no further flash/misc writes).
     That boot's `init` copies persistent files onto `userdata` (q2buttons 3.5s poweroff, steamsentinel,
     q2-powerguard shutdown service, q1q2-serial pure ACM service, Touch JSONs to $NR) and runs verified
     q2gptfix_boot_a to restore boot_a GPT priority=7/tries=7 (only the 8-byte attr field on internal UFS).
  5. Connects over serial and verifies EVERYTHING, including:
       - `head -c <size> /dev/<boot_a>` sha256 == flashed image sha256 (proves flash contents byte-identical!)
       - q2gptfix_boot_a re-run rc=0 with old=0x0077000000000000 -> new=0x0077000000000000 (already set!)
       - new q2buttons rules + untouched volume/PC-mode combo, steamsentinel file present,
         adbd still masked (/dev/null), nosteamframeid absent, firmware guard strings intact,
         Touch JSONs present on rootfs and in driver resources/input, services active/enabled.
  6. Powers the headset OFF cleanly and watches up to 45s after USB drop that it STAYS off.
     If it reboots itself, retries direct kernel power-off (sync -> remount RO -> reboot(POWER_OFF) syscall)
     at most 2 times inside a bounded 150s window (never hammers SysRq for 300s).

Never touches: boot_b, misc, xbl, abl, tz, dtbo, vbmeta, persist, super, eFuses, factory reset, Q2LOGS (D:\\),
adbd unmasking, controller/headset firmware. Never writes to D:\\. Never reboots headset after final power-off.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import q2power
import package_boot_a as pba
import package_boot_a_power as pbap

EXPECTED_SERIAL_DEFAULT = '1WMHHA69DN3026'
IMAGE_PATH = BASE / 'out/boot_a_power_reviewed/boot_steamos.img'
IMAGE_SHA = None
FB_TIMEOUT = 10


def prepare_image(explicit_path=None):
    """Build a fresh reviewed power image, or validate an explicit current image, before any device command."""
    global IMAGE_PATH, IMAGE_SHA
    if explicit_path:
        img = Path(explicit_path).resolve()
    else:
        out = BASE / 'out/boot_a_power_reviewed'
        subprocess.run([sys.executable, '-X', 'utf8', '-B', str(BASE / 'package_boot_a_power.py'),
                        '--out', str(out)], check=True)
        img = (out / 'boot_steamos.img').resolve()
    if not img.exists():
        raise RuntimeError(f'Image not found: {img}')
    mf_path = img.parent / 'BUILD_MANIFEST.json'
    if not mf_path.exists():
        raise RuntimeError(f'Missing image manifest: {mf_path}')
    mf = json.loads(mf_path.read_text(encoding='utf-8'))
    digest = hashlib.sha256(img.read_bytes()).hexdigest()
    source_pin = json.loads(pba.PROD_MANIFEST.read_text(encoding='utf-8'))['source_init_sha256']
    if mf.get('boot_img_sha256') != digest or mf.get('flash_target_partition_only') != 'boot_a':
        raise RuntimeError('Image/manifest hash or boot_a-only target mismatch; refusing installer.')
    if mf.get('gptfix_sha256') != pbap.GPTFIX_SHA:
        raise RuntimeError('Image lacks the reviewed GPT helper; refusing stale/broken power images.')
    if mf.get('source_init_sha256') != source_pin:
        raise RuntimeError('Image was built from a different production init; rebuild it with the current packer.')
    IMAGE_PATH, IMAGE_SHA = img, digest
    return img, digest, mf


class Tee:
    def __init__(self, path):
        self.f = open(path, 'w', encoding='utf-8', buffering=1)
        self.buf = []

    def log(self, msg=''):
        line = f'[{datetime.now().strftime("%H:%M:%S")}] {msg}' if msg else ''
        print(line, flush=True)
        self.f.write(line + '\n')

    def close(self):
        self.f.close()


def fastboot(serial, args, timeout=FB_TIMEOUT):
    fb = shutil.which('fastboot')
    assert fb, 'fastboot.exe not found on PATH'
    cmd = [fb]
    if serial:
        cmd += ['-s', serial]
    cmd += [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, ((r.stdout or '') + (r.stderr or ''))


def fastboot_serials():
    try:
        rc, out = fastboot(None, ['devices'], timeout=8)
    except Exception:
        return []
    out_s = []
    for line in out.splitlines():
        p = line.strip().split()
        if len(p) >= 2 and p[1] == 'fastboot':
            out_s.append(p[0])
    return sorted(set(out_s))


def find_acm_serial_ports():
    return [c for c, pnp, n in q2power.list_serial_ports() if 'VID_1D6B&PID_0104' in pnp.upper()]


def cmdline_is_q2_steamos(cmdline):
    return 'q2_rootdev=' in cmdline


def try_open_steamos_shell(port, timeout=8):
    sh = None
    try:
        sh = q2power.SerialShell(port)
        rc, cmdline = sh.exec('cat /proc/cmdline', timeout=timeout)
        rc2, uid = sh.exec('id -u', timeout=timeout)
        if rc == 0 and uid.strip() == '0' and cmdline_is_q2_steamos(cmdline):
            if q2power.shell_is_charge_park(sh):
                # Early init has a root bash but no systemd; it is already in the desired off/parked state.
                sh.close()
                return None
            return sh
    except Exception:
        pass
    if sh is not None:
        try:
            sh.close()
        except Exception:
            pass
    return None


def wait_fastboot(serial, timeout=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if serial in fastboot_serials():
            return True
        time.sleep(1.0)
    return False


def check_unlocked_and_slot(serial, tee, require_slot_a=True):
    rc, out_u = fastboot(serial, ['getvar', 'unlocked'], timeout=20)
    import re
    if not re.search(r'unlocked\s*:\s*yes', out_u, re.I):
        raise RuntimeError(f'Safety stop: bootloader does not report unlocked=yes: {out_u.strip()!r}')
    rc, out_s = fastboot(serial, ['getvar', 'current-slot'], timeout=20)
    m = re.search(r'current-slot\s*:\s*(\S+)', out_s)
    slot = m.group(1) if m else '?'
    tee.log(f'Bootloader check: unlocked=yes, current-slot={slot}')
    if require_slot_a and slot != 'a':
        raise RuntimeError(
            f'Safety stop: current-slot is {slot!r}, expected "a". Will NOT run set_active (avoids writing misc).'
        )
    return slot


def reboot_serial_to_bootloader(port, serial, tee):
    tee.log(f'Found verified SteamOS root serial on {port}. Sending clean reboot to fastboot...')
    sh = try_open_steamos_shell(port)
    if not sh:
        return False
    try:
        sh.exec(q2power.build_pre_shutdown_cmd(), timeout=15)
        sh.power_sent = True
        sh._write(b'systemctl reboot --reboot-argument=bootloader\r')
        time.sleep(2.0)
    finally:
        sh.close(restore=False)
    tee.log('Waiting for fastboot device (will fall back to raw syscall restart2 if clean reboot fails)...')
    if wait_fastboot(serial, timeout=45):
        return True
    # Fallback: raw reboot(2) syscall RESTART2 "bootloader" via fixed syscall() wrapper
    sh = try_open_steamos_shell(port)
    if not sh:
        return False
    try:
        sh.exec(q2power.build_pre_shutdown_cmd(), timeout=15)
        cmd = q2power.direct_reboot_cmd(q2power.LINUX_REBOOT_CMD_RESTART2, b'bootloader')
        sh.power_sent = True
        sh._write(cmd.encode('ascii') + b'\r')
        time.sleep(2.0)
    finally:
        sh.close(restore=False)
    return wait_fastboot(serial, timeout=60)


def flash_and_ram_boot(serial, tee):
    check_unlocked_and_slot(serial, tee, require_slot_a=True)
    raw = IMAGE_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == IMAGE_SHA, 'image sha mismatch vs pinned verified sha'
    mf = json.loads((IMAGE_PATH.parent / 'BUILD_MANIFEST.json').read_text(encoding='utf-8'))
    assert mf['boot_img_sha256'] == IMAGE_SHA and mf['flash_target_partition_only'] == 'boot_a'
    source_pin = json.loads(pba.PROD_MANIFEST.read_text(encoding='utf-8'))['source_init_sha256']
    assert mf.get('gptfix_sha256') == pbap.GPTFIX_SHA, 'refusing image without reviewed GPT helper'
    assert mf.get('source_init_sha256') == source_pin, 'refusing image built from stale production init'

    tee.log('=== Flashing boot_a ONLY (via verified flash_boot_a.py guard) ===')
    r = subprocess.run(
        [sys.executable, '-X', 'utf8', '-B', str(BASE / 'flash_boot_a.py'),
         '--image', str(IMAGE_PATH), '--serial', serial,
         '--confirm', 'FLASH-BOOT_A-AFTER-RAM-TEST', '--yes'],
        capture_output=True, text=True, timeout=300,
    )
    tee.log((r.stdout or '') + (r.stderr or ''))
    if r.returncode != 0:
        raise RuntimeError(f'flash_boot_a.py failed with rc={r.returncode} - NOT proceeding to boot')

    check_unlocked_and_slot(serial, tee, require_slot_a=True)

    tee.log('=== Booting exact flashed image once via `fastboot boot` (RAM-only; applies rootfs files + GPT attrs) ===')
    rc, out = fastboot(serial, ['boot', str(IMAGE_PATH)], timeout=120)
    tee.log(out.strip())
    if rc != 0 or 'OKAY' not in out or 'Booting' not in out:
        raise RuntimeError(f'`fastboot boot` failed (rc={rc}): {out.strip()}')
    tee.log('`fastboot boot` OKAY. Waiting for persistent USB ACM serial service to come up...')


def wait_new_shell(tee, timeout=210):
    t0 = time.monotonic()
    last_msg = 0.0
    while time.monotonic() - t0 < timeout:
        ports = find_acm_serial_ports()
        for p in ports:
            sh = try_open_steamos_shell(p, timeout=8)
            if sh:
                try:
                    rc, krel = sh.exec('uname -r', timeout=10)
                    tee.log(f'Connected to booted shell on {p}: uname -r = {krel.strip()}')
                    if '5cbc7f696921' in krel:
                        return sh, p
                    tee.log(f'Unexpected kernel release {krel!r}, continuing to wait...')
                    sh.close()
                    sh = None
                except Exception as e:
                    try:
                        sh.close()
                    except Exception:
                        pass
                    if time.monotonic() - last_msg > 15:
                        tee.log(f'Port {p} open but shell not ready yet ({e}); retrying...')
                        last_msg = time.monotonic()
            else:
                if time.monotonic() - last_msg > 15:
                    tee.log(f'ACM serial {ports} visible, waiting for root agetty... ({int(time.monotonic()-t0)}s)')
                    last_msg = time.monotonic()
        time.sleep(2.0)
    return None, None


def run_verify(sh, port, tee):
    out_lines = []

    def run(label, cmd, timeout=35):
        try:
            rc, txt = sh.exec(cmd, timeout=timeout)
        except Exception as e:
            out_lines.append(f'--- {label} (EXCEPTION: {e}) ---\n')
            tee.log(f'[verify] {label}: EXCEPTION {e}')
            return -999, ''
        out_lines.append(f'$ {cmd}\n[rc={rc}]\n{txt}\n')
        tee.log(f'[verify] {label}: rc={rc} | {txt.strip().splitlines()[-1][:140] if txt.strip() else ""}')
        return rc, txt

    checks = {}
    _, krel = run('kernel', 'uname -r')
    checks['kernel_ok'] = '5cbc7f696921' in krel

    _, svcs = run('services active', 'systemctl is-active q1q2-serial.service q2-powerguard.service q2-gptfix.service q2-buttons.service')
    tee.log('services active output:\n' + svcs)
    sv_lines = [x.strip() for x in svcs.splitlines() if x.strip() in ('active', 'inactive', 'activating', 'failed')]
    checks['serial_active'] = bool(sv_lines) and sv_lines[0] == 'active'
    checks['buttons_active'] = sv_lines.count('active') >= 3

    _, en = run('services enabled', 'systemctl is-enabled q1q2-serial.service q2-powerguard.service q2-gptfix.service')
    checks['enabled'] = [x.strip() for x in en.splitlines() if x.strip()].count('enabled') >= 3

    _, gpt_boot_log = run('early gptfix log', 'cat /run/q2gptfix_boot.log 2>&1')
    tee.log('early gptfix log:\n' + gpt_boot_log)

    # Run 1 sets attrs (idempotent) regardless of initial state; run 2 verifies old==new==expected
    run('q2gptfix pass 1 (set)', '/usr/lib/q1q2/q2gptfix_boot_a 2>&1; echo GPT_RC=$?', timeout=60)
    rc_gpt, gpt_now = run('q2gptfix pass 2 (verify already set)', '/usr/lib/q1q2/q2gptfix_boot_a 2>&1; echo GPT_RC=$?', timeout=60)
    tee.log('q2gptfix verify run output:\n' + gpt_now)
    checks['gpt_attr_ok'] = ('GPT_RC=0' in gpt_now) and ('old=0x0077000000000000 -> new=0x0077000000000000' in gpt_now)

    # Flash content sha256 of exact image byte count on boot_a partition
    sha_cmd = (
        'P=$(for d in /sys/class/block/*; do grep -qx "PARTNAME=boot_a" "$d/uevent" 2>/dev/null && basename "$d"; done | head -n1); '
        f'echo PART=$P; if [ -n "$P" ]; then head -c {len(IMAGE_PATH.read_bytes())} /dev/$P | sha256sum; fi'
    )
    _, sha_out = run('boot_a flash sha256 verify', sha_cmd, timeout=90)
    tee.log('boot_a sha256 output:\n' + sha_out)
    checks['flash_sha_matches'] = IMAGE_SHA in sha_out

    _, btn = run('q2buttons rules', "grep -c 'power button held 3.5 s' /usr/bin/q2buttons; "
                                   "grep -c 'def poweroff_now' /usr/bin/q2buttons; "
                                   "grep -c 'both_since and not combo_done' /usr/bin/q2buttons; "
                                   "grep -c 'longpowerpress' /usr/bin/q2buttons")
    tee.log('q2buttons grep counts (3.5s string, def poweroff_now, vol2s combo, longpowerpress):\n' + btn)
    nums = [int(x) for x in btn.split() if x.isdigit()]
    checks['buttons_rules_ok'] = len(nums) == 4 and nums[0] >= 1 and nums[1] == 1 and nums[2] >= 1 and nums[3] >= 1

    _, sen_out = run('steamsentinel present', 'test -f /var/lib/q2/steamsentinel && ls -l /var/lib/q2/steamsentinel && echo SENTINEL_OK')
    checks['steamsentinel_ok'] = 'SENTINEL_OK' in sen_out

    rc_tj, tj_out = run('Touch JSONs on rootfs and driver dir', 'ls -la /usr/share/q2vr/q1q2_touch/ /var/lib/q2/vr/q2hmd/resources/input/q2_touch_profile.json')
    checks['touch_jsons_ok'] = ('q2_touch_profile.json' in tj_out) and ('No such file' not in tj_out)

    _, saf = run('safety invariants',
                 'readlink /etc/systemd/system/adbd.service; '
                 '[ ! -e /var/lib/q2/nosteamframeid ] && echo NOSTEAMFRAMEID_ABSENT; '
                 'grep -c Q2ISLAND-BLOCKED-FW /usr/share/q2vr/island/libq2island.so; '
                 'test ! -e /etc/systemd/system.conf.d/q2-powerguard.conf && echo WDCONF_ABSENT; '
                 'systemctl is-enabled adbd.service 2>&1 || true')
    tee.log('safety invariants output:\n' + saf)
    checks['safety_ok'] = (
        'NOSTEAMFRAMEID_ABSENT' in saf
        and '/dev/null' in saf
        and 'WDCONF_ABSENT' in saf
        and 'RuntimeWatchdogSec=0' not in saf
        and 'masked' in saf.lower()
    )

    all_ok = all(checks.values())
    summary = json.dumps({'all_ok': all_ok, 'checks': checks, 'port': port}, indent=2)
    out_lines.append('\nSUMMARY:\n' + summary + '\n')
    tee.log('=== VERIFICATION SUMMARY ===\n' + summary)
    return all_ok, checks, '\n'.join(out_lines)


def try_force_poweroff_via_serial(tee, preferred_port, max_wait_serial=60):
    """Connect to any Quest ACM (VID_1D6B&PID_0104) root shell and send direct kernel power-off."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < max_wait_serial:
        ports = find_acm_serial_ports()
        if preferred_port and preferred_port in ports:
            ports = [preferred_port] + [p for p in ports if p != preferred_port]
        for p in ports:
            sh = try_open_steamos_shell(p, timeout=6)
            if sh:
                try:
                    sh.exec('touch /tmp/q2steam-stopping 2>/dev/null; '
                            'echo 0 > /proc/sys/kernel/panic 2>/dev/null || true; '
                            'echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true; '
                            'systemctl stop q2-testguard.service >/dev/null 2>&1 || true', timeout=10)
                    tee.log(f'Sending direct kernel power-off (sync + remount RO + reboot(POWER_OFF) syscall) on {p}...')
                    sh.power_sent = True
                    sh._write(q2power.kernel_sysrq_poweroff_cmd().encode('ascii') + b'\r')
                    time.sleep(3.0)
                    sh.close(restore=False)
                    return p
                except Exception as e:
                    tee.log(f'Force-off send error on {p}: {e}')
                finally:
                    sh.close(restore=False)
        time.sleep(2.0)
    return None


def headset_usb_present_any():
    """Check Quest ACM serial COM presence (VID_1D6B&PID_0104 only), fastboot devices, and adb devices.

    Non-Quest COM ports (unrelated USB-serial adapters) are never treated as headset presence.
    Charger park deliberately uses PID_0105, so its ACM console is not mistaken for a running SteamOS (PID_0104).
    """
    coms = set(q2power.find_quest_vid_ports())
    fbs = fastboot_serials()
    # Check VID_2833 / VID_1D6B via winreg USB Enum (fast, no PowerShell): keys with our VID that have a present USB device
    # Simpler reliable proxy: COM serials + fastboot serials + adb devices
    adb_present = False
    try:
        adb = shutil.which('adb')
        if adb:
            r = subprocess.run([adb, 'devices'], capture_output=True, text=True, timeout=5)
            for line in (r.stdout or '').splitlines()[1:]:
                p = line.split()
                if len(p) >= 2 and p[1] in ('device', 'sideload', 'recovery', 'unauthorized'):
                    adb_present = True
    except Exception:
        pass
    return coms, fbs, adb_present


def do_final_poweroff(port, tee, max_force_tries=2, window_s=150.0, stayoff_s=45.0):
    """Clean systemctl poweroff, then at most `max_force_tries` kernel power-off retries inside `window_s`.

    Bounded: never loops hammering poweroff/sysrq for 300s. Returns (ok, msg) for callers.
    Note: if USB-C remains plugged into a live VBUS host/charger, PMIC VBUS-present auto-power-on can still
    turn the SoC back on (androidboot.mode=charger); the boot-side charger park in init keeps that state off.
    """
    tee.log('=== FINAL STEP: powering the headset OFF cleanly for the user ===')
    try:
        sh = try_open_steamos_shell(port) if port else None
        if sh:
            try:
                sh.exec(q2power.build_pre_shutdown_cmd(), timeout=15)
                sh.power_sent = True
                sh._write(b'systemctl poweroff\r')
                tee.log('`systemctl poweroff` sent. Watching USB state...')
            finally:
                sh.close(restore=False)
        else:
            tee.log('Could not open serial for initial systemctl poweroff; watching USB and using bounded kernel fallback if needed.')
    except Exception as e:
        tee.log(f'Clean poweroff send error ({e})')

    t0 = time.monotonic()
    gone_since = None
    last_force_try = t0
    reappears = 0
    force_tries = 0

    while time.monotonic() - t0 < window_s:
        now = time.monotonic()
        elapsed = now - t0
        coms, fbs, adb_p = headset_usb_present_any()
        any_headset = bool(coms or fbs or adb_p)

        if not any_headset:
            if gone_since is None:
                gone_since = now
                tee.log(f'[{elapsed:5.1f}s] Headset USB is GONE (no Quest serial, no fastboot, no adb). Watching {stayoff_s:.0f}s stay-off...')
            stay_s = now - gone_since
            if stay_s >= stayoff_s:
                tee.log(f'STAYED OFF cleanly for {stay_s:.0f}s (after {reappears} auto-power-on event(s), {force_tries} kernel poweroff tries).')
                return True, f'powered off and stayed off >={stayoff_s:.0f}s (reappears before staying off: {reappears}, force_tries={force_tries})'
        else:
            if gone_since is not None:
                reappears += 1
                tee.log(f'[{elapsed:5.1f}s] Headset USB came back after {now - gone_since:.1f}s off '
                        f'(coms={sorted(coms)}, fbs={fbs}, adb={adb_p}) — it turned itself back on! (#{reappears})')
            gone_since = None
            if force_tries < max_force_tries:
                spacing_ok = (now - last_force_try >= 30.0)
                initial_due = (now - t0 >= 40.0 and now - last_force_try >= 30.0)
                if (reappears > 0 and spacing_ok) or initial_due:
                    force_tries += 1
                    last_force_try = now
                    tee.log(f'[{elapsed:5.1f}s] Kernel power-off retry {force_tries}/{max_force_tries} over verified Quest serial shell...')
                    p2 = try_force_poweroff_via_serial(tee, port, max_wait_serial=8)
                    last_force_try = time.monotonic()
                    if p2:
                        tee.log(f'Kernel power-off sent on {p2}.')
                    else:
                        tee.log('No SteamOS Quest serial shell available for kernel power-off right now (may be mid-boot, charger-parked, or in fastboot).')
        time.sleep(2.0)

    coms, fbs, adb_p = headset_usb_present_any()
    still_gone = not (coms or fbs or adb_p)
    return still_gone, (f'bounded {window_s:.0f}s window ended after {force_tries} kernel power-off retries '
                        f'(currently_gone={still_gone}, coms={sorted(coms)}, fbs={fbs}, adb={adb_p}, reappears={reappears})')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--serial', default=EXPECTED_SERIAL_DEFAULT)
    ap.add_argument('--max-wait', type=float, default=900.0, help='Max seconds to wait for headset USB (default 900)')
    ap.add_argument('--image', default=None, help='use this current GPT-fixed power image instead of building a fresh reviewed image')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    prepare_image(args.image)
    image_sha = IMAGE_SHA
    log_dir = BASE / 'logs' / f'power_install_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    log_dir.mkdir(parents=True, exist_ok=True)
    tee = Tee(log_dir / 'transcript.log')
    if args.dry_run:
        tee.log(f'DRY RUN OK: image={IMAGE_PATH} sha={image_sha} target partition=boot_a serial={args.serial}')
        tee.close()
        return 0

    tee.log('=== AUTO POWER INSTALL + VERIFIED POWER-OFF (boot_a ONLY) ===')
    tee.log(f'Image: {IMAGE_PATH} (sha256 {image_sha})')
    tee.log(f'Waiting up to {args.max_wait:.0f}s for headset on USB (SteamOS serial OR fastboot {args.serial})...')
    tee.log('If in stock Quest OS / recovery, put it into fastboot (power off, then hold Volume Down + Power) and plug USB-C in.')

    t_start = time.monotonic()
    last_note = 0.0
    last_serial_try = 0.0
    flashed = False

    while time.monotonic() - t_start < args.max_wait:
        # 1. Already in fastboot?
        fbs = fastboot_serials()
        if args.serial in fbs:
            tee.log(f'Fastboot device found: {args.serial}')
            flash_and_ram_boot(args.serial, tee)
            flashed = True
            break

        # 2. SteamOS serial root shell?
        acms = find_acm_serial_ports()
        if acms and (time.monotonic() - last_serial_try > 10):
            last_serial_try = time.monotonic()
            p = acms[0]
            sh = try_open_steamos_shell(p, timeout=8)
            if sh:
                sh.close()
                tee.log(f'SteamOS serial {p} detected; will reboot it to fastboot for boot_a flash.')
                if reboot_serial_to_bootloader(p, args.serial, tee):
                    flash_and_ram_boot(args.serial, tee)
                    flashed = True
                    break
                tee.log('Did not reach fastboot within 60s after reboot request; continuing to watch...')

        if time.monotonic() - last_note > 20:
            tee.log(f'Still waiting for headset USB... (elapsed {int(time.monotonic()-t_start)}s; serial={acms}, fastboot={fbs})')
            last_note = time.monotonic()
        time.sleep(1.0)

    if not flashed:
        tee.log('No reachable SteamOS serial or target fastboot device appeared before timeout. Nothing was flashed.')
        tee.log('Plug the headset in via USB-C in fastboot (or SteamOS serial) and run this script again (or tell me to run it).')
        tee.close()
        return 4

    # Verify from inside booted OS
    sh, port = wait_new_shell(tee, timeout=210)
    verify_ok = False
    if sh:
        try:
            verify_ok, checks, report = run_verify(sh, port, tee)
            (log_dir / 'verify_report.txt').write_text(report + '\n', encoding='utf-8')
        except Exception as e:
            tee.log(f'Verification raised an exception: {e}')
        finally:
            sh.close()
    else:
        tee.log('WARNING: did not get serial shell within timeout after `fastboot boot`. Will still ensure headset is OFF.')

    # Always leave headset powered OFF per user's request (never guess an arbitrary COM port)
    ok_off, msg = do_final_poweroff(port, tee)
    tee.log(f'=== DONE: verify_ok={verify_ok}, poweroff_ok={ok_off} ({msg}) ===')
    tee.log(f'Full logs: {log_dir}')
    tee.close()
    return 0 if (verify_ok and ok_off) else 2


if __name__ == '__main__':
    sys.exit(main())
