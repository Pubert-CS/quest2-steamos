#!/usr/bin/env python3
"""q2pcvr (desk-441): what it does about the cable, which PC it picks, the hook in Valve's script, and that the copies in the init are the same."""
import hashlib, importlib.machinery, importlib.util, os, re, shutil, subprocess, sys, tempfile
sys.stdout.reconfigure(encoding='utf-8'); sys.dont_write_bytecode = True
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); S = os.path.join(R, 'image', 'src', 'pcvr')
rd = lambda p: open(p, encoding='utf-8', newline='').read().replace('\r\n', '\n')
l = importlib.machinery.SourceFileLoader('q2pcvr', os.path.join(S, 'q2pcvr')); m = importlib.util.module_from_spec(importlib.util.spec_from_loader('q2pcvr', l)); l.exec_module(m)

def play(a, steps):
    """steps: (until second, pc, link, stream[, busy, asleep]) -> [(second, action)]"""
    t = getattr(a, 't', 0); out = []
    for end, *st in steps:
        while t < end: out += [(t, d) for d in a.step(t, *st)]; t += 1
    a.t = t; return out
A = m.Auto
assert play(A(), [(5, 0, 0, 0), (8, 1, 0, 0), (12, 1, 1, 0), (60, 1, 1, 1)]) == [(5, 'net'), (8, 'stream')], 'plug in'
a = A(); play(a, [(5, 1, 1, 0), (60, 1, 1, 1)])
assert play(a, [(200, 1, 1, 0)]) == [], 'ended by the user: stays ended'
assert play(a, [(210, 0, 0, 0), (220, 1, 1, 0)]) == [(210, 'stream')], 'until it is plugged in again'
a = A(); play(a, [(5, 1, 1, 0), (60, 1, 1, 1)])
assert play(a, [(63, 0, 0, 1), (100, 1, 1, 1)]) == [], 'a loose plug (3 s) does not end the stream'
assert play(a, [(120, 0, 0, 1)]) == [(104, 'stop')], 'unplugged: once, after 5 s'
assert [t for t, d in play(A(), [(400, 1, 1, 0)])] == [0, 45, 90], 'three tries, not for ever'
assert [d for t, d in play(A(), [(400, 1, 0, 0)])] == ['net'] * 3, 'a PC that does not take the network'
assert play(A(), [(100, 1, 1, 0, 1), (102, 1, 1, 0)]) == [(100, 'stream')], 'waits for a running game'
assert play(A(True), [(5, 1, 0, 0), (300, 1, 1, 0)]) == [(0, 'net')], 'manual: network only'
a = A(); play(a, [(5, 1, 1, 0), (60, 1, 1, 1)])
assert play(a, [(90, 1, 0, 1, 0, 1), (100, 1, 1, 0)]) == [(95, 'stream')], 'after sleep the stream comes back'
a = A(); play(a, [(5, 1, 1, 0), (60, 1, 1, 1), (70, 1, 1, 0)])
assert play(a, [(90, 1, 0, 0, 0, 1), (200, 1, 1, 0)]) == [], 'but only if there was one'
a = A(); n = 0
for t in range(300):
    if 'stream' in a.step(t, 1, 1, 0): n += 1; a.not_ready(t)
assert n == 30 and [t for t, d in play(a, [(1, 1, 1, 0)])] == [] and a.tries == 0, 'Steam not ready: every 10 s, and no try lost'
# desk-445: the question in the headset
def B(): return A(False, True)
a = B(); assert play(a, [(400, 1, 1, 0)]) == [(0, 'ask')] and a.open(), 'asks once, and waits'
a.answer(400, True); assert play(a, [(401, 1, 1, 0), (460, 1, 1, 1)]) == [(400, 'stream')] and not a.open()
assert play(a, [(470, 1, 0, 1, 0, 1), (480, 1, 1, 0)]) == [(475, 'stream')], 'after sleep without asking again'
play(a, [(530, 1, 1, 1)]); assert play(a, [(900, 1, 1, 0)]) == [], 'ended by the user: no question either'
assert play(a, [(910, 0, 0, 0), (920, 1, 1, 0)]) == [(910, 'ask')], 'plugged in again: asks again'
a.answer(920, False); assert play(a, [(1500, 1, 1, 0)]) == [] and not a.open(), 'not now'
a = B(); play(a, [(5, 1, 1, 0)]); assert play(a, [(20, 0, 0, 0)]) == [] and not a.open(), 'unplugged: the question goes away'
a = B(); play(a, [(5, 1, 1, 0)]); a.answer(5, True); assert play(a, [(6, 1, 1, 0), (15, 1, 1, 1), (100, 1, 1, 0)]) == [(5, 'stream'), (50, 'ask')], 'ended at once: asks, never opens it by itself'
a = B(); play(a, [(5, 1, 1, 0)]); a.answer(5, True); assert [d for t, d in play(a, [(300, 1, 1, 0)])] == ['stream'] * 3, 'agreed: the tries as always'
a = B(); play(a, [(5, 1, 1, 0), (30, 1, 1, 1)]); assert not a.open() and a.yes, 'started from Steam instead'
print('ok: cable, retries, sleep, question')

# desk-442: a USB network that stopped sending is connected again, one that works or is not there never
def stuck(seconds, tx, up=lambda t: True): k = m.Stuck(); return [t for t in range(seconds) if k.step(t, up(t), tx(t))]
assert stuck(300, lambda t: str(t)) == [] and stuck(300, lambda t: '5', lambda t: False) == [] and stuck(300, lambda t: None) == []
assert stuck(300, lambda t: str(min(t, 100))) == [108, 148, 188], 'three tries, not for ever'
gone = lambda t: not 109 <= t < 113
assert stuck(300, lambda t: str(min(t, 100) if t < 113 else t), gone) == [108], 'helped'
assert stuck(300, lambda t: str(min(t, 100)), gone) == [108, 148, 188], 'did not help'
assert stuck(400, lambda t: str(min(t, 100) if t < 113 else min(t, 200)), gone) == [108, 208, 248, 288], 'counted anew after it worked'
print('ok: USB network that hangs')

L = 'x Received broadcast message from client %d (%s): %s:27036\n'
assert m.client_id(L % (1, 'OLD', m.PC) + L % (2, 'NEW', m.PC) + L % (3, 'WIFI', '10.0.0.7') + L % (4, 'X', m.PC + '1')) == '2' and m.client_id('') is None
v = '#!/bin/bash\ncd "${SCRIPT_DIR}"\n./vrlink "$@"\n'; h = m.hooked(v)
assert h.split('\n')[2] == m.HOOK and h.replace(m.HOOK + '\n', '') == v and m.hooked(h) is None and m.hooked('something else') is None
arp = 'IP address HW type Flags HW address Mask Device\n10.0.0.1 0x1 0x2 aa:bb:cc:dd:ee:ff * wlan0\n%s 0x1 %s 02:00:00:00:00:01 * %s\n'
assert m.has_pc(arp % (m.PC, '0x2', 'usb0')) and not m.has_pc(arp % (m.PC, '0x0', 'usb0')) and not m.has_pc(arp % (m.PC, '0x2', 'wlan0')) and not m.has_pc('')
print('ok: PC and hook')

init = rd(os.path.join(R, 'image', 'src', 'init', 'init'))
assert m.ON == '/dev/shm/q2pcvr.on' and all("'%s'" % m.ON in x or '"%s"' % m.ON in x for x in (init, rd(os.path.join(R, 'image', 'src', 'hmd', 'driver_q2hmd.cpp')))), 'the sign for "a PC streams"'
for f, tag in (('q2pcvr', 'Q2PCVR_EOF'), ('q2usbnet', 'Q2USBNET_EOF'), ('vrlink-env.sh', 'Q2VRLENV_EOF'), ('vrdevice_path', 'Q2VRDEV_EOF')):
    got = re.search(r"<<'%s'\n(.*?)\n%s\n" % (tag, tag), init, re.S)
    assert got and got[1] + '\n' == rd(os.path.join(S, f)), '%s in the init differs from image/src/pcvr/%s' % (f, f)
print('ok: same text in the init')

# desk-442: our shaders; the init knows them by a name in them, and SteamVR asks for PS_DISTORT
for k in ('se2', 'layered'):
    v = open(os.path.join(S, 'q2pcvr_%s.spv' % k), 'rb').read()
    assert v[:4] == b'\x03\x02\x23\x07' and b'q2rgb' in v and b'PS_DISTORT\0' in v and 'pcshader %s ' % k in init, k
line = re.search(r'vec3 c = vec3\((.*?)\);', rd(os.path.join(S, 'q2pcvr.frag')))[1]
def f(ycc): return [round(x * 255) for x in eval('(%s)' % line, dict(zip(('y', 'cb', 'cr'), ycc)))]      # the shader's own formula
assert f((1, 0, 0)) == [255] * 3 and f((.2126, -.1146, .5)) == [255, 0, 0] and f((.0722, .5, -.0458)) == [0, 0, 255], 'BT.709'
print('ok: shaders')

b = shutil.which('bash')
if b and os.name == 'posix':
    t = 'ip() { [ $R = 0 ] && echo 10.86.200.234 lladdr 02:00:00:00:00:01 REACHABLE || echo 10.86.200.234 FAILED; }; exec() { :; }; mv() { :; }; set -- -e "a b" -c 1.2.3.4 -c 5.6.7.8 -z; . %s >/dev/null; unset LD_PRELOAD; printf "[%%s]" "$@"' % os.path.join(S, 'vrlink-env.sh')
    for r, want in ((0, '[-c][10.86.200.234][-e][a b][-z]'), (1, '[-e][a b][-c][1.2.3.4][-c][5.6.7.8][-z]')):
        got = subprocess.run([b, '-c', 'R=%d; %s' % (r, t)], capture_output=True, text=True).stdout; assert got == want, got
        got = subprocess.run([b, '-c', ('R=%d; %s' % (r, t)).replace('unset LD_PRELOAD;', 'unset LD_PRELOAD; echo "$Q2NET";')], capture_output=True, text=True).stdout.split('\n')[0]
        assert got == ('', 'usb0')[r == 0], 'desk-443: Wi-Fi is hidden from the client only then'
    print('ok: the USB address only when the PC is on the cable')
    for f in ('q2usbnet', 'vrlink-env.sh', 'vrdevice_path'): subprocess.run([b, '-n', os.path.join(S, f)], check=True)
    # desk-443: the desktop's kwin gets no WAYLAND_DISPLAY rather than an empty one, and a real one untouched
    kw = init.split('cat > $D/kwin <<"KW"\n', 1)[1].split('\nKW\n', 1)[0]
    with tempfile.TemporaryDirectory() as t:
        open(t + '/real', 'w').write('#!/bin/sh\necho "${WAYLAND_DISPLAY-unset}"\n'); os.chmod(t + '/real', 0o755)
        kw = kw.replace('/run/q2frameid/kwinreal/kwin_wayland', t + '/real').replace('/var/log/q2', t).replace('/tmp/q2kwin', t + '/n')
        for e, want in (({'WAYLAND_DISPLAY': ''}, 'unset'), ({}, 'unset'), ({'WAYLAND_DISPLAY': 'w-1'}, 'w-1')):
            got = subprocess.run([b, '-c', kw], capture_output=True, text=True, env={'PATH': os.environ['PATH'], **e}).stdout.strip(); assert got == want, (e, got)
    print('ok: desktop')
    # desk-442: SteamVR's shaders are replaced only if they are the ones we know, and come back
    fn = init.split('pcshader() {', 1)[1].split('\n}\n', 1)[0]
    with tempfile.TemporaryDirectory() as t:
        d, q = t + '/d/', t + '/q/'; os.makedirs(d); os.makedirs(q); own, ours = d + 'distort_ps_achromatic_x.spv', q + 'q2pcvr_x.spv'
        def sw(on, text=None):
            if text is not None: open(own, 'w').write(text)
            subprocess.run([b, '-c', 'L() { :; }; PCSH=%s; pcshader() {%s\n}\npcshader x %s' % (on, fn.replace('/opt/steamvr/resources/shaders/vulkan/', d).replace('/usr/share/q2pcvr/', q),
                            hashlib.sha256(b'valve').hexdigest()[:16])], check=False)
            return rd(own), sorted(os.listdir(d))[1:]
        open(ours, 'w').write('q2rgb 1'); K = ['distort_ps_achromatic_x.spv.q2orig']
        assert sw('', 'valve') == ('valve', []) and sw(1) == ('q2rgb 1', K) and sw(1) == ('q2rgb 1', K) and rd(own + '.q2orig') == 'valve'
        open(ours, 'w').write('q2rgb 2'); assert sw(1) == ('q2rgb 2', K) and sw('') == ('valve', []), 'a new one of ours; switched off'
        sw(1); assert sw(1, 'newer valve') == ('newer valve', []), 'SteamVR was updated: theirs stays'
    print('ok: shader swap')
else: print('skipped: vrlink-env.sh (needs Linux)')
