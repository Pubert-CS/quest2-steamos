"""The little world an APK loads in (Quest menu style): SteamVR's background becomes our own panorama, a lake at dusk seen from
a wooden deck, with the game's name and three dots in front of you.  The picture is ours (tools/make_world.py).  SteamVR
projects it on a floor and a dome, which costs nothing extra.  Steam games keep Steam's own loading screen."""
import ctypes as c,math,time
from pathlib import Path
import cairo
u=c.c_uint64;integer=c.c_uint32;ptr=c.c_void_p
WORLD=str(Path(__file__).resolve().parent/'loadworld.png');SECTION=b'steamvr'
KEYS=(b'background',b'backgroundUseDomeProjection',b'backgroundCameraHeight',b'backgroundDomeRadius',b'showFloor')   # the last: SteamVR's grid lines on the floor
CW,CH=1000,560;WIDE=1.25;AWAY=2.3   # the card: pixels, metres
class Background:
    """SteamVR's own background setting; it reloads the picture by itself when that changes."""
    def __init__(self,table):
        fn=lambda i,ret,*a:c.CFUNCTYPE(ret,*a)(table[i]);s=c.c_char_p
        self.setb,self.setf,self.sets=fn(1,None,s,s,c.c_bool,ptr),fn(3,None,s,s,c.c_float,ptr),fn(4,None,s,s,s,ptr)
        self.getb,self.getf,self.gets=fn(5,c.c_bool,s,s,ptr),fn(7,c.c_float,s,s,ptr),fn(8,None,s,s,s,integer,ptr);self.drop=fn(10,None,s,s,ptr)
        self.old=None
        if self.now()==WORLD.encode():self.reset()   # SteamVR or the panel ended in the middle of a start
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
def card(name,picture=None):
    s=cairo.ImageSurface(cairo.FORMAT_ARGB32,CW,CH);g=cairo.Context(s);y=60
    if picture:
        k=220;r=52;x=(CW-k)/2;g.save()
        for px,py,a in ((x+k-r,y+r,-.5),(x+k-r,y+k-r,0),(x+r,y+k-r,.5),(x+r,y+r,1)):g.arc(px,py,r,a*math.pi,(a+.5)*math.pi)
        g.close_path();g.clip();f=max(k/picture.get_width(),k/picture.get_height());g.translate(x+(k-f*picture.get_width())/2,y+(k-f*picture.get_height())/2)
        g.scale(f,f);g.set_source_surface(picture,0,0);g.get_source().set_filter(cairo.FILTER_BEST);g.paint();g.restore()
    g.select_font_face('Noto Sans',cairo.FONT_SLANT_NORMAL,cairo.FONT_WEIGHT_BOLD);size=64;g.set_font_size(size)
    while g.text_extents(name).x_advance>CW-60 and size>34:size-=2;g.set_font_size(size)
    while g.text_extents(name).x_advance>CW-60 and len(name)>4:name=name[:-2].rstrip()+'…'
    x=(CW-g.text_extents(name).x_advance)/2
    for d,a in ((5,.10),(3,.2),(1.5,.35)):   # a soft edge: readable in front of the sky
        for i in range(12):g.set_source_rgba(0,0,.05,a/3);g.move_to(x+d*math.cos(i*math.pi/6),370+d*math.sin(i*math.pi/6));g.show_text(name)
    g.set_source_rgb(1,1,1);g.move_to(x,370);g.show_text(name);return s
def dot():
    s=cairo.ImageSurface(cairo.FORMAT_ARGB32,64,64);g=cairo.Context(s);g.arc(32,32,24,0,math.tau);g.set_source_rgb(1,1,1);g.fill();return s
def alphas(t):
    """How bright each of the three dots is, one after the other."""
    return [.25+.75*max(0,math.sin(math.tau*(t/1.2-i*.16)))**2 for i in range(3)]
def ahead(m):
    """Yaw and place of the head from its 3 x 4 matrix; looking straight up or down keeps the direction of the forehead."""
    x,z=-m[2],-m[10]
    if math.hypot(x,z)<.3:s=1 if m[6]>0 else -1;x,z=m[1]*s,m[9]*s   # m[6]>0: looking down, the top of the head points ahead
    return math.atan2(-x,-z),(m[3],m[7],m[11])
def placed(yaw,at,right,up,away=AWAY):
    co,si=math.cos(yaw),math.sin(yaw)
    return [co,0,si,at[0]+co*right-si*away, 0,1,0,at[1]+up, -si,0,co,at[2]-si*right-co*away]
class Loading:
    def __init__(self,api):
        self.api=api;e=c.c_int();self.on=False;self.gone=0;self.card=None;self.pic=None;self.level=0
        def table(name):
            a=api.lib.VR_GetGenericInterface(b'FnTable:'+name,c.byref(e))
            if not a or e.value:raise RuntimeError('No '+name.decode())
            return c.cast(a,c.POINTER(ptr))
        self.background=Background(table(b'IVRSettings_003'))
        self.pose=c.CFUNCTYPE(None,c.c_int,c.c_float,ptr,integer)(table(b'IVRSystem_022')[11])
    def make(self,name,wide):
        fn=self.api.fn;h=u();self.api.check(fn(1,integer,c.c_char_p,c.c_char_p,ptr)(b'local.quest.'+name,b'Loading',c.byref(h)))
        fn(22,integer,u,c.c_float)(h,wide);fn(11,integer,u,integer,c.c_bool)(h,1<<21,True);fn(16,integer,u,c.c_float)(h,0.);return h
    def begin(self,name,picture=None):
        if self.card is None:
            self.card=self.make(b'loading',WIDE);self.dots=[self.make(b'dot%d'%i,.045) for i in range(3)];d=dot()
            for h in self.dots:self.api.submit(h,d)
        self.name,self.picture,self.pic=name,picture,None;self.background.show();self.api.submit(self.card,card(name))
        p=(c.c_float*20)();self.pose(1,0.,p,1);yaw,at=ahead(p) if any(p) else (0,(0,1.6,0))
        put=self.api.fn(33,integer,u,integer,ptr)
        for h,x,y in [(self.card,0,.02)]+[(h,.085*(i-1),-.27) for i,h in enumerate(self.dots)]:put(h,1,(c.c_float*12)(*placed(yaw,at,x,y)));self.api.fn(43,integer,u)(h)
        self.on=True;self.t0=time.monotonic();print('Loading world: on',flush=True)
    def end(self):
        if self.on:self.on=False;self.gone=time.monotonic();self.background.back();print('Loading world: off',flush=True)
    def tick(self,now):
        """True while something here moves."""
        if not self.on and not self.gone:return False
        if self.on:
            level=min((now-self.t0)/.5,1)
            if self.pic is None and self.picture:
                self.pic=self.picture()
                if self.pic:self.api.submit(self.card,card(self.name,self.pic))
        else:
            level=1-(now-self.gone)/.4
            if level<=0:
                for h in [self.card]+self.dots:self.api.fn(44,integer,u)(h)
                self.gone=0;return False
        alpha=self.api.fn(16,integer,u,c.c_float);alpha(self.card,level)
        for h,a in zip(self.dots,alphas(now-self.t0)):alpha(h,a*level)
        return True
