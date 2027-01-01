#!/usr/bin/env python3
"""Starts SteamOS on a Quest 3S from RAM and serves its disk until the headset restarts. Nothing is flashed.

    q3s_start.py <serial> <boot image> <rootfs.img>

Needs adb and fastboot in PATH and an unlocked headset, in Quest OS or in its boot menu. Some USB ports lose single fastboot
commands, so everything is asked over one connection, and a failed try restarts the boot menu and begins again.
"""
import os
import subprocess
import sys
import time

WANT = {'product': 'panther', 'unlocked': 'yes', 'current-slot': 'b', 'slot-unbootable:b': 'no'}


def run(*command, seconds=30):
    try:
        r = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=seconds)
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return 1, 'no answer'


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    serial, image, disk = sys.argv[1:]
    fastboot = 'fastboot', '-s', serial
    if f'{serial}\tdevice' in run('adb', 'devices')[1]:
        run('adb', '-s', serial, 'reboot', 'bootloader')
        time.sleep(15)
    for n in range(1, 6):
        if serial in run('fastboot', 'devices')[1]:
            ask = [x for name in WANT for x in ('getvar', name)]
            said = dict(line.split(': ', 1) for line in run(*fastboot, *ask)[1].splitlines() if ': ' in line)
            got = {name: said.get(name, '').strip() for name in WANT}
            if got == WANT:
                bad, out = run(*fastboot, 'boot', image, seconds=60)
                if not bad:
                    print('SteamOS is starting', flush=True)
                    here = os.path.dirname(os.path.abspath(__file__))
                    sys.exit(subprocess.run([sys.executable, '-u', os.path.join(here, 'q3s_serve.py'), disk]).returncode)
                print(f'try {n}: {out.strip().splitlines()[-1]}', flush=True)
            elif any(got[name] not in ('', WANT[name]) and 'FAILED' not in got[name] for name in WANT):
                sys.exit(f'not starting, this headset is not as it should be: {got}')
            else:
                print(f'try {n}: the boot menu did not answer everything', flush=True)
            run(*fastboot, 'reboot', 'bootloader', seconds=15)
        else:
            print(f'try {n}: no headset in its boot menu', flush=True)
        time.sleep(15)
    sys.exit('the headset did not take the image')


if __name__ == '__main__':
    main()
