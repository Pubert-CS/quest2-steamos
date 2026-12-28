#!/usr/bin/python3
"""Power button for the older image: tap = sleep / wake, held 2 s = power menu, held 8 s = forced off.

That image hands the button to Valve's daemon, which tells Steam, and nothing happens. This runs the current q2buttons and
q2sleep (image/src/prof, copied to /opt/q2apps) instead. Newer images bring both themselves: then theirs is used,
and only the volume buttons outside VR stay with keyboard.py.
"""
import os,subprocess,sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec,spec_from_loader
HERE=os.path.dirname(os.path.abspath(__file__))
SLEEP=HERE+'/q2sleep'
def load(path=HERE+'/q2buttons',old=True):
    loader=SourceFileLoader('q2buttons',path)
    b=module_from_spec(spec_from_loader('q2buttons',loader));loader.exec_module(b)
    if old:b.NOSLEEP='/nonexistent'      # forbids the kernel's own suspend, which stays forbidden: q2sleep is a standby
    def go_to_sleep():
        # Not `systemctl suspend`: this image has no q2sleep behind it.
        r=subprocess.run(['systemd-run','--no-block','--collect','--unit=q2-standby','-p','ExecStopPost=%s recover'%SLEEP,SLEEP,'standby'],
                         capture_output=True,text=True,timeout=30)
        b.log('-> standby: rc %d %s'%(r.returncode,r.stderr.strip()[:160]))
    if old:b.go_to_sleep=go_to_sleep
    menu=b.steamvr_menu
    # Without VR both volume buttons open the desktop keyboard (keyboard.py), not SteamVR.
    b.steamvr_menu=lambda:menu() if b.vr_up() else None
    return b
def main():
    image='/usr/bin/q2buttons'
    old='androidboot.hardware=hollywood' in open('/proc/cmdline').read().split() and not os.path.exists('/usr/bin/q2sleep')
    if not old or os.access(SLEEP,os.X_OK):
        try:b=load() if old else load(image,False)
        except Exception as e:print('q2buttons:',e,flush=True)
        else:return b.main()
    os.execv(image,[image])
if __name__=='__main__':main()
