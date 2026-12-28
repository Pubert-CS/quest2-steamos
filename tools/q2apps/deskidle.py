#!/usr/bin/python3
"""Pause the CPU desktop blitter while SteamVR has the panel (older image; newer ones do this in q2kmsd)."""
import os,signal,sys,time
from pathlib import Path
SOCK='/run/q2kms-vr.sock'
def vr_has_panel(unix='/proc/net/unix'):
    # State 03 = an accepted connection. The layer keeps one open for as long as it owns the panel.
    with open(unix) as f:
        return any(c[5]=='03' and c[-1]==SOCK for c in map(str.split,f) if len(c)==8)
def blitters(proc=Path('/proc')):
    for p in proc.iterdir():
        if not p.name.isdigit():continue
        try:
            a=(p/'cmdline').read_bytes().split(b'\0')
            if os.path.basename(a[0])==b'q2blit' and b'-K' in a and b'-G' not in a:
                yield int(p.name),(p/'stat').read_text().rsplit(')',1)[1].split()[0]
        except OSError:continue
def apply(stop,found,kill=os.kill):
    for pid,state in found:
        if stop!=(state=='T'):
            try:kill(pid,signal.SIGSTOP if stop else signal.SIGCONT)
            except ProcessLookupError:continue
            print('Desktop blitter',pid,'paused' if stop else 'resumed',flush=True)
def main():
    if len(sys.argv)>1 and sys.argv[1]=='resume':return apply(False,blitters())
    if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split():return
    was=False
    while True:
        now=vr_has_panel()
        # Look at the processes on a change, and while VR runs in case a new blitter was started.
        if now or was:apply(now,blitters())
        was=now
        time.sleep(1)
if __name__=='__main__':main()
