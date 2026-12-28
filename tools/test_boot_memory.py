#!/usr/bin/env python3
"""Checks the memory and boot-time changes of desk-440 on a PC, with the real text out of src/init/init:
  q2kmsd      only the scanout buffers of whoever has the panel stay, never frees one that may still be shown, log is bounded
  q2gpuwarp   lets go of every imported desktop buffer when SteamVR takes the panel
  init        unpacks the module archives once per image, and again when anything is missing or different (needs sh)
Nothing is deleted: rm, tar and sync are only written down."""
import contextlib, ctypes, io, os, shutil, struct, subprocess, sys, tempfile, types
from pathlib import Path
INIT = (Path(__file__).resolve().parent.parent / 'image/src/init/init').read_text(encoding='utf-8')
heredoc = lambda tag: INIT.split("<<'%s'\n" % tag, 1)[1].split('\n%s\n' % tag, 1)[0] + '\n'


def cut(s, a, b):
    assert s.count(a) == 1, (s.count(a), a)
    i = s.index(a); return s[i:s.index(b, i)]


def kmsd():
    src = heredoc('Q2KMS_EOF')
    body = (cut(src, '    def mkfb(w, h):', '    scale_pair = None\n') + '    scale_pair = (4, 5)\n'
            + cut(src, '    vbufs = {}', "    vsp = '/run") + cut(src, "    vcl = None; vbuf = b''; pending", '    blanked = False   # q2sleep'))
    live, fbs, fds, shown, fail = set(), {}, set(), set(), {'prime': 0, 'atomic': False}
    ids = iter(range(100, 10**6))

    def ioctl(fd, req, buf):
        nr = req & 0xff; b = bytearray(buf)
        if nr == 0xB2: h = next(ids); live.add(h); struct.pack_into('<IIQ', b, 16, h, 7680, 1 << 24)
        elif nr == 0xB8: f = next(ids); fbs[f] = struct.unpack_from('<I', b, 20)[0]; struct.pack_into('<I', b, 0, f)
        elif nr == 0x2D:
            if fail['prime'] == 1: fail['prime'] = 0; raise OSError(12, 'no memory')
            fail['prime'] -= fail['prime'] > 0
            f = next(ids); fds.add(f); struct.pack_into('<i', b, 8, f)
        elif nr == 0xAF:
            f, = struct.unpack('<I', b); assert f not in shown, 'freed a buffer that is on the panel'; del fbs[f]
        elif nr == 0xB4: live.remove(struct.unpack('<I', b)[0])
        else: raise AssertionError(hex(nr))
        return bytes(b)

    def atomic(fd, req, flags):
        if flags & 0x100: return
        if fail['atomic'] and flags == 0: raise OSError(16, 'busy')
        shown.clear(); shown.update(v for props in req.values() for p, v in props if p == 'FB_ID' and v)

    class Client:
        def __init__(s, line): s.line, s.sent = line, b''
        def recv(s, n): c, s.line = s.line[:n], s.line[n:]; return c
        def sendall(s, b): s.sent += b
        def settimeout(s, t): pass
        def close(s): pass
    props = {k: (k,) for k in ('FB_ID', 'CRTC_ID', 'SRC_X', 'SRC_Y', 'SRC_W', 'SRC_H', 'CRTC_X', 'CRTC_Y', 'CRTC_W', 'CRTC_H')}
    fbs[99] = 0   # the desktop's own full-size buffer, there from the start
    ns = dict(struct=struct, time=__import__('time'), fd=0, fmt=0, crtc=1, W=1920, H=3664, VRN=4, fb=99, desk_blit=lambda stop: None, split=(2, 3), P=lambda *a: None, save=lambda *a: None,
              pls={i: {'props': props} for i in range(2, 6)}, ioctl=ioctl, atomic=atomic, IOWR=lambda nr, sz: nr,
              os=types.SimpleNamespace(close=fds.remove, read=lambda *a: b''), select=types.SimpleNamespace(select=lambda *a: ([], [], [])),
              socket=types.SimpleNamespace(timeout=TimeoutError, send_fds=lambda c, m, f: c.sendall(m[0])))
    exec(compile('def make():\n    blanked = False\n' + body + '    return vr_connect, vr_end, flip, (lambda: vbufs), (lambda: vr)\n', 'q2kms', 'exec'), ns)
    connect, end, flip, vbufs, vr = ns['make']()

    def join(line, n):
        c = Client(line); connect(c); assert c.sent.startswith(b'VRBUF'), c.sent
        assert flip(0) and shown == {vr()['fbs'][0]}
        assert len(live) == len(fds) == len(fbs) - 1 == n, (len(live), len(fds), len(fbs), n)
    for _ in range(5):                                     # desktop, VR, another VR size, desktop again ...
        join(b'SIZE 1920 3664 DESKTOP\n', 4); join(b'SIZE 1440 2748\n', 4); join(b'SIZE 1600 3052\n', 4); end('test')
    assert shown == {99}
    fail['prime'] = 3; c = Client(b'SIZE 1200 2000\n'); connect(c)   # out of memory at the third buffer
    assert c.sent == b'NOVR\n' and len(live) == len(fds) == 4 and list(vbufs()) == [(1600, 3052)]
    join(b'SIZE 1600 3052\n', 4)
    fail['atomic'] = True; old = set(shown); end('test')   # the way back to the desktop buffer fails: panel still shows VR's
    assert shown == old
    c = Client(b'SIZE 1440 2748\n'); connect(c); assert len(live) == 8 and old <= set(fbs)
    assert flip(0); fail['atomic'] = False; end('test'); join(b'SIZE 1920 3664 DESKTOP\n', 4)   # and all freed later
    assert ns['make'] and not shown - set(fbs)

    log = dict(sys=types.SimpleNamespace(argv=['q2kms']))
    exec(cut(src, 'OUT = []', 'LOGF = '), log)
    with contextlib.redirect_stdout(io.StringIO()):
        for i in range(50000): log['P'](i)
    assert len(log['OUT']) <= 4000 and log['OUT'][0] == 0 and log['OUT'][-1] == 49999
    print('ok: q2kmsd keeps one set of display buffers, and never frees one that is shown')


def gpuwarp():
    live, ids, bad = set(), iter(range(1, 10**6)), []

    def gen(kind):
        def f(n, p): p._obj.value = next(ids); live.add((kind, p._obj.value))
        return f
    drop = lambda kind: lambda n, p: live.remove((kind, p._obj.value))

    def ecimg(*a): v = next(ids); live.add(('img', v)); return v
    ns = dict(C=ctypes, struct=struct, PW=1920, PH=3664, TEX2D=0xDE1, FB=0x8D40, KFB=[], KN=0, KST=[], edpy=0, ecimg=ecimg, edimg=lambda d, i: live.remove(('img', i)),
              tgt=lambda *a: None, os=types.SimpleNamespace(close=lambda f: live.remove(('fd', f))), glGetError=lambda: 0, glFinish=lambda: None,
              glGenTextures=gen('tex'), glGenFramebuffers=gen('fbo'), glDeleteTextures=drop('tex'), glDeleteFramebuffers=drop('fbo'),
              glCheckFramebufferStatus=lambda t: bad.pop() if bad else 0x8CD5,
              **{n: (lambda *a: None) for n in ('glBindTexture', 'glTexParameteri', 'glBindFramebuffer', 'glFramebufferTexture2D')})
    exec(cut(heredoc('Q2GW_EOF'), 'KIMG = []', 'def kms_giveup'), ns)
    for _ in range(3):
        live.update(('fd', f) for f in range(4)); ns['kms_import'](range(4), 7680)
        assert ns['KN'] == len(ns['KFB']) == 4 and len(live) == 12, live      # 4 x texture, framebuffer, image; no fds
        ns['kms_drop'](); assert not live and not ns['KFB'], live
    live.update(('fd', f) for f in range(4)); bad.append(0)
    try: ns['kms_import'](range(4), 7680); raise SystemExit('a broken framebuffer was accepted')
    except RuntimeError: assert not any(k == 'fd' for k, _ in live)           # the caller restarts the program
    print('ok: q2gpuwarp lets go of the desktop buffers')


def unpack():
    part = cut(INIT, '  UNP=$NR/var/lib/q2/unpacked', "  # Wi-Fi: let Steam (user steamos").replace('/usr/share/', '$SHARE/')
    with tempfile.TemporaryDirectory() as td:
        t = Path(td); share, root = t / 'share', t / 'root'; share.mkdir(); root.mkdir()
        kv = subprocess.run(['uname', '-r'], capture_output=True, text=True).stdout.strip()
        (share / 'q2modules.tar.gz').write_bytes(b'modules 1'); (share / 'q2audio.tar.gz').write_bytes(b'audio 1')

        def boot(tar_works=True):
            script = ('NR=%s SHARE=%s\nlog() { :; }\nsync() { echo sync; }\nrm() { echo "rm $*"; }\ntar() { echo "tar $*"; %s; }\n'
                      % (root.as_posix(), share.as_posix(), 'true' if tar_works else 'false') + part)
            r = subprocess.run(['sh', '-c', script], capture_output=True, text=True); assert not r.stderr, r.stderr
            return r.stdout.replace(root.as_posix(), 'ROOT').replace(share.as_posix(), 'SHARE')
        mods, audio = 'tar -xzf SHARE/q2modules.tar.gz', 'tar -xzf SHARE/q2audio.tar.gz'
        out = boot(tar_works=False); assert mods in out and audio in out
        out = boot(); assert mods in out and audio in out, 'a failed unpacking must be repeated'
        (root / 'usr/lib/modules' / kv).mkdir(parents=True)
        assert boot() == '', 'the same image again: nothing to do'
        (share / 'q2audio.tar.gz').write_bytes(b'audio 2')
        out = boot(); assert audio in out and mods not in out and 'extra/dsp' in out; assert boot() == ''
        (share / 'q2modules.tar.gz').write_bytes(b'modules 2')
        out = boot(); assert mods in out and 'rm -f ROOT/var/lib/q2/unpacked/modules ROOT/var/lib/q2/unpacked/audio' in out   # = audio again too
        (root / 'usr/lib/modules' / kv).rename(t / 'gone')         # another SteamOS, without this kernel's modules
        assert mods in boot()
        (share / 'q2audio.tar.gz').unlink(); assert 'extra/dsp' in boot(), 'an image without audio modules removes the old ones'
    print('ok: module archives are unpacked once per image')


kmsd(); gpuwarp()
if shutil.which('sh') and os.name != 'nt': unpack()
else: print('skipped: module archives (needs Linux)')
