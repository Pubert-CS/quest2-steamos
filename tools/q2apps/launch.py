#!/usr/bin/python3
import os,sys,subprocess as sp
from pathlib import Path
page=sys.argv[1]
assert page in ('Files','Camera','Hands')
run=Path('/run/user')/str(os.getuid())
if Path('/tmp/q2vr/pid').exists() and sp.run(['systemctl','is-active','--quiet','q2-panel']).returncode==0:
    temp=run/('quest-request-%d'%os.getpid())
    temp.write_text(page)
    temp.replace(run/'quest-panel')
elif page=='Hands':
    os.execl('/usr/bin/kdialog','kdialog','--title','Quest 2 tracking','--msgbox','Meta head and Touch tracking is enabled. The standalone hand tracker receives no camera frames on this Quest 2 firmware. Use left grip + X for Files or left grip + Y for Camera in VR.')
elif page=='Files':
    os.execl('/usr/bin/dolphin','dolphin',str(Path.home()))
else:
    os.execl('/usr/bin/python3','python3','/opt/q2apps/camera.py')
