import ctypes as c,struct,os,time,subprocess as sp,sys,json,math,shutil
from pathlib import Path
import cairo, socket, base64
import camera, threading, queue
W,H=1440,900
runtime=Path('/run/user/1000')
request=runtime/'quest-panel'
handpath=runtime/'q2-hands.json'
key=b'local.quest.tools'
u=c.c_uint64
ptr=c.c_void_p
integer=c.c_uint32
class Overlay:
    def __init__(self):
        self.lib=lib=c.CDLL('/opt/steamvr/bin/linuxarm64/libopenvr_api.so')
        err=c.c_int()
        lib.VR_InitInternal2(c.byref(err),2,None)
        if err.value:raise RuntimeError(('OpenVR init',err.value))
        lib.VR_GetGenericInterface.restype=ptr
        addr=lib.VR_GetGenericInterface(b'FnTable:IVROverlay_028',c.byref(err))
        if not addr or err.value:raise RuntimeError('No overlay interface 028')
        tbl=c.cast(addr,c.POINTER(ptr))
        def fn(i,ret,*args):return c.CFUNCTYPE(ret,*args)(tbl[i])
        self.main=u()
        self.thumb=u()
        self.check(fn(67,integer,c.c_char_p,c.c_char_p,ptr,ptr)(key,b'Quest 2',c.byref(self.main),c.byref(self.thumb)))
        self.dashboard=fn(68,c.c_bool)
        self.selected=fn(69,c.c_bool,u)
        self.visible=lambda handle:self.dashboard() and self.selected(handle)
        self.show=fn(72,None,c.c_char_p)
        self.find=fn(0,integer,c.c_char_p,ptr)
        self.steam=b'valve.steam.gamepadui.main'
        self.hide=lambda _:hide() if self.visible(self.main) else None
        self.poll=fn(48,c.c_bool,u,ptr,integer)
        self.raw=fn(62,integer,u,ptr,integer,integer,integer)
        self.submit(self.thumb,icon())
        self.check(fn(22,integer,u,c.c_float)(self.main,1.64))
        self.check(fn(50,integer,u,integer)(self.main,1))
        self.check(fn(52,integer,u,ptr)(self.main,(c.c_float*2)(W,H)))
        self.scale=fn(66,integer,u,ptr,ptr)
    def check(self,rc):
        if rc:raise RuntimeError(('overlay error',rc))
    def submit(self,handle,surf):
        surf.flush()
        data=bytearray(surf.get_data())
        data[0::4],data[2::4]=data[2::4],data[0::4]
        self.check(self.raw(handle,(c.c_ubyte*len(data)).from_buffer(data),surf.get_width(),surf.get_height(),4))
    def confirm(self):
        x,y=integer(),integer()
        time.sleep(.8);print("texture query",self.scale(self.main,c.byref(x),c.byref(y)),self.main.value,flush=True)
        print('Quest 2 texture',x.value,y.value,flush=True)
    def events(self):
        buf=c.create_string_buffer(128)
        while self.poll(self.main,buf,64):
            typ=struct.unpack_from('<I',buf)[0]
            if typ==700:sys.exit()
            if typ in (300,301):
                x,y=struct.unpack_from('<ff',buf,12)
                yield x,H-y,typ==301

def hide():
    # desk-438: ShowDashboard(NULL) closed the menu in older SteamVR; 2.17 only ever opens with it.  Its own dashboard page
    # closes on this message, sent the way that page's scripts do: the web socket of vrserver on this machine
    try:
        with socket.create_connection(('127.0.0.1', 27062), 1) as c:
            c.sendall(b'GET / HTTP/1.1\r\nHost: 127.0.0.1:27062\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
                      b'Sec-WebSocket-Key: ' + base64.b64encode(os.urandom(16)) + b'\r\nOrigin: http://127.0.0.1:27062\r\n\r\n')
            a = c.recv(600)
            if b' 101 ' not in a: raise OSError('answer %r' % a[:40])
            m = b'mailbox_send vrwebui_dashboard {"type":"hide_dashboard_requested","reason":"q2vrdash"}'; k = os.urandom(4)
            c.sendall(bytes([0x81, 0x80 | len(m)]) + k + bytes(x ^ k[i % 4] for i, x in enumerate(m))); time.sleep(0.1)
    except OSError as e: print('Dashboard close failed',e,flush=True)

def paint(ctx,color):
    ctx.set_source_rgb(*(int(color[i:i+2],16)/255 for i in (0,2,4)))
def rect(ctx,x,y,w,h,color,r=17):
    paint(ctx,color)
    ctx.new_sub_path()
    for i,(cx,cy) in enumerate([(x+w-r,y+r),(x+w-r,y+h-r),(x+r,y+h-r),(x+r,y+r)]):
        ctx.arc(cx,cy,r,(i-1)*math.pi/2,i*math.pi/2)
    ctx.close_path();ctx.fill()
def text(ctx,x,y,s,size=26,color='f1f6ff',bold=False):
    paint(ctx,color)
    ctx.select_font_face('DejaVu Sans',0,int(bold))
    ctx.set_font_size(size);ctx.move_to(x,y);ctx.show_text(s)
def icon():
    surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,160,160)
    ctx=cairo.Context(surf);rect(ctx,0,0,160,160,'145ddb',34)
    for x in (32,88):
        for y in (32,88):rect(ctx,x,y,40,40,'ffffff',10)
    return surf

class Panel:
    def __init__(self):
        self.folder=Path.home()
        self.page=0
        self.tab='Camera'
        self.message=''
        self.targets=[]
        self.focus=-1
        self.preview=None
        self.hand=None
        self.lastpinch=False
        self.cache={}
        self.jobs=queue.Queue(maxsize=12)
        self.changed=threading.Event()
        threading.Thread(target=self.worker,daemon=True).start()
    def navigate(self,path):
        self.tab='Files';self.page=0;self.folder=path;self.preview=None;self.message=''
    def activate(self,action):
        self.focus=-1
        try:
            if isinstance(action,tuple):action=action[1]
            if isinstance(action,Path):
                if action.is_dir():self.navigate(action)
                elif action.suffix.lower() in ('.png','.jpg','.jpeg','.webp','.mp4','.mkv','.mov'):
                    p=sp.run(['ffmpeg','-v','error','-nostdin','-i',str(action),'-frames:v','1','-vf','scale=1230:540:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','png','-'],stdout=sp.PIPE,timeout=6,check=True)
                    import io
                    self.preview=cairo.ImageSurface.create_from_png(io.BytesIO(p.stdout))
                    self.message=action.name[:44]+'   /   Preview'
                else:self.message=action.name[:38]+'   /   '+str(action.stat().st_size)+' bytes'
            elif action in ('Camera','Gallery','Files','Display'):
                self.tab=action;self.page=0;self.message='';self.preview=None
            elif action in ('photo','record'):
                camera.launch(action)
                self.message='Saving screenshot' if action=='photo' else 'Updating recording'
            elif action=='back':
                if self.preview:self.preview=None;self.message=''
                else:self.navigate(self.folder.parent)
            elif action=='next':self.page+=1
            elif action=='prev':self.page=max(0,self.page-1)
            elif action=='desktop':
                sp.Popen(['dolphin',str(self.folder)])
                self.message='Opened in Dolphin on desktop'
        except Exception as e:self.message=str(e)[:58]
    def media(self):
        items=[]
        for d in (camera.PHOTO,camera.VIDEO):
            try:
                for p in d.iterdir():
                    if p.suffix.lower() in ('.png','.mp4','.mkv','.jpg') and not p.is_symlink() and p.is_file():
                        st=p.stat()
                        if st.st_size:items.append((st.st_mtime,p))
            except OSError:pass
        return sorted(items,reverse=True)
    def thumbnail(self,p,stamp):
        k=(p,stamp)
        if k not in self.cache:
            if len(self.cache)>=24:self.cache.pop(next(iter(self.cache)))
            self.cache[k]=None
            if self.jobs.full():self.cache.pop(k);return None
            self.jobs.put_nowait(k)
        return self.cache[k]
    def worker(self):
        import io
        while True:
            k=self.jobs.get()
            try:
                if k not in self.cache:continue
                data=sp.check_output(['ffmpeg','-nostdin','-loglevel','error','-threads','1','-i',str(k[0]),'-frames:v','1','-vf','scale=440:240:force_original_aspect_ratio=increase,crop=440:240','-vcodec','png','-threads','1','-f','image2pipe','-'],timeout=4)
                img=cairo.ImageSurface.create_from_png(io.BytesIO(data))
                if k in self.cache:self.cache[k]=img;self.changed.set()
            except Exception:pass
    def draw(self):
        self.targets=[]
        surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,W,H)
        g=cairo.Context(surf)
        def grad(x,y,w,h,a,b,r=12):
            pat=cairo.LinearGradient(x,y,x+w,y+h)
            for i,col in enumerate((a,b)):pat.add_color_stop_rgb(i,*(int(col[k:k+2],16)/255 for k in (0,2,4)))
            g.save();g.new_sub_path()
            for i,(xx,yy) in enumerate(((x+w-r,y+r),(x+w-r,y+h-r),(x+r,y+h-r),(x+r,y+r))):g.arc(xx,yy,r,(i-1)*math.pi/2,i*math.pi/2)
            g.close_path();g.set_source(pat);g.fill();g.restore()
        def label(x,y,s,size=28,col='f4f8fc',bold=False,limit=0):
            s=str(s).encode('utf8','replace').decode()
            g.select_font_face('Noto Sans',0,int(bold));g.set_font_size(size)
            if limit and g.text_extents(s)[4]>limit:
                while s and g.text_extents(s+'…')[4]>limit:s=s[:-1]
                s+='…'
            paint(g,col);g.move_to(x,y);g.show_text(s)
        def hit(x,y,w,h,a):
            on=len(self.targets)==self.focus
            self.targets.append((x,y,w,h,a))
            if on:rect(g,x-5,y-5,w+10,h+10,'f5fbff',15)
            return on
        def button(x,y,w,h,name,a):
            on=hit(x,y,w,h,a)
            rect(g,x,y,w,h,'1673a9' if on else '30475c',10)
            label(x+20,y+h/2+9,name,25,'ffffff',True,w-40)
        def ring(x,y,r,col,width):
            paint(g,col);g.set_line_width(width);g.arc(x,y,r,0,math.tau);g.stroke()
        def line(x,y,w):rect(g,x,y,w,2,'344659',0)
        def stat(file,default='?'):
            try:return Path(file).read_text().strip()
            except OSError:return default
        def card(x,y,item):
            stamp,p=item
            on=hit(x,y,431,249,('preview',p))
            rect(g,x,y,431,249,'186a96' if on else '25384b',11)
            im=self.thumbnail(p,stamp)
            if im:
                g.save();g.rectangle(x+2,y+2,427,182);g.clip();g.set_source_surface(im,x-4,y-27);g.paint();g.restore()
            else:label(x+138,y+104,'Preview',27,'96afc6')
            video=p.suffix.lower() in ('.mp4','.mkv')
            rect(g,x+15,y+14,110,38,'101c2b',7)
            label(x+29,y+41,'VIDEO' if video else 'PHOTO',21,'e3f5ff',True)
            label(x+20,y+226,time.strftime('%b %d, %Y    %H:%M',time.localtime(stamp)),24,'e5f0fb',True)
        grad(0,0,W,H,'1b3046','101721',0)
        rect(g,0,0,W,108,'101923',0)
        ring(68,53,23,'64ccff',6);ring(68,53,9,'64ccff',4)
        label(110,66,'Quest 2',36,'ffffff',True)
        for i,(t,name) in enumerate(zip(('Camera','Gallery','Files','Display'),('Capture','Gallery','Files','Headset'))):
            x=344+196*i
            on=hit(x,18,182,70,t)
            rect(g,x,18,182,70,'156b9f' if on else '23384b' if self.tab==t else '101923',10)
            label(x+28,63,name,27,'ffffff' if self.tab==t or on else 'adc1d3',True)
            if self.tab==t:rect(g,x+24,98,134,5,'53caff',2)
        rec=camera.active()
        label(1175,63,'● REC' if rec else time.strftime('%H:%M'),26,'ff8383' if rec else 'c2d3e4',True)
        label(1300,63,stat('/sys/class/power_supply/battery/capacity')+'%',25,'9de6ce',True)
        if self.preview:
            button(46,133,210,63,'‹   Back','back')
            label(290,175,self.message,27,'cedfed',False,1030)
            g.set_source_surface(self.preview,(W-self.preview.get_width())/2,214+(540-self.preview.get_height())/2);g.paint()
        elif self.tab=='Camera':
            label(46,182,'Capture',42,'ffffff',True)
            label(914,178,'One eye    /    Silent video    /    15 fps',24,'b3cadc')
            for i,(name,bind,a) in enumerate((('Take screenshot','Right grip  +  A','photo'),('Stop recording' if rec else 'Record video','Right grip  +  B','record'))):
                x=46+687*i
                on=hit(x,216,661,221,a)
                grad(x,216,661,221,*((('17669b','183e65') if not i else ('783743','422439') if rec else ('364d72','253451')) if not on else ('118acf','135586')))
                cx=x+107
                ring(cx,326,55,'dbefff',5)
                if i:
                    if rec:rect(g,cx-25,301,50,50,'ff6868',7)
                    else:rect(g,cx-39,287,78,78,'ff7275',39)
                else:
                    rect(g,cx-36,303,72,49,'e9f9ff',8);rect(g,cx-16,295,32,15,'e9f9ff',4);ring(cx,327,14,'165985',6)
                label(x+197,317,name,37,'ffffff',True)
                label(x+199,366,bind,27,'d7e9fa')
            label(46,508,'Recent captures',32,'ffffff',True)
            button(1173,458,221,62,'View gallery  ›','Gallery')
            items=self.media()[:3]
            for i,item in enumerate(items):card(46+i*458,544,item)
            if not items:label(46,645,'Your screenshots and recordings will appear here.',28,'b2c8db')
        elif self.tab=='Gallery':
            items=self.media();self.page=min(self.page,max(0,(len(items)-1)//6))
            label(46,185,'Gallery',41,'ffffff',True)
            label(260,181,str(len(items))+' captures',26,'bed2e3')
            if self.page:button(914,135,216,64,'‹   Previous','prev')
            if len(items)>6*(self.page+1):button(1156,135,238,64,'Next   ›','next')
            for i,item in enumerate(items[6*self.page:6*self.page+6]):card(46+i%3*458,227+i//3*286,item)
            if not items:label(46,315,'No captures yet',29,'b4c9dc')
        elif self.tab=='Files':
            for i,(name,a) in enumerate((('‹   Up','back'),('Home',Path.home()),('Downloads',Path.home()/'Downloads'),('Pictures',camera.PHOTO),('Videos',camera.VIDEO),('Desktop','desktop'))):
                button(46+i*227,139,212,64,name,a)
            label(48,258,str(self.folder),26,'b5d6eb',False,1310)
            try:entries=sorted((p for p in self.folder.iterdir() if not p.name.startswith('.') and not p.is_symlink() and (p.is_file() or p.is_dir())),key=lambda p:(not p.is_dir(),p.name.casefold()))
            except OSError:entries=[];self.message='Folder unavailable'
            self.page=min(self.page,max(0,(len(entries)-1)//5))
            for i,p in enumerate(entries[self.page*5:self.page*5+5]):
                y=286+83*i;on=hit(46,y,1348,72,p)
                rect(g,46,y,1348,72,'166da1' if on else '25384b',8)
                label(72,y+47,'DIR' if p.is_dir() else 'FILE',22,'80d6ff',True)
                label(190,y+47,p.name,27,'ffffff',False,1120)
                if p.is_dir():label(1330,y+49,'›',38)
            if not entries:label(46,352,'Empty folder',28,'acbfd1')
            if self.page:button(46,718,220,63,'‹   Previous','prev')
            if len(entries)>5*(self.page+1):button(1174,718,220,63,'Next   ›','next')
            label(614,760,'Page %d of %d'%(self.page+1,max(1,(len(entries)+4)//5)),25,'c4d4e4')
        else:
            pos=stat('/run/q2ipdpos');mode=hz='Unknown'
            for ln in stat('/var/log/q2/kmsd.txt').splitlines()[-180:]:
                if 'vr display connected: ' in ln:mode=ln.split('connected: ')[1].split()[0]
                if 'refresh rate ' in ln:hz=ln.split('refresh rate ')[1].split(' (')[0]
            label(46,184,'Headset',42,'ffffff',True)
            for i,(title,value) in enumerate((('Panel output', 'Native  •  1832 × 1920 per eye' if mode=='1920x3664' else mode),('Refresh rate',hz),('Lens position',pos+'    /    '+{'1':'58','2':'63','3':'68'}.get(pos,'?')+' mm'),('Storage available','%.1f GiB'%(shutil.disk_usage(Path.home()).free/(1<<30))),('Input','Touch controllers'),('Hand tracking','Unavailable on this build'))):
                y=212+i*86
                label(50,y+53,title,28,'b7cde0');label(614,y+53,value,29,'eef7ff',True);line(46,y+80,1348)
            label(48,783,'Restart SteamVR after adjusting the lens slider.',26,'a5c8df')
        rect(g,0,820,W,80,'0e1721',0)
        label(48,871,self.message if self.message and not self.preview else 'X  /  Y     Move focus',24,'bdd2e6',True,720)
        label(962,871,'A    Select',25,'e3f1fb',True);label(1194,871,'B    Close',25,'e3f1fb',True)
        if self.focus>=len(self.targets):self.focus=-1
        return surf
    def point(self,x,y,click):
        old=self.focus
        self.focus=next((i for i,(a,b,w,h,_) in enumerate(self.targets) if a<=x<a+w and b<=y<b+h),-1)
        if click and self.focus>=0:
            target=self.targets[self.focus][-1]
            if target in ('photo','record') and hasattr(self,'hide'):
                self.hide();time.sleep(.25)
            self.activate(target)
        if click and self.focus<0:self.focus=0
        return click or old!=self.focus
    def hands(self,visible):
        try:
            data=json.loads(handpath.read_text())
            if time.monotonic()-data['monotonic']>.5 or not data['hands']:raise ValueError()
            p=data['hands'][0]
        except (OSError,ValueError,KeyError):
            self.hand=None;self.lastpinch=False
            return False
        pos=tuple(min(1,max(0,(v-.15)/.7))*s for v,s in zip(p[8],(W,H)))
        self.hand=pos if self.hand is None else tuple(.55*a+.45*b for a,b in zip(self.hand,pos))
        d=math.dist(p[4][:2],p[8][:2])/max(.01,math.dist(p[5][:2],p[17][:2]))
        click=d<.28 and not self.lastpinch
        if d<.28:self.lastpinch=True
        if d>.5:self.lastpinch=False
        if visible:self.point(*self.hand,click)
        return click

def main():
    api=Overlay();ui=Panel();ui.hide=lambda:api.hide(api.main)
    ui.focus=4
    api.submit(api.main,cairo.ImageSurface(cairo.FORMAT_ARGB32,W,H));api.confirm()
    oldvis=None;oldrec=None;minute=None;was_open=False;manual_until=0
    clicked=selected=0   # one press of A can arrive both as a laser click and as the shortcut
    while Path('/tmp/q2vr/pid').exists():
        opened=api.dashboard()
        visible=opened and api.selected(api.main)
        if opened and not was_open and visible and time.monotonic()>manual_until:
            h=u()
            if api.find(api.steam,c.byref(h))==0 and h.value:
                api.show(api.steam)
                visible=False
        was_open=opened
        if opened:manual_until=0
        dirty=visible!=oldvis
        if dirty:
            flag=runtime/'quest-visible'
            if visible:flag.touch()
            else:flag.unlink(missing_ok=True)
            oldvis=visible
            print("Dashboard active",visible,flush=True)
        for x,y,click in api.events():
            if click and time.monotonic()-selected<.35:continue
            if visible:
                dirty|=ui.point(x,y,click)
                if click:clicked=time.monotonic()
        try:action=request.read_text().strip();request.unlink()
        except OSError:action=''
        if action=='Hands':action='Display'   # its page went; the Headset page shows the hand tracking state
        if action:
            if action in ('Camera','Gallery','Files','Display'):
                manual_until=time.monotonic()+3;ui.activate(action);ui.focus=4 if action in ('Camera','Files') else (1 if action=='Gallery' else 3);api.show(key)
                print('Shown',action,api.visible(api.main),flush=True)
            elif action=='close':api.hide(api.main)
            elif action=='prev' and visible and ui.targets:ui.focus=(ui.focus-1)%len(ui.targets)
            elif action=='next':
                if not visible:api.show(key)
                elif ui.targets:ui.focus=(ui.focus+1)%len(ui.targets)
            elif action=='select' and visible and 0<=ui.focus<len(ui.targets) and time.monotonic()-clicked>=.35:
                selected=time.monotonic()
                a=ui.targets[ui.focus][-1]
                if a in ('photo','record'):api.hide(api.main);time.sleep(.25)
                ui.activate(a)
                if ui.focus<0:ui.focus=0
            dirty=True
        if visible and handpath.exists():
            if ui.hands(visible) and not visible:api.show(key)
            dirty|=visible and ui.hand is not None
        if visible:
            rec=camera.active()
            now=int(time.time()//60)
            if dirty or rec!=oldrec or (ui.changed.is_set() and not ui.preview and ui.tab in ("Gallery","Camera")) or now!=minute:
                ui.changed.clear();minute=now
                api.submit(api.main,ui.draw())
            oldrec=rec
        time.sleep(.06 if visible else .12)
if __name__=='__main__':
    try:main()
    finally:(runtime/'quest-visible').unlink(missing_ok=True)
