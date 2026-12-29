#!/usr/bin/env python3
"""desk-451: ntsync.ko fits the kernel it was made for, the start-up part survives a module that stops the headset, and the init carries
tools/q2apps/vrmem.py unchanged.  (The driver itself: Linux' own tests passed in a 4.19 kernel on a PC, docs/HISTORY.md, 451.)"""
import os, struct, subprocess, sys, tempfile
sys.dont_write_bytecode = True
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(R, 'tools'))
import check_module as c
rb = lambda p: open(os.path.join(R, p), 'rb').read()
init = rb('image/src/init/init').decode()
assert init.split("<<'Q2VRMEM'\n", 1)[1].split('Q2VRMEM\n', 1)[0] == rb('tools/q2apps/vrmem.py').decode().replace('\r\n', '\n'), 'src/init/init and tools/q2apps/vrmem.py differ'
assert init.index('python3 /usr/bin/q2vrmem') < init.index('starting it by hand'), 'before SteamVR starts'

old, new = (rb('image/prebuilt/ntsync-4.19.325-%s-dirty.ko' % r) for r in ('cip128-st12-g6e428607392d', 'cip132-st16-g5cbc7f696921'))
kernel = c.kernel_of(rb('boot_steamos_usb.img'))       # the firmware 2.10 kernel is checked by its packers, its image isn't in the repository
assert c.check(kernel, old) == 41
at = old.index(b'fget\0', old.index(b'module_layout\0')) - 8
for what, ko in (('another kernel', new), ('another version of fget', old[:at] + struct.pack('<Q', 1) + old[at + 8:])):
    try: c.check(kernel, ko)
    except ValueError as e: print('refused, as it should be:', what, '-', str(e)[:90])
    else: raise SystemExit('accepted: ' + what)
print('ok: the modules fit')

if os.name == 'posix':
    part = init[init.index('( N=/usr/share/q2vr/ntsync.ko;'):]; part = part[:part.index(') &\n') + 4]
    with tempfile.TemporaryDirectory() as t:
        os.makedirs(t + '/q'); open(t + '/ko', 'w').close()
        def go(insmod):
            s = part.replace('/usr/share/q2vr/ntsync.ko', t + '/ko').replace('/var/lib/q2', t + '/q').replace('/dev/ntsync', t + '/dev')
            return subprocess.run(['sh', '-c', 'L() { echo "$*"; }; insmod() { %s; }\n%swait' % (insmod, s)], capture_output=True, text=True, start_new_session=True).stdout.strip()
        assert go('echo no such symbol; false') == 'thread waits: through wineserver (no such symbol)' and os.listdir(t + '/q') == []
        assert go('kill -9 0') == '' and os.listdir(t + '/q') == ['ntsync.loading'], 'the headset stops while loading'
        assert 'left out' in go('touch %s/dev' % t) and not os.path.exists(t + '/dev'), 'then the next start works without it'
        os.remove(t + '/q/ntsync.loading'); open(t + '/q/nontsync', 'w').close(); assert go('touch %s/dev' % t) == '' and not os.path.exists(t + '/dev'), 'switched off'
        os.remove(t + '/q/nontsync'); assert go('touch %s/dev' % t) == 'thread waits: in the kernel (ntsync)' and os.listdir(t + '/q') == []
    print('ok: loading')
