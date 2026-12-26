"""Return Quest 2 (serial 1WMHHA69DN3026) from SteamOS back to stock Quest OS on slot _a.

Does NOT touch any bundle files. Never touches xbl/abl/tz/vbmeta/super/misc/boot_b.
1. Verifies saved stock boot_a image SHA-256 on PC.
2. Waits for / finds device in fastboot (reboots from Android via adb if present; else prints button steps).
3. Flashes ONLY boot_a with verified stock image, then wipes userdata via fastboot (never misc).
4. Boots via `fastboot continue`.
"""
import hashlib, os, subprocess, sys, time

SER = '1WMHHA69DN3026'
HERE = os.path.abspath(os.path.dirname(__file__))
BK_FILE = os.path.join(HERE, 'latest_pre_install_backup.txt')
BK = open(BK_FILE, encoding='utf-8').read().strip() if os.path.exists(BK_FILE) else r'C:\Users\shiddypantz677\q2-steamos-setup\pre_install_backup_20261225_124715'
BOOT_IMG = os.path.join(BK, 'boot_a_stock_52371960023100150.img')
BOOT_SHA = '2a87a8c97048cee99b054099a1516c34e231457f5166edaab081d6e692200f37'

LOG_DIR = os.path.join(BK, 'restore_logs_' + time.strftime('%Y%m%d_%H%M%S'))
os.makedirs(LOG_DIR, exist_ok=False)
lf = open(os.path.join(LOG_DIR, 'return_to_quest_os.log'), 'w', encoding='utf-8', buffering=1)

def log(s):
    print(s, flush=True)
    lf.write(str(s) + '\n')

def run(a, t=60):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=t)
        out = (r.stdout or '') + (r.stderr or '')
        return r.returncode, out.strip()
    except subprocess.TimeoutExpired:
        return -999, f'TIMEOUT after {t}s: {a}'

def fastboot_serial_present():
    rc, out = run(['fastboot', 'devices', '-l'], 10)
    return any(SER in ln and 'fastboot' in ln for ln in out.splitlines())

def main():
    log(f'Stock boot_a restore image: {BOOT_IMG}')
    assert os.path.exists(BOOT_IMG), f'missing {BOOT_IMG}'
    h = hashlib.sha256(open(BOOT_IMG, 'rb').read()).hexdigest()
    assert h == BOOT_SHA and os.path.getsize(BOOT_IMG) == 83886080, f'bad boot_a hash/size {h}'
    log(f'boot_a SHA-256 verified: {h}')

    if not fastboot_serial_present():
        log('Not in fastboot; trying `adb reboot bootloader` (if Android/adb is up)...')
        run(['adb', '-s', SER, 'reboot', 'bootloader'], 15)
        t0 = time.time()
        while time.time() - t0 < 45 and not fastboot_serial_present():
            time.sleep(2)
    if not fastboot_serial_present():
        log('Device is not in fastboot. Do this on the headset:')
        log('  1. Hold POWER for ~10 seconds to force power off.')
        log('  2. Hold VOLUME DOWN + POWER until the bootloader menu appears.')
        log('  3. Plug the USB cable into your PC and re-run this script.')
        return 2

    rc, out = run(['fastboot', '-s', SER, 'getvar', 'current-slot'], 15)
    log(f'current-slot: {out}')
    if 'current-slot: a' not in out:
        log('ABORT: active slot is not a. Refusing to touch anything until slot A is active (pick Boot slot A in bootloader menu).')
        return 3
    rc, out = run(['fastboot', '-s', SER, 'getvar', 'unlocked'], 15)
    log(f'unlocked: {out}')
    if 'unlocked: yes' not in out:
        log('ABORT: bootloader is not unlocked.')
        return 4

    log('Flashing ONLY boot_a with verified stock image...')
    rc, out = run(['fastboot', '-s', SER, 'flash', 'boot_a', BOOT_IMG], 120)
    log(out)
    if rc != 0 or 'FAILED' in out:
        log('ABORT: flashing boot_a failed. Device is still in fastboot; nothing else was touched.')
        return 5

    log('Erasing userdata so Android formats a fresh /data on boot (formattable in fstab)...')
    rc, out = run(['fastboot', '-s', SER, 'erase', 'userdata'], 120)
    log(out)
    if rc != 0 or 'FAILED' in out:
        log('boot_a was restored, but erase userdata failed. You can finish by choosing Factory data reset in the boot menu, then booting.')
        return 6

    log('Booting via fastboot continue (no misc/BCB write)...')
    rc, out = run(['fastboot', '-s', SER, 'continue'], 30)
    log(out)
    log('Done. Stock Quest OS should now do a clean first-boot setup (~5 min). Your bootloader unlock is still ON.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
