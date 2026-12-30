"""Plain black background while a Quest APK starts. No per-frame overlays."""
import ctypes as c
from pathlib import Path
integer=c.c_uint32;ptr=c.c_void_p
WORLD=str(Path(__file__).resolve().parent/'void.png');SECTION=b'steamvr'
KEYS=(b'background',b'backgroundUseDomeProjection',b'backgroundCameraHeight',b'backgroundDomeRadius',b'showFloor')   # the last: SteamVR's grid lines on the floor
class Background:
    """SteamVR's own background setting; it reloads the picture by itself when that changes."""
    def __init__(self,table):
        fn=lambda i,ret,*a:c.CFUNCTYPE(ret,*a)(table[i]);s=c.c_char_p
        self.setb,self.setf,self.sets=fn(1,None,s,s,c.c_bool,ptr),fn(3,None,s,s,c.c_float,ptr),fn(4,None,s,s,s,ptr)
        self.getb,self.getf,self.gets=fn(5,c.c_bool,s,s,ptr),fn(7,c.c_float,s,s,ptr),fn(8,None,s,s,s,integer,ptr);self.drop=fn(10,None,s,s,ptr)
        self.old=None
        if self.now() in (WORLD.encode(),str(Path(WORLD).with_name('loadworld.png')).encode()):self.reset()   # SteamVR or the panel ended in the middle of a start
    def now(self):
        b=c.create_string_buffer(4096);e=c.c_int();self.gets(SECTION,KEYS[0],b,4096,c.byref(e));return b.value if not e.value else b''
    def reset(self):
        for k in KEYS:self.drop(SECTION,k,c.byref(c.c_int()))
    def show(self):
        if self.old is not None or not Path(WORLD).is_file():return
        e=lambda:c.byref(c.c_int());self.old=(self.now(),self.getb(SECTION,KEYS[1],e()),self.getf(SECTION,KEYS[2],e()),self.getf(SECTION,KEYS[3],e()),self.getb(SECTION,KEYS[4],e()))
        self.setb(SECTION,KEYS[4],False,e())
        self.setb(SECTION,KEYS[1],True,e());self.setf(SECTION,KEYS[2],1.6,e());self.setf(SECTION,KEYS[3],12.,e());self.sets(SECTION,KEYS[0],WORLD.encode(),e())
    def back(self):
        if self.old is None:return
        (path,dome,high,wide,floor),self.old=self.old,None;e=lambda:c.byref(c.c_int())
        if not path:return self.reset()
        self.sets(SECTION,KEYS[0],path,e());self.setb(SECTION,KEYS[1],dome,e());self.setf(SECTION,KEYS[2],high,e());self.setf(SECTION,KEYS[3],wide,e());self.setb(SECTION,KEYS[4],floor,e())


class Loading:
    def __init__(self,api):
        error=c.c_int()
        table=api.lib.VR_GetGenericInterface(b'FnTable:IVRSettings_003',c.byref(error))
        if not table or error.value:
            raise RuntimeError('No IVRSettings_003')
        self.background=Background(c.cast(table,c.POINTER(ptr)))
        self.on=False

    def begin(self):
        self.background.show()
        self.on=True

    def end(self):
        self.background.back()
        self.on=False
