#!/usr/bin/env python3
"""Recovery + power-install + verified power-off for v2 fixed image (boot_a ONLY).

v2 fixes vs v1:
  - Uses main thread's proven SERIAL_SH (forces peripheral mode, unbinds other gadgets, binds UDC in ~10s).
  - Does NOT set RuntimeWatchdogSec=0; explicitly `rm -f`s /etc/systemd/system.conf.d/q2-powerguard.conf on userdata
    before systemd starts.

Flow (never writes anything except `boot_a` flash; never touches misc/boot_b/dtbo/vbmeta; never Q2LOGS):
  1. Wait for fastboot 1WMHHA69DN3026 (or verified SteamOS serial to reboot into bootloader).
  2. Check unlocked=yes and current-slot=a (never set_active).
  3. `fastboot flash boot_a` v2 image (via verified flash_boot_a.py guard).
  4. `fastboot boot` same v2 image once (RAM-only) -> restores GPT attrs + installs files on userdata + cleans v1 drop-in.
  5. Connect over proven ACM serial (~10-20s) -> verify all invariants + on-flash sha256 + GPT attrs.
  6. Power headset OFF cleanly and watch >=60s that it STAYS off (kernel SysRq power-off fallback).
"""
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
import do_power_install_and_off as d

IMAGE_PATH = BASE / 'out/boot_a_power_20261225_180845/boot_steamos.img'
IMAGE_SHA = '5ff0a989d5ccc4b1d6a22576514c047805b7f4f5bfb8ed6d04aaff5df05425af'
SERIAL = '1WMHHA69DN3026'


def verify_v2(sh, port, tee):
    out_lines = []

    def run(label, cmd, timeout=40):
        try:
            rc, txt = sh.exec(cmd, timeout=timeout)
        except Exception as e:
            out_lines.append(f'--- {label} (EXC: {e}) ---\n')
            tee.log(f'[verify] {label}: EXCEPTION {e}')
            return -999, ''
        out_lines.append(f'$ {cmd}\n[rc={rc}]\n{txt}\n')
        tee.log(f'[verify] {label}: rc={rc} | {txt.strip()[:120].replace(chr(10), " | ")}')
        return rc, txt

    checks = {}
    _, krel = run('kernel release', 'uname -r')
    checks['kernel_ok'] = '5cbc7f696921' in krel

    _, up = run('uptime', 'cat /proc/uptime')
    try:
        up_s = float(up.split()[0])
    except Exception:
        up_s = 0.0
    # If uptime already > 45s and we're still alive with serial, boot did not immediately reset
    checks['uptime_ok'] = up_s > 15.0

    _, act = run('serial service active', 'systemctl is-active q1q2-serial.service')
    checks['serial_active'] = act.strip().splitlines()[0].strip() == 'active' if act.strip() else False

    # v2 specific: old watchdog drop-in removed, no RuntimeWatchdogSec override
    _, wdc = run('no v1 watchdog drop-in on rootfs', 'test ! -e /etc/systemd/system.conf.d/q2-powerguard.conf && echo WDCONF_ABSENT; ls /etc/systemd/system.conf.d/ 2>&1')
    checks['watchdog_clean'] = 'WDCONF_ABSENT' in wdc and 'RuntimeWatchdogSec=0' not in wdc

    # GPT boot_a attrs: pass 1 ensures set, pass 2 proves old==new==0x0077000000000000 with verified readback
    run('q2gptfix pass 1', '/usr/lib/q1q2/q2gptfix_boot_a 2>&1; echo RC=$?', timeout=60)
    _, g2 = run('q2gptfix pass 2 (verify already set)', '/usr/lib/q1q2/q2gptfix_boot_a 2>&1; echo RC=$?', timeout=60)
    tee.log('GPT pass 2 full output:\n' + g2)
    checks['gpt_attrs_ok'] = ('RC=0' in g2) and ('old=0x0077000000000000 -> new=0x0077000000000000' in g2)

    # On-flash boot_a bytes match v2 image exactly
    img_size = IMAGE_PATH.stat().st_size
    sha_cmd = (
        'P=$(for dir in /sys/class/block/*; do grep -qx "PARTNAME=boot_a" "$dir/uevent" 2>/dev/null && basename "$dir"; done | head -n1); '
        f'echo PART=$P; if [ -n "$P" ]; then head -c {img_size} /dev/$P | sha256sum; fi'
    )
    _, sha_out = run('on-flash boot_a sha256', sha_cmd, timeout=90)
    tee.log('boot_a sha256 output:\n' + sha_out)
    checks['flash_sha_ok'] = IMAGE_SHA in sha_out

    # Power rules + volume PC-mode combo preserved
    _, btn = run('q2buttons rules',
                 "grep -c 'power button held 3.5 s' /usr/bin/q2buttons; "
                 "grep -c 'def poweroff_now' /usr/bin/q2buttons; "
                 "grep -c 'both_since and not combo_done' /usr/bin/q2buttons; "
                 "grep -c 'AllowSuspend=no' /etc/systemd/sleep.conf.d/q2-nosuspend.conf")
    nums = [int(x) for x in btn.split() if x.isdigit()]
    tee.log('q2buttons counts: ' + repr(nums))
    checks['buttons_ok'] = len(nums) == 4 and nums[0] >= 1 and nums[1] == 1 and nums[2] >= 1 and nums[3] == 1

    _, sen = run('steamsentinel enabled', 'test -f /var/lib/q2/steamsentinel && echo SEN_OK')
    checks['sentinel_ok'] = 'SEN_OK' in sen

    _, tj = run('Touch JSONs installed', 'test -f /usr/share/q2vr/q1q2_touch/q2_touch_profile.json && test -f /var/lib/q2/vr/q2hmd/resources/input/q2_touch_profile.json && echo JSONS_OK')
    checks['touch_jsons_ok'] = 'JSONS_OK' in tj

    _, saf = run('safety invariants',
                 'readlink /etc/systemd/system/adbd.service; '
                 '[ ! -e /var/lib/q2/nosteamframeid ] && echo NOSTEAMFRAMEID_ABSENT; '
                 'grep -c Q2ISLAND-BLOCKED-FW /usr/share/q2vr/island/libq2island.so; '
                 'systemctl is-enabled adbd.service 2>&1 || true')
    checks['safety_ok'] = (
        'NOSTEAMFRAMEID_ABSENT' in saf and '/dev/null' in saf and 'masked' in saf.lower()
    )

    all_ok = all(checks.values())
    summary = {'all_ok': all_ok, 'checks': checks, 'port': port}
    report = '\n'.join(out_lines) + '\nSUMMARY:\n' + json.dumps(summary, indent=2) + '\n'
    tee.log('=== VERIFY SUMMARY ===\n' + json.dumps(summary, indent=2))
    return all_ok, checks, report


def attempt_once(tee):
    """Returns (done_bool, ok_bool, msg). If done_bool True, caller stops. If False, keep watching."""
    # 1. Check SteamOS serial first (if already running fixed/clean serial and can reach fastboot cleanly)
    acms = d.find_acm_serial_ports()
    if acms:
        for p in acms:
            sh = d.try_open_steamos_shell(p, timeout=8)
            if sh:
                sh.close()
                tee.log(f'SteamOS serial {p} present; sending clean reboot to bootloader...')
                if d.reboot_serial_to_bootloader(p, SERIAL, tee):
                    break

    # 2. Need fastboot SERIAL
    if SERIAL not in d.fastboot_serials():
        return False, False, 'fastboot not present yet'

    # Confirm stable for ~2.5s
    time.sleep(1.2)
    if SERIAL not in d.fastboot_serials() or SERIAL not in d.fastboot_serials():
        return False, False, 'fastboot flapping'

    try:
        d.check_unlocked_and_slot(SERIAL, tee, require_slot_a=True)
    except Exception as e:
        tee.log(f'Pre-flash bootloader check failed: {e}')
        return True, False, f'bootloader safety check failed: {e}'

    # 3. Flash boot_a ONLY
    tee.log('=== Flashing v2 image to boot_a ONLY ===')
    try:
        r = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(BASE / 'flash_boot_a.py'),
             '--image', str(IMAGE_PATH), '--serial', SERIAL,
             '--confirm', 'FLASH-BOOT_A-AFTER-RAM-TEST', '--yes'],
            capture_output=True, text=True, timeout=300,
        )
    except Exception as e:
        tee.log(f'flash_boot_a.py exception: {e!r} — will retry watching')
        return False, False, f'flash subprocess exception: {e!r}'
    tee.log((r.stdout or '') + (r.stderr or ''))
    if r.returncode != 0:
        tee.log(f'flash_boot_a.py rc={r.returncode} — retrying from fastboot watch')
        return False, False, 'flash_boot_a rc!=0'

    try:
        d.check_unlocked_and_slot(SERIAL, tee, require_slot_a=True)
    except Exception as e:
        tee.log(f'Post-flash getvar check failed: {e}')

    # 4. `fastboot boot` same image once in RAM (with tolerance for USB status read errors)
    tee.log('=== `fastboot boot` v2 image once in RAM (applies rootfs cleanup + GPT attrs + proven serial) ===')
    fb = shutil.which('fastboot')
    try:
        r = subprocess.run([fb, '-s', SERIAL, 'boot', str(IMAGE_PATH)], capture_output=True, text=True, timeout=120)
        tee.log(((r.stdout or '') + (r.stderr or '')).strip())
    except Exception as e:
        tee.log(f'`fastboot boot` exception (may still boot if USB dropped at handoff): {e!r}')

    # 5. Wait for proven serial shell (should appear ~10-30s after switch_root)
    sh, port = d.wait_new_shell(tee, timeout=150)
    if not sh:
        tee.log('Serial shell did not appear within 150s of `fastboot boot`. Will keep watching for another fastboot/serial window.')
        return False, False, 'serial shell not seen after boot'

    try:
        verify_ok, checks, report = verify_v2(sh, port, tee)
        (tee.log_dir / 'verify_report.txt').write_text(report + '\n', encoding='utf-8')
    except Exception as e:
        tee.log(f'verify_v2 exception: {e!r}')
        verify_ok, checks = False, {}
    finally:
        try:
            sh.close()
        except Exception:
            pass

    # 6. Power off for user and watch it stays off
    ok_off, msg = d.do_final_poweroff(port, tee)
    summary = {
        'image_sha256': IMAGE_SHA,
        'verify_ok': verify_ok,
        'checks': checks,
        'poweroff_ok': ok_off,
        'poweroff_msg': msg,
        'port': port,
    }
    (tee.log_dir / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    tee.log('=== FINAL RESULT ===\n' + json.dumps(summary, indent=2))
    return True, (verify_ok and ok_off), json.dumps(summary)


def main():
    assert hashlib.sha256(IMAGE_PATH.read_bytes()).hexdigest() == IMAGE_SHA, 'v2 image sha mismatch'
    mf = json.loads((IMAGE_PATH.parent / 'BUILD_MANIFEST.json').read_text(encoding='utf-8'))
    assert mf['boot_img_sha256'] == IMAGE_SHA and mf['flash_target_partition_only'] == 'boot_a'

    log_dir = BASE / 'logs' / f'recover_v2_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    log_dir.mkdir(parents=True, exist_ok=True)
    tee = d.Tee(log_dir / 'transcript.log')
    tee.log_dir = log_dir

    tee.log('=== RECOVER + v2 POWER INSTALL + VERIFIED POWER-OFF (boot_a ONLY) ===')
    tee.log(f'Waiting for fastboot {SERIAL} on USB... Image sha256={IMAGE_SHA}')

    t0 = time.monotonic()
    max_s = 20 * 60
    last_log = 0.0
    attempt_n = 0

    while time.monotonic() - t0 < max_s:
        try:
            attempt_n_before = attempt_n
            # Only count an attempt when flash actually starts (detect via transcript? simpler: wrap inside)
            res = attempt_once_guarded(tee)
            if res is None:
                pass
            else:
                done, ok, msg = res
                attempt_n += 1
                tee.log(f'Attempt #{attempt_n} finished: done={done}, ok={ok}, msg={msg}')
                if done:
                    tee.close()
                    return 0 if ok else 2
        except Exception as e:
            tee.log(f'Outer loop caught exception (continuing safely): {e!r}')

        if time.monotonic() - last_log > 25:
            tee.log(f'Still watching for fastboot {SERIAL} on USB... (elapsed {int(time.monotonic()-t0)}s; '
                    f'serial={d.find_acm_serial_ports()}, fastboot={d.fastboot_serials()})')
            last_log = time.monotonic()
        time.sleep(2.0)

    tee.log('Timed out after 20 min waiting for fastboot on USB. Nothing further done.')
    tee.close()
    return 4


def attempt_once_guarded(tee):
    """Wrapper that runs attempt_once only when fastboot (or SteamOS serial) is visible."""
    fbs = d.fastboot_serials()
    acms = d.find_acm_serial_ports()
    if SERIAL not in fbs and not acms:
        return None
    return attempt_once(tee)


if __name__ == '__main__':
    sys.exit(main())
