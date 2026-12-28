#!/usr/bin/python3
"""Applies what the Settings page of panel.py asks for (/run/user/1000/q2-set).  Root, started by q2-settings.path; only
these files with only these values can be written."""
import os,subprocess as sp,sys,time
from pathlib import Path
ALLOWED={'vrscale':('1.0','0.85','0.7'),'panelscale':('100','80','65'),'ledlevel':('5','25','100','0')}
def apply(text,folder):
    restart=False
    for line in text.splitlines():
        key,_,value=line.partition(' ')
        if value in ALLOWED.get(key,()):
            tmp=Path(folder,key+'.new');tmp.write_text(value+'\n');tmp.replace(Path(folder,key))
            print(key,'=',value,flush=True)
        elif line=='restart now':restart=True
    return restart
def restart():
    state=lambda:sp.run(['q2vr','status'],capture_output=True,text=True).stdout.strip()
    sp.run(['q2vr','stop'])
    for _ in range(90):   # q2vr start does nothing while it still runs
        time.sleep(1)
        if state()=='stopped':break
    else:raise RuntimeError('SteamVR did not stop')
    time.sleep(2)
    sp.run(['q2vr','start'],check=True)
    for _ in range(120):
        time.sleep(1)
        if state()=='running':
            print('SteamVR restarted',flush=True)
            return
    raise RuntimeError('SteamVR did not reach running state')
def main(request='/run/user/1000/q2-set',folder='/var/lib/q2'):
    fd=os.open(request,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:text=os.read(fd,400).decode('ascii','replace')
    finally:os.close(fd);os.unlink(request)
    if apply(text,folder):restart()
if __name__=='__main__':
    try:main()
    except OSError as e:
        print(e,file=sys.stderr)
        try:os.unlink('/run/user/1000/q2-set')
        except OSError:pass
