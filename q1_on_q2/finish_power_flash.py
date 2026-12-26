#!/usr/bin/env python3
"""Finish the boot_a power-fix install after boot_a was ALREADY flashed:
  - verifies unlocked=yes and current-slot=a (never set_active, never misc),
  - boots the exact already-flashed image once via `fastboot boot` (RAM-only), tolerant of USB status-read drops,
  - runs full in-OS verification (including sha256 of on-flash boot_a == image sha256, GPT attrs, guards, Touch JSONs),
  - powers headset OFF and watches >=60s that it stays off (with kernel SysRq power-off fallback).
"""
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import do_power_install_and_off as d
import q2power


def main():
    # RAM-boot only a currently reviewed GPT-fixed image, never a retired pre-fix payload.
    d.prepare_image()
    log_dir = BASE / 'logs' / f'power_finish_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    log_dir.mkdir(parents=True, exist_ok=True)
    tee = d.Tee(log_dir / 'transcript.log')
    serial = '1WMHHA69DN3026'

    # 1. Confirm stable fastboot presence
    for attempt in range(30):
        fbs = d.fastboot_serials()
        if serial in fbs:
            break
        time.sleep(1.0)
    else:
        tee.log(f'Refusing to continue: {serial} not in fastboot (fastboot devices={d.fastboot_serials()})')
        tee.close()
        return 4

    time.sleep(2.0)
    if serial not in d.fastboot_serials():
        tee.log('Fastboot device flapped; waiting up to 30s for it to settle...')
        if not d.wait_fastboot(serial, timeout=30):
            tee.log('Did not settle in fastboot. Nothing else done.')
            tee.close()
            return 4

    # 2. Verify unlocked + current-slot=a (read-only)
    d.check_unlocked_and_slot(serial, tee, require_slot_a=True)

    # 3. Boot the exact already-flashed image once in RAM via `fastboot boot`
    fb = shutil.which('fastboot')
    booted_ok = False
    for boot_attempt in (1, 2, 3):
        tee.log(f'=== `fastboot boot` attempt {boot_attempt} (RAM boot of exact image already on boot_a) ===')
        try:
            r = subprocess.run(
                [fb, '-s', serial, 'boot', str(d.IMAGE_PATH)],
                capture_output=True, text=True, timeout=120,
            )
            out = (r.stdout or '') + (r.stderr or '')
            rc = r.returncode
        except subprocess.TimeoutExpired as e:
            out = f'TIMEOUT: {e}'
            rc = 124
        tee.log(out.strip())

        # Regardless of rc, give USB 25s to either show our ACM serial (it booted!) or return to fastboot (it didn't)
        t0 = time.monotonic()
        saw_serial = False
        while time.monotonic() - t0 < 25:
            acms = d.find_acm_serial_ports()
            if acms:
                tee.log(f'USB ACM serial appeared ({acms}) — image is booting Linux!')
                saw_serial = True
                booted_ok = True
                break
            time.sleep(1.0)
        if saw_serial:
            break

        fbs_now = d.fastboot_serials()
        tee.log(f'No ACM serial in 25s window. fastboot now={fbs_now}')
        if serial in fbs_now and boot_attempt < 3:
            tee.log('Still in fastboot — retrying `fastboot boot`...')
            time.sleep(2.0)
            continue
        # No serial and no fastboot: kernel may be mid-init before serial service starts; go to wait_new_shell
        booted_ok = True
        break

    if not booted_ok:
        tee.log('`fastboot boot` did not boot the image after 3 attempts. Headset left untouched in fastboot.')
        tee.close()
        return 5

    # 4. Verify from inside Linux
    sh, port = d.wait_new_shell(tee, timeout=240)
    verify_ok = False
    checks = {}
    if sh:
        try:
            verify_ok, checks, report = d.run_verify(sh, port, tee)
            (log_dir / 'verify_report.txt').write_text(report + '\n', encoding='utf-8')
        except Exception as e:
            tee.log(f'Verification raised an exception: {e!r}')
        finally:
            try:
                sh.close()
            except Exception:
                pass
    else:
        tee.log('WARNING: serial shell did not come up after boot.')

    # 5. Power off and verify it stays off
    ok_off, msg = d.do_final_poweroff(port or 'COM5', tee)
    summary = {
        'verify_ok': verify_ok,
        'checks': checks,
        'poweroff_ok': ok_off,
        'poweroff_msg': msg,
        'port_used': port,
    }
    (log_dir / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    tee.log('=== FINAL SUMMARY ===\n' + json.dumps(summary, indent=2))
    tee.close()
    return 0 if (verify_ok and ok_off) else 2


if __name__ == '__main__':
    sys.exit(main())
