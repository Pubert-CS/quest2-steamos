#!/usr/bin/python3
"""Use the display layer and pose reader that belong with the installed headset driver (commit 8b25605).

The older image unpacks its own copies at every boot. Only those exact files are replaced, before SteamVR and
Meta's tracker start. Touch /var/lib/q2/stock-runtime and reboot to go back to the image's own.
"""
import hashlib,os,sys
from pathlib import Path
SRC=Path('/opt/q2apps/runtime')
DST=Path('/usr/share/q2vr')
FILES={ # installed path: (sha256 of the image's own file, sha256 of the matched one)
    'libq2vrdisplay.so':('28e35c227c2fd1bff2d06487ec53639ad4f18b6b8c74727888c770c7a4e045ac',
                         'b72fb974ada68034f9b6bab2a76c06075863e428d5e4049e96ec551f57849024'),
    'island/q2metapose':('7c1f3d5731cb207f8a7c62ce4206c0a77039c6ae0087bf5a829d71e3b3cb1231',
                         'ecf1c0c5e9a398e1fd385743fa1f49dd41e9dae60101ecd13bdead6a14e2f84c'),
}
def install(src=SRC,dst=DST,files=FILES):
    done=[]
    for name,(old,new) in files.items():
        target=dst/name
        try:
            if hashlib.sha256(target.read_bytes()).hexdigest()!=old:continue
            data=(src/Path(name).name).read_bytes()
        except OSError:continue
        if hashlib.sha256(data).hexdigest()!=new:continue
        tmp=target.with_name(target.name+'.new')
        tmp.write_bytes(data);tmp.chmod(0o755)
        os.replace(tmp,target)       # the running program keeps the file it has open
        done.append(name)
    return done
def main():
    if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split():return
    if Path('/var/lib/q2/stock-runtime').exists():return
    print('Quest runtime:',', '.join(install()) or 'nothing to replace',flush=True)
if __name__=='__main__':main()
