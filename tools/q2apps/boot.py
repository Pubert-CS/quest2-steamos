#!/usr/bin/python3
# The initramfs regenerates both scripts each boot. Modify only known lines.
from pathlib import Path
import os,subprocess,sys
name=sys.argv[1]
assert name in ('q2desktop','q2vrd')
path=Path('/usr/bin')/name
text=path.read_text()
if name=='q2vrd':
    if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split():sys.exit(0)
    if 'Direct KMS never creates' in text:sys.exit(0)
    wait=300 if 'while [ $n -lt 300 ]' in text else 60
    old=f'while [ $n -lt {wait} ] && ! {{ [ -f /dev/shm/q2warp ]'
    ready='[ -S /run/q2kms-vr.sock ] && [ -f /run/q2kms.ready ] && [ -S /tmp/.X11-unix/X0 ] && [ -e /tmp/q2glenv.done ]'
    new=old.replace('! {', '! { '+ready+'; } && ! {')
else:
    old='fails=0\nwhile [ $fails -lt 4 ]; do'
    new="""# Keep the desktop available for recovery without showing xterm during VR startup.
if [ ! -e /var/lib/q2/noautostart ] && [ ! -e /var/lib/q2/kmstest ] && ! grep -qw q2_vrauto=0 /proc/cmdline; then
  for i in $(seq 1 100); do
    if [ "$(q2vr status)" = running ]; then
      while [ "$(q2vr status)" = running ]; do sleep 3; done
      break
    fi
    sleep 1
  done
fi
"""+old
if new in text or text.count(old)!=1:sys.exit(0)
tmp=path.with_suffix('.q2new')
tmp.write_text(text.replace(old,new))
tmp.chmod(path.stat().st_mode & 0o777)
subprocess.run(['/bin/sh','-n',str(tmp)],check=True)
os.replace(tmp,path)
