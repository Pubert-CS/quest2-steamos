#!/usr/bin/env python3
"""loading.py without a headset: where the card goes, the dots, and that SteamVR's background always comes back."""
import ctypes as c,math,sys,tempfile
from pathlib import Path
from unittest import mock
try:import cairo
except ImportError:sys.modules['cairo']=mock.MagicMock();cairo=None
sys.path.insert(0,str(Path(__file__).parent/'q2apps'))
import loading as l
def head(yaw,pitch,at=(1,1.7,2)):
    a,b,s,d=math.cos(yaw),math.sin(yaw),math.sin(pitch),math.cos(pitch)   # turned left by yaw, then up by pitch
    return [a,b*s,b*d,at[0], 0,d,-s,at[1], -b,a*s,a*d,at[2]]
near=lambda a,b:abs((a-b+math.pi)%math.tau-math.pi)<1e-6
for yaw in (0,1,-2.5,3):
    for pitch in (0,.8,-1.2,1.5,-1.55):
        y,at=l.ahead(head(yaw,pitch));assert near(y,yaw),(yaw,pitch,y);assert at==(1,1.7,2)
m=l.placed(0,(0,1.6,0),.1,-.2,2);assert [round(m[i],6) for i in (3,7,11)]==[.1,1.4,-2]
m=l.placed(math.pi/2,(0,1.6,0),0,0,2);assert [round(m[i],6) for i in (3,7,11)]==[-2,1.6,0]   # a quarter turn left
assert all(0<=a<=1 for t in range(50) for a in l.alphas(t*.07))
class Settings(dict):
    """Stands in for IVRSettings."""
    def __init__(self,**k):
        super().__init__({n.encode():v for n,v in k.items()});s,p,i=c.c_char_p,c.c_void_p,c.c_uint32;F=c.CFUNCTYPE
        def put(_,k,v,e):self[k]=v
        def get(d):
            return lambda _,k,e:self.get(k,d)
        def text(_,k,b,n,e):c.memmove(b,self.get(k,b'')+b'\0',len(self.get(k,b''))+1)
        def drop(_,k,e):self.pop(k,None)
        self.keep={1:F(None,s,s,c.c_bool,p)(put),3:F(None,s,s,c.c_float,p)(put),4:F(None,s,s,s,p)(put),5:F(c.c_bool,s,s,p)(get(False)),7:F(c.c_float,s,s,p)(get(0.)),
                   8:F(None,s,s,p,i,p)(text),10:F(None,s,s,p)(drop)}
        self.table=[c.cast(self.keep[j],p).value if j in self.keep else 0 for j in range(11)]
with tempfile.TemporaryDirectory() as t:
    l.WORLD=t+'/w.png';Path(l.WORLD).write_text('x');w=l.WORLD.encode()
    s=Settings();b=l.Background(s.table);b.show();assert s[b'background']==w and s[b'backgroundUseDomeProjection'];b.show();b.back();assert not s;b.back()
    s=Settings(background=b'/mine.png',backgroundDomeRadius=5.,showFloor=True);b=l.Background(s.table);b.show();assert s[b'background']==w and not s[b'showFloor'];b.back();assert s[b'background']==b'/mine.png' and s[b'backgroundDomeRadius']==5 and s[b'showFloor']
    s=Settings(background=w,backgroundUseDomeProjection=True);l.Background(s.table);assert not s   # left over from a crash
    s=Settings();b=l.Background(s.table);l.WORLD=t+'/none';b.show();assert not s   # no picture: leave SteamVR alone
if cairo:
    c0=l.card('A name that is much too long to fit on the card however small it is written, really');assert c0.get_width()==l.CW
    l.card('Game',l.dot());l.dot()
print('loading: ok',''if cairo else '(cards not drawn: no cairo here)')
