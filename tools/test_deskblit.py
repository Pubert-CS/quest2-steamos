#!/usr/bin/env python3
"""The desktop blitter rests while SteamVR has the panel: q2kms in the init, and the older image's helper."""
import importlib.util, os, pathlib, signal, tempfile
for n, v in (('SIGSTOP', 19), ('SIGCONT', 18)):
    if not hasattr(signal, n): setattr(signal, n, v)      # Windows
root = pathlib.Path(__file__).resolve().parent.parent
s = (root / 'image/src/init/init').read_text(encoding='utf-8')
q = s.split("cat > $NR/usr/bin/q2kms <<'Q2KMS_EOF'\n", 1)[1].split('\nQ2KMS_EOF\n', 1)[0]
compile(q, 'q2kms', 'exec')
ns = {'os': os}; exec(q[q.index('def desk_blit('):q.index('\ndef main():')], ns)
spec = importlib.util.spec_from_file_location('deskidle', root / 'tools/q2apps/deskidle.py')
di = importlib.util.module_from_spec(spec); spec.loader.exec_module(di)
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    for pid, cmd, st in ((10, ['/usr/bin/q2blit', '-m', '1', '-K', '/run/q2kms.sock', 'x'], 'S'),
                         (11, ['/usr/bin/q2blit', '-G', '/dev/shm/q2warp', '-K', '/run/q2kms.sock'], 'S'),
                         (12, ['/usr/bin/grep', 'q2blit', '-K'], 'S'), (13, ['/usr/bin/q2blit', '-1', 'x'], 'S')):
        d = t / str(pid); d.mkdir()
        (d / 'cmdline').write_bytes('\0'.join(cmd).encode() + b'\0'); (d / 'stat').write_text('%d (a b) %s 1' % (pid, st))
    (t / 'self').mkdir(); (t / '14').mkdir()                 # not a pid; gone meanwhile
    got = []; k = lambda p, sg: got.append((p, int(sg)))
    assert ns['desk_blit'](True, str(t), k) == 1 and ns['desk_blit'](False, str(t), k) == 1
    assert got == [(10, 19), (10, 18)], got
    got.clear(); di.apply(True, di.blitters(t), k); di.apply(False, di.blitters(t), k)
    assert got == [(10, 19)], got                            # running already: no second signal
    (t / '10/stat').write_text('10 (a b) T 1'); got.clear()
    di.apply(True, di.blitters(t), k); di.apply(False, di.blitters(t), k)
    assert got == [(10, 18)], got
    u = t / 'unix'; h = 'Num RefCount Protocol Flags Type St Inode Path\n'
    row = '0: 00000002 00000000 %s 0001 %s 123 %s\n'
    u.write_text(h + row % ('00010000', '01', di.SOCK) + row % ('00000000', '03', '/run/other')); assert not di.vr_has_panel(u)
    u.write_text(h + row % ('00000000', '03', di.SOCK)); assert di.vr_has_panel(u)
assert q.count('desk_blit(True)') == 2 and q.count('desk_blit(False)') == 2   # VR ended; q2kmsd started again
print('deskblit: ok')
