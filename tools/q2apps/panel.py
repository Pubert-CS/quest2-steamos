import ctypes as c,struct,os,time,subprocess as sp,sys,json,math,shutil
from pathlib import Path
import cairo, socket, base64
import camera, threading, queue
W,H=1440,900
SIDE,FOOT=290,68          # side bar, footer
X,CW=SIDE+40,W-SIDE-80    # the page's left edge and width
CARD=(CW-40)/3
runtime=Path('/run/user/1000')
# Colours from Steam's style sheets
PAGE,DARK,DARK2,FOOTER,ROW2,ROW,FOCUS='0e141b','0e141b','171d25','0b0f14','1a2028','23262e','3d4450'
TEXT,SOFT,DIM='dcdedf','b8bcbf','8b929a'
FONT='Noto Sans'   # Steam's own, Motiva Sans, is only there in a scrambled form
# file in /var/lib/q2, name, note, choices, value when there is no file.  settings.py (root) writes them.
SETTINGS=(('vrscale','Game resolution','Lower runs smoother, higher looks sharper',(('1.0','100 %'),('0.85','85 %'),('0.7','70 %')),'1.0'),
          ('panelscale','Panel sharpness','Size of the finished picture. 100 % costs the most speed',(('100','100 %'),('80','80 %'),('65','65 %')),'80' if Path('/run/q2-panel80').exists() else '65'),
          ('ledlevel','Charging light','Brightness of the light on the headset',(('5','Dim'),('25','Medium'),('100','Bright'),('0','Off')),'5'))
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
        self.fn=fn
        self.test_handle=None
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
    def end_eye_test(self):
        if self.test_handle is not None:
            self.fn(44,integer,u)(self.test_handle)
            self.fn(3,integer,u)(self.test_handle)
            self.test_handle=None
    def eye_test(self):
        # IVROverlay_028 SideBySide_Parallel. Do not change the dashboard's own texture flags.
        self.end_eye_test()
        h=u()
        self.check(self.fn(1,integer,c.c_char_p,c.c_char_p,ptr)(b'local.quest.eyes',b'Eye order',c.byref(h)))
        self.test_handle=h
        try:
            self.check(self.fn(11,integer,u,integer,c.c_bool)(h,1<<10,True))
            self.check(self.fn(22,integer,u,c.c_float)(h,.46))
            pose=(c.c_float*12)(1,0,0,0, 0,1,0,0, 0,0,1,-1)
            self.check(self.fn(35,integer,u,integer,ptr)(h,0,pose))
            surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,1024,512)
            g=cairo.Context(surf)
            for i,letter in enumerate(('L','R')):
                x=512*i
                rect(g,x+8,8,496,496,'172330',32)
                g.select_font_face('Noto Sans',0,1)
                g.set_font_size(196)
                paint(g,'edf5ff')
                g.move_to(x+256-g.text_extents(letter)[4]/2,300)
                g.show_text(letter)
                g.set_font_size(27)
                g.move_to(x+56,402)
                g.show_text('Close one eye at a time')
            self.submit(h,surf)
            self.check(self.fn(43,integer,u)(h))
            self.test_until=time.monotonic()+10
        except Exception:
            self.end_eye_test()
            raise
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

def stat(file,default='?'):
    try:return Path(file).read_text().strip()
    except OSError:return default
def size(n):
    for unit in ('B','KB','MB'):
        if n<1000:return '%.0f %s'%(n,unit)
        n/=1000
    return '%.1f GB'%n
def temperature():
    t=stat('/sys/class/power_supply/battery/temp','')
    return '%.0f °C'%(int(t)/10) if t.lstrip('-').isdigit() else 'Unknown'
def pager(ui,button,label,count,per):
    if ui.page:button(X,748,170,56,'Previous','prev')
    if count>per*(ui.page+1):button(X+CW-170,748,170,56,'Next','next')
    if count>per:label(X+CW/2-60,784,'Page %d of %d'%(ui.page+1,(count+per-1)//per),23,SOFT)
def paint(ctx,color):
    ctx.set_source_rgb(*(int(color[i:i+2],16)/255 for i in (0,2,4)))
def rect(ctx,x,y,w,h,color,r=17):
    paint(ctx,color)
    ctx.new_sub_path()
    for i,(cx,cy) in enumerate([(x+w-r,y+r),(x+w-r,y+h-r),(x+r,y+h-r),(x+r,y+r)]):
        ctx.arc(cx,cy,r,(i-1)*math.pi/2,i*math.pi/2)
    ctx.close_path();ctx.fill()
def icon():
    surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,160,160)
    ctx=cairo.Context(surf);rect(ctx,0,0,160,160,ROW,8)
    rect(ctx,24,46,112,68,'ffffff',28)
    for x in (56,104):rect(ctx,x-15,65,30,30,ROW,15)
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
        self.asked={}
        self.jobs=queue.Queue(maxsize=12)
        self.changed=threading.Event()
        threading.Thread(target=self.worker,daemon=True).start()
    def navigate(self,path):
        self.tab='Files';self.page=0;self.folder=path;self.preview=None;self.message=''
    def setting(self,key):
        if key=='restart':self.message='Restarting SteamVR...'
        else:
            name,choices,default=next((n,[v for v,_ in c],d) for k,n,_,c,d in SETTINGS if k==key)
            now=self.asked.get(key) or stat('/var/lib/q2/'+key,'') or default
            self.asked[key]=choices[(choices.index(now)+1)%len(choices) if now in choices else 0]
            self.message=''
        tmp=runtime/'q2-set.tmp'
        tmp.write_text(''.join('%s %s\n'%x for x in self.asked.items())+('restart now\n' if key=='restart' else ''))
        tmp.replace(runtime/'q2-set')
    def activate(self,action):
        if action=='eyes':
            try:self.eye_test();self.message='Check each eye separately. B ends the test.'
            except Exception as e:self.message='Eye test unavailable: '+str(e)[:38]
            return
        if isinstance(action,tuple) and action[0]=='set':
            try:self.setting(action[1])
            except OSError as e:self.message=str(e)[:58]
            return
        self.focus=-1
        try:
            if isinstance(action,tuple):action=action[1]
            if isinstance(action,Path):
                if action.is_dir():self.navigate(action)
                elif action.suffix.lower() in ('.png','.jpg','.jpeg','.webp','.mp4','.mkv','.mov'):
                    p=sp.run(['ffmpeg','-v','error','-nostdin','-i',str(action),'-frames:v','1','-vf','scale=1070:600:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','png','-'],stdout=sp.PIPE,timeout=6,check=True)
                    import io
                    self.preview=cairo.ImageSurface.create_from_png(io.BytesIO(p.stdout))
                    self.message=action.name[:60]
                elif action.suffix.lower()=='.apk':
                    if not Path('/home/steamos/.local/share/Steam/steamapps/common/Lepton/lepton').exists():
                        self.message='Install Lepton Development in Steam first'
                    else:
                        tmp=runtime/'q2-apk.tmp';tmp.write_text(str(action));tmp.replace(runtime/'q2-apk')
                        self.message='Starting %s, about a minute'%action.stem[:28]
                else:self.message=action.name[:44]+'   '+size(action.stat().st_size)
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
                data=sp.check_output(['ffmpeg','-nostdin','-loglevel','error','-threads','1','-i',str(k[0]),'-frames:v','1','-vf','scale=480:270:force_original_aspect_ratio=increase,crop=480:270','-vcodec','png','-threads','1','-f','image2pipe','-'],timeout=4)
                img=cairo.ImageSurface.create_from_png(io.BytesIO(data))
                if k in self.cache:self.cache[k]=img;self.changed.set()
            except Exception:pass
    def draw(self):
        # Steam's own look (its style sheets): dark page, grey rows, whatever has the focus turns white with dark text.
        self.targets=[]
        surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,W,H)
        g=cairo.Context(surf)
        def label(x,y,s,size=26,col=TEXT,bold=False,limit=0,right=False):
            s=str(s).encode('utf8','replace').decode()
            g.select_font_face(FONT,0,int(bold));g.set_font_size(size)
            if limit and g.text_extents(s)[4]>limit:
                while s and g.text_extents(s+'…')[4]>limit:s=s[:-1]
                s+='…'
            w=g.text_extents(s)[4]
            paint(g,col);g.move_to(x-w if right else x,y);g.show_text(s)
            return w
        def hit(x,y,w,h,a):
            on=len(self.targets)==self.focus
            self.targets.append((x,y,w,h,a))
            return on
        def button(x,y,w,h,name,a,color=ROW):
            on=hit(x,y,w,h,a)
            rect(g,x,y,w,h,'ffffff' if on else color,4)
            g.select_font_face(FONT,0,1);g.set_font_size(24)
            tw=min(g.text_extents(name)[4],w-24)
            label(x+(w-tw)/2,y+h/2+9,name,24,DARK if on else TEXT,True,w-24)
        def stroke(col,width,*pts):
            paint(g,col);g.set_line_width(width);g.set_line_cap(1);g.set_line_join(1)
            g.move_to(*pts[0])
            for p in pts[1:]:g.line_to(*p)
            g.stroke()
        def circle(x,y,r,col,width=0):
            paint(g,col);g.new_sub_path();g.arc(x,y,r,0,math.tau)
            if width:g.set_line_width(width);g.stroke()
            else:g.fill()
        def glyph(kind,x,y,col,back):   # 32 x 32, centred on x, y
            if kind=='Camera':
                rect(g,x-16,y-9,32,22,col,4);rect(g,x-7,y-14,14,8,col,2);circle(x,y+2,6.5,back);circle(x,y+2,3.5,col)
            elif kind=='Gallery':
                rect(g,x-16,y-13,32,26,col,4);rect(g,x-13,y-10,26,20,back,2)
                stroke(col,3,(x-11,y+7),(x-3,y-2),(x+2,y+3),(x+6,y-1),(x+11,y+7));circle(x+6,y-5,2.5,col)
            elif kind=='Files':
                rect(g,x-16,y-12,15,9,col,3);rect(g,x-16,y-8,32,21,col,3)
            elif kind=='Display':
                rect(g,x-16,y-9,32,19,col,8);circle(x-7,y,4,back);circle(x+7,y,4,back)
            elif kind=='file':
                rect(g,x-11,y-14,22,28,col,3)
                for i in range(3):stroke(back,2,(x-6,y-6+6*i),(x+6,y-6+6*i))
        def hint(x,name,word):   # right to left, as in Steam's footer
            x-=label(x,874,word,21,TEXT,True,right=True)+12
            for n in reversed(name):
                circle(x-15,866,15,TEXT)
                g.select_font_face(FONT,0,1);g.set_font_size(20);tw=g.text_extents(n)[4]
                label(x-15-tw/2,873,n,20,DARK,True);x-=38
            return x-14
        def card(x,y,w,item):
            h=w*9/16
            stamp,p=item
            on=hit(x,y,w,h+46,('preview',p))
            if on:rect(g,x-5,y-5,w+10,h+10,'ffffff',6)
            rect(g,x,y,w,h,ROW,3)
            im=self.thumbnail(p,stamp)
            if im:
                g.save();g.rectangle(x,y,w,h);g.clip();g.translate(x,y);g.scale(w/im.get_width(),h/im.get_height())
                g.set_source_surface(im,0,0);g.paint();g.restore()
            else:glyph('Gallery',x+w/2,y+h/2,DIM,ROW)
            if p.suffix.lower() in ('.mp4','.mkv'):
                circle(x+w/2,y+h/2,27,DARK);paint(g,'ffffff')
                g.move_to(x+w/2-8,y+h/2-13);g.line_to(x+w/2+14,y+h/2);g.line_to(x+w/2-8,y+h/2+13);g.close_path();g.fill()
            label(x,y+h+33,time.strftime('%b %d, %Y   %H:%M',time.localtime(stamp)),21,TEXT if on else SOFT,False,w)
        def title(s,note=''):
            w=label(X,86,s,36,'ffffff',True)
            if note:label(X+w+20,86,note,23,DIM)
        rect(g,0,0,W,H,PAGE,0)
        rect(g,0,0,SIDE,H-FOOT,DARK2,0)
        label(36,84,'Quest 2',32,'ffffff',True)
        for i,(t,name) in enumerate((('Camera','Capture'),('Gallery','Media'),('Files','Files'),('Display','Settings'))):
            y=128+72*i
            on=hit(16,y,SIDE-32,62,t)
            back='ffffff' if on else ROW if self.tab==t else DARK2
            rect(g,16,y,SIDE-32,62,back,4)
            col=DARK if on else 'ffffff' if self.tab==t else SOFT
            glyph(t,54,y+31,col,back);label(88,y+40,name,26,col,self.tab==t or on)
        rec=camera.active()
        # battery and time, bottom of the side bar
        cap=stat('/sys/class/power_supply/battery/capacity','0')
        level=min(100,int(cap)) if cap.isdigit() else 0
        paint(g,SOFT);g.set_line_width(2.5);g.rectangle(38,768,40,20);g.stroke();rect(g,79,773,4,10,SOFT,1)
        rect(g,41,771,max(2,34*level/100),14,'ff5c5c' if level<=15 else SOFT,1)
        label(96,787,cap+'%',23,SOFT);label(SIDE-34,787,time.strftime('%H:%M'),23,SOFT,right=True)
        if rec:circle(48,730,9,'ff5c5c');label(70,738,'Recording',23,TEXT,True)
        if self.preview:
            title('Media');im=self.preview;k=min(CW/im.get_width(),600/im.get_height())
            w,h=im.get_width()*k,im.get_height()*k
            g.save();g.translate(X+(CW-w)/2,122+(600-h)/2);g.scale(k,k);g.set_source_surface(im,0,0);g.paint();g.restore()
            button(X,748,170,56,'Back','back');label(X+196,784,self.message,23,SOFT,False,CW-200)
        elif self.tab=='Camera':
            title('Capture','One eye, videos have no sound')
            for i,(name,bind,a) in enumerate((('Take screenshot','Right grip + A','photo'),('Stop recording' if rec else 'Record video','Right grip + B','record'))):
                w=(CW-20)/2;x=X+i*(w+20);on=hit(x,124,w,170,a)
                rect(g,x,124,w,170,'ffffff' if on else ROW,4)
                ink=DARK if on else 'ffffff';circle(x+78,209,38,ink,4)
                if i:rect(g,x+62,193,32,32,'ff5c5c',4) if rec else circle(x+78,209,22,'ff5c5c')
                else:glyph('Camera',x+78,208,ink,'ffffff' if on else ROW)
                label(x+146,204,name,29,ink,True,w-160);label(x+146,240,bind,23,DARK if on else SOFT)
            label(X,362,'Recent',28,'ffffff',True)
            items=self.media()[:3]
            for i,item in enumerate(items):card(X+i*(CARD+20),394,CARD,item)
            if items:button(X,664,220,56,'View all media','Gallery')
            else:label(X,424,'Your screenshots and recordings will appear here.',25,SOFT)
        elif self.tab=='Gallery':
            items=self.media();self.page=min(self.page,max(0,(len(items)-1)//6))
            title('Media','%d item%s'%(len(items),'' if len(items)==1 else 's'))
            for i,item in enumerate(items[6*self.page:6*self.page+6]):card(X+i%3*(CARD+20),124+i//3*262,CARD,item)
            if not items:label(X,160,'No screenshots or recordings yet.',25,SOFT)
            pager(self,button,label,len(items),6)
        elif self.tab=='Files':
            title('Files')
            for i,(name,a) in enumerate((('Up','back'),('Home',Path.home()),('Downloads',Path.home()/'Downloads'),('Pictures',camera.PHOTO),('Videos',camera.VIDEO),('Desktop','desktop'))):
                button(X+i*(CW+12)/6,122,(CW+12)/6-12,56,name,a)
            label(X,220,self.folder,22,DIM,False,CW)
            try:entries=sorted((p for p in self.folder.iterdir() if not p.name.startswith('.') and not p.is_symlink() and (p.is_file() or p.is_dir())),key=lambda p:(not p.is_dir(),p.name.casefold()))
            except OSError:entries=[];self.message='Folder unavailable'
            self.page=min(self.page,max(0,(len(entries)-1)//6))
            for i,p in enumerate(entries[self.page*6:self.page*6+6]):
                y=242+80*i;on=hit(X,y,CW,72,p);back='ffffff' if on else ROW;ink=DARK if on else TEXT
                rect(g,X,y,CW,72,back,4)
                glyph('Files' if p.is_dir() else 'file',X+42,y+36,ink if on else SOFT,back)
                label(X+86,y+45,p.name,25,ink,False,CW-300)
                if p.is_dir():stroke(ink,3,(X+CW-36,y+26),(X+CW-26,y+36),(X+CW-36,y+46))
                else:
                    try:label(X+CW-28,y+45,size(p.stat().st_size),22,DARK if on else DIM,right=True)
                    except OSError:pass
            if not entries:label(X,280,'This folder is empty.',25,SOFT)
            pager(self,button,label,len(entries),6)
        else:
            title('Settings')
            for i,(key,name,note,choices,default) in enumerate(SETTINGS):
                y=120+94*i;on=hit(X,y,CW,84,('set',key))
                rect(g,X,y,CW,84,FOCUS if on else ROW2,4)
                label(X+24,y+37,name,26,'ffffff' if on else TEXT,on);label(X+24,y+66,note,20,SOFT)
                v=self.asked.get(key) or stat('/var/lib/q2/'+key,'') or default
                word=dict(choices).get(v,v+' %')
                rect(g,X+CW-274,y+15,250,54,'ffffff' if on else ROW,4);label(X+CW-250,y+50,word,24,DARK if on else TEXT,True,190)
                c=DARK if on else SOFT;stroke(c,3,(X+CW-56,y+38),(X+CW-48,y+46),(X+CW-40,y+38))
            y=120+94*len(SETTINGS)
            button(X,y+2,300,58,'Restart SteamVR',('set','restart'))
            button(X+324,y+2,250,58,'Test eye order','eyes')
            if set(self.asked)-{'ledlevel'}:label(X+594,y+39,'Restart to apply picture changes',22,'ffc82c')
            pos=stat('/run/q2ipdpos');mode=hz='Unknown'
            for ln in stat('/var/log/q2/kmsd.txt').splitlines()[-180:]:
                if 'vr display connected: ' in ln:mode=ln.split('connected: ')[1].split()[0]
                if 'refresh rate ' in ln:hz=ln.split('refresh rate ')[1].split(' (')[0]
            y+=106;label(X,y,'About this headset',28,'ffffff',True)
            for i,(k,v) in enumerate(row for row in (('Picture drawn at',mode.replace('x',' x ')),('Refresh rate',hz),('Lens position',pos+'   '+{'1':'58','2':'63','3':'68'}.get(pos,'?')+' mm'),
                                      ('Free storage','%.1f GB'%(shutil.disk_usage(Path.home()).free/1e9)),('Hand tracking','Not available'),('Battery heat',temperature())) if row[1]!='Unknown'):
                x=X+i%2*(CW/2+10);yy=y+46+i//2*46
                label(x,yy,k,23,DIM);label(x+220,yy,v,23,TEXT,False,CW/2-230)
        rect(g,0,H-FOOT,W,FOOT,FOOTER,0)
        label(36,874,self.message if self.message and not self.preview else '',22,TEXT,False,760)
        x=hint(W-36,'B','CLOSE');x=hint(x,'A','SELECT');hint(x,'XY','MOVE')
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
    ui.eye_test=api.eye_test
    ui.focus=4
    api.submit(api.main,cairo.ImageSurface(cairo.FORMAT_ARGB32,W,H));api.confirm()
    oldvis=None;oldrec=None;minute=None;was_open=False;manual_until=0
    clicked=selected=0   # one press of A can arrive both as a laser click and as the shortcut
    while Path('/tmp/q2vr/pid').exists():
        opened=api.dashboard()
        visible=opened and api.selected(api.main)
        if api.test_handle is not None and (not visible or time.monotonic()>=api.test_until):
            api.end_eye_test();ui.message=''
            oldvis=None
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
            if visible and api.test_handle is None:
                dirty|=ui.point(x,y,click)
                if click:clicked=time.monotonic()
        try:action=request.read_text().strip();request.unlink()
        except OSError:action=''
        if api.test_handle is not None and action:
            if action=='close':
                api.end_eye_test();ui.message='';dirty=True
            action=''
        if action=='Hands':action='Display'   # its page went; the Headset page shows the hand tracking state
        if action:
            if action in ('Camera','Gallery','Files','Display'):
                manual_until=time.monotonic()+3;ui.activate(action);ui.focus=4;api.show(key)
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
    api.end_eye_test()
if __name__=='__main__':
    try:main()
    finally:(runtime/'quest-visible').unlink(missing_ok=True)
