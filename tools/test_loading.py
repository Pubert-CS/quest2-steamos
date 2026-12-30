"""Check the black background and restoration without a headset."""
import ctypes as c,sys,tempfile,zlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'q2apps'))
import loading as l
png=Path(l.WORLD).read_bytes()
assert zlib.decompress(png.split(b'IDAT',1)[1])==bytes(32*(1+64*3))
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
print('loading: ok')
