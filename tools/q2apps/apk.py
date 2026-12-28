#!/usr/bin/python3
"""Run a local ARM64 APK in an explicitly selected Quest 2 Lepton development session."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import uuid
import zipfile


def podman(*args):
    return subprocess.run(['podman', *args], text=True, stdout=subprocess.PIPE,
                          timeout=180, check=True).stdout.strip()


def sessions():
    return [name for name in podman('ps', '--format', '{{.Names}}').splitlines()
            if re.fullmatch(r'lepton-[a-zA-Z0-9_.-]+', name)]


def inspect_apk(path):
    with zipfile.ZipFile(path) as apk:
        names = set(apk.namelist())
        if 'AndroidManifest.xml' not in names:
            raise ValueError('Missing Android manifest')
        libs = [n for n in names if n.startswith('lib/') and n.endswith('.so')]
        if libs and not any(n.startswith('lib/arm64-v8a/') for n in libs):
            raise ValueError('No ARM64 native libraries')
        if 'lib/arm64-v8a/libOculusXRPlugin.so' in names:
            print('Oculus XR plugin present. SteamVR compatibility needs a launch test.')


def launch(name, path, component):
    if not re.fullmatch(r'[A-Za-z][\w.]+/[\w.$]+', component, re.ASCII):
        raise ValueError('Expected package/activity')
    if name not in sessions():
        raise ValueError('Select a running Lepton development session with --container')
    def android(*args):
        return podman('exec', name, '/system/bin/' + args[0], *args[1:])
    if android('getprop', 'sys.boot_completed') != '1':
        raise RuntimeError('Android is still starting')
    dest = '/data/local/tmp/q2-' + uuid.uuid4().hex + '.apk'
    try:
        podman('cp', str(path.resolve()), name + ':' + dest)
        android('chmod', '644', dest)
        result = android('pm', 'install', '-r', dest)
        if 'Success' not in result.splitlines():
            raise RuntimeError('Install failed: ' + result)
    finally:
        android('rm', '-f', dest)
    result = android('am', 'start', '-W', '-n', component)
    if 'Status: ok' not in result.splitlines():
        raise RuntimeError('Activity launch failed: ' + result)
    print(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('apk', type=Path, nargs='?')
    parser.add_argument('--container')
    parser.add_argument('--component')
    args = parser.parse_args()
    if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split() or os.getuid() == 0:
        parser.error('Run as the Steam user on Quest 2')
    if args.apk:
        inspect_apk(args.apk)
    if args.container or args.component:
        if not (args.apk and args.container and args.component):
            parser.error('Supply APK, --container and --component together')
        launch(args.container, args.apk, args.component)
    else:
        print('\n'.join(sessions()) or 'No running Lepton session. Start Lepton Development in Steam.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        raise SystemExit(str(error))
