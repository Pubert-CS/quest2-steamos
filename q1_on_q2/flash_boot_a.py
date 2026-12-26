#!/usr/bin/env python3
"""Guarded boot_a-ONLY flash helper for the persistent Q1-Touch image.

NEVER run automatically. Writes ONLY the `boot_a` partition (never `boot`, never `boot_b`, never
`misc`/`xbl`/`abl`/`tz`/`dtbo`/`vbmeta`/`persist`/`super`/eFuses). Never unlocks or locks the bootloader,
never erases or formats anything, never touches Meta partitions, never triggers factory reset.
Run ONLY after the RAM test (RUN_RAM_TEST.bat) has been verified on your headset.
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIRM_PHRASE = 'FLASH-BOOT_A-AFTER-RAM-TEST'
LIMIT = 80 * 1024 * 1024
GPTFIX_SHA = '2156e4cf085a2f3761421ccfca1426e0213b22b49cf4e19e56c5580ddf4ac373'


def gpt_manifest_ok(manifest):
    return manifest.get('gptfix_sha256') == GPTFIX_SHA


def run(args, timeout=60):
    print('+', ' '.join(str(a) for a in args), flush=True)
    try:
        r = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        msg = f'TIMEOUT after {timeout}s running: {" ".join(str(a) for a in args)} (device disconnected or not responding?)'
        print(msg, flush=True)
        return 124, msg
    out = (r.stdout or '') + (r.stderr or '')
    if out.strip():
        print(out.rstrip(), flush=True)
    return r.returncode, out


def main():
    ap = argparse.ArgumentParser(description='Flash verified Q1-Touch image to boot_a ONLY (after RAM pass)')
    ap.add_argument('--image', default=None, help='path to boot_steamos.img (default: newest GPT-verified package_boot_a* output)')
    ap.add_argument('--no-gpt-fix', action='store_true', help='UNSAFE: flash an image without the current GPT repair (prints a manual-restore warning)')
    ap.add_argument('--serial', default=None, help='fastboot device serial if more than one is connected')
    ap.add_argument('--confirm', default='', help=f'must equal {CONFIRM_PHRASE}')
    ap.add_argument('--yes', action='store_true', help='skip second interactive prompt (confirm flag still required)')
    args = ap.parse_args()

    if args.confirm != CONFIRM_PHRASE:
        raise SystemExit(
            f'Refusing to flash. Pass --confirm {CONFIRM_PHRASE} (or run FLASH_BOOT_A_AFTER_RAM_TEST.bat interactively).\n'
            'Only do this AFTER you have verified the RAM-only test on your Quest 2 '
            '(RUN_RAM_TEST.bat: head 6DoF, Touch controllers, buttons/sticks, menu->dashboard, haptics, 72 Hz picture).')

    if args.image:
        img = Path(args.image).resolve()
    else:
        cands = sorted(list((BASE / 'out').glob('boot_a_power_*/boot_steamos.img'))
                       + list((BASE / 'out').glob('boot_a_q1touch_*/boot_steamos.img')),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            raise SystemExit('No built boot_a image found. Run BUILD_BOOT_A.bat first.')
        img = cands[0].resolve()

    if img.name.lower() == 'diag_boot.img' or 'diag' in img.name.lower():
        raise SystemExit('Refusing diag image name.')
    if not img.exists():
        raise SystemExit(f'Image not found: {img}')
    data = img.read_bytes()
    if data[:8] != b'ANDROID!' or len(data) > LIMIT or len(data) < 4096:
        raise SystemExit('Not a valid Android boot image <= 80 MiB.')
    sha = hashlib.sha256(data).hexdigest()

    mf_path = img.parent / 'BUILD_MANIFEST.json'
    if not mf_path.exists():
        raise SystemExit(f'Missing {mf_path} - only images built and verified by package_boot_a*.py can be flashed.')
    mf = json.loads(mf_path.read_text(encoding='utf-8'))
    if mf.get('boot_img_sha256') != sha or mf.get('flash_target_partition_only') != 'boot_a':
        raise SystemExit('Image sha256 does not match BUILD_MANIFEST.json boot_img_sha256 / boot_a target.')
    if not args.no_gpt_fix and not gpt_manifest_ok(mf):
        raise SystemExit('Refusing image without the current boot_a GPT repair (missing/mismatched gptfix_sha256). '
                         'Rebuild with either current packer, or explicitly pass --no-gpt-fix after making a manual GPT-restore plan.')
    if args.no_gpt_fix:
        print('WARNING: --no-gpt-fix allows fastboot flash boot_a to clear slot priority/tries without automatic restoration. '
              'You MUST restore 0x0077000000000000 on boot_a manually or XBL may fall back to fastboot.')

    fb = shutil.which('fastboot')
    if not fb:
        raise SystemExit('fastboot.exe not found on PATH.')

    rc, out = run([fb, 'devices'], 20)
    devs = []
    for line in out.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == 'fastboot':
            devs.append(parts[0])
    devs = sorted(set(devs))
    if args.serial:
        if args.serial not in devs:
            raise SystemExit(f'Requested serial {args.serial} not in fastboot devices: {devs}')
        serial = args.serial
    else:
        if not devs:
            raise SystemExit('No device in fastboot mode on USB.\n'
                             'Boot the headset into the bootloader first (e.g. power off, then hold Power + Volume Down), '
                             'confirm fastboot devices lists it, then run this again. Do not run over WiFi.')
        if len(devs) > 1:
            raise SystemExit(f'Multiple fastboot devices {devs} - pass --serial <id> explicitly.')
        serial = devs[0]

    # Verify bootloader is already unlocked; NEVER unlock/lock it ourselves.
    rc, out = run([fb, '-s', serial, 'getvar', 'unlocked'], 20)
    if not re.search(r'unlocked\s*:\s*yes', out, re.I):
        raise SystemExit(f'Bootloader does not report unlocked=yes (got: {out.strip()!r}). Aborting - never touching unlock state.')

    _, slot = run([fb, '-s', serial, 'getvar', 'current-slot'], 20)
    _, prod = run([fb, '-s', serial, 'getvar', 'product'], 20)

    print('\n====================== BOOT_A ONLY FLASH ======================')
    print(f'  Device serial : {serial}')
    print(f'  Product var   : {prod.strip()[:120]}')
    print(f'  Current slot  : {slot.strip()[:120]} (we still write boot_a explicitly, never active "boot")')
    print(f'  Image file    : {img}')
    print(f'  Image sha256  : {sha}')
    print(f'  Image bytes   : {len(data)} (limit {LIMIT})')
    print('  Target write  : fastboot flash boot_a <image>   <-- THE ONLY WRITE COMMAND THAT WILL RUN')
    print('  NEVER touched : boot_b, misc, xbl, abl, tz, dtbo, vbmeta, persist, super, eFuses, factory reset')
    print('==============================================================\n')

    if not args.yes:
        if not sys.stdin.isatty():
            raise SystemExit('Interactive confirmation required (stdin not a TTY and --yes not given). Nothing flashed.')
        typed = input('Type exactly  FLASH BOOT_A  to write boot_a now: ').strip()
        if typed != 'FLASH BOOT_A':
            raise SystemExit('Confirmation text did not match. Nothing flashed.')

    rc, out = run([fb, '-s', serial, 'flash', 'boot_a', str(img)], 180)
    if rc != 0 or 'Finished' not in out:
        raise SystemExit(f'fastboot flash boot_a reported an error (rc={rc}). Do NOT erase or flash other partitions; '
                         'inspect the message above and retry flash boot_a if connection simply dropped.')

    print('\nboot_a flash completed successfully. Nothing else on the headset was written.')
    print('To boot it now, reboot yourself when ready:')
    print(f'  fastboot -s {serial} reboot')
    print('To roll back later to your previous SteamOS boot_a image (base db5f9c09...):')
    prev = BASE.parent / 'final_5cbc_20261225_141941/boot_steamos.img'
    print(f'  fastboot -s {serial} flash boot_a "{prev}"')


if __name__ == '__main__':
    main()
