#!/usr/bin/python3
"""Boot animation: covers the flat desktop and its terminal while SteamVR starts, stops or restarts.  The Quest menu style
plays the old Oculus logo, the Steam style the Steam Frame's (frame files made by tools/make_bootanim.py, in /var/lib/q2).  When VR
stays off on purpose, or does not come up, the window goes away and the desktop is there as before.  Root, q2-bootanim.service."""
import ctypes as C,os,struct,subprocess as sp,threading,time,zlib
from pathlib import Path
SOCK='/run/q2kms-vr.sock';HOLD=8;GIVEUP=150;AGAIN=3   # s: stopped before the desktop shows; longest wait; pause before a logo that ends plays again
class Movie:
    def __init__(self,path):
        self.d=Path(path).read_bytes()
        if self.d[:4]!=b'Q2A1':raise ValueError('not a frame file')
        self.w,self.h,self.fps,n,self.loop=struct.unpack('<5I',self.d[4:24])
        if not(0<self.w<=1024 and 0<self.h<=1024 and 0<self.fps<=90 and 0<n<=2000 and self.loop<n):raise ValueError('bad frame file')
        sizes=struct.unpack('<%dI'%n,self.d[24:24+4*n]);self.at=[24+4*n]
        for s in sizes:self.at.append(self.at[-1]+s)
        if self.at[-1]!=len(self.d):raise ValueError('cut off frame file')
    def index(self,t):
        """Frame at t seconds."""
        n=len(self.at)-1;i=int(t*self.fps)
        if i<n:return i
        if self.loop<n-1:return self.loop+(i-n)%(n-self.loop)
        return min(i%(n+AGAIN*self.fps),n-1)
    def frame(self,i):
        f=zlib.decompress(self.d[self.at[i]:self.at[i+1]])
        if len(f)!=self.w*self.h*4:raise ValueError('bad frame')
        return f
def vr_has_panel(unix='/proc/net/unix'):
    # State 03 = an accepted connection. The layer keeps one open for as long as it owns the panel.
    with open(unix) as f:return any(c[5]=='03' and c[-1]==SOCK for c in map(str.split,f) if len(c)==8)
class Rule:
    """What the screen shows: 'vr' (covered, but nothing moves), 'logo' or 'desktop'."""
    def __init__(self,now,auto):self.since=now;self.stopped=None;self.auto=auto;self.was='logo' if auto else 'desktop'
    def step(self,now,state,panel,request=False):
        if panel:self.was='vr';self.stopped=None;self.auto=False;return self.was
        if state=='stopped' and not request and not self.auto:
            if self.stopped is None:self.stopped=now
        else:self.stopped=None
        if self.was=='desktop':
            if self.stopped is None and not self.gaveup(now,state):self.was='logo';self.since=now
            return self.was
        if self.was=='vr':self.was='logo';self.since=now
        if self.stopped is not None and now-self.stopped>HOLD:self.was='desktop';self.failed=None
        elif now-self.since>GIVEUP:self.was='desktop';self.failed=state;self.auto=False
        return self.was
    failed=None
    def gaveup(self,now,state):
        """After giving up, the logo only comes back once something has changed."""
        if self.failed is not None and state==self.failed:return True
        self.failed=None;return False
class Window:
    def __init__(self,name=b':0'):
        x=self.x=C.CDLL('libX11.so.6');P=C.c_void_p;L=C.c_ulong;I=C.c_int;U=C.c_uint
        for f,r,a in (('XOpenDisplay',P,(C.c_char_p,)),('XDefaultScreen',I,(P,)),('XDefaultRootWindow',L,(P,)),('XDisplayWidth',I,(P,I)),('XDisplayHeight',I,(P,I)),
                      ('XDefaultVisual',P,(P,I)),('XDefaultDepth',I,(P,I)),('XDefaultGC',P,(P,I)),('XCreateSimpleWindow',L,(P,L,I,I,U,U,U,L,L)),
                      ('XChangeWindowAttributes',I,(P,L,L,P)),('XMapRaised',I,(P,L)),('XRaiseWindow',I,(P,L)),('XUnmapWindow',I,(P,L)),('XClearWindow',I,(P,L)),('XSync',I,(P,I)),('XStoreName',I,(P,L,C.c_char_p)),
                      ('XCreateImage',P,(P,P,U,I,I,P,U,U,I,I)),('XPutImage',I,(P,L,P,P,I,I,I,I,U,U)),('XFree',I,(P,)),
                      ('XCreateBitmapFromData',L,(P,L,C.c_char_p,U,U)),('XCreatePixmapCursor',L,(P,L,L,P,P,U,U)),('XDefineCursor',I,(P,L,L))):
            g=getattr(x,f);g.restype=r;g.argtypes=a
        self.d=x.XOpenDisplay(name)
        if not self.d:raise OSError('no X server')
        s=x.XDefaultScreen(self.d);self.W=x.XDisplayWidth(self.d,s);self.H=x.XDisplayHeight(self.d,s)
        if x.XDefaultDepth(self.d,s)!=24:raise OSError('the desktop is not 24 bit')
        self.vis=x.XDefaultVisual(self.d,s);self.gc=x.XDefaultGC(self.d,s)
        self.w=x.XCreateSimpleWindow(self.d,x.XDefaultRootWindow(self.d),0,0,self.W,self.H,0,0,0);x.XStoreName(self.d,self.w,b'q2-bootanim')
        a=(C.c_ubyte*112)();C.cast(C.byref(a,88),C.POINTER(I))[0]=1   # XSetWindowAttributes.override_redirect: openbox leaves it alone
        x.XChangeWindowAttributes(self.d,self.w,1<<9,a)
        b=x.XCreateBitmapFromData(self.d,self.w,b'\0'*8,8,8);c=(C.c_ubyte*16)()   # no mouse pointer over the logo
        x.XDefineCursor(self.d,self.w,x.XCreatePixmapCursor(self.d,b,b,c,c,0,0));self.up=False
    def show(self,on):
        if on!=self.up:(self.x.XMapRaised if on else self.x.XUnmapWindow)(self.d,self.w);self.up=on
        elif on:self.x.XRaiseWindow(self.d,self.w)
        self.x.XSync(self.d,0)
    def clear(self):self.x.XClearWindow(self.d,self.w);self.x.XSync(self.d,0)
    def put(self,w,h,data):
        buf=C.create_string_buffer(data,len(data));im=self.x.XCreateImage(self.d,self.vis,24,2,0,buf,w,h,32,w*4)
        self.x.XPutImage(self.d,self.w,self.gc,im,0,0,(self.W-w)//2,(self.H-h)//2,w,h);self.x.XSync(self.d,0);self.x.XFree(im)
def text(path,default=''):
    try:return Path(path).read_text().strip()
    except OSError:return default
class Sound:
    """The logo's sound, once per showing.  At a cold start the speaker is there some seconds after the picture: the logo then
    starts over with its sound (go turns True)."""
    AS=['runuser','-u','steamos','--','env','XDG_RUNTIME_DIR=/run/user/1000']
    def __init__(self,path):
        self.path=path;self.go=self.end=False
        if path and os.path.exists(path):threading.Thread(target=self.run,daemon=True).start()
    def run(self):
        until=time.monotonic()+60
        while not self.end and time.monotonic()<until:
            try:
                sink=sp.run(self.AS+['pactl','get-default-sink'],capture_output=True,text=True,timeout=5).stdout.strip()
                if sink and sink not in ('q2_silent','auto_null','@DEFAULT_SINK@'):
                    self.go=True;sp.run(self.AS+['pw-play',self.path],capture_output=True,timeout=15);return
            except (OSError,sp.SubprocessError):pass
            time.sleep(.5)
def movie(folder='/var/lib/q2'):
    style=text(folder+'/uistyle','quest')
    for s in (style,'steam','quest'):
        try:
            name='%s/bootanim-%s'%(folder,s if s in ('quest','steam') else 'quest');m=Movie(name+'.q2a');m.sound=name+'.wav';return m
        except (OSError,ValueError,struct.error):continue
    return None
def main():
    auto=not os.path.exists('/var/lib/q2/noautostart') and 'q2_vrauto=0' not in text('/proc/cmdline')
    win=None
    while win is None:
        try:win=Window()
        except OSError:time.sleep(.2)
    rule=Rule(time.monotonic(),auto and float(text('/proc/uptime','999').split()[0])<120);was=None;film=None;sound=Sound(None);shown=-1;due=0
    while True:
        now=time.monotonic()
        if now>=due:
            due=now+.25
            what=rule.step(now,text('/tmp/q2vr/state','stopped'),vr_has_panel(),os.path.exists('/tmp/q2vr/start'))
            if what!=was:
                print({'vr':'SteamVR has the screen','logo':'Playing the logo','desktop':'Showing the desktop'}[what],flush=True)
                sound.end=True
                if what=='logo':film=movie();start=now;shown=-1;win.clear();sound=Sound(film and film.sound)
                elif what=='vr':film=None;win.clear()   # black until SteamVR lets go
                win.show(what!='desktop');was=what
            elif what=='logo':win.show(True)
        if was=='logo' and film:
            if sound.go:sound.go=False;start=now
            i=film.index(now-start)
            if i!=shown:
                try:win.put(film.w,film.h,film.frame(i));shown=i
                except (ValueError,zlib.error) as e:print('Frame file:',e,flush=True);film=None
            time.sleep(.008)
        else:time.sleep(.25)
if __name__=='__main__':main()
