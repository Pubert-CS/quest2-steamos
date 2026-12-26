"""Quest 2 diagnostic RAM boot only. No service launches or persistent writes."""
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess as sp
import sys
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

os.environ['DM_DISABLE_UDEV'] = '1'
here = Path(__file__).resolve().parent
ledger = here / 'probe_clean.json'
root = here / 'root'
parts = ('system', 'system_ext', 'vendor', 'odm', 'product')
tracker = '/odm/bin/trackingservice'
msg = b'Failed to set thread priority for thread type'


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(*args, check=True, **kwargs):
    p = sp.run(args, capture_output=True, text=True, errors='replace', **kwargs)
    if check:
        need(not p.returncode, (args, p.stderr, p.stdout))
    return p


def out(*args):
    return run(*args).stdout.strip()


def dm_nodes():
    return {(s/'dm/name').read_text().strip(): s for s in Path('/sys/class/block').glob('dm-*')}


def remove_dm(name):
    for _ in range(12):
        s = dm_nodes().get(name)
        if not s:
            return
        if not any((s/'holders').iterdir()) and out('dmsetup', 'info', '-c', '--noheadings', '-o', 'open', name) == '0':
            p = run('dmsetup', 'remove', '--noudevsync', name, check=False)
            if not p.returncode:
                print('removed', name)
                return
        time.sleep(.3)
    raise RuntimeError('busy or failed removal ' + name)


def status():
    print('kernel', os.uname().release, 'uptime', Path('/proc/uptime').read_text().strip())
    print(out('dmsetup', 'info', '-c'))
    for line in out('ps', '-eo', 'pid,comm,args').splitlines():
        if re.search(r'\b(vrserver|vrcompositor|steam|q2-?headtrack|q2island|trackingservice|q2metapose|vendor\.oculus\.hardware\.sensors@)', line):
            print(line[:160])
            need(not re.search(r'q2island|trackingservice|q2metapose|vendor\.oculus\.hardware\.sensors@', line), 'island active')
    for path in ['/tmp/q2vr/state', '/var/log/q2/vr-headtrack.txt', '/var/log/q2/vrlogs/vrserver.txt']:
        p = run('tail', '-n', '6', path, check=False)
        print(path, (p.stdout + p.stderr).strip()[-1800:])


def outer():
    need(os.getuid() == 0 and os.uname().release == '4.19.325-cip132-st16-g5cbc7f696921-dirty', 'wrong host')
    need(os.path.samefile('/proc/self/ns/mnt', '/proc/1/ns/mnt'), 'not main mount namespace')
    need(out('findmnt', '-n', '-o', 'FSTYPE', '-T', here) == 'tmpfs', 'RAM workspace required')
    need(not os.path.lexists('/var/lib/q2/nosteamframeid'), 'firmware block missing')
    need(not ledger.exists(), 'use fresh workdir')
    status()
    for name in dm_nodes():
        if re.fullmatch(r'q2(?:ro|ct|t|f|g)_[a-zA-Z0-9_]+', name):
            remove_dm(name)
    print('before probe dmsetup ls:', out('dmsetup', 'ls'))
    need(not dm_nodes(), 'unexpected mappings')
    baseline = out('losetup', '-a')
    print('initial losetup -a:', baseline or '(empty)')
    ledger.write_text('{"loops":[],"dms":[]}')
    try:
        sp.run(['unshare', '-m', '--propagation', 'private', sys.executable, '-Bu', __file__, 'inside'], check=True)
    finally:
        data = json.loads(ledger.read_text())
        issues = []
        for dev, path in reversed(data['loops']):
            try:
                need(re.fullmatch(r'/dev/loop[0-9]+', dev), dev)
                backing = Path('/sys/class/block') / Path(dev).name / 'loop/backing_file'
                for _ in range(12):
                    if not backing.exists():
                        break
                    need(backing.read_text().strip().endswith('/apex/' + Path(path).name), 'unexpected backing ' + dev + ' ' + backing.read_text())
                    if not run('losetup', '-d', dev, check=False).returncode:
                        print('detached', dev)
                        break
                    time.sleep(.3)
                else:
                    issues.append(dev)
            except Exception as e:
                issues.append(str(e))
        for name in reversed(data['dms']):
            try:
                need(name.startswith('q2g_' + str(os.getpid()) + '_'), name)
                remove_dm(name)
            except Exception as e:
                issues.append(str(e))
        print('final dmsetup ls:', out('dmsetup', 'ls'))
        loops = out('losetup', '-a')
        print('final losetup -a:', loops or '(empty)')
        need(not issues and not dm_nodes() and loops == baseline and 'q2' not in loops.lower(), ('cleanup check', issues))


def save(data):
    tmp = ledger.with_suffix('.tmp')
    tmp.write_text(json.dumps(data))
    tmp.replace(ledger)


def mount_ro(dev, target):
    need(out('blockdev', '--getro', dev) == '1', dev)
    target.mkdir(parents=True)
    run('mount', '-t', 'ext4', '-o', 'ro,noload', dev, target)
    need(os.statvfs(target).f_flag & os.ST_RDONLY, target)
    print('ro,noload', dev, target.name)


def bind(src, dst):
    dst.mkdir(parents=True)
    run('mount', '--bind', src, dst)
    need(os.statvfs(dst).f_flag & os.ST_RDONLY, dst)


def setup():
    need(not os.path.samefile('/proc/self/ns/mnt', '/proc/1/ns/mnt'), 'namespace')
    data = json.loads(ledger.read_text())
    # Use only the verified rev-1 LP reader, never its mount or cleanup paths.
    code = Path('/usr/bin/q2islandmount').read_bytes()
    need(hashlib.sha256(code).hexdigest() == '0a61f696cd3ce45195815123988c46066e7caa5f5fc4f67598615f63c03082e2', 'unexpected LP helper')
    reader = dict(struct=struct, L=print)
    exec(code[code.index(b'def parse_lp('):code.index(b'mounted = []')], reader)
    sup = Path('/dev/disk/by-partlabel/super').resolve(strict=True)
    lp = reader['parse_lp'](sup)
    root.mkdir()
    run('mount', '-t', 'tmpfs', '-o', 'size=32m,mode=755', 'tmpfs', root)
    for part in parts:
        key = part + '_a'
        name = f'q2g_{os.getppid()}_{key}'
        table, start = [], 0
        for count, kind, sector, source in lp[key]:
            need(kind == source == 0 and count > 0, key)
            table.append(f'{start} {count} linear {sup} {sector}')
            start += count
        need(table and name not in dm_nodes(), name)
        data['dms'].append(name)
        save(data)
        run('dmsetup', 'create', '--readonly', '--noudevsync', name, input='\n'.join(table)+'\n')
        s = dm_nodes()[name]
        dev = Path('/dev') / s.name
        ident = os.makedev(*map(int, (s/'dev').read_text().split(':')))
        if not dev.exists():
            try:
                os.mknod(dev, stat.S_IFBLK | 0o600, ident)
            except FileExistsError:
                pass
        need(dev.is_block_device() and dev.stat().st_rdev == ident, dev)
        src = here/'parts'/key
        mount_ro(dev, src)
        bind(src/'system' if part == 'system' else src, root/part)
    need(re.search(r'^ro.vndk.version=34$', (root/'vendor/build.prop').read_text(), re.M), 'VNDK')
    for suffix in ['runtime', 'art', 'i18n', 'tzdata', 'vndk.current']:
        name = 'com.android.' + suffix
        path = root/('vendor/apex/'+name+'.on_vendor.apex' if suffix == 'vndk.current' else 'system/apex/'+name+'.apex')
        with zipfile.ZipFile(path) as z, path.open('rb') as f:
            info = z.getinfo('apex_payload.img')
            f.seek(info.header_offset)
            hdr = f.read(30)
            offset = f.tell() + sum(struct.unpack_from('<HH', hdr, 26))
        need(not info.compress_type and offset % 4096 == 0 and info.file_size > 0, name)
        dev = out('losetup', '-r', '-f', '--show', '-o', str(offset), '--sizelimit', str(info.file_size), path)
        data['loops'].append([dev, str(path)])
        save(data)
        mount_ro(dev, root/'apex'/name)
    bind(root/'apex/com.android.vndk.current', root/'apex/com.android.vndk.v34')
    for d in ['dev','proc','sys','data','tmp','linkerconfig','q2']:
        (root/d).mkdir()
    for d in ['linkerconfig','q2']:
        run('mount','-t','tmpfs','tmpfs',root/d)
    # Hide whole firmware directories. No DSP, services, init, or updater paths.
    for d in ['odm/firmware','vendor/firmware','system/etc/firmware','vendor/firmware_mnt']:
        if (root/d).is_dir() and not (root/d).is_symlink():
            run('mount','-t','tmpfs','-o','ro,mode=000','tmpfs',root/d)
    run('mount','--rbind','/dev',root/'dev')
    run('mount','-t','proc','-o','ro,nosuid,nodev,noexec','proc',root/'proc')
    run('mount','--bind','/sys',root/'sys')
    swd = root/'sys/devices/virtual/misc/syncboss0/swd'
    need((swd/'update_firmware').is_file(), 'unknown SWD layout')
    for f in swd.iterdir():
        if f.is_file():
            run('mount','--bind','/dev/null',f)
            need(f.is_char_device() and f.stat().st_rdev == os.makedev(1,3), f)
            print('covered', f.name)
    for name, digest in [('q2islandhost','d772d53baeba0eed5b30b63a064f3baeb05a982c6493c505e5c91f553dd306ed'),
                         ('libq2island.so','7541c54224243dffd4937640eea968ec30741a09b9e568915d4a1640669e12fa')]:
        f = root/'q2'/name
        shutil.copy('/usr/share/q2vr/island/'+name, f)
        need(hashlib.sha256(f.read_bytes()).hexdigest() == digest, name)
    need(b'syncboss_input_update_firmware' in (root/'q2/libq2island.so').read_bytes(), 'stub')


def link_checks():
    linker = '/system/bin/linker64'
    need((root/'apex/com.android.runtime/bin/linker64').is_file(), 'runtime linker missing')
    print(run('/usr/bin/chroot',root,linker,'--help',env={}).stdout[:160])
    bionic = '/apex/com.android.runtime/lib64/bionic'
    p = run('/usr/bin/chroot',root,'/apex/com.android.runtime/bin/linkerconfig',
            env={'LD_LIBRARY_PATH':'/system/lib64:'+bionic}, check=False)
    print('linkerconfig rc',p.returncode, (p.stdout+p.stderr)[:500], os.listdir(root/'linkerconfig'))
    apx = ''.join(':/'+str(d.relative_to(root)) for d in sorted(root.glob('apex/*/lib64')) if d.is_dir())
    vendor = '/odm/lib64:/vendor/lib64:/apex/com.android.vndk.v34/lib64:/odm/lib64/hw:/vendor/lib64/hw'
    system = '/system/lib64:/system_ext/lib64:'+bionic+apx
    paths = {'S':system, 'V':vendor+':'+bionic+':/system/lib64'+apx, 'C':system+':'+vendor}
    print('paths', paths)
    iad = '/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-iad'
    for f in [iad,'/system/bin/cameramuxmodeservice']:
        print(f, 'executable', os.access(str(root)+f, os.X_OK))
    checks = [(tracker,'SVC'), ('/system_ext/bin/mrsystemservice','SC'),
              ('/system_ext/bin/trackingfidelityservice','S'),
              ('/system_ext/bin/hw/vendor.oculus.hardware.telemetry@1.0-service','S'),
              ('/system_ext/bin/telemetry','S'), ('/system/bin/servicemanager','S'),
              ('/system/bin/hwservicemanager','S'), ('/system/bin/dumpsys','S'),
              ('/q2/q2islandhost','S'), ('/q2/libq2island.so','S'),
              ('/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service','V')]
    if os.access(str(root)+iad, os.X_OK):
        checks.append((iad,'V'))
    libs = set()


    for part in parts:
        for path,dirs,files in os.walk(root/part):
            for file in files:
                if not re.search(r'ripc|runtimeipc',file,re.I): continue
                f=Path(path)/file
                if f.is_symlink() or not f.is_file(): continue
                print('IPC',str(f.relative_to(root)),f.stat().st_size)
                if file.endswith('.so') and 'lib64' in path:
                    t=out('readelf','-Ws',f)
                    print([l.split()[-1] for l in t.splitlines() if re.search('ipc_Initialize|[gG]et[A-Za-z]*[iI][pP][cC]|ipc_GetInterface',l) and len(l)<180][:12])
                if file.endswith('.rc'): print(f.read_text()[:450])
    for name in ['odm/bin/trackingservice','odm/lib64/libtrackingengines.so','system_ext/lib64/libripcclient.oculus.so','system_ext/bin/mrsystemservice']:
        f=root/name
        if not f.is_file(): continue
        b=f.read_bytes()
        print(name,sorted(set(t for t in re.findall(rb'[\x20-\x7e]{6,}',b) if re.search(rb'(?i)libripc|runtimeipc.*(socket|version|\.so)|/dev/socket/|ipc_getinterface|ipc_initialize|rpcbroker',t) and len(t)<115))[:30])
    print((root/'odm/etc/vintf/manifest/hal_tracking_manifest.xml').read_text()[:900])
if __name__=='__main__':
    if sys.argv[1:]==['inside']:
        setup()
        link_checks()
    else: outer()
