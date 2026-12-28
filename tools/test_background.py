#!/usr/bin/env python3
"""desk-445: the programs that run next to SteamVR all the time: which CPUs they give to whom, and that they do nothing when there is nothing to do."""
import os, re, sys, tempfile
sys.stdout.reconfigure(encoding='utf-8'); sys.dont_write_bytecode = True
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rd = lambda p: open(os.path.join(R, p), encoding='utf-8', newline='').read().replace('\r\n', '\n')
init = rd('image/src/init/init'); src = rd('image/src/prof/q2vraffinity')
assert init.split("<<'Q2VRAFF'\n", 1)[1].split('\nQ2VRAFF\n', 1)[0] + '\n' == src, 'src/init/init and src/prof/q2vraffinity differ'
os.sched_setaffinity = getattr(os, 'sched_setaffinity', None); m = {'__name__': 'x'}; exec(src, m)
S = b'/home/steamos/.local/share/Steam/steamrtarm64/'
with tempfile.TemporaryDirectory() as t:
    def proc(pid, cmd, **threads):
        for n, c in {**{'t%d' % pid: 'main'}, **threads}.items():
            d = os.path.join(t, str(pid), 'task', n[1:]); os.makedirs(d, exist_ok=True); open(os.path.join(d, 'comm'), 'w').write(c + '\n')
        open(os.path.join(t, str(pid), 'cmdline'), 'wb').write(cmd)
    proc(1, b'/sbin/init\0'); proc(10, b'/opt/steamvr/bin/linuxarm64/vrcompositor\0', t11='RenderThread')
    proc(20, S + b'steam\0-gamepadui\0'); proc(30, S + b'steamwebhelper.q2real\0--type=renderer\0')
    proc(40, S + b'steamwebhelper.q2real --type=gpu-process --x=1\0', t41='VizCompositorTh', t42='ThreadPoolForeg')      # as Chromium rewrites it
    proc(50, b'python3\0/usr/bin/q2vrdash\0'); proc(60, b'/bin/sh\0-c\0' + S + b'steam\0'); proc(70, b'')
    put = {}; calls = []; x = m['Places'](t.replace(os.sep, '/'), lambda tid, c: (put.__setitem__(tid, list(c)), calls.append(tid)))
    x.step()
    six, big = list(range(6)), [4, 5, 6]
    assert put == {10: [6, 7], 11: [6, 7], 20: six, 30: [2, 3, 4, 5, 6], 40: [2, 3, 4, 5, 6], 41: big, 42: [2, 3, 4, 5, 6], 50: [0, 1, 2, 3]}, put
    calls.clear(); x.step(); assert calls == [], 'nothing new: nothing done'
    proc(10, b'/opt/steamvr/bin/linuxarm64/vrcompositor\0', t12='new'); x.step(); assert calls == [12], 'a new thread'
    calls.clear(); proc(60, S + b'steamwebhelper\0'); y = m['Places'](x.proc, x.put); y.step(); proc(70, b'/x/vrcompositor\0'); calls.clear(); y.step(); assert calls == [70], 'a script that became a program'
    calls.clear(); [x.step() for _ in range(10)]; assert sorted(set(calls)) == sorted(set(put)), 'once a minute everything again'
print('ok: CPUs')

# shared memory: the real program, with a clock and files of its own
clean = init.split("<<'Q2SHM_EOF'\n", 1)[1].split('\nQ2SHM_EOF\n', 1)[0]
class Done(Exception): pass
def run(sizes, used, minutes, change=None):
    """-> (minutes in which it read the memory maps, files left)"""
    files = dict(sizes); looks = []; clock = [0]
    def sleep(n):
        clock[0] += 1
        if change and clock[0] in change: files.update(change[clock[0]])
        if clock[0] >= minutes: raise Done
    ns = {'clock': clock}
    code = clean.replace('import glob, os, time', '').replace("open(LOG, 'a')", "open(os.devnull, 'a')")
    code = re.sub(r'\ndef in_use\(\):.*?return used\n', '\n', code, flags=re.S)
    def in_use(): looks.append(clock[0]); return set(used)
    import types
    P = types.SimpleNamespace(isfile=lambda f: f in files, getsize=lambda f: files[f])
    fake = types.SimpleNamespace(path=P, stat=lambda f: types.SimpleNamespace(st_blocks=files[f] // 512), remove=lambda f: files.pop(f), devnull=os.devnull)
    ns.update(os=fake, glob=types.SimpleNamespace(glob=lambda p: list(files)), time=types.SimpleNamespace(sleep=sleep, strftime=lambda f: ''), in_use=in_use)
    try: exec(code, ns)
    except Done: pass
    return looks, sorted(files)
M = 1 << 20
assert run({'a': 80 * M, 'b': 20 * M}, 'a', 300) == ([], ['a', 'b']), 'little there: never looks'
assert run({'a': 80 * M, 'b': 150 * M}, 'a', 300) == ([0, 1], ['a']), 'a lot: gone after two looks'
assert run({'a': 300 * M}, 'a', 300) == ([0], ['a']), 'a lot, all in use: one look'
assert run({'a': 300 * M}, 'a', 300, {100: {'b': 90 * M}}) == ([0, 100, 101], ['a']), 'and again when it has grown'
print('ok: shared memory')

for unit in ('q2shmclean', 'q2klog', 'q2leptonlog', 'q2vraffinity', 'q2pcvr run'):
    assert re.search(r'ExecStart=.*/usr/bin/%s.*\nCPUAffinity=0-3\n' % unit, init), unit + ': not on the small cores'
assert 'taskset -c 0-7 /usr/bin/q2vrrelay' in init, 'the relay of Android games may use every core'
print('ok: small cores')
