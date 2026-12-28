#!/usr/bin/python3
import os,pwd
from pathlib import Path
dev=next(p.parent.parent.name for p in Path('/sys/class/input').glob('event*/device/name') if p.read_text().strip()=='gpio-keys')
fd=os.open('/dev/input/'+dev,os.O_RDONLY|os.O_NONBLOCK)
os.set_inheritable(fd,True)
user=pwd.getpwnam('steamos')
os.setgroups([])
os.setgid(user.pw_gid)
os.setuid(user.pw_uid)
os.execv('/usr/bin/python3',['python3','/opt/q2apps/keyboard.py',str(fd)])
