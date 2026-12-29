#!/usr/bin/python3
"""Boot animation: covers the flat desktop and its terminal while SteamVR starts, stops or restarts.  The Quest menu style
plays the old Oculus logo, the Steam style the Steam Frame's (frame files made by tools/make_bootanim.py, in /var/lib/q2).
The window is pure black; the logo is placed at the calibrated lens centres (q2blit/q2gpuwarp's virtual monitor is offset
to the IPD slider position and raised by the lens height).  When VR stays off on purpose, or does not come up, the window
goes away and the desktop is there as before.  Diagnostics go to /var/log/q2/bootanim.txt (included in q2usbpc logs).
Root, q2-bootanim.service."""
import ctypes as C,glob,math,os,re,signal,struct,subprocess as sp,threading,time,zlib
from pathlib import Path
SOCK='/run/q2kms-vr.sock';HOLD=8;GIVEUP=150;AGAIN=3   # s: stopped before the desktop shows; longest wait; pause before a logo that ends plays again
STATE='/run/q2bootanim.state'   # pid while the black window covers the desktop; "desktop" when q2desktop/xterm may show
LOG_PATH='/var/log/q2/bootanim.txt';LOG_LIMIT=512*1024
# Quest 2 eye/Lens model, matching image/src/hmd/driver_q2hmd.cpp and q2blit -v/q2gpuwarp.
EW,EH=1832,1920                  # eye canvas pixels
PITCH=0.06018085/1832.0          # metres per display pixel
LENS_UP=0.00125                  # lens centre above eye-panel centre (m)
LENS_CENTRE=0.06340085           # panel centre separation at IPD slider position 2 (m)
IAD=(0.058,0.063,0.068)          # eye-panel separation per IPD slider position (m)
MON,TMAX=0.95,2.4                # q2desktop/q2blit -s 95 -t 240 virtual monitor half-width tangent and lens edge tangent
LA=(1.0,1.0374,1.0810,1.1330,1.1970,1.2754,1.3771,1.5133,1.7018,1.9732,2.3)
def lens_offset_px(ipdpos):
    """Signed lens decentre toward the nose for IPD slider 1/2/3: +82 / +6 / -70 px (Meta's vendor.display values)."""
    p=min(3,max(1,int(ipdpos or 2)));return (LENS_CENTRE-IAD[p-1])*0.5/PITCH
def pick_ipd(manual='',raw='',cal=()):
    """The slider position as q2vrd/driver_q2hmd read it: manual override, else sensor nearest its persist calibration."""
    m=next((c for c in str(manual) if c in '123'),'')
    if m:return int(m),'override'
    raw=str(raw).strip()
    try:a=[float(x) for x in list(cal)[:3]]
    except (TypeError,ValueError):return 2,'default'
    if len(a)<3 or not re.fullmatch(r'[0-9]+',raw) or (a[1]-a[0])*(a[2]-a[1])<=0:return 2,'default'
    r=float(raw);t=(r-a[0])/(a[2]-a[0])
    if t<-0.25 or t>1.25:return 2,'default'
    if (r-(a[0]+a[1])/2)*(a[2]-a[0])<0:return 1,'sensor'
    if (r-(a[1]+a[2])/2)*(a[2]-a[0])<0:return 2,'sensor'
    return 3,'sensor'
def read_ipd_pos():
    try:manual=Path('/var/lib/q2/ipdpos').read_text()
    except OSError:manual=''
    raw=''
    for p in ['/sys/bus/i2c/devices/2-0056/adc_raw_value']+sorted(glob.glob('/sys/bus/iio/devices/iio:device*/in_voltage_ipd_sensor_input')):
        try:
            v=Path(p).read_text().strip()
            if v:raw=v;break
        except OSError:pass
    cal=[]
    for n in ('IPD_MIN_ADC','IPD_MID_ADC','IPD_MAX_ADC'):
        try:cal.append(Path('/var/lib/q2/ipdcal',n).read_text().split()[0])
        except (OSError,IndexError):cal.append('')
    return pick_ipd(manual,raw,cal)
def _crom(t):
    t=min(1.0,max(0.0,t));f=t*10.0;i=min(9,int(f));u=f-i
    p1,p2=LA[i],LA[i+1]
    p0=LA[i-1] if i>0 else 2*p1-p2;p3=LA[i+2] if i<9 else 2*p2-p1
    return 0.5*(2*p1+(-p0+p2)*u+(2*p0-5*p1+4*p2-p3)*u*u+(-p0+3*p1-3*p2+p3)*u*u*u)
def warp_source(px,py,eye,dctr,sw,sh,mon=MON,tmax=TMAX):
    """Source canvas pixel shown at panel pixel (px,py) of eye 0/1 by q2blit -v / q2gpuwarp's lens warp, or None."""
    cxs=EW*0.5+(dctr if eye==0 else -dctr);cys=EH*0.5;rmax=0.5*EH
    dx=(px-cxs)/rmax;dy=(py-cys)/rmax;rs=math.sqrt(dx*dx+dy*dy)
    if rs>=1.0:return None
    q=rs
    for _ in range(12):q=rs/_crom(q)
    sc=q/rs if rs>1e-6 else 1.0;tx=dx*sc*tmax;ty=dy*sc*tmax
    sx=(tx/mon*0.5+0.5)*sw;sy=(ty/(mon/(sw/sh))*0.5+0.5)*sh
    if sx<0 or sy<0 or sx>=sw or sy>=sh:return None
    return sx,sy
def per_eye_layout(w,h,ipdpos=2,W=EW,H=EH,mon=MON,tmax=TMAX):
    """Where a w x h logo goes on the shared X canvas so both eyes centre it on their own lens, plus per-eye witnesses."""
    d=int(round(lens_offset_px(ipdpos)));cy=EH*0.5-LENS_UP/PITCH;eyes=[]
    for eye in (0,1):
        lx=EW*0.5+(d if eye==0 else -d)
        eyes.append({'eye':eye,'lens':(lx,cy),'source':warp_source(lx,cy,eye,d,W,H,mon,tmax)})
    valid=[e['source'] for e in eyes if e['source']]
    sy=sum(s[1] for s in valid)/len(valid) if valid else H*0.5
    # both eyes share the canvas; the horizontal lens offsets are the opposite +-d terms of the warp itself
    origin=(int(round(W*0.5-w*0.5)),int(round(sy-h*0.5)))
    return {'offset_px':d,'origin':origin,'center':(W*0.5,sy),'eyes':eyes}
def compose_black(cw,ch,sw,sh,data,x,y):
    """A full canvas buffer: pure black everywhere except the frame at (x,y).  Used by tests/diagnostics; X clears its window black."""
    if len(data)!=sw*sh*4:raise ValueError('bad frame size')
    out=bytearray(cw*ch*4);sx0=max(0,-x);sx1=min(sw,cw-x)
    if sx1>sx0:
        n=(sx1-sx0)*4
        for row in range(max(0,-y),min(sh,ch-y)):
            o=((y+row)*cw+x+sx0)*4;s=((row)*sw+sx0)*4
            out[o:o+n]=data[s:s+n]
    return bytes(out)
def read_blitargs(path='/tmp/q2blitargs'):
    try:toks=Path(path).read_text().split()
    except OSError:return {}
    out={'warp':'-v' in toks}
    for k in ('-w','-h','-s','-t','-d'):
        if k in toks:
            i=toks.index(k)
            if i+1<len(toks):
                try:out[k]=int(toks[i+1])
                except ValueError:pass
    return out
def log(msg,path=None):
    p=Path(path or LOG_PATH);line='%s bootanim: %s\n'%(time.strftime('%Y-%m-%d %H:%M:%S'),msg)
    try:
        p.parent.mkdir(parents=True,exist_ok=True)
        if p.exists() and p.stat().st_size>LOG_LIMIT:
            p.write_bytes(p.read_bytes()[-(LOG_LIMIT//2):])
        with p.open('a',encoding='utf-8',errors='replace') as f:f.write(line)
    except OSError:pass
def set_state(value):
    try:
        p=Path(STATE)
        if value=='cover':p.write_text(str(os.getpid()))
        elif value=='desktop':p.write_text('desktop')
        elif value=='clear':
            if p.exists() and p.read_text().strip() in (str(os.getpid()),'desktop'):p.unlink()
    except OSError:pass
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
    def clear(self):self.x.XClearWindow(self.d,self.w);self.x.XSync(self.d,0)   # window background pixel 0: pure black
    def put(self,w,h,data,x=None,y=None):
        if x is None:x=(self.W-w)//2
        if y is None:y=(self.H-h)//2
        buf=C.create_string_buffer(data,len(data));im=self.x.XCreateImage(self.d,self.vis,24,2,0,buf,w,h,32,w*4)
        self.x.XPutImage(self.d,self.w,self.gc,im,0,0,x,y,w,h);self.x.XSync(self.d,0);self.x.XFree(im)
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
def layout_for(film,win,log_it=False):
    """Logo origin for the current display canvas, logging the calibrated lens mapping once per showing."""
    try:ipd,src=read_ipd_pos()
    except Exception:ipd,src=2,'default'
    args=read_blitargs();W=args.get('-w',win.W);H=args.get('-h',win.H);mon=args.get('-s',95)/100.0;tmax=args.get('-t',240)/100.0
    lay=per_eye_layout(film.w,film.h,ipd,W,H,mon,tmax)
    if args and not args.get('warp',True):
        lay['origin']=(int(round(W*0.5-film.w*0.5)),int(round(H*0.5-LENS_UP/PITCH-film.h*0.5)))
    if log_it:
        got=args.get('-d',0) if args.get('warp',True) else None
        msg='lens: IPD %d (%s) offset %+d px, display -d %s, canvas %dx%d, logo origin %d,%d'%(ipd,src,lay['offset_px'],str(got) if got is not None else 'n/a',W,H,*lay['origin'])
        if got is None or got!=lay['offset_px']:msg+=' (warning: display warp offset differs from calibrated lens offset)'
        log(msg)
    return lay['origin']
def main():
    try:signal.signal(signal.SIGTERM,lambda *_:sys_exit(0))
    except (ValueError,OSError):pass
    auto=not os.path.exists('/var/lib/q2/noautostart') and 'q2_vrauto=0' not in text('/proc/cmdline')
    log('start pid %d auto %s'%(os.getpid(),auto))
    win=None
    try:
        while win is None:
            try:win=Window()
            except OSError:time.sleep(.2)
        log('X display %dx%d'%(win.W,win.H))
        rule=Rule(time.monotonic(),auto and float(text('/proc/uptime','999').split()[0])<120);was=None;film=None;sound=Sound(None);shown=-1;due=0;pos=None
        while True:
            now=time.monotonic()
            if now>=due:
                due=now+.25
                what=rule.step(now,text('/tmp/q2vr/state','stopped'),vr_has_panel(),os.path.exists('/tmp/q2vr/start'))
                if what!=was:
                    log({'vr':'SteamVR has the panel (black)','logo':'Playing the logo','desktop':'Showing the desktop'}[what]+((' (%s)'%rule.failed) if what=='desktop' and rule.failed else ''))
                    sound.end=True
                    set_state('desktop' if what=='desktop' else 'cover')
                    if what=='logo':
                        film=movie();start=now;shown=-1;win.clear();pos=layout_for(film,win,True) if film else None;sound=Sound(film and film.sound)
                    elif what=='vr':film=None;win.clear()   # black until SteamVR lets go
                    win.show(what!='desktop');was=what
                elif what!='desktop':win.show(True)
            if was=='logo' and film:
                if sound.go:sound.go=False;start=now
                i=film.index(now-start)
                if i!=shown:
                    try:
                        x,y=pos or ((win.W-film.w)//2,(win.H-film.h)//2)
                        win.put(film.w,film.h,film.frame(i),x,y);shown=i
                    except (ValueError,zlib.error) as e:log('Frame file: %s'%e);film=None
                time.sleep(.008)
            else:time.sleep(.25)
    except SystemExit:pass
    except Exception as e:log('ERROR %s: %s'%(type(e).__name__,e));raise
    finally:
        set_state('clear')
        if win:
            try:win.show(False)
            except Exception:pass
        log('stop pid %d'%os.getpid())
def sys_exit(code):raise SystemExit(code)
if __name__=='__main__':main()
