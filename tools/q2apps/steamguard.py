#!/usr/bin/python3
"""Release a stuck Quest 2 OpenVR wrapper only after its Steam child has exited."""
import os,signal,time
from pathlib import Path
P=Path('/proc')
LOG=Path('/tmp/q2steam.out')
def cmd(p):return (p/'cmdline').read_bytes().split(b'\0')
def parent(p):return P/(p/'stat').read_text().rsplit(')',1)[1].split()[1]
def wrapper(p):
    return ((p/'exe').readlink()==Path('/tmp/q2gamescope-vr')
        and cmd(p)[:3]==[b'/tmp/q2gamescope-vr',b'--backend',b'openvr']
        and cmd(parent(p))[0].split(b'/')[-1]==b'dbus-run-session'
        and b'/tmp/q2steam-run.sh' in cmd(parent(parent(p))))
def has_child(pid):
    # From every process's parent: this kernel has no /proc/PID/task/TID/children, and reading that never let the guard act.
    for p in P.iterdir():
        if not p.name.isdigit():continue
        try:state,ppid=(p/'stat').read_text().rsplit(')',1)[1].split()[:2]
        except OSError:continue
        if ppid==pid and state!='Z':return True
    return False
def candidates():
    sessions=[]
    for p in P.iterdir():
        if not p.name.isdigit():continue
        try:
            if p.stat().st_uid!=os.getuid():continue
            name=(p/'comm').read_text().strip()
            if name=='steam':return []
            if name in ('gamescope-wl','q2gamescope-vr') and wrapper(p):
                sessions.append((p,(p/'stat').read_text().rsplit(')',1)[1].split()[19]))
        except (OSError,IndexError):continue
    return sessions if len(sessions)==1 else []
def abandoned():
    if Path('/tmp/q2steam-stopping').exists() or not Path('/tmp/q2vr/pid').exists():return None
    try:
        with LOG.open('rb') as f:
            f.seek(max(0,os.fstat(f.fileno()).st_size-8192))
            tail=f.read()
            if tail.rfind(b'Primary child shut down!')<=max(tail.rfind(b'Steam Client launched with:'),tail.rfind(b'Starting headless backend')):return None
    except OSError:return None
    found=candidates()
    if not found:return None
    p,start=found[0]
    return None if has_child(p.name) else (p,start)
def main():
    if os.getuid()!=1000 or 'androidboot.hardware=hollywood' not in (P/'cmdline').read_text().split() or not (P/'device-tree/model').read_bytes().startswith(b'Hollywood'):return
    while True:
        time.sleep(15)
        a=abandoned()
        if not a:continue
        time.sleep(12)
        if abandoned()!=a:continue
        print('Steam exited, releasing empty OpenVR wrapper',a,flush=True)
        os.kill(int(a[0].name),signal.SIGTERM)
        time.sleep(5)
        if abandoned()==a:os.kill(int(a[0].name),signal.SIGKILL)
if __name__=='__main__':main()
