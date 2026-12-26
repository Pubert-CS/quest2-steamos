#!/usr/bin/env python3
"""Resilient finisher for the ALREADY-FLASHED boot_a power-fix image.

Never runs `fastboot flash` (boot_a was already flashed OK at 17:56:35; re-flashing would only clear GPT bits again).
Never runs `set_active`, never touches misc/boot_b/dtbo/vbmeta, never touches Q2LOGS.

Survives USB drops / status-read failures / device re-enumeration:
  - If verified SteamOS root serial (VID_1D6B&PID_0104, q2_rootdev= in cmdline) appears -> use it directly.
  - Else if target fastboot serial appears stably (~4s) -> `fastboot boot` our exact already-flashed image in RAM.
  - Once in Linux: run full verification (including on-flash boot_a sha256 == image sha256 and q2gptfix attrs
    verified 0x0077000000000000 on pass 2) and then power headset OFF and watch >=60s that it STAYS off.
"""
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import do_power_install_and_off as d


def main():
    max_min = 20.0
    for i, a in enumerate(sys.argv[1:]):
        if a == '--max-min' and i + 2 <= len(sys.argv[1:]):
            max_min = float(sys.argv[1:][i + 1])

    # Build/validate the current reviewed image; never use the retired pre-fix hardcoded payloads.
    d.prepare_image()
    log_dir = BASE / 'logs' / f'power_resilient_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    log_dir.mkdir(parents=True, exist_ok=True)
    tee = d.Tee(log_dir / 'transcript.log')
    serial = '1WMHHA69DN3026'
    fb = shutil.which('fastboot')

    tee.log('=== RESILIENT FINISHER (NO FLASHING - boot_a already flashed) ===')
    tee.log(f'Watching up to {max_min:.0f} min for verified SteamOS serial or fastboot {serial}...')
    tee.log(f'Image for RAM boot / on-flash sha256 check: {d.IMAGE_PATH} sha256 {d.IMAGE_SHA}')

    t_end = time.monotonic() + max_min * 60
    boot_attempts = 0
    last_loop_log = 0.0
    seen_once = False

    while time.monotonic() < t_end:
        try:
            # Path A: verified SteamOS serial already up (e.g., it booted boot_a from flash itself)
            acms = d.find_acm_serial_ports()
            if acms:
                for p in acms:
                    sh = d.try_open_steamos_shell(p, timeout=8)
                    if sh:
                        tee.log(f'Verified SteamOS root serial already live on {p}! Using it directly (no fastboot needed).')
                        verify_ok, checks, report, ok_off, off_msg = do_verify_then_off(sh, p, tee, log_dir)
                        tee.close()
                        return 0 if (verify_ok and ok_off) else 2

            # Path B: fastboot bootloader visible and stable
            fbs = d.fastboot_serials()
            if serial in fbs:
                seen_once = True
                # Require stable presence across 3 checks ~1.2s apart
                stable = True
                for _ in range(3):
                    time.sleep(1.2)
                    if serial not in d.fastboot_serials():
                        stable = False
                        break
                if not stable:
                    tee.log('Fastboot device is flapping on USB (disappeared within 3s) — waiting for a stable window...')
                    continue

                tee.log(f'Fastboot {serial} stable. Checking unlocked / current-slot (read-only)...')
                try:
                    d.check_unlocked_and_slot(serial, tee, require_slot_a=False)
                except Exception as e:
                    tee.log(f'getvar check failed (USB drop?): {e} — retrying...')
                    time.sleep(3.0)
                    continue

                if boot_attempts and boot_attempts % 6 == 0:
                    tee.log('Paused after 6 boot attempts — cooling down 20s for USB/cable...')
                    time.sleep(20.0)

                boot_attempts += 1
                tee.log(f'=== `fastboot boot` attempt #{boot_attempts} (RAM-only, no flash writes) ===')
                try:
                    r = subprocess.run(
                        [fb, '-s', serial, 'boot', str(d.IMAGE_PATH)],
                        capture_output=True, text=True, timeout=120,
                    )
                    out = ((r.stdout or '') + (r.stderr or '')).strip()
                    rc = r.returncode
                except subprocess.TimeoutExpired as e:
                    out = f'TIMEOUT: {e}'
                    rc = 124
                except Exception as e:
                    out = f'EXCEPTION: {e!r}'
                    rc = 999
                tee.log(out)

                # Hard rejection by ABL (device still in fastboot and clean non-USB error) -> don't hammer forever
                usb_err_markers = ('Status read failed', 'Too many links', 'No such device', 'not found',
                                   'Disconnected', 'disconnected', 'timeout', 'Timed out', 'LibUsb', 'usb')
                is_usb_drop = rc != 0 and any(m.lower() in out.lower() for m in usb_err_markers)

                # Watch up to 90s for our ACM serial to enumerate (Linux booting)
                t_b = time.monotonic()
                got_linux = False
                fb_back_since = None
                while time.monotonic() - t_b < 90:
                    if time.monotonic() > t_end:
                        break
                    ac2 = d.find_acm_serial_ports()
                    if ac2:
                        for p in ac2:
                            sh2 = d.try_open_steamos_shell(p, timeout=8)
                            if sh2:
                                tee.log(f'Linux serial up on {p} after `fastboot boot` — verifying...')
                                verify_ok, checks, report, ok_off, off_msg = do_verify_then_off(sh2, p, tee, log_dir)
                                tee.close()
                                return 0 if (verify_ok and ok_off) else 2
                        got_linux = True  # serial interface is enumerating, stay in this inner watch
                        break
                    now_b = time.monotonic()
                    if serial in d.fastboot_serials():
                        if fb_back_since is None:
                            fb_back_since = now_b
                        # Device landed back in fastboot and stayed there 12s+ with no serial -> boot failed/dropped back
                        if now_b - fb_back_since >= 12.0:
                            tee.log(f'Back in fastboot for {now_b - fb_back_since:.0f}s with no serial — ending this boot attempt.')
                            break
                        # Hard clean refusal check (non-USB error + stable fastboot)
                        if not is_usb_drop and rc != 0 and now_b - fb_back_since >= 4.0:
                            tee.log('Device cleanly refused `fastboot boot` in fastboot (not USB link drop). Stopping rather than looping.')
                            (log_dir / 'summary.json').write_text(json.dumps({
                                'outcome': 'fastboot cleanly refused `fastboot boot`', 'last_fastboot_out': out
                            }, indent=2), encoding='utf-8')
                            tee.close()
                            return 5
                    else:
                        fb_back_since = None
                    time.sleep(2.0)

                if got_linux:
                    # ACM port enumerated but agetty wasn't ready inside inner loop; give wait_new_shell a chance
                    sh, port = d.wait_new_shell(tee, timeout=120)
                    if sh:
                        verify_ok, checks, report, ok_off, off_msg = do_verify_then_off(sh, port, tee, log_dir)
                        tee.close()
                        return 0 if (verify_ok and ok_off) else 2
                tee.log(f'Boot attempt #{boot_attempts} did not yield a shell yet (usb_drop={is_usb_drop}); continuing to watch...')
                time.sleep(4.0)

            if time.monotonic() - last_loop_log > 25:
                tee.log(f'Watching... (elapsed {int(max_min*60 - (t_end - time.monotonic()))}s, serial={acms}, fastboot={fbs}, boot_attempts={boot_attempts})')
                last_loop_log = time.monotonic()
            time.sleep(1.5)
        except Exception as e:
            tee.log(f'Outer loop caught {type(e).__name__}: {e} — continuing (no device writes made).')
            time.sleep(3.0)

    tee.log(f'Reached {max_min:.0f} min timeout without completing. seen_fastboot_once={seen_once}, boot_attempts={boot_attempts}.')
    (log_dir / 'summary.json').write_text(json.dumps({
        'outcome': 'timeout waiting for stable USB session', 'seen_fastboot_once': seen_once, 'boot_attempts': boot_attempts
    }, indent=2), encoding='utf-8')
    tee.close()
    return 4


def do_verify_then_off(sh, port, tee, log_dir):
    verify_ok = False
    checks = {}
    report = ''
    try:
        verify_ok, checks, report = d.run_verify(sh, port, tee)
        (log_dir / 'verify_report.txt').write_text(report + '\n', encoding='utf-8')
    except Exception as e:
        tee.log(f'Verification exception: {e!r}')
    finally:
        try:
            sh.close()
        except Exception:
            pass

    try:
        ok_off, off_msg = d.do_final_poweroff(port, tee)
    except Exception as e:
        tee.log(f'do_final_poweroff exception: {e!r}')
        ok_off, off_msg = False, f'exception: {e!r}'

    summary = {
        'verify_ok': verify_ok,
        'checks': checks,
        'poweroff_ok': ok_off,
        'poweroff_msg': off_msg,
        'port_used': port,
    }
    (log_dir / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    tee.log('=== FINAL SUMMARY ===\n' + json.dumps(summary, indent=2))
    return verify_ok, checks, report, ok_off, off_msg


if __name__ == '__main__':
    sys.exit(main())
