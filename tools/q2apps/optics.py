from pathlib import Path
import hashlib, subprocess as sp,os
if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split() or not Path('/proc/device-tree/model').read_bytes().startswith(b'Hollywood'):raise SystemExit()
p=Path('/usr/bin/q2vrtest')
s=p.read_text()
orig='/usr/share/q2vr/driver_q2hmd.so'
new='/opt/q2apps/driver_q2hmd.so'
def digest(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
if digest(orig)!='d194aba364b2f2d4c95d1b77a75645e23a4be07c806a532b11949fc4d62b73c8':raise SystemExit()
assert digest(new)=='e25cd2da1d50c3d536fb1bc222d8171084232f4ae946ec3555e65417d5b3c10c'
if 'Q2VR_FOV=' in s:raise SystemExit()
assert s.count('cp '+orig+' ')==1 and s.count('export Q2VR_EYESWAP=')==1
s=s.replace('cp '+orig+' ','''Q2DRIVER=/usr/share/q2vr/driver_q2hmd.so
if [ ! -e /var/lib/q2/legacy-optics ] && [ -r /opt/q2apps/driver_q2hmd.so ]; then
  Q2DRIVER=/opt/q2apps/driver_q2hmd.so
fi
cp "$Q2DRIVER" ''').replace('export Q2VR_EYESWAP=', '''export Q2VR_FOV=$(cat /var/lib/q2/fov 2>/dev/null | tr -cd 0-9 | grep . || echo 100)
export Q2VR_EYESWAP=''')
tmp=p.with_suffix('.opticsnew')
tmp.write_text(s)
tmp.chmod(0o755)
sp.run(['/bin/sh','-n',str(tmp)],check=True)
os.replace(tmp,p)
