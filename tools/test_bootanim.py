#!/usr/bin/env python3
"""bootanim.py without a headset: the frame file, the frame shown at a time, and when the logo comes and goes."""
import struct,sys,tempfile,zlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'q2apps'))
import bootanim as b
def file(p,n,loop,cut=0):
    z=[zlib.compress(bytes([i]*16)) for i in range(n)];d=b'Q2A1'+struct.pack('<5I',2,2,10,n,loop)+struct.pack('<%dI'%n,*map(len,z))+b''.join(z)
    Path(p).write_bytes(d[:len(d)-cut]);return p
with tempfile.TemporaryDirectory() as t:
    m=b.Movie(file(t+'/bootanim-quest.q2a',4,0));assert [m.index(x/10+.01) for x in range(9)]==[0,1,2,3,0,1,2,3,0] and m.frame(2)==b'\2'*16
    m=b.Movie(file(t+'/bootanim-steam.q2a',4,3));assert m.index(.31)==3 and m.index(2.9)==3 and m.index(3.41)==0
    try:b.Movie(file(t+'/x',4,0,3));raise SystemExit('cut off file accepted')
    except ValueError:pass
    Path(t,'uistyle').write_text('steam\n');assert b.movie(t).loop==3
    Path(t,'uistyle').write_text('quest\n');assert b.movie(t).loop==0
    Path(t,'bootanim-quest.q2a').unlink();assert b.movie(t).loop==3   # the other one rather than none
    Path(t,'bootanim-steam.q2a').unlink();assert b.movie(t) is None
def run(r,steps):
    return [r.step(*s) for s in steps]
r=b.Rule(0,True)   # boot: stopped, starting, on; then a restart; then off for good
assert run(r,[(1,'stopped',False),(20,'stopped',False),(25,'starting',False),(30,'running',False),(31,'running',True)])==['logo']*4+['vr']
assert run(r,[(50,'stopping',False),(52,'stopped',False),(56,'stopped',False),(57,'stopped',False,True),(58,'starting',False),(70,'running',True)])==['logo']*5+['vr']
assert run(r,[(90,'stopped',False),(97,'stopped',False),(99,'stopped',False),(200,'stopped',False),(201,'starting',False)])==['logo','logo','desktop','desktop','logo']
assert run(r,[(300,'starting',False),(352,'starting',False),(400,'starting',False),(401,'running',False),(402,'running',True)])==['logo','desktop','desktop','logo','vr']
r=b.Rule(0,True);assert run(r,[(149,'stopped',False),(151,'stopped',False),(152,'stopped',False),(300,'stopped',False)])==['logo','desktop','desktop','desktop']   # never started
r=b.Rule(0,False);assert run(r,[(1,'stopped',False),(9,'stopped',False),(10,'starting',False)])==['desktop','desktop','logo']   # VR off on purpose
print('bootanim: ok')
